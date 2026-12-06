"""Mark up: a highlighter that draws freehand in the live viewport.

Mark up (the main toolbar, a task's Change, the diff bar) turns the viewport's left drag into a highlighter. OCCT
draws each stroke itself in its 2D overlay layer, over the model as it is shown (Qt cannot paint over the OCCT
window; the diff's callouts are drawn the same way). Each stroke is a mark, lettered A, B, … The view holds still
once there is a stroke, so the strokes stay over what they mark. Send picks what lies under each stroke in that same
view (``ViewerCore.pick_refs``), renders the view with the strokes for the agent's picture, and clears them.
"""

from __future__ import annotations

import math
import string
from itertools import pairwise
from typing import Any

from OCP.Aspect import Aspect_IS_SOLID, Aspect_TOTP_LEFT_UPPER
from OCP.gp import gp_Pnt
from OCP.Graphic3d import (
    Graphic3d_AlphaMode_Blend,
    Graphic3d_ArrayOfTriangles,
    Graphic3d_AspectFillArea3d,
    Graphic3d_AspectText3d,
    Graphic3d_Group,
    Graphic3d_HTA_CENTER,
    Graphic3d_Structure,
    Graphic3d_Text,
    Graphic3d_TMF_2d,
    Graphic3d_TransformPers,
    Graphic3d_TypeOfShadingModel_Unlit,
    Graphic3d_VTA_CENTER,
    Graphic3d_ZLayerId_TopOSD,
)
from OCP.Quantity import Quantity_ColorRGBA
from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QLineEdit, QPushButton, QSizePolicy, QToolButton, QWidget

from .diff_callouts import FONT, _ink
from .theme import ACCENT, ACCENT_TINT, HIGHLIGHTER, HIGHLIGHTER_ALPHA, HIGHLIGHTER_TEXT, MUTE, ON_ACCENT

WIDTH = 16.0  # the highlighter's width in logical pixels
MIN_STEP = 2.0  # a stroke keeps a point once the cursor moved this far (logical pixels)
MIN_LENGTH = 6.0  # a shorter drag is a slip, not a mark (logical pixels)


def sample_points(mark: dict[str, Any], step: float = 10.0) -> list[tuple[int, int]]:
    """Pixels to pick for a mark (physical pixels of the view): along its stroke, every ``step`` pixels, starting
    where it starts."""
    out: list[tuple[int, int]] = []
    last = None
    for x, y in mark["points"]:
        if last is None or math.hypot(x - last[0], y - last[1]) >= step:
            out.append((round(x), round(y)))
            last = (x, y)
    end = mark["points"][-1]
    if out and math.hypot(end[0] - out[-1][0], end[1] - out[-1][1]) >= step / 2:
        out.append((round(end[0]), round(end[1])))
    return out


def smooth(points: list[tuple[float, float]], passes: int = 2) -> list[tuple[float, float]]:
    """Chaikin's corner cutting: the hand's jitter rounded off, the stroke's ends kept."""
    for _ in range(passes):
        if len(points) < 3:
            return points
        out = [points[0]]
        for (x0, y0), (x1, y1) in pairwise(points):
            out.append((0.75 * x0 + 0.25 * x1, 0.75 * y0 + 0.25 * y1))
            out.append((0.25 * x0 + 0.75 * x1, 0.25 * y0 + 0.75 * y1))
        out.append(points[-1])
        points = out
    return points


def stroke_triangles(points: list[tuple[float, float]], half: float) -> list[tuple[tuple[float, float], ...]]:
    """A stroke of width ``2 * half`` along ``points`` as triangles, one band with mitred joins: neighbouring
    quads share their edge, so the see-through ink is laid once (no darker beads at the joins)."""
    pts = [points[0]]
    for p in points[1:]:
        if math.hypot(p[0] - pts[-1][0], p[1] - pts[-1][1]) > 0.5:
            pts.append(p)
    if len(pts) == 1:  # a dot: a square of the highlighter's width
        x, y = pts[0]
        a, b, c, d = (x - half, y - half), (x + half, y - half), (x + half, y + half), (x - half, y + half)
        return [(a, b, c), (a, c, d)]
    dirs = []
    for (x0, y0), (x1, y1) in pairwise(pts):
        length = math.hypot(x1 - x0, y1 - y0)
        dirs.append(((x1 - x0) / length, (y1 - y0) / length))
    sides = []
    for i, (x, y) in enumerate(pts):
        d0 = dirs[max(i - 1, 0)]
        d1 = dirs[min(i, len(dirs) - 1)]
        tx, ty = d0[0] + d1[0], d0[1] + d1[1]
        tl = math.hypot(tx, ty)
        tx, ty = (tx / tl, ty / tl) if tl > 1e-6 else d1
        nx, ny = -ty, tx
        cos = nx * -d1[1] + ny * d1[0]  # the mitre's length grows as the join turns, up to twice the width
        k = half / max(cos, 0.5)
        sides.append(((x + nx * k, y + ny * k), (x - nx * k, y - ny * k)))
    tris = []
    for (a0, b0), (a1, b1) in pairwise(sides):
        tris.append((a0, b0, b1))
        tris.append((a0, b1, a1))
    return tris


def _add_triangles(group, tris) -> None:
    verts = Graphic3d_ArrayOfTriangles(3 * len(tris))
    for tri in tris:
        for x, y in tri:
            verts.AddVertex(x, -y, 0.0)  # the 2D layer's y points up from the top left corner
    Graphic3d_Group.AddPrimitiveArray(group, verts)


def _fill_group(structure, alpha: float):
    group = structure.NewGroup()
    style = Graphic3d_AspectFillArea3d()
    style.SetInteriorStyle(Aspect_IS_SOLID)
    style.SetInteriorColor(Quantity_ColorRGBA(_ink(HIGHLIGHTER), alpha))
    style.SetShadingModel(Graphic3d_TypeOfShadingModel_Unlit)
    if alpha < 1.0:
        style.SetAlphaMode(Graphic3d_AlphaMode_Blend)
    group.SetPrimitivesAspect(style)
    return group


class MarkupOverlay:
    """The highlighter's strokes in the viewport, in physical pixels: one non-pickable 2D structure in OCCT's
    overlay layer. ``marks`` are the finished strokes (label, kind ``"highlight"``, points); ``current`` the one
    being drawn."""

    def __init__(self, manager, scale: float = 1.0):
        self.manager = manager
        self.scale = scale
        self.marks: list[dict[str, Any]] = []
        self.current: list[tuple[float, float]] | None = None
        self.structure = None

    def next_label(self) -> str:
        used = {m["label"] for m in self.marks}
        return next(c for c in string.ascii_uppercase + string.ascii_lowercase if c not in used)

    # ---------------------------------------------------------------- strokes
    def begin(self, x: float, y: float) -> None:
        self.current = [(x, y)]
        self.draw()

    def extend(self, x: float, y: float) -> None:
        if self.current is None:
            return
        lx, ly = self.current[-1]
        if math.hypot(x - lx, y - ly) >= MIN_STEP * self.scale:
            self.current.append((x, y))
            self.draw()

    def end(self) -> dict[str, Any] | None:
        """Finish the stroke being drawn: a mark, or None for a slip of the hand."""
        points, self.current = self.current, None
        mark = None
        if points:
            span = max(math.hypot(x - points[0][0], y - points[0][1]) for x, y in points)
            if span >= MIN_LENGTH * self.scale:
                mark = {"label": self.next_label(), "kind": "highlight",
                        "points": [[round(x, 1), round(y, 1)] for x, y in points], "note": ""}
                self.marks.append(mark)
        self.draw()
        return mark

    def undo(self) -> None:
        if self.marks:
            self.marks.pop()
            self.draw()

    def clear(self) -> None:
        self.marks.clear()
        self.current = None
        self.draw()

    # ---------------------------------------------------------------- drawing
    def draw(self) -> None:
        """Build the structure again from the strokes (the caller redraws the view)."""
        strokes = [[tuple(p) for p in m["points"]] for m in self.marks] + ([self.current] if self.current else [])
        if self.structure is not None:
            self.structure.Clear()
        if not strokes:
            if self.structure is not None:
                self.structure.Erase()
            return
        if self.structure is None:
            self.structure = Graphic3d_Structure(self.manager)
            self.structure.SetMutable(True)
            self.structure.SetZLayer(Graphic3d_ZLayerId_TopOSD)
            self.structure.SetTransformPersistence(Graphic3d_TransformPers(Graphic3d_TMF_2d, Aspect_TOTP_LEFT_UPPER))
        half = WIDTH * self.scale / 2
        for points in strokes:  # one group a stroke: a stroke over another lays its ink again, like a highlighter
            _add_triangles(_fill_group(self.structure, HIGHLIGHTER_ALPHA), stroke_triangles(smooth(points), half))
        if self.marks:
            r = 9 * self.scale
            badges = _fill_group(self.structure, 1.0)
            for m in self.marks:
                cx, cy = self._badge_at(m, half + r)
                ring = [(cx + r * math.cos(a * math.pi / 8), cy + r * math.sin(a * math.pi / 8)) for a in range(16)]
                _add_triangles(badges, [((cx, cy), p, q) for p, q in pairwise([*ring, ring[0]])])
            group = self.structure.NewGroup()
            style = Graphic3d_AspectText3d()
            style.SetFont(FONT)
            style.SetColor(_ink(HIGHLIGHTER_TEXT))
            group.SetPrimitivesAspect(style)
            for m in self.marks:
                cx, cy = self._badge_at(m, half + r)
                text = Graphic3d_Text(max(10.0, 12.0 * self.scale))
                text.SetPosition(gp_Pnt(cx, -cy, 0))
                text.SetText(m["label"])
                text.SetHorizontalAlignment(Graphic3d_HTA_CENTER)
                text.SetVerticalAlignment(Graphic3d_VTA_CENTER)
                group.AddText(text, False)
        self.structure.Display()

    @staticmethod
    def _badge_at(mark: dict[str, Any], off: float) -> tuple[float, float]:
        """The letter's spot: just before the stroke's start, away from where it heads."""
        pts = mark["points"]
        x0, y0 = pts[0]
        far = next((p for p in pts if math.hypot(p[0] - x0, p[1] - y0) > off), pts[-1])
        dx, dy = far[0] - x0, far[1] - y0
        length = math.hypot(dx, dy) or 1.0
        return x0 - dx / length * off, y0 - dy / length * off

    def close(self) -> None:
        self.marks.clear()
        self.current = None
        if self.structure is not None:
            self.structure.Clear()
            self.structure.Erase()
            self.structure = None


class MarkupBar(QFrame):
    """Shown while Mark up is on: what to do, the note, Undo and Clear for the strokes, Cancel and Send."""

    sendRequested = Signal()
    cancelled = Signal()
    undoRequested = Signal()
    clearRequested = Signal()

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("markupBar")
        self.setStyleSheet(f"QFrame#markupBar {{ background:{ACCENT_TINT}; border-bottom:1px solid {ACCENT}; }}"
                           " QLabel { background:transparent; }")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(10, 4, 10, 4)
        layout.setSpacing(6)
        self.title = QLabel(objectName="markupTitle")
        self.title.setStyleSheet("font-weight:600")
        layout.addWidget(self.title)
        self.hint = QLabel(objectName="markupHint")
        self.hint.setStyleSheet(f"color:{MUTE}")
        layout.addWidget(self.hint)
        self.note = QLineEdit(objectName="markupNote")
        self.note.setPlaceholderText("What should change? (A, B… name the marks)")
        self.note.setMinimumWidth(140)
        self.note.returnPressed.connect(self.sendRequested.emit)
        layout.addWidget(self.note, 1)
        self.undo = QToolButton(text="Undo", objectName="markupUndo")
        self.undo.setToolTip("Remove the last stroke")
        self.undo.clicked.connect(self.undoRequested.emit)
        layout.addWidget(self.undo)
        self.clear = QToolButton(text="Clear", objectName="markupClear")
        self.clear.setToolTip("Remove every stroke; the view can move again")
        self.clear.clicked.connect(self.clearRequested.emit)
        layout.addWidget(self.clear)
        cancel = QToolButton(text="Cancel", objectName="markupCancel")
        cancel.setToolTip("Leave Mark up without sending (Esc)")
        cancel.clicked.connect(self.cancelled.emit)
        layout.addWidget(cancel)
        self.send = QPushButton("Send to agent", objectName="markupSend")
        self.send.setStyleSheet(f"QPushButton {{ border:1px solid {ACCENT}; color:{ON_ACCENT}; background:{ACCENT}; "
                                "border-radius:5px; padding:3px 14px; font-weight:600; }")
        self.send.clicked.connect(self.sendRequested.emit)
        layout.addWidget(self.send)
        for b in (self.undo, self.clear, cancel, self.send):
            b.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)  # the note gives way, not the buttons
        self.set_count(0)

    def start(self, task_id: str | None) -> None:
        self.title.setText(f"Changes to {task_id}" if task_id else "Mark up")
        self.send.setToolTip(f"Send the marks and the note to {task_id}'s agent: it revises the task" if task_id
                             else "Send the marks and the note to the agent as a new request")
        self.note.clear()
        self.set_count(0)
        self.show()
        self.note.setFocus(Qt.FocusReason.OtherFocusReason)

    def set_count(self, n: int, problem: str = "") -> None:
        if problem:
            self.hint.setText(problem)
        elif n:
            self.hint.setText(f"{n} mark{'s' if n > 1 else ''} · view held")
        else:
            self.hint.setText("Drag on the model to highlight")
        self.hint.setToolTip("While there are strokes the view holds still, so they stay over what they mark; Clear "
                             "lets it move again" if n else "")
        self.undo.setEnabled(n > 0)
        self.clear.setEnabled(n > 0)

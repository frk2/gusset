"""Mark up: a pen that draws freehand in the live viewport.

Mark up (the main toolbar, a task's Change, the diff bar) turns the viewport's left drag into a pen: a thin line of
solid ink with round ends. OCCT draws each line itself in its 2D overlay layer, over the model as it is shown (Qt
cannot paint over the OCCT window; the diff's callouts are drawn the same way). Each line is a mark, lettered A, B, …
A line that closes on itself is a loop, drawn around what it marks. The view holds still once there is a mark, so the
marks stay over what they mark. Send picks what lies under each line, and inside each loop, in that same view
(``ViewerCore.pick_refs``), renders the view with the marks for the agent's picture, and clears them.
"""

from __future__ import annotations

import math
import string
from itertools import pairwise
from typing import Any

from OCP.Aspect import Aspect_IS_SOLID, Aspect_TOTP_LEFT_UPPER
from OCP.gp import gp_Pnt
from OCP.Graphic3d import (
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
from .theme import ACCENT, ACCENT_TINT, MUTE, ON_ACCENT, PEN, PEN_TEXT

WIDTH = 3.0  # the pen's line in logical pixels
MIN_STEP = 2.0  # a line keeps a point once the cursor moved this far (logical pixels)
MIN_LENGTH = 6.0  # a shorter drag is a slip, not a mark (logical pixels)
LOOP_SIZE = 20.0  # a loop is at least this big across (logical pixels)
LOOP_GAP = 16.0  # a line that ends this near an early point of itself is closed (logical pixels), or within a fifth
#                  of its size, whichever is more
INSIDE_PICKS = 150  # at most about this many pixels picked inside a loop


def _bounds(points) -> tuple[float, float, float, float]:
    xs = [p[0] for p in points]
    ys = [p[1] for p in points]
    return min(xs), min(ys), max(xs), max(ys)


def _area(points) -> float:
    """The shoelace area of the polygon through ``points`` (closed back to the first)."""
    return abs(sum(x0 * y1 - x1 * y0 for (x0, y0), (x1, y1) in pairwise([*points, points[0]]))) / 2


def is_loop(points, scale: float = 1.0) -> bool:
    """A line drawn around something: it is big enough both ways, ends near where it started (or crosses back over its
    first fifth), and encloses an area rather than going there and back."""
    if len(points) < 4:
        return False
    x0, y0, x1, y1 = _bounds(points)
    size = math.hypot(x1 - x0, y1 - y0)
    if size < LOOP_SIZE * scale or min(x1 - x0, y1 - y0) < LOOP_SIZE * scale / 2:  # too small, or a line
        return False
    ex, ey = points[-1]
    head = points[:max(2, len(points) // 5)]
    gap = min(math.hypot(ex - x, ey - y) for x, y in head)
    if gap > max(LOOP_GAP * scale, size / 5):
        return False
    return _area(points) >= 0.2 * (x1 - x0) * (y1 - y0)


def _inside(x: float, y: float, poly) -> bool:
    """Even-odd: (x, y) is inside the polygon ``poly`` (closed back to the first point)."""
    hit = False
    for (x0, y0), (x1, y1) in pairwise([*poly, poly[0]]):
        if (y0 > y) != (y1 > y) and x < x0 + (y - y0) * (x1 - x0) / (y1 - y0):
            hit = not hit
    return hit


def inside_points(points, step: float = 10.0) -> list[tuple[int, int]]:
    """Pixels inside a loop (physical pixels of the view), nearest its middle first: what it is drawn around. At most
    about ``INSIDE_PICKS`` of them, on a grid at least ``step`` apart."""
    x0, y0, x1, y1 = _bounds(points)
    step = max(step, math.sqrt(max(_area(points), 1.0) / INSIDE_PICKS))
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    grid = []
    nx, ny = int((x1 - x0) / 2 / step), int((y1 - y0) / 2 / step)
    for i in range(-nx, nx + 1):
        for j in range(-ny, ny + 1):
            x, y = cx + i * step, cy + j * step
            if _inside(x, y, points):
                grid.append((round(x), round(y)))
    grid.sort(key=lambda p: math.hypot(p[0] - cx, p[1] - cy))
    return grid


def sample_points(mark: dict[str, Any], step: float = 10.0) -> list[tuple[int, int]]:
    """Pixels to pick for a mark (physical pixels of the view): inside it first when it is a loop, then along its
    line, every ``step`` pixels, starting where it starts."""
    out: list[tuple[int, int]] = []
    last = None
    for x, y in mark["points"]:
        if last is None or math.hypot(x - last[0], y - last[1]) >= step:
            out.append((round(x), round(y)))
            last = (x, y)
    end = mark["points"][-1]
    if out and math.hypot(end[0] - out[-1][0], end[1] - out[-1][1]) >= step / 2:
        out.append((round(end[0]), round(end[1])))
    if mark.get("kind") == "loop":
        out = inside_points([tuple(p) for p in mark["points"]], step) + out
    return out


def smooth(points: list[tuple[float, float]], passes: int = 2) -> list[tuple[float, float]]:
    """Chaikin's corner cutting: the hand's jitter rounded off, the line's ends kept."""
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


def _disc(x: float, y: float, r: float, n: int) -> list[tuple[tuple[float, float], ...]]:
    ring = [(x + r * math.cos(2 * math.pi * a / n), y + r * math.sin(2 * math.pi * a / n)) for a in range(n)]
    return [((x, y), p, q) for p, q in pairwise([*ring, ring[0]])]


def stroke_triangles(points: list[tuple[float, float]], half: float) -> list[tuple[tuple[float, float], ...]]:
    """A pen line of width ``2 * half`` along ``points`` as triangles: a band per segment and a disc at every point,
    so the ends are round and a turn keeps the line's width however sharp (the ink is solid, so where they overlap
    does not show)."""
    pts = [points[0]]
    for p in points[1:]:
        if math.hypot(p[0] - pts[-1][0], p[1] - pts[-1][1]) > 0.5:
            pts.append(p)
    n = max(8, min(24, round(2 * math.pi * half / 1.5)))  # the disc's sides: smooth at the pen's size
    tris = []
    for (x0, y0), (x1, y1) in pairwise(pts):
        length = math.hypot(x1 - x0, y1 - y0)
        nx, ny = -(y1 - y0) / length * half, (x1 - x0) / length * half
        a, b, c, d = (x0 + nx, y0 + ny), (x1 + nx, y1 + ny), (x1 - nx, y1 - ny), (x0 - nx, y0 - ny)
        tris += [(a, b, c), (a, c, d)]
    for x, y in pts:
        tris += _disc(x, y, half, n)
    return tris


def _add_triangles(group, tris) -> None:
    verts = Graphic3d_ArrayOfTriangles(3 * len(tris))
    for tri in tris:
        for x, y in tri:
            verts.AddVertex(x, -y, 0.0)  # the 2D layer's y points up from the top left corner
    Graphic3d_Group.AddPrimitiveArray(group, verts)


def _fill_group(structure):
    group = structure.NewGroup()
    style = Graphic3d_AspectFillArea3d()
    style.SetInteriorStyle(Aspect_IS_SOLID)
    style.SetInteriorColor(Quantity_ColorRGBA(_ink(PEN), 1.0))
    style.SetShadingModel(Graphic3d_TypeOfShadingModel_Unlit)
    group.SetPrimitivesAspect(style)
    return group


class MarkupOverlay:
    """The pen's lines in the viewport, in physical pixels: one non-pickable 2D structure in OCCT's overlay layer.
    ``marks`` are the finished lines (label, kind ``"pen"`` or ``"loop"``, points); ``current`` the one being
    drawn."""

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
                mark = {"label": self.next_label(), "kind": "loop" if is_loop(points, self.scale) else "pen",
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
        ink = _fill_group(self.structure)
        _add_triangles(ink, [t for points in strokes for t in stroke_triangles(smooth(points), half)])
        if self.marks:
            r = 9 * self.scale
            badges = ink
            for m in self.marks:
                cx, cy = self._badge_at(m, half + r)
                ring = [(cx + r * math.cos(a * math.pi / 8), cy + r * math.sin(a * math.pi / 8)) for a in range(16)]
                _add_triangles(badges, [((cx, cy), p, q) for p, q in pairwise([*ring, ring[0]])])
            group = self.structure.NewGroup()
            style = Graphic3d_AspectText3d()
            style.SetFont(FONT)
            style.SetColor(_ink(PEN_TEXT))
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
    """Shown while Mark up is on: what to do, the note, Undo and Clear for the marks, Cancel and Send."""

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
        self.undo.setToolTip("Remove the last mark")
        self.undo.clicked.connect(self.undoRequested.emit)
        layout.addWidget(self.undo)
        self.clear = QToolButton(text="Clear", objectName="markupClear")
        self.clear.setToolTip("Remove every mark; the view can move again")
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
            self.hint.setText("Drag on the model to draw")
        self.hint.setToolTip("While there are marks the view holds still, so they stay over what they mark; Clear "
                             "lets it move again" if n else "Draw a line along what you mean, or a loop around it")
        self.undo.setEnabled(n > 0)
        self.clear.setEnabled(n > 0)

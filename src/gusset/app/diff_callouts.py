"""Screen-space balloons anchored to the projected points of a diff.

OCCT draws these in its overlay layer so the native viewport, screenshots and
markup get the same callouts. They never enter the interactive selection context.
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from itertools import pairwise
from math import hypot
from typing import Any

from OCP.Aspect import Aspect_IS_SOLID, Aspect_TOTP_LEFT_UPPER
from OCP.Font import Font_FA_Regular, Font_FTFont, Font_FTFontParams
from OCP.gp import gp_Pnt
from OCP.Graphic3d import (
    Graphic3d_ArrayOfTriangles,
    Graphic3d_AspectFillArea3d,
    Graphic3d_AspectText3d,
    Graphic3d_Group,
    Graphic3d_HTA_CENTER,
    Graphic3d_HTA_LEFT,
    Graphic3d_Structure,
    Graphic3d_Text,
    Graphic3d_TMF_2d,
    Graphic3d_TransformPers,
    Graphic3d_TypeOfShadingModel_Unlit,
    Graphic3d_VTA_CENTER,
    Graphic3d_ZLayerId_TopOSD,
)
from OCP.Quantity import Quantity_Color, Quantity_TOC_RGB
from OCP.TCollection import TCollection_AsciiString
from PySide6.QtCore import QPointF, QRectF

from .theme import CURRENT

FONT = CURRENT.font[0] if CURRENT.font else "Arial"


@dataclass
class Balloon:
    lines: tuple[str, ...]
    anchors: tuple[QPointF, ...]
    rect: QRectF
    unexplained: bool = False
    addition: bool = False
    member: str | None = None
    highlighted: bool = False

    def tail(self, anchor: QPointF) -> QPointF:
        """The nearest point on the balloon, where the arrow starts."""
        return _nearest(self.rect.adjusted(2, 2, -2, -2), anchor)


def _nearest(rect: QRectF, point: QPointF) -> QPointF:
    return QPointF(min(max(point.x(), rect.left()), rect.right()),
                   min(max(point.y(), rect.top()), rect.bottom()))


def _crosses(rect: QRectF, a: QPointF, b: QPointF) -> bool:
    """Does a leader cross the interior of a box on its way to the target?"""
    for start, end, other, delta, edges, low, high in (
        (a.x(), b.x(), a.y(), b.y() - a.y(), (rect.left(), rect.right()), rect.top(), rect.bottom()),
        (a.y(), b.y(), a.x(), b.x() - a.x(), (rect.top(), rect.bottom()), rect.left(), rect.right()),
    ):
        if start != end:
            for edge in edges:
                t = (edge - start) / (end - start)
                if 0 < t < 1 and low < other + t * delta < high:
                    return True
    return False


def place_balloons(anchors: list[tuple[QPointF, ...]], sizes: list[tuple[float, float]], viewport: QRectF,
                   reserved: QRectF, scale: float, *, nearby: bool = False) -> list[QRectF | None]:
    """Place variable-size boxes just outside their own targets, clear of all targets and other boxes."""
    pad, gap = 4 * scale, 9 * scale
    area = viewport.adjusted(pad, pad, -pad, -pad)
    blocked = [reserved] if not reserved.isEmpty() else []
    targets = [QRectF(p.x() - pad, p.y() - pad, 2 * pad, 2 * pad) for group in anchors for p in group]
    footprint = QRectF()
    for target in targets:
        footprint = footprint.united(target)
    leaders: list[tuple[QPointF, QPointF]] = []
    positions: list[QRectF | None] = [None] * len(anchors)
    # Give the boxes with the fewest placement options first pick of the space.
    for i in sorted(range(len(anchors)), key=lambda i: -sizes[i][0] * sizes[i][1]):
        width, height = sizes[i]
        if width > area.width() or height > area.height():
            continue
        group = anchors[i]
        x0, x1 = min(p.x() for p in group), max(p.x() for p in group)
        y0, y1 = min(p.y() for p in group), max(p.y() for p in group)
        x, y = (x0 + x1) / 2, (y0 + y1) / 2

        def at(x: float, y: float, width: float = width, height: float = height) -> QRectF:
            x = min(max(x, area.left()), area.right() - width)
            y = min(max(y, area.top()), area.bottom() - height)
            return QRectF(x, y, width, height)

        def fits(r: QRectF) -> bool:
            return area.contains(r) and not any(r.intersects(other) for other in blocked + targets)

        candidates = []
        for distance in (gap, gap + 2 * gap, gap + height):
            above, below = y0 - distance - height, y1 + distance
            left, right = x0 - distance - width, x1 + distance
            candidates.extend((at(x - width / 2, above), at(right, y - height / 2), at(left, y - height / 2),
                               at(x - width / 2, below), at(right, above), at(left, above),
                               at(right, below), at(left, below), at(right, reserved.bottom() + pad)))

        def score(r: QRectF, group=group, center=QPointF(x, y)) -> tuple[int, float, float]:
            if nearby:  # no leader to route, keep the name next to its own part
                return 0, (r.center() - center).manhattanLength(), 0
            hidden = sum(_crosses(r, a, b) for a, b in leaders)
            hidden += sum(_crosses(b, _nearest(r, anchor), anchor) for b in blocked for anchor in group)
            covered = r.intersected(footprint)
            return hidden, covered.width() * covered.height(), (r.center() - center).manhattanLength()

        rect = min((r for r in candidates if fits(r)), key=score, default=None)
        if rect is None:
            # A coarse grid can miss the free strip beside another box. Try its edges and the
            # viewport's edges, plus the preferred centre, for each axis.
            xs = [x - width / 2, area.left(), area.right() - width]
            ys = [y - height / 2, area.top(), area.bottom() - height]
            for b in blocked + targets:
                xs.extend((b.left() - width, b.right()))
                ys.extend((b.top() - height, b.bottom()))
            grid = (at(gx, gy) for gx in sorted(set(xs)) for gy in sorted(set(ys)))
            rect = min((r for r in grid if fits(r)), key=score, default=None)
        if rect is not None:
            blocked.append(rect.adjusted(-pad, -pad, pad, pad))
            leaders.extend((_nearest(rect, anchor), anchor) for anchor in group)
        positions[i] = rect
    return positions


@lru_cache(maxsize=8)
def _font(size: int):
    return Font_FTFont.FindAndCreate_s(TCollection_AsciiString(FONT), Font_FA_Regular, Font_FTFontParams(size, 72))


@lru_cache(maxsize=512)
def _width(text: str, size: int) -> float:
    font = _font(size)
    return sum(font.AdvanceX(c, n) for c, n in pairwise(text + "\0")) if font else 0.68 * size * len(text)


def wrap_caption(caption: str, size: int, available: float) -> tuple[str, ...]:
    """Wrap by measured width, breaking long identifiers only when a whole word cannot fit."""
    lines: list[str] = []
    line = ""
    for word in caption.split():
        phrase = f"{line} {word}" if line else word
        if _width(phrase, size) <= available:
            line = phrase
            continue
        if line:
            lines.append(line)
        while _width(word, size) > available and len(word) > 1:
            end = 1
            while end < len(word) and _width(word[:end + 1], size) <= available:
                end += 1
            lines.append(word[:end])
            word = word[end:]
        line = word
    if line:
        lines.append(line)
    return tuple(lines)


def _ink(token: str) -> Quantity_Color:
    color = Quantity_Color()
    Quantity_Color.ColorFromHex_s(token, color)
    return color


def _polygon(group, points: list[QPointF]) -> None:
    verts = Graphic3d_ArrayOfTriangles(3 * (len(points) - 2))
    for a, b in pairwise(points[1:]):
        for pos in (points[0], a, b):
            verts.AddVertex(pos.x(), -pos.y(), 0.0)
    # OpenGl_Group hides the convenience overload on its Graphic3d_Group base.
    Graphic3d_Group.AddPrimitiveArray(group, verts)


def _box(group, rect: QRectF, r: float) -> None:
    x, y, x1, y1 = rect.getCoords()
    # Eight corners give the balloon a subtle clipped edge at UI sizes.
    _polygon(group, [QPointF(px, py) for px, py in (
        (x + r, y), (x1 - r, y), (x1, y + r), (x1, y1 - r),
        (x1 - r, y1), (x + r, y1), (x, y1 - r), (x, y + r))])


def _fill(structure, token: str):
    group = structure.NewGroup()
    style = Graphic3d_AspectFillArea3d()
    style.SetInteriorStyle(Aspect_IS_SOLID)
    style.SetInteriorColor(_ink(token))
    style.SetShadingModel(Graphic3d_TypeOfShadingModel_Unlit)
    group.SetPrimitivesAspect(style)
    return group


def _arrow(group, tail: QPointF, tip: QPointF, scale: float, outline: float = 0) -> None:
    dx, dy = tip.x() - tail.x(), tip.y() - tail.y()
    length = hypot(dx, dy)
    if length < 1:
        return
    direction = QPointF(dx / length, dy / length)
    normal = QPointF(-direction.y(), direction.x())
    head = min(7 * scale, length)
    spread, shaft = (2.8 + outline) * scale, (0.7 + outline) * scale
    base = tip - direction * head
    _polygon(group, [tail + normal * shaft, base + normal * shaft, base - normal * shaft, tail - normal * shaft])
    _polygon(group, [tip + direction * outline, base + normal * spread, base - normal * spread])


# a numbered bubble's colour per change kind (the theme's diff colours), and where it may sit around its point
BUBBLE_COLOR = {"added": "added", "removed": "removed", "changed": "changed", "unexplained": "unlisted"}
_DIRECTIONS = ((0.71, -0.71), (-0.71, -0.71), (0.71, 0.71), (-0.71, 0.71), (0.0, -1.0), (1.0, 0.0), (-1.0, 0.0),
               (0.0, 1.0))


@dataclass
class Bubble:
    label: str
    kind: str
    anchor: QPointF
    center: QPointF
    radius: float


def place_bubbles(marks: list[tuple[str, str, QPointF]], radius_of, viewport: QRectF, reserved: QRectF,
                  scale: float) -> list[Bubble]:
    """One numbered bubble per mark (label, kind, the projected point), just off its point so the change stays in
    view, clear of the other bubbles, every point and the view cube; nearest-first rings around the point."""
    pad = 3 * scale
    placed: list[Bubble] = []
    points = [p for _, _, p in marks]
    for label, kind, anchor in marks:
        r = radius_of(label)
        best = None
        for distance in (1.9, 3.1, 4.4, 6.0):
            for dx, dy in _DIRECTIONS:
                c = QPointF(anchor.x() + dx * distance * r, anchor.y() + dy * distance * r)
                box = QRectF(c.x() - r, c.y() - r, 2 * r, 2 * r)
                if not viewport.adjusted(pad, pad, -pad, -pad).contains(box) or box.intersects(reserved):
                    continue
                if any(hypot(c.x() - b.center.x(), c.y() - b.center.y()) < r + b.radius + pad for b in placed):
                    continue
                if any(hypot(c.x() - q.x(), c.y() - q.y()) < r + pad for q in points):
                    continue
                best = c
                break
            if best is not None:
                break
        if best is None:  # crowded: on its point, still numbered
            best = QPointF(min(max(anchor.x(), viewport.left() + r), viewport.right() - r),
                           min(max(anchor.y(), viewport.top() + r), viewport.bottom() - r))
        placed.append(Bubble(label, kind, anchor, best, r))
    return placed


def _circle(group, center: QPointF, r: float, steps: int = 28) -> None:
    from math import cos, pi, sin

    _polygon(group, [QPointF(center.x() + r * cos(2 * pi * i / steps), center.y() + r * sin(2 * pi * i / steps))
                     for i in range(steps)])


def _fill_color(structure, color: Quantity_Color):
    group = structure.NewGroup()
    style = Graphic3d_AspectFillArea3d()
    style.SetInteriorStyle(Aspect_IS_SOLID)
    style.SetInteriorColor(color)
    style.SetShadingModel(Graphic3d_TypeOfShadingModel_Unlit)
    group.SetPrimitivesAspect(style)
    return group


def _kind_color(kind: str) -> Quantity_Color:
    r, g, b = CURRENT.diff[BUBBLE_COLOR.get(kind, "changed")]
    return Quantity_Color(r, g, b, Quantity_TOC_RGB)


def _label_ink(kind: str) -> str:
    """Text on a bubble: the theme's lighter or darker ink, whichever reads on the bubble's colour."""
    r, g, b = CURRENT.diff[BUBBLE_COLOR.get(kind, "changed")]
    light = 0.2126 * r + 0.7152 * g + 0.0722 * b > 0.35  # linear: an amber or a light green wants dark text
    inks = sorted((CURRENT.text, CURRENT.surface), key=lambda h: sum(int(h[i:i + 2], 16) for i in (1, 3, 5)))
    return inks[0] if light else CURRENT.on_accent


class DiffCallouts:
    """One reusable non-pickable graphic structure for all the current change balloons."""

    def __init__(self, manager):
        self.manager = manager
        self.structure = None
        self.pins: list[tuple[str | None, dict[str, Any], list[gp_Pnt]]] = []
        self.balloons: list[Balloon] = []
        self.bubbles: list[Bubble] = []  # the change list's numbered bubbles (pins with ``bubble``: their kind)
        self.hovered: str | None = None
        self._scale = 0

    def clear(self) -> None:
        self.hovered = None
        self.pins.clear()
        self._replace([], 0)

    def add(self, part: str | None, pin: dict[str, Any], points: list[gp_Pnt]) -> None:
        self.pins.append((part, pin, points))

    def update(self, camera, width: int, height: int, scale: float, cube_size: float) -> None:
        if not self.pins:
            return
        viewport = QRectF(0, 0, width, height)
        reserved = QRectF(width - cube_size, 0, cube_size, cube_size)
        if all(pin.get("bubble") for _, pin, _ in self.pins):
            self._update_bubbles(camera, viewport, reserved, scale)
            return
        members = bool(self.pins[0][1].get("member"))
        size = max(11, round(14 * scale))
        groups = {}
        for index, (part, pin, points) in enumerate(self.pins):
            notes, anchors, _ = groups.setdefault(part if part is not None else index,
                                                  ({}, {}, bool(pin.get("addition"))))
            text = " ".join((pin.get("text") or "").split())
            label = str(pin["label"])
            notes[label, text] = bool(pin.get("unexplained"))
            for point in points:
                p = camera.Project(point)
                x, y = round((p.X() + 1) * width / 2), round((1 - p.Y()) * height / 2)
                if viewport.contains(x, y):
                    anchors[x, y] = None
        names = [part if members else None for part, (_, anchors, _) in groups.items() if anchors]
        visible = [(tuple(QPointF(x, y) for x, y in anchors), notes, addition)
                   for notes, anchors, addition in groups.values() if anchors]
        anchors = [points for points, _, _ in visible]
        # Prefer a readable column of wrapped text. If it doesn't all fit, try tighter and wider
        # columns before giving up on boxes that cannot fit at this viewport size.
        best = []
        for fraction, cap in ((0.45, 380), (0.33, 300), (0.65, 540), (0.85, 700)):
            available = min(cap * scale, width * fraction - 26 * scale)
            captions = [
                tuple(line for label, text in sorted(notes, key=lambda n: int(n[0]) if n[0].isdigit() else float("inf"))
                      for line in wrap_caption(f"{label} · {text}" if text and label else text or label, size,
                                                       available))
                for _, notes, _ in visible
            ]
            sizes = [(max(_width(line, size) for line in lines) + 18 * scale,
                      len(lines) * (size + 4 * scale) + 6 * scale) for lines in captions]
            rects = place_balloons(anchors, sizes, viewport, reserved, scale, nearby=members)
            balloons = [Balloon(lines, points, rect, any(notes.values()), addition, name,
                                members and name == self.hovered)
                        for lines, (points, notes, addition), rect, name
                        in zip(captions, visible, rects, names, strict=True) if rect is not None]
            if len(balloons) > len(best):
                best = balloons
            if len(best) == len(visible):
                break
        self._replace(best, scale)

    def _update_bubbles(self, camera, viewport: QRectF, reserved: QRectF, scale: float) -> None:
        size = max(10, round(12 * scale))
        marks = []
        for _, pin, points in self.pins:
            for point in points:
                p = camera.Project(point)
                x, y = (p.X() + 1) * viewport.width() / 2, (1 - p.Y()) * viewport.height() / 2
                if viewport.contains(x, y):
                    marks.append((str(pin["label"]), str(pin["bubble"]), QPointF(round(x), round(y))))

        def radius_of(label: str) -> float:
            return max(10 * scale, _width(label, size) / 2 + 5 * scale)

        bubbles = place_bubbles(marks, radius_of, viewport, reserved, scale)
        self._draw_bubbles(bubbles, scale, size)

    def _structure(self):
        if self.structure is None:
            self.structure = Graphic3d_Structure(self.manager)
            self.structure.SetMutable(True)
            self.structure.SetZLayer(Graphic3d_ZLayerId_TopOSD)
            self.structure.SetTransformPersistence(Graphic3d_TransformPers(Graphic3d_TMF_2d, Aspect_TOTP_LEFT_UPPER))
        return self.structure

    def _draw_bubbles(self, bubbles: list[Bubble], scale: float, size: int) -> None:
        if bubbles == self.bubbles and scale == self._scale and not self.balloons:
            return
        self.bubbles, self.balloons, self._scale = bubbles, [], scale
        if self.structure is not None:
            self.structure.Clear()
        if not bubbles:
            if self.structure is not None:
                self.structure.Erase()
            return
        structure = self._structure()
        halo = _fill(structure, CURRENT.surface)  # a thin light edge: a bubble reads on any part and on the floor
        for b in bubbles:
            _arrow(halo, b.center, b.anchor, scale, outline=1.0)
            _circle(halo, b.center, b.radius + 1.5 * scale)
        for kind in sorted({b.kind for b in bubbles}):
            group = _fill_color(structure, _kind_color(kind))
            for b in bubbles:
                if b.kind == kind:
                    _arrow(group, b.center, b.anchor, scale)
                    _circle(group, b.center, b.radius)
        for kind in sorted({b.kind for b in bubbles}):
            group = structure.NewGroup()
            style = Graphic3d_AspectText3d()
            style.SetFont(FONT)
            style.SetColor(_ink(_label_ink(kind)))
            group.SetPrimitivesAspect(style)
            for b in bubbles:
                if b.kind != kind:
                    continue
                text = Graphic3d_Text(size)
                text.SetPosition(gp_Pnt(b.center.x(), -b.center.y(), 0))
                text.SetText(b.label)
                text.SetHorizontalAlignment(Graphic3d_HTA_CENTER)
                text.SetVerticalAlignment(Graphic3d_VTA_CENTER)
                group.AddText(text, True)
        structure.Display()

    def _replace(self, balloons: list[Balloon], scale: float) -> None:
        if balloons == self.balloons and scale == self._scale and not self.bubbles:
            return
        self.balloons, self.bubbles, self._scale = balloons, [], scale
        if self.structure is not None:
            self.structure.Clear()
        if not balloons:
            if self.structure is not None:
                self.structure.Erase()
            return
        self._structure()
        light = _fill(self.structure, CURRENT.surface)
        for balloon in balloons:
            for point in (() if balloon.member else balloon.anchors):
                _arrow(light, balloon.tail(point), point, scale, outline=1.0)
        styled = [([b for b in balloons if (b.addition or b.highlighted) == addition], fill, ink)
                  for addition, fill, ink in ((False, CURRENT.text, CURRENT.surface),
                                              (True, CURRENT.accent_hover, CURRENT.on_accent))]
        for group_balloons, fill, _ in styled:
            if group_balloons:
                leader = _fill(self.structure, fill)
                for balloon in group_balloons:
                    for point in (() if balloon.member else balloon.anchors):
                        _arrow(leader, balloon.tail(point), point, scale)
        for missing, token in ((False, CURRENT.surface), (True, CURRENT.notice_border)):
            border = _fill(self.structure, token)
            for balloon in balloons:
                if balloon.unexplained == missing:
                    _box(border, balloon.rect, 5 * scale)
        size = max(11, round(14 * scale))
        line_height = size + 4 * scale
        for group_balloons, fill, ink in styled:
            if not group_balloons:
                continue
            body = _fill(self.structure, fill)
            for balloon in group_balloons:
                _box(body, balloon.rect.adjusted(scale, scale, -scale, -scale), 4 * scale)
            group = self.structure.NewGroup()
            style = Graphic3d_AspectText3d()
            style.SetFont(FONT)
            style.SetColor(_ink(ink))
            group.SetPrimitivesAspect(style)
            for balloon in group_balloons:
                for i, line in enumerate(balloon.lines):
                    text = Graphic3d_Text(size)
                    x = balloon.rect.left() + 9 * scale
                    y = balloon.rect.top() + 3 * scale + (i + 0.5) * line_height
                    text.SetPosition(gp_Pnt(x, -y, 0))
                    text.SetText(line)
                    text.SetHorizontalAlignment(Graphic3d_HTA_LEFT)
                    text.SetVerticalAlignment(Graphic3d_VTA_CENTER)
                    group.AddText(text, True)
        self.structure.Display()

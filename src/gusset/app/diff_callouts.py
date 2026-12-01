"""Screen-space balloons anchored to the projected points of a diff.

OCCT draws these in its overlay layer so the native viewport, screenshots and
markup get the same callouts. They never enter the interactive selection context.
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from itertools import pairwise
from math import hypot
from textwrap import shorten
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
    Graphic3d_Structure,
    Graphic3d_Text,
    Graphic3d_TMF_2d,
    Graphic3d_TransformPers,
    Graphic3d_TypeOfShadingModel_Unlit,
    Graphic3d_VTA_CENTER,
    Graphic3d_ZLayerId_TopOSD,
)
from OCP.Quantity import Quantity_Color
from OCP.TCollection import TCollection_AsciiString
from PySide6.QtCore import QPointF, QRectF

from .theme import CURRENT

FONT = CURRENT.font[0] if CURRENT.font else "Arial"


@dataclass
class Balloon:
    text: str
    anchor: QPointF
    rect: QRectF
    unexplained: bool = False

    def tail(self) -> QPointF:
        """The nearest point on the balloon, where the arrow starts."""
        inner = self.rect.adjusted(2, 2, -2, -2)
        return QPointF(min(max(self.anchor.x(), inner.left()), inner.right()),
                       min(max(self.anchor.y(), inner.top()), inner.bottom()))



def place_balloons(anchors: list[QPointF], widths: list[float], height: float, viewport: QRectF,
                   reserved: QRectF, scale: float) -> list[QRectF | None]:
    """Prefer just above the point. Move outwards when a label would overlap another or hide a point."""
    pad, gap = 4 * scale, 9 * scale
    area = viewport.adjusted(pad, pad, -pad, -pad)
    blocked = [reserved]
    targets = [QRectF(p.x() - pad, p.y() - pad, 2 * pad, 2 * pad) for p in anchors]
    positions: list[QRectF | None] = []
    for p, width in zip(anchors, widths, strict=True):
        def at(x: float, y: float, width: float = width) -> QRectF:
            x = min(max(x, area.left()), area.right() - width)
            y = min(max(y, area.top()), area.bottom() - height)
            return QRectF(x, y, width, height)

        def fits(r: QRectF) -> bool:
            return area.contains(r) and not any(r.intersects(other) for other in blocked + targets)

        x, y = p.x(), p.y()
        rect = None
        for distance in (gap, gap + height, gap + 2 * height, gap + 3 * height):
            above, below = y - distance - height, y + distance
            left, right = x - distance - width, x + distance
            candidates = (at(x - width / 2, above), at(right, y - height / 2), at(left, y - height / 2),
                          at(x - width / 2, below), at(right, above), at(left, above),
                          at(right, below), at(left, below))
            rect = next((r for r in candidates if fits(r)), None)
            if rect is not None:
                break
        if rect is None:
            # A dense cluster can spill into free space elsewhere in the viewport.
            step = max(1, round(height + pad))
            grid = (at(gx, gy) for gy in range(round(area.top()), round(area.bottom()), step)
                    for gx in range(round(area.left()), round(area.right()), step))
            rect = min((r for r in grid if fits(r)), default=None,
                       key=lambda r: (r.center() - p).manhattanLength())
        if rect is not None:
            blocked.append(rect.adjusted(-pad, -pad, pad, pad))
        positions.append(rect)
    return positions


@lru_cache(maxsize=8)
def _font(size: int):
    return Font_FTFont.FindAndCreate_s(TCollection_AsciiString(FONT), Font_FA_Regular, Font_FTFontParams(size, 72))


@lru_cache(maxsize=512)
def _width(text: str, size: int) -> float:
    font = _font(size)
    return sum(font.AdvanceX(c, n) for c, n in pairwise(text + "\0")) if font else 0.68 * size * len(text)


def _caption(label: str, text: str, size: int, available: float) -> str:
    # Preserve dates, dimensions and similar short phrases intact when they fit.
    text = " ".join(text.split())
    cap = shorten(text, width=33, placeholder="…")
    if cap == "…":
        cap = text[:32] + "…"
    caption = f"{label} · {cap}" if cap else label
    if _width(caption, size) > available:
        caption = caption.rstrip("…")
        while len(caption) > len(label) and _width(caption + "…", size) > available:
            caption = caption[:-1]
        caption = caption.rstrip() + "…"
    return caption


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


def _arrow(group, balloon: Balloon, scale: float, outline: float = 0) -> None:
    tail, tip = balloon.tail(), balloon.anchor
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


class DiffCallouts:
    """One reusable non-pickable graphic structure for all the current change balloons."""

    def __init__(self, manager):
        self.manager = manager
        self.structure = None
        self.pins: list[tuple[dict[str, Any], gp_Pnt]] = []
        self.balloons: list[Balloon] = []
        self._scale = 0

    def clear(self) -> None:
        self.pins.clear()
        self._replace([], 0)

    def add(self, pin: dict[str, Any], point: gp_Pnt) -> None:
        self.pins.append((pin, point))

    def update(self, camera, width: int, height: int, scale: float, cube_size: float) -> None:
        if not self.pins:
            return
        viewport = QRectF(0, 0, width, height)
        reserved = QRectF(width - cube_size, 0, cube_size, cube_size)
        size = max(11, round(14 * scale))
        box_height = size + 10 * scale
        captions, anchors, widths, unknown = [], [], [], []
        for pin, point in self.pins:
            p = camera.Project(point)
            anchor = QPointF(round((p.X() + 1) * width / 2), round((1 - p.Y()) * height / 2))
            if not viewport.contains(anchor):
                continue
            text = _caption(str(pin["label"]), pin.get("text") or "", size, width - 28 * scale)
            captions.append(text)
            anchors.append(anchor)
            widths.append(_width(text, size) + 18 * scale)
            unknown.append(bool(pin.get("unexplained")))
        rects = place_balloons(anchors, widths, box_height, viewport, reserved, scale)
        self._replace([Balloon(text, p, rect, missing) for text, p, rect, missing
                       in zip(captions, anchors, rects, unknown, strict=True) if rect is not None], scale)

    def _replace(self, balloons: list[Balloon], scale: float) -> None:
        if balloons == self.balloons and scale == self._scale:
            return
        self.balloons, self._scale = balloons, scale
        if self.structure is not None:
            self.structure.Clear()
        if not balloons:
            if self.structure is not None:
                self.structure.Erase()
            return
        if self.structure is None:
            self.structure = Graphic3d_Structure(self.manager)
            self.structure.SetMutable(True)
            self.structure.SetZLayer(Graphic3d_ZLayerId_TopOSD)
            self.structure.SetTransformPersistence(Graphic3d_TransformPers(Graphic3d_TMF_2d, Aspect_TOTP_LEFT_UPPER))
        light = _fill(self.structure, CURRENT.surface)
        for balloon in balloons:
            _arrow(light, balloon, scale, outline=1.0)
        dark = _fill(self.structure, CURRENT.text)
        for balloon in balloons:
            _arrow(dark, balloon, scale)
        for missing, token in ((False, CURRENT.surface), (True, CURRENT.notice_border)):
            border = _fill(self.structure, token)
            for balloon in balloons:
                if balloon.unexplained == missing:
                    _box(border, balloon.rect, 5 * scale)
        body = _fill(self.structure, CURRENT.text)
        for balloon in balloons:
            _box(body, balloon.rect.adjusted(scale, scale, -scale, -scale), 4 * scale)
        group = self.structure.NewGroup()
        style = Graphic3d_AspectText3d()
        style.SetFont(FONT)
        style.SetColor(_ink(CURRENT.surface))
        group.SetPrimitivesAspect(style)
        for balloon in balloons:
            text = Graphic3d_Text(max(11, round(14 * scale)))
            p = balloon.rect.center()
            text.SetPosition(gp_Pnt(p.x(), -p.y(), 0))
            text.SetText(balloon.text)
            text.SetHorizontalAlignment(Graphic3d_HTA_CENTER)
            text.SetVerticalAlignment(Graphic3d_VTA_CENTER)
            group.AddText(text, True)
        self.structure.Display()

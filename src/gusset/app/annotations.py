"""Datums, dimensions and constraints drawn in the viewport. OCP only, no kernel code.

* A **datum** (a part's ``DATUMS``, a component's ``[datums]``) is drawn on its component in the datum colour: an
  axis as a chain line a little past the part, a plane as a dashed square with a faint fill, a point as a dot (the
  same size on screen at any zoom), each with its name on a tag. It moves with its component.
* A **reference** point, axis, plane or line of the assembly (``ASSEMBLY.point/axis/plane/line``) is drawn like a
  datum, in world coordinates, a line solid (floating or fixed: never dotted); a line's ends are dots. Only a reference the user named has a tag (one left unnamed,
  ``point_3``, shows none: ``references.named``). Lines joined end to end (a chain the Line tool drew, ``chain``) are
  one line: one tag, lit and selected whole (``reference:<first line>``). The three **primary planes** (Top, Front,
  Right) are drawn at the origin small and dimmed, behind the parts, for the Point, Axis and Plane tools to pick, and
  the origin as a ringed dot (the app's viewport only: ``render_view`` leaves them out). The view bar's **Reference** toggle shows or hides
  datums, references and the primary planes; **Dimensions** shows or hides dimensions and constraints.
* A **dimension** (``ASSEMBLY.dimension``, measured by the kernel's ``assembly/annotations.py``) is drawn as
  extension lines, a dimension line with an arrow at each end and a tag with its value over its name: a distance
  beside the components it measures, a diameter across its circle, an angle as an arc. A target that holds shows
  its tolerance; one that does not turns red and shows the target.
* A **constraint** (``ASSEMBLY.constrain``) is a tag with its symbol (∥ ⊥ ◎ ≡ ⇋) and name just beside the two things
  it relates, with no leader: green while it holds, red when it does not. One nobody named (``parallel_2``,
  ``constraint_4``: ``model.constraint_named``) shows its symbol alone. Selected, it lights the two (and a symmetric
  one's mirror): a reference or datum as if selected, a part's face or edge over the part, a point of a part as a dot.
* An **anchor** (⚓) tags each component held at a position rather than by a joint: the grounded one (``⚓ name ·
  grounded``) and any the user allowed to be fixed (``ASSEMBLY.add(..., fixed=True)``, ``⚓ name · fixed``), over the
  top of its box. Shown with the dimensions.

Everything is drawn on the topmost layer (never hidden behind a part) and is redrawn from the components' current
placements, so a joint slider carries it along. Arrowheads keep their size on screen. OCCT never picks it: the viewer
finds a datum, reference, dimension or constraint under the cursor on the screen (``hit``: its tag, or near one of its
lines), before any part, since it is drawn over them. The one under the cursor is drawn in the hover colour, as a part
is; the selected ones (a click on it or its model tree row) in the pick colour.
"""

from __future__ import annotations

import logging
import math
import sys
from functools import cache
from typing import Any

from OCP.AIS import AIS_DisplayMode, AIS_InteractiveContext, AIS_Point, AIS_Shape, AIS_TextLabel
from OCP.Aspect import (
    Aspect_TODT_SUBTITLE,
    Aspect_TOL_DASH,
    Aspect_TOL_DOT,
    Aspect_TOL_DOTDASH,
    Aspect_TOL_SOLID,
)
from OCP.Bnd import Bnd_Box
from OCP.BRep import BRep_Builder
from OCP.BRepAdaptor import BRepAdaptor_Curve
from OCP.BRepBndLib import BRepBndLib
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeEdge, BRepBuilderAPI_MakePolygon
from OCP.collections import HArray1_uint8_t
from OCP.Font import Font_FA_Bold, Font_FA_Regular, Font_FontMgr, Font_StrictLevel_Aliases
from OCP.Geom import Geom_CartesianPoint
from OCP.GeomAbs import GeomAbs_Line
from OCP.gp import gp_Ax2, gp_Circ, gp_Dir, gp_Pnt, gp_Trsf
from OCP.Graphic3d import (
    Graphic3d_DisplayPriority,
    Graphic3d_TMF_ZoomPers,
    Graphic3d_TransformPers,
    Graphic3d_ZLayerId_Topmost,
    Graphic3d_ZLayerId_TopOSD,
)
from OCP.Prs3d import Prs3d_LineAspect, Prs3d_PointAspect
from OCP.Quantity import Quantity_Color, Quantity_TOC_RGB
from OCP.TCollection import TCollection_AsciiString, TCollection_ExtendedString
from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE
from OCP.TopExp import TopExp_Explorer
from OCP.TopLoc import TopLoc_Location
from OCP.TopoDS import TopoDS, TopoDS_Compound

from .annotation_keys import COLORS, REFERENCE_KIND, REFERENCE_KINDS, related_keys  # noqa: F401 - its users' names
from .theme import (
    ACCENT,
    CURRENT,
    FILL_HOVER,
    FILL_PICK,
    HOVER_WIDTH,
    LINE_HOVER,
    LINE_PICK,
    ON_ACCENT,
    PICK_WIDTH,
    lift,
    stronger,
)

log = logging.getLogger(__name__)


GLYPHS = "∥⊥◎≡⌀≠±°"  # what the tags write beyond plain Latin
EMPTY_SCENE = 200.0  # mm: the scene's size with no part (an empty project), so the primary planes are 25 mm half size
DOT_PX = 11  # a point's dot (a reference point, a line's ends, a datum point), in pixels at scale 1
ORIGIN_PX = 15  # the origin's ringed dot
_font: str | None = None


def _available(name: str) -> bool:
    """Probe without falling back to an arbitrary font or reporting a failed lookup."""
    manager = Font_FontMgr.GetInstance_s()
    return manager.FindFont(TCollection_AsciiString(name), Font_StrictLevel_Aliases, Font_FA_Regular, False) is not None


def has_glyphs(name: str, glyphs: str = GLYPHS) -> bool:
    """Whether the installed font ``name`` has every glyph in ``glyphs``."""
    from OCP.Font import Font_FTFont, Font_FTFontParams

    try:
        # FindAndCreate logs an error even for a strict lookup of an absent family.
        if not _available(name):
            return False
        font = Font_FTFont.FindAndCreate_s(name, Font_FA_Regular, Font_FTFontParams(), Font_StrictLevel_Aliases)
    except Exception:  # noqa: BLE001 - not installed
        return False
    return font is not None and all(font.HasSymbol(ch) for ch in glyphs)


def prepare_view_fonts() -> None:
    """Fill missing OCCT aliases before the cube or any labels are drawn.

    OCCT has its own short lists of families for serif (axes) and sans-serif
    (cube faces and Western fallback). Without a match it takes the first
    font it scanned, which on Omarchy is an icon font.
    """
    if not sys.platform.startswith("linux"):
        return
    from PySide6.QtGui import QFont, QFontInfo

    manager = Font_FontMgr.GetInstance_s()
    for alias in ("sans-serif", "serif", label_font()):
        if _available(alias):
            continue
        # Prefer a face with the annotation symbols for OCCT's Western fallback.
        families = (QFontInfo(QFont(alias)).family(), "DejaVu Sans", "Liberation Sans", "Noto Sans", "Adwaita Mono")
        available = [name for name in dict.fromkeys(families) if has_glyphs(name, "TOP FRONT RIGHT XYZ 0123456789")]
        if available:
            name = available[0]
            if alias == "sans-serif":
                name = next((f for f in available if has_glyphs(f)), name)
            manager.AddFontAlias(TCollection_AsciiString(alias), TCollection_AsciiString(name))


def label_font() -> str:
    """The tags' font. On Linux the theme's font: OCCT's fallback fills in what it lacks. On Windows OCCT's fallback
    has no font with ∥ or ◎ (nor do Arial and Segoe UI), so the first font with every glyph in ``GLYPHS``."""
    global _font
    if _font is None:
        _font = CURRENT.font[0] if CURRENT.font else "sans-serif"
        if sys.platform == "win32":
            for name in ("Segoe UI Symbol", "Segoe UI", "Arial"):
                if has_glyphs(name):
                    _font = name
                    break
    return _font


@cache
def _anchor_font() -> str:
    # The Western fallback can cover every dimension symbol but still lack the anchor.
    if (sys.platform.startswith("linux") and not has_glyphs(label_font(), "⚓")
            and not has_glyphs("sans-serif", "⚓") and has_glyphs("Noto Sans Symbols", "⚓grounded")):
        return "Noto Sans Symbols"
    return label_font()


ARROW = (11.0, 3.6)  # arrowhead length and half width, in pixels (zoom-persistent)
LINE_WIDTH = 1.5
DATUM_WIDTH = 2.0


def _color(value) -> Quantity_Color:
    """A theme colour: sRGB hex (the theme's ``annotation`` table) or linear RGB."""
    if isinstance(value, str):
        out = Quantity_Color()
        Quantity_Color.ColorFromHex_s(value, out)
        return out
    return Quantity_Color(value[0], value[1], value[2], Quantity_TOC_RGB)


def _pnt(v) -> gp_Pnt:
    return gp_Pnt(float(v[0]), float(v[1]), float(v[2]))


def _vec(v) -> list[float]:
    return [float(v[0]), float(v[1]), float(v[2])]


def _sub(a, b):
    return [a[0] - b[0], a[1] - b[1], a[2] - b[2]]


def _add(a, b):
    return [a[0] + b[0], a[1] + b[1], a[2] + b[2]]


def _mul(a, k: float):
    return [a[0] * k, a[1] * k, a[2] * k]


def _dot(a, b) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _cross(a, b):
    return [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]]


def _len(a) -> float:
    return math.sqrt(_dot(a, a))


def _unit(a):
    n = _len(a)
    return _mul(a, 1.0 / n) if n > 1e-12 else [0.0, 0.0, 1.0]


def _perp(d):
    """A unit direction square to ``d``."""
    return _unit(_cross(d, [0.0, 0.0, 1.0] if abs(d[2]) < 0.9 else [1.0, 0.0, 0.0]))


def _compound(edges) -> TopoDS_Compound:
    comp = TopoDS_Compound()
    builder = BRep_Builder()
    builder.MakeCompound(comp)
    for e in edges:
        builder.Add(comp, e)
    return comp


def _segment(a, b):
    return BRepBuilderAPI_MakeEdge(_pnt(a), _pnt(b)).Edge()


def _world(trsf: gp_Trsf, p) -> list[float]:
    q = _pnt(p).Transformed(trsf)
    return [q.X(), q.Y(), q.Z()]


def _world_dir(trsf: gp_Trsf, d) -> list[float]:
    q = gp_Dir(*_unit(_vec(d))).Transformed(trsf)
    return [q.X(), q.Y(), q.Z()]


def _box(shape, trsf: gp_Trsf | None = None) -> Bnd_Box:
    box = Bnd_Box()
    BRepBndLib.Add_s(shape.Moved(TopLoc_Location(trsf)) if trsf is not None else shape, box)
    return box


def _corners(box: Bnd_Box) -> list[list[float]]:
    if box.IsVoid():
        return []
    lo, hi = box.CornerMin(), box.CornerMax()
    return [[x, y, z] for x in (lo.X(), hi.X()) for y in (lo.Y(), hi.Y()) for z in (lo.Z(), hi.Z())]


def _diag(box: Bnd_Box) -> float:
    return 1.0 if box.IsVoid() else box.CornerMin().Distance(box.CornerMax())


def wire_segments(shape, trsf: gp_Trsf | None = None) -> list[tuple[tuple[float, float, float], ...]]:
    """A wire shape's lines as segments (a curve in short pieces), moved by ``trsf`` if given."""
    out = []
    explorer = TopExp_Explorer(shape, TopAbs_EDGE)
    while explorer.More():
        curve = BRepAdaptor_Curve(TopoDS.Edge(explorer.Current()))
        lo, hi = curve.FirstParameter(), curve.LastParameter()
        n = 1 if curve.GetType() == GeomAbs_Line else 24
        pts = []
        for i in range(n + 1):
            p = curve.Value(lo + (hi - lo) * i / n)
            if trsf is not None:
                p = p.Transformed(trsf)
            pts.append((p.X(), p.Y(), p.Z()))
        out.extend(zip(pts, pts[1:], strict=False))
        explorer.Next()
    return out


def segment_distance(a, b, p) -> float:
    """Distance on the screen from ``p`` to the segment ``a``-``b`` (pixels)."""
    ax, ay = float(a[0]), float(a[1])
    dx, dy = float(b[0]) - ax, float(b[1]) - ay
    span = dx * dx + dy * dy
    t = 0.0 if span < 1e-12 else max(0.0, min(1.0, ((p[0] - ax) * dx + (p[1] - ay) * dy) / span))
    return math.hypot(p[0] - (ax + t * dx), p[1] - (ay + t * dy))


_DISCS: dict[tuple[int, bool], HArray1_uint8_t] = {}


def disc(size: int, ring: bool = False) -> HArray1_uint8_t:
    """A marker's bitmap, ``size`` pixels square: a filled disc, or (``ring``) a circle round a smaller disc, as
    OCCT's user-defined marker takes it (rows of bits, the first bit the leftmost)."""
    key = (size, ring)
    if key not in _DISCS:
        row = (size + 7) // 8
        bits = HArray1_uint8_t(0, row * size - 1, 0)
        c, r = (size - 1) / 2.0, size / 2.0
        for y in range(size):
            for x in range(size):
                d = math.hypot(x - c, y - c)
                on = (r - 2.4 <= d <= r - 0.6 or d <= 0.3 * r) if ring else d <= r - 0.3
                if on:
                    i = y * row + x // 8
                    bits.SetValue(i, bits.Value(i) | (0x80 >> (x % 8)))
        _DISCS[key] = bits
    return _DISCS[key]


def label(kind: str, d: dict[str, Any]) -> str:
    """A dimension's or constraint's tag: the value (a reference dimension in brackets, a target's tolerance, a
    missed target with what it should be) or a constraint's symbol and name (an unnamed one's symbol alone)."""
    if kind == "constraint":
        from ..assembly.model import constraint_named

        symbol = d.get("symbol", "")
        text = f"{symbol} {d['name']}" if constraint_named(d["name"]) or not symbol else symbol
        if d.get("status") == "off":
            off = d.get("off") or {}
            bits = ([f"{off['mm']:.3g} mm"] if "mm" in off else []) + ([f"{off['deg']:.3g}°"] if "deg" in off else [])
            text += " off " + " ".join(bits)
        return text
    if d.get("status") == "draft":  # the Dimension tool's, before Enter adds it: what it shows as typed
        return d["text"]
    if d.get("status") == "error" or "text" not in d:
        return f"{d['name']} ?"
    text = d["text"]
    if d.get("status") == "reference":
        return f"({text})"
    tol = d.get("tol")
    unit = "°" if d.get("unit") == "deg" else ""
    if d.get("status") == "off":
        return f"{text} ≠ {d['target']:g}{unit} ±{tol:g}"
    return f"{text} ±{tol:g}{unit}" if tol else text


def tag_text(d: dict[str, Any]) -> str:
    """A dimension's whole tag: its value (``label``) over its name, so every dimension says which one it is."""
    value = label("dimension", d)
    if not d.get("name"):  # a Show me's dimension the agent did not label: the value alone
        return value
    return value if value == f"{d['name']} ?" else f"{value}\n{d['name']}"


class Annotations:
    """What one viewer draws for datums, dimensions and constraints. ``items`` are the viewer's scene items by
    instance name (placement, shape, datums); ``data`` the assembly's ``annotations``."""

    def __init__(self, context: AIS_InteractiveContext, scale: float = 1.0):
        self.context = context
        self.scale = scale
        self.visible = True  # dimensions and constraints (the view bar's Dimensions)
        self.references_visible = True  # datums, reference geometry and the primary planes (the view bar's Reference)
        self.reference_kinds = dict.fromkeys(REFERENCE_KINDS, True)  # each kind of them (the Reference ▾ menu)
        self.primary_planes = False  # the primary planes: the app's viewport draws them, render_view does not
        self.hidden: set[str] = set()  # what the user hid one at a time (their keys, ``app/visibility.py``)
        self.primary_half = 0.0  # a primary plane's half size as drawn (the tools pick within the same squares)
        # the Point, Axis, Plane or Line tool's locked plane (a primary plane's name, or its sketch plane, a basis): the
        # other primary planes hide, leaving their traces on it
        self.primary_only: Any = None
        self.items: dict[str, Any] = {}
        self.isolated_placements: dict[str, gp_Trsf] = {}  # other ends of relations across isolated bodies
        self.data: dict[str, Any] = {}
        self.datum_ais: list[tuple[str, Any]] = []  # (instance, presentation): moved with their instance
        self.ais: list[Any] = []  # dimensions and constraints: rebuilt when a component moves
        self.drawn: dict[str, list[str]] = {"datums": [], "references": [], "primary": [], "dimensions": [],
                                            "constraints": [], "anchors": [], "targets": []}  # for tests
        self.tags: list[dict[str, Any]] = []  # each datum's, reference's, dimension's and constraint's tag
        # each one's lines on the screen's terms: world segments, which ``hit`` projects
        self.segments: dict[str, list[tuple[tuple[float, float, float], tuple[float, float, float]]]] = {}
        # the primary planes' outlines, drawn behind the parts: they take a click only where no part is (``hit_behind``)
        self.behind: dict[str, list[tuple[tuple[float, float, float], tuple[float, float, float]]]] = {}
        self._key: str | None = None  # the datum, reference, dimension or constraint being drawn
        # selected: "datum:<instance>/<name>", "reference:<name>", "dimension:<name>", "constraint:<name>": pick colour
        self.picked: list[str] = []
        self.hovered: str | None = None  # the one under the cursor: hover colour
        self._related: set[str] = set()  # the datums and references a selected constraint relates: pick colour too
        # what relates to the selected component (``related_keys``): one step stronger, as under the cursor
        self.part_related: set[str] = set()
        self.moving: dict[str, list[float]] = {}  # a dimension's tag being dragged: its name and the world point
        self.editing: dict[str, Any] | None = None  # a dimension's value typed on its tag: {"name", "edit": ValueEdit}

    # ------------------------------------------------------------------ state
    def set_items(self, items: dict[str, Any]) -> None:
        self.items = items
        self.draw()

    def set_data(self, data: dict[str, Any] | None) -> None:
        self.data = data or {}
        self.moving = {}  # a dragged dimension's new place is saved in what came now
        self.draw()

    def shows(self, kind: str) -> bool:
        """Whether reference geometry of this kind is drawn (and picked): the view bar's Reference and its menu's
        item for the kind. ``kind``: a ``REFERENCE_KINDS`` key or a reference's own kind (point, axis, plane, line)."""
        return self.references_visible and self.reference_kinds.get(REFERENCE_KIND.get(kind, kind), True)

    def set_visible(self, on: bool) -> None:
        self.visible = on
        self.draw()

    @property
    def selected(self) -> str | None:
        """The last one selected (Delete deletes it), or None."""
        return self.picked[-1] if self.picked else None

    def select(self, key: str | None) -> None:
        """Draw this one alone (its key) in the pick colour; None: none."""
        if self.set_picked([key] if key else []):
            self.draw()

    # The viewer draws again after these (hidden in a diff). No callback is kept here: one would tie this object and
    # the viewer's core in a cycle, freed late by the garbage collector with another window's OpenGL context current.
    def set_picked(self, keys: list[str]) -> bool:
        """Draw these (their keys) in the pick colour at the next ``draw``; whether that changed anything."""
        keys = list(dict.fromkeys(k for k in keys if k))
        if keys == self.picked:
            return False
        self.picked = keys
        return True

    def set_part_related(self, keys) -> bool:
        """Draw these (``related_keys``: what relates to the selected component) one step stronger at the next
        ``draw``, as under the cursor; whether that changed anything."""
        keys = {self.chain_key(k) for k in keys if k}
        if keys == self.part_related:
            return False
        self.part_related = keys
        return True

    def set_hover(self, key: str | None) -> bool:
        """Draw this one (its key) in the hover colour at the next ``draw``; None: none. Whether that changed it."""
        if key == self.hovered:
            return False
        self.hovered = key
        return True

    def _state(self) -> str | None:
        """How the one being drawn shows: "pick" (selected), "hover" (under the cursor) or None."""
        if self._key is None:
            return None
        if self._key in self.picked or self._key in {self.chain_key(k) for k in self.picked}:
            return "pick"
        if self._key in self._related:  # what a selected constraint relates
            return "pick"
        if self._key in (self.hovered, self.chain_key(self.hovered)) or self._key in self.part_related:
            return "hover"
        return None

    def _accent(self, color, fg, bg) -> tuple:
        """The colours of the one being drawn (line, tag text, tag fill): its own, a little stronger when it is
        selected or under the cursor (``theme.stronger``)."""
        state = self._state()
        if state is None:
            return color, fg, bg
        line, fill = (LINE_PICK, FILL_PICK) if state == "pick" else (LINE_HOVER, FILL_HOVER)
        return stronger(color, line), stronger(fg, line), None if bg is None else stronger(bg, fill)

    def clear(self) -> None:
        for _inst, ais in self.datum_ais:
            self.context.Remove(ais, False)
        for ais in self.ais:
            self.context.Remove(ais, False)
        self.datum_ais, self.ais = [], []
        self.drawn = {"datums": [], "references": [], "primary": [], "dimensions": [], "constraints": [], "anchors": [],
                      "targets": []}
        self.tags = []
        self.segments = {}
        self.behind = {}

    def draw(self, hidden: bool = False) -> None:
        """Draw everything again (``hidden``: a diff is showing, draw nothing)."""
        self.clear()
        if hidden:
            return
        self._related = self.related()
        size = self._scene_size()
        self._spots = []  # where tags are: a dimension or badge placed later keeps clear of them
        if self.references_visible:
            for name, item in self.items.items() if self.shows("datums") else ():
                for dname, fr in sorted((getattr(item, "datums", None) or {}).items()):
                    if f"datum:{name}/{dname}" in self.hidden:
                        continue
                    self._key = f"datum:{name}/{dname}"
                    try:
                        self._datum(name, item, dname, fr)
                    except Exception:  # noqa: BLE001 - a datum that cannot be drawn is left out, never an error
                        log.warning("cannot draw datum %s/%s", name, dname, exc_info=True)
                        continue
                    finally:
                        self._key = None
                    self.drawn["datums"].append(f"{name}/{dname}")
            self.place_datums()
            self._references(size)
        if self.visible:
            self._relations(size)
            self._anchors(size)

    def moved(self) -> None:
        """The components moved (a joint slider): draw everything again where they are now."""
        self.draw()

    def place_datums(self) -> None:
        for name, ais in self.datum_ais:
            item = self.items.get(name)
            if item is not None:
                self.context.SetLocation(ais, TopLoc_Location(item.trsf()))

    # -------------------------------------------------------------- drawing
    def _scene_size(self) -> float:
        """The model's size (its diagonal), what datums, references and the primary planes are drawn to. With no
        part (an empty project), what the reference geometry spans from the origin, never under ``EMPTY_SCENE``: the
        primary planes, the origin and a first point show at a size to work at."""
        box = self._boxes(self.items)
        if not box.IsVoid():
            return max(_diag(box), 1.0)
        pts = [[0.0, 0.0, 0.0]]
        for r in self.data.get("references") or []:
            pts += [p for p in [r.get("origin"), *(r.get("ends") or [])] if p]
        span = max((math.dist(p, q) for p in pts for q in pts), default=0.0)
        return max(span, EMPTY_SCENE)

    def _show(self, ais, *, wire: bool = True, instance: str | None = None) -> None:
        # lines on the topmost layer (over the parts); tags above them on the OSD layer, so no line crosses a value
        ais.SetZLayer(Graphic3d_ZLayerId_Topmost if wire else Graphic3d_ZLayerId_TopOSD)
        self.context.Display(ais, AIS_DisplayMode.AIS_WireFrame.value if wire else 0, -1, False)  # text: mode 0
        self.context.Deactivate(ais)
        if instance is None:
            self.ais.append(ais)
        else:
            self.datum_ais.append((instance, ais))

    def _lines(self, edges, color, width: float = LINE_WIDTH, style=Aspect_TOL_SOLID, instance: str | None = None):
        if self._key:
            self._record(edges, instance)
            state = self._state()
            width += PICK_WIDTH if state == "pick" else HOVER_WIDTH if state == "hover" else 0.0
        ais = AIS_Shape(_compound(edges))
        c = _color(color)
        ais.SetColor(c)
        ais.SetWidth(width)
        ais.Attributes().SetWireAspect(Prs3d_LineAspect(c, style, width))
        self._show(ais, instance=instance)
        return ais

    def _vertex(self, p, color, size: float = DOT_PX, instance: str | None = None, ring: bool = False):
        """A point as a dot (``ring``: a ringed dot), the same size on screen at any zoom, over the parts. It takes a
        click near it like a line does (``hit``)."""
        if self._key:
            item = self.items.get(instance) if instance else None
            w = _world(item.trsf(), _vec(p)) if item is not None else _vec(p)
            self.segments.setdefault(self._key, []).append((tuple(w), tuple(w)))
            if self._state() == "hover":
                size += 2
        px = max(5, int(round(size * self.scale)))
        px += 1 - px % 2  # odd: the dot sits on its pixel
        ais = AIS_Point(Geom_CartesianPoint(_pnt(p)))
        ais.Attributes().SetPointAspect(Prs3d_PointAspect(_color(color), px, px, disc(px, ring)))
        self._show(ais, instance=instance)
        return ais

    def _tag(self, text: str, at, fg, bg, instance: str | None = None, bold: bool = True, centre: bool = False,
             font: str | None = None):
        from OCP.Graphic3d import Graphic3d_HTA_CENTER, Graphic3d_VTA_CENTER

        ais = AIS_TextLabel()
        if centre:
            ais.SetHJustification(Graphic3d_HTA_CENTER)
            ais.SetVJustification(Graphic3d_VTA_CENTER)
        ais.SetText(TCollection_ExtendedString(f" {text} ", True))
        ais.SetPosition(_pnt(at))
        ais.SetHeight(max(12.0, 13.5 * self.scale))
        ais.SetFont(font or label_font())
        ais.SetDisplayType(Aspect_TODT_SUBTITLE)
        ais.SetColor(_color(fg))
        ais.SetColorSubTitle(_color(bg))
        if bold:
            ais.SetFontAspect(Font_FA_Bold)
        self._show(ais, wire=False, instance=instance)
        if self._key and instance is None:
            self.tags.append({"key": self._key, "at": list(at), "text": f" {text} ", "centre": centre,
                              "height": max(12.0, 13.5 * self.scale)})
        return ais

    def _record(self, edges, instance: str | None) -> None:
        """Keep the lines of the one being drawn as world segments (a curve in short pieces), for ``hit``."""
        item = self.items.get(instance) if instance else None
        out = self.segments.setdefault(self._key, [])
        for shape in edges:
            out.extend(wire_segments(shape, item.trsf() if item is not None else None))

    def hit(self, view, x: float, y: float, slop: float) -> tuple[float, str] | None:
        """What is under (x, y), physical pixels: a tag (distance 0), else the nearest line within ``slop`` pixels, as
        (distance, key); None: nothing."""
        key = self.tag_at(view, x, y)
        if key:
            return 0.0, key
        best: tuple[float, str] | None = None
        for key, segments in self.segments.items():
            for a, b in segments:
                d = segment_distance(view.Convert(*a), view.Convert(*b), (x, y))
                if d <= slop and (best is None or d < best[0]):
                    best = (d, key)
        return best

    def hit_behind(self, view, x: float, y: float, slop: float) -> tuple[float, str] | None:
        """A primary plane's outline near (x, y): asked only where no part is under the cursor (they are drawn
        behind the parts)."""
        best: tuple[float, str] | None = None
        for key, segments in self.behind.items():
            for a, b in segments:
                d = segment_distance(view.Convert(*a), view.Convert(*b), (x, y))
                if d <= slop and (best is None or d < best[0]):
                    best = (d, key)
        return best

    def tag_at(self, view, x: float, y: float, pad: float = 4.0) -> str | None:
        """The one whose tag is under (x, y), physical pixels: ``datum:<instance>/<name>``, ``reference:<name>``,
        ``dimension:<name>`` or ``constraint:<name>``. A tag's box is estimated from its text (the label is drawn by
        OCCT)."""
        best = None
        for t in self.tags:
            px, py = view.Convert(*t["at"])
            lines = t["text"].split("\n")
            h = t["height"] * len(lines) * 1.25
            w = max(len(line) for line in lines) * t["height"] * 0.62
            x0, y0 = (px - w / 2, py - h / 2) if t["centre"] else (px, py - h)
            if x0 - pad <= x <= x0 + w + pad and y0 - pad <= y <= y0 + h + pad:
                d = abs(x - (x0 + w / 2)) + abs(y - (y0 + h / 2))
                if best is None or d < best[0]:
                    best = (d, t["key"])
        return best[1] if best else None

    def _arrow(self, tip, direction, color) -> None:
        """A filled arrowhead (a slim cone, unlit) at ``tip`` pointing along ``direction``, the same size on screen at
        any zoom."""
        from OCP.BRepPrimAPI import BRepPrimAPI_MakeCone
        from OCP.Graphic3d import Graphic3d_TypeOfShadingModel_Unlit

        d = _unit(direction)
        length, half = ARROW[0] * self.scale, ARROW[1] * self.scale
        base = _mul(d, -length)  # zoom-persistent: built about the anchor (the origin), the tip at the origin
        cone = BRepPrimAPI_MakeCone(gp_Ax2(_pnt(base), gp_Dir(*d)), half, 0.0, length).Shape()
        ais = AIS_Shape(cone)
        c = _color(color)
        ais.SetColor(c)
        drawer = ais.Attributes()
        drawer.SetFaceBoundaryDraw(False)
        drawer.ShadingAspect().Aspect().SetShadingModel(Graphic3d_TypeOfShadingModel_Unlit)
        drawer.ShadingAspect().SetColor(c)
        ais.SetTransformPersistence(Graphic3d_TransformPers(Graphic3d_TMF_ZoomPers, _pnt(tip)))
        ais.SetZLayer(Graphic3d_ZLayerId_Topmost)
        self.context.Display(ais, AIS_DisplayMode.AIS_Shaded.value, -1, False)
        self.context.Deactivate(ais)
        self.ais.append(ais)

    def _local_box(self, shape) -> Bnd_Box:
        cache = self.__dict__.setdefault("_boxes_cache", {})
        key = id(shape)
        if key not in cache or cache[key][0] is not shape:
            if len(cache) > 256:
                cache.clear()
            cache[key] = (shape, _box(shape))
        return cache[key][1]

    # ---------------------------------------------------------------- datums
    def _datum(self, instance: str, item, name: str, fr: dict[str, Any]) -> None:
        o, z = _vec(fr["origin"]), _unit(_vec(fr["z"]))
        x = _unit(_vec(fr.get("x") or _perp(z)))
        box = self._local_box(item.shape)
        corners = _corners(box)
        diag = _diag(box)
        kind = fr.get("kind")
        color, fg, bg = self._accent(COLORS["datum"], COLORS["datum_text"], COLORS["datum_fill"])
        text = name.replace("_", " ")
        if kind == "axis":
            s = [_dot(_sub(c, o), z) for c in corners] or [0.0]
            lo, hi = min(s), max(s)
            over = 0.12 * max(hi - lo, 1.0) + 0.03 * diag
            a, b = _add(o, _mul(z, lo - over)), _add(o, _mul(z, hi + over))
            self._lines([_segment(a, b)], color, DATUM_WIDTH, Aspect_TOL_DOTDASH, instance)
            at = _world(item.trsf(), b)
            self._spots.append(at)
            self._tag(text, at, fg, bg)
        elif kind == "plane":
            y = _unit(_cross(z, x))
            h = 0.16 * diag
            pts = [_add(o, _add(_mul(x, sx * h), _mul(y, sy * h))) for sx, sy in ((-1, -1), (1, -1), (1, 1), (-1, 1))]
            poly = BRepBuilderAPI_MakePolygon()
            for p in pts:
                poly.Add(_pnt(p))
            poly.Close()
            self._lines([poly.Wire()], color, LINE_WIDTH, Aspect_TOL_DASH, instance)
            at = _world(item.trsf(), pts[2])
            self._spots.append(at)
            self._tag(text, at, fg, bg)
        else:  # a point: a dot
            h = 0.015 * diag
            self._vertex(o, color, instance=instance)
            at = _world(item.trsf(), _add(o, _mul(_unit(_add(x, _unit(_cross(z, x)))), h)))
            self._spots.append(at)
            self._tag(text, at, fg, bg)

    # ---------------------------------------------------- dimensions, constraints
    def _placement(self, inst: str) -> gp_Trsf | None:
        item = self.items.get(inst)
        return item.trsf() if item is not None else self.isolated_placements.get(inst)

    def _anchor(self, anchor) -> list[float] | None:
        inst, p = anchor
        if inst == "":  # the assembly's reference geometry: world coordinates
            return _vec(p)
        placement = self._placement(inst)
        return _world(placement, p) if placement is not None else None

    def _local_dir(self, inst: str, d) -> list[float] | None:
        if inst == "":
            return _unit(_vec(d))
        placement = self._placement(inst)
        return _world_dir(placement, d) if placement is not None else None

    def _boxes(self, instances) -> Bnd_Box:
        box = Bnd_Box()
        for inst in instances:
            item = self.items.get(inst)
            if item is not None:
                local = self._local_box(item.shape)
                if not local.IsVoid():
                    box.Add(local.Transformed(item.trsf()))
        return box

    def _spot(self, p, step, size: float) -> list[float]:
        """``p``, or moved along ``step`` until it is clear of the tags already placed (two constraints on the same
        pair of things would otherwise share one spot)."""
        spots = self.__dict__.setdefault("_spots", [])
        for _ in range(12):
            if all(_len(_sub(p, q)) > 0.035 * size for q in spots):
                break
            p = _add(p, _mul(_unit(step), 0.05 * size))
        spots.append(p)
        return p

    def _relations(self, size: float) -> None:
        for d in self.data.get("dimensions") or []:
            self._key = f"dimension:{d.get('name')}"
            if self._key in self.hidden:
                continue
            try:
                if self._dimension(d, size):
                    self.drawn["dimensions"].append(d["name"])
            except Exception:  # noqa: BLE001 - drawn only
                log.warning("cannot draw dimension %s", d.get("name"), exc_info=True)
        for c in self.data.get("constraints") or []:
            if c.get("joins_chain") and c.get("status") == "ok":
                continue  # a chain's own joint: the chain is drawn as one line (one that fails still shows)
            self._key = f"constraint:{c.get('name')}"
            if self._key in self.hidden:
                continue
            try:
                if self._constraint(c, size):
                    self.drawn["constraints"].append(c["name"])
            except Exception:  # noqa: BLE001 - drawn only
                log.warning("cannot draw constraint %s", c.get("name"), exc_info=True)
        self._key = None

    def _anchors(self, size: float) -> None:
        """⚓ over each component held at a position: the grounded one and any fixed=True."""
        self._key = None  # not a dimension's tag: no menu
        for a in self.data.get("anchors") or []:
            name = a.get("instance") or ""
            box = self._boxes([name])
            if box.IsVoid():
                continue
            lo, hi = box.CornerMin(), box.CornerMax()
            at = self._spot([(lo.X() + hi.X()) / 2, (lo.Y() + hi.Y()) / 2, hi.Z() + 0.02 * size], [0, 0, 1],
                            size)
            grounded = a.get("how") == "ground"
            fg = COLORS["ok_text"] if grounded else COLORS["anchor_text"]
            bg = COLORS["dimension_fill"] if grounded else COLORS["anchor_fill"]
            self._tag(f"⚓ {name.replace('_', ' ')} · {'grounded' if grounded else 'fixed'}", at, fg, bg,
                      font=_anchor_font())
            self.drawn["anchors"].append(name)

    def _status_colors(self, status: str | None) -> tuple:
        if status in ("off", "error"):
            return self._accent(COLORS["off"], COLORS["off_text"], COLORS["off_fill"])
        return self._accent(COLORS["dimension"], COLORS["dimension_text"], COLORS["dimension_fill"])

    def _offset_dir(self, a, b, d: dict[str, Any], instances) -> list[float]:
        """Which side of the line ``a``-``b`` the dimension line goes: along the measured axes when given, else the
        world axis most square to the line, away from the middle of what it measures."""
        line = _unit(_sub(b, a))
        if d.get("along") and d.get("along_instance"):
            u = self._local_dir(d["along_instance"], d["along"])
            if u is not None:
                u = _sub(u, _mul(line, _dot(u, line)))
                if _len(u) > 1e-6:
                    return _unit(u)
        box = self._boxes(instances)
        mid = _mul(_add(a, b), 0.5)
        centre = mid
        if not box.IsVoid():
            lo, hi = box.CornerMin(), box.CornerMax()
            centre = [(lo.X() + hi.X()) / 2, (lo.Y() + hi.Y()) / 2, (lo.Z() + hi.Z()) / 2]
        best = None
        for cand in ([0.0, 0.0, 1.0], [0.0, 1.0, 0.0], [1.0, 0.0, 0.0]):
            u = _sub(cand, _mul(line, _dot(cand, line)))
            if _len(u) > 0.5:
                best = _unit(u)
                break
        best = best or _perp(line)
        away = _sub(mid, centre)
        return best if _dot(away, best) >= 0 else _mul(best, -1.0)

    def place_of(self, d: dict[str, Any]) -> list[float] | None:
        """Where a dimension's value sits, in world coordinates: the drag in progress (``moving``), else its saved
        place (``at=``, the kernel's ``place``), else None (Gusset's own place)."""
        if d.get("name") in self.moving:
            return list(self.moving[d["name"]])
        return self._anchor(d["place"]) if d.get("place") else None

    def _dimension(self, d: dict[str, Any], size: float) -> bool:
        if self.editing and d.get("name") == self.editing["name"] and "text" in d:  # its value typed on its tag
            edit = self.editing["edit"]
            prefix = "⌀" if d.get("kind") == "diameter" else "R" if d.get("kind") == "radius" else ""
            d = {**d, "status": "draft", "text": edit.shown(prefix),
                 "editing": "selected" if edit.selected else "typing"}
        anchors = [self._anchor(a) for a in d.get("anchors") or []]
        if len(anchors) != 2 or any(p is None for p in anchors):
            return False
        color, fg, bg = self._status_colors(d.get("status"))
        if d.get("editing"):  # the Dimension tool's value being typed: the tag in the accent, as a field with focus
            # the measured value selected (typing replaces it): the accent behind it; typing: the accent's text
            fg, bg = (ON_ACCENT, ACCENT) if d.get("editing") == "selected" else (ACCENT, COLORS["dimension_fill"])
        text = tag_text(d)
        gap = 0.08 * size
        place = self.place_of(d)
        if place is not None:
            return self._placed(d, anchors, place, size, color, fg, bg, text)
        if d.get("kind") in ("diameter", "radius"):
            a, b = anchors
            span = _sub(b, a)
            radial = _unit(span) if _len(span) > 1e-9 else _perp([0.0, 0.0, 1.0])
            out = _add(b, _mul(radial, 1.5 * gap))
            self._lines([_segment(a, b), _segment(b, out)], color)
            self._arrow(b, radial, color)
            if d["kind"] == "diameter":
                self._arrow(a, _mul(radial, -1.0), color)
            self._tag(text, out, fg, bg)
            return True
        if d.get("kind") == "angle" and d.get("vertex") and d.get("dirs"):
            inst = d["vertex"][0]
            v = self._anchor(d["vertex"])
            da, db = (self._local_dir(inst, x) for x in d["dirs"])
            if v is None or da is None or db is None:
                return False
            r = 0.18 * size
            theta = math.acos(max(-1.0, min(1.0, _dot(_unit(da), _unit(db)))))
            if theta < 1e-4:
                self._tag(text, _add(v, _mul(_unit(da), r)), fg, bg)
                return True
            n = _unit(_cross(da, db))
            circ = gp_Circ(gp_Ax2(_pnt(v), gp_Dir(*n), gp_Dir(*_unit(da))), r)
            arc = BRepBuilderAPI_MakeEdge(circ, 0.0, theta).Edge()
            ends = [_add(v, _mul(_unit(da), r)), _add(v, _mul(_unit(db), r))]
            self._lines([arc, _segment(v, ends[0]), _segment(v, ends[1])], color)
            tangent_b = _unit(_cross(n, _unit(db)))
            self._arrow(ends[1], tangent_b, color)
            self._arrow(ends[0], _mul(_unit(_cross(n, _unit(da))), -1.0), color)
            mid = _unit(_add(_unit(da), _unit(db)))
            self._tag(text, _add(v, _mul(mid, r * 1.1)), fg, bg)
            return True
        a, b = anchors
        length = _len(_sub(b, a))
        insts = {x[0] for x in d.get("anchors") or []}
        if length < 1e-9:
            self._tag(text, a, fg, bg)
            return True
        u = self._offset_dir(a, b, d, insts)
        box = self._boxes(insts)
        corners = _corners(box)
        reach = max([_dot(_sub(c, a), u) for c in corners] + [0.0])
        off = reach + gap
        spots = self.__dict__.setdefault("_spots", [])
        for _ in range(12):  # a second dimension between the same things goes further out, as on a drawing
            centre = _mul(_add(_add(a, _mul(u, off)), _add(b, _mul(u, off))), 0.5)
            if all(_len(_sub(centre, q)) > 0.08 * size for q in spots):
                break
            off += 1.6 * gap
        spots.append(centre)
        a2, b2 = _add(a, _mul(u, off)), _add(b, _mul(u, off))
        ext = _mul(u, 0.35 * gap)
        line = _unit(_sub(b, a))
        # extension lines start a little outside the components (as on a drawing), not at the measured points
        start = max(0.0, reach - 0.25 * gap)
        self._lines([_segment(_add(a, _mul(u, start)), _add(a2, ext)), _segment(_add(b, _mul(u, start)), _add(b2, ext)),
                     _segment(a2, b2)], color)
        self._arrow(a2, _mul(line, -1.0), color)
        self._arrow(b2, line, color)
        self._tag(text, _mul(_add(a2, b2), 0.5), fg, bg, centre=True)
        return True

    def _placed(self, d: dict[str, Any], anchors, place, size: float, color, fg, bg, text: str) -> bool:
        """A dimension drawn where the user put it (``place``, world): a distance's dimension line through it (square
        to what it measures, its extension lines out to it, the line run on to a value set beyond them), a diameter's
        or radius's line across the circle towards it with a leader, an angle's arc at its distance from the vertex."""
        gap = 0.08 * size
        kind = d.get("kind")
        if kind in ("diameter", "radius"):
            a, b = anchors
            c = _mul(_add(a, b), 0.5) if kind == "diameter" else a
            r = _len(_sub(b, a)) / (2.0 if kind == "diameter" else 1.0)
            axis = self._local_dir(d["center"][0], d["axis"]) if d.get("center") and d.get("axis") else None
            rel = _sub(place, c)
            if axis is not None:  # the circle slides along its axis to the place (a round face's, anywhere on it)
                c = _add(c, _mul(axis, _dot(rel, axis)))
                rel = _sub(place, c)
            radial = _unit(rel) if _len(rel) > 1e-9 else _unit(_sub(b, a)) if _len(_sub(b, a)) > 1e-9 else [1.0, 0, 0]
            far = _add(c, _mul(radial, r))
            near = _sub(c, _mul(radial, r)) if kind == "diameter" else c
            tip = _add(c, rel) if _len(rel) > r else far
            self._lines([_segment(near, far)] + ([_segment(far, tip)] if _len(_sub(tip, far)) > 1e-9 else []), color)
            self._arrow(far, radial, color)
            if kind == "diameter":
                self._arrow(near, _mul(radial, -1.0), color)
            self._tag(text, tip, fg, bg, centre=True)
            return True
        if kind == "angle" and d.get("vertex") and d.get("dirs"):
            inst = d["vertex"][0]
            v = self._anchor(d["vertex"])
            da, db = (self._local_dir(inst, x) for x in d["dirs"])
            if v is None or da is None or db is None:
                return False
            r = max(_len(_sub(place, v)), 0.02 * size)
            theta = math.acos(max(-1.0, min(1.0, _dot(_unit(da), _unit(db)))))
            mid = _unit(_add(_unit(da), _unit(db))) if theta < math.pi - 1e-6 else _perp(da)
            if theta < 1e-4:
                self._tag(text, _add(v, _mul(_unit(da), r)), fg, bg, centre=True)
                return True
            n = _unit(_cross(da, db))
            circ = gp_Circ(gp_Ax2(_pnt(v), gp_Dir(*n), gp_Dir(*_unit(da))), r)
            arc = BRepBuilderAPI_MakeEdge(circ, 0.0, theta).Edge()
            ends = [_add(v, _mul(_unit(da), r)), _add(v, _mul(_unit(db), r))]
            self._lines([arc, _segment(v, ends[0]), _segment(v, ends[1])], color)
            self._arrow(ends[1], _unit(_cross(n, _unit(db))), color)
            self._arrow(ends[0], _mul(_unit(_cross(n, _unit(da))), -1.0), color)
            rel = _sub(place, v)
            rel = _sub(rel, _mul(n, _dot(rel, n)))  # the value on the arc's circle, towards the place
            self._tag(text, _add(v, _mul(_unit(rel) if _len(rel) > 1e-9 else mid, r)), fg, bg, centre=True)
            return True
        a, b = anchors
        length = _len(_sub(b, a))
        if length < 1e-9:
            self._tag(text, place, fg, bg, centre=True)
            return True
        line = _unit(_sub(b, a))
        rel = _sub(place, a)
        t = _dot(rel, line)
        w = _sub(rel, _mul(line, t))  # the dimension line's offset from what it measures
        a2, b2 = _add(a, w), _add(b, w)
        at = _add(a2, _mul(line, t))
        edges = [_segment(a2, b2)]
        if _len(w) > 1e-9:
            u = _unit(w)
            ext = _mul(u, min(0.35 * gap, 0.5 * _len(w) + 0.35 * gap))
            start = _mul(u, min(0.1 * gap, 0.5 * _len(w)))  # a small gap at the measured point, as on a drawing
            edges += [_segment(_add(a, start), _add(a2, ext)), _segment(_add(b, start), _add(b2, ext))]
        if t < 0:
            edges.append(_segment(a2, at))
        elif t > length:
            edges.append(_segment(b2, at))
        self._lines(edges, color)
        self._arrow(a2, _mul(line, -1.0), color)
        self._arrow(b2, line, color)
        self._tag(text, at, fg, bg, centre=True)
        return True

    def _constraint(self, c: dict[str, Any], size: float) -> bool:
        anchors = [self._anchor(a) for a in c.get("anchors") or []]
        if len(anchors) != 2 or any(p is None for p in anchors):
            return False
        a, b = anchors
        held = c.get("status") == "ok"
        color = COLORS["ok"] if held else COLORS["off"]
        fg = COLORS["ok_text"] if held else COLORS["off_text"]
        bg = COLORS["dimension_fill"] if held else COLORS["off_fill"]
        color, fg, bg = self._accent(color, fg, bg)
        mid = _mul(_add(a, b), 0.5)
        insts = {x[0] for x in c.get("anchors") or []}
        span = _sub(b, a)
        u = self._offset_dir(a, b, {}, insts) if _len(span) > 1e-6 else self._beside()
        on = self._anchor(c["mirror"]) if c.get("mirror") else None
        # a symmetric one sits on its mirror, between the two it mirrors; the others just beside their two refs, with
        # no leader: a click on it lights the two (``related``, ``_targets``)
        badge = self._spot(on if on is not None else _add(mid, _mul(u, 0.03 * size)), u, size)
        if self._state() == "pick":
            self._targets(c, anchors, color)
        self._tag(label("constraint", c), badge, fg, bg, centre=True)
        return True

    def _beside(self) -> list[float]:
        """Where a badge goes from a point that both its refs share (a coincident): up and to the side in the locked
        sketch plane, seen square-on; otherwise along (1, 1, 1), which no primary view looks straight down, so the
        badge never sits over the point's dot."""
        locked = self._locked()
        if locked is not None:
            return _unit(_add(locked["u"], locked["v"]))
        return _unit([1.0, 1.0, 1.0])

    def _locked(self) -> dict[str, Any] | None:
        """The tool's locked sketch plane as a basis, or None."""
        from ..assembly.references import PRIMARY, primary_basis

        po = self.primary_only
        if isinstance(po, dict):
            return po
        return primary_basis(po) if po in PRIMARY else None

    def _targets(self, c: dict[str, Any], anchors: list[list[float]], color) -> None:
        """A selected constraint's elements on its parts, in its colour (its references and datums are lit as
        selected: ``related``): a face as a tint over its part, an edge as a wide line, and a point of a part (a
        vertex, a point of an edge, a frame or origin) as a dot where the constraint takes it."""
        from ..geometry import indexed_map

        key, self._key = self._key, None  # drawn only: no click lands on them
        try:
            for i, t in enumerate(c.get("targets") or []):
                inst, kind = t.get("instance") or "", t.get("kind")
                item = self.items.get(inst)
                if kind == "reference" or item is None or self._annotation_key(t) is not None:
                    continue
                if kind in ("face", "edge") and not t.get("point") and item.shape is not None:
                    m = indexed_map(item.shape, TopAbs_FACE if kind == "face" else TopAbs_EDGE)
                    index = int(t.get("index") or 0)
                    if 1 <= index <= m.Extent():
                        self._overlay(m.FindKey(index), item, color, face=kind == "face")
                        self.drawn["targets"].append(f"{inst}/{kind}/{index}")
                        continue
                p = anchors[i] if i < len(anchors) else None
                if p is not None:
                    self._vertex(p, color, DOT_PX + 2)
                    self.drawn["targets"].append(f"{inst}/{kind}" + (f"/{t['name']}" if t.get("name") else ""))
        finally:
            self._key = key

    def _overlay(self, shape, item, color, face: bool) -> None:
        """A face or edge of a part drawn over everything in ``color``: a face tinted, an edge wide."""
        from OCP.Graphic3d import Graphic3d_TypeOfShadingModel_Unlit

        ais = AIS_Shape(shape)
        ais.SetLocalTransformation(item.trsf())
        c = _color(color)
        ais.SetColor(c)
        if face:
            drawer = ais.Attributes()
            drawer.ShadingAspect().Aspect().SetShadingModel(Graphic3d_TypeOfShadingModel_Unlit)
            drawer.ShadingAspect().SetColor(c)
            drawer.SetFaceBoundaryDraw(True)
            drawer.SetFaceBoundaryAspect(Prs3d_LineAspect(c, Aspect_TOL_SOLID, DATUM_WIDTH))
            ais.SetTransparency(0.55)
        else:
            ais.SetWidth(DATUM_WIDTH + PICK_WIDTH + 1.0)
            ais.Attributes().SetWireAspect(Prs3d_LineAspect(c, Aspect_TOL_SOLID, DATUM_WIDTH + PICK_WIDTH + 1.0))
        ais.SetZLayer(Graphic3d_ZLayerId_Topmost)
        self.context.Display(ais, AIS_DisplayMode.AIS_Shaded.value if face else AIS_DisplayMode.AIS_WireFrame.value,
                             -1, False)
        self.context.Deactivate(ais)
        self.ais.append(ais)

    def _annotation_key(self, t: dict[str, Any]) -> str | None:
        """The key the viewport draws a constraint's element under, if it draws it: a reference (a line's start or
        end its own; a line's middle the line), a primary plane, the origin, or a component's datum."""
        kind, name = t.get("kind"), t.get("name") or ""
        if kind == "reference" and name:
            at = t.get("at")
            return self.chain_key(f"reference:{name}" + (f"/{at}" if at in ("start", "end") else ""))
        if kind == "frame" and name:
            item = self.items.get(t.get("instance") or "")
            if name in (getattr(item, "datums", None) or {}):
                return f"datum:{t['instance']}/{name}"
        return None

    def related(self) -> set[str]:
        """The datums and references the selected constraints relate: drawn as selected too."""
        out: set[str] = set()
        for c in self.data.get("constraints") or []:
            if f"constraint:{c.get('name')}" in self.picked:
                out.update(k for k in map(self._annotation_key, c.get("targets") or []) if k)
        return out

    # ------------------------------------------------- reference geometry
    def primary_size(self, size: float | None = None) -> float:
        """A primary plane's half size: small beside the model (an eighth of its size), never under 10 mm."""
        return max(0.125 * (self._scene_size() if size is None else size), 10.0)

    def _references(self, size: float) -> None:
        """The assembly's own points, axes, planes and lines (world coordinates), each chain of lines as one, and
        the primary planes."""
        refs = self.data.get("references") or []
        by_name = {r.get("name"): r for r in refs}
        done: set[str] = set()
        for r in refs:
            name = r.get("name")
            if name in done or not self.shows(r.get("kind", "")):
                continue
            group = [by_name[n] for n in r.get("chain") or [name] if n in by_name] or [r]
            done.update(g.get("name") for g in group)
            if f"reference:{group[0].get('name')}" in self.hidden:
                continue
            self._key = f"reference:{group[0].get('name')}"
            try:
                self._reference_group(group, size)
            except Exception:  # noqa: BLE001 - drawn only
                log.warning("cannot draw reference %s", name, exc_info=True)
                continue
            finally:
                self._key = None
            self.drawn["references"].extend(g["name"] for g in group)
        self.primary_half = self.primary_size(size)
        if self.primary_planes and self.shows("primary"):
            self._primary(self.primary_half)

    def chain_key(self, key: str | None) -> str | None:
        """A reference line's key as the viewport selects it: its chain's (``reference:<first line>``), else as it
        is. A line's end (``reference:line_2/end``) stays its own."""
        if not key or not key.startswith("reference:") or "/" in key:
            return key
        name = key.split(":", 1)[1]
        r = next((r for r in self.data.get("references") or [] if r.get("name") == name), None)
        chain = (r or {}).get("chain")
        return f"reference:{chain[0]}" if chain else key

    def chain_lines(self, key: str) -> list[dict[str, Any]]:
        """The reference lines of a chain's key (one line's alone)."""
        name = (self.chain_key(key) or "").split(":", 1)[-1]
        refs = self.data.get("references") or []
        r = next((r for r in refs if r.get("name") == name), None)
        if r is None:
            return []
        names = r.get("chain") or [name]
        return [x for n in names for x in refs if x.get("name") == n]

    def plane_center(self, fr: dict[str, Any]) -> list[float]:
        """Where a reference plane's square is centred: its origin (the world origin's foot on it), or for a plane on a
        part's face, a datum or another reference plane (not Top, Front or Right), the model's middle moved onto it,
        so it shows over the part it was drawn from."""
        o = _vec(fr["origin"])
        if fr.get("on") is None or isinstance(fr.get("on"), str):
            return o
        box = self._boxes(self.items)
        if box.IsVoid():
            return o
        lo, hi = box.CornerMin(), box.CornerMax()
        c = [(lo.X() + hi.X()) / 2, (lo.Y() + hi.Y()) / 2, (lo.Z() + hi.Z()) / 2]
        z = _unit(_vec(fr["z"]))
        return _sub(c, _mul(z, _dot(_sub(c, o), z)))

    def reference_edges(self, fr: dict[str, Any], size: float) -> tuple[list[Any], Any, list[float]]:
        """How a reference is drawn: its edges, their line style and where its tag goes (world). An axis runs across
        the model's extent along it, a plane is a square the size of a primary plane, a line its segment; a point has
        no edges (it is a dot, as a line's ends are)."""
        o, z = _vec(fr["origin"]), _unit(_vec(fr["z"]))
        x = _unit(_vec(fr.get("x") or _perp(z)))
        y = _unit(_cross(z, x))
        kind = fr.get("kind")
        if kind == "axis":
            corners = _corners(self._boxes(self.items)) or [o]
            reach = self.primary_size(size)  # at least across a primary plane: a model flat across it still shows it
            s = [_dot(_sub(c, o), z) for c in corners] + [-reach, reach]
            lo, hi = min(s), max(s)
            over = 0.12 * max(hi - lo, 1.0) + 0.03 * size
            a, b = _add(o, _mul(z, lo - over)), _add(o, _mul(z, hi + over))
            return [_segment(a, b)], Aspect_TOL_DOTDASH, b
        if kind == "plane":
            h = self.primary_size(size)
            o = self.plane_center(fr)
            pts = [_add(o, _add(_mul(x, sx * h), _mul(y, sy * h))) for sx, sy in ((-1, -1), (1, -1), (1, 1), (-1, 1))]
            poly = BRepBuilderAPI_MakePolygon()
            for p in pts:
                poly.Add(_pnt(p))
            poly.Close()
            return [poly.Wire()], Aspect_TOL_DASH, pts[2]
        if kind == "line" and fr.get("ends"):
            a, b = _vec(fr["ends"][0]), _vec(fr["ends"][1])
            edges = [_segment(a, b)] if _len(_sub(b, a)) > 1e-9 else []
            # its tag two thirds along: a point held at its middle (``midpoint``) keeps its own tag in view
            return edges, Aspect_TOL_SOLID, _add(a, _mul(_sub(b, a), 2.0 / 3.0))
        return [], Aspect_TOL_SOLID, _add(o, _mul(_unit(_add(x, y)), 0.015 * size))

    def _reference_group(self, group: list[dict[str, Any]], size: float) -> None:
        """A reference (or a chain of lines, as one) where the solver put it, in its own line style whether it floats
        or not (a line solid, never dotted; an axis dot-dash, a plane dashed); a point and a line's ends as dots. A
        named one has a tag saying how many degrees of freedom are left (``pivot · 2 DOF``) or ``fixed``; an unnamed
        one has none."""
        from ..assembly.references import named

        color, fg, bg = self._accent(COLORS["datum"], COLORS["datum_text"], COLORS["datum_fill"])
        at = None
        for r in group:
            edges, style, spot = self.reference_edges(r, size)
            if edges:
                self._lines(edges, color, LINE_WIDTH if r.get("kind") == "plane" else DATUM_WIDTH, style)
            if r.get("kind") == "point":
                self._vertex(r["origin"], color)
            for p in r.get("ends") or [] if r.get("kind") == "line" else []:
                self._vertex(p, color)
            at = at or spot
        name = next((r["name"] for r in group if named(r.get("name", ""))), None)
        if name is not None:
            free = group[0].get("chain_free", group[0].get("free")) if len(group) > 1 else group[0].get("free")
            free = int(free or 0)
            text = name.replace("_", " ")
            if all(r.get("status") in ("free", "fixed") for r in group):
                text += f" · {free} DOF" if free else " · fixed"  # a chain's: its lines' freedom together
            self._tag(text, at, fg, bg)
        if any(r.get("kind") == "line" and r.get("ends") for r in group):
            self._line_ends(group)

    def _line_ends(self, group: list[dict[str, Any]]) -> None:
        """A line's start or end selected on its own (``reference:line_1/end``, a point a constraint can take), or
        under the cursor: its dot, larger, in the pick or hover colour."""
        key = self._key
        try:
            for r in group:
                for at, p in zip(("start", "end"), r.get("ends") or [], strict=False):
                    self._key = f"reference:{r['name']}/{at}"
                    if self._state() is None:
                        continue
                    color, _fg, _bg = self._accent(COLORS["datum"], COLORS["datum_text"], COLORS["datum_fill"])
                    self._vertex(p, color, DOT_PX + 4)
        finally:
            self._key = key

    def _primary(self, h: float) -> None:
        """The primary planes at the origin: a faint square each, behind the parts (depth-tested, not on top), with
        a small dim name; and the origin, a ringed dot where they meet with its name (the Dimension tool picks it,
        ``ref:origin``). Each is selected like a reference (``reference:top``, ``reference:origin``): by its name or
        its outline (the dot), drawn over the parts in the pick or hover colour."""
        from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace
        from OCP.Graphic3d import Graphic3d_TypeOfShadingModel_Unlit

        from ..assembly.references import AXES, PRIMARY

        locked = self._locked()
        for on, p in PRIMARY.items():
            if f"reference:{on}" in self.hidden:
                continue  # the user hid it: no plane, and no trace on a locked one either
            if locked is not None and on != locked["key"]:
                self._trace(on, h)  # hidden while a tool's plane is locked: only its trace on that plane
                continue
            self._key = f"reference:{on}"
            try:
                state = self._state()
                line, text, _bg = self._accent(COLORS["primary"], COLORS["primary_text"], None)
                color = _color(line)
                u, v = AXES[p["u"]], AXES[p["v"]]
                pts = [_add(_mul(u, su * h), _mul(v, sv * h)) for su, sv in ((-1, -1), (1, -1), (1, 1), (-1, 1))]
                poly = BRepBuilderAPI_MakePolygon()
                for q in pts:
                    poly.Add(_pnt(q))
                poly.Close()
                face = AIS_Shape(BRepBuilderAPI_MakeFace(poly.Wire(), True).Face())
                # lit, its fill is lifted toward white in both themes (toward black it would blot out the light one)
                fill = COLORS["primary"] if state is None else lift(COLORS["primary"], LINE_PICK if state == "pick"
                                                                    else LINE_HOVER)
                face.SetColor(_color(fill))  # makes the shading aspect
                drawer = face.Attributes()
                drawer.SetFaceBoundaryDraw(True)
                drawer.SetFaceBoundaryAspect(Prs3d_LineAspect(color, Aspect_TOL_SOLID, 1.0))
                drawer.ShadingAspect().Aspect().SetShadingModel(Graphic3d_TypeOfShadingModel_Unlit)
                face.SetTransparency(0.82 if state is None else 0.7)
                self.context.Display(face, AIS_DisplayMode.AIS_Shaded.value, -1, False)
                self.context.Deactivate(face)
                self.ais.append(face)
                if state is None:  # its outline, behind the parts, is where a click on no part selects it
                    self.behind[self._key] = wire_segments(poly.Wire(), None)
                else:  # selected or under the cursor: its outline over the parts too
                    self._lines([poly.Wire()], line, DATUM_WIDTH)
                at = _add(pts[2], _mul(_unit(_add(u, v)), 0.04 * h))
                height = max(10.0, 11.0 * self.scale)
                self._label(p["label"], at, text, height)
                self.tags.append({"key": self._key, "at": list(at), "text": p["label"], "centre": False,
                                  "height": height})
            finally:
                self._key = None
            self.drawn["primary"].append(on)
        self._origin(h)

    def _trace(self, on: str, h: float) -> None:
        """A primary plane hidden while another is locked (a tool's sketch plane): the line where it cuts the
        locked one, dotted and dim across the locked square, its name at the end. The tools snap to it."""
        from ..assembly.references import PRIMARY

        locked = self._locked()
        n, m = locked["n"], PRIMARY[on]["n"]
        if _len(_cross(n, m)) < 1e-9:
            return  # parallel to the locked plane (a face parallel to it): no trace
        d = _unit(_cross(n, m))
        if locked["key"] in PRIMARY:  # both through the origin: across the locked square
            mid, reach = [0.0, 0.0, 0.0], 1.25 * h
        else:  # a point on both, beside the locked face's centre, across the face
            c = locked.get("center") or locked["origin"]
            w = _unit(_cross(d, n))
            wm = _dot(w, m)
            if abs(wm) < 1e-12:
                return
            base = _add(c, _mul(w, -_dot(c, m) / wm))
            mid = _add(base, _mul(d, _dot(_sub(c, base), d)))
            reach = 1.25 * max(h, float(locked.get("half") or 0.0))
        if d[0] + d[1] + d[2] < 0:
            d = _mul(d, -1.0)
        a, b = _add(mid, _mul(d, -reach)), _add(mid, _mul(d, reach))
        self._lines([_segment(a, b)], COLORS["primary_text"], 1.0, Aspect_TOL_DOT)
        self._label(PRIMARY[on]["label"], _add(b, _mul(d, 0.04 * h)), COLORS["primary_text"],
                    max(10.0, 11.0 * self.scale))
        self.drawn["primary"].append(f"trace:{on}")

    def _label(self, text: str, at, color: str, height: float, top: bool = False) -> None:
        """A plain name (no box), as the primary planes and the origin are named."""
        name = AIS_TextLabel()
        name.SetText(TCollection_ExtendedString(text, True))
        name.SetPosition(_pnt(at))
        name.SetHeight(height)
        name.SetFont(label_font())
        name.SetColor(_color(color))
        if top:
            name.SetZLayer(Graphic3d_ZLayerId_TopOSD)
        self.context.Display(name, 0, -1, False)
        if not top:
            # Keep the depth-tested plane names after the ground and its grid, even
            # when a render removes and restores them in a different order.
            self.context.SetDisplayPriority(name, Graphic3d_DisplayPriority.Graphic3d_DisplayPriority_Above1)
        self.context.Deactivate(name)
        self.ais.append(name)

    def _origin(self, h: float) -> None:
        """The origin: a ringed dot over everything (it is under the planes' faces), in the primary planes' colour
        and a little stronger, its name beside it."""
        from ..assembly.references import ORIGIN

        if f"reference:{ORIGIN}" in self.hidden:
            return
        self._key = f"reference:{ORIGIN}"
        try:
            line, text, _bg = self._accent(COLORS["primary_text"], COLORS["primary_text"], None)
            self._vertex([0.0, 0.0, 0.0], line, ORIGIN_PX, ring=True)
            at = _mul(_unit([1.0, -1.0, -1.0]), 0.25 * h)
            height = max(10.0, 11.0 * self.scale)
            self._label("Origin", at, text, height, top=True)
            self.tags.append({"key": self._key, "at": list(at), "text": "Origin", "centre": False, "height": height})
        finally:
            self._key = None
        self.drawn["primary"].append(ORIGIN)

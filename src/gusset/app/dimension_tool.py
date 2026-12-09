"""The Dimension tool: the user adds dimensions and constraints by picking in the viewport. OCP and Qt only.

With the tool on (the main toolbar's **Dimension**, D), the cursor snaps to what it is near on the face or edge
under it: a **vertex**, an edge's **midpoint**, a circle's **centre**, or a cylinder's or circle's **axis**, besides
the face or edge itself and the components' datums (an axis or point datum near the cursor; any datum from the model
tree's REFERENCES section). The snap shows as a marker, and the face or edge it is on as an outline, in the part's own
colour a little brighter (a datum's in its own). The first pick stays (a little brighter still, and wider); with the
second, the Dimension bar shows what the two measure now (a
distance, or an angle), the constraints that hold between them, a Driving / Variable switch, the value, tolerance and
name. One round face or edge gives its diameter. The bar stays while the tool is on (it says what to pick), so the
viewport keeps its size between picks.

The Measure tool (the main toolbar's **Measure**, R) picks the same way and only shows what the picks measure (the
Measure bar, and a dashed line with the value in the viewport): it saves nothing.

Add writes the dimension or constraint straight into assembly.py as one undoable step (``add_dimension``,
``add_constraint``): a dimension never changes geometry (design.md, "Datums, dimensions and constraints"). A
driving dimension is a target every model change must keep; a variable one only measures.
"""

from __future__ import annotations

import math
import weakref
from typing import Any

from OCP.AIS import AIS_DisplayMode, AIS_InteractiveContext, AIS_Shape, AIS_TextLabel
from OCP.Aspect import Aspect_TODT_SUBTITLE, Aspect_TOL_DASH, Aspect_TOL_DOTDASH, Aspect_TOL_SOLID
from OCP.BRep import BRep_Tool
from OCP.BRepAdaptor import BRepAdaptor_Curve
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeEdge, BRepBuilderAPI_MakePolygon
from OCP.GeomAbs import GeomAbs_Circle
from OCP.gp import gp_Ax2, gp_Circ, gp_Dir, gp_Pnt, gp_Trsf
from OCP.Graphic3d import (
    Graphic3d_TMF_ZoomRotatePers,
    Graphic3d_TransformPers,
    Graphic3d_ZLayerId_Topmost,
    Graphic3d_ZLayerId_TopOSD,
)
from OCP.Prs3d import Prs3d_LineAspect
from OCP.TCollection import TCollection_ExtendedString
from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE, TopAbs_VERTEX
from OCP.TopExp import TopExp
from OCP.TopLoc import TopLoc_Location
from OCP.TopoDS import TopoDS
from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (
    QButtonGroup,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QToolButton,
    QWidget,
)

from .. import topology
from ..assembly import pose
from ..assembly.frames import FrameError, ref_frame
from ..assembly.measure import SYMBOLS, Simple, pair_offer, symmetric_pair, what_fits
from ..geometry import indexed_map
from .annotations import COLORS, _color, _compound, _pnt, label_font
from .theme import (
    ACCENT,
    ACCENT_TINT,
    FILL_PICK,
    LINE_HOVER,
    LINE_PICK,
    MUTE,
    ON_ACCENT,
    PICK_WIDTH,
    SNAP_LIFT,
    SNAP_PICK_LIFT,
    lift,
    stronger,
)

SNAP_PX = 12  # how near (logical pixels) the cursor must be to a vertex, midpoint, centre or datum to snap to it
MARK_PX = 7.0  # a snap marker's half size, in logical pixels
PRIORITY = {"vertex": 0, "center": 1, "datum": 1, "mid": 2}  # among points equally near
SYMBOL = SYMBOLS
TOPABS = {"face": TopAbs_FACE, "edge": TopAbs_EDGE, "vertex": TopAbs_VERTEX}


# ------------------------------------------------------------------------------------- candidates
def _xyz(p) -> list[float]:
    return [p.X(), p.Y(), p.Z()]


def edge_points(edge) -> list[tuple[str, str | None, list[float]]]:
    """The points to snap to on an edge (in the shape's own coordinates): ``("mid", "mid", p)`` its midpoint (not on
    a whole circle) and ``("center", "center", p)`` a circle's or arc's centre."""
    out: list[tuple[str, str | None, list[float]]] = []
    c = BRepAdaptor_Curve(TopoDS.Edge(edge))
    a, b = c.FirstParameter(), c.LastParameter()
    closed = BRep_Tool.IsClosed_s(TopoDS.Edge(edge)) or c.IsClosed()
    if c.GetType() == GeomAbs_Circle:
        out.append(("center", "center", _xyz(c.Circle().Location())))
    if not closed and math.isfinite(a) and math.isfinite(b):
        out.append(("mid", "mid", _xyz(c.Value((a + b) / 2))))
    return out


def line_ends(edge, trsf: gp_Trsf | None = None) -> list[list[float]] | None:
    """A straight edge's two ends (placed by ``trsf``), or None (any other edge): the kernel measures a part's
    straight edge as a line with these ends too (``assembly.annotations.element``)."""
    from OCP.GeomAbs import GeomAbs_Line

    c = BRepAdaptor_Curve(TopoDS.Edge(edge))
    a, b = c.FirstParameter(), c.LastParameter()
    if c.GetType() != GeomAbs_Line or not (math.isfinite(a) and math.isfinite(b)):
        return None
    pts = [c.Value(a), c.Value(b)]
    if trsf is not None:
        pts = [p.Transformed(trsf) for p in pts]
    return [_xyz(p) for p in pts]


def shape_maps(shape) -> dict[str, Any]:
    """A shape's face, edge and vertex maps (``indexed_map``), as the references number them."""
    return {k: indexed_map(shape, t) for k, t in TOPABS.items()}


def candidates(shape, topo: str, index: int, maps: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """The points the cursor can snap to on face or edge ``index`` of ``shape`` (a component's own shape): its
    vertices, its edges' midpoints and circles' centres. Each ``{"marker", "topology", "index", "point", "local"}``:
    a vertex is ``topology`` vertex; a midpoint or centre is a point (``point``) on an edge."""
    maps = maps or shape_maps(shape)
    sub = maps[topo].FindKey(index)
    vmap, emap = maps["vertex"], maps["edge"]
    edges = [sub] if topo == "edge" else [indexed_map(sub, TopAbs_EDGE).FindKey(i)
                                         for i in range(1, indexed_map(sub, TopAbs_EDGE).Extent() + 1)]
    out: list[dict[str, Any]] = []
    seen: set[tuple] = set()
    for e in edges:
        if BRep_Tool.Degenerated_s(TopoDS.Edge(e)):
            continue
        ei = emap.FindIndex(e)
        for v in (TopExp.FirstVertex_s(TopoDS.Edge(e)), TopExp.LastVertex_s(TopoDS.Edge(e))):
            vi = vmap.FindIndex(v)
            if vi and ("v", vi) not in seen:
                seen.add(("v", vi))
                out.append({"marker": "vertex", "topology": "vertex", "index": vi, "point": None,
                            "local": _xyz(BRep_Tool.Pnt_s(v))})
        for marker, at, p in edge_points(e):
            if ei and ("e", ei, at) not in seen:
                seen.add(("e", ei, at))
                out.append({"marker": marker, "topology": "edge", "index": ei, "point": at, "local": p})
    return out


def choose(points: list[tuple[float, float, str]], x: float, y: float, radius: float) -> int | None:
    """The index of the screen point ``(px, py, marker)`` nearest ``(x, y)`` within ``radius``; a vertex before a
    centre before a midpoint when they are about as near."""
    best, key = None, None
    for i, (px, py, marker) in enumerate(points):
        d = math.hypot(px - x, py - y)
        if d > radius:
            continue
        k = (round(d / 3.0), PRIORITY.get(marker, 3), d)
        if key is None or k < key:
            best, key = i, k
    return best


def seg_distance(x: float, y: float, a: tuple[float, float], b: tuple[float, float]) -> float:
    """Pixels from (x, y) to the segment a-b."""
    ax, ay = a
    bx, by = b
    dx, dy = bx - ax, by - ay
    n = dx * dx + dy * dy
    t = 0.0 if n < 1e-9 else max(0.0, min(1.0, ((x - ax) * dx + (y - ay) * dy) / n))
    return math.hypot(x - (ax + t * dx), y - (ay + t * dy))


def outline_edges(sub, topo: str, trsf: gp_Trsf) -> list[Any]:
    """The edges that outline a face (its boundary) or an edge (itself), placed where the component is: what the
    snap and the picks draw so the user sees which face or edge they are on."""
    loc = TopLoc_Location(trsf)
    if topo == "edge":
        return [sub.Moved(loc)]
    emap = indexed_map(sub, TopAbs_EDGE)
    return [emap.FindKey(i).Moved(loc) for i in range(1, emap.Extent() + 1)
            if not BRep_Tool.Degenerated_s(TopoDS.Edge(emap.FindKey(i)))]


def world_frame(trsf: gp_Trsf, fr: dict[str, Any]) -> dict[str, Any]:
    kind = fr.get("kind", "frame")
    return pose.trsf_frame(pose.mul(trsf, pose.frame_trsf(fr)), "point" if kind == "frame" else kind)


def describe(target: dict[str, Any]) -> str:
    """A pick in words: ``axle · centre of edge 3``, ``swingarm · pivot (datum)``, ``axle · axis of face 1``."""
    comp = target["component"]
    marker = target.get("marker")
    if target["topology"] == "reference":
        from ..assembly.references import BUILTIN, label

        return label(target["name"], target.get("at")) + ("" if target["name"] in BUILTIN else " (reference)")
    if target["topology"] == "datum":
        return f"{comp} · {target['name']} (datum)"
    if marker == "axis":
        return f"{comp} · axis of {target['topology']} {target['index']}"
    return topology.label(target)


def ref_of(target: dict[str, Any]) -> dict[str, Any]:
    """The reference ``add_dimension`` and ``add_constraint`` take for a pick."""
    if target["topology"] == "reference":
        return {"reference": target["name"], **({"at": target["at"]} if target.get("at") else {})}
    if target["topology"] == "datum":
        return {"component": target["component"], "frame": target["name"]}
    out = {"component": target["component"], "topology": target["topology"], "index": target["index"]}
    if target.get("point"):
        out["point"] = target["point"]
    return out


def element(target: dict[str, Any]) -> Simple:
    el = target["element"]
    return Simple(el["kind"], list(el["p"]), list(el["d"]), describe(target), el.get("ends"))


def next_name(prefix: str, used: set[str]) -> str:
    n = 1
    while f"{prefix}_{n}" in used:
        n += 1
    return f"{prefix}_{n}"


def offer(picks: list[dict[str, Any]], tol: dict[str, float], moving: dict[str, int] | None = None) -> dict[str, Any]:
    """What the bar offers for the picks: one round pick its diameter; two picks a distance or an angle and the
    constraints that hold between them now (``assembly.measure.what_fits``); every constraint of the pair when the
    solver can move one of them (``constrain.movable``; ``moving``: the components with freedom left)."""
    if len(picks) == 1:
        r = picks[0].get("radius")
        if r:
            return {"dimension": {"kind": "diameter", "value": 2 * r, "unit": "mm"}, "constraints": []}
        if picks[0].get("length") is not None:  # a reference line alone: its length
            return {"dimension": {"kind": "length", "value": picks[0]["length"], "unit": "mm"}, "constraints": []}
        return {}
    a, b = element(picks[0]), element(picks[1])
    out = what_fits(a, b, tol["parallel"], tol["constraint_distance"], tol["constraint_angle"])
    from .constrain import movable

    if any(movable(p, moving) for p in picks):
        # a reference or component the solver moves: every constraint of the pair, as the selection bar offers them
        out["options"] = pair_offer(a, b, tol["parallel"], tol["constraint_distance"], tol["constraint_angle"],
                                    True)["constraints"]
    if symmetric_pair(a, b):  # Symmetric…: a third pick, the plane, axis or line they mirror about
        out["symmetric"] = {"kind": "symmetric", "label": "Symmetric…", "symbol": SYMBOLS["symmetric"]}
    return out


def tolerances() -> dict[str, float]:
    from ..processes import data

    return {k: float(v) for k, v in data.load("annotations")["tolerance"].items()}


def fmt(value: float, unit: str) -> str:
    text = f"{value:.3f}".rstrip("0").rstrip(".")
    return f"{text}°" if unit == "deg" else f"{text} mm"


# ------------------------------------------------------------------------------------------ snapping
class Snapper:
    """Finds what the cursor snaps to in a ``ViewerCore`` and draws the markers (``SnapLayer``)."""

    def __init__(self, core) -> None:
        # a weak reference: the core owns the snapper, and a cycle would free the core's OpenGL view at the garbage
        # collector's whim (inside another window's redraw)
        self._core = weakref.ref(core)
        self.layer = SnapLayer(core.context, core.scale, base_of(core))
        self.hover: dict[str, Any] | None = None
        self.hover_at: tuple[int, int] | None = None  # where the hover was found (physical pixels)
        self.picks: list[dict[str, Any]] = []
        self.mirror = False  # Symmetric…: the next pick is a third, the mirror
        self.preview: dict[str, Any] | None = None  # {"points": [pa, pb], "text"}
        self._maps: dict[int, tuple[Any, dict[str, Any]]] = {}  # id(shape) -> (shape, its maps): hover is per move

    def maps(self, shape) -> dict[str, Any]:
        hit = self._maps.get(id(shape))
        if hit is None or hit[0] is not shape:
            if len(self._maps) > 32:
                self._maps.clear()
            hit = self._maps[id(shape)] = (shape, shape_maps(shape))
        return hit[1]

    @property
    def core(self):
        return self._core()

    def _px(self, world) -> tuple[float, float]:
        x, y = self.core.view.Convert(float(world[0]), float(world[1]), float(world[2]))
        return float(x), float(y)

    def snap(self, x: int, y: int) -> dict[str, Any] | None:
        """What a click at (x, y) (physical pixels) would pick, or None."""
        core = self.core
        radius = SNAP_PX * core.scale
        core.ensure_selection()
        core.context.MoveTo(x, y, core.view, True)
        hit = None
        if core.context.HasDetected() and core.context.HasDetectedShape():
            interactive = core.context.DetectedInteractive()
            name = core._name_of(interactive) if interactive is not None else None
            sub = core.context.DetectedShape()
            item = core.items.get(name) if name else None
            if item is not None and not item.flat and sub.ShapeType() in (TopAbs_FACE, TopAbs_EDGE):
                topo = "face" if sub.ShapeType() == TopAbs_FACE else "edge"
                index, _local = topology.local_subshape(item.shape, sub, TOPABS[topo], item.trsf())
                if index:
                    hit = self._on(name, item, topo, index, x, y, radius)
        from .reference_tool import plane_under, reference_near

        near = [t for t in (self._datum_near(x, y, radius, True), reference_near(core, x, y, radius, self._px, True))
                if t]
        datum = min(near, key=lambda t: t[0])[1] if near else None  # the nearer of a part's datum and a reference
        # a datum near the cursor before a plain face or edge; a point, or a round face's axis (its diameter too), first,
        # except that a datum or reference point drawn under the cursor wins over a round face's axis
        point = datum is not None and datum["element"]["kind"] == "point"
        if datum is not None and (hit is None or hit.get("marker") in ("face", "edge") or
                                  (point and hit.get("marker") == "axis")):
            return datum
        # a reference or primary plane where the cursor is on no part
        return hit if hit is not None else plane_under(core, x, y)

    def _on(self, name: str, item, topo: str, index: int, x: int, y: int, radius: float) -> dict[str, Any] | None:
        trsf = item.trsf()
        maps = self.maps(item.shape)
        cands = candidates(item.shape, topo, index, maps)
        pts = []
        for c in cands:
            w = _xyz(_pnt(c["local"]).Transformed(trsf))
            c["world"] = w
            px, py = self._px(w)
            pts.append((px, py, c["marker"]))
        i = choose(pts, x, y, radius)
        if i is not None:
            c = cands[i]
            return {"component": name, "topology": c["topology"], "index": c["index"], "point": c["point"],
                    "marker": c["marker"], "world": c["world"], "outline": outline_edges(maps[topo].FindKey(index), topo,
                                                                                         trsf),
                    "element": {"kind": "point", "p": c["world"], "d": [0.0, 0.0, 1.0]}}
        return self.part_target(name, topo, index)

    def part_target(self, name: str, topo: str, index: int) -> dict[str, Any] | None:
        """Face, edge or vertex ``index`` of the scene's ``name`` as a pick (its world element: a plane, a round
        face's or edge's axis, a straight edge's line with its two ends, a vertex's point), or None (gone, or nothing
        to measure, such as a free-form face)."""
        item = self.core.items.get(name)
        if item is None or item.flat:
            return None
        trsf = item.trsf()
        maps = self.maps(item.shape)
        if not 1 <= index <= maps[topo].Extent():
            return None
        sub = maps[topo].FindKey(index)
        if topo == "vertex":
            w = _xyz(BRep_Tool.Pnt_s(TopoDS.Vertex(sub)).Transformed(trsf))
            return {"component": name, "topology": "vertex", "index": index, "point": None, "marker": "vertex",
                    "world": w, "element": {"kind": "point", "p": w, "d": [0.0, 0.0, 1.0]}}
        outline = outline_edges(sub, topo, trsf)
        try:
            fr = ref_frame(sub, topo)
        except FrameError:
            return None
        world = world_frame(trsf, fr)
        sig = (topology.face_signature(sub) if topo == "face" else topology.edge_signature(sub))
        out = {"component": name, "topology": topo, "index": index, "point": None,
               "marker": "axis" if fr["kind"] == "axis" and sig.get("type") != "line" else topo,
               "world": world["origin"], "element": {"kind": world["kind"], "p": world["origin"], "d": world["z"]},
               "outline": outline}
        ends = line_ends(sub, trsf) if topo == "edge" else None
        if ends:  # a straight edge is a line: its ends (Midpoint, Collinear, Equal length)
            out["element"]["ends"] = ends
        if sig.get("radius") and sig.get("type") in ("cylinder", "circle"):
            out["radius"] = sig["radius"]
        if out["marker"] == "axis":
            out["axis"] = self._axis_span(item, world)
        return out

    def _axis_span(self, item, world) -> list[list[float]]:
        """The ends of the axis line to draw: across the component, a little past it."""
        from .annotations import _box, _corners

        o, d = world["origin"], world["z"]
        ts = [sum((c[k] - o[k]) * d[k] for k in range(3)) for c in _corners(_box(item.shape, item.trsf()))] or [0, 1]
        lo, hi = min(ts), max(ts)
        pad = 0.15 * (hi - lo) + 5.0
        return [[o[k] + (lo - pad) * d[k] for k in range(3)], [o[k] + (hi + pad) * d[k] for k in range(3)]]

    def _datum_near(self, x: int, y: int, radius: float, distance: bool = False):
        """An axis or point datum drawn near (x, y); with ``distance``, (its distance in pixels, it)."""
        best = None
        for name, item in self.core.items.items():
            if not item.instance:
                continue
            for dname, fr in (item.datums or {}).items():
                kind = fr.get("kind")
                if kind not in ("axis", "point"):
                    continue
                w = world_frame(item.trsf(), fr)
                if kind == "point":
                    d = math.dist(self._px(w["origin"]), (x, y))
                else:
                    span = self._axis_span(item, w)
                    d = seg_distance(x, y, self._px(span[0]), self._px(span[1]))
                if d <= radius and (best is None or d < best[0]):
                    best = (d, name, dname, kind, w)
        if best is None:
            return None
        d, name, dname, kind, w = best
        target = {"component": name, "topology": "datum", "name": dname, "marker": "datum", "world": w["origin"],
                  "element": {"kind": kind, "p": w["origin"], "d": w["z"]}}
        return (d, target) if distance else target

    def datum_target(self, instance: str, dname: str) -> dict[str, Any] | None:
        """A datum picked from the model tree (any kind, planes too)."""
        item = self.core.items.get(instance)
        fr = (item.datums or {}).get(dname) if item is not None else None
        if fr is None:
            return None
        w = world_frame(item.trsf(), fr)
        return {"component": instance, "topology": "datum", "name": dname, "marker": "datum", "world": w["origin"],
                "element": {"kind": w["kind"], "p": w["origin"], "d": w["z"]}}

    # ------------------------------------------------------------------- state
    def set_hover(self, target: dict[str, Any] | None, at: tuple[int, int] | None = None) -> None:
        self.hover, self.hover_at = target, at
        self.draw()

    def hover_near(self, x: int, y: int, slop: float) -> dict[str, Any] | None:
        """The hover target, when it was found within ``slop`` pixels of (x, y): a click there picks what the user
        sees outlined."""
        if self.hover is None or self.hover_at is None:
            return None
        return self.hover if math.dist(self.hover_at, (x, y)) <= slop else None

    def pick(self, target: dict[str, Any]) -> list[dict[str, Any]]:
        """Add a pick: a third pick starts over with it, except after Symmetric… (``mirror``): then it is the
        mirror."""
        if self.mirror and len(self.picks) == 2:
            if not any(_same(p, target) for p in self.picks):
                self.picks.append(target)
                self.mirror = False
            return list(self.picks)
        if len(self.picks) >= 2:
            self.picks = []
        if self.picks and _same(self.picks[0], target):
            return list(self.picks)
        self.picks.append(target)
        return list(self.picks)

    def clear(self) -> None:
        self.hover, self.hover_at, self.picks, self.preview, self.mirror = None, None, [], None, False
        self.draw()

    def draw(self) -> None:
        self.layer.draw(self.hover, self.picks, self.preview)


def _same(a: dict[str, Any], b: dict[str, Any]) -> bool:
    keys = ("component", "topology", "index", "point", "name")
    return all(a.get(k) == b.get(k) for k in keys)


def base_of(core):
    """What a snap on a part brightens: the finish colour of a scene instance of ``core`` (a weak reference, as the
    snapper holds its core)."""
    ref = weakref.ref(core)

    def color(name: str):
        c = ref()
        return None if c is None else c.base_color(name)

    return color


class SnapLayer:
    """The tool's markers on the topmost layer, never pickable: the snap and the picks, each in the colour of what it
    is on a little brighter (``tone``; a pick more so, and wider), and the live preview as the dimension will look. A
    point marker keeps its size and faces the screen: a vertex a square with a dot, a midpoint a triangle, a centre a
    circle with a cross, a datum a diamond; an axis is a chain line along it."""

    def __init__(self, context: AIS_InteractiveContext, scale: float = 1.0, base=None) -> None:
        self.context = context
        self.scale = scale
        self.base = base  # a scene instance's name -> its finish colour (``base_of``), or None
        self.ais: list[Any] = []
        self.drawn: list[str] = []  # for tests: "hover:vertex", "pick:axis", "preview"

    def tone(self, t: dict[str, Any] | None, pick: bool = False):
        """A snap's (or ``pick``'s) colour: the part it is on, lifted (``theme.lift``); a datum, or a point on no part
        (the Line tool's on a primary plane), in the datum colour a little stronger."""
        if t is not None and t.get("topology") != "datum" and t.get("component") and self.base is not None:
            base = self.base(t["component"])
            if base is not None:
                return lift(base, SNAP_PICK_LIFT if pick else SNAP_LIFT)
        return stronger(COLORS["datum"], LINE_PICK if pick else LINE_HOVER)

    def clear(self) -> None:
        for ais in self.ais:
            self.context.Remove(ais, False)
        self.ais, self.drawn = [], []

    def draw(self, hover, picks, preview) -> None:
        self.clear()
        for t in picks:
            self._target(t, self.tone(t, pick=True), "pick", PICK_WIDTH)
        if hover is not None and not any(_same(hover, p) for p in picks):
            self._target(hover, self.tone(hover), "hover")
        if preview and preview.get("points"):
            pa, pb = preview["points"]
            if math.dist(pa, pb) > 1e-6:
                self._lines([BRepBuilderAPI_MakeEdge(_pnt(pa), _pnt(pb)).Edge()], COLORS["dimension"], 1.5,
                            Aspect_TOL_DASH)
            self._tag(preview["text"], [(a + b) / 2 for a, b in zip(pa, pb, strict=True)])
            self.drawn.append("preview")

    def _target(self, t: dict[str, Any], color, role: str, wider: float = 0.0) -> None:
        marker = t.get("marker")
        if t.get("outline"):  # the face or edge the snap is on
            self._lines(t["outline"], color, (3.0 if marker == "edge" else 2.0) + wider)
            self.drawn.append(f"{role}-outline")
        if marker == "axis" and t.get("axis"):
            a, b = t["axis"]
            self._lines([BRepBuilderAPI_MakeEdge(_pnt(a), _pnt(b)).Edge()], color, 2.5 + wider, Aspect_TOL_DOTDASH)
        elif marker in ("vertex", "mid", "center", "datum"):
            self._glyph(marker, t["world"], color, wider)
        self.drawn.append(f"{role}:{marker}")

    def _lines(self, edges, color, width: float, style=Aspect_TOL_SOLID, pers=None):
        ais = AIS_Shape(_compound(edges))
        c = _color(color)
        ais.SetColor(c)
        ais.SetWidth(width)
        ais.Attributes().SetWireAspect(Prs3d_LineAspect(c, style, width))
        if pers is not None:
            ais.SetTransformPersistence(Graphic3d_TransformPers(Graphic3d_TMF_ZoomRotatePers, _pnt(pers)))
        ais.SetZLayer(Graphic3d_ZLayerId_Topmost)
        self.context.Display(ais, AIS_DisplayMode.AIS_WireFrame.value, -1, False)
        self.context.Deactivate(ais)
        self.ais.append(ais)
        return ais

    def _glyph(self, marker: str, at, color, wider: float = 0.0) -> None:
        """A marker built about the origin in the screen's plane, kept facing the screen at a fixed size."""
        s = MARK_PX * self.scale

        def poly(pts) -> Any:
            mk = BRepBuilderAPI_MakePolygon()
            for p in pts:
                mk.Add(gp_Pnt(p[0], p[1], 0.0))
            mk.Close()
            return mk.Wire()

        edges: list[Any] = []
        if marker == "vertex":
            edges.append(poly([(-s, -s), (s, -s), (s, s), (-s, s)]))
            edges.append(poly([(-1.5, -1.5), (1.5, -1.5), (1.5, 1.5), (-1.5, 1.5)]))
        elif marker == "mid":
            edges.append(poly([(-s, -0.7 * s), (s, -0.7 * s), (0.0, s)]))
        elif marker == "center":
            edges.append(BRepBuilderAPI_MakeEdge(gp_Circ(gp_Ax2(gp_Pnt(0, 0, 0), gp_Dir(0, 0, 1)), s)).Edge())
            edges += [BRepBuilderAPI_MakeEdge(gp_Pnt(-s * 1.4, 0, 0), gp_Pnt(s * 1.4, 0, 0)).Edge(),
                      BRepBuilderAPI_MakeEdge(gp_Pnt(0, -s * 1.4, 0), gp_Pnt(0, s * 1.4, 0)).Edge()]
        else:  # a datum
            edges.append(poly([(0, -s * 1.2), (s * 1.2, 0), (0, s * 1.2), (-s * 1.2, 0)]))
        self._lines(edges, color, 2.0 + wider, pers=at)

    def _tag(self, text: str, at) -> None:
        ais = AIS_TextLabel()
        ais.SetText(TCollection_ExtendedString(f" {text} ", True))
        ais.SetPosition(_pnt(at))
        ais.SetHeight(max(12.0, 13.5 * self.scale))
        ais.SetFont(label_font())
        ais.SetDisplayType(Aspect_TODT_SUBTITLE)
        ais.SetColor(_color(COLORS["dimension_text"]))
        ais.SetColorSubTitle(_color(stronger(COLORS["dimension_fill"], FILL_PICK)))
        ais.SetZLayer(Graphic3d_ZLayerId_TopOSD)
        self.context.Display(ais, 0, -1, False)
        self.context.Deactivate(ais)
        self.ais.append(ais)


# ----------------------------------------------------------------------------------------- the bar
def bar_height(label: QLabel) -> int:
    """The Dimension and Measure bars' one height, whatever they show: two lines of text, or a row of fields."""
    return max(2 * label.fontMetrics().lineSpacing(), QPushButton("Add").sizeHint().height(),
               QLineEdit().sizeHint().height()) + 12


class DimensionBar(QFrame):
    """Shown while the Dimension tool has picks: what they measure, Driving / Variable, value, tolerance and name,
    Add, and the constraints that hold between the two picks."""

    addDimension = Signal(dict)  # {"name", "kind", "a", "b", "value", "tol"} (value None: variable)
    addConstraint = Signal(str, str)  # kind, name
    symmetricRequested = Signal()  # Symmetric…: the next pick is the mirror
    dismissed = Signal()

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("dimensionBar")
        self.setStyleSheet(f"QFrame#dimensionBar {{ background:{ACCENT_TINT}; border-bottom:1px solid {ACCENT}; }}"
                           " QLabel { background:transparent; }")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(10, 4, 10, 4)
        layout.setSpacing(6)
        self.label = QLabel()
        self.label.setObjectName("dimensionWhat")
        self.label.setTextFormat(Qt.TextFormat.RichText)
        self.label.setWordWrap(True)
        layout.addWidget(self.label, 1)
        self.driving = QToolButton(text="Driving", checkable=True)
        self.driving.setObjectName("dimensionDriving")
        self.driving.setToolTip("Driving: the design must keep this value. A model change that breaks it is an error "
                                "that blocks its task")
        self.variable = QToolButton(text="Variable", checkable=True)
        self.variable.setObjectName("dimensionVariable")
        self.variable.setToolTip("Variable: a measurement for display only, re-measured after every change")
        group = QButtonGroup(self)
        group.setExclusive(True)
        for b in (self.driving, self.variable):
            group.addButton(b)
            layout.addWidget(b)
        self.driving.setChecked(True)
        self.driving.toggled.connect(self._sync)
        self.field_labels = [QLabel("value"), QLabel("±"), QLabel("name")]
        layout.addWidget(self.field_labels[0])
        self.value = QLineEdit()
        self.value.setObjectName("dimensionValue")
        self.value.setFixedWidth(80)
        layout.addWidget(self.value)
        layout.addWidget(self.field_labels[1])
        self.tol = QLineEdit()
        self.tol.setObjectName("dimensionTol")
        self.tol.setFixedWidth(52)
        layout.addWidget(self.tol)
        layout.addWidget(self.field_labels[2])
        self.name = QLineEdit()
        self.name.setObjectName("dimensionName")
        self.name.setFixedWidth(120)
        layout.addWidget(self.name)
        self.add = QPushButton("Add")
        self.add.setObjectName("dimensionAdd")
        self.add.setStyleSheet(f"QPushButton {{ border:1px solid {ACCENT}; color:{ON_ACCENT}; background:{ACCENT}; "
                               "border-radius:5px; padding:3px 14px; font-weight:600; }")
        self.add.clicked.connect(self._add)
        layout.addWidget(self.add)
        self.chips_box = QWidget()
        self.chips = QHBoxLayout(self.chips_box)
        self.chips.setContentsMargins(6, 0, 0, 0)
        self.chips.setSpacing(4)
        layout.addWidget(self.chips_box)
        close = QToolButton(text="✕")
        close.setObjectName("dimensionClose")
        close.setToolTip("Close the Dimension tool (D); Esc clears the picks")
        close.clicked.connect(self.dismissed.emit)
        layout.addWidget(close)
        self.picks: list[dict[str, Any]] = []
        self.offer: dict[str, Any] = {}
        self.used: set[str] = set()
        self.default_tol: dict[str, float] = {}
        self.chip_buttons: dict[str, QToolButton] = {}
        # one height whatever it shows (the hint, a pick, the fields), so the viewport below never jumps between picks
        self.setFixedHeight(bar_height(self.label))

    def show_hint(self) -> None:
        """The tool is on and nothing is picked: say what to pick."""
        self.picks, self.offer = [], {}
        for b in self.chip_buttons.values():
            b.deleteLater()
        self.chip_buttons = {}
        for w in (self.driving, self.variable, self.value, self.tol, self.name, self.add, self.chips_box):
            w.setVisible(False)
        for w in self.field_labels:
            w.setVisible(False)
        self.label.setText("<b>Dimension:</b> pick two of a vertex, midpoint, centre, axis, face, datum or reference, "
                           "one round face for its diameter or one reference line for its length "
                           f'<span style="color:{MUTE}">(Esc clears the picks; D or ✕ ends)</span>')
        self.show()

    def show_for(self, picks: list[dict[str, Any]], offer: dict[str, Any], used: set[str],
                 default_tol: dict[str, float]) -> None:
        self.picks, self.offer, self.used, self.default_tol = list(picks), dict(offer), set(used), default_tol
        what = " ↔ ".join(f"<b>{describe(p)}</b>" for p in picks)
        dim = offer.get("dimension")
        for b in self.chip_buttons.values():
            b.deleteLater()
        self.chip_buttons = {}
        for w in (self.driving, self.variable, self.value, self.tol, self.name, self.add, *self.field_labels):
            w.setVisible(dim is not None)
        if dim is not None:
            kind = dim["kind"]
            text = ("⌀" if kind == "diameter" else "") + fmt(dim["value"], dim["unit"])
            note = f' <span style="color:{MUTE}">({dim["note"]})</span>' if dim.get("note") else ""
            self.label.setText(f"{kind.capitalize()} {what} = <b>{text}</b>{note}")
            self.value.setText(f"{dim['value']:.4f}".rstrip("0").rstrip("."))
            self.tol.setPlaceholderText(f"{default_tol.get('angle' if kind == 'angle' else 'distance', 0.01):g}")
            self.tol.clear()
            self.name.setText(next_name(kind, used))
            self.driving.setChecked(True)
        elif len(picks) == 1:
            self.label.setText(f"{what}: pick a second vertex, point, edge, face, axis or datum "
                               f'<span style="color:{MUTE}">(Esc clears)</span>')
        else:
            self.label.setText(f"{what}: {offer.get('error') or 'nothing to measure between these'}")
        options = offer.get("options")
        if options is None:
            options = [{"kind": k, "label": k, "symbol": SYMBOL[k], "holds": True} for k in offer.get("constraints") or []]
        for opt in options:
            kind = opt["kind"]
            chip = QToolButton(text=f"{opt['symbol']} {opt['label']}" + (" ✓" if opt["holds"] and "options" in offer
                                                                        else ""))
            chip.setObjectName(f"constraint_{kind}")
            chip.setToolTip(f"Add a {opt['label'].lower()} constraint ({kind}): every model change must keep it"
                            + ("" if opt["holds"] else "; the reference moves so it holds"))
            chip.clicked.connect(lambda _=False, k=kind: self.addConstraint.emit(k, next_name(k, self.used)))
            self.chips.addWidget(chip)
            self.chip_buttons[kind] = chip
        sym = offer.get("symmetric")
        if sym and len(picks) == 2:
            chip = QToolButton(text=f"{sym['symbol']} {sym['label']}")
            chip.setObjectName("constraint_symmetric")
            chip.setToolTip("Symmetric: then pick the plane, axis or line the two mirror about (it is added at once)")
            chip.clicked.connect(self.symmetricRequested)
            self.chips.addWidget(chip)
            self.chip_buttons["symmetric"] = chip
        self.chips_box.setVisible(bool(self.chip_buttons))
        self._sync()
        self.show()

    def show_mirror_prompt(self) -> None:
        """Symmetric… clicked: the bar asks for the third pick, the mirror."""
        what = " ↔ ".join(f"<b>{describe(p)}</b>" for p in self.picks)
        for w in (self.driving, self.variable, self.value, self.tol, self.name, self.add, *self.field_labels):
            w.setVisible(False)
        for kind, b in self.chip_buttons.items():
            b.setVisible(kind == "symmetric")
            b.setEnabled(kind != "symmetric")
        self.label.setText(f"{what}: <b>{SYMBOLS['symmetric']} Symmetric</b> about: pick a plane, axis or line "
                           f'<span style="color:{MUTE}">(Esc cancels)</span>')

    def _sync(self) -> None:
        driving = self.driving.isChecked()
        self.value.setEnabled(driving)
        self.tol.setEnabled(driving)

    def _add(self) -> None:
        dim = self.offer.get("dimension")
        if dim is None:
            return
        value = tol = None
        if self.driving.isChecked():
            try:
                value = float(self.value.text())
                tol = float(self.tol.text()) if self.tol.text().strip() else None
            except ValueError:
                self.value.setFocus()
                return
        refs = [ref_of(p) for p in self.picks]
        self.addDimension.emit({"name": self.name.text().strip(), "kind": dim["kind"], "a": refs[0],
                                "b": refs[1] if len(refs) > 1 else None, "value": value, "tol": tol})


class MeasureBar(QFrame):
    """The Measure tool's bar: what the picks measure (a distance with its X, Y and Z parts, an angle, a round face's
    diameter) and Copy; nothing is saved."""

    dismissed = Signal()

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("measureBar")
        self.setStyleSheet(f"QFrame#measureBar {{ background:{ACCENT_TINT}; border-bottom:1px solid {ACCENT}; }}"
                           " QLabel { background:transparent; }")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(10, 4, 10, 4)
        layout.setSpacing(6)
        self.label = QLabel()
        self.label.setObjectName("measureWhat")
        self.label.setTextFormat(Qt.TextFormat.RichText)
        self.label.setWordWrap(True)
        self.label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self.label, 1)
        self.copy = QToolButton(text="Copy")
        self.copy.setObjectName("measureCopy")
        self.copy.setToolTip("Copy the value (the number alone)")
        self.copy.clicked.connect(self._copy)
        layout.addWidget(self.copy)
        close = QToolButton(text="✕")
        close.setObjectName("measureClose")
        close.setToolTip("Close the Measure tool (R); Esc clears the picks")
        close.clicked.connect(self.dismissed.emit)
        layout.addWidget(close)
        self.value: float | None = None  # what Copy copies
        self.text = ""  # the result, plain (tests)
        self.setFixedHeight(bar_height(self.label))  # the Dimension bar's: the viewport is the same with either tool

    def show_hint(self) -> None:
        self.value, self.text = None, ""
        self.copy.setVisible(False)
        self.label.setText("<b>Measure:</b> pick two of a vertex, midpoint, centre, axis, face or datum, or one round "
                           f'face for its diameter <span style="color:{MUTE}">(nothing is saved; Esc clears the picks; '
                           "R or ✕ ends)</span>")
        self.show()

    def show_for(self, picks: list[dict[str, Any]], offer: dict[str, Any]) -> None:
        what = " ↔ ".join(f"<b>{describe(p)}</b>" for p in picks)
        dim = offer.get("dimension")
        self.value, self.text = None, ""
        if dim is not None:
            kind, value, unit = dim["kind"], dim["value"], dim["unit"]
            self.value = value
            text = ("⌀" if kind == "diameter" else "") + fmt(value, unit)
            extra = []
            if kind == "diameter":
                extra.append(f"radius {fmt(value / 2, unit)}")
            if kind == "distance" and dim.get("points"):
                (ax, ay, az), (bx, by, bz) = dim["points"]
                extra.append(" · ".join(f"Δ{axis} {fmt(abs(d), unit).removesuffix(' mm')}"
                                        for axis, d in (("X", bx - ax), ("Y", by - ay), ("Z", bz - az))))
            if dim.get("note"):
                extra.append(dim["note"])
            self.text = f"{kind.capitalize()} = {text}" + "".join(f"  ({e})" for e in extra)
            more = "".join(f' <span style="color:{MUTE}">({e})</span>' for e in extra)
            self.label.setText(f"{kind.capitalize()} {what} = <b>{text}</b>{more}")
        elif len(picks) == 1:
            self.label.setText(f"{what}: pick a second vertex, point, edge, face, axis or datum "
                               f'<span style="color:{MUTE}">(Esc clears)</span>')
        else:
            self.label.setText(f"{what}: {offer.get('error') or 'nothing to measure between these'}")
        self.copy.setVisible(self.value is not None)
        self.show()

    def _copy(self) -> None:
        if self.value is not None:
            QGuiApplication.clipboard().setText(f"{self.value:.4f}".rstrip("0").rstrip("."))

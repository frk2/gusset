"""The Point, Axis, Plane and Line tools: the user adds the assembly's reference geometry. OCP and Qt only.

Each tool (the main toolbar's **Point**, **Axis**, **Plane** and **Line**) starts with a primary plane: Top (XY),
Front (XZ) or Right (YZ), drawn at the origin small and dimmed (``app/annotations.py``). Hovering one lights it; the
first click picks it and **locks** it, as a sketch plane (requested by Faraz on 2026-12-08, Scratchpad mockup "Sketch
on a picked plane", all four answers A): the other primary planes hide (their traces on it stay, dotted) and, for
Point and Line, the view glides square to it; for Axis it glides to the iso view, so an axis square to the plane
shows as a line, not a dot (Faraz, 2026-12-08; ``viewer.sketch_view``). From then on every click lands on that plane, wherever the
cursor is: **Point** and **Axis** add one at each click (``add_reference``, one undoable step each, unnamed), held
coincident with what the click snapped to; **Line** draws a chain, as a SolidWorks sketch does: each click adds a point
and the line to it, and a double-click ends it (``app/line_chain.py``); the chain is written at once, one line per
segment. Point, Axis and Line share the locked plane: switching between them keeps it (and turns the view to the new
tool's). Esc steps back: it ends a
chain, then leaves the plane (the planes come back and the view glides back to where it was), then ends the tool.
**Plane** keeps the 3D view (a parallel plane seen square-on would lie over its own), and Add writes it.

While a point or axis is placed the cursor snaps as Line's does (``line_chain.find_snap``): to the origin, a
reference point, a line's ends and middle, a part's vertex on the plane, an axis or line that pierces the plane, a
plane that cuts it (a reference plane, or a hidden primary plane: its trace) and a part's edge or face that crosses it.

A reference is never locked where it is clicked: its plane holds it and the rest floats (``assembly/references.py``;
decided with Faraz on 2026-12-06, Scratchpad mockup "Floating references"). Driving dimensions then place it (the
kernel's solver): reference geometry never changes a part.
"""

from __future__ import annotations

import math
import weakref
from typing import Any

from OCP.AIS import AIS_DisplayMode, AIS_Shape, AIS_TextLabel
from OCP.Aspect import Aspect_TODT_SUBTITLE, Aspect_TOL_DASH, Aspect_TOL_SOLID
from OCP.BRep import BRep_Tool
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace, BRepBuilderAPI_MakePolygon
from OCP.Graphic3d import Graphic3d_TypeOfShadingModel_Unlit, Graphic3d_ZLayerId_Topmost, Graphic3d_ZLayerId_TopOSD
from OCP.Prs3d import Prs3d_LineAspect
from OCP.TCollection import TCollection_ExtendedString
from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QButtonGroup, QFrame, QHBoxLayout, QLabel, QLineEdit, QPushButton, QToolButton, QWidget

from ..assembly.references import AXES, BUILTIN, PRIMARY, GeometryError, check, end_point, free, in_plane, place
from .annotations import COLORS, _color, _compound, _pnt, label_font
from .theme import ACCENT, ACCENT_TINT, LINE_HOVER, LINE_PICK, MUTE, ON_ACCENT, lift, stronger

KINDS = ("point", "axis", "plane", "line")
TITLE = {"point": "Point", "axis": "Axis", "plane": "Plane", "line": "Line"}


def _ray(view, x: int, y: int) -> tuple[list[float], list[float]]:
    """The line of sight through the pixel (x, y): a point on it and its direction (into the scene)."""
    px, py, pz, vx, vy, vz = view.ConvertWithProj(int(x), int(y))
    return [px, py, pz], [vx, vy, vz]


def _hit(origin, direction, on: str) -> tuple[float, list[float]] | None:
    """Where the line meets the (infinite) primary plane ``on``: its parameter along the line and the point."""
    n = PRIMARY[on]["n"]
    denom = sum(direction[i] * n[i] for i in range(3))
    if abs(denom) < 1e-9:
        return None
    t = -sum(origin[i] * n[i] for i in range(3)) / denom
    return t, [origin[i] + t * direction[i] for i in range(3)]


def plane_uv(on: str, world) -> tuple[float, float]:
    """A world point's position (u, v) on the primary plane ``on``."""
    u, v = in_plane(on)
    return (sum(world[i] * AXES[u][i] for i in range(3)), sum(world[i] * AXES[v][i] for i in range(3)))


def primary_hit(view, x: int, y: int, half: float, keep: str | None = None,
                hidden: set[str] | frozenset[str] = frozenset()) -> dict[str, Any] | None:
    """The primary plane under (x, y) (physical pixels), the nearest along the line of sight within its drawn
    square (``half``: its half size), with where the line meets it. ``keep``: with no square under the cursor, where
    the line meets that plane (it is picked already). A plane the user hid (``reference:<plane>`` in ``hidden``) is
    never picked."""
    origin, direction = _ray(view, x, y)
    best = None
    for on in PRIMARY:
        if f"reference:{on}" in hidden:
            continue
        hit = _hit(origin, direction, on)
        if hit is None:
            continue
        t, world = hit
        u, v = plane_uv(on, world)
        if abs(u) <= half and abs(v) <= half and (best is None or t < best[0]):
            best = (t, on, world, (u, v))
    if best is None and keep in PRIMARY:
        hit = _hit(origin, direction, keep)
        if hit is not None:
            best = (hit[0], keep, hit[1], plane_uv(keep, hit[1]))
    if best is None:
        return None
    _t, on, world, (u, v) = best
    return {"on": on, "world": world, "at": (float(round(u)) + 0.0, float(round(v)) + 0.0)}


def default_spec(kind: str, on: str, at=(0.0, 0.0), half: float = 50.0) -> dict[str, Any]:
    """A new reference where its primary plane is picked: a point or axis starts where the click was, a line's
    first end there (its second is the next click), a plane a round distance off the primary one, parallel to it (so
    the preview shows apart from it). Nothing is locked: ``near`` is only where it starts."""
    at = [float(at[0]), float(at[1])]
    spec: dict[str, Any] = {"kind": kind, "on": on, "near": at}
    if kind == "axis":
        spec["along"] = "normal"
    if kind == "plane":
        spec.update(near=float(max(10, round(half / 10) * 10)), about=None)
    if kind == "line":  # the Line tool's chain: its points so far and what they join (app/line_chain.py)
        spec = {"kind": "line", "on": on, "points": [at], "joins": []}
    return spec


def spec_check(spec: dict[str, Any]) -> dict[str, Any]:
    return check(spec["kind"], spec["on"], spec.get("near"), spec.get("along"), spec.get("about"))


def describe(spec: dict[str, Any]) -> str:
    return f"{TITLE[spec['kind']]} on {PRIMARY[spec['on']]['label']} ({PRIMARY[spec['on']]['plane']})"


def held(spec: dict[str, Any]) -> str:
    """How its plane holds it, in words."""
    on = PRIMARY[spec["on"]]["label"]
    kind = spec["kind"]
    if kind == "axis":
        return f"square to {on}" if spec.get("along", "normal") == "normal" else f"in {on}"
    if kind == "plane":
        return f"parallel to {on}" if spec.get("about") is None else f"tilts about {str(spec['about']).upper()}"
    return f"on {on}"


# ---------------------------------------------------------------------- picks for the Dimension tool
def reference_target(name: str, fr: dict[str, Any], at: str | None = None) -> dict[str, Any]:
    """A pick of a reference (or of a line's ``start``, ``mid`` or ``end``) for the Dimension tool. A line is
    measured as the axis through it; one pick of a line alone offers its length."""
    if at is not None:
        p = end_point(fr, at)
        return {"component": "", "topology": "reference", "name": name, "at": at, "marker": "vertex", "world": p,
                "element": {"kind": "point", "p": p, "d": list(fr["z"])}}
    kind = "axis" if fr["kind"] == "line" else fr["kind"]
    out = {"component": "", "topology": "reference", "name": name, "marker": "datum", "world": list(fr["origin"]),
           "element": {"kind": kind, "p": list(fr["origin"]), "d": list(fr["z"])}}
    if fr["kind"] == "line" and fr.get("length") is not None:
        out["length"] = fr["length"]
    if fr["kind"] == "line" and fr.get("ends"):
        out["element"]["ends"] = [list(p) for p in fr["ends"]]  # for midpoint and equal
    return out


def shown_references(core) -> list[tuple[str, dict[str, Any]]]:
    """The reference geometry the viewport draws now, as (name, world frame): the assembly's own, then the built-in
    ones, the primary planes and the origin (while drawn: the view bar's Reference and its menu's items, and not
    hidden one at a time: ``app/visibility.py``)."""
    ann = core.annotations
    if not ann.references_visible:
        return []
    out = [(r["name"], r) for r in (ann.data.get("references") or [])
           if r.get("origin") and r.get("z") and ann.shows(r.get("kind", ""))
           and ann.chain_key(f"reference:{r['name']}") not in ann.hidden]
    if ann.primary_planes and ann.shows("primary"):
        from ..assembly.references import primary_frame

        out += [(on, primary_frame(on)) for on in BUILTIN if f"reference:{on}" not in ann.hidden]
    return out


def reference_near(core, x: int, y: int, radius: float, px, distance: bool = False):
    """A reference axis, line or point drawn near (x, y) (physical pixels; ``px`` projects a world point), for the
    Dimension tool: like a datum, it wins over a plain face or edge; a line's ends and middle win over the line.
    With ``distance``, (its distance in pixels, it)."""
    from .dimension_tool import seg_distance

    best = None
    size = core.annotations._scene_size()
    for name, fr in shown_references(core):
        at = None
        if fr["kind"] == "point":
            d = math.dist(px(fr["origin"]), (x, y))
        elif fr["kind"] == "line" and fr.get("ends"):
            ends = [end_point(fr, e) for e in ("start", "mid", "end")]
            near = min((math.dist(px(p), (x, y)), e) for p, e in zip(ends, ("start", "mid", "end"), strict=True))
            if near[0] <= radius:
                d, at = near[0] - radius, near[1]  # an end or the middle before the line itself
            else:
                d = seg_distance(x, y, px(fr["ends"][0]), px(fr["ends"][1]))
        elif fr["kind"] == "axis":
            edges = core.annotations.reference_edges(fr, size)[0]
            from OCP.BRep import BRep_Tool
            from OCP.TopExp import TopExp

            ends = [BRep_Tool.Pnt_s(TopExp.FirstVertex_s(edges[0])), BRep_Tool.Pnt_s(TopExp.LastVertex_s(edges[0]))]
            d = seg_distance(x, y, px([ends[0].X(), ends[0].Y(), ends[0].Z()]),
                             px([ends[1].X(), ends[1].Y(), ends[1].Z()]))
        else:
            continue
        if d <= radius and (best is None or d < best[0]):
            best = (d, name, fr, at)
    if best is None:
        return None
    target = reference_target(best[1], best[2], best[3])
    return (max(best[0], 0.0), target) if distance else target


def plane_under(core, x: int, y: int) -> dict[str, Any] | None:
    """The reference or primary plane whose drawn square is under (x, y), the nearest along the line of sight."""
    origin, direction = _ray(core.view, x, y)
    half = core.annotations.primary_half or core.annotations.primary_size()
    best = None
    for name, fr in shown_references(core):
        if fr["kind"] != "plane":
            continue
        o, n = fr["origin"], fr["z"]
        denom = sum(direction[i] * n[i] for i in range(3))
        if abs(denom) < 1e-9:
            continue
        t = sum((o[i] - origin[i]) * n[i] for i in range(3)) / denom
        p = [origin[i] + t * direction[i] - o[i] for i in range(3)]
        ax = fr.get("x") or [1.0, 0.0, 0.0]
        ay = [n[1] * ax[2] - n[2] * ax[1], n[2] * ax[0] - n[0] * ax[2], n[0] * ax[1] - n[1] * ax[0]]
        if (abs(sum(p[i] * ax[i] for i in range(3))) <= half and abs(sum(p[i] * ay[i] for i in range(3))) <= half
                and (best is None or t < best[0])):
            best = (t, name, fr)
    return reference_target(best[1], best[2]) if best else None


def _snap_key(snap: dict[str, Any] | None):
    return None if snap is None else (snap["on"], snap["uv"], snap["label"])


SKETCH = ("point", "axis", "line")  # the tools that draw on the locked plane (Axis seen in iso) and share it


def held_join(kind: str, along: str, on: str, snap: dict[str, Any] | None) -> dict[str, Any] | None:
    """The ref a new point or axis is held coincident with where it snapped, or None when no one constraint says
    what the snap does: a point on anything it snaps to; an axis through a point; an axis square to its plane along
    an axis square to it too, or in a plane square to its plane. An axis that only passes where a slanted axis pierces
    the plane starts there, unheld."""
    if not snap or snap.get("join") is None:
        return None
    if kind == "point":
        return snap["join"]
    el = (snap.get("target") or {}).get("element") or {}
    if el.get("kind") == "point":
        return snap["join"]
    if along != "normal" or not el.get("d"):
        return None
    n = PRIMARY[on]["n"]
    dn = abs(sum(el["d"][i] * n[i] for i in range(3))) / max(math.sqrt(sum(c * c for c in el["d"])), 1e-12)
    if el.get("kind") == "axis" and abs(dn - 1.0) < 1e-6:
        return snap["join"]
    if el.get("kind") == "plane" and dn < 1e-6:
        return snap["join"]
    return None


# ---------------------------------------------------------------------------------------- the tool
class ReferenceTool:
    """The tool's state in a ``ViewerCore``: which tool is on, the primary plane under the cursor, the one picked
    and the new reference's values; it draws the highlight and the preview on the topmost layer, never pickable."""

    def __init__(self, core) -> None:
        self._core = weakref.ref(core)  # the core owns the tool (see Snapper)
        self.kind: str | None = None
        self.hover: str | None = None  # the primary plane under the cursor
        self.plane: str | None = None  # the locked plane: every click lands on it
        self.along = "normal"  # Axis: square to the plane or in it along one of its axes (the bar's choice)
        self.spec: dict[str, Any] | None = None  # Plane's values; Line's chain so far
        self.name = ""
        self.ais: list[Any] = []
        self.drawn: list[str] = []  # for tests: "hover:top", "pick:front", "preview:plane", "chain:2", "snap:edge"
        # Line: where the next click puts the chain's point and what it joins (line_chain.find_snap), where the cursor
        # was when it was found (physical pixels), and whether it changed since the bar last showed it
        self.snap: dict[str, Any] | None = None
        self.snap_at: tuple[int, int] | None = None
        self.snap_changed = False
        self._vertices: dict[str, tuple[Any, tuple, str, list]] = {}  # item -> (shape, placement, plane, vertices)
        from .dimension_tool import SnapLayer, base_of

        self.layer = SnapLayer(core.context, core.scale, base_of(core))  # the snap's outline and marker

    @property
    def core(self):
        return self._core()

    @property
    def half(self) -> float:
        ann = self.core.annotations
        return ann.primary_half or ann.primary_size()

    def set_kind(self, kind: str | None, keep_plane: bool = False) -> None:
        """Turn a tool on (or off with None). ``keep_plane``: Point, Axis and Line share the locked plane."""
        self.kind = kind if kind in KINDS else None
        if not (keep_plane and self.kind in SKETCH):
            self.plane = None
        self.name = ""
        self.hover, self.spec, self.snap, self.snap_at = None, None, None, None
        self._vertices.clear()
        self.draw()

    def at(self, x: int, y: int) -> dict[str, Any] | None:
        return primary_hit(self.core.view, x, y, self.half, keep=self.plane, hidden=self.core.annotations.hidden)

    def pick_plane(self, x: int, y: int) -> str | None:
        """The primary plane a click at (x, y) picks: the one whose square is under it, else (Point, Axis, Line) the
        plane of a reference point or a line's end drawn near it."""
        hit = primary_hit(self.core.view, x, y, self.half, hidden=self.core.annotations.hidden)
        if hit is not None:
            return hit["on"]
        if self.kind in SKETCH:
            from .line_chain import start_plane

            return start_plane(self.core, x, y)
        return None

    def leave(self) -> bool:
        """Leave the locked plane (Esc, the bar's plane chip): the tool goes back to picking one. Whether it was
        locked."""
        if self.plane is None:
            return False
        self.plane, self.spec, self.snap, self.snap_at, self.hover = None, None, None, None, None
        self.snap_changed = True
        self.draw()
        return True

    def move(self, x: int, y: int) -> None:
        if self.plane is not None and self.kind in SKETCH:
            self._chain_move(x, y)
            return
        on = self.pick_plane(x, y) if self.plane is None else None
        if on != self.hover:
            self.hover = on
            self.snap_changed = True
            self.draw()

    # ------------------------------------------------------------ the Line tool's chain
    def part_vertices(self, item, on: str) -> list[tuple[list[float], int]]:
        """A part's vertices that lie on the primary plane ``on`` (world, index), kept while it stays put."""
        from OCP.BRep import BRep_Tool
        from OCP.TopoDS import TopoDS

        from .line_chain import on_plane

        trsf = item.trsf()
        key = tuple(round(trsf.Value(r, c), 9) for r in (1, 2, 3) for c in (1, 2, 3, 4))
        hit = self._vertices.get(item.name)
        if hit is not None and hit[0] is item.shape and hit[1] == key and hit[2] == on:
            return hit[3]
        vmap = self.core.snapper.maps(item.shape)["vertex"]
        out = []
        for i in range(1, vmap.Extent() + 1):
            p = BRep_Tool.Pnt_s(TopoDS.Vertex(vmap.FindKey(i))).Transformed(trsf)
            w = [p.X(), p.Y(), p.Z()]
            if on_plane(on, w):
                out.append((w, i))
        self._vertices[item.name] = (item.shape, key, on, out)
        return out

    def part_pierces(self, item, on: str) -> list[tuple[list[float] | None, str, int, list[float], list[float]]]:
        """Where a part's straight edges and round faces' axes cross the primary plane ``on``: (world point, "edge"
        or "face", index, a point on the line, its direction), and its flat faces that cut it: (None, "flat", index,
        a point on the face's plane, its normal); kept while the part stays put. Seen square-on, an edge that crosses
        the plane is a dot and a face that cuts it a line, behind the faces before them: these find them all the
        same."""
        from OCP.BRepAdaptor import BRepAdaptor_Curve, BRepAdaptor_Surface
        from OCP.GeomAbs import GeomAbs_Cone, GeomAbs_Cylinder, GeomAbs_Line, GeomAbs_Plane
        from OCP.TopoDS import TopoDS

        from ..assembly.frames import FrameError, ref_frame
        from .dimension_tool import world_frame
        from .line_chain import _dot, _face_vertices, _sub, _unit, pierce

        trsf = item.trsf()
        key = ("pierce", *(round(trsf.Value(r, c), 9) for r in (1, 2, 3) for c in (1, 2, 3, 4)))
        hit = self._vertices.get(f"{item.name}\0pierce")
        if hit is not None and hit[0] is item.shape and hit[1] == key and hit[2] == on:
            return hit[3]
        n = PRIMARY[on]["n"]

        def world(pt) -> list[float]:
            q = pt.Transformed(trsf)
            return [q.X(), q.Y(), q.Z()]

        out = []
        maps = self.core.snapper.maps(item.shape)
        emap = maps["edge"]
        for i in range(1, emap.Extent() + 1):
            curve = BRepAdaptor_Curve(TopoDS.Edge(emap.FindKey(i)))
            if curve.GetType() != GeomAbs_Line:
                continue
            a, b = world(curve.Value(curve.FirstParameter())), world(curve.Value(curve.LastParameter()))
            d = _unit(_sub(b, a))
            if not d or abs(_dot(d, n)) < 1e-9:
                continue  # lying in the plane or parallel to it: not a point on it
            got = pierce(on, a, d, a, math.dist(a, b))
            if got is not None:
                out.append((got[0], "edge", i, a, d))
        fmap = maps["face"]
        for i in range(1, fmap.Extent() + 1):
            face = TopoDS.Face(fmap.FindKey(i))
            kind = BRepAdaptor_Surface(face).GetType()
            if kind not in (GeomAbs_Cylinder, GeomAbs_Cone, GeomAbs_Plane):
                continue
            ds = [_dot(world(BRep_Tool.Pnt_s(TopoDS.Vertex(v))), n) for v in _face_vertices(face)]
            if not ds or min(ds) > 1e-3 or max(ds) < -1e-3:
                continue
            if kind == GeomAbs_Plane:  # a flat face across the plane: the point slides on the line it cuts
                try:
                    fr = world_frame(trsf, ref_frame(face, "face"))
                except FrameError:
                    continue
                if abs(abs(_dot(fr["z"], n)) - 1.0) > 1e-9:
                    out.append((None, "flat", i, list(fr["origin"]), list(fr["z"])))
                continue
            try:
                fr = world_frame(trsf, ref_frame(face, "face"))
            except FrameError:
                continue
            if abs(_dot(fr["z"], n)) < 1e-9:
                continue
            got = pierce(on, fr["origin"], fr["z"], fr["origin"])
            if got is not None:
                out.append((got[0], "face", i, list(fr["origin"]), list(fr["z"])))
        self._vertices[f"{item.name}\0pierce"] = (item.shape, key, on, out)
        return out

    def _find(self, x: int, y: int) -> dict[str, Any] | None:
        """Where a click at (x, y) puts the next point (the chain's, or a new point or axis) on the locked plane."""
        from .line_chain import find_snap

        if self.plane is None:
            return None
        points = (self.spec or {}).get("points") or [] if self.kind == "line" else []
        return find_snap(self.core, self, self.plane, x, y, points)

    def _chain_move(self, x: int, y: int) -> None:
        snap = self._find(x, y)
        self.snap_changed = self.snap_changed or _snap_key(self.snap) != _snap_key(snap)
        self.snap, self.snap_at = snap, (x, y)
        self.draw()

    def take_snap_changed(self) -> bool:
        changed, self.snap_changed = self.snap_changed, False
        return changed

    def _snap_at(self, x: int, y: int) -> dict[str, Any] | None:
        snap = self.snap
        if snap is None or self.snap_at is None or math.dist(self.snap_at, (x, y)) > 4 * self.core.scale:
            snap = self._find(x, y)  # what the hover shows is what the click picks, when it was found here
        return snap

    def _place_click(self, x: int, y: int) -> dict[str, Any] | None:
        """Point or Axis on the locked plane: one at the snap, written at once (``done``), held coincident with
        what it snapped to where one constraint says it (``held_join``)."""
        snap = self._snap_at(x, y)
        if snap is None:
            return None
        spec = {"kind": self.kind, "on": self.plane, "near": [float(snap["uv"][0]), float(snap["uv"][1])],
                "along": self.along if self.kind == "axis" else None, "about": None, "done": True}
        join = held_join(self.kind, self.along, self.plane, snap)
        spec["joins"] = [join] if join is not None else []
        spec["label"] = snap.get("label") or ""
        return spec

    def _chain_click(self, x: int, y: int) -> dict[str, Any] | None:
        snap = self._snap_at(x, y)
        if snap is None:
            return None
        uv = [float(snap["uv"][0]), float(snap["uv"][1])]
        if self.spec is None:
            self.spec = default_spec("line", self.plane, uv)
        else:
            points = self.spec["points"]
            if snap["marker"] == "chain":  # its own first point: closes the chain and ends it
                points.append(list(points[0]))
                self.spec["joins"].append({"at": len(points) - 1, "to": {"vertex": 0}, "label": snap["label"]})
                return self.finish()
            if snap["marker"] == "own":  # another of its own points: joined there, and the chain goes on
                if math.dist(points[-1], uv) < 1e-6:
                    return None
                points.append(uv)
                self.spec["joins"].append({"at": len(points) - 1, "to": snap["join"], "label": snap["label"]})
                self.hover = None
                self.snap_changed = True
                self.draw()
                return dict(self.spec)
            if math.dist(points[-1], uv) < 1e-6:
                return None  # the same point again (the second click of a double-click)
            points.append(uv)
        if snap.get("join") is not None:
            self.spec["joins"].append({"at": len(self.spec["points"]) - 1, "to": snap["join"], "label": snap["label"]})
        self.hover = None
        self.snap_changed = True
        self.draw()
        return dict(self.spec)

    def finish(self) -> dict[str, Any] | None:
        """End the chain (a double-click, Esc, or its first point clicked again): its values with ``done`` when it
        has a line, else None. The tool stays on for the next chain."""
        spec, self.spec, self.snap = self.spec, None, None
        self.snap_changed = True
        self.draw()
        if spec is None or len(spec.get("points") or []) < 2:
            return None
        return {**spec, "done": True}

    def click(self, x: int, y: int) -> dict[str, Any] | None:
        """The first click picks a primary plane and locks it (``{"kind", "on", "lock": True}``, Plane's values
        too); after it Point and Axis add one at each click (``done``), Line adds the chain's next point, and Plane
        takes no more clicks. None when the click does nothing."""
        if self.kind is None:
            return None
        if self.plane is None:
            on = self.pick_plane(x, y)
            if on is None:
                return None
            self.plane, self.hover, self.snap = on, None, None
            self.spec = default_spec("plane", on, (0.0, 0.0), self.half) if self.kind == "plane" else None
            self.snap_changed = True
            self.draw()
            return {**(self.spec or {}), "kind": self.kind, "on": on, "lock": True}
        if self.kind == "line":
            return self._chain_click(x, y)
        if self.kind in ("point", "axis"):
            return self._place_click(x, y)
        return None

    def set_spec(self, spec: dict[str, Any] | None, name: str = "") -> None:
        self.spec, self.name = (dict(spec) if spec else None), name
        self.draw()

    def clear(self) -> None:
        """Plane's values written: the next pick starts again (Plane leaves its plane; the sketch tools keep it)."""
        self.hover, self.spec, self.snap = None, None, None
        if self.kind == "plane":
            self.plane = None
        self.draw()

    # ---------------------------------------------------------------- drawing
    def erase(self) -> None:
        ctx = self.core.context
        for ais in self.ais:
            ctx.Remove(ais, False)
        self.ais, self.drawn = [], []
        self.layer.clear()

    def draw(self) -> None:
        self.erase()
        if self.kind is None:
            return
        picked = self.plane
        if self.hover and self.hover != picked:  # a primary plane lit: its own colour, a little brighter
            self._square(self.hover, LINE_HOVER, 0.75)
            self.drawn.append(f"hover:{self.hover}")
        if picked:
            self._square(picked, LINE_PICK, 0.85)
            self.drawn.append(f"pick:{picked}")
            if self.kind in SKETCH:
                self._crossings()
            if self.kind == "line":
                self._chain()
            elif self.kind == "plane":
                self._preview()
            else:
                self._place_preview()

    def _square(self, on: str, step: float, transparency: float) -> None:
        """A primary plane lit ``step`` (``theme.LINE_HOVER`` or ``LINE_PICK``): its square filled behind the parts in its
        colour lifted toward white (a fill toward black would blot out the light viewport), and outlined over them in
        its colour a step stronger."""
        h = self.half
        p = PRIMARY[on]
        u, v = AXES[p["u"]], AXES[p["v"]]
        poly = BRepBuilderAPI_MakePolygon()
        for su, sv in ((-1, -1), (1, -1), (1, 1), (-1, 1)):
            poly.Add(_pnt([su * h * u[i] + sv * h * v[i] for i in range(3)]))
        poly.Close()
        c = _color(stronger(COLORS["primary"], step))
        face = AIS_Shape(BRepBuilderAPI_MakeFace(poly.Wire(), True).Face())
        face.SetColor(_color(lift(COLORS["primary"], step)))  # makes the shading aspect
        face.SetTransparency(transparency)
        face.Attributes().SetFaceBoundaryDraw(False)
        face.Attributes().ShadingAspect().Aspect().SetShadingModel(Graphic3d_TypeOfShadingModel_Unlit)  # as drawn
        self.core.context.Display(face, AIS_DisplayMode.AIS_Shaded.value, -1, False)  # depth-tested: parts in front
        self.core.context.Deactivate(face)
        self.ais.append(face)
        edge = AIS_Shape(poly.Wire())
        edge.SetColor(c)
        edge.SetWidth(2.0)
        edge.Attributes().SetWireAspect(Prs3d_LineAspect(c, Aspect_TOL_SOLID, 2.0))
        self._show(edge, AIS_DisplayMode.AIS_WireFrame.value)

    def crossings(self) -> list[list[float]]:
        """Where the reference axes and lines cross the locked plane (not lying in it). Seen square-on an axis that
        pierces it is a dot, so each is marked: the tools snap there."""
        from .line_chain import _sub, _unit, pierce

        out = []
        for _name, fr in shown_references(self.core):
            if fr["kind"] == "axis":
                hit = pierce(self.plane, fr["origin"], fr["z"], fr["origin"])
            elif fr["kind"] == "line" and fr.get("ends"):
                a, b = fr["ends"]
                d = _unit(_sub(b, a))
                hit = pierce(self.plane, a, d, a, math.dist(a, b)) if d else None
            else:
                continue
            if hit is not None and hit[1] == 0:
                out.append(hit[0])
        return out

    def _crossings(self) -> None:
        for p in self.crossings():
            self.layer._glyph("center", p, COLORS["datum"])
            self.drawn.append("crossing")

    def _place_preview(self) -> None:
        """Point or Axis on the locked plane: the one a click adds, dashed, where the cursor snaps, and what it snaps
        to lit (a marker at the point)."""
        snap = self.snap
        if snap is None:
            return
        self._preview({"kind": self.kind, "on": self.plane, "near": list(snap["uv"]),
                       "along": self.along if self.kind == "axis" else None})
        t = snap.get("target")
        if t is not None:
            tone = self.layer.tone(t)
            if t.get("outline") or (t.get("marker") == "axis" and t.get("axis")):
                self.layer._target(t, tone, "snap")
            self.layer._glyph("vertex" if snap["marker"] == "vertex" else "center", snap["world"], tone)
            self.drawn.append(f"snap:{snap['marker']}")

    def _preview(self, spec: dict[str, Any] | None = None) -> None:
        """The new reference as it will be drawn, dashed, with its name."""
        spec = spec or self.spec or {}
        try:
            fr = place(spec_check(spec))
        except (GeometryError, KeyError):
            return
        ann = self.core.annotations
        edges, _style, at = ann.reference_edges(fr, ann._scene_size())
        c = _color(COLORS["datum"])
        if edges:
            ais = AIS_Shape(_compound(edges))
            ais.SetColor(c)
            ais.SetWidth(2.5)
            ais.Attributes().SetWireAspect(Prs3d_LineAspect(c, Aspect_TOL_DASH, 2.5))
            self._show(ais, AIS_DisplayMode.AIS_WireFrame.value)
        if fr["kind"] == "point":
            self._dots([fr["origin"]], COLORS["datum"])
        if self.name:
            tag = AIS_TextLabel()
            tag.SetText(TCollection_ExtendedString(f" {self.name.replace('_', ' ')} ", True))
            tag.SetPosition(_pnt(at))
            tag.SetHeight(max(12.0, 13.5 * self.core.scale))
            tag.SetFont(label_font())
            tag.SetDisplayType(Aspect_TODT_SUBTITLE)
            tag.SetColor(_color(COLORS["datum_text"]))
            tag.SetColorSubTitle(_color(COLORS["datum_fill"]))
            tag.SetZLayer(Graphic3d_ZLayerId_TopOSD)
            self.core.context.Display(tag, 0, -1, False)
            self.core.context.Deactivate(tag)
            self.ais.append(tag)
        self.drawn.append(f"preview:{fr['kind']}")

    def _chain(self) -> None:
        """The chain so far (solid), the next line to the cursor (dashed), the points it joins (diamonds) and what
        the cursor snaps to (outlined in its part's colour a little brighter, a marker at the point)."""
        from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeEdge

        from .line_chain import world_of

        spec, snap = self.spec or {}, self.snap
        on = spec.get("on") or (snap or {}).get("on")
        pts = [world_of(on, p) for p in spec.get("points") or []]
        c = _color(COLORS["datum"])

        def lines(edges, style, width) -> None:
            ais = AIS_Shape(_compound(edges))
            ais.SetColor(c)
            ais.SetWidth(width)
            ais.Attributes().SetWireAspect(Prs3d_LineAspect(c, style, width))
            self._show(ais, AIS_DisplayMode.AIS_WireFrame.value)

        segs = [BRepBuilderAPI_MakeEdge(_pnt(a), _pnt(b)).Edge() for a, b in zip(pts, pts[1:], strict=False)
                if math.dist(a, b) > 1e-6]
        if segs:
            lines(segs, Aspect_TOL_SOLID, 2.5)
            self.drawn.append(f"chain:{len(segs)}")
        if pts and snap is not None and math.dist(pts[-1], snap["world"]) > 1e-6:
            lines([BRepBuilderAPI_MakeEdge(_pnt(pts[-1]), _pnt(snap["world"])).Edge()], Aspect_TOL_DASH, 2.0)
            self.drawn.append("band")
        self._dots(pts, COLORS["datum"])  # its vertices, as the drawn lines' ends
        for j in spec.get("joins") or []:
            self.layer._glyph("datum", pts[j["at"]], COLORS["datum"])
        if snap is not None and snap.get("target") is not None:
            t = snap["target"]
            tone = self.layer.tone(t)
            if t.get("outline") or (t.get("marker") == "axis" and t.get("axis")):
                self.layer._target(t, tone, "snap")
            self.layer._glyph("vertex" if snap["marker"] in ("vertex", "chain", "own") else "center", snap["world"], tone)
            self.drawn.append(f"snap:{snap['marker']}")

    def _dots(self, points, color: str) -> None:
        """Points as dots (a reference point, the chain's vertices), as the viewport draws them."""
        from OCP.AIS import AIS_Point
        from OCP.Geom import Geom_CartesianPoint
        from OCP.Prs3d import Prs3d_PointAspect

        from .annotations import DOT_PX, disc

        px = max(5, int(round(DOT_PX * self.core.scale)))
        px += 1 - px % 2
        for p in points:
            ais = AIS_Point(Geom_CartesianPoint(_pnt(p)))
            ais.Attributes().SetPointAspect(Prs3d_PointAspect(_color(color), px, px, disc(px)))
            self._show(ais, 0)

    def _show(self, ais, mode: int) -> None:
        ais.SetZLayer(Graphic3d_ZLayerId_Topmost)
        self.core.context.Display(ais, mode, -1, False)
        self.core.context.Deactivate(ais)
        self.ais.append(ais)


# ----------------------------------------------------------------------------------------- the bar
def _fmt(v: float) -> str:
    return f"{v:.3f}".rstrip("0").rstrip(".") if v != int(v) else str(int(v))


def _where(spec: dict[str, Any]) -> str:
    near = spec.get("near")
    if spec["kind"] == "plane":
        return f"{_fmt(near if isinstance(near, (int, float)) else near[0])} mm off"
    return "(" + ", ".join(map(_fmt, near)) + ")"


class ReferenceBar(QFrame):
    """Shown while Point, Axis, Plane or Line is on: first what to pick (a primary plane), then the locked plane as a
    chip (its ✕ leaves it, as Esc does) and what a click does there: Point and Axis add one (Axis: square to the plane
    or in it), Line draws its chain, Plane shows how it holds the new plane, its freedom, the name and Add. No position
    or offset is typed: a reference starts where it was clicked and floats; dimensions place it."""

    changed = Signal(dict, str)  # the spec (for the preview) and the name
    addRequested = Signal(dict)  # {"name", "kind", "on", "near", "along", "about"}
    alongChanged = Signal(str)  # Axis on the locked plane: "normal" or one of its axes, for the next clicks
    leaveRequested = Signal()  # the plane chip's ✕: leave the locked plane
    dismissed = Signal()

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("referenceBar")
        self.setStyleSheet(f"QFrame#referenceBar {{ background:{ACCENT_TINT}; border-bottom:1px solid {ACCENT}; }}"
                           " QLabel { background:transparent; }")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(10, 4, 10, 4)
        layout.setSpacing(6)
        self.plane_chip = QToolButton()
        self.plane_chip.setObjectName("referencePlane")
        self.plane_chip.setToolTip("Leave this plane: the other planes come back and the view turns back (Esc)")
        self.plane_chip.setStyleSheet(f"QToolButton {{ border:1px solid {ACCENT}; border-radius:9px; padding:1px 8px; "
                                      "font-weight:600; }")
        self.plane_chip.clicked.connect(self.leaveRequested.emit)
        self.plane_chip.hide()
        layout.addWidget(self.plane_chip)
        self.label = QLabel()
        self.label.setObjectName("referenceWhat")
        self.label.setTextFormat(Qt.TextFormat.RichText)
        self.label.setMinimumWidth(40)
        layout.addWidget(self.label, 1)
        self.direction: dict[str, QToolButton] = {}
        self.direction_group = QButtonGroup(self)
        self.direction_group.setExclusive(True)
        for key in ("normal", "x", "y", "z"):
            b = QToolButton(checkable=True)
            b.setObjectName(f"reference_dir_{key}")
            b.clicked.connect(self._edited)
            self.direction_group.addButton(b)
            layout.addWidget(b)
            self.direction[key] = b
        self.dof = QLabel()
        self.dof.setObjectName("referenceDof")
        self.dof.setTextFormat(Qt.TextFormat.RichText)
        layout.addWidget(self.dof)
        self.name_label = QLabel("name")
        layout.addWidget(self.name_label)
        self.name = QLineEdit()
        self.name.setObjectName("reference_name")
        self.name.setPlaceholderText("optional")
        self.name.setToolTip("A name shows on its tag in the viewport; left empty, the reference has no tag")
        self.name.setFixedWidth(100)
        self.name.textEdited.connect(self._edited)
        self.name.returnPressed.connect(self._add)
        layout.addWidget(self.name)
        self.add = QPushButton("Add")
        self.add.setObjectName("referenceAdd")
        self.add.setStyleSheet(f"QPushButton {{ border:1px solid {ACCENT}; color:{ON_ACCENT}; background:{ACCENT}; "
                               "border-radius:5px; padding:3px 14px; font-weight:600; }")
        self.add.clicked.connect(self._add)
        layout.addWidget(self.add)
        close = QToolButton(text="✕")
        close.setObjectName("referenceClose")
        close.setToolTip("Done adding (Esc)")
        close.clicked.connect(self.dismissed.emit)
        layout.addWidget(close)
        self.kind: str | None = None
        self.spec: dict[str, Any] | None = None
        self.placing: str | None = None  # Point or Axis on this locked plane: a click adds one
        self.used: set[str] = set()
        self._fields = (*self.direction.values(), self.dof, self.name_label, self.name, self.add)

    def keyPressEvent(self, event) -> None:  # noqa: N802 - Qt API
        if event.key() == Qt.Key.Key_Escape:  # also while typing the name
            self.dismissed.emit()
            return
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self._add()
            return
        super().keyPressEvent(event)

    # ------------------------------------------------------------------ state
    def _chip(self, on: str | None) -> None:
        """The locked plane's chip (its ✕ leaves it), or none."""
        if on is None:
            self.plane_chip.hide()
            return
        self.plane_chip.setText(f"{PRIMARY[on]['label']} ({PRIMARY[on]['plane']})  ✕")
        self.plane_chip.show()

    def show_hint(self, kind: str, used: set[str]) -> None:
        """The tool is on and no primary plane is locked: say what to pick."""
        self.kind, self.spec, self.used, self.placing = kind, None, set(used), None
        for w in self._fields:
            w.setVisible(False)
        self._chip(None)
        what = ("to add on, seen in iso" if kind == "axis" else "to draw on, seen square-on" if kind in SKETCH
                else "it starts from")
        self.label.setText(f"<b>{TITLE[kind]}</b>: pick a primary plane, Top, Front or Right, {what} "
                           f'<span style="color:{MUTE}">(Esc ends)</span>')
        self.show()

    @staticmethod
    def _snapped(snap: dict[str, Any] | None, held: bool = True) -> str:
        """What the cursor snaps to, in words: ``≡ coincident with`` it, or only where it starts."""
        if not snap or not snap.get("label"):
            return ""
        mute = f'<span style="color:{MUTE}">'
        if not held:
            return f" · at <b>{snap['label']}</b> {mute}(starts there, not held)</span>"
        slides = f" {mute}(slides along it)</span>" if snap.get("free") == 1 else ""
        closes = " (closes the chain)" if snap.get("marker") == "chain" else ""
        return (f' · <span style="color:{COLORS["datum"]}">≡</span> coincident with <b>{snap["label"]}</b>'
                f"{closes}{slides}")

    def show_chain(self, spec: dict[str, Any] | None, snap: dict[str, Any] | None, on: str | None = None) -> None:
        """Line on its locked plane ``on``: the chain so far, what to do next, and what the cursor snaps to
        (app/line_chain.py)."""
        self.kind, self.spec, self.placing = "line", (dict(spec) if spec else None), None
        for w in self._fields:
            w.setVisible(False)
        on = (spec or {}).get("on") or on
        self._chip(on)
        mute = f'<span style="color:{MUTE}">'
        if spec is None:
            text = f"<b>Line</b>: click its first point; each click adds a line to the next {mute}(double-click ends)</span>"
        else:
            n = len(spec.get("points") or []) - 1
            done = f"{n} line{'s' if n != 1 else ''}" if n else "first point"
            text = (f"<b>Line on {PRIMARY[spec['on']]['label']} ({PRIMARY[spec['on']]['plane']})</b>: {done} · click "
                    f"the next point {mute}(double-click ends)</span>")
        self.label.setText(text + self._snapped(snap))
        self.show()

    def show_place(self, kind: str, on: str, along: str, snap: dict[str, Any] | None, held: bool = True) -> None:
        """Point or Axis on its locked plane ``on``: a click adds one where the cursor snaps (Axis: square to the
        plane, or in it along one of its axes), and what it snaps to."""
        self.kind, self.spec, self.placing = kind, None, kind
        for w in self._fields:
            w.setVisible(False)
        self._chip(on)
        if kind == "axis":
            u, v = in_plane(on)
            label = PRIMARY[on]["label"]
            for key, b in self.direction.items():
                b.setVisible(key in ("normal", u, v))
                b.setText(f"Square to {label}" if key == "normal" else f"Along {key.upper()}")
                b.setToolTip("Each axis square to the plane: it moves on it (2 free)" if key == "normal" else
                             f"Each axis in {label}, starting along {key.upper()}: it moves and turns in it (2 free)")
                b.setMinimumWidth(b.sizeHint().width())
            if along in self.direction:
                self.direction[along].setChecked(True)
        mute = f'<span style="color:{MUTE}">'
        snapped = self._snapped(snap, held)
        hint = "" if snapped else f" {mute}(Esc leaves the plane)</span>"  # the snap needs the room
        self.label.setText(f"<b>{TITLE[kind]}</b>: click to add one{hint}{snapped}")
        self.show()

    def show_for(self, spec: dict[str, Any], used: set[str] | None = None) -> None:
        """A primary plane is picked: how it holds the reference, its freedom and its name (a new name only when
        the plane changed)."""
        if spec["kind"] == "line":
            self.show_chain(spec, None)
            return
        self.placing = None
        self._chip(spec["on"])
        same = self.spec is not None and self.spec.get("on") == spec["on"] and self.spec.get("kind") == spec["kind"]
        self.kind, self.spec = spec["kind"], dict(spec)
        if used is not None:
            self.used = set(used)
        kind, on = spec["kind"], spec["on"]
        u, v = in_plane(on)
        label = PRIMARY[on]["label"]
        keys = ("normal", u, v) if kind in ("axis", "plane") else ()
        for key, b in self.direction.items():
            b.setVisible(key in keys)
            if kind == "axis":
                b.setText(f"Square to {label}" if key == "normal" else f"In {label}, along {key.upper()}")
                b.setToolTip("The axis square to the plane: it moves on it (2 free)" if key == "normal" else
                             f"The axis in the plane, starting along {key.upper()}: it moves and turns in it (2 free)")
            elif kind == "plane":
                b.setText(f"Parallel to {label}" if key == "normal" else f"Tilts about {key.upper()}")
                b.setToolTip("The plane parallel: it moves along the normal (1 free)" if key == "normal" else
                             f"The plane tilts about {key.upper()} and moves along its normal (2 free)")
            b.setMinimumWidth(b.sizeHint().width())  # never elided: the label gives way first
        current = spec.get("along", "normal") if kind == "axis" else (spec.get("about") or "normal")
        if current in self.direction and kind in ("axis", "plane"):
            self.direction[current].setChecked(True)
        for w in (self.dof, self.name_label, self.name, self.add):
            w.setVisible(True)
        if not same:
            self.name.clear()  # a new reference starts unnamed: no tag in the viewport until it has a name
        self._describe()
        self.show()

    def _describe(self) -> None:
        spec = self.spec or {}
        self.label.setText(f"<b>{describe(spec)}</b>, {held(spec)} "
                           f'<span style="color:{MUTE}">starts {_where(spec)}</span>')
        try:
            n = free(spec_check(spec))
        except GeometryError:
            n = 0
        self.dof.setText(f'<span style="color:{COLORS["datum"]}"><b>{n} DOF free</b></span>'
                         f'<span style="color:{MUTE}">: dimensions place it</span>')

    def values(self) -> dict[str, Any] | None:
        """The spec with the chosen hold; None for Line, whose chain is written when it ends."""
        if self.spec is None or self.spec.get("kind") == "line":
            return None
        spec = dict(self.spec)
        checked = next((k for k, b in self.direction.items() if b.isChecked() and b.isVisible()), "normal")
        if spec["kind"] == "axis":
            spec["along"] = checked
        if spec["kind"] == "plane":
            near = spec["near"]
            offset = near if isinstance(near, (int, float)) else near[0]
            spec["about"] = None if checked == "normal" else checked
            spec["near"] = offset if spec["about"] is None else [offset, 0.0]
        return spec

    def _edited(self) -> None:
        if self.placing == "axis":  # the hold of the axes the next clicks add
            checked = next((k for k, b in self.direction.items() if b.isChecked() and b.isVisible()), "normal")
            self.alongChanged.emit(checked)
            return
        spec = self.values()
        if spec is not None:
            self.spec = spec
            self._describe()
            self.changed.emit(spec, self.name.text().strip())

    def _add(self) -> None:
        spec = self.values()
        name = self.name.text().strip()
        if spec is None:
            return
        try:
            spec_check(spec)
        except GeometryError:
            return
        if not name:  # unnamed: an id of its kind (point_3), which draws no tag
            name = next_name(spec["kind"], self.used)
        self.addRequested.emit({"name": name, **{k: spec.get(k) for k in ("kind", "on", "near", "along", "about")}})


def next_name(kind: str, used: set[str]) -> str:
    n = 1
    while f"{kind}_{n}" in used:
        n += 1
    return f"{kind}_{n}"

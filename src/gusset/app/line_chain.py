"""The Line tool's chain, as in a SolidWorks sketch: where the next point goes, and what it joins. OCP only.

With **Line** on, each click on its plane (a primary plane, a part's flat face, a plane datum or a reference plane:
its sketch plane, ``references.basis``) adds a point and the line to it from the one before; the next line
follows the cursor (dashed). The first click picks the plane, and every point after it stays on that plane. A
double-click (or Esc) ends the chain, and the window writes it as one undoable step (``add_polyline``): one reference
line per segment, each end coincident with the next one's start (decided with Faraz on 2026-12-08, Scratchpad mockup
"Polyline Line tool").

While placing a point the cursor snaps, nearest first, to:

* a **vertex on the plane**: the origin, a reference point, a reference line's start, middle or end, a part's vertex
  or point datum that lies on the plane, or one of the chain's own points: its first closes the chain and ends it,
  another joins the new point to it and the chain goes on;
* an **axis that crosses the plane**: a part's axis datum, a reference axis or line, where it pierces the plane (one
  lying in the plane: its nearest point, the point slides along it);
* a part's **straight edge** that crosses the plane, where it pierces it, found from the part's geometry (seen
  square-on such an edge is a dot behind a face); one lying in the plane: its nearest point, under the cursor;
* a part's **round face** that crosses the plane, where its axis pierces the plane;
* a **plane that cuts it**: a reference plane, or another primary plane (hidden while the plane is locked), on the
  line where it cuts the plane (the point slides along it);
* a part's **flat face** that crosses the plane, on the line where it cuts the plane (the point slides along it),
  found from the part's geometry too;
* else the cursor's spot, in whole millimetres.

What it snaps to lights up (an edge or face outlined, an axis drawn, a marker at the point, in the part's own colour a
little brighter) and the click holds that point coincident with it. A curved edge is not offered: Gusset measures a
circle edge as its axis, so "on the edge" would hold the wrong thing.
"""

from __future__ import annotations

import math
from typing import Any

from .. import topology
from ..assembly.references import PRIMARY, end_point, primary_basis, primary_frame

ON_PLANE = 1e-3  # mm: a vertex this near the plane lies on it
SEG_TOL = 1e-6  # of an edge's length: a pierce point this far past an end is still on the edge


# ----------------------------------------------------------------------------------------- math
def _dot(a, b) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _sub(a, b) -> list[float]:
    return [a[0] - b[0], a[1] - b[1], a[2] - b[2]]


def _add(a, b, s: float = 1.0) -> list[float]:
    return [a[0] + s * b[0], a[1] + s * b[1], a[2] + s * b[2]]


def _cross(a, b) -> list[float]:
    return [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]]


def _unit(a) -> list[float]:
    n = math.sqrt(_dot(a, a))
    return [x / n for x in a] if n > 1e-12 else []


def B(on) -> dict[str, Any]:  # noqa: N802 - the sketch plane: a basis, or a primary plane's name
    """The sketch plane ``on`` as a basis (``references.basis``): a primary plane's name reads as its own."""
    return on if isinstance(on, dict) else primary_basis(on)


def height(on, world) -> float:
    """How far a world point is off the plane ``on``, along its normal."""
    b = B(on)
    return _dot(_sub(world, b["origin"]), b["n"])


def uv_of(on, world) -> tuple[float, float]:
    b = B(on)
    w = _sub(world, b["origin"])
    return _dot(w, b["u"]), _dot(w, b["v"])


def world_of(on, uv) -> list[float]:
    b = B(on)
    o, u, v = b["origin"], b["u"], b["v"]
    return [o[i] + uv[0] * u[i] + uv[1] * v[i] + 0.0 for i in range(3)]


def on_plane(on, world, tol: float = ON_PLANE) -> bool:
    return abs(height(on, world)) <= tol


def pierce(on, p, d, cursor, segment: float | None = None) -> tuple[list[float], int] | None:
    """Where the line through ``p`` along ``d`` meets the plane ``on``, and the freedom a point held on the
    line keeps there: crossing, the point itself (0); lying in the plane, the nearest point to ``cursor`` (1, it
    slides along it); else None. ``segment``: the line is the segment from ``p`` to ``p + segment * d`` (``d`` a
    unit vector), and the point must lie on it."""
    n = B(on)["n"]
    dn = _dot(d, n)
    if abs(dn) > 1e-9:
        t = -height(on, p) / dn
        if segment is not None and not -SEG_TOL * segment - 1e-9 <= t <= segment * (1 + SEG_TOL) + 1e-9:
            return None
        return _add(p, d, t), 0
    if abs(height(on, p)) > ON_PLANE:
        return None
    t = _dot(_sub(cursor, p), d)
    if segment is not None:
        t = max(0.0, min(segment, t))
    return _add(p, d, t), 1


def cut(on, c, m, cursor) -> list[float] | None:
    """The point nearest ``cursor`` on the line where the plane through ``c`` with normal ``m`` cuts the plane
    ``on``; None where they are parallel."""
    b = B(on)
    n = b["n"]
    d = _unit(_cross(n, m))
    if not d:
        return None
    # a point on both planes: in the plane ``on``, along the direction in it square to the cut
    w = _unit(_cross(d, n))
    wm = _dot(w, m)
    if abs(wm) < 1e-12:
        return None
    base = _add(b["origin"], w, _dot(_sub(c, b["origin"]), m) / wm)
    return _add(base, d, _dot(_sub(cursor, base), d))


# ------------------------------------------------------------------------------------- snapping
def _round(world) -> list[float]:
    return [round(v, 4) + 0.0 for v in world]


def _px(core, world) -> tuple[float, float]:
    x, y = core.view.Convert(float(world[0]), float(world[1]), float(world[2]))
    return float(x), float(y)


def _plane_hit(core, on, x: int, y: int) -> list[float] | None:
    from .reference_tool import _hit, _ray

    origin, direction = _ray(core.view, x, y)
    hit = _hit(origin, direction, on)
    return hit[1] if hit else None


def _vertices(core, tool, on) -> list[tuple[list[float], dict[str, Any]]]:
    """Every point a chain's vertex can join on the plane ``on``: (world, target)."""
    from .reference_tool import reference_target, shown_references

    out: list[tuple[list[float], dict[str, Any]]] = []
    seen_origin = False
    for name, fr in shown_references(core):
        if fr["kind"] == "point" and on_plane(on, fr["origin"]):
            out.append((list(fr["origin"]), reference_target(name, fr)))
            seen_origin = seen_origin or name == "origin"
        elif fr["kind"] == "line" and fr.get("ends"):
            for at in ("start", "mid", "end"):
                p = end_point(fr, at)
                if on_plane(on, p):
                    out.append((p, reference_target(name, fr, at)))
    if (not seen_origin and "reference:origin" not in core.annotations.hidden  # on every primary plane, drawn or not
            and on_plane(on, [0.0, 0.0, 0.0])):
        out.append(([0.0, 0.0, 0.0], reference_target("origin", primary_frame("origin"))))
    from .dimension_tool import world_frame

    for name, item in core.items.items():
        if not item.instance or item.flat:
            continue
        for wv, vi in tool.part_vertices(item, on):
            out.append((wv, {"component": name, "topology": "vertex", "index": vi, "point": None, "marker": "vertex",
                             "world": wv, "element": {"kind": "point", "p": wv, "d": [0.0, 0.0, 1.0]}}))
        for dname, fr in (item.datums or {}).items():
            if fr.get("kind") != "point":
                continue
            w = world_frame(item.trsf(), fr)
            if on_plane(on, w["origin"]):
                out.append((w["origin"], {"component": name, "topology": "datum", "name": dname, "marker": "datum",
                                          "world": w["origin"], "element": {"kind": "point", "p": w["origin"],
                                                                            "d": w["z"]}}))
    return out


def _axes(core, on, x: int, y: int, cursor, radius: float):
    """An axis datum, reference axis or reference line drawn near (x, y) that meets the plane: (pixels, point,
    freedom, target)."""
    from OCP.BRep import BRep_Tool
    from OCP.TopExp import TopExp
    from OCP.TopoDS import TopoDS

    from .dimension_tool import seg_distance, world_frame
    from .reference_tool import reference_target, shown_references

    best = None

    def consider(span, p, d, target, segment=None):
        nonlocal best
        dist = seg_distance(x, y, _px(core, span[0]), _px(core, span[1]))
        if dist > radius or (best is not None and dist >= best[0]):
            return
        hit = pierce(on, p, d, cursor, segment)
        if hit is not None:
            best = (dist, hit[0], hit[1], target)

    for name, item in core.items.items():
        if not item.instance:
            continue
        for dname, fr in (item.datums or {}).items():
            if fr.get("kind") != "axis":
                continue
            w = world_frame(item.trsf(), fr)
            span = core.snapper._axis_span(item, w)
            consider(span, w["origin"], w["z"], {"component": name, "topology": "datum", "name": dname,
                                                 "marker": "axis", "axis": span, "world": w["origin"],
                                                 "element": {"kind": "axis", "p": w["origin"], "d": w["z"]}})
    size = core.annotations._scene_size()
    for name, fr in shown_references(core):
        if fr["kind"] == "line" and fr.get("ends"):
            a, b = fr["ends"]
            d = _unit(_sub(b, a))
            if d:
                t = reference_target(name, fr)
                consider([a, b], a, d, {**t, "marker": "axis", "axis": [a, b]}, math.dist(a, b))
        elif fr["kind"] == "axis":
            edges = core.annotations.reference_edges(fr, size)[0]
            e = TopoDS.Edge(edges[0])
            ends = [BRep_Tool.Pnt_s(TopExp.FirstVertex_s(e)), BRep_Tool.Pnt_s(TopExp.LastVertex_s(e))]
            span = [[p.X(), p.Y(), p.Z()] for p in ends]
            consider(span, fr["origin"], fr["z"], {**reference_target(name, fr), "marker": "axis", "axis": span})
    return best


def _pierces(core, tool, on, x: int, y: int, radius: float):
    """A part's straight edge or round face whose line crosses the plane ``on`` at a point drawn near (x, y): (pixels,
    point, target). Found from the geometry, not the hover: seen square-on such an edge is a dot behind a face."""
    from .dimension_tool import outline_edges

    best = None
    for name, item in core.items.items():
        if not item.instance or item.flat:
            continue
        for world, topo, index, p, d in tool.part_pierces(item, on):
            if world is None:
                continue  # a flat face: _flat
            dist = math.dist(_px(core, world), (x, y))
            if dist > radius or (best is not None and dist >= best[0]):
                continue
            best = (dist, world, name, item, topo, index, p, d)
    if best is None:
        return None
    _dist, world, name, item, topo, index, p, d = best
    local = core.snapper.maps(item.shape)[topo].FindKey(index)
    target = {"component": name, "topology": topo, "index": index, "point": None,
              "marker": "edge" if topo == "edge" else "axis", "world": world,
              "outline": outline_edges(local, topo, item.trsf()), "element": {"kind": "axis", "p": p, "d": d}}
    return best[0], world, target


def _flat(core, tool, on, x: int, y: int, cursor, radius: float):
    """A part's flat face that cuts the plane ``on`` on a line passing near (x, y), the cursor's nearest point on it
    lying on the face: (pixels, point, target)."""
    from OCP.BRepClass import BRepClass_FaceClassifier
    from OCP.gp import gp_Pnt
    from OCP.TopAbs import TopAbs_IN, TopAbs_ON
    from OCP.TopoDS import TopoDS

    from .dimension_tool import outline_edges

    spot = [float(round(c)) for c in cursor]  # it slides in whole millimetres
    best = None
    for name, item in core.items.items():
        if not item.instance or item.flat:
            continue
        for _w, topo, index, c, m in tool.part_pierces(item, on):
            if topo != "flat":
                continue
            p = cut(on, c, m, cursor)
            if p is None:
                continue
            dist = math.dist(_px(core, p), (x, y))
            if dist > radius or (best is not None and dist >= best[0]):
                continue
            p = cut(on, c, m, spot) or p
            local = core.snapper.maps(item.shape)["face"].FindKey(index)
            q = gp_Pnt(*p).Transformed(item.trsf().Inverted())
            if BRepClass_FaceClassifier(TopoDS.Face(local), q, 1e-4).State() not in (TopAbs_IN, TopAbs_ON):
                continue
            best = (dist, p, {"component": name, "topology": "face", "index": index, "point": None, "marker": "face",
                              "world": p, "outline": outline_edges(local, "face", item.trsf()),
                              "element": {"kind": "plane", "p": c, "d": m}})
    return best


def _traces(core, on, x: int, y: int, cursor, radius: float):
    """A reference plane, or a primary plane, that cuts the plane ``on`` on a line passing near (x, y): (pixels,
    the point on the line nearest the cursor, target). The primary planes count while hidden: the locked plane hides
    them, and their traces are its axes; one the user hid (``app/visibility.py``) does not."""
    from ..assembly.references import BUILTIN, ORIGIN, on_key
    from .reference_tool import reference_target, shown_references

    key = B(on)["key"]
    planes = [(name, fr) for name, fr in shown_references(core) if fr["kind"] == "plane" and name != key
              and on_key({"kind": "reference", "name": name}) != key]
    names = {name for name, _fr in planes}
    planes += [(b, primary_frame(b)) for b in BUILTIN if b not in (key, ORIGIN) and b not in names
               and f"reference:{b}" not in core.annotations.hidden]
    reach = 0.6 * core.annotations._scene_size() + core.annotations.primary_size()
    best = None
    for name, fr in planes:
        p = cut(on, fr["origin"], fr["z"], cursor)
        if p is None:
            continue
        dist = math.dist(_px(core, p), (x, y))
        p = cut(on, fr["origin"], fr["z"], [float(round(c)) for c in cursor]) or p  # it slides in whole millimetres
        if dist > radius or (best is not None and dist >= best[0]):
            continue
        d = _unit(_cross(B(on)["n"], fr["z"]))
        t = reference_target(name, fr)
        best = (dist, p, {**t, "marker": "axis", "axis": [_add(p, d, -reach), _add(p, d, reach)], "trace": True,
                          "world": p})
    return best


def _part(core, tool, on, x: int, y: int, cursor) -> tuple[list[float], int, dict[str, Any]] | None:
    """The part's edge or face under (x, y), where the chain's point goes on it and its freedom there."""
    from OCP.BRep import BRep_Tool
    from OCP.BRepAdaptor import BRepAdaptor_Curve, BRepAdaptor_Surface
    from OCP.BRepClass import BRepClass_FaceClassifier
    from OCP.GeomAbs import GeomAbs_Cone, GeomAbs_Cylinder, GeomAbs_Line, GeomAbs_Plane
    from OCP.gp import gp_Pnt
    from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE, TopAbs_IN, TopAbs_ON
    from OCP.TopoDS import TopoDS

    from ..assembly.frames import FrameError, ref_frame
    from .dimension_tool import outline_edges, topabs, world_frame

    core.ensure_selection()
    core.context.MoveTo(x, y, core.view, False)
    if not (core.context.HasDetected() and core.context.HasDetectedShape()):
        return None
    interactive = core.context.DetectedInteractive()
    name = core._name_of(interactive) if interactive is not None else None
    item = core.items.get(name) if name else None
    sub = core.context.DetectedShape()
    if item is None or item.flat or not item.instance or sub.ShapeType() not in (TopAbs_FACE, TopAbs_EDGE):
        return None
    topo = "face" if sub.ShapeType() == TopAbs_FACE else "edge"
    trsf = item.trsf()
    index, _local = topology.local_subshape(item.shape, sub, topabs()[topo], trsf)
    if not index:
        return None
    local = core.snapper.maps(item.shape)[topo].FindKey(index)
    target = {"component": name, "topology": topo, "index": index, "point": None, "marker": topo,
              "outline": outline_edges(local, topo, trsf)}

    def world(p) -> list[float]:
        q = p.Transformed(trsf)
        return [q.X(), q.Y(), q.Z()]

    if topo == "edge":
        curve = BRepAdaptor_Curve(TopoDS.Edge(local))
        if curve.GetType() != GeomAbs_Line:
            return None  # a curved edge: measured as its axis, so "on it" would hold the wrong thing
        a, b = world(curve.Value(curve.FirstParameter())), world(curve.Value(curve.LastParameter()))
        d = _unit(_sub(b, a))
        if not d:
            return None
        hit = pierce(on, a, d, cursor, math.dist(a, b))
        if hit is None:
            return None
        target["element"] = {"kind": "axis", "p": a, "d": d}
        target["world"] = hit[0]
        return hit[0], hit[1], target
    surf = BRepAdaptor_Surface(TopoDS.Face(local))
    kind = surf.GetType()
    try:
        fr = world_frame(trsf, ref_frame(local, "face"))
    except FrameError:
        return None
    if kind in (GeomAbs_Cylinder, GeomAbs_Cone):
        # its axis where it pierces the plane, when the face reaches across the plane
        ds = [height(on, world(BRep_Tool.Pnt_s(TopoDS.Vertex(v)))) for v in _face_vertices(local)]
        if not ds or min(ds) > ON_PLANE or max(ds) < -ON_PLANE:
            return None
        hit = pierce(on, fr["origin"], fr["z"], cursor)
        if hit is None:
            return None
        target.update(marker="axis", world=hit[0], element={"kind": "axis", "p": fr["origin"], "d": fr["z"]})
        return hit[0], hit[1], target
    if kind != GeomAbs_Plane:
        return None
    p = cut(on, fr["origin"], fr["z"], cursor)
    if p is None:
        return None
    inv = trsf.Inverted()
    q = gp_Pnt(*p).Transformed(inv)
    state = BRepClass_FaceClassifier(TopoDS.Face(local), q, 1e-4).State()
    if state not in (TopAbs_IN, TopAbs_ON):
        return None
    target["world"] = p
    target["element"] = {"kind": "plane", "p": fr["origin"], "d": fr["z"]}
    return p, 1, target


def _face_vertices(face) -> list[Any]:
    from OCP.TopAbs import TopAbs_VERTEX

    from ..geometry import indexed_map

    m = indexed_map(face, TopAbs_VERTEX)
    return [m.FindKey(i) for i in range(1, m.Extent() + 1)]


def start_plane(core, x: int, y: int) -> dict[str, Any] | None:
    """Before the chain's first point, with no plane under (x, y): the plane of a reference point or a reference
    line's end drawn near the cursor (its own sketch plane, else the primary plane it lies on), so a chain can start
    on one."""
    from .dimension_tool import SNAP_PX
    from .reference_tool import shown_references

    best = None
    for _name, fr in shown_references(core):
        if fr["kind"] == "point":
            pts = [fr["origin"]]
        elif fr["kind"] == "line" and fr.get("ends"):
            pts = [end_point(fr, at) for at in ("start", "mid", "end")]
        else:
            continue
        for p in pts:
            own = fr["basis"] if fr.get("basis") else primary_basis(fr["on"]) if isinstance(fr.get("on"), str) and fr["on"] in PRIMARY else None
            planes = ([own] if own else []) + [primary_basis(on) for on in PRIMARY if not own or own["key"] != on]
            on = next((on for on in planes if on_plane(on, p)), None)
            d = math.dist(_px(core, p), (x, y))
            if on is not None and d <= SNAP_PX * core.scale and (best is None or d < best[0]):
                best = (d, on)
    return B(best[1]) if best else None


def find_snap(core, tool, on, x: int, y: int, points: list[list[float]]) -> dict[str, Any] | None:
    """Where a click at (x, y) (physical pixels) puts the chain's next point on the plane ``on`` (a basis, or a primary
    plane's name), and what it joins: ``{"on" (the plane's key), "uv", "world", "join" (the ref add_polyline takes, or
    None), "target", "label", "marker", "free"}``. None when the line of sight misses the plane."""
    from .dimension_tool import SNAP_PX, describe, ref_of

    cursor = _plane_hit(core, on, x, y)
    if cursor is None:
        return None
    radius = SNAP_PX * core.scale
    key = B(on)["key"]

    def out(world, target, marker, free) -> dict[str, Any]:
        world = _round(world)
        uv = tuple(round(c, 4) + 0.0 for c in uv_of(on, world))
        if target is None:
            return {"on": key, "uv": uv, "world": world, "join": None, "target": None, "label": "", "marker": None,
                    "free": 2}
        if marker in ("chain", "own"):  # the chain's own vertex: its first closes it, another joins it there
            j = target["vertex"]
            return {"on": key, "uv": uv, "world": world, "join": {"vertex": j}, "target": target,
                    "label": "the chain's first point" if j == 0 else f"the chain's point {j + 1}", "marker": marker,
                    "free": free}
        return {"on": key, "uv": uv, "world": world, "join": ref_of(target), "target": target,
                "label": describe(target), "marker": marker, "free": free}

    # a vertex on the plane, nearest on the screen
    best = None
    cands = []
    # the chain's own vertices first: its first point closes it (from the third point on); any other but the last
    # (where the next line starts) joins it there and the chain goes on
    for j, p in enumerate(points[:-1]):
        if j == 0 and len(points) < 3:
            continue
        w = world_of(on, p)
        cands.append((w, {"marker": "chain" if j == 0 else "own", "vertex": j, "world": w}))
    cands += _vertices(core, tool, on)
    for w, t in cands:
        d = math.dist(_px(core, w), (x, y))
        if d <= radius and (best is None or d < best[0] - 1e-9):
            best = (d, w, t)
    if best is not None:
        t = best[2]
        marker = t["marker"] if t.get("marker") in ("chain", "own") else "vertex"
        return _unlit(core, out(best[1], t, marker, 0))
    axis = _axes(core, on, x, y, cursor, radius)
    if axis is not None:
        return _unlit(core, out(axis[1], axis[3], "axis", axis[2]))
    pin = _pierces(core, tool, on, x, y, radius)
    if pin is not None:  # a part's edge or round face whose line pins the point
        core.context.MoveTo(-10000, -10000, core.view, False)
        return out(pin[1], pin[2], pin[2]["marker"], 0)
    part = _part(core, tool, on, x, y, cursor)
    if part is not None and part[1] == 0:
        return out(part[0], part[2], part[2]["marker"], part[1])
    trace = _traces(core, on, x, y, cursor, radius)
    if trace is not None:
        return _unlit(core, out(trace[1], trace[2], "trace", 1))
    face = _flat(core, tool, on, x, y, cursor, radius)
    if face is not None:
        return _unlit(core, out(face[1], face[2], "face", 1))
    if part is not None:
        return out(part[0], part[2], part[2]["marker"], part[1])
    return _unlit(core, out([float(round(c)) for c in cursor], None, None, 2))  # whole millimetres


def _unlit(core, snap: dict[str, Any]) -> dict[str, Any]:
    """A snap that is not on a part's face or edge: no part stays lit from an earlier hover."""
    core.context.MoveTo(-10000, -10000, core.view, False)
    return snap

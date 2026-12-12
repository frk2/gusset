"""What a Show me measures and points at, on the real geometry (OCP only: no part code runs here).

A scratchpad view's notes and dimensions name faces, edges or bodies (``{component, topology, index}``, as
``get_selection`` gives them, or ``{component, topology, near: [x, y, z]}``: the face or edge nearest to a point in
the part's own coordinates) or world points ``[x, y, z]``. Gusset measures every dimension itself, so the number on
the model is the model's: ``{"between": [a, b]}`` is the shortest distance between two of them, ``{"of": ref}`` a
circular edge's or a cylinder's diameter, or a straight edge's length.

``lookup(component)`` gives ``(shape, trsf)`` for an instance (or a part's first instance): the viewer passes its scene
items, the scratchpad tool the staged builds where the assembly puts them.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from OCP.Bnd import Bnd_Box
from OCP.BRep import BRep_Tool
from OCP.BRepAdaptor import BRepAdaptor_Curve, BRepAdaptor_Surface
from OCP.BRepBndLib import BRepBndLib
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeVertex
from OCP.BRepExtrema import BRepExtrema_DistShapeShape
from OCP.GeomAbs import GeomAbs_Circle, GeomAbs_Cylinder, GeomAbs_Line
from OCP.gp import gp_Pnt
from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE, TopAbs_VERTEX
from OCP.TopLoc import TopLoc_Location
from OCP.TopoDS import TopoDS, TopoDS_Shape

from .geometry import indexed_map

Lookup = Callable[[str], "tuple[TopoDS_Shape, Any] | None"]


class MeasureError(ValueError):
    pass


def is_point(target: Any) -> bool:
    return isinstance(target, list | tuple) and len(target) == 3


def resolve(target: Any, lookup: Lookup) -> TopoDS_Shape:
    """A ref or a point as a world shape (a point: a vertex)."""
    if is_point(target):
        return BRepBuilderAPI_MakeVertex(gp_Pnt(*[float(v) for v in target])).Vertex()
    if not isinstance(target, dict) or not target.get("component"):
        raise MeasureError("each end is a ref {component, topology, index} or a point [x, y, z]")
    found = lookup(str(target["component"]))
    if found is None:
        raise MeasureError(f"{target['component']} is not in the model shown")
    shape, trsf = found
    topo = target.get("topology") or "body"
    if topo in ("face", "edge"):
        m = indexed_map(shape, TopAbs_FACE if topo == "face" else TopAbs_EDGE)
        index = int(target.get("index") or 0) or index_near(shape, topo, target.get("near"))
        if not 1 <= index <= m.Extent():
            raise MeasureError(f"{target['component']} has no {topo} {index} (it has {m.Extent()})")
        shape = m.FindKey(index)
    return shape.Moved(TopLoc_Location(trsf)) if trsf is not None else shape


def index_near(shape: TopoDS_Shape, topology: str, near: Any) -> int:
    """The face or edge of ``shape`` nearest to ``near`` (a point in the shape's own coordinates: the part's, as its
    code and ``part_diff`` give them), as ``get_selection`` numbers them; 0 when there is no point."""
    if not is_point(near):
        return 0
    m = indexed_map(shape, TopAbs_FACE if topology == "face" else TopAbs_EDGE)
    point = BRepBuilderAPI_MakeVertex(gp_Pnt(*[float(v) for v in near])).Vertex()
    best, at = float("inf"), 0
    for i in range(1, m.Extent() + 1):
        if topology == "edge" and _seam(shape, m.FindKey(i)):
            continue  # a cylinder's seam is not an edge anyone means
        dist = BRepExtrema_DistShapeShape(m.FindKey(i), point)
        if dist.IsDone() and dist.Value() < best - 1e-9:
            best, at = dist.Value(), i
    return at


def _seam(shape: TopoDS_Shape, edge: TopoDS_Shape) -> bool:
    from OCP.BRep import BRep_Tool
    from OCP.TopExp import TopExp_Explorer
    from OCP.TopoDS import TopoDS

    e = TopoDS.Edge(edge)
    exp = TopExp_Explorer(shape, TopAbs_FACE)
    while exp.More():
        if BRep_Tool.IsClosed_s(e, TopoDS.Face(exp.Current())):
            return True
        exp.Next()
    return False


def face_middle(face: TopoDS_Shape) -> list[float]:
    """A face's middle in its parameters: on its surface, but off the face itself when that middle is in a hole (an
    axle's end with a centre hole, a washer)."""
    s = BRepAdaptor_Surface(TopoDS.Face(face))
    p = s.Value((s.FirstUParameter() + s.LastUParameter()) / 2, (s.FirstVParameter() + s.LastVParameter()) / 2)
    return [p.X(), p.Y(), p.Z()]


def anchor(shape: TopoDS_Shape) -> list[float]:
    """A point on ``shape`` for a note's leader: a face's middle (``face_middle``), or, when that falls in a hole, the
    point of the face nearest to it; an edge's middle; else the middle of its box."""
    if shape.ShapeType() == TopAbs_FACE:
        mid = face_middle(shape)
        dist = BRepExtrema_DistShapeShape(shape, BRepBuilderAPI_MakeVertex(gp_Pnt(*mid)).Vertex())
        if dist.IsDone() and dist.NbSolution() and dist.Value() > 1e-6:
            return _xyz(dist.PointOnShape1(1))
        return mid
    if shape.ShapeType() == TopAbs_EDGE:
        c = BRepAdaptor_Curve(TopoDS.Edge(shape))
        p = c.Value((c.FirstParameter() + c.LastParameter()) / 2)
        return [p.X(), p.Y(), p.Z()]
    if shape.ShapeType() == TopAbs_VERTEX:
        p = BRep_Tool.Pnt_s(TopoDS.Vertex(shape))
        return [p.X(), p.Y(), p.Z()]
    box = Bnd_Box()
    BRepBndLib.Add_s(shape, box)
    if box.IsVoid():
        raise MeasureError("nothing to point at")
    lo, hi = box.CornerMin(), box.CornerMax()
    return [(lo.X() + hi.X()) / 2, (lo.Y() + hi.Y()) / 2, (lo.Z() + hi.Z()) / 2]


def point_of(target: Any, lookup: Lookup) -> list[float]:
    if is_point(target):
        return [float(v) for v in target]
    return anchor(resolve(target, lookup))


def _fmt(mm: float) -> str:
    return f"{mm:.3g}" if mm < 100 else f"{mm:.1f}".rstrip("0").rstrip(".")


def _xyz(p: gp_Pnt) -> list[float]:
    return [p.X(), p.Y(), p.Z()]


def size(shape: TopoDS_Shape) -> dict[str, Any]:
    """A circular edge's or a cylinder's diameter, or a straight edge's length."""
    if shape.ShapeType() == TopAbs_EDGE:
        c = BRepAdaptor_Curve(TopoDS.Edge(shape))
        if c.GetType() == GeomAbs_Circle:
            circ = c.Circle()
            r = circ.Radius()
            centre = circ.Location()
            rim = c.Value(c.FirstParameter())
            far = gp_Pnt(2 * centre.X() - rim.X(), 2 * centre.Y() - rim.Y(), 2 * centre.Z() - rim.Z())
            return {"kind": "diameter", "value": 2 * r, "a": _xyz(far), "b": _xyz(rim)}
        if c.GetType() == GeomAbs_Line:
            a, b = c.Value(c.FirstParameter()), c.Value(c.LastParameter())
            return {"kind": "length", "value": a.Distance(b), "a": _xyz(a), "b": _xyz(b)}
        raise MeasureError("of: a circular edge (its diameter), a cylinder or a straight edge (its length)")
    if shape.ShapeType() == TopAbs_FACE:
        s = BRepAdaptor_Surface(TopoDS.Face(shape))
        if s.GetType() == GeomAbs_Cylinder:
            cyl = s.Cylinder()
            r = cyl.Radius()
            v = (s.FirstVParameter() + s.LastVParameter()) / 2
            rim = s.Value(s.FirstUParameter(), v)
            ax = cyl.Axis()
            o, d = ax.Location(), ax.Direction()
            t = (rim.X() - o.X()) * d.X() + (rim.Y() - o.Y()) * d.Y() + (rim.Z() - o.Z()) * d.Z()
            centre = gp_Pnt(o.X() + d.X() * t, o.Y() + d.Y() * t, o.Z() + d.Z() * t)
            far = gp_Pnt(2 * centre.X() - rim.X(), 2 * centre.Y() - rim.Y(), 2 * centre.Z() - rim.Z())
            return {"kind": "diameter", "value": 2 * r, "a": _xyz(far), "b": _xyz(rim)}
    raise MeasureError("of: a circular edge (its diameter), a cylinder or a straight edge (its length)")


def measure(spec: dict[str, Any], lookup: Lookup) -> dict[str, Any]:
    """One dimension, measured: ``{kind, value, text, a, b, label}`` (``a`` and ``b`` in world coordinates)."""
    label = str(spec.get("label") or "")[:40]
    if spec.get("of") is not None:
        out = size(resolve(spec["of"], lookup))
    else:
        ends = spec.get("between")
        if not isinstance(ends, list | tuple) or len(ends) != 2:
            raise MeasureError('a dimension is {"between": [a, b]} or {"of": ref}')
        a, b = (resolve(e, lookup) for e in ends)
        dist = BRepExtrema_DistShapeShape(a, b)
        if not dist.IsDone() or dist.NbSolution() < 1:
            raise MeasureError("cannot measure between those two")
        out = {"kind": "distance", "value": dist.Value(), "a": _xyz(dist.PointOnShape1(1)),
               "b": _xyz(dist.PointOnShape2(1))}
    prefix = "Ø" if out["kind"] == "diameter" else ""
    out["text"] = f"{prefix}{_fmt(out['value'])} mm"
    out["label"] = label
    return out


def instance_lookup(results: dict[str, dict[str, Any]], scene: dict[str, dict[str, Any]]) -> Lookup:
    """``lookup`` over a project's builds (``service.results``) placed as its solved assembly places them
    (``taskdiff.scene_of``): an instance by name, or a part or component by name (its first instance, else where it
    was built)."""
    from .assembly.pose import from_list
    from .geometry import read_brep

    cache: dict[str, TopoDS_Shape] = {}

    def shape_of(source: str) -> TopoDS_Shape | None:
        item = results.get(source) or {}
        if not item.get("ok") or not item.get("brep"):
            return None
        if source not in cache:
            cache[source] = read_brep(item["brep"])
        return cache[source]

    def lookup(name: str):
        inst = scene.get(name)
        if inst is None:
            inst = next((i for i in scene.values() if i.get("source") == name), None)
            if inst is None:
                shape = shape_of(name)
                return (shape, None) if shape is not None else None
        shape = shape_of(str(inst.get("source") or name))
        if shape is None:
            return None
        placement = inst.get("placement")
        return shape, from_list(placement) if placement is not None else None

    return lookup

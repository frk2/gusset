"""Geometry queries the DFM rules share: face sampling, ray-cast thickness, edge concavity.

Works on OCP shapes (``TopoDS_*``) and accepts build123d shapes (anything with ``.wrapped``).
Runs in the kernel worker only.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Iterable
from dataclasses import dataclass

from OCP.BRep import BRep_Tool
from OCP.BRepAdaptor import BRepAdaptor_Curve, BRepAdaptor_Curve2d, BRepAdaptor_Surface
from OCP.BRepGProp import BRepGProp
from OCP.BRepIntCurveSurface import BRepIntCurveSurface_Inter
from OCP.BRepLProp import BRepLProp_SLProps
from OCP.BRepTools import BRepTools
from OCP.collections import (
    IndexedDataMap_TopoDS_Shape_List_TopoDS_Shape_TopTools_ShapeMapHasher as TopTools_IndexedDataMapOfShapeListOfShape,
)
from OCP.GeomAbs import GeomAbs_Cylinder, GeomAbs_Plane
from OCP.gp import gp_Dir, gp_Lin, gp_Pnt, gp_Pnt2d
from OCP.GProp import GProp_GProps
from OCP.IntTools import IntTools_FClass2d
from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE, TopAbs_IN, TopAbs_REVERSED
from OCP.TopExp import TopExp, TopExp_Explorer
from OCP.TopoDS import TopoDS

from ..geometry import indexed_map

Vec = tuple[float, float, float]


def _w(shape):
    return shape.wrapped if hasattr(shape, "wrapped") else shape


def vec(v) -> Vec:
    if hasattr(v, "X") and callable(v.X):
        return (v.X(), v.Y(), v.Z())
    if hasattr(v, "X"):
        return (v.X, v.Y, v.Z)
    return (float(v[0]), float(v[1]), float(v[2]) if len(v) > 2 else 0.0)


def add(a: Vec, b: Vec) -> Vec:
    return (a[0] + b[0], a[1] + b[1], a[2] + b[2])


def sub(a: Vec, b: Vec) -> Vec:
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def mul(a: Vec, s: float) -> Vec:
    return (a[0] * s, a[1] * s, a[2] * s)


def dot(a: Vec, b: Vec) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def cross(a: Vec, b: Vec) -> Vec:
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def norm(a: Vec) -> float:
    return math.sqrt(dot(a, a))


def unit(a: Vec) -> Vec:
    n = norm(a)
    return (a[0] / n, a[1] / n, a[2] / n) if n > 1e-12 else (0.0, 0.0, 0.0)


# ---------------------------------------------------------------------- faces


def faces(shape) -> list:
    """Faces in ``TopExp.MapShapes`` order (the order selection references index)."""
    m = indexed_map(_w(shape), TopAbs_FACE)
    return [TopoDS.Face(m.FindKey(i)) for i in range(1, m.Extent() + 1)]


def edges(shape) -> list:
    m = indexed_map(_w(shape), TopAbs_EDGE)
    return [TopoDS.Edge(m.FindKey(i)) for i in range(1, m.Extent() + 1)]


def surface_type(face) -> str:
    t = BRepAdaptor_Surface(TopoDS.Face(_w(face))).GetType()
    return {GeomAbs_Plane: "plane", GeomAbs_Cylinder: "cylinder"}.get(t, "other")


def area(face) -> float:
    props = GProp_GProps()
    BRepGProp.SurfaceProperties_s(_w(face), props)
    return props.Mass()


def centroid(face) -> Vec:
    props = GProp_GProps()
    BRepGProp.SurfaceProperties_s(_w(face), props)
    return vec(props.CentreOfMass())


@dataclass
class FacePoint:
    point: Vec
    normal: Vec  # outward (face orientation applied)


def _normal(surf: BRepAdaptor_Surface, face, u: float, v: float) -> Vec | None:
    props = BRepLProp_SLProps(surf, u, v, 1, 1e-7)
    if not props.IsNormalDefined():
        return None
    n = props.Normal()
    out = (n.X(), n.Y(), n.Z())
    if face.Orientation() == TopAbs_REVERSED:
        out = mul(out, -1.0)
    return out


def sample(face, n: int = 5) -> list[FacePoint]:
    """Up to ``n * n`` points strictly inside ``face`` on a UV grid, with outward normals."""
    face = TopoDS.Face(_w(face))
    surf = BRepAdaptor_Surface(face)
    umin, umax, vmin, vmax = BRepTools.UVBounds_s(face)
    classifier = IntTools_FClass2d(face, 1e-7)
    out: list[FacePoint] = []
    for i in range(n):
        for j in range(n):
            u = umin + (umax - umin) * (i + 0.5) / n
            v = vmin + (vmax - vmin) * (j + 0.5) / n
            if classifier.Perform(gp_Pnt2d(u, v)) != TopAbs_IN:
                continue
            normal = _normal(surf, face, u, v)
            if normal is None:
                continue
            out.append(FacePoint(vec(surf.Value(u, v)), normal))
    return out


def inside_point(face) -> FacePoint | None:
    """One point inside ``face`` (the UV centre if it is inside, else the first grid point)."""
    for n in (1, 3, 7, 15):
        pts = sample(face, n)
        if pts:
            return pts[len(pts) // 2]
    return None


def plane_normal(face) -> Vec | None:
    if surface_type(face) != "plane":
        return None
    p = inside_point(face)
    return p.normal if p else None


def cylinder(face) -> tuple[float, Vec, Vec] | None:
    """``(radius, axis point, axis direction)`` of a cylindrical face."""
    surf = BRepAdaptor_Surface(TopoDS.Face(_w(face)))
    if surf.GetType() != GeomAbs_Cylinder:
        return None
    cyl = surf.Cylinder()
    ax = cyl.Axis()
    return cyl.Radius(), vec(ax.Location()), vec(ax.Direction())


# ----------------------------------------------------------------------- rays


def ray_hits(shape, origin: Vec, direction: Vec, eps: float = 1e-7) -> list[float]:
    """Distances along the ray at which it crosses faces of ``shape`` (sorted, > eps)."""
    inter = BRepIntCurveSurface_Inter()
    inter.Init(_w(shape), gp_Lin(gp_Pnt(*origin), gp_Dir(*unit(direction))), 1e-7)
    out = []
    while inter.More():
        w = inter.W()
        if w > eps:
            out.append(w)
        inter.Next()
    return sorted(out)


def thickness_at(shape, fp: FacePoint, nudge: float = 1e-4) -> float:
    """Material thickness behind a face point, measured along the inward normal."""
    inward = mul(fp.normal, -1.0)
    origin = add(fp.point, mul(inward, nudge))
    hits = ray_hits(shape, origin, inward, eps=1e-6)
    return hits[0] + nudge if hits else math.inf


def clear_along(shape, fp: FacePoint, direction: Vec, offset: float = 0.02) -> bool:
    """True when nothing of ``shape`` lies in front of the face point along ``direction``."""
    origin = add(fp.point, mul(fp.normal, offset))
    return not ray_hits(shape, origin, direction, eps=1e-5)


# --------------------------------------------------------------------- edges


def _edge_faces(shape) -> TopTools_IndexedDataMapOfShapeListOfShape:
    m = TopTools_IndexedDataMapOfShapeListOfShape()
    TopExp.MapShapesAndAncestors_s(_w(shape), TopAbs_EDGE, TopAbs_FACE, m)
    return m


def _oriented_in(face, edge):
    exp = TopExp_Explorer(face, TopAbs_EDGE)
    while exp.More():
        e = exp.Current()
        if e.IsSame(edge):
            return TopoDS.Edge(e)
        exp.Next()
    return None


def edge_concavity(shape, edge, edge_map=None) -> tuple[str, float]:
    """``("concave" | "convex" | "smooth" | "free", angle between face normals in degrees)``."""
    m = edge_map if edge_map is not None else _edge_faces(shape)
    edge = TopoDS.Edge(_w(edge))
    idx = m.FindIndex(edge)
    if idx == 0:
        return "free", 0.0
    adj = list(m.FindFromIndex(idx))
    uniq = []
    for f in adj:
        if not any(f.IsSame(g) for g in uniq):
            uniq.append(f)
    if len(uniq) != 2 or BRep_Tool.Degenerated_s(edge):
        return "free", 0.0
    f1, f2 = (TopoDS.Face(f) for f in uniq)
    e1 = _oriented_in(f1, edge)
    e2 = _oriented_in(f2, edge)
    if e1 is None or e2 is None:
        return "free", 0.0
    curve = BRepAdaptor_Curve(e1)
    t = (curve.FirstParameter() + curve.LastParameter()) / 2
    p = gp_Pnt()
    from OCP.gp import gp_Vec

    d1 = gp_Vec()
    curve.D1(t, p, d1)
    tangent = unit((d1.X(), d1.Y(), d1.Z()))
    if e1.Orientation() == TopAbs_REVERSED:
        tangent = mul(tangent, -1.0)

    def normal_on(face, e):
        c2 = BRepAdaptor_Curve2d(e, face)
        uv = c2.Value(t)
        return _normal(BRepAdaptor_Surface(face), face, uv.X(), uv.Y())

    n1, n2 = normal_on(f1, e1), normal_on(f2, e2)
    if n1 is None or n2 is None:
        return "free", 0.0
    angle = math.degrees(math.acos(max(-1.0, min(1.0, dot(n1, n2)))))
    inward1 = cross(n1, tangent)  # into face 1, away from the edge
    s = dot(inward1, n2)
    if angle < 1.0:
        return "smooth", angle
    return ("concave" if s > 0 else "convex"), angle


def edge_line(edge) -> tuple[Vec, Vec] | None:
    """``(start, end)`` of a straight edge."""
    curve = BRepAdaptor_Curve(TopoDS.Edge(_w(edge)))
    from OCP.GeomAbs import GeomAbs_Line

    if curve.GetType() != GeomAbs_Line:
        return None
    return vec(curve.Value(curve.FirstParameter())), vec(curve.Value(curve.LastParameter()))


def edge_map(shape):
    return _edge_faces(shape)


# -------------------------------------------------------------- face finders


def find_faces(shape, predicate: Callable[[object], bool]) -> list:
    return [f for f in faces(shape) if predicate(f)]


def colinear(p: Vec, d: Vec, q: Vec, e: Vec, tol: float = 1e-3) -> bool:
    """Do the lines (p, d) and (q, e) coincide?"""
    if norm(cross(unit(d), unit(e))) > tol:
        return False
    w = sub(q, p)
    return norm(cross(w, unit(d))) < tol * max(1.0, norm(w))


def cylinder_faces(shape, radius: float, axis_point: Vec, axis_dir: Vec, tol: float = 1e-3) -> list:
    out = []
    for f in faces(shape):
        c = cylinder(f)
        if c and abs(c[0] - radius) < tol and colinear(c[1], c[2], axis_point, axis_dir, tol):
            out.append(f)
    return out


def plane_faces(shape, point: Vec, normal: Vec, tol: float = 1e-3,
                inside: Callable[[Vec], bool] | None = None) -> list:
    """Planar faces lying in the plane (point, ±normal), optionally with their centroid ``inside``."""
    n = unit(normal)
    out = []
    for f in faces(shape):
        fn = plane_normal(f)
        if fn is None or norm(cross(fn, n)) > tol:
            continue
        p = inside_point(f)
        if p is None or abs(dot(sub(p.point, point), n)) > tol:
            continue
        if inside is not None and not inside(p.point):
            continue
        out.append(f)
    return out


def unique(shapes: Iterable) -> list:
    out: list = []
    for s in shapes:
        if not any(s.IsSame(o) for o in out):
            out.append(s)
    return out

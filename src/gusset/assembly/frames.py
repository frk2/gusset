"""Joint frames inferred from faces and edges, and re-finding them after a rebuild. OCP only.

A frame is ``{"origin": [x, y, z], "z": [...], "x": [...], "kind": ...}`` in a component's
own coordinates:

* planar face -> ``plane``: origin at the face's centroid (or ``at`` projected onto it), z the
  outward normal
* cylindrical or conical face, circular edge, line edge -> ``axis``: z along the axis, signed
  so it points +Z (else +Y, else +X); origin on the axis at the face's ``start`` (lowest along
  z, the default), ``mid`` or ``end``, or ``at`` projected onto the axis
* spherical face -> ``point``: origin at the centre, the component's own orientation
* a vertex, or a point on an edge (``point_frame``: its ``start``, ``mid`` or ``end`` along the curve, or a circle's
  ``center``) -> ``point``

x is the default x of a plane with that z (build123d ``Plane(z_dir=z)``), so the frames match
build123d's joints.
"""

from __future__ import annotations

import math
from typing import Any

from OCP.BRep import BRep_Tool
from OCP.BRepAdaptor import BRepAdaptor_Curve, BRepAdaptor_Surface
from OCP.BRepGProp import BRepGProp
from OCP.BRepLProp import BRepLProp_SLProps
from OCP.BRepTools import BRepTools
from OCP.collections import (
    IndexedDataMap_TopoDS_Shape_List_TopoDS_Shape_TopTools_ShapeMapHasher as TopTools_IndexedDataMapOfShapeListOfShape,
)
from OCP.GeomAbs import (
    GeomAbs_Circle,
    GeomAbs_Cone,
    GeomAbs_Cylinder,
    GeomAbs_Line,
    GeomAbs_Plane,
    GeomAbs_Sphere,
    GeomAbs_Torus,
)
from OCP.GProp import GProp_GProps
from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE, TopAbs_REVERSED, TopAbs_VERTEX
from OCP.TopExp import TopExp
from OCP.TopoDS import TopoDS

from ..geometry import indexed_map
from ..topology import edge_signature, face_signature, vertex_signature
from .pose import default_x

CENTER_TOL = 0.01  # mm: same face
DIR_TOL = 1e-3


class FrameError(ValueError):
    pass


def _v(p) -> list[float]:
    return [p.X(), p.Y(), p.Z()]


def _norm(v) -> list[float]:
    n = math.sqrt(sum(c * c for c in v))
    return [c / n for c in v]


def _dot(a, b) -> float:
    return sum(x * y for x, y in zip(a, b, strict=True))


def canonical(d) -> list[float]:
    """Sign an axis direction so it points +Z, else +Y, else +X."""
    d = _norm(d)
    return [-c for c in d] if _dot(d, (1e-3, 1e-2, 1.0)) < 0 else d


def _clean(v) -> list[float]:
    return [0.0 if abs(c) < 1e-12 else round(c, 9) for c in v]


def make_frame(origin, z, kind: str, x=None, source: str = "") -> dict[str, Any]:
    z = _norm(z)
    x = _norm(x) if x is not None else default_x(z)
    out = {"origin": [round(c, 6) + 0.0 for c in origin], "z": _clean(z), "x": _clean(x), "kind": kind}
    if source:
        out["source"] = source
    return out


def _axis_origin(base, d, s_values, at) -> list[float]:
    """Point on the axis ``base + s d`` for ``at`` (start/mid/end over ``s_values`` or a point)."""
    if isinstance(at, (list, tuple)):
        s = _dot([a - b for a, b in zip(at, base, strict=True)], d)
    else:
        lo, hi = min(s_values), max(s_values)
        s = {"end": hi, "mid": (lo + hi) / 2}.get(at or "start", lo)
    return [b + s * c for b, c in zip(base, d, strict=True)]


def face_frame(shape, at=None, source: str = "") -> dict[str, Any]:
    face = TopoDS.Face(shape)
    surf = BRepAdaptor_Surface(face)
    kind = surf.GetType()
    if kind in (GeomAbs_Cylinder, GeomAbs_Cone, GeomAbs_Torus):
        prim = {GeomAbs_Cylinder: surf.Cylinder, GeomAbs_Cone: surf.Cone, GeomAbs_Torus: surf.Torus}[kind]()
        ax = prim.Axis() if kind != GeomAbs_Torus else prim.Axis()
        raw = _v(ax.Direction())
        d = canonical(raw)
        base = _v(ax.Location())
        # the axial extent: project the face's boundary points onto the axis
        pts = _boundary_points(face)
        s_values = [_dot([p[i] - base[i] for i in range(3)], d) for p in pts] or [0.0]
        return make_frame(_axis_origin(base, d, s_values, at), d, "axis", source=source)
    if kind == GeomAbs_Sphere:
        c = _v(surf.Sphere().Location())
        return make_frame(c, (0, 0, 1), "point", x=(1, 0, 0), source=source)
    props = GProp_GProps()
    BRepGProp.SurfaceProperties_s(face, props)
    center = _v(props.CentreOfMass())
    umin, umax, vmin, vmax = BRepTools.UVBounds_s(face)
    lp = BRepLProp_SLProps(surf, (umin + umax) / 2, (vmin + vmax) / 2, 1, 1e-6)
    if not lp.IsNormalDefined():
        raise FrameError("the face has no normal at its centre")
    n = lp.Normal()
    if face.Orientation() == TopAbs_REVERSED:
        n.Reverse()
    normal = _v(n)
    if kind == GeomAbs_Plane:
        if isinstance(at, (list, tuple)):  # project the point onto the plane
            pl = surf.Plane()
            o = _v(pl.Location())
            dist = _dot([a - b for a, b in zip(at, o, strict=True)], normal)
            center = [a - dist * c for a, c in zip(at, normal, strict=True)]
        return make_frame(center, normal, "plane", source=source)
    return make_frame(center, normal, "plane", source=(source + " (approximate: free-form face)").strip())


def flat_face_frame(shape) -> dict[str, Any] | None:
    """A flat face as a sketch plane (the reference tools' plane, ``references.basis``): its plane frame (z its outward
    normal, the origin its centre) with ``x`` along its longest straight edge, or None for a face that is not flat."""
    face = TopoDS.Face(shape)
    if BRepAdaptor_Surface(face).GetType() != GeomAbs_Plane:
        return None
    fr = face_frame(face)
    best, x = 0.0, None
    m = indexed_map(face, TopAbs_EDGE)
    for i in range(1, m.Extent() + 1):
        c = BRepAdaptor_Curve(TopoDS.Edge(m.FindKey(i)))
        if c.GetType() != GeomAbs_Line:
            continue
        a, b = _v(c.Value(c.FirstParameter())), _v(c.Value(c.LastParameter()))
        d = [b[k] - a[k] for k in range(3)]
        length = math.sqrt(_dot(d, d))
        if length > best + 1e-9:
            best, x = length, d
    if x is not None:
        z = fr["z"]
        x = [x[k] - z[k] * _dot(x, z) for k in range(3)]
        if math.sqrt(_dot(x, x)) > 1e-9:
            fr["x"] = _clean(_norm(x))
    return fr


def _boundary_points(face) -> list[list[float]]:
    pts = []
    m = indexed_map(face, TopAbs_EDGE)
    for i in range(1, m.Extent() + 1):
        e = TopoDS.Edge(m.FindKey(i))
        if BRep_Tool.Degenerated_s(e):
            continue
        c = BRepAdaptor_Curve(e)
        a, b = c.FirstParameter(), c.LastParameter()
        for k in range(5):
            pts.append(_v(c.Value(a + (b - a) * k / 4)))
    return pts


def edge_frame(shape, at=None, source: str = "") -> dict[str, Any]:
    e = TopoDS.Edge(shape)
    c = BRepAdaptor_Curve(e)
    kind = c.GetType()
    if kind == GeomAbs_Circle:
        circ = c.Circle()
        d = canonical(_v(circ.Axis().Direction()))
        return make_frame(_v(circ.Location()), d, "axis", source=source)
    a, b = c.FirstParameter(), c.LastParameter()
    p0, p1 = _v(c.Value(a)), _v(c.Value(b))
    if kind == GeomAbs_Line:
        d = canonical([q - p for p, q in zip(p0, p1, strict=True)])
        s_values = [0.0, _dot([q - p for p, q in zip(p0, p1, strict=True)], d)]
        return make_frame(_axis_origin(p0, d, s_values, at), d, "axis", source=source)
    mid = (a + b) / 2
    p = c.Value(mid)
    from OCP.gp import gp_Pnt, gp_Vec

    v = gp_Vec()
    c.D1(mid, gp_Pnt(), v)
    return make_frame(_v(p), canonical(_v(v)), "axis", source=(source + " (approximate: free-form edge)").strip())


def point_frame(shape, at: str = "mid", source: str = "") -> dict[str, Any]:
    """A point frame on an edge: its ``start``, ``mid`` (half way along the curve) or ``end``, or a circle's or
    arc's ``center``; or a vertex (``at`` ignored). The component's own orientation."""
    if shape.ShapeType() == TopAbs_VERTEX:
        return make_frame(_v(BRep_Tool.Pnt_s(TopoDS.Vertex(shape))), (0, 0, 1), "point", x=(1, 0, 0), source=source)
    c = BRepAdaptor_Curve(TopoDS.Edge(shape))
    if at == "center":
        if c.GetType() != GeomAbs_Circle:
            raise FrameError("only a circle or an arc has a centre")
        p = _v(c.Circle().Location())
    else:
        a, b = c.FirstParameter(), c.LastParameter()
        p = _v(c.Value({"start": a, "end": b}.get(at or "mid", (a + b) / 2)))
    return make_frame(p, (0, 0, 1), "point", x=(1, 0, 0), source=source)


def ref_frame(shape, kind: str, at=None, point: bool = False, source: str = "") -> dict[str, Any]:
    """The frame a face, edge or vertex reference gives (``point``: a point on the edge, ``at`` says where)."""
    if kind == "vertex" or point:
        return point_frame(shape, at or "mid", source=source)
    return (face_frame if kind == "face" else edge_frame)(shape, at, source=source)


TOPABS = {"face": TopAbs_FACE, "edge": TopAbs_EDGE, "vertex": TopAbs_VERTEX}


# --------------------------------------------------------------------------- re-finding


def _close(a, b, tol) -> bool:
    return all(abs(x - y) <= tol for x, y in zip(a, b, strict=True))


def _parallel(a, b) -> bool:
    return abs(abs(_dot(_norm(a), _norm(b))) - 1.0) <= DIR_TOL


NEAREST_RATIO = 4.0  # of several alike faces or edges, the nearest is the one meant when the next is this much farther


def matches(sig: dict[str, Any], actual: dict[str, Any], *, center: bool = True) -> bool:
    """Does the stored signature describe this face or edge (``topology`` signature)?"""
    if sig.get("type") and sig["type"] != actual.get("type"):
        return False
    for key in ("radius", "area", "length"):
        if key in sig and key in actual and abs(sig[key] - actual[key]) > max(CENTER_TOL, 1e-4 * abs(sig[key])) * (
                100 if key == "area" else 1):
            return False
    if "normal" in sig and "normal" in actual and _dot(_norm(sig["normal"]), _norm(actual["normal"])) < 1 - DIR_TOL:
        return False
    if "axis" in sig and "axis" in actual and not _parallel(sig["axis"], actual["axis"]):
        return False
    if center and "center" in sig and "center" in actual and not _close(sig["center"], actual["center"], CENTER_TOL):
        return False
    return True


def signature(shape, topology: str) -> dict[str, Any]:
    if topology == "vertex":
        return vertex_signature(shape)
    sig = face_signature(shape) if topology == "face" else edge_signature(shape)
    if topology == "edge" and sig.get("type") == "line" and "start" in sig:
        sig["axis"] = canonical([b - a for a, b in zip(sig["start"], sig["end"], strict=True)])
    if topology == "edge" and sig.get("type") == "circle":
        sig["center"] = sig.get("circle_center", sig["center"])
    return sig


def find(root_shape, topology: str, index: int, sig: dict[str, Any]) -> dict[str, Any]:
    """Find the face/edge/vertex a reference means after a rebuild.

    Returns ``{"index", "shape", "status", "signature"}``: status ``ok`` (the index still matches
    its signature, or there is no signature), ``renumbered`` (the same geometry under another
    index), ``moved`` (the only face of that type and size, but somewhere else) or ``lost``
    (with ``candidates``)."""
    m = indexed_map(root_shape, TOPABS[topology])
    n = m.Extent()

    def sig_of(i: int) -> dict[str, Any]:
        return signature(m.FindKey(i), topology)

    if 1 <= index <= n:
        here = sig_of(index)
        if not sig or matches(sig, here):
            return {"index": index, "shape": m.FindKey(index), "status": "ok", "signature": here}
    elif not sig:
        return {"index": index, "shape": None, "status": "lost", "candidates": [],
                "message": f"{topology} {index} does not exist (the shape has {n} {topology}s)"}
    sigs = {i: sig_of(i) for i in range(1, n + 1)}
    same = [i for i, s in sigs.items() if matches(sig, s)]
    if len(same) >= 1:
        i = same[0]
        return {"index": i, "shape": m.FindKey(i), "status": "renumbered", "signature": sigs[i]}
    alike = [i for i, s in sigs.items() if matches(sig, s, center=False)]
    cands = sorted(alike, key=lambda i: math.dist(sig.get("center", [0, 0, 0]), sigs[i]["center"]))
    if cands and "center" in sig:
        # the only one of its type and size, or by far the nearest of several (a tube's straights have one bore
        # size: the one that moved 10 mm, or whose centre a new hole shifted, is still the same face)
        d = [math.dist(sig["center"], sigs[i]["center"]) for i in cands[:2]]
        if len(cands) == 1 or d[0] * NEAREST_RATIO <= d[1]:
            i = cands[0]
            return {"index": i, "shape": m.FindKey(i), "status": "moved", "signature": sigs[i],
                    "distance": round(d[0], 4)}
    cands = cands[:3]
    return {"index": index, "shape": None, "status": "lost", "candidates": [{"index": i, **sigs[i]} for i in cands]}


# ----------------------------------------------------------------------------- fastening


def adjacent_faces(root_shape, face) -> list[tuple[int, Any]]:
    """(index, face) of the faces that share an edge with ``face``."""
    emap = TopTools_IndexedDataMapOfShapeListOfShape()
    TopExp.MapShapesAndAncestors_s(root_shape, TopAbs_EDGE, TopAbs_FACE, emap)
    fmap = indexed_map(root_shape, TopAbs_FACE)
    out: dict[int, Any] = {}
    edges = indexed_map(face, TopAbs_EDGE)
    for i in range(1, edges.Extent() + 1):
        e = edges.FindKey(i)
        if not emap.Contains(e):
            continue
        for f in emap.FindFromKey(e):
            if f.IsSame(face):
                continue
            idx = fmap.FindIndex(f)
            if idx:
                out[idx] = fmap.FindKey(idx)
    return sorted(out.items())


def seat_frame(root_shape, hole_shape, hole_topology: str, seat_shape=None) -> tuple[dict[str, Any], int | None]:
    """The frame a screw's head sits on: the hole's axis through the seat face, z = the seat's
    outward normal. Without a seat, the planar face around the hole at the end it faces out
    of along the hole axis' +direction (the top of a hole along +Z). Returns (frame, seat index)."""
    axis = (face_frame(hole_shape) if hole_topology == "face" else edge_frame(hole_shape))
    if axis["kind"] != "axis":
        raise FrameError("the hole must be a cylindrical face or a circular edge")
    seat_index = None
    if seat_shape is None:
        if hole_topology != "face":
            raise FrameError("give the seat face when the hole is an edge")
        best = None
        for idx, f in adjacent_faces(root_shape, hole_shape):
            fr = face_frame(f)
            if fr["kind"] != "plane" or not _parallel(fr["z"], axis["z"]):
                continue
            along = _dot([a - b for a, b in zip(fr["origin"], axis["origin"], strict=True)], axis["z"])
            if best is None or along > best[0]:
                best = (along, idx, f)
        if best is None:
            raise FrameError("no planar face around the hole to seat the head on; give seat=face(...)")
        seat_index, seat_shape = best[1], best[2]
    seat = face_frame(seat_shape)
    if seat["kind"] != "plane":
        raise FrameError("the seat must be a planar face")
    if not _parallel(seat["z"], axis["z"]):
        raise FrameError("the seat face is not square to the hole's axis")
    # where the axis pierces the seat plane
    n = seat["z"]
    s = _dot([a - b for a, b in zip(seat["origin"], axis["origin"], strict=True)], n) / _dot(axis["z"], n)
    point = [a + s * c for a, c in zip(axis["origin"], axis["z"], strict=True)]
    return make_frame(point, n, "plane", source="hole axis on the seat face"), seat_index


def frame_world(placement, frame: dict[str, Any]) -> dict[str, Any]:
    """A frame moved by a placement (gp_Trsf)."""
    from .pose import frame_trsf, mul, trsf_frame

    return trsf_frame(mul(placement, frame_trsf(frame)), frame.get("kind", "frame"))

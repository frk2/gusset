"""Selection references: how the UI tells the agent which body/face/edge is meant.

A reference names the component, the topology type and the 1-based index of
the sub-shape in ``TopExp.MapShapes`` order of the component's own shape. The
index is stable as long as a regeneration produces the same topology; the
geometric signature (surface/curve type, centre, normal or axis, size) lets the
agent find the same face again when it is not.
"""

from __future__ import annotations

from functools import cache
from typing import Any

# OCCT's bindings load inside the functions that measure shapes: the UI imports this module for ``label`` and must not
# wait for them before its window is on screen (app/viewport.py).


@cache
def _kinds() -> tuple[dict, dict]:
    """GeomAbs's surface and curve types by name."""
    from OCP.GeomAbs import (
        GeomAbs_BSplineCurve,
        GeomAbs_BSplineSurface,
        GeomAbs_Circle,
        GeomAbs_Cone,
        GeomAbs_Cylinder,
        GeomAbs_Ellipse,
        GeomAbs_Line,
        GeomAbs_Plane,
        GeomAbs_Sphere,
        GeomAbs_Torus,
    )

    surfaces = {
        GeomAbs_Plane: "plane",
        GeomAbs_Cylinder: "cylinder",
        GeomAbs_Cone: "cone",
        GeomAbs_Sphere: "sphere",
        GeomAbs_Torus: "torus",
        GeomAbs_BSplineSurface: "bspline",
    }
    curves = {
        GeomAbs_Line: "line",
        GeomAbs_Circle: "circle",
        GeomAbs_Ellipse: "ellipse",
        GeomAbs_BSplineCurve: "bspline",
    }
    return surfaces, curves


def _r(v: float) -> float:
    return round(float(v), 4)


def _xyz(p) -> list[float]:
    return [_r(p.X()), _r(p.Y()), _r(p.Z())]


def face_signature(shape) -> dict[str, Any]:
    from OCP.BRepAdaptor import BRepAdaptor_Surface
    from OCP.BRepGProp import BRepGProp
    from OCP.BRepLProp import BRepLProp_SLProps
    from OCP.GProp import GProp_GProps
    from OCP.TopAbs import TopAbs_REVERSED
    from OCP.TopoDS import TopoDS

    face = TopoDS.Face(shape)
    surf = BRepAdaptor_Surface(face)
    kind = _kinds()[0].get(surf.GetType(), "other")
    props = GProp_GProps()
    BRepGProp.SurfaceProperties_s(face, props)
    sig: dict[str, Any] = {"type": kind, "area": _r(props.Mass()), "center": _xyz(props.CentreOfMass())}
    if kind == "plane":
        u = (surf.FirstUParameter() + surf.LastUParameter()) / 2
        v = (surf.FirstVParameter() + surf.LastVParameter()) / 2
        lp = BRepLProp_SLProps(surf, u, v, 1, 1e-6)
        if lp.IsNormalDefined():
            n = lp.Normal()
            if face.Orientation() == TopAbs_REVERSED:
                n.Reverse()
            sig["normal"] = [_r(n.X()), _r(n.Y()), _r(n.Z())]
    elif kind == "cylinder":
        cyl = surf.Cylinder()
        sig["radius"] = _r(cyl.Radius())
        d = cyl.Axis().Direction()
        sig["axis"] = [_r(d.X()), _r(d.Y()), _r(d.Z())]
    return sig


def edge_signature(shape) -> dict[str, Any]:
    from OCP.BRepAdaptor import BRepAdaptor_Curve
    from OCP.BRepGProp import BRepGProp
    from OCP.GProp import GProp_GProps
    from OCP.TopoDS import TopoDS

    edge = TopoDS.Edge(shape)
    curve = BRepAdaptor_Curve(edge)
    kind = _kinds()[1].get(curve.GetType(), "other")
    props = GProp_GProps()
    BRepGProp.LinearProperties_s(edge, props)
    sig: dict[str, Any] = {"type": kind, "length": _r(props.Mass()), "center": _xyz(props.CentreOfMass())}
    if kind == "circle":
        circ = curve.Circle()
        sig["radius"] = _r(circ.Radius())
        sig["circle_center"] = _xyz(circ.Location())
    elif kind == "line":
        a, b = curve.Value(curve.FirstParameter()), curve.Value(curve.LastParameter())
        sig["start"], sig["end"] = _xyz(a), _xyz(b)
    return sig


def vertex_signature(shape) -> dict[str, Any]:
    from OCP.BRep import BRep_Tool
    from OCP.TopoDS import TopoDS

    return {"type": "vertex", "center": _xyz(BRep_Tool.Pnt_s(TopoDS.Vertex(shape)))}


def local_subshape(root_shape, sub_shape, shape_type, located=None):
    """Find the sub-shape of ``root_shape`` that ``sub_shape`` came from.

    Picked sub-shapes carry the display transform; match on the underlying
    TShape (``IsPartner``) and, when a TShape is used more than once (patterned
    instances), on the location as displayed.
    """
    from OCP.TopLoc import TopLoc_Location

    from .geometry import indexed_map

    m = indexed_map(root_shape, shape_type)
    partners = [i for i in range(1, m.Extent() + 1) if m.FindKey(i).IsPartner(sub_shape)]
    if len(partners) > 1:
        # Faces that share a TShape (a sheet metal flat's top and bottom are one face moved by the
        # thickness) differ only in location. Compare where each one is with where the picked one
        # is, by value: separately built locations are never IsSame even when they are equal.
        loc = TopLoc_Location(located) if located is not None else TopLoc_Location()
        want = sub_shape.Location().Transformation()

        def same_place(shape) -> bool:
            have = shape.Moved(loc).Location().Transformation()
            return all(abs(have.Value(r, c) - want.Value(r, c)) < 1e-7 for r in (1, 2, 3) for c in (1, 2, 3, 4))

        same = [i for i in partners if same_place(m.FindKey(i))]
        partners = same or partners
    if not partners:
        return 0, None
    return partners[0], m.FindKey(partners[0])


def reference(
    component: str, kind: str, topology: str, root_shape, sub_shape=None, located=None
) -> dict[str, Any]:
    """Build a selection reference for ``sub_shape`` of ``root_shape`` (or the whole body).

    ``located`` is the display transform (gp_Trsf) applied to the picked shape, if any.
    """
    from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE, TopAbs_VERTEX

    from .geometry import bbox

    ref: dict[str, Any] = {"component": component, "kind": kind, "topology": topology}
    if topology == "body" or sub_shape is None:
        ref.update(topology="body", id=f"{component}/body", bbox=bbox(root_shape))
        return ref
    shape_type = {"face": TopAbs_FACE, "edge": TopAbs_EDGE, "vertex": TopAbs_VERTEX}[topology]
    index, local = local_subshape(root_shape, sub_shape, shape_type, located)
    if local is None:
        index, local = 0, sub_shape
    ref["index"] = int(index)
    ref["id"] = f"{component}/{topology}/{index}"
    ref["geometry"] = (face_signature(local) if topology == "face" else edge_signature(local) if topology == "edge"
                       else vertex_signature(local))
    return ref


def label(ref: dict[str, Any]) -> str:
    """Short chip text, e.g. ``base_plate · face 7 (plane)``."""
    if ref["topology"] == "body":
        return f"{ref['component']} · body"
    if ref["topology"] == "datum":
        return f"{ref['component']} · {ref.get('name')}"
    if ref["topology"] == "dimension":  # the assembly's dimensions, constraints, references and joints: by name
        return f"dimension {ref.get('name')}" + (f" ({ref['text']})" if ref.get("text") else "")
    if ref["topology"] == "joint":
        return f"joint {ref.get('name')}" + (f" ({ref['type']})" if ref.get("type") else "")
    if ref["topology"] == "reference" and (ref.get("builtin") or ref.get("at")):  # the Origin, Top plane, line_1 end
        from .assembly.references import label as ref_label

        return ref_label(ref.get("name") or "", ref.get("at"))
    if ref["topology"] in ("constraint", "reference"):
        return f"{ref['topology']} {ref.get('name')}"
    if ref.get("point"):
        where = {"mid": "midpoint", "center": "centre"}.get(ref["point"], ref["point"])
        return f"{ref['component']} · {where} of edge {ref.get('index', '?')}"
    if ref["topology"] == "vertex":
        return f"{ref['component']} · vertex {ref.get('index', '?')}"
    kind = ref.get("geometry", {}).get("type", "")
    return f"{ref['component']} · {ref['topology']} {ref.get('index', '?')}" + (f" ({kind})" if kind else "")

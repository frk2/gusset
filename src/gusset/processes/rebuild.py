"""A made part's STEP geometry rebuilt from first principles, and how it is checked against the STEP.

A part imported from STEP can carry a rebuild: a function that makes the same solid from Gusset's own
geometry (planes, cylinders, cones, tori and spheres, with a spline only where no standard surface fits,
such as a tube cope cut square to the wall), in the STEP's coordinates::

    def rebuild():
        ...
        return solid

    part = PART.imported("stay.step", rebuild=rebuild)

The kernel builds the rebuild and compares it with the STEP solid on every build (``compare``): points
sampled on every face of each solid, shared out by area, measured exactly to the other solid's faces,
both ways, and the two volumes. When the largest distance and the volume difference are within the
limits in ``data/rebuild.toml``, the part uses the rebuild; otherwise, or when the rebuild fails, it
uses the STEP and records why. ``use="step"`` keeps the STEP while the rebuild stays in the file. The
STEP file is never changed. Comparisons are cached by the two solids' content.
"""

from __future__ import annotations

import hashlib
import json
import math
import tempfile
from pathlib import Path
from typing import Any

from . import data

USES = ("rebuild", "step")
SPLINE_KINDS = ("BSplineSurface", "BezierSurface", "OffsetSurface", "OtherSurface")
SWEPT_KINDS = ("SurfaceOfExtrusion", "SurfaceOfRevolution")


def limits() -> dict[str, float]:
    return dict(data.load("rebuild")["compare"])


def face_kinds(shape) -> dict[str, int]:
    """How many faces of each surface kind (``Plane``, ``Cylinder``, ``BSplineSurface``...) a solid has."""
    from OCP.BRepAdaptor import BRepAdaptor_Surface
    from OCP.TopAbs import TopAbs_FACE
    from OCP.TopoDS import TopoDS

    from ..geometry import indexed_map

    fm = indexed_map(shape, TopAbs_FACE)
    out: dict[str, int] = {}
    for i in range(1, fm.Extent() + 1):
        kind = str(BRepAdaptor_Surface(TopoDS.Face(fm.FindKey(i))).GetType()).split("_")[-1]
        out[kind] = out.get(kind, 0) + 1
    return dict(sorted(out.items()))


def spline_faces(kinds: dict[str, int]) -> int:
    return sum(n for k, n in kinds.items() if k in SPLINE_KINDS)


def _volume(shape, eps: float) -> float:
    from OCP.BRepGProp import BRepGProp
    from OCP.GProp import GProp_GProps

    p = GProp_GProps()
    BRepGProp.VolumeProperties_s(shape, p, eps)
    return abs(p.Mass())


def _faces(shape) -> list[tuple[Any, Any, float]]:
    """Each face with its bounding box and area."""
    from OCP.Bnd import Bnd_Box
    from OCP.BRepBndLib import BRepBndLib
    from OCP.BRepGProp import BRepGProp
    from OCP.GProp import GProp_GProps
    from OCP.TopAbs import TopAbs_FACE
    from OCP.TopoDS import TopoDS

    from ..geometry import indexed_map

    fm = indexed_map(shape, TopAbs_FACE)
    out = []
    for i in range(1, fm.Extent() + 1):
        face = TopoDS.Face(fm.FindKey(i))
        box = Bnd_Box()
        BRepBndLib.Add_s(face, box, False)
        g = GProp_GProps()
        BRepGProp.SurfaceProperties_s(face, g)
        out.append((face, box, abs(g.Mass())))
    return out


def _samples(shape, faces, lim: dict[str, float]) -> list[Any]:
    """Points on the faces: the nodes of a surface mesh (they lie on the faces), shared out by face area."""
    from OCP.BRep import BRep_Tool
    from OCP.BRepBuilderAPI import BRepBuilderAPI_Copy
    from OCP.BRepMesh import BRepMesh_IncrementalMesh
    from OCP.TopLoc import TopLoc_Location

    work = BRepBuilderAPI_Copy(shape, True, False).Shape()  # never mesh the caller's shape
    BRepMesh_IncrementalMesh(work, float(lim["mesh_deflection"]), False, 0.3, True)
    total = sum(a for _, _, a in faces) or 1.0
    pts = []
    for face, _box, area in _faces(work):
        loc = TopLoc_Location()
        tri = BRep_Tool.Triangulation_s(face, loc)
        if tri is None:
            continue
        t = loc.Transformation()
        n = tri.NbNodes()
        want = max(int(lim["min_per_face"]), round(float(lim["samples"]) * area / total))
        step = max(1, n // want)
        pts.extend(tri.Node(k).Transformed(t) for k in range(1, n + 1, step))
    return pts


def _box_distance(box, p) -> float:
    lo, hi = box.CornerMin(), box.CornerMax()
    d = [max(lo.X() - p.X(), 0.0, p.X() - hi.X()), max(lo.Y() - p.Y(), 0.0, p.Y() - hi.Y()),
         max(lo.Z() - p.Z(), 0.0, p.Z() - hi.Z())]
    return math.sqrt(sum(x * x for x in d))


def _distances(points, faces) -> list[float]:
    """The exact distance from each point to the nearest of ``faces`` (faces whose box is farther than the
    best so far are skipped)."""
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeVertex
    from OCP.BRepExtrema import BRepExtrema_DistShapeShape

    out = []
    for p in points:
        v = BRepBuilderAPI_MakeVertex(p).Vertex()
        best = math.inf
        for bd, face in sorted(((_box_distance(box, p), face) for face, box, _a in faces), key=lambda x: x[0]):
            if bd >= best:
                break
            d = BRepExtrema_DistShapeShape(v, face)
            d.Perform()
            if d.IsDone() and d.NbSolution():
                best = min(best, d.Value())
        out.append(best)
    return out


def _brep_bytes(shape) -> bytes:
    from OCP.BRepTools import BRepTools

    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "s.brep"
        BRepTools.Write_s(shape, str(path))
        return path.read_bytes()


def compare(rebuilt, step, *, cache_dir: Path | None = None) -> dict[str, Any]:
    """How far the rebuilt solid is from the STEP solid (both ``TopoDS_Shape`` in the same coordinates): the
    largest and mean distance either way, where the largest is, the volumes, the face kinds, and whether it
    passes ``data/rebuild.toml``'s limits (``passed``; ``reason`` when it does not)."""
    lim = limits()
    key = None
    if cache_dir is not None:
        h = hashlib.sha256(json.dumps(lim, sort_keys=True).encode())
        h.update(_brep_bytes(step))
        h.update(_brep_bytes(rebuilt))
        key = Path(cache_dir) / "rebuild" / f"{h.hexdigest()}.json"
        if key.is_file():
            try:
                return json.loads(key.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                pass
    eps = float(lim["volume_precision"])
    v_step, v_rebuilt = _volume(step, eps), _volume(rebuilt, eps)
    f_step, f_rebuilt = _faces(step), _faces(rebuilt)
    p_step, p_rebuilt = _samples(step, f_step, lim), _samples(rebuilt, f_rebuilt, lim)
    d_step = _distances(p_step, f_rebuilt)  # the STEP's points, measured to the rebuild
    d_rebuilt = _distances(p_rebuilt, f_step)
    worst_step = max(range(len(d_step)), key=d_step.__getitem__) if d_step else None
    worst_rebuilt = max(range(len(d_rebuilt)), key=d_rebuilt.__getitem__) if d_rebuilt else None
    m_step = d_step[worst_step] if worst_step is not None else 0.0
    m_rebuilt = d_rebuilt[worst_rebuilt] if worst_rebuilt is not None else 0.0
    if m_step >= m_rebuilt and worst_step is not None:
        worst, side = p_step[worst_step], "step"
    elif worst_rebuilt is not None:
        worst, side = p_rebuilt[worst_rebuilt], "rebuild"
    else:
        worst, side = None, None
    every = d_step + d_rebuilt
    k_step, k_rebuilt = face_kinds(step), face_kinds(rebuilt)
    vol_rel = abs(v_rebuilt - v_step) / v_step if v_step else math.inf
    out: dict[str, Any] = {
        "max_deviation": round(max(m_step, m_rebuilt), 6),
        "mean_deviation": round(sum(every) / len(every), 6) if every else 0.0,
        "points": len(every),
        "worst_at": [round(c, 3) for c in (worst.X(), worst.Y(), worst.Z())] if worst is not None else None,
        "worst_on": side,
        "volume_step": round(v_step, 3), "volume_rebuild": round(v_rebuilt, 3), "volume_rel": round(vol_rel, 7),
        "faces_step": sum(k_step.values()), "faces_rebuild": sum(k_rebuilt.values()),
        "spline_faces_step": spline_faces(k_step), "spline_faces_rebuild": spline_faces(k_rebuilt),
        "face_kinds_rebuild": k_rebuilt,
        "limit": lim["max_deviation"], "volume_limit": lim["volume_rel"],
    }
    if not every:
        out.update(passed=False, reason="no points could be sampled on the faces")
    elif out["max_deviation"] > lim["max_deviation"]:
        where = "a point on the STEP is" if side == "step" else "a point on the rebuild is"
        out.update(passed=False, reason=f"{where} {out['max_deviation']:.3f} mm from the other solid at "
                                        f"({', '.join(f'{c:g}' for c in out['worst_at'])}); "
                                        f"the limit is {lim['max_deviation']:g} mm")
    elif vol_rel > lim["volume_rel"]:
        out.update(passed=False, reason=f"the volumes differ by {vol_rel * 100:.3f}% ({v_rebuilt:.1f} mm³ rebuilt, "
                                        f"{v_step:.1f} mm³ in the STEP); the limit is {lim['volume_rel'] * 100:g}%")
    else:
        out["passed"] = True
    if key is not None:
        try:
            key.parent.mkdir(parents=True, exist_ok=True)
            key.write_text(json.dumps(out), encoding="utf-8")
        except OSError:
            pass
    return out


def choose(step_shape, rebuild, use: str, *, cache_dir: Path | None = None) -> tuple[Any, dict[str, Any]]:
    """The geometry an imported part uses and its record (``source`` is ``"rebuild"`` or ``"step"``):
    the rebuild when there is one, ``use`` is ``"rebuild"`` and it matches the STEP; the STEP otherwise."""
    from build123d import Shape

    from .base import BuilderError, as_part

    if use not in USES:
        raise BuilderError(f'PART.imported(use=...) is "rebuild" or "step", not {use!r}')
    if rebuild is None:
        if use == "rebuild":
            return step_shape, {"source": "step", "rebuild": None}
        return step_shape, {"source": "step", "rebuild": None, "chosen": True}
    if not callable(rebuild):
        raise BuilderError("PART.imported(rebuild=...) is a function that returns the rebuilt solid")
    if use == "step":
        return step_shape, {"source": "step", "rebuild": "kept", "chosen": True,
                            "reason": "switched back to the STEP (use=\"step\")"}
    try:
        made = rebuild()
    except Exception as exc:  # noqa: BLE001 - a failed rebuild falls back to the STEP and says why
        return step_shape, {"source": "step", "rebuild": "failed",
                            "reason": f"the rebuild failed: {type(exc).__name__}: {exc}"[:400]}
    want = len(step_shape.solids())
    if not isinstance(made, Shape) or made.wrapped is None or len(made.solids()) != want or not made.is_valid:
        what = "one valid build123d solid" if want == 1 else f"a valid build123d shape with {want} solids"
        return step_shape, {"source": "step", "rebuild": "failed", "reason": f"the rebuild did not return {what}"}
    solid = as_part(made.solids()[0]) if want == 1 else made
    result = compare(solid.wrapped, step_shape.wrapped, cache_dir=cache_dir)
    record = {"rebuild": "checked", **result}
    if result.get("passed"):
        return solid, {"source": "rebuild", **record}
    return step_shape, {"source": "step", **record}


def _xyz(p) -> list[float]:
    return [round(p.X(), 4), round(p.Y(), 4), round(p.Z(), 4)]


def describe_faces(path: str | Path, *, solids: bool = False) -> dict[str, Any]:
    """Every face of a made part's STEP solid with its exact surface (what a rebuild has to make): kind, area,
    centroid and the surface's parameters (a plane's point and normal; a cylinder's, cone's, sphere's or torus's
    axis and radii); for a spline its degrees, control points and the kinds of its edges. Faces that lie on the
    same surface (a cylinder split in two halves) share a ``surface`` number."""
    from OCP.BRepAdaptor import BRepAdaptor_Curve, BRepAdaptor_Surface
    from OCP.BRepGProp import BRepGProp
    from OCP.GeomAbs import (
        GeomAbs_BSplineSurface,
        GeomAbs_Cone,
        GeomAbs_Cylinder,
        GeomAbs_Plane,
        GeomAbs_Sphere,
        GeomAbs_Torus,
    )
    from OCP.GProp import GProp_GProps
    from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE
    from OCP.TopExp import TopExp_Explorer
    from OCP.TopoDS import TopoDS

    from ..geometry import bbox, indexed_map
    from .imported import read_solid

    if solids:  # a bought component's model.step: any number of solids
        from OCP.TopAbs import TopAbs_SOLID

        from ..catalog.stepfile import load_step
        from .imported import _cache_dir

        shape, _info = load_step(Path(path), _cache_dir(Path(path)))
        source = {"file": Path(path).name}
        solid_map = indexed_map(shape, TopAbs_SOLID)
    else:
        solid, source = read_solid(Path(path))
        shape = solid.wrapped
        solid_map = None
    fm = indexed_map(shape, TopAbs_FACE)
    faces = []
    surfaces: dict[str, int] = {}
    for i in range(1, fm.Extent() + 1):
        face = TopoDS.Face(fm.FindKey(i))
        a = BRepAdaptor_Surface(face)
        g = GProp_GProps()
        BRepGProp.SurfaceProperties_s(face, g)
        t = a.GetType()
        row: dict[str, Any] = {"face": i, "kind": str(t).split("_")[-1], "area": round(abs(g.Mass()), 3),
                               "centroid": _xyz(g.CentreOfMass())}
        if t == GeomAbs_Plane:
            ax = a.Plane().Axis()
            row.update(point=_xyz(ax.Location()), normal=_xyz(ax.Direction()))
            n = ax.Direction()
            key = f"P{round(n.X(), 4)},{round(n.Y(), 4)},{round(n.Z(), 4)},{round(ax.Location().XYZ().Dot(n.XYZ()), 3)}"
        elif t in (GeomAbs_Cylinder, GeomAbs_Cone, GeomAbs_Sphere, GeomAbs_Torus):
            s = {GeomAbs_Cylinder: a.Cylinder, GeomAbs_Cone: a.Cone, GeomAbs_Sphere: a.Sphere,
                 GeomAbs_Torus: a.Torus}[t]()
            ax = s.Position().Axis() if t == GeomAbs_Sphere else s.Axis()
            row.update(axis_point=_xyz(ax.Location()), axis=_xyz(ax.Direction()))
            if t == GeomAbs_Cylinder:
                row["radius"] = round(s.Radius(), 4)
            elif t == GeomAbs_Cone:
                row.update(ref_radius=round(s.RefRadius(), 4), half_angle_deg=round(math.degrees(s.SemiAngle()), 4))
            elif t == GeomAbs_Sphere:
                row["radius"] = round(s.Radius(), 4)
            else:
                row.update(major_radius=round(s.MajorRadius(), 4), minor_radius=round(s.MinorRadius(), 4))
            key = f"{row['kind']}{row.get('radius', row.get('minor_radius', row.get('ref_radius')))}" \
                  f"{row['axis_point']}{row['axis']}{row.get('major_radius', '')}"
        else:
            if t == GeomAbs_BSplineSurface:
                b = a.BSpline()
                row.update(degree=[b.UDegree(), b.VDegree()], poles=[b.NbUPoles(), b.NbVPoles()],
                           rational=bool(b.IsURational() or b.IsVRational()))
            key = f"F{i}"
        edges: dict[str, int] = {}
        e = TopExp_Explorer(face, TopAbs_EDGE)
        while e.More():
            k = str(BRepAdaptor_Curve(TopoDS.Edge(e.Current())).GetType()).split("_")[-1]
            edges[k] = edges.get(k, 0) + 1
            e.Next()
        row["edges"] = edges
        row["surface"] = surfaces.setdefault(key, len(surfaces) + 1)
        if solid_map is not None and solid_map.Extent() > 1:
            row["solid"] = next((j for j in range(1, solid_map.Extent() + 1)
                                 if _has_face(solid_map.FindKey(j), face)), None)
        faces.append(row)
    eps = float(limits()["volume_precision"])
    if solid_map is not None:
        source["solids"] = solid_map.Extent()
    return {**source, "volume": round(_volume(shape, eps), 3), "bbox": bbox(shape),
            "face_kinds": face_kinds(shape), "faces": faces,
            "note": "STEP coordinates in mm. Faces with the same surface number lie on one surface."}


def _has_face(solid, face) -> bool:
    from OCP.TopAbs import TopAbs_FACE
    from OCP.TopExp import TopExp_Explorer

    e = TopExp_Explorer(solid, TopAbs_FACE)
    while e.More():
        if e.Current().IsSame(face):
            return True
        e.Next()
    return False

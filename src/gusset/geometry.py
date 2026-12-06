"""Shape helpers that need only OCP (no build123d): BREP/STEP I/O and metrics.

The UI process uses these to read the kernel's BREP files; the kernel and the
verification checks use them for metrics and STEP round-trips.
"""

from __future__ import annotations

import math
import os
from pathlib import Path
from typing import Any

from OCP.Bnd import Bnd_Box
from OCP.BRep import BRep_Builder
from OCP.BRepBndLib import BRepBndLib
from OCP.BRepCheck import BRepCheck_Analyzer
from OCP.BRepGProp import BRepGProp
from OCP.BRepTools import BRepTools
from OCP.collections import IndexedMap_TopoDS_Shape_TopTools_ShapeMapHasher as TopTools_IndexedMapOfShape
from OCP.GProp import GProp_GProps
from OCP.IFSelect import IFSelect_RetDone
from OCP.Interface import Interface_Static
from OCP.STEPControl import STEPControl_AsIs, STEPControl_Reader, STEPControl_Writer
from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE, TopAbs_SOLID, TopAbs_VERTEX
from OCP.TopExp import TopExp
from OCP.TopoDS import TopoDS_Shape

# The viewer's tessellation of curved faces per quality tier (``app/look.py``): the largest angle between neighbouring
# triangles' normals and the chord's largest distance from the face as a share of the body's size (OCCT's relative
# deviation, which turns into 4 x the coefficient x the body's longest side).
VIEW_DEVIATION = {"high": (math.radians(12), 0.001), "low": (math.radians(20), 0.001)}


class GeometryError(RuntimeError):
    pass


def write_brep(shape: TopoDS_Shape, path: str | Path) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + f".{os.getpid()}.tmp")
    if not BRepTools.Write_s(shape, str(tmp)):
        raise GeometryError(f"could not write BREP {path}")
    os.replace(tmp, path)
    return path


def view_meshed(shape: TopoDS_Shape) -> TopoDS_Shape:
    """``shape`` carrying the triangles the viewer draws, for its BREP file (``BRepTools.Write`` keeps them): the
    kernel meshes, so the viewer finds a body meshed and only presents it. OCP holds the GIL, so meshing a body in the
    app's process stalled its UI thread on any thread. Meshed to the finest tier (``VIEW_DEVIATION``): the viewer
    takes a mesh whose deflection is no coarser than its own and does not look at the angle.

    A shape meshed finely enough already (a STEP import's cached mesh) is returned as it is. Otherwise a copy of its
    topology (sharing its geometry) is meshed: the shape the kernel goes on measuring stays without triangles, since
    build123d's bounding box reads them when there are some."""
    from OCP.BRepBuilderAPI import BRepBuilderAPI_Copy
    from OCP.BRepMesh import BRepMesh_IncrementalMesh
    from OCP.StdPrs import StdPrs_ToolTriangulatedShape

    if StdPrs_ToolTriangulatedShape.IsTessellated_s(shape, _view_drawer()):
        return shape
    BRepMesh_IncrementalMesh.SetParallelDefault_s(True)
    copy = BRepBuilderAPI_Copy(shape, False, True).Shape()  # topology only; a mesh it had comes along
    StdPrs_ToolTriangulatedShape.Tessellate_s(copy, _view_drawer())
    return copy


def _view_drawer():
    """A drawer with the viewer's finest tessellation (a new one each time: OCCT stores the deflection it works out)."""
    from OCP.Prs3d import Prs3d_Drawer

    drawer = Prs3d_Drawer()
    drawer.SetDeviationAngle(min(angle for angle, _ in VIEW_DEVIATION.values()))
    drawer.SetDeviationCoefficient(min(c for _, c in VIEW_DEVIATION.values()))
    return drawer


def read_brep(path: str | Path) -> TopoDS_Shape:
    shape = TopoDS_Shape()
    if not BRepTools.Read_s(shape, str(path), BRep_Builder()):
        raise GeometryError(f"could not read BREP {path}")
    return shape


def write_step(shape: TopoDS_Shape, path: str | Path) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    Interface_Static.SetCVal_s("write.step.schema", "AP214")
    Interface_Static.SetCVal_s("write.step.unit", "MM")
    writer = STEPControl_Writer()
    writer.Transfer(shape, STEPControl_AsIs)
    if writer.Write(str(path)) != IFSelect_RetDone:
        raise GeometryError(f"could not write STEP {path}")
    return path


def read_step(path: str | Path) -> TopoDS_Shape:
    reader = STEPControl_Reader()
    if reader.ReadFile(str(path)) != IFSelect_RetDone:
        raise GeometryError(f"could not read STEP {path}")
    reader.TransferRoots()
    return reader.OneShape()


def indexed_map(shape: TopoDS_Shape, kind) -> TopTools_IndexedMapOfShape:
    """Sub-shapes of ``kind`` in TopExp order; indices are 1-based and stable for a given shape."""
    m = TopTools_IndexedMapOfShape()
    TopExp.MapShapes_s(shape, kind, m)
    return m


def counts(shape: TopoDS_Shape) -> dict[str, int]:
    return {
        "solids": indexed_map(shape, TopAbs_SOLID).Extent(),
        "faces": indexed_map(shape, TopAbs_FACE).Extent(),
        "edges": indexed_map(shape, TopAbs_EDGE).Extent(),
        "vertices": indexed_map(shape, TopAbs_VERTEX).Extent(),
    }


def bbox(shape: TopoDS_Shape) -> dict[str, list[float]]:
    box = Bnd_Box()
    BRepBndLib.AddOptimal_s(shape, box, False, False)
    if box.IsVoid():
        return {"min": [0.0, 0.0, 0.0], "max": [0.0, 0.0, 0.0], "size": [0.0, 0.0, 0.0]}
    pmin, pmax = box.CornerMin(), box.CornerMax()
    lo, hi = [pmin.X(), pmin.Y(), pmin.Z()], [pmax.X(), pmax.Y(), pmax.Z()]
    return {
        "min": [round(v, 6) for v in lo],
        "max": [round(v, 6) for v in hi],
        "size": [round(b - a, 6) for a, b in zip(lo, hi, strict=True)],
    }


def metrics(shape: TopoDS_Shape) -> dict[str, Any]:
    vprops = GProp_GProps()
    BRepGProp.VolumeProperties_s(shape, vprops)
    sprops = GProp_GProps()
    BRepGProp.SurfaceProperties_s(shape, sprops)
    return {
        "volume": round(vprops.Mass(), 6),
        "area": round(sprops.Mass(), 6),
        "bbox": bbox(shape),
        **counts(shape),
        "valid": bool(BRepCheck_Analyzer(shape).IsValid()),
    }


def step_roundtrip(shape: TopoDS_Shape, path: str | Path) -> dict[str, Any]:
    """Write ``shape`` to STEP, read it back and return the metrics of both."""
    write_step(shape, path)
    back = read_step(path)
    return {"before": metrics(shape), "after": metrics(back)}

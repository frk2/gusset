"""Shape helpers that need only OCP (no build123d): BREP/STEP I/O and metrics.

The UI process uses these to read the kernel's BREP files; the kernel and the
verification checks use them for metrics and STEP round-trips.
"""

from __future__ import annotations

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

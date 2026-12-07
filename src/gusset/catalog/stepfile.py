"""STEP files the user brings (a McMaster download, another vendor's part, their own part): read,
heal, cache, and propose joint frames and a spec card from the geometry.

Runs in the kernel worker, so a large file never blocks the UI. Reading:

* **units** - OCCT converts the file's length unit (mm, inch, m ...) to mm; the file's own unit is
  reported (``file_units``);
* **several solids** - the file becomes one component (a compound of every solid);
* **healing** - ``ShapeFix_Shape`` fixes small gaps and bad orientations; whether it changed
  anything is reported;
* **cache** - the healed shape is written as BREP with its triangulation under
  ``.gusset/cache/step/<sha256>.brep``, so a rebuild or the viewer reuses it.

The proposal (``propose``) finds the main axis (the coaxial cylinders with the most area): its
smallest inner cylinder is the ``bore``, its largest outer cylinder the ``outer`` diameter, and
the flat faces across it at each end ``bottom`` and ``top``; a part without a main axis gets
``bottom`` and ``top`` from its largest flat faces and ``hole_<n>`` axes from the holes through
them. The spec card gives bore, OD, width, the bounding box and holes that match a thread's tap
drill or clearance hole. Gusset stores both in ``component.toml`` ([frames], [spec]); the agent
refines them with ``component_frames``. The file's contents never leave the machine.
"""

from __future__ import annotations

import hashlib
import math
import time
from pathlib import Path
from typing import Any

from ..assembly.frames import canonical, make_frame


class StepError(RuntimeError):
    pass


def file_units(path: str | Path) -> list[str]:
    from OCP.IFSelect import IFSelect_RetDone
    from OCP.STEPControl import STEPControl_Reader

    try:
        from OCP.OCP.collections import Sequence_TCollection_AsciiString as Seq
    except ImportError:  # pragma: no cover - other OCP layouts
        from OCP.collections import Sequence_TCollection_AsciiString as Seq
    reader = STEPControl_Reader()
    if reader.ReadFile(str(path)) != IFSelect_RetDone:
        raise StepError(f"could not read STEP {path}")
    lengths, angles, solid = Seq(), Seq(), Seq()
    reader.FileUnits(lengths, angles, solid)
    return sorted({lengths.Value(i).ToCString() for i in range(1, lengths.Length() + 1)})


def _sha(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def read(path: str | Path) -> tuple[Any, dict[str, Any]]:
    """The file's shape in mm (one compound of every solid), healed, and what was found."""
    from OCP.BRep import BRep_Builder
    from OCP.BRepCheck import BRepCheck_Analyzer
    from OCP.IFSelect import IFSelect_RetDone
    from OCP.ShapeFix import ShapeFix_Shape
    from OCP.STEPControl import STEPControl_Reader
    from OCP.TopAbs import TopAbs_SHELL, TopAbs_SOLID
    from OCP.TopoDS import TopoDS_Compound

    from ..geometry import indexed_map

    path = Path(path)
    if not path.is_file():
        raise StepError(f"{path} does not exist")
    t0 = time.perf_counter()
    reader = STEPControl_Reader()
    if reader.ReadFile(str(path)) != IFSelect_RetDone:
        raise StepError(f"{path.name} is not a readable STEP file")
    reader.TransferRoots()
    shape = reader.OneShape()
    if shape is None or shape.IsNull():
        raise StepError(f"{path.name} has no shape")
    solids = indexed_map(shape, TopAbs_SOLID)
    n = solids.Extent()
    if n > 1:  # several solids: one compound, one component
        comp = TopoDS_Compound()
        b = BRep_Builder()
        b.MakeCompound(comp)
        for i in range(1, n + 1):
            b.Add(comp, solids.FindKey(i))
        shape = comp
    elif n == 0 and indexed_map(shape, TopAbs_SHELL).Extent() == 0:
        raise StepError(f"{path.name} has no solids or shells (a drawing or a point cloud?)")
    valid_before = BRepCheck_Analyzer(shape).IsValid()
    healed = False
    if not valid_before:
        fix = ShapeFix_Shape(shape)
        fix.Perform()
        shape = fix.Shape()
        healed = True
    info = {"file": path.name, "bytes": path.stat().st_size, "file_units": file_units(path), "units": "mm",
            "solids": n, "valid": bool(BRepCheck_Analyzer(shape).IsValid()), "healed": healed,
            "read_seconds": round(time.perf_counter() - t0, 3)}
    return shape, info


def load_step(path: str | Path, cache_dir: Path | None = None) -> tuple[Any, dict[str, Any]]:
    """``read`` with the per-project cache (BREP with triangulation, keyed by the file's bytes)."""
    import json

    from OCP.BRepMesh import BRepMesh_IncrementalMesh

    from ..geometry import read_brep, write_brep

    path = Path(path)
    if cache_dir is not None:
        key = _sha(path)[:32]
        brep = cache_dir / "step" / f"{key}.brep"
        meta = cache_dir / "step" / f"{key}.json"
        if brep.is_file() and meta.is_file():
            try:
                return read_brep(brep), {**json.loads(meta.read_text(encoding="utf-8")), "cached": True}
            except Exception:  # noqa: BLE001 - rebuild a broken entry
                pass
    shape, info = read(path)
    t0 = time.perf_counter()
    BRepMesh_IncrementalMesh(shape, 0.1, False, 0.5, True)  # the viewer's tessellation, cached with the BREP
    info["mesh_seconds"] = round(time.perf_counter() - t0, 3)
    if cache_dir is not None:
        write_brep(shape, brep)
        meta.write_text(json.dumps(info), encoding="utf-8")
        shape = read_brep(brep)  # as later builds read it: the same BREP and content hash (kernel/diskcache.py)
    info["cached"] = False
    return shape, info


# --------------------------------------------------------------------------- proposal


def _faces(shape) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    from OCP.BRepAdaptor import BRepAdaptor_Surface
    from OCP.BRepGProp import BRepGProp
    from OCP.BRepLProp import BRepLProp_SLProps
    from OCP.BRepTools import BRepTools
    from OCP.GeomAbs import GeomAbs_Cylinder, GeomAbs_Plane
    from OCP.GProp import GProp_GProps
    from OCP.TopAbs import TopAbs_FACE, TopAbs_REVERSED
    from OCP.TopoDS import TopoDS

    from ..geometry import indexed_map

    cyls, planes = [], []
    m = indexed_map(shape, TopAbs_FACE)
    for i in range(1, m.Extent() + 1):
        face = TopoDS.Face(m.FindKey(i))
        surf = BRepAdaptor_Surface(face)
        props = GProp_GProps()
        BRepGProp.SurfaceProperties_s(face, props)
        area = props.Mass()
        if area < 1e-6:
            continue
        c = props.CentreOfMass()
        center = (c.X(), c.Y(), c.Z())
        umin, umax, vmin, vmax = BRepTools.UVBounds_s(face)
        lp = BRepLProp_SLProps(surf, (umin + umax) / 2, (vmin + vmax) / 2, 1, 1e-6)
        if not lp.IsNormalDefined():
            continue
        nrm = lp.Normal()
        if face.Orientation() == TopAbs_REVERSED:
            nrm.Reverse()
        normal = (nrm.X(), nrm.Y(), nrm.Z())
        pt = lp.Value()
        if surf.GetType() == GeomAbs_Cylinder:
            cyl = surf.Cylinder()
            ax = cyl.Axis()
            d = (ax.Direction().X(), ax.Direction().Y(), ax.Direction().Z())
            o = (ax.Location().X(), ax.Location().Y(), ax.Location().Z())
            p = (pt.X(), pt.Y(), pt.Z())
            rel = tuple(p[k] - o[k] for k in range(3))
            along = sum(rel[k] * d[k] for k in range(3))
            radial = tuple(rel[k] - along * d[k] for k in range(3))
            inner = sum(radial[k] * normal[k] for k in range(3)) < 0
            # the face's extent along its axis, from its vertices
            ss = _extent(face, o, d)
            cyls.append({"index": i, "radius": cyl.Radius(), "axis": d, "origin": o, "area": area, "inner": inner,
                         "s": ss, "sweep": abs(umax - umin)})
        elif surf.GetType() == GeomAbs_Plane:
            planes.append({"index": i, "normal": normal, "center": center, "area": area})
    return cyls, planes


def _extent(face, o, d) -> tuple[float, float]:
    from OCP.BRep import BRep_Tool
    from OCP.TopAbs import TopAbs_VERTEX
    from OCP.TopoDS import TopoDS

    from ..geometry import indexed_map

    vs = indexed_map(face, TopAbs_VERTEX)
    s = []
    for i in range(1, vs.Extent() + 1):
        p = BRep_Tool.Pnt_s(TopoDS.Vertex(vs.FindKey(i)))
        s.append((p.X() - o[0]) * d[0] + (p.Y() - o[1]) * d[1] + (p.Z() - o[2]) * d[2])
    return (min(s), max(s)) if s else (0.0, 0.0)


def _same_axis(a, b, tol=0.05) -> bool:
    da, db = a["axis"], b["axis"]
    if abs(abs(sum(x * y for x, y in zip(da, db, strict=True))) - 1) > 1e-4:
        return False
    rel = [b["origin"][k] - a["origin"][k] for k in range(3)]
    along = sum(rel[k] * da[k] for k in range(3))
    off = math.sqrt(max(0.0, sum(r * r for r in rel) - along * along))
    return off < tol


def _r(v, nd=4):
    if isinstance(v, (list, tuple)):
        return [_r(x, nd) for x in v]
    return round(float(v), nd) + 0.0


def _thread_for(diameter: float) -> str | None:
    from ..processes import data as pdata

    best = None
    if diameter > 14.0:  # bigger holes are bores, not screw holes
        return None
    for name, row in pdata.load("threads").items():
        if "x" in name:
            continue
        if abs(row["tap_drill"] - diameter) <= 0.15:
            best = f"{name} tapped"
        elif best is None and abs(row["major"] * 1.1 - diameter) <= 0.25:
            best = f"{name} clearance"
    return best


def propose(shape) -> dict[str, Any]:
    """Frames and a spec card for an imported shape (see the module's docstring)."""
    from ..geometry import bbox

    box = bbox(shape)
    cyls, planes = _faces(shape)
    groups: list[list[dict[str, Any]]] = []
    for c in cyls:
        for g in groups:
            if _same_axis(g[0], c):
                g.append(c)
                break
        else:
            groups.append([c])
    frames: dict[str, dict[str, Any]] = {}
    spec: dict[str, Any] = {"bbox": _r(box["size"], 3)}
    notes: list[str] = []
    main = max(groups, key=lambda g: sum(c["area"] for c in g if c["sweep"] > 3.0), default=None)
    size_max = max(box["size"]) or 1.0
    main_ok = bool(main) and sum(c["area"] for c in main) > 0.15 * sum(p["area"] for p in planes) and max(
        c["radius"] for c in main) > 0.2 * size_max / 2
    if main_ok:
        d = canonical(list(main[0]["axis"]))
        o = main[0]["origin"]
        sgn = 1.0 if sum(main[0]["axis"][k] * d[k] for k in range(3)) > 0 else -1.0

        def s_range(c):
            a, b = c["s"]
            return (a * sgn, b * sgn) if sgn > 0 else (b * sgn, a * sgn)

        lo = min(s_range(c)[0] for c in main)
        hi = max(s_range(c)[1] for c in main)
        # the extent of the whole part along the axis (end faces may stick out past the cylinders)
        pts = [[box["min"][0], box["max"][0]], [box["min"][1], box["max"][1]], [box["min"][2], box["max"][2]]]
        corners = [(x, y, z) for x in pts[0] for y in pts[1] for z in pts[2]]
        proj = [sum((p[k] - o[k]) * d[k] for k in range(3)) for p in corners]
        if max(abs(x) for x in d) > 0.9999:  # an axis along X, Y or Z: the box gives the true ends
            lo, hi = min(lo, min(proj)), max(hi, max(proj))
        base = [o[k] + lo * d[k] for k in range(3)]
        inner = [c for c in main if c["inner"]]
        outer = [c for c in main if not c["inner"]]
        if inner:
            b = min(inner, key=lambda c: c["radius"])
            frames["bore"] = {**make_frame(base, d, "axis"), "source": f"proposed: smallest bore Ø{2 * b['radius']:.3g} on the main axis"}
            spec["bore"] = _r(2 * b["radius"], 3)
        if outer:
            od = max(outer, key=lambda c: c["radius"])
            frames["outer"] = {**make_frame(base, d, "axis"), "source": f"proposed: outside Ø{2 * od['radius']:.3g} on the main axis"}
            spec["od"] = _r(2 * od["radius"], 3)
        frames["axis"] = {**make_frame(base, d, "axis"), "source": "proposed: the main axis, origin at its low end"}
        spec["width"] = _r(hi - lo, 3)
        ends = [p for p in planes if abs(abs(sum(p["normal"][k] * d[k] for k in range(3))) - 1) < 1e-3]
        for name, want in (("bottom", -1.0), ("top", 1.0)):
            cand = [p for p in ends if sum(p["normal"][k] * d[k] for k in range(3)) * want > 0]
            if cand:
                s_of = [sum((p["center"][k] - o[k]) * d[k] for k in range(3)) for p in cand]
                target = lo if want < 0 else hi
                best = min(zip(cand, s_of, strict=True), key=lambda ps: (round(abs(ps[1] - target), 2), -ps[0]["area"]))[0]
                s_best = sum((best["center"][k] - o[k]) * d[k] for k in range(3))
                origin = [o[k] + s_best * d[k] for k in range(3)]
                frames[name] = {**make_frame(origin, [want * x for x in d], "plane"),
                                "source": f"proposed: the flat face across the axis at its {'low' if want < 0 else 'high'} end"}
        notes.append("round part: bore/outer on the main axis, bottom/top across it")
    else:
        if planes:
            big = max(planes, key=lambda p: p["area"])
            n = big["normal"]
            opp = [p for p in planes if sum(p["normal"][k] * n[k] for k in range(3)) < -0.999]
            # the bottom is the big face whose normal points down (or the largest one)
            down = [p for p in (big, *opp) if p["normal"][2] < -0.5]
            bottom = max(down, key=lambda p: p["area"]) if down else big
            frames["bottom"] = {**make_frame(bottom["center"], bottom["normal"], "plane"),
                                "source": "proposed: the largest flat face (mounting face)"}
            nb = bottom["normal"]
            tops = [p for p in planes if sum(p["normal"][k] * nb[k] for k in range(3)) < -0.999]
            if tops:
                t = max(tops, key=lambda p: (sum((p["center"][k] - bottom["center"][k]) * -nb[k] for k in range(3)),
                                             p["area"]))
                frames["top"] = {**make_frame(t["center"], t["normal"], "plane"),
                                 "source": "proposed: the flat face opposite the mounting face"}
            # holes through the mounting face
            holes = [c for c in cyls if c["inner"] and abs(abs(sum(c["axis"][k] * nb[k] for k in range(3))) - 1) < 1e-3
                     and c["sweep"] > 3.0]
            seen: list[dict[str, Any]] = []
            for c in sorted(holes, key=lambda c: (c["radius"], c["origin"])):
                if any(_same_axis(c, h) for h in seen):
                    continue
                seen.append(c)
            for i, c in enumerate(seen[:8], 1):
                rel = [bottom["center"][k] - c["origin"][k] for k in range(3)]
                ax = c["axis"]
                s = sum(rel[k] * ax[k] for k in range(3))
                at = [c["origin"][k] + s * ax[k] for k in range(3)]
                frames[f"hole_{i}"] = {**make_frame(at, [-x for x in nb], "axis"),
                                       "source": f"proposed: hole Ø{2 * c['radius']:.3g} through the mounting face"}
            if seen:
                sizes: dict[float, int] = {}
                for c in seen:
                    sizes[_r(2 * c["radius"], 2)] = sizes.get(_r(2 * c["radius"], 2), 0) + 1
                spec["holes"] = [f"{n} x Ø{d:g}" for d, n in sorted(sizes.items())]
                threads = sorted({t for d in sizes if (t := _thread_for(d))})
                if threads:
                    spec["thread"] = ", ".join(threads)
        notes.append("prismatic part: bottom = the mounting face, holes through it")
    if main_ok:
        # threads from small inner cylinders off the main axis (mounting holes)
        small = [c for c in cyls if c["inner"] and not any(c is m for m in main) and c["sweep"] > 3.0]
        threads = sorted({t for c in small if (t := _thread_for(2 * c["radius"]))})
        if threads:
            spec["thread"] = ", ".join(threads)
    spec["length"] = _r(max(box["size"]), 3)
    for fr in frames.values():
        fr["origin"] = _r(fr["origin"], 4)
        fr["z"] = _r(fr["z"], 6)
        if "x" in fr:
            fr["x"] = _r(fr["x"], 6)
    return {"frames": frames, "spec": spec, "notes": notes}


def inspect(path: str | Path, cache_dir: str | Path | None = None) -> dict[str, Any]:
    """Kernel op ``inspect_step``: read the file (cached) and propose frames and a spec card."""
    from ..geometry import metrics

    shape, info = load_step(path, Path(cache_dir) if cache_dir else None)
    t0 = time.perf_counter()
    out = propose(shape)
    out["seconds"] = round(time.perf_counter() - t0, 3)
    out["info"] = info
    out["metrics"] = metrics(shape)
    return out

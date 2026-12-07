"""Made parts from a STEP file: a part the user designed in another CAD program, made by a maker.

A part file declares its maker and process as usual and takes its geometry from the file::

    PART = made(by="sendcutsend", process=SheetMetal(material="5052-H32", thickness=2.03))
    result = PART.imported("bracket.step").part()

``PART.imported(path)`` reads the STEP next to the part file (``parts/<name>.step``; a relative path is
taken from the part file's folder, then from the project's ``parts/``), converts it to mm, heals it and
caches it with the project's STEP cache. The file must hold one solid. The returned builder is the
process's own builder with the file's shape as its geometry, so the provenance, maker, DFM, exports
and quotes work as for a part designed in Gusset. Pass ``modify(shape)`` as the ``modify=`` callback
to build from edited geometry without rewriting the STEP. The callback takes the solid in source
coordinates and returns one solid; DFM and exports use that result. Pass ``rebuild=fn`` (no arguments,
returns the same solid made from Gusset's own geometry in the STEP's coordinates) and the part uses the
rebuild when it matches the STEP within ``data/rebuild.toml``, else the STEP, with the comparison in
``summary()["imported"]["geometry"]`` (``processes/rebuild.py``); ``use="step"`` keeps the STEP. Imported
builders do not have a native feature history. Sheet metal, tube, printed, machined, turned and cast parts can be imported.

DFM works from the geometry, since the file has no feature history:

* **sheet metal** - the faces are sorted into the sheet's two skins (``thickness_at`` is the sheet
  thickness), its cut edges (strips no wider than the sheet) and anything else (not one uniform
  sheet). Bends are coaxial cylinder pairs (inside radius r, outside r + t) and sharp concave edges
  between the skins (inside radius 0); holes are full cylinders through the sheet. Gauge, bendable,
  bend radius, angle and length, hole diameter, hole to bend and hole to edge run on those; a flat
  part's blank is its largest skin face (also the DXF). A bent part is not unfolded: the maker
  unfolds the STEP.
* **tube** - round, square or rectangular straight stock and round analytic bends. Profile, outside
  size and wall come from the analytic skins, even with cuts. Stock, axial span or developed blank
  length, and bend tooling can be checked, but the file does not supply a bend or cut program.
* **machined** - the stock is the part's bounding box (or ``Machined(stock=...)`` around it), the
  setups default to top and bottom (``imported(path, setups=["+Z", "-Z", "+X"])``); internal radii,
  reach, walls and floors run as for a designed part, and holes are checked for standard drills.
* **turned** - the turning axis is the axis of the coaxial cylinders with the most area; the part
  is moved so that axis is Z with its low end at z = 0, and its half-section is cut from it, so the
  bar, length, slenderness and internal access checks and the drawing run as for a designed part.
* **printed** - the solid is the file's; orientation and settings work as usual.
* **cast** - the solid is the file's, at its finished size; every casting rule runs on it.
"""

from __future__ import annotations

import math
import sys
from collections.abc import Callable
from contextvars import ContextVar
from pathlib import Path
from typing import Any

from ..provenance import MadePart, tube_section_mismatch
from . import data, geom
from .base import BuilderError, Finding, as_part, fmt
from .tube import TubeBuilder
from .tube_step import TubeRecognitionError, tube_description, tube_features

STEP_SUFFIXES = (".step", ".stp")
SETUP_NAMES = {"+Z": "top", "-Z": "bottom", "+X": "right", "-X": "left", "+Y": "back", "-Y": "front"}


# ---------------------------------------------------------------------------- reading


def resolve(path: str | Path, caller_file: str | None = None) -> Path:
    """The STEP file a part file names: absolute, next to the part file, or in the project's parts/."""
    p = Path(path).expanduser()
    if p.is_absolute():
        return p
    candidates = []
    if caller_file:
        here = Path(caller_file).resolve().parent
        candidates.append(here / p)
        from ..project import find_project_root

        root = find_project_root(here)
        if root is not None:
            candidates.append(root / "parts" / p)
    candidates.append(Path.cwd() / p)
    for c in candidates:
        if c.is_file():
            return c
    return candidates[0]


def _cache_dir(path: Path) -> Path | None:
    """The STEP read and rebuild comparison caches for a part's STEP file: its project's, also in a task's
    sandbox (``project.shared_cache_dir``)."""
    from ..project import find_project_root, shared_cache_dir

    root = find_project_root(path.parent)
    return shared_cache_dir(root) if root is not None else None


def _read_solids(path: Path):
    """The located solids in STEP order, in mm. Instances in different locations stay separate."""
    from OCP.TopAbs import TopAbs_SOLID

    from ..catalog.stepfile import StepError, load_step
    from ..geometry import indexed_map

    if path.suffix.lower() not in STEP_SUFFIXES:
        raise BuilderError(f"imported(): {path.name} is not a STEP file (.step or .stp)")
    if not path.is_file():
        raise BuilderError(f"imported(): {path} does not exist")
    try:
        shape, info = load_step(path, _cache_dir(path))
    except StepError as exc:
        raise BuilderError(f"imported(): {exc}") from exc
    source = {"file": path.name, "file_units": info.get("file_units"), "healed": info.get("healed", False),
              "valid": info.get("valid", True)}
    return indexed_map(shape, TopAbs_SOLID), source


def _solid_at(solids, index: int):
    from build123d import Solid
    from OCP.TopoDS import TopoDS

    return as_part(Solid(TopoDS.Solid(solids.FindKey(index))))


def read_solid(path: str | Path) -> tuple[Any, dict[str, Any]]:
    """The file's one solid as a build123d ``Part`` (mm, healed, cached) and what was read."""
    path = Path(path)
    solids, source = _read_solids(path)
    n = solids.Extent()
    if n == 0:
        raise BuilderError(f"imported(): {path.name} has no solid (only surfaces); a made part is one solid")
    if n > 1:
        raise BuilderError(f"imported(): {path.name} has {n} solids; use inspect_step_parts and import_step_parts "
                           "for multiple made parts, or import as Bought for a purchased assembly")
    return _solid_at(solids, 1), source


# Used only when the kernel builds the before side of a DFM diff in a scratch overlay.
OMIT_IMPORT_EDITS = ContextVar("omit_import_edits", default=False)


def imported_builder(part: MadePart, path: str | Path, *, caller_file: str | None = None,
                     modify: Callable[[Any], Any] | None = None, rebuild: Callable[[], Any] | None = None,
                     use: str = "rebuild", **options: Any):
    """The builder of ``part``'s process with the STEP geometry, its checked rebuild (``rebuild=``; ``use="step"``
    keeps the STEP) and an optional edit of either (``modify=``)."""
    kind = part.process.kind
    cls = IMPORT_BUILDERS[kind]
    material, info = data.material(part.process.material)
    if material is None or kind not in info.get("processes", []):
        raise BuilderError(f"{part.process.material!r} is not a known material for {kind.replace('_', ' ')}; "
                           "choose one from materials or define it for this process in materials.toml")
    file = resolve(path, caller_file)
    shape, source = read_solid(file)
    from .rebuild import choose

    shape, source["geometry"] = choose(shape, rebuild, use, cache_dir=_cache_dir(file))
    if OMIT_IMPORT_EDITS.get():
        modify = None
        options.pop("round_corners", None)
    if modify is not None:
        from build123d import Shape

        edited = modify(shape)
        if not isinstance(edited, Shape) or edited.wrapped is None or len(edited.solids()) != 1 or not edited.is_valid:
            raise BuilderError("PART.imported(modify=...) must return one valid build123d solid")
        shape = as_part(edited.solids()[0])
    return cls(part, shape, source, **options)


def caller_file(depth: int = 2) -> str | None:
    """``__file__`` of the part file that called ``PART.imported``."""
    try:
        return sys._getframe(depth).f_globals.get("__file__")
    except ValueError:  # pragma: no cover - a shallow stack
        return None


# ----------------------------------------------------------------------- shared bits


def _dist(a: list, b: list) -> float:
    """The smallest distance between two lists of TopoDS shapes."""
    from build123d import Compound, Shape
    from OCP.BRepExtrema import BRepExtrema_DistShapeShape

    if not a or not b:
        return math.inf
    ca = Compound([Shape.cast(s) for s in a]).wrapped
    cb = Compound([Shape.cast(s) for s in b]).wrapped
    d = BRepExtrema_DistShapeShape(ca, cb)
    return d.Value() if d.IsDone() else math.inf


def _boundary_dist(face, point) -> float:
    """Distance from a point on a face to the face's boundary (its edges)."""
    from build123d import Compound, Shape
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeVertex
    from OCP.BRepExtrema import BRepExtrema_DistShapeShape
    from OCP.gp import gp_Pnt

    v = BRepBuilderAPI_MakeVertex(gp_Pnt(*point)).Vertex()
    edges = geom.edges(face)
    if not edges:
        return math.inf
    d = BRepExtrema_DistShapeShape(v, Compound([Shape.cast(e) for e in edges]).wrapped)
    return d.Value() if d.IsDone() else math.inf


def _uv_sweep(face) -> float:
    from OCP.BRepTools import BRepTools
    from OCP.TopoDS import TopoDS

    umin, umax, _vmin, _vmax = BRepTools.UVBounds_s(TopoDS.Face(face))
    return abs(umax - umin)


def _axial_extent(face, origin, axis) -> tuple[float, float]:
    from OCP.BRep import BRep_Tool
    from OCP.TopAbs import TopAbs_VERTEX
    from OCP.TopoDS import TopoDS

    from ..geometry import indexed_map

    vs = indexed_map(face, TopAbs_VERTEX)
    s = []
    for i in range(1, vs.Extent() + 1):
        p = BRep_Tool.Pnt_s(TopoDS.Vertex(vs.FindKey(i)))
        s.append(geom.dot(geom.sub((p.X(), p.Y(), p.Z()), origin), axis))
    if not s:  # a full cylinder with only seam vertices: use the face's bounding box along the axis
        return (0.0, 0.0)
    return (min(s), max(s))


def _concave_cylinder(face, cyl) -> bool:
    """Whether a cylindrical face's outward normal points at its axis (a hole or an inside corner)."""
    r, p, a = cyl
    fp = geom.inside_point(face)
    if fp is None:
        return False
    radial = geom.sub(fp.point, p)
    radial = geom.sub(radial, geom.mul(a, geom.dot(radial, a)))
    return geom.dot(radial, fp.normal) < 0


def _same_axis(c1, c2, tol: float = 0.05) -> bool:
    (_r1, p1, a1), (_r2, p2, a2) = c1, c2
    return geom.colinear(p1, a1, p2, a2, tol)


def _holes(cyls: list[tuple[Any, tuple]], sweep_tol: float = 0.1) -> list[dict[str, Any]]:
    """Full holes: concave cylinders grouped by axis and radius whose sweeps add up to a full turn."""
    groups: list[dict[str, Any]] = []
    for f, c in cyls:
        for g in groups:
            if abs(g["cyl"][0] - c[0]) < 1e-3 and _same_axis(g["cyl"], c, 1e-3):
                g["faces"].append(f)
                g["sweep"] += _uv_sweep(f)
                break
        else:
            groups.append({"cyl": c, "faces": [f], "sweep": _uv_sweep(f)})
    out = []
    for g in groups:
        if g["sweep"] >= 2 * math.pi - sweep_tol:
            r, p, a = g["cyl"]
            out.append({"diameter": 2 * r, "point": p, "axis": a, "faces": g["faces"]})
    return sorted(out, key=lambda h: (h["diameter"], h["point"]))


class ImportedMixin:
    """What an imported part's builder adds: the file it came from and the rules that cannot run on a
    file (they need the part's operations, such as a bend's relief cut or a tapped hole's thread)."""

    source: dict[str, Any]
    not_checked: tuple[str, ...] = ()  # rule ids

    def _imported_info(self) -> dict[str, Any]:
        from .rules import RULES

        out = {**self.source}
        if self.not_checked:
            out["not_checked"] = list(self.not_checked)
            out["not_checked_titles"] = [RULES[r].title for r in self.not_checked]
        return out


def _fixed(op: str):
    def blocked(self, *args, **kwargs):
        raise BuilderError(f"{op}(): this part's geometry comes from {self.source['file']} (PART.imported). "
                           "Edit the solid with PART.imported(path, modify=...) or rebuild it with PART.builder(); "
                           "keep the original STEP unchanged")

    blocked.__name__ = op
    return blocked


# ------------------------------------------------------------------------ sheet metal

from .sheet import SheetMetalBuilder  # noqa: E402 - after the helpers above


def sheet_features(shape, thickness: float | None = None) -> dict[str, Any]:
    """Sort an imported sheet part's faces and find its bends and holes (see the module docstring).

    ``thickness`` is the declared sheet thickness, used for the strip test only when the file has no
    flat face to measure; the measured thickness comes from the largest flat face."""
    faces = [f for f in geom.faces(shape) if geom.area(f) > 1e-6]
    planes = [f for f in faces if geom.surface_type(f) == "plane"]
    if not planes:
        return {"thickness": None, "skins": [], "sides": [], "odd": faces, "bends": [], "holes": [],
                "largest": None, "flat_size": None}
    largest = max(planes, key=geom.area)
    meas = [geom.thickness_at(shape, fp) for fp in (geom.sample(largest, 3) or [geom.inside_point(largest)]) if fp]
    meas = sorted(m for m in meas if math.isfinite(m))
    t = meas[len(meas) // 2] if meas else (thickness or 0.0)
    tol = max(0.02, 0.02 * t)
    skins, sides, odd = [], [], []
    side_cyls: list[tuple[Any, tuple]] = []
    skin_cyls: list[tuple[Any, tuple]] = []
    for f in faces:
        cyl = geom.cylinder(f)
        pts = geom.sample(f, 3) or ([geom.inside_point(f)] if geom.inside_point(f) else [])
        if cyl is not None:
            lo, hi = _axial_extent(f, cyl[1], cyl[2])
            if hi - lo <= t + tol and hi - lo > 0:
                sides.append(f)
                side_cyls.append((f, cyl))
                continue
        thk = [geom.thickness_at(shape, fp) for fp in pts]
        near = sum(1 for x in thk if math.isfinite(x) and abs(x - t) <= tol)
        if pts and near * 3 >= 2 * len(pts):
            skins.append(f)
            if cyl is not None:
                skin_cyls.append((f, cyl))
            continue
        if pts and all(_boundary_dist(f, fp.point) <= t / 2 + tol for fp in pts):
            sides.append(f)
            if cyl is not None:
                side_cyls.append((f, cyl))
            continue
        odd.append(f)

    # bends: coaxial skin cylinders (inside r, outside r + t)
    groups: list[dict[str, Any]] = []
    for f, c in skin_cyls:
        for g in groups:
            if _same_axis(g["cyl"], c):
                g["faces"].append((f, c))
                break
        else:
            groups.append({"cyl": c, "faces": [(f, c)]})
    bends = []
    for g in groups:
        inner = [c[0] for f, c in g["faces"] if _concave_cylinder(f, c)]
        outer = [c[0] for f, c in g["faces"] if not _concave_cylinder(f, c)]
        r_in = min(inner) if inner else max(0.0, (max(outer) if outer else t) - t)
        _r, p, a = g["cyl"]
        ext = [_axial_extent(f, p, a) for f, _c in g["faces"]]
        lo, hi = min(e[0] for e in ext), max(e[1] for e in ext)
        sweep = max(_uv_sweep(f) for f, _c in g["faces"])
        bends.append({"inside_radius": round(r_in, 4), "angle": round(math.degrees(sweep), 3),
                      "length": round(hi - lo, 4), "faces": [f for f, _c in g["faces"]], "edges": []})
    # sharp bends: concave edges between two skins
    em = geom.edge_map(shape)
    for e in geom.edges(shape):
        if geom.edge_line(e) is None:
            continue
        kind, angle = geom.edge_concavity(shape, e, em)
        if kind != "concave" or angle < 5:
            continue
        idx = em.FindIndex(e)
        adj = geom.unique(list(em.FindFromIndex(idx))) if idx else []
        if len(adj) == 2 and all(any(a.IsSame(s) for s in skins) for a in adj):
            (p0, p1) = geom.edge_line(e)
            bends.append({"inside_radius": 0.0, "angle": round(angle, 3), "length": round(math.dist(p0, p1), 4),
                          "faces": [], "edges": [e]})
    for i, b in enumerate(bends, 1):
        b["name"] = f"bend {i}"
    holes = _holes([(f, c) for f, c in side_cyls if _concave_cylinder(f, c)])
    flat_size = None
    if not bends:
        flat_size = _flat_size(largest)
    return {"thickness": round(t, 4), "skins": skins, "sides": sides, "odd": odd, "bends": bends,
            "holes": holes, "largest": largest, "flat_size": flat_size}


def _flat_plane(face):
    """A plane on a flat face: z its outward normal, x along its longest straight edge."""
    from build123d import Plane

    fp = geom.inside_point(face)
    n = fp.normal
    best, x = 0.0, None
    for e in geom.edges(face):
        line = geom.edge_line(e)
        if line is None:
            continue
        d = geom.sub(line[1], line[0])
        if geom.norm(d) > best:
            best, x = geom.norm(d), geom.unit(d)
    if x is None:
        x = geom.unit(geom.cross((0, 0, 1), n)) if abs(n[2]) < 0.99 else (1.0, 0.0, 0.0)
    return Plane(origin=fp.point, x_dir=x, z_dir=n)


def _flat_face(face):
    """A flat face in its own plane's coordinates (XY)."""
    from build123d import Face

    return _flat_plane(face).to_local_coords(Face(face))


def _flat_size(face) -> tuple[float, float]:
    bb = _flat_face(face).bounding_box()
    w, h = sorted((bb.size.X, bb.size.Y), reverse=True)
    return (round(w, 4), round(h, 4))


class ImportedSheetMetalBuilder(ImportedMixin, SheetMetalBuilder):
    """A sheet metal part from a STEP file: ``PART.imported("bracket.step")``."""

    not_checked = ("sheet.bend_relief", "sheet.flange_length", "sheet.pem")

    def __init__(self, part, shape, source: dict[str, Any]):
        super().__init__(part)
        self._imported = shape
        self.source = source
        self._features: dict[str, Any] | None = None

    def _build(self):
        return self._imported

    @property
    def features(self) -> dict[str, Any]:
        if self._features is None:
            self._features = sheet_features(self.part(), self.t)
        return self._features

    @property
    def flat(self) -> bool:
        return not self.features["bends"]

    def _bend_widths(self) -> list[float]:
        return [b["length"] for b in self.features["bends"]]

    def flat_size(self) -> tuple[float, float] | tuple:
        fs = self.features["flat_size"]
        return tuple(fs) if fs else ()

    def flat_face(self):
        if not self.flat:
            raise BuilderError(f"{self.source['file']} is bent; Gusset does not unfold an imported part (the maker "
                               "unfolds the STEP)")
        return _flat_face(self.features["largest"])

    def bend_table(self) -> list[dict[str, Any]]:
        return [{"bend": b["name"], "angle": b["angle"], "inside_radius": b["inside_radius"], "length": b["length"]}
                for b in self.features["bends"]]

    def hardware(self) -> list[dict[str, Any]]:
        return []

    def summary(self) -> dict[str, Any]:
        f = self.features
        out = {
            "thickness": self.t,
            "measured_thickness": f["thickness"],
            "k_factor": self.k,
            "gauge": (self.limits["gauge"] or {}).get("label"),
            "stock": (self.limits["gauge"] or {}).get("stock"),
            "maker": self.maker_id,
            "bends": self.bend_table(),
            "holes": [round(h["diameter"], 4) for h in f["holes"]],
            "hardware": [],
            "imported": self._imported_info(),
        }
        if f["flat_size"]:
            out["flat_size"] = list(f["flat_size"])
        return out

    def extras(self, cache_dir: Path, name: str) -> dict[str, Any]:
        return {}

    def _export(self, kind: str, out_dir: Path, name: str) -> list[Path]:
        if kind == "step":
            return self._export_step(out_dir, name)
        if kind == "dxf":
            return [self.write_dxf(out_dir / f"{name}-flat.dxf")] if self.flat else []
        if kind == "bend_table":
            return self.write_bend_table(out_dir, name) if not self.flat else []
        raise BuilderError(f"unknown export {kind!r}")

    def write_dxf(self, path: Path) -> Path:
        from build123d import ExportDXF

        dxf = ExportDXF()
        dxf.add_layer("CUT")
        dxf.add_shape(self.flat_face().edges(), layer="CUT")
        dxf.write(str(path))
        return path

    def write_bend_table(self, out_dir: Path, name: str) -> list[Path]:
        rows = self.bend_table()
        csv_path = out_dir / f"{name}-bends.csv"
        csv_path.write_text("bend,angle,inside_radius,length\n" + "".join(
            f"{r['bend']},{r['angle']},{r['inside_radius']},{r['length']}\n" for r in rows), encoding="utf-8")
        md = [f"# Bends found in {self.source['file']}: {name}", "",
              f"- material: {self.process.material}, thickness {fmt(self.t)} mm",
              "- imported from STEP: the maker unfolds the part; Gusset found these bends in the file", "",
              "| bend | angle | inside r | bend line |", "|---|---|---|---|"]
        md += [f"| {r['bend']} | {fmt(r['angle'])}° | {fmt(r['inside_radius'])} | {fmt(r['length'])} |" for r in rows]
        md_path = out_dir / f"{name}-bends.md"
        md_path.write_text("\n".join(md) + "\n", encoding="utf-8")
        return [csv_path, md_path]

    def _dfm(self) -> list[Finding]:
        t = self.t
        lim = self.limits
        f = self.features
        out: list[Finding] = []
        tm = f["thickness"]
        if tm is None:
            return [Finding("sheet.uniform_thickness", "error",
                            f"{self.source['file']} has no flat face; it is not a sheet metal part",
                            measured="no flat face", unit="")]
        if abs(tm - t) > max(0.02, 0.02 * t):
            out.append(Finding("sheet.uniform_thickness", "error",
                               f"{self.source['file']} is {fmt(round(tm, 3))} mm sheet; PART declares {fmt(t)} mm",
                               measured=tm, limit=t, faces=[f["largest"]]))
        if f["odd"]:
            out.append(Finding("sheet.uniform_thickness", "error",
                               f"{len(f['odd'])} face(s) are not part of one {fmt(round(tm, 3))} mm sheet (a boss, a "
                               "step, a counterbore or a chamfer?); a sheet metal part is one uniform thickness",
                               measured=len(f["odd"]), limit=0, unit="faces", faces=f["odd"]))
        out += self._gauge_findings()
        bends = f["bends"]
        if bends and not lim["bendable"]:
            g = lim["gauge"]
            out.append(Finding("sheet.bendable", "error",
                               f"{g.get('label') or fmt(g['t']) + ' mm'} {g.get('stock', lim['material'])} is not bent "
                               f"on the press brake; make the part flat or choose a gauge that bends",
                               measured=t, limit="bendable", unit="mm",
                               faces=geom.unique([x for b in bends for x in b["faces"]])))
        min_r = float(lim["min_radius"])
        max_angle, max_len = lim.get("max_angle"), lim.get("max_bend_length")
        for b in bends:
            kw = {"faces": b["faces"], "edges": b["edges"]}
            if max_angle and b["angle"] > float(max_angle) + 1.0:
                out.append(Finding("sheet.bend_angle", "error",
                                   f"{b['name']}: {fmt(b['angle'])} deg is past {self.maker_label()}'s "
                                   f"{fmt(float(max_angle))} deg maximum for {fmt(t)} mm sheet",
                                   measured=b["angle"], limit=float(max_angle), unit="deg", **kw))
            if max_len and b["length"] > float(max_len) + 1e-6:
                out.append(Finding("sheet.bend_length", "error",
                                   f"{b['name']}: the bend line is {fmt(round(b['length'], 2))} mm long; "
                                   f"{self.maker_label()} bends at most {fmt(float(max_len))} mm in {fmt(t)} mm sheet",
                                   measured=b["length"], limit=float(max_len), **kw))
            if b["inside_radius"] < min_r - 1e-3:
                sharp = " (a sharp inside corner)" if b["inside_radius"] <= 1e-6 else ""
                out.append(Finding("sheet.bend_radius", "error",
                                   f"{b['name']}: inside radius {fmt(round(b['inside_radius'], 3))} mm{sharp} is below "
                                   f"the {fmt(min_r)} mm minimum for {fmt(t)} mm "
                                   f"{lim['material'] or self.process.material}",
                                   measured=b["inside_radius"], limit=min_r, **kw))
        min_hole, min_hole_rec = float(lim["min_hole"]), float(lim["min_hole_rec"])
        h2b = float(lim["hole_to_bend"])
        h2b_why = (f"{self.maker_label()}'s minimum" if lim.get("hole_to_bend_from_data")
                   else f"{fmt(lim['hole_to_bend_factor'])} t")
        h2e = float(lim["hole_to_edge"])
        hole_faces = [x for h in f["holes"] for x in h["faces"]]
        edges = [s for s in f["sides"] if not any(s.IsSame(h) for h in hole_faces)]
        for h in f["holes"]:
            d = h["diameter"]
            if d < min_hole - 1e-3:
                out.append(Finding("sheet.hole_diameter", "error",
                                   f"Ø{fmt(round(d, 3))} hole is below the {fmt(min_hole)} mm minimum for {fmt(t)} mm "
                                   "sheet; it cannot be cut cleanly", measured=d, limit=min_hole, faces=h["faces"]))
            elif d < min_hole_rec - 1e-3:
                out.append(Finding("sheet.hole_diameter", "warning",
                                   f"Ø{fmt(round(d, 3))} hole is below the recommended {fmt(min_hole_rec)} mm for "
                                   f"{fmt(t)} mm sheet", measured=d, limit=min_hole_rec, faces=h["faces"]))
            for b in bends:
                dist = _dist(h["faces"], b["faces"] + b["edges"])
                if dist < h2b - 1e-3:
                    out.append(Finding("sheet.hole_to_bend", "error",
                                       f"Ø{fmt(round(d, 3))} hole is {fmt(round(dist, 3))} mm from {b['name']}; keep "
                                       f"{fmt(h2b)} mm ({h2b_why}) or it distorts", measured=dist, limit=h2b,
                                       faces=h["faces"] + b["faces"], edges=b["edges"]))
            dist = _dist(h["faces"], edges)
            if dist < h2e - 1e-3:
                out.append(Finding("sheet.hole_to_edge", "warning",
                                   f"Ø{fmt(round(d, 3))} hole is {fmt(round(dist, 3))} mm from the edge; keep at least "
                                   f"{fmt(h2e)} mm", measured=dist, limit=h2e, faces=h["faces"]))
        blank = lim.get("max_blank")
        if f["flat_size"]:
            fw, fh = f["flat_size"]
            if blank and not self._fits([fw, fh], list(blank)):
                out.append(Finding("sheet.blank_size", "error",
                                   f"the flat blank is {fmt(round(fw, 1))} x {fmt(round(fh, 1))} mm; "
                                   f"{self.maker_label()}'s largest {fmt(t)} mm sheet part is "
                                   f"{fmt(blank[0])} x {fmt(blank[1])} mm",
                                   measured=f"{fmt(round(fw, 1))} x {fmt(round(fh, 1))}",
                                   limit=f"{fmt(blank[0])} x {fmt(blank[1])}"))
        else:
            out.append(Finding("sheet.flat_pattern", "info",
                               f"{len(bends)} bend(s) found in {self.source['file']}; Gusset does not unfold an "
                               "imported part, so the flat blank, its size and the bend deductions come from the maker",
                               measured=len(bends), unit="bends"))
        return out


for _op in ("base_flange", "edge_flange", "tab", "cutout", "hole", "pem"):
    setattr(ImportedSheetMetalBuilder, _op, _fixed(_op))


# ----------------------------------------------------------------------------- tube


class ImportedTubeBuilder(ImportedMixin, TubeBuilder):
    """Keep the source solid in place and check only what can be measured from it."""

    export_kinds = ("step",)
    # Preserve the imported faces (also referenced by bend tooling findings).
    clean_geometry = False

    def __init__(self, part, shape, source):
        super().__init__(part)
        self.source = source
        self._imported = shape
        try:
            found = tube_features(shape)
        except TubeRecognitionError as exc:
            raise BuilderError(f"{source['file']} has {exc}") from exc
        p = self.process
        if mismatch := tube_section_mismatch(found, p.profile, p.size, p.wall):
            raise BuilderError(f"{source['file']} {mismatch}; match the Tube declaration to it")
        self._tube = found
        self.not_checked = ("tube.hole_size",)
        if found["bends"]:
            self.not_checked += ("tube.bend_spacing", "tube.hole_to_bend")

    def _build(self):
        return self._imported

    def _dfm(self) -> list[Finding]:
        out = self._stock_dfm()
        for i, bend in enumerate(self._tube["bends"], 1):
            out.extend(self._bend_tooling_dfm(f"bend {i}", bend["radius"], bend["faces"]))
        length = self._tube.get("cut_length", self._tube.get("centerline_length"))
        if length is not None:
            out.extend(self._length_dfm(length))
        return out

    def summary(self) -> dict[str, Any]:
        row = self.stock["row"]
        return {**tube_description(self._tube), "label": self.label, "stock": row["label"] if row else None,
                "stock_source": row["stock"] if row else None, "tooling": self.tooling,
                "imported": self._imported_info()}

    section = place = straight = bend = centerline = hole = slot = cope = miter = cut = _fixed("tube edit")
    bend_table = write_bend_table = centerline_points = _fixed("tube bend program")


# ------------------------------------------------------------------------- machined

from .machined import MachinedBuilder, Setup  # noqa: E402


class _HoleOp:
    """A hole found in an imported part, shaped like a drill operation for the machined checks."""

    kind = "drill"

    def __init__(self, axis):
        self.setup = type("S", (), {"axis": axis})()


class ImportedMachinedBuilder(ImportedMixin, MachinedBuilder):
    """A machined part from a STEP file: ``PART.imported("block.step", setups=["+Z", "-Z"])``."""

    not_checked = ("machined.depth_ratio", "machined.tap")

    def __init__(self, part, shape, source: dict[str, Any], setups=("+Z", "-Z"), round_corners=None):
        super().__init__(part)
        self.source = source
        from ..geometry import bbox

        box = bbox(shape.wrapped)
        lo, hi = list(box["min"]), list(box["max"])
        declared = self.process.stock
        if declared is not None:
            size = [float(v) for v in declared]
            if not self._fits(box["size"], size):
                raise BuilderError(f"Machined(stock={tuple(declared)}) is smaller than the part "
                                   f"({' x '.join(fmt(v) for v in box['size'])} mm)")
            order = sorted(range(3), key=lambda i: box["size"][i])
            ssize = sorted(size)
            for rank, i in enumerate(order):
                c = (lo[i] + hi[i]) / 2
                lo[i], hi[i] = c - ssize[rank] / 2, c + ssize[rank] / 2
        self.stock_box = (tuple(lo), tuple(hi))
        self._solid = shape
        if isinstance(setups, str):
            setups = [setups]
        if not setups:
            raise BuilderError("imported(): give at least one setup, e.g. setups=[\"+Z\", \"-Z\"]")
        for i, a in enumerate(setups, 1):
            s = Setup(self, "setup", a)
            s.name = SETUP_NAMES.get(s.label, f"setup_{i}")
            if any(x.name == s.name for x in self.setups):
                raise BuilderError(f"imported(): setup {a!r} is given twice")
            self.setups.append(s)
        self._found_holes: list[dict[str, Any]] | None = None
        if round_corners is not None:
            from .import_repairs import fillet_corners

            radius, edges = round_corners
            self._solid = fillet_corners(self.part(), radius, edges)
            self._changed()

    def _remove(self, removal, op) -> None:
        _fixed(op.kind)(self)

    def holes(self) -> list[dict[str, Any]]:
        if self._found_holes is None:
            shape = self.part()
            cyls = [(f, c) for f in geom.faces(shape) if (c := geom.cylinder(f)) and _concave_cylinder(f, c)]
            self._found_holes = _holes(cyls)
        return self._found_holes

    def _hole_ops(self):
        axes = [s.axis for s in self.setups]
        out = []
        for h in self.holes():
            for a in axes:
                if geom.norm(geom.cross(h["axis"], a)) < 1e-6:
                    out.append((_HoleOp(a), h["point"], h["diameter"] / 2))
                    break
        return out

    def summary(self) -> dict[str, Any]:
        out = super().summary()
        out["holes"] = [round(h["diameter"], 4) for h in self.holes()]
        out["imported"] = self._imported_info()
        return out

    def _dfm(self) -> list[Finding]:
        out = super()._dfm()
        drill_max = float(data.load("machining")["drills"]["max"])  # bigger holes are bored or milled
        for h in self.holes():
            d = h["diameter"]
            if d <= drill_max + 1e-6 and not data.is_standard_drill(round(d, 3)):
                out.append(Finding("machined.drill_size", "warning",
                                   f"Ø{fmt(round(d, 3))} hole is not a standard drill size (ream or mill it, or use a "
                                   "standard size)", measured=round(d, 4), faces=h["faces"]))
        return out


for _op in ("stock", "setup"):
    setattr(ImportedMachinedBuilder, _op, _fixed(_op))


# --------------------------------------------------------------------------- turned

from .turned import TurnedBuilder  # noqa: E402


def turning_axis(shape) -> tuple[tuple[float, float, float], tuple[float, float, float]] | None:
    """(point, direction) of the coaxial cylinders with the most area, or None."""
    from ..assembly.frames import canonical

    groups: list[dict[str, Any]] = []
    for f in geom.faces(shape):
        c = geom.cylinder(f)
        if c is None or _uv_sweep(f) < 0.5:
            continue
        for g in groups:
            if _same_axis(g["cyl"], c):
                g["area"] += geom.area(f)
                break
        else:
            groups.append({"cyl": c, "area": geom.area(f)})
    if not groups:
        return None
    best = max(groups, key=lambda g: g["area"])
    _r, p, a = best["cyl"]
    d = tuple(canonical(list(a)))
    return p, geom.unit(d)


def _to_lathe(shape, point, axis):
    """The Location that puts the turning axis on Z with the part's low end at z = 0."""
    from build123d import Location, Plane

    x = geom.unit(geom.cross((0, 0, 1), axis)) if abs(axis[2]) < 0.99 else (1.0, 0.0, 0.0)
    to_axis = Location(Plane(origin=point, x_dir=x, z_dir=axis)).inverse()
    moved = to_axis * shape
    bb = moved.bounding_box()
    return Location((0, 0, -bb.min.Z)) * to_axis


def _about_z(face) -> bool:
    """Whether a face is a surface of revolution about Z (what the lathe turns)."""
    from OCP.BRepAdaptor import BRepAdaptor_Surface
    from OCP.GeomAbs import GeomAbs_Cone, GeomAbs_Cylinder, GeomAbs_Plane, GeomAbs_Sphere, GeomAbs_Torus
    from OCP.TopoDS import TopoDS

    s = BRepAdaptor_Surface(TopoDS.Face(face))
    kind = s.GetType()
    z = (0.0, 0.0, 1.0)
    if kind == GeomAbs_Plane:
        n = geom.vec(s.Plane().Axis().Direction())
        return geom.norm(geom.cross(n, z)) < 1e-6
    if kind in (GeomAbs_Cylinder, GeomAbs_Cone, GeomAbs_Torus):
        prim = {GeomAbs_Cylinder: s.Cylinder, GeomAbs_Cone: s.Cone, GeomAbs_Torus: s.Torus}[kind]()
        ax = prim.Axis()
        return geom.colinear(geom.vec(ax.Location()), geom.vec(ax.Direction()), (0, 0, 0), z, 1e-4)
    if kind == GeomAbs_Sphere:
        c = geom.vec(s.Sphere().Location())
        return math.hypot(c[0], c[1]) < 1e-4
    return False


def lathe_body(shape):
    """The part as the lathe leaves it: the faces that are not turned about Z (cross holes, milled
    flats, slots) removed with OCCT's defeaturing. The shape itself if there are none or it fails."""
    from build123d import Shape
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Defeaturing

    remove = [f for f in geom.faces(shape) if not _about_z(f)]
    if not remove:
        return shape
    d = BRepAlgoAPI_Defeaturing()
    d.SetShape(shape.wrapped)
    for f in remove:
        d.AddFaceToRemove(f)
    d.SetRunParallel(False)
    d.Build()
    if not d.IsDone():
        return shape
    return as_part(Shape.cast(d.Shape()))


def half_section(shape):
    """The (r, z) half-section of a part turned about Z: its lathe body (``lathe_body``) cut by a
    half-plane, where it is fullest."""
    from build123d import Compound, Face, Location, Plane, Sketch, Wire

    shape = lathe_body(shape)
    bb = shape.bounding_box()
    R = max(abs(bb.min.X), abs(bb.max.X), abs(bb.min.Y), abs(bb.max.Y)) + 1
    z0, z1 = bb.min.Z - 1, bb.max.Z + 1
    half = Face(Wire.make_polygon([(0, 0, z0), (R, 0, z0), (R, 0, z1), (0, 0, z1)], close=True))  # y = 0, x >= 0
    best, best_area = None, -1.0
    for deg in range(0, 360, 30):
        rot = Location((0, 0, 0), (0, 0, deg))
        cut = shape & (rot * half)
        faces = cut.faces() if cut is not None else []
        area = sum(f.area for f in faces)
        if area > best_area + 1e-6:
            best, best_area = (rot, faces), area
    if best is None or best_area <= 1e-6:
        raise BuilderError("imported(): the part has no section about its turning axis")
    rot, faces = best
    back = [Plane.XZ.to_local_coords(rot.inverse() * f) for f in faces]
    return Sketch(Compound(back).wrapped)


class ImportedTurnedBuilder(ImportedMixin, TurnedBuilder):
    """A turned part from a STEP file: ``PART.imported("pin.step")``. The part is moved so its turning
    axis is Z, starting at z = 0."""

    not_checked = ("turned.groove_width", "turned.thread")

    def __init__(self, part, shape, source: dict[str, Any]):
        super().__init__(part)
        self.source = source
        found = turning_axis(shape)
        if found is None:
            raise BuilderError(f"imported(): {source['file']} has no round faces, so it has no turning axis; choose "
                               "another process")
        loc = _to_lathe(shape, *found)
        self._imported = as_part(loc * shape)
        self.axis_in_file = {"point": [round(v, 6) for v in found[0]], "direction": [round(v, 6) for v in found[1]]}
        self.section = half_section(self._imported)

    def _build(self):
        return self._imported

    def summary(self) -> dict[str, Any]:
        out = super().summary()
        shape = self.part()
        cyls = [(f, c) for f in geom.faces(shape) if (c := geom.cylinder(f))
                and abs(c[2][2]) > 1 - 1e-6 and math.hypot(*c[1][:2]) < 1e-5
                and _concave_cylinder(f, c)]
        out["bores"] = sorted({round(h["diameter"], 4) for h in _holes(cyls)})
        out["imported"] = {**self._imported_info(), "axis_in_file": self.axis_in_file}
        try:
            from build123d import Axis, Location, Plane, revolve

            revolved = revolve((Location(Plane.XZ) * self.section).faces(), axis=Axis.Z)
            out["imported"]["revolved_fraction"] = round(self.part().volume / revolved.volume, 4)
        except Exception:  # noqa: BLE001 - a note only
            pass
        return out


for _op in ("profile", "steps", "groove", "bore", "internal_groove", "chamfer_end", "thread", "cross_hole", "flat"):
    setattr(ImportedTurnedBuilder, _op, _fixed(_op))


# -------------------------------------------------------------------------- printed

from .printed import PrintedBuilder  # noqa: E402


class ImportedPrintedBuilder(ImportedMixin, PrintedBuilder):
    """A printed part from a STEP file: ``PART.imported("knob.step").orient("+Z")``."""

    def __init__(self, part, shape, source: dict[str, Any]):
        super().__init__(part)
        self.source = source
        self._solid = shape

    def summary(self) -> dict[str, Any]:
        return {**super().summary(), "imported": self._imported_info()}


ImportedPrintedBuilder.solid = _fixed("solid")


# ----------------------------------------------------------------------------- cast

from .cast import CastBuilder  # noqa: E402


class ImportedCastBuilder(ImportedMixin, CastBuilder):
    """A cast part from a STEP file: ``PART.imported("housing.step")``, at its finished size."""

    def __init__(self, part, shape, source: dict[str, Any]):
        super().__init__(part)
        self.source = source
        self._solid = shape

    def summary(self) -> dict[str, Any]:
        return {**super().summary(), "imported": self._imported_info()}


ImportedCastBuilder.solid = _fixed("solid")

IMPORT_BUILDERS = {cls.process_cls.kind: cls for cls in (
    ImportedSheetMetalBuilder, ImportedTubeBuilder, ImportedMachinedBuilder,
    ImportedTurnedBuilder, ImportedPrintedBuilder, ImportedCastBuilder,
)}


# --------------------------------------------------------------------------- inspect


def inspect(path: str | Path, source_pose: bool = False) -> dict[str, Any]:
    """Kernel op for importing a single solid as a made part."""
    shape, source = read_solid(path)
    return {"file": source, **_describe_solid(shape, source_pose=source_pose)}


def inspect_parts(path: str | Path, split_dir: str | None = None) -> dict[str, Any]:
    """Inventory the solids and optionally export them as separate one-solid STEP files."""
    from ..geometry import write_step

    solids, source = _read_solids(Path(path))
    if not solids.Extent():
        raise BuilderError(f"{source['file']} has no solids; surface models cannot be imported as made parts")
    parts = []
    for index in range(1, solids.Extent() + 1):
        shape = _solid_at(solids, index)
        parts.append({"solid": index, **_describe_solid(shape, details=True)})
        if split_dir is not None and solids.Extent() > 1:
            write_step(shape.wrapped, Path(split_dir) / f"solid_{index}.step")
    return {"file": source, "parts": parts}


def _describe_solid(shape, details: bool = False, source_pose: bool = False) -> dict[str, Any]:
    from collections import Counter

    from OCP.BRepAdaptor import BRepAdaptor_Surface
    from OCP.TopoDS import TopoDS

    from ..assembly.pose import describe
    from ..geometry import metrics

    out: dict[str, Any] = {"metrics": metrics(shape.wrapped)}
    if details:
        out["surfaces"] = dict(Counter(BRepAdaptor_Surface(TopoDS.Face(face)).GetType().name.removeprefix("GeomAbs_")
                                       for face in geom.faces(shape)))
    try:
        out["tube"] = tube_description(tube_features(shape))
    except TubeRecognitionError as exc:
        out["tube_rejection"] = str(exc)
    f = sheet_features(shape)
    if f["thickness"]:
        out["sheet"] = {"thickness": f["thickness"], "uniform": not f["odd"], "bends": len(f["bends"]),
                        "holes": len(f["holes"]), "flat_size": list(f["flat_size"]) if f["flat_size"] else None}
    found = turning_axis(shape)
    if found is not None:
        loc = _to_lathe(shape, *found)
        moved = loc * shape
        bb = moved.bounding_box()
        r = max(abs(bb.min.X), abs(bb.max.X), abs(bb.min.Y), abs(bb.max.Y))
        out["turned"] = {"max_diameter": round(2 * r, 4), "length": round(bb.size.Z, 4)}
        if source_pose:
            out["turned"]["source_placement"] = describe(loc.inverse().wrapped.Transformation())
        if details:
            turned_area = sum(geom.area(face) for face in geom.faces(moved) if _about_z(face))
            out["turned"]["coaxial_area_fraction"] = round(turned_area / moved.area, 4)
    return out

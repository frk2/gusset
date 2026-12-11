"""DFM data: materials, stock (sheet gauges and tubes), tool sets, threads, bar stock, printers.

The limits that the DFM rules check live in TOML files in ``gusset/data``, not in code.
Stock comes from the makers' stock files (``stock_<maker>.toml``, downloaded on the user's machine
from each maker's public source by ``gusset.makers.stock``) and from the open project's own ``materials.toml``, where a user defines any
material, sheet thickness or tube profile. This module only reads them (no build123d), so
the UI and the agent prompt can use it too.
"""

from __future__ import annotations

import functools
import math
import re
import tomllib
from contextlib import contextmanager
from contextvars import ContextVar
from importlib import resources
from pathlib import Path
from typing import Any

from ..provenance import ProvenanceError

FILES = ("materials", "sheet_metal", "tube", "pem", "machining", "threads", "turning", "printing", "casting",
         "mechanics", "bridge", "appearance", "makers", "machines", "welds", "rebuild", "annotations", "fits")
# No maker's stock ships with Gusset: every stock file (makers.toml's ``stock``) is downloaded on the user's
# machine into ``maker_data_dir()`` by its maker's downloader (gusset.makers.stock), except a maker Gusset
# curates (its numeric limits are Gusset's own facts, packaged under another name: docs/licenses.md).
CURATED_STOCK = {"stock_jlccnc": "jlccnc"}
MAKER_DATA_ENV = "GUSSET_MAKER_DATA"
PROJECT_FILE = "materials.toml"
PROCESS_KINDS = ("sheet_metal", "tube", "machined", "turned", "printed", "cast")
TUBE_SHAPES = ("round", "square", "rectangular", "custom")


class MaterialError(ProvenanceError):
    """A project's materials.toml is invalid."""


@functools.cache
def _packaged_stock_table() -> dict[str, str]:
    return {t["stock"]: mid for mid, t in _load_packaged("makers")["maker"].items() if t.get("stock")}


def _stock_table() -> dict[str, str]:
    """Stock file -> its maker, in makers.toml order, then the makers the user added (each with stock rows has a
    virtual ``stock_<id>`` built from its table in ``added.toml``)."""
    out = dict(_packaged_stock_table())
    for mid, t in added_makers().items():
        if t.get("material") and f"stock_{mid}" not in out:
            out[f"stock_{mid}"] = mid
    return out


def stock_files() -> tuple[str, ...]:
    """Every maker's stock file (``stock_<maker>``)."""
    return tuple(_stock_table())


def stock_maker(name: str) -> str | None:
    return _stock_table().get(name)


def runtime_stock() -> tuple[str, ...]:
    """The stock files downloaded into ``maker_data_dir()``: all of them but the curated ones and the makers
    the user added."""
    packaged = _packaged_stock_table()
    return tuple(n for n in packaged if n not in CURATED_STOCK)


def maker_data_dir() -> Path:
    """Where maker data downloaded on this machine lives (``GUSSET_MAKER_DATA`` overrides):
    ``<Gusset's config folder>/makers``."""
    import os

    if os.environ.get(MAKER_DATA_ENV):
        return Path(os.environ[MAKER_DATA_ENV]).expanduser()
    from ..vendors.settings import config_dir

    return config_dir() / "makers"


def _runtime_key(name: str) -> tuple[str, int]:
    path = maker_data_dir() / f"{name}.toml"
    try:
        return (str(path), path.stat().st_mtime_ns)
    except OSError:
        return (str(path), 0)


@functools.lru_cache(maxsize=16)
def _load_runtime(key: tuple[str, int]) -> dict[str, Any]:
    if key[1] == 0:
        return {"material": {}, "source": {"missing": True}}
    try:
        return tomllib.loads(Path(key[0]).read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:  # edited by hand: as if not downloaded
        return {"material": {}, "source": {"missing": True, "broken": str(exc)}}


# ------------------------------------------------------------- added makers
# Makers the user added (the agent researched them and the user approved the task): one TOML file in the maker
# data folder, ``added.toml``, with the schema of makers.toml plus each maker's stock rows (``[maker.<id>.material.
# "<Gusset material>"]`` with ``sheet`` and ``tube`` rows) and its ``[maker.<id>.limits]`` (a stock file's
# ``[limits]``). ``gusset.makers.added`` validates and writes it; this module only reads it.
ADDED_FILE = "added.toml"


def added_path() -> Path:
    return maker_data_dir() / ADDED_FILE


def added_key() -> tuple[str, int]:
    path = added_path()
    try:
        return (str(path), path.stat().st_mtime_ns)
    except OSError:
        return (str(path), 0)


@functools.lru_cache(maxsize=4)
def _load_added(key: tuple[str, int]) -> dict[str, dict[str, Any]]:
    if key[1] == 0:
        return {}
    try:
        doc = tomllib.loads(Path(key[0]).read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError):  # edited by hand and broken: none added
        return {}
    makers = doc.get("maker", {})
    return {mid: t for mid, t in makers.items() if isinstance(t, dict)} if isinstance(makers, dict) else {}


def added_makers() -> dict[str, dict[str, Any]]:
    """The makers the user added: id -> its table (``added.toml``), ``{}`` when there are none."""
    return _load_added(added_key())


def is_added(maker: str | None) -> bool:
    return bool(maker) and maker in added_makers() and maker not in _load_packaged("makers")["maker"]


def _added_stock(maker: str) -> dict[str, Any]:
    """An added maker's stock rows as a stock file (``[source]``, ``[limits]``, one material per Gusset material
    its rows ``link`` to)."""
    t = added_makers().get(maker, {})
    name = t.get("name", maker)
    sources = list(t.get("sources", []))
    mats = {}
    for mat, info in (t.get("material") or {}).items():
        mats[f"{name} {mat}"] = {"link": mat, **{k: list(info.get(k, [])) for k in ("sheet", "tube") if info.get(k)}}
    return {"source": {"vendor": name, "maker": maker, "url": sources[0] if sources else t.get("homepage", ""),
                       "added": t.get("added")},
            "limits": dict(t.get("limits", {})), "material": mats}


@functools.cache
def _load_packaged(name: str) -> dict[str, Any]:
    text = resources.files("gusset.data").joinpath(f"{name}.toml").read_text(encoding="utf-8")
    return tomllib.loads(text)


def load(name: str) -> dict[str, Any]:
    """The parsed ``gusset/data/<name>.toml``; a maker's stock file comes from ``maker_data_dir()`` (empty, with
    ``[source] missing = true``, until it is downloaded)."""
    if name in CURATED_STOCK:
        return _load_packaged(CURATED_STOCK[name])
    maker = _stock_table().get(name)
    if maker is not None and name not in _packaged_stock_table():
        return _added_stock(maker)
    if name in stock_files():
        return _load_runtime(_runtime_key(name))
    if name not in FILES:
        raise KeyError(f"unknown data file {name!r}")
    return _load_packaged(name)


def clear_caches() -> None:
    """Forget cached data (after maker data was downloaded, or a shop changed)."""
    _load_runtime.cache_clear()
    _load_added.cache_clear()
    _packaged_stock_table.cache_clear()
    _materials.cache_clear()


def _norm(name: str) -> str:
    return re.sub(r"[\s_\-]+", "", str(name).strip().lower())


# ------------------------------------------------------------- project materials

_project_root: Path | None = None
_lookup_root: ContextVar[Path | None] = ContextVar("material_lookup_root", default=None)


def set_project(root: str | Path | None) -> None:
    """Use ``<root>/materials.toml`` (if any) on top of Gusset's data. The kernel calls this
    before it runs a project's parts; ``None`` goes back to Gusset's data alone."""
    global _project_root
    _project_root = Path(root).resolve() if root is not None else None


def project_root() -> Path | None:
    return _lookup_root.get() or _project_root


@contextmanager
def material_project(root: Path):
    """Read a staged project's material data without changing the UI's active project."""
    token = _lookup_root.set(root)
    try:
        yield
    finally:
        _lookup_root.reset(token)


def _project_key() -> tuple[str, int] | None:
    root = project_root()
    if root is None:
        return None
    path = root / PROJECT_FILE
    try:
        return (str(path), path.stat().st_mtime_ns)
    except OSError:
        return None


def _number(where: str, v: Any, *, positive: bool = True) -> float:
    if not isinstance(v, (int, float)) or isinstance(v, bool) or (positive and v <= 0):
        raise MaterialError(f"{where} must be a positive number, got {v!r}")
    return float(v)


_SHEET_KEYS = {"t", "label", "tol", "bend", "radius", "k", "flange", "flange_obtuse", "tap", "countersink",
               "min_hole", "min_hole_rec", "max", "maker", "hole_to_bend", "hole_to_edge", "max_angle",
               "max_bend_length"}
_TUBE_KEYS = {"shape", "size", "wall", "label", "corner_radius", "max_length", "seam", "bends", "maker"}
_MATERIAL_KEYS = {"family", "aliases", "processes", "sheet", "tube", "bars", "stock"}


def validate_materials(doc: dict[str, Any], where: str = PROJECT_FILE) -> dict[str, dict[str, Any]]:
    """Check a project's materials.toml (parsed) and return its ``[material.*]`` tables.
    Anything invalid is a ``MaterialError``, never ignored."""
    extra = set(doc) - {"material"}
    if extra:
        raise MaterialError(f"{where}: unknown table(s) {', '.join(sorted(extra))}; use [material.\"<name>\"]")
    mats = doc.get("material", {})
    if not isinstance(mats, dict):
        raise MaterialError(f"{where}: [material] must be a table of materials")
    for name, info in mats.items():
        w = f"{where}: material {name!r}"
        if not isinstance(info, dict):
            raise MaterialError(f"{w} must be a table")
        bad = set(info) - _MATERIAL_KEYS
        if bad:
            raise MaterialError(f"{w}: unknown key(s) {', '.join(sorted(bad))}")
        for key in ("family",):
            if key in info and not (isinstance(info[key], str) and info[key].strip()):
                raise MaterialError(f"{w}: {key} must be a non-empty string")
        for key in ("aliases", "stock"):
            if key in info and not (isinstance(info[key], list) and all(isinstance(a, str) for a in info[key])):
                raise MaterialError(f"{w}: {key} must be a list of strings")
        procs = info.get("processes", [])
        if not isinstance(procs, list) or any(p not in PROCESS_KINDS for p in procs):
            raise MaterialError(f"{w}: processes must be a list of {', '.join(PROCESS_KINDS)}")
        for i, row in enumerate(info.get("sheet", [])):
            rw = f"{w} sheet[{i}]"
            if not isinstance(row, dict) or "t" not in row:
                raise MaterialError(f"{rw} needs t (thickness, mm)")
            bad = set(row) - _SHEET_KEYS
            if bad:
                raise MaterialError(f"{rw}: unknown key(s) {', '.join(sorted(bad))}")
            if "maker" in row and not (isinstance(row["maker"], str) and row["maker"].strip()):
                raise MaterialError(f"{rw}.maker must be a maker id (oshcut, rmfg, ...)")
            for key in ("t", "radius", "flange", "flange_obtuse", "min_hole", "min_hole_rec", "hole_to_bend",
                        "hole_to_edge", "max_angle", "max_bend_length"):
                if key in row:
                    _number(f"{rw}.{key}", row[key])
            if "k" in row and not (0 < _number(f"{rw}.k", row["k"]) < 1):
                raise MaterialError(f"{rw}.k must be in (0, 1)")
        for i, row in enumerate(info.get("tube", [])):
            rw = f"{w} tube[{i}]"
            if not isinstance(row, dict):
                raise MaterialError(f"{rw} must be a table")
            bad = set(row) - _TUBE_KEYS
            if bad:
                raise MaterialError(f"{rw}: unknown key(s) {', '.join(sorted(bad))}")
            if "maker" in row and not (isinstance(row["maker"], str) and row["maker"].strip()):
                raise MaterialError(f"{rw}.maker must be a maker id (oshcut, rmfg, ...)")
            if row.get("shape") not in TUBE_SHAPES[:3]:
                raise MaterialError(f"{rw}.shape must be round, square or rectangular")
            size = row.get("size")
            size = [size] if isinstance(size, (int, float)) and not isinstance(size, bool) else size
            if not isinstance(size, list) or len(size) != (1 if row["shape"] == "round" else 2):
                raise MaterialError(f"{rw}.size must be [od] for round tube or [x, y] otherwise")
            for v in size:
                _number(f"{rw}.size", v)
            row["size"] = [float(v) for v in size]
            _number(f"{rw}.wall", row.get("wall"))
            for key in ("corner_radius", "max_length"):
                if key in row:
                    _number(f"{rw}.{key}", row[key])
            for j, b in enumerate(row.get("bends", [])):
                if not isinstance(b, dict) or set(b) - {"radius", "min_straight"}:
                    raise MaterialError(f"{rw}.bends[{j}] must be {{ radius = <clr>, min_straight = <mm> }}")
                _number(f"{rw}.bends[{j}].radius", b.get("radius"))
                _number(f"{rw}.bends[{j}].min_straight", b.get("min_straight"))
        for v in info.get("bars", []):
            _number(f"{w} bars", v)
    return mats


def _toml_value(v: Any) -> str:
    import json

    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return repr(float(v)) if not float(v).is_integer() else f"{float(v):.1f}"
    if isinstance(v, str):
        return json.dumps(v, ensure_ascii=False)
    if isinstance(v, dict):
        return "{ " + ", ".join(f"{k} = {_toml_value(x)}" for k, x in v.items() if x is not None) + " }"
    if isinstance(v, (list, tuple)):
        return "[" + ", ".join(_toml_value(x) for x in v) + "]"
    raise MaterialError(f"cannot write {v!r} to {PROJECT_FILE}")


def dump_materials(mats: dict[str, dict[str, Any]]) -> str:
    """A project materials.toml for ``mats`` (canonical name -> table)."""
    import json

    lines = ["# Project materials and stock: Gusset reads this on top of its own data and the OSH Cut",
             "# stock catalog. Lengths are mm. See docs/design.md (Materials and stock).", ""]
    for name, info in mats.items():
        lines.append(f"[material.{json.dumps(name, ensure_ascii=False)}]")
        for key in ("family", "aliases", "processes", "stock", "bars"):
            if info.get(key) not in (None, []):
                lines.append(f"{key} = {_toml_value(info[key])}")
        for key in ("sheet", "tube"):
            if info.get(key):
                lines.append(f"{key} = [")
                lines += [f"  {_toml_value(r)}," for r in info[key]]
                lines.append("]")
        lines.append("")
    return "\n".join(lines)


@functools.lru_cache(maxsize=8)
def _project_materials(key: tuple[str, int] | None) -> dict[str, dict[str, Any]]:
    if key is None:
        return {}
    path = Path(key[0])
    try:
        doc = tomllib.loads(path.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as e:
        raise MaterialError(f"{PROJECT_FILE}: {e}") from e
    return validate_materials(doc)


def project_materials() -> dict[str, dict[str, Any]]:
    """The open project's ``[material.*]`` tables (validated), or ``{}``."""
    return _project_materials(_project_key())


# ------------------------------------------------------------------ materials


def _rows(info: dict[str, Any], key: str, source: str, maker: str | None = None) -> list[dict[str, Any]]:
    return [{**r, "stock": source, "maker": r.get("maker", maker)} for r in info.get(key, [])]


def _runtime_keys() -> tuple[tuple[str, int], ...]:
    return tuple(_runtime_key(n) for n in runtime_stock()) + (added_key(),)


def stock_stamp() -> tuple[tuple[str, int], ...]:
    """Which downloaded stock is here now (each file's path and modification time): a build that started
    with another stamp used older stock."""
    return _runtime_keys()


@functools.lru_cache(maxsize=8)
def _materials(key: tuple[str, int] | None,
               runtime: tuple[tuple[str, int], ...] = ()) -> tuple[dict[str, dict[str, Any]], dict[str, str]]:
    """All materials (canonical name -> merged info) and the name/alias index."""
    mats: dict[str, dict[str, Any]] = {}
    names: dict[str, str] = {}  # normalized name -> canonical (names win over aliases)
    aliases: dict[str, str] = {}

    def new(name: str, info: dict[str, Any], vendor: str | None = None) -> dict[str, Any]:
        m = {"name": name, "family": info.get("family"), "aliases": list(info.get("aliases", [])),
             "processes": list(info.get("processes", [])), "sheet": [], "tube": [], "bars": [],
             "stock": list(info.get("stock", [])), "vendor": vendor, "code": info.get("code")}
        mats[name] = m
        names.setdefault(_norm(name), name)
        return m

    for name, info in load("materials")["material"].items():
        new(name, info)
    linked: dict[str, list[str]] = {}
    for name, m in mats.items():
        for vendor_name in m["stock"]:
            linked.setdefault(vendor_name, []).append(name)

    alloy_count: dict[str, int] = {}
    for stock_file in stock_files():
        for info in load(stock_file)["material"].values():
            if info.get("link"):  # linked rows join a Gusset material; their alloy names nothing new
                continue
            a = _norm(info.get("alloy", ""))
            alloy_count[a] = alloy_count.get(a, 0) + 1
    for stock_file in stock_files():
        doc = load(stock_file)
        vendor = doc.get("source", {}).get("vendor", stock_file)
        maker = stock_maker(stock_file)
        for name, info in doc["material"].items():
            procs = [p for p, k in (("sheet_metal", "sheet"), ("tube", "tube")) if info.get(k)]
            m = mats.get(name) or new(name, {**info, "processes": procs}, vendor)
            if info.get("link") in mats:
                m["linked"] = info["link"]  # its rows belong to a Gusset material; listed under that one
            m.setdefault("makers", [])
            if maker and maker not in m["makers"]:
                m["makers"].append(maker)
            for k in ("sheet", "tube"):
                m[k] += _rows(info, k, name, maker)
            targets = list(linked.get(name, []))
            if info.get("link") and info["link"] in mats and info["link"] not in targets:
                targets.append(info["link"])
            for target in targets:
                t = mats[target]
                for k in ("sheet", "tube"):
                    t[k] += _rows(info, k, name, maker)
                t.setdefault("makers", [])
                if maker and maker not in t["makers"]:
                    t["makers"].append(maker)
                for p in procs:
                    if p not in t["processes"]:
                        t["processes"].append(p)
                t["vendor"] = t["vendor"] or vendor
            if info.get("code"):
                aliases.setdefault(_norm(info["code"]), name)
            if info.get("alloy") and not info.get("link") and alloy_count.get(_norm(info["alloy"])) == 1:
                aliases.setdefault(_norm(info["alloy"]), name)

    for name, m in list(mats.items()):
        for a in m["aliases"]:
            aliases.setdefault(_norm(a), name)

    if key is not None:
        for name, info in _project_materials(key).items():
            target = names.get(_norm(name)) or aliases.get(_norm(name))
            m = mats[target] if target else new(name, info)
            if target:
                if info.get("family"):
                    m["family"] = info["family"]
                m["processes"] += [p for p in info.get("processes", []) if p not in m["processes"]]
            m["project"] = True
            for k in ("sheet", "tube"):
                m[k] = _rows(info, k, "project") + m[k]
            m["bars"] = [float(v) for v in info.get("bars", [])] + m["bars"]
            for k in ("sheet", "tube"):
                if m[k] and {"sheet": "sheet_metal", "tube": "tube"}[k] not in m["processes"]:
                    m["processes"].append({"sheet": "sheet_metal", "tube": "tube"}[k])
            for a in info.get("aliases", []):
                names[_norm(a)] = m["name"]
            names[_norm(name)] = m["name"]
    index = {**aliases, **names}
    return mats, index


def materials() -> dict[str, dict[str, Any]]:
    """Every known material: canonical name -> info (family, processes, aliases, sheet and tube
    stock rows, bar sizes)."""
    return _materials(_project_key(), _runtime_keys())[0]


def material(name: str) -> tuple[str | None, dict[str, Any]]:
    """``(canonical name, info)`` of a material, or ``(None, {})`` when no data lists it."""
    mats, index = _materials(_project_key(), _runtime_keys())
    canonical = index.get(_norm(name))
    if canonical is None:
        return None, {}
    return canonical, mats[canonical]


def family(name: str) -> str | None:
    return material(name)[1].get("family")


def known_materials(process: str | None = None, *, vendor: bool = True) -> list[str]:
    """Canonical names of the materials for ``process``. ``vendor=False`` leaves out the
    vendor-named stock materials that are not linked to a Gusset material."""
    mats = materials()
    return [k for k, v in mats.items()
            if (process is None or process in v["processes"]) and not v.get("linked")
            and (vendor or not v["vendor"] or v["name"] in load("materials")["material"] or v.get("project"))]


def find_materials(query: str = "", process: str | None = None) -> list[dict[str, Any]]:
    """Materials whose name, alias, code or family contains ``query`` (all when empty)."""
    q = _norm(query)
    out = []
    for name, m in materials().items():
        if process and process not in m["processes"]:
            continue
        if m.get("linked") and not (q and _norm(name) == q):
            continue
        hay = [name, m.get("family") or "", m.get("code") or "", *m["aliases"]]
        if q and not any(q in _norm(h) for h in hay):
            continue
        out.append(m)
    return out


# ---------------------------------------------------------------- sheet metal


def _sheet_factors(canonical: str | None, fam: str | None) -> dict[str, Any]:
    data = load("sheet_metal")
    out: dict[str, Any] = dict(data["defaults"])
    out.update(data.get("family", {}).get(fam or "", {}))
    out.update(data.get("material", {}).get(canonical or "", {}))
    return out


def _gauge_match(rows: list[dict[str, Any]], t: float, default_tol: float) -> dict[str, Any] | None:
    best = None
    for r in rows:
        plus, minus = (r["tol"] if r.get("tol") else (default_tol, default_tol))
        d = t - r["t"]
        if -minus - 1e-9 <= d <= plus + 1e-9 and (best is None or abs(d) < abs(t - best["t"])):
            best = r
    return best


def _for_maker(rows: list[dict[str, Any]], maker: str | None) -> list[dict[str, Any]]:
    """The stock rows a maker has: its own and the project's rows that name no maker (or it). Without
    a maker (a builder made from a bare process) OSH Cut's stock applies, as before makers existed."""
    return [r for r in rows if r.get("maker") in (maker or "oshcut", None)]


def sheet_limits(material_name: str, thickness: float, maker: str | None = None) -> dict[str, Any]:
    """Limits for one sheet material and thickness, at ``maker`` (``None``: every stock file).

    Returns the factors (``[defaults]``, then the family's, then the material's) plus
    ``gauge`` (the matching stock row of the maker, or None), ``gauges`` (the maker's stock
    thicknesses of the material), ``bendable``, ``k_factor``, ``min_radius``, ``min_flange``,
    ``min_flange_obtuse``, ``min_hole``, ``min_hole_rec``, ``hole_to_bend`` and ``hole_to_edge``
    (mm), ``max_angle``, ``max_bend_length`` and ``max_blank`` for this thickness (None: no limit
    known), and ``maker``.
    """
    canonical, info = material(material_name)
    out = _sheet_factors(canonical, info.get("family"))
    rows = sorted(_for_maker(info.get("sheet", []), maker), key=lambda r: r["t"])
    t = float(thickness)
    row = _gauge_match(rows, t, out["gauge_tolerance"])
    out["gauges"] = sorted({r["t"] for r in rows})
    out["gauge_rows"] = rows
    out["gauge"] = row
    out["material"] = canonical
    out["maker"] = maker
    row = row or {}
    out["bendable"] = bool(row.get("bend", True))
    if row.get("k"):
        out["k_factor"] = float(row["k"])
    out["min_radius"] = float(row["radius"]) if row.get("radius") else round(out["min_bend_radius_factor"] * t, 3)
    out["min_flange"] = (float(row["flange"]) if row.get("flange")
                         else round(out["min_flange_factor"] * t + out["min_radius"], 3))
    out["min_flange_obtuse"] = (float(row["flange_obtuse"]) if row.get("flange_obtuse")
                                else round(out["min_flange"] * out["obtuse_flange_factor"], 3))
    if row.get("min_hole"):
        out["min_hole"] = float(row["min_hole"])
        out["min_hole_rec"] = float(row.get("min_hole_rec") or row["min_hole"])
    else:
        out["min_hole"] = out["min_hole_rec"] = round(out["min_hole_factor"] * t, 3)
    out["hole_to_bend"] = (float(row["hole_to_bend"]) if row.get("hole_to_bend")
                           else round(out["hole_to_bend_factor"] * t, 4))
    out["hole_to_bend_from_data"] = bool(row.get("hole_to_bend"))
    out["hole_to_edge"] = (float(row["hole_to_edge"]) if row.get("hole_to_edge")
                           else round(out["hole_to_edge_factor"] * t, 4))
    limits = maker_stock_limits(maker)
    out["max_angle"] = float(row["max_angle"]) if row.get("max_angle") else None
    if out["max_angle"] is None and limits.get("max_angle_thin"):
        thick = t >= float(limits.get("thick_from", 1e9)) - 1e-9
        out["max_angle"] = float(limits["max_angle_thick" if thick else "max_angle_thin"])
    out["max_bend_length"] = (float(row["max_bend_length"]) if row.get("max_bend_length")
                              else (float(limits["max_bend_length"]) if limits.get("max_bend_length") else None))
    blank = row.get("max") or limits.get("max_blank")
    out["max_blank"] = tuple(float(v) for v in blank) if blank else None
    return out


# ---------------------------------------------------------------------- makers


def maker_table(maker: str | None) -> dict[str, Any]:
    """A built-in maker's table in makers.toml, or an added maker's (``origin = "added"``, ``stock`` naming its
    virtual stock file when it has stock rows); ``{}`` for an unknown id or ``None``."""
    if not maker:
        return {}
    builtin = load("makers")["maker"]
    if maker in builtin:
        return dict(builtin[maker])
    t = added_makers().get(maker)
    if t is None:
        return {}
    out = {k: v for k, v in t.items() if k not in ("material", "limits")}
    out["origin"] = "added"
    if t.get("material"):
        out["stock"] = f"stock_{maker}"
    return out


def maker_stock_limits(maker: str | None) -> dict[str, Any]:
    """The ``[limits]`` table of a maker's stock file (blank size, bend angle and length, ...)."""
    stock = maker_table(maker).get("stock")
    if not stock or stock not in stock_files():
        return {}
    return dict(load(stock).get("limits", {}))


def maker_stock_source(maker: str | None) -> dict[str, Any]:
    """The ``[source]`` table of a maker's stock file (``missing = true`` before its first download)."""
    stock = maker_table(maker).get("stock")
    if not stock or stock not in stock_files():
        return {}
    return dict(load(stock).get("source", {}))


def stock_source(name: str = "stock_oshcut") -> tuple[str, Path | None]:
    """Where a stock file comes from here: ``("downloaded", path)``, ``("missing", None)`` (not downloaded
    yet) or ``("curated", None)`` (Gusset's own curated facts, shipped with Gusset)."""
    if name in CURATED_STOCK:
        return "curated", None
    if name in _stock_table() and name not in _packaged_stock_table():
        return "added", added_path()
    path = maker_data_dir() / f"{name}.toml"
    return ("downloaded", path) if path.is_file() else ("missing", None)


def stock_status(name: str = "stock_oshcut") -> dict[str, Any]:
    """``{"state": downloaded | curated | missing, "path", "fetched", "materials"}``."""
    kind, path = stock_source(name)
    doc = load(name)
    return {"state": kind, "path": str(path) if path else None, "fetched": doc.get("source", {}).get("fetched"),
            "materials": len(doc.get("material", {}))}


def machine_templates() -> dict[str, dict[str, Any]]:
    """Machine templates for Homegrown shops (machines.toml)."""
    return {k: dict(v) for k, v in load("machines")["machine"].items()}


# ----------------------------------------------------------------------- tube


def tube_limits() -> dict[str, Any]:
    return dict(load("tube")["limits"])


def _size_list(shape: str, size: Any) -> list[float]:
    if isinstance(size, (int, float)):
        return [float(size)] if shape == "round" else [float(size), float(size)]
    vals = [float(v) for v in size]
    if shape == "square" and len(vals) == 1:
        vals = vals * 2
    return vals


def tube_label(shape: str, size: Any, wall: float) -> str:
    vals = _size_list(shape, size)
    if shape == "round":
        return f"Ø{vals[0]:g} x {wall:g} wall"
    return f"{vals[0]:g} x {vals[1]:g} x {wall:g} wall"


def tube_stock(material_name: str, shape: str, size: Any, wall: float, maker: str | None = None) -> dict[str, Any]:
    """The stock tube matching a profile at ``maker`` (``None``: every stock file): ``{"row": <stock
    row or None>, "rows": [...same shape...], "all": [...every profile of the material...],
    "material": canonical}``. Square tubes compare as rectangles either way round."""
    canonical, info = material(material_name)
    tol = tube_limits()["size_tolerance"]
    want = sorted(_size_list(shape, size)) if shape != "custom" else []
    every = _for_maker(info.get("tube", []), maker)
    rows = [r for r in every if r["shape"] == shape]
    row = None
    for r in rows:
        got = sorted(_size_list(r["shape"], r["size"]))
        if len(got) == len(want) and all(abs(a - b) <= tol for a, b in zip(got, want, strict=True)) \
                and abs(r["wall"] - wall) <= tol:
            row = r
            break
    return {"row": row, "rows": rows, "all": every, "material": canonical}


def pem(part_number: str) -> tuple[str, dict[str, Any]] | None:
    """The PEM row whose key is the longest prefix of ``part_number``."""
    table = load("pem")
    pn = part_number.strip().upper()
    best = None
    for key in table:
        if pn == key or pn.startswith(key + "-") or pn.startswith(key):
            if best is None or len(key) > len(best):
                best = key
    return (best, dict(table[best])) if best else None


def pem_nut(thread: str, sheet: float) -> tuple[str, dict[str, Any]] | None:
    """The CLS nut for ``thread`` ("M4") that suits a sheet of ``sheet`` mm: the longest-shank
    one whose minimum sheet thickness the sheet meets."""
    table = load("pem")
    fits = [(k, dict(v)) for k, v in table.items()
            if v.get("kind") == "nut" and v.get("thread") == thread and float(v["min_sheet"]) <= sheet + 1e-9]
    return max(fits, key=lambda kv: kv[1]["min_sheet"]) if fits else None


# ------------------------------------------------------------------- mechanics


def mechanics(material_name: str | None, process: str | None = None, infill: float | None = None) -> dict[str, Any]:
    """Density (g/cm3), Young's modulus E (GPa) and Poisson's ratio of a material, from
    mechanics.toml: by canonical name, else family, else the default. A printed part's
    density and E are scaled by its infill (``[printed] shell``); ``factor`` says by how much."""
    table = load("mechanics")
    out = dict(table["default"])
    source = "default"
    canonical, info = material(material_name) if material_name else (None, {})
    fam = info.get("family")
    if fam and fam in table.get("family", {}):
        out.update(table["family"][fam])
        source = f"family {fam}"
    for name in (canonical, material_name):
        if name and name in table.get("material", {}):
            out.update(table["material"][name])
            source = f"material {name}"
            break
    if source != "default":
        out.pop("note", None)
    factor = 1.0
    if process == "printed":
        shell = float(table["printed"]["shell"])
        fill = 1.0 if infill is None else max(0.0, min(1.0, float(infill)))
        factor = shell + (1 - shell) * fill
    return {"density": float(out["density"]) * factor, "E": float(out["E"]) * factor, "nu": float(out["nu"]),
            "factor": round(factor, 4), "source": source, "material": canonical or material_name,
            **({"note": out["note"]} if out.get("note") else {})}


def bought_density() -> float:
    return float(load("mechanics")["bought"]["density"])


def bridge_data() -> dict[str, Any]:
    return load("bridge")


# ------------------------------------------------------------------- machining


def machining_limits(material_name: str) -> dict[str, Any]:
    data = load("machining")
    out = dict(data["defaults"])
    fam = family(material_name)
    out.update(data.get("family", {}).get(fam or "", {}))
    out["family"] = fam
    return out


def endmills(min_diameter: float = 0.0) -> list[float]:
    return [d for d in load("machining")["endmills"]["diameters"] if d >= min_diameter - 1e-9]


def is_standard_drill(diameter: float) -> bool:
    d = load("machining")["drills"]
    if diameter < d["min"] - 1e-9 or diameter > d["max"] + 1e-9:
        return False
    step = d["fine_step"] if diameter <= d["fine_max"] + 1e-9 else d["coarse_step"]
    return abs(diameter / step - round(diameter / step)) < 1e-6


def tapping() -> dict[str, Any]:
    return dict(load("machining")["tapping"])


def thread(spec: str) -> dict[str, Any] | None:
    """ISO metric thread data for ``"M5"`` or ``"M8x1"`` (case-insensitive)."""
    table = load("threads")
    key = spec.strip().upper().replace("X", "x")
    for name, row in table.items():
        if name.upper() == key.upper():
            return {"name": name, **row}
    return None


# --------------------------------------------------------------------- turning


def turning() -> dict[str, Any]:
    data = load("turning")
    return {**data["limits"], "bars": list(data["bar"]["diameters"])}


def bar_sizes(material_name: str | None = None) -> list[float]:
    """Stocked bar diameters: turning.toml's plus the material's own ``bars`` (materials.toml)."""
    extra = material(material_name)[1].get("bars", []) if material_name else []
    return sorted({*load("turning")["bar"]["diameters"], *extra})


def is_stock_bar(diameter: float, material_name: str | None = None) -> bool:
    return any(math.isclose(diameter, d, abs_tol=1e-6) for d in bar_sizes(material_name))


# -------------------------------------------------------------------- printing


def printing(technology: str) -> dict[str, Any]:
    return dict(load("printing")["technology"][technology])


def printer(name: str) -> dict[str, Any] | None:
    row = load("printing")["printer"].get(name)
    return {"id": name, **row} if row else None


def printers() -> list[str]:
    return list(load("printing")["printer"])


# --------------------------------------------------------------------- casting


def casting() -> dict[str, Any]:
    """Gusset's generic investment casting limits (casting.toml); a maker's ``[maker.<id>.cast]`` overrides them."""
    return dict(load("casting")["investment"])

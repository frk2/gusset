"""DFM data: materials, sheet gauges, bend radii, tool sets, threads, bar stock, printers.

The limits that the DFM rules check live in TOML files in ``gusset/data``, not in code.
This module only reads them (no build123d), so the UI and the agent prompt can use it too.
"""

from __future__ import annotations

import functools
import math
import re
import tomllib
from importlib import resources
from typing import Any

FILES = ("materials", "sheet_metal", "pem", "machining", "threads", "turning", "printing")


@functools.cache
def load(name: str) -> dict[str, Any]:
    """The parsed ``gusset/data/<name>.toml``."""
    if name not in FILES:
        raise KeyError(f"unknown data file {name!r}")
    text = resources.files("gusset.data").joinpath(f"{name}.toml").read_text(encoding="utf-8")
    return tomllib.loads(text)


def _norm(name: str) -> str:
    return re.sub(r"[\s_\-]+", "", str(name).strip().lower())


# ------------------------------------------------------------------ materials


@functools.cache
def _material_index() -> dict[str, str]:
    index: dict[str, str] = {}
    for canonical, info in load("materials")["material"].items():
        index[_norm(canonical)] = canonical
        for alias in info.get("aliases", []):
            index.setdefault(_norm(alias), canonical)
    return index


def material(name: str) -> tuple[str | None, dict[str, Any]]:
    """``(canonical name, info)`` of a material, or ``(None, {})`` when it is not listed."""
    canonical = _material_index().get(_norm(name))
    if canonical is None:
        return None, {}
    return canonical, dict(load("materials")["material"][canonical])


def family(name: str) -> str | None:
    return material(name)[1].get("family")


def known_materials(process: str | None = None) -> list[str]:
    mats = load("materials")["material"]
    return [k for k, v in mats.items() if process is None or process in v.get("processes", [])]


# ---------------------------------------------------------------- sheet metal


def sheet_limits(material_name: str, thickness: float) -> dict[str, Any]:
    """Limits for one sheet material and thickness.

    Returns the factors from ``[defaults]`` (overridden per material) plus ``gauge`` (the
    matching stock row or None), ``gauges`` (the material's stock thicknesses),
    ``min_radius`` and ``min_flange`` for this thickness.
    """
    data = load("sheet_metal")
    out: dict[str, Any] = dict(data["defaults"])
    canonical, _ = material(material_name)
    mat = data.get("material", {}).get(canonical or "", {})
    out.update({k: v for k, v in mat.items() if k != "gauges"})
    rows = mat.get("gauges", [])
    out["gauges"] = [r["t"] for r in rows]
    tol = out["gauge_tolerance"]
    row = next((r for r in rows if abs(r["t"] - thickness) <= tol), None)
    out["gauge"] = row
    t = thickness
    out["min_radius"] = row["min_radius"] if row else round(out["min_bend_radius_factor"] * t, 3)
    out["min_flange"] = row["min_flange"] if row else round(out["min_flange_factor"] * t + out["min_radius"], 3)
    out["material"] = canonical
    return out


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


def is_stock_bar(diameter: float) -> bool:
    return any(math.isclose(diameter, d, abs_tol=1e-6) for d in load("turning")["bar"]["diameters"])


# -------------------------------------------------------------------- printing


def printing(technology: str) -> dict[str, Any]:
    return dict(load("printing")["technology"][technology])


def printer(name: str) -> dict[str, Any] | None:
    row = load("printing")["printer"].get(name)
    return {"id": name, **row} if row else None


def printers() -> list[str]:
    return list(load("printing")["printer"])

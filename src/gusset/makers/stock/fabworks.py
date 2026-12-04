"""Fabworks sheet and tube stock, from the public JSON feeds linked in its llms.txt."""

from __future__ import annotations

import datetime as dt
import math
from typing import Any

from ...processes.data import tube_label
from .base import Http, StockSource, need, q, table

WHAT = "Fabworks' agent catalog and specs"
FAMILIES = {"Aluminum": "aluminum", "Steel": "steel", "Stainless Steel": "stainless", "Galvanized Steel": "steel"}
LINKS = {"5052-H32": "5052-H32", "6061-T6": "6061-T6", "7075-T6": "7075-T6", "1008": "1008 CRS",
         "A36": "A36 steel", "304-2B": "304 stainless", "G90": "G90 galvanized", "A513": "A513 steel",
         "A519": "A519 steel"}


def _positive(v: Any) -> float:
    if type(v) not in (int, float) or not math.isfinite(v) or v <= 0:
        raise ValueError("expected a positive number")
    return float(v)


def _mm(v: Any) -> float:
    return round(_positive(v) * 25.4, 4)


def _sheet_index(rows: Any) -> dict[tuple[str, str, float], dict[str, Any]]:
    need(isinstance(rows, list), WHAT, "expected an array of sheet rows")
    out = {(r["material"], r["grade"], _positive(r["thicknessIn"])): r for r in rows}
    need(len(out) == len(rows), WHAT, "duplicate sheet rows")
    return out


def _convert(catalog: dict[str, Any], specs: dict[str, Any], urls: list[str]) -> str:
    sheet = _sheet_index(catalog["sheetMaterials"])
    holes = _sheet_index(specs["holesAndFeatures"]["perSheetMaterial"])
    bends = _sheet_index(specs["bends"])
    tubes = catalog["tubeProfiles"]
    need(sheet and isinstance(tubes, list) and tubes, WHAT, "missing sheet or tube stock")
    need(sheet.keys() == holes.keys() and bends.keys() <= sheet.keys(), WHAT, "catalog and specs disagree on gauges")
    groups: dict[tuple[str, str], dict[str, list[dict[str, Any]]]] = {}

    for key, gauge in sorted(sheet.items()):
        material, grade, inches = key
        feature = holes[key]
        bend = bends.get(key)
        tol = _mm(feature["thicknessToleranceIn"])
        row: dict[str, Any] = {"t": _mm(inches), "label": f'{inches:g}"', "tol": [tol, tol], "bend": bend is not None,
                               "min_hole": _mm(feature["minHoleOrFeatureSizeIn"]),
                               "max": [_mm(gauge["maxPartLengthIn"]), _mm(gauge["maxPartWidthIn"])]}
        if bend is not None:
            row.update(radius=_mm(bend["insideBendRadiusIn"]), flange=_mm(bend["minFlangeIn"]),
                       k=_positive(bend["kFactor"]), max_angle=_positive(bend["maxBendAngleDeg"]),
                       max_bend_length=_mm(bend["maxBendLengthIn"]))
        groups.setdefault((material, grade), {}).setdefault("sheet", []).append(row)

    seen = set()
    for tube in tubes:
        kind = tube["shape"]
        if kind == "round":
            shape, size = "round", [_mm(tube["outsideDiameterIn"])]
        elif kind == "box":
            size = sorted((_mm(tube["widthIn"]), _mm(tube["heightIn"])), reverse=True)
            shape = "square" if size[0] == size[1] else "rectangular"
        else:
            need(False, WHAT, f"unrecognized tube shape {kind!r}")
            continue
        material, grade, wall = tube["material"], tube["grade"], _mm(tube["wallThicknessIn"])
        key = (material, grade, shape, tuple(size), wall)
        need(key not in seen, WHAT, "duplicate tube profiles")
        seen.add(key)
        groups.setdefault((material, grade), {}).setdefault("tube", []).append({
            "shape": shape, "size": size, "wall": wall, "label": tube_label(shape, size, wall), "bends": [],
            "corner_radius": _mm(tube["cornerRadiusIn"]) if "cornerRadiusIn" in tube else None,
        })

    lines = ["# Fabworks stock, downloaded on this machine. Lengths are mm.", "[source]", 'vendor = "Fabworks"',
             'maker = "fabworks"', f"url = {q(urls[0])}", f"specs_url = {q(urls[1])}",
             f"fetched = {q(dt.date.today().isoformat())}", f"generated_at = {q(catalog['generatedAt'])}",
             f"specs_generated_at = {q(specs['generatedAt'])}", ""]
    for (material, grade), stock in sorted(groups.items()):
        name = f"Fabworks {material} {grade}"
        lines += [f"[material.{q(name)}]", f"alloy = {q(grade)}", f"family = {q(FAMILIES[material])}"]
        if grade in LINKS:
            lines.append(f"link = {q(LINKS[grade])}")
        for kind, rows in stock.items():
            lines += [f"{kind} = [", *(f"  {table(r)}," for r in rows), "]"]
        lines.append("")
    return "\n".join(lines)


class Fabworks(StockSource):
    maker = "fabworks"
    conditional = True

    def urls(self) -> list[str]:
        from ...processes import data

        return [self.url, data.maker_table(self.maker)["specs_url"]]

    def fetch(self, http: Http) -> str | None:
        urls = self.urls()
        cat, spec = [http.get(url, accept="application/json") for url in urls]
        if cat.not_modified and spec.not_modified:
            return None
        if cat.not_modified:
            cat = http.get(urls[0], accept="application/json", conditional=False)
        if spec.not_modified:
            spec = http.get(urls[1], accept="application/json", conditional=False)
        try:
            return _convert(cat.json(), spec.json(), urls)
        except (AttributeError, KeyError, TypeError, ValueError, OverflowError) as exc:
            need(False, WHAT, f"unexpected feed structure ({exc})")

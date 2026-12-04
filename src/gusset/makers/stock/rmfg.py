"""RMFG's sheet and tube stock, from RMFG's public manufacturing rules.

RMFG publishes its stock, tooling and limits at https://www.rmfg.com/docs/manufacturing-rules.txt for agents
and tools (no account). Its quote engine generates the file from the deployed checks and live catalogs.
``fetch`` reads it and keeps the sheet gauges with their bend calibration and the round, square and
rectangular tube profiles. The page sends no ETag or Last-Modified, so a GET is always a full download.
An unchanged revision is recognised by its content.
"""

from __future__ import annotations

import datetime as dt
import json
import re
from typing import Any

from .base import Http, StockSource, need, num, q, table

FAMILIES = {"Aluminum": "aluminum", "Stainless Steel": "stainless", "Steel": "steel"}
# RMFG (material, type) -> the Gusset material (data/materials.toml) its rows belong to.
SHEET_LINKS = {
    ("Steel", "Cold Rolled"): "1008 CRS",
    ("Steel", "Hot Rolled"): "A36 steel",
    ("Steel", "Galvanized G90"): "G90 galvanized",
    ("Aluminum", "5052-H32"): "5052-H32",
    ("Aluminum", "6061 T6"): "6061-T6",
    ("Stainless Steel", "304 #4 Brushed Finish"): "304 stainless",
    ("Stainless Steel", "304 2B Mill Finish"): "304 stainless",
    ("Stainless Steel", "316"): "316 stainless",
    ("Stainless Steel", "430 Magnetic"): "430 stainless",
}
TUBE_LINKS = {
    ("Steel", "A500"): "A500 steel",
    # A513 DOM and A513-T5 DOM name the tube standard and method, not a specific alloy.
    ("Steel", "ERW"): "A513 steel",
    ("Steel", "4130 Chromoly"): "4130 steel",
    ("Aluminum", "6061 T6"): "6061-T6",
    ("Aluminum", "6061 T6511"): "6061-T6",
    ("Aluminum", "6063-T52"): "6063-T52",
    ("Aluminum", "6063 T52"): "6063-T52",
    ("Stainless Steel", "304"): "304 stainless",
    ("Stainless Steel", "304/304L"): "304 stainless",
}
# RMFG checks a stock thickness that differs from the CAD by 0.1 mm or more (an advisory).
THICKNESS_TOL = 0.1
WHAT = "RMFG's manufacturing rules"


def _block(text: str, heading: str) -> Any:
    need(heading in text, WHAT, f"the {heading!r} section is gone")
    i = text.index(heading)
    need("```json" in text[i:], WHAT, f"the {heading!r} section has no JSON block")
    j = text.index("```json", i) + len("```json")
    try:
        return json.loads(text[j:text.index("\n```", j)])
    except (ValueError, json.JSONDecodeError) as exc:
        need(False, WHAT, f"the {heading!r} JSON does not parse ({exc})")


def _number(text: str, pattern: str) -> float:
    m = re.search(pattern, text)
    need(m, WHAT, f"{pattern!r} not found")
    return float(m.group(1))


class Rmfg(StockSource):
    maker = "rmfg"
    conditional = True  # sent when RMFG adds validators; today it answers 200 with the whole file

    def fetch(self, http: Http) -> str | None:
        resp = http.get(self.url, accept="text/plain")
        if resp.not_modified:
            return None
        return convert(resp.text())


def convert(text: str) -> str:
    """``stock_rmfg.toml`` text from the manufacturing rules."""
    need(text.lstrip().startswith("# RMFG manufacturing rules"), WHAT, "the page is not the rules file")
    generated = re.search(r"Generated: (\S+)\. Revision: (\S+)\.", text)
    blank_long = _number(text, r"longest side at most ([\d.]+) mm")
    blank_short = _number(text, r"second-longest at most ([\d.]+) mm")
    bend_len = _number(text, r"Absolute bend-line length: ([\d.]+) mm")
    m = re.search(r"Maximum bend angle: ([\d.]+)° for stock thinner than ([\d.]+) mm; ([\d.]+)°", text)
    need(m, WHAT, "the maximum bend angle is not found")
    feature = _number(text, r"narrowest feature should be at least ([\d.]+) × selected stock thickness")
    end_cut = _number(text, r"End cuts must be at least ([\d.]+)° from the local tube centerline")

    materials = _block(text, "### Materials")
    bends = {g["material_id"]: g for g in _block(text, "## Material-specific bend guidance")}
    tubes = _block(text, "### Tube Profiles")
    need(isinstance(materials, list) and materials, WHAT, "the materials list is empty")

    by_name: dict[str, dict] = {}

    def entry(material: str, kind: str, links: dict) -> dict:
        name = f"RMFG {material} {kind}"
        return by_name.setdefault(name, {"material": material, "type": kind, "sheet": [], "tube": [],
                                         "link": links.get((material, kind))})

    try:
        for r in sorted(materials, key=lambda r: (r["material"], r["type"], r["thickness_mm"])):
            need(r["material"] in FAMILIES, WHAT, f"material family {r['material']!r} is new")
            g = bends.get(r["id"], {})
            t = float(r["thickness_mm"])
            bend = bool(r.get("bendable"))
            row = {"t": t, "label": r["display_thickness"], "tol": [THICKNESS_TOL, THICKNESS_TOL], "bend": bend}
            if bend and g:
                row.update(radius=g.get("tooling_inside_radius_mm"), k=g.get("k_factor"),
                           flange=g.get("min_effective_flange_mm"),
                           hole_to_bend=g.get("min_hole_edge_to_bend_tangent_mm"),
                           max_angle=g.get("max_angle_degrees"), max_bend_length=g.get("max_bend_length_from_tonnage_mm"),
                           estimated=bool(g.get("estimated")) or None)
            row.update(min_hole=round(feature * t, 4), min_hole_rec=round(feature * t, 4),
                       max=[blank_long, blank_short], id=r["id"])
            entry(r["material"], r["type"], SHEET_LINKS)["sheet"].append(row)

        for r in sorted(tubes, key=lambda r: (r["material"], r["type"], r["shape"], r["display_name"])):
            if r["shape"] == "round":
                size, shape = [r["outer_diameter_mm"]], "round"
            elif r["shape"] == "rectangular":
                w, h = r["outer_width_mm"], r["outer_height_mm"]
                shape = "square" if abs(w - h) < 1e-6 else "rectangular"
                size = [w, h]
            else:  # angle, channel, wide flange: not a Gusset tube profile
                continue
            need(r["material"] in FAMILIES, WHAT, f"material family {r['material']!r} is new")
            name = r["display_name"]
            label = name.split(" · ")[2] if name.count(" · ") >= 2 else name
            entry(r["material"], r["type"], TUBE_LINKS)["tube"].append({
                "shape": shape, "size": size, "wall": r["wall_thickness_mm"], "label": label,
                "corner_radius": r.get("outer_corner_radius_mm"), "max_length": r.get("default_stock_length_mm"),
                "id": r["id"]})
    except (KeyError, TypeError, ValueError) as exc:
        need(False, WHAT, f"a catalog row no longer has {exc}")

    when = generated.group(1)[:10] if generated else dt.date.today().isoformat()
    lines = [
        "# RMFG sheet and tube stock, downloaded on this machine by gusset.makers.stock from RMFG's public",
        "# manufacturing rules (https://www.rmfg.com/docs/manufacturing-rules.txt). Not part of Gusset; refresh",
        "# it from Settings ▸ Manufacturers. Lengths are mm. Rows use the stock_oshcut.toml schema; RMFG adds per",
        "# gauge: hole_to_bend (hole edge to bend tangent: 2 t + tooling radius), max_angle (degrees),",
        "# max_bend_length (press force), estimated (no calibrated die: a best-guess die gave the numbers) and id",
        "# (RMFG's catalog id). `link` is the Gusset material (materials.toml) the rows belong to. RMFG cuts",
        "# straight tube only.",
        "",
        "[source]",
        'vendor = "RMFG"',
        'maker = "rmfg"',
        'url = "https://www.rmfg.com/docs/manufacturing-rules.txt"',
        f'fetched = "{when}"',
        f"revision = {q(generated.group(2) if generated else '')}",
        "",
        "[limits]",
        f"max_blank = [{num(blank_long)}, {num(blank_short)}]",
        f"max_bend_length = {num(bend_len)}",
        f"max_angle_thin = {num(float(m.group(1)))}",
        f"thick_from = {num(float(m.group(2)))}",
        f"max_angle_thick = {num(float(m.group(3)))}",
        f"min_feature_factor = {num(feature)}",
        f"tube_min_end_cut = {num(end_cut)}",
        "tube_bending = false",
        "",
    ]
    for name in sorted(by_name):
        e = by_name[name]
        if not e["sheet"] and not e["tube"]:
            continue
        lines += [f"[material.{q(name)}]", f"alloy = {q(e['type'])}", f"type = {q(e['material'])}",
                  f"family = {q(FAMILIES[e['material']])}"]
        if e["link"]:
            lines.append(f"link = {q(e['link'])}")
        for key in ("sheet", "tube"):
            if e[key]:
                lines.append(f"{key} = [")
                lines += [f"  {table(r)}," for r in e[key]]
                lines.append("]")
        lines.append("")
    return "\n".join(lines)

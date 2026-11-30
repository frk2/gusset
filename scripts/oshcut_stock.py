"""Regenerate ``src/gusset/data/stock_oshcut.toml`` from OSH Cut's public material list.

    uv run python scripts/oshcut_stock.py

OSH Cut (app.oshcut.com) publishes its sheet and tube stock through a public MCP endpoint
(``list_materials``). This script pages through it, keeps every enabled sheet and tube, converts
inches to mm and writes the stock file Gusset's DFM rules read. Run it by hand when OSH Cut's
catalog changes; tests and the app never fetch it. No account or user data is sent.
"""

from __future__ import annotations

import datetime as dt
import json
import sys
import urllib.request
from pathlib import Path

URL = "https://app.oshcut.com/api/mcp"
OUT = Path(__file__).resolve().parents[1] / "src" / "gusset" / "data" / "stock_oshcut.toml"
IN = 25.4

FAMILIES = {
    "Aluminum": "aluminum",
    "Stainless Steel": "stainless",
    "Steel": "steel",
    "Brass and Bronze": "brass",
    "Copper": "copper",
    "Nickel": "nickel",
}
SHAPES = {"Round Tube": "round", "Pipe": "round", "Square": "square", "Rectangular": "rectangular"}

TYPE_FIELDS = dict(material_id="material_id", name="name", alloy="alloy", type="type", supertype="supertype",
                   code="short_code", finish="finish")
SHEET_FIELDS = dict(id="id", material_id="material_id", t="thickness", name="sheet_name", enabled="enabled",
                    customer="customer_id", bending="bending_allowed", tapping="tapping_allowed",
                    countersinking="countersinking_allowed", min_hole="min_hole_size",
                    min_hole_rec="min_rec_hole_size", max_x="max_size_x", max_y="max_size_y", k="k_factor",
                    r="bend_radius_in", fl90="bend_min_flange_lte90", flgt="bend_min_flange_gt90",
                    ptol="plus_tolerance", mtol="minus_tolerance")
TUBE_FIELDS = dict(id="id", material_id="material_id", shape="shape", x="profile_size_x", y="profile_size_y",
                   wall="wall_thickness", cr="corner_radius", max_len="max_length_in", seam="has_weld_seam",
                   enabled="enabled", customer="customer_id", nps="nominal_pipe_size", sched="pipe_schedule")


def call(jmespath: str):
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                       "params": {"name": "list_materials", "arguments": {"jmespath": jmespath}}}).encode()
    req = urllib.request.Request(URL, data=body, headers={
        "Content-Type": "application/json", "Accept": "application/json, text/event-stream",
        "User-Agent": "gusset-stock-script"})
    raw = urllib.request.urlopen(req, timeout=120).read().decode()
    line = [ln[5:] for ln in raw.splitlines() if ln.startswith("data:")][-1]
    result = json.loads(json.loads(line)["result"]["content"][0]["text"])
    if isinstance(result, dict) and "note" in result:
        raise SystemExit(f"response too large for {jmespath[:60]!r}; page smaller")
    return result


def paged(array: str, fields: dict[str, str], step: int = 60) -> list[dict]:
    count = call(f"length({array})")
    keys, exprs = list(fields), ",".join(fields.values())
    rows: list[dict] = []
    for i in range(0, count, step):
        rows += [dict(zip(keys, r, strict=True)) for r in call(f"{array}[{i}:{i + step}].[{exprs}]")]
    return rows


def mm(inches: float | None, nd: int = 4) -> float | None:
    return None if inches is None else round(inches * IN, nd)


def q(s: str) -> str:
    return json.dumps(s, ensure_ascii=False)


def num(v: float) -> str:
    return repr(float(v)) if not float(v).is_integer() else f"{float(v):.1f}"


def inch(v: float) -> str:
    return f"{v:g}\""


def table(d: dict) -> str:
    parts = []
    for k, v in d.items():
        if v is None:
            continue
        if isinstance(v, bool):
            parts.append(f"{k} = {'true' if v else 'false'}")
        elif isinstance(v, int):
            parts.append(f"{k} = {v}")
        elif isinstance(v, float):
            parts.append(f"{k} = {num(v)}")
        elif isinstance(v, str):
            parts.append(f"{k} = {q(v)}")
        elif isinstance(v, list) and v and isinstance(v[0], dict):
            parts.append(f"{k} = [" + ", ".join(table(x) for x in v) + "]")
        elif isinstance(v, list):
            parts.append(f"{k} = [" + ", ".join(num(x) for x in v) + "]")
    return "{ " + ", ".join(parts) + " }"


def main() -> int:
    types = {t["material_id"]: t for t in paged("materialTypes", TYPE_FIELDS)}
    sheets = [s for s in paged("materialSheets", SHEET_FIELDS) if s["enabled"] and not s["customer"]]
    tubes = [u for u in paged("materialTubes", TUBE_FIELDS) if u["enabled"] and not u["customer"]]
    stacks = {s["id"]: s for s in call("tubeBendStacks")}
    tooling: dict[int, list[dict]] = {}
    for b in call("tubeBendMaterial"):
        if b["bending_enabled"]:
            s = stacks[b["tube_bend_stack_id"]]
            row = {"radius": mm(s["bend_radius_in"]), "min_straight": mm(s["min_bend_dist_in"])}
            if row not in tooling.setdefault(b["material_tube_id"], []):
                tooling[b["material_tube_id"]].append(row)

    by_material: dict[int, dict[str, list]] = {}
    for s in sorted(sheets, key=lambda s: s["t"]):
        tol = [mm(s["ptol"]), mm(s["mtol"])] if s["ptol"] is not None else None
        by_material.setdefault(s["material_id"], {"sheet": [], "tube": []})["sheet"].append({
            "t": mm(s["t"]), "label": s["name"], "tol": tol, "bend": bool(s["bending"]),
            "radius": mm(s["r"]) if s["bending"] else None, "k": s["k"] if s["bending"] else None,
            "flange": mm(s["fl90"]) if s["bending"] else None,
            "flange_obtuse": mm(s["flgt"]) if s["bending"] else None,
            "tap": bool(s["tapping"]), "countersink": bool(s["countersinking"]),
            "min_hole": mm(s["min_hole"]), "min_hole_rec": mm(s["min_hole_rec"]),
            "max": [mm(s["max_x"], 1), mm(s["max_y"], 1)], "id": s["id"],
        })
    for u in sorted(tubes, key=lambda u: (u["shape"], u["x"], u["y"], u["wall"])):
        shape = SHAPES[u["shape"]]
        if u["shape"] == "Pipe":
            label = f"{u['nps']}\" NPS SCH {u['sched']} ({inch(u['x'])} OD x {inch(u['wall'])} wall)"
        elif shape == "round":
            label = f"{inch(u['x'])} OD x {inch(u['wall'])} wall"
        else:
            label = f"{inch(u['x'])} x {inch(u['y'])} x {inch(u['wall'])} wall"
        size = [mm(u["x"])] if shape == "round" else [mm(u["x"]), mm(u["y"])]
        by_material.setdefault(u["material_id"], {"sheet": [], "tube": []})["tube"].append({
            "shape": shape, "size": size, "wall": mm(u["wall"]), "label": label,
            "corner_radius": mm(u["cr"]) if shape != "round" and u["cr"] else None,
            "max_length": mm(u["max_len"], 1), "seam": bool(u["seam"]),
            "bends": tooling.get(u["id"]) or None, "id": u["id"],
        })

    lines = [
        "# OSH Cut sheet and tube stock, generated by scripts/oshcut_stock.py from OSH Cut's public",
        "# material list. Do not edit by hand; rerun the script. Lengths are mm (converted from inches;",
        "# `label` keeps OSH Cut's inch name).",
        "#",
        "# sheet rows: t, label, tol = [plus, minus], bend (press brake bending offered), radius (inside",
        "#   bend radius the tooling makes), k (K-factor), flange (min flange, bends <= 90 deg),",
        "#   flange_obtuse (bends > 90 deg), tap, countersink, min_hole, min_hole_rec (recommended),",
        "#   max (largest blank, x by y), id (OSH Cut's material_sheet_id, for its live DFM check and cart).",
        "# tube rows: shape (round | square | rectangular), size ([od] or [x, y]), wall, label,",
        "#   corner_radius (outside), max_length (stick), seam (welded), bends (rotary-draw tooling:",
        "#   centreline radius and the minimum straight between bends; round tube only), id (material_tube_id).",
        "",
        "[source]",
        'vendor = "OSH Cut"',
        'url = "https://www.oshcut.com"',
        f'fetched = "{dt.date.today().isoformat()}"',
        "",
    ]
    count_sheet = count_tube = 0
    for mid in sorted(by_material, key=lambda m: (types[m]["supertype"], types[m]["name"])):
        t = types[mid]
        rows = by_material[mid]
        lines += [f"[material.{q(t['name'])}]",
                  f"code = {q(t['code'])}", f"alloy = {q(t['alloy'])}", f"type = {q(t['type'])}",
                  f"family = {q(FAMILIES[t['supertype']])}", f"finish = {q(t['finish'] or '')}"]
        for key in ("sheet", "tube"):
            if rows[key]:
                lines.append(f"{key} = [")
                lines += [f"  {table(r)}," for r in rows[key]]
                lines.append("]")
        lines.append("")
        count_sheet += len(rows["sheet"])
        count_tube += len(rows["tube"])
    OUT.write_text("\n".join(lines), encoding="utf-8")
    print(f"wrote {OUT}: {len(by_material)} materials, {count_sheet} sheet gauges, {count_tube} tubes")
    return 0


if __name__ == "__main__":
    sys.exit(main())

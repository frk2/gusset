"""OSH Cut's sheet and tube stock, from OSH Cut's public material list.

OSH Cut (app.oshcut.com) publishes its sheet and tube stock through a public, unauthenticated endpoint:
the ``list_materials`` tool of its MCP server, for agents. ``fetch`` pages through it with JMESPath, keeps
every enabled sheet and tube, converts inches to mm and returns ``stock_oshcut.toml``. No account or user
data is sent. The endpoint is a JSON-RPC POST, so it cannot answer 304; an unchanged list is recognised by
its content and only the date it was checked moves.
"""

from __future__ import annotations

import datetime as dt
import json
import time
from typing import Any

from .base import Http, StockError, StockSource, need, q, table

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
PAGE = 60
PACE = 0.2  # seconds between pages: OSH Cut allows 1000 calls an hour per client


def mm(inches: float | None, nd: int = 4) -> float | None:
    return None if inches is None else round(inches * IN, nd)


def inch(v: float) -> str:
    return f"{v:g}\""


class OshCut(StockSource):
    maker = "oshcut"

    def call(self, http: Http, jmespath: str) -> Any:
        body = {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                "params": {"name": "list_materials", "arguments": {"jmespath": jmespath}}}
        resp = http.post_json(self.url, body, accept="application/json, text/event-stream")
        raw = resp.text()
        lines = [ln[5:] for ln in raw.splitlines() if ln.startswith("data:")] or [raw]
        try:
            msg = json.loads(lines[-1])
            if "error" in msg:
                raise StockError(f"OSH Cut's list_materials answered an error: {msg['error']}")
            result = json.loads(msg["result"]["content"][0]["text"])
        except (json.JSONDecodeError, KeyError, IndexError, TypeError) as exc:
            raise StockError(f"OSH Cut's list_materials answer changed ({type(exc).__name__}: {exc})") from exc
        if isinstance(result, dict) and "note" in result:
            raise StockError(f"OSH Cut's answer was too large for {jmespath[:60]!r}; page smaller")
        return result

    def paged(self, http: Http, array: str, fields: dict[str, str]) -> list[dict]:
        count = self.call(http, f"length({array})")
        need(isinstance(count, int) and count > 0, "OSH Cut's material list", f"{array} is empty or not a list")
        keys, exprs = list(fields), ",".join(fields.values())
        rows: list[dict] = []
        for i in range(0, count, PAGE):
            page = self.call(http, f"{array}[{i}:{i + PAGE}].[{exprs}]")
            need(isinstance(page, list) and all(isinstance(r, list) and len(r) == len(keys) for r in page),
                 "OSH Cut's material list", f"{array} rows no longer have the fields {', '.join(fields.values())}")
            rows += [dict(zip(keys, r, strict=True)) for r in page]
            time.sleep(PACE)
        return rows

    def fetch(self, http: Http) -> str:
        types = {t["material_id"]: t for t in self.paged(http, "materialTypes", TYPE_FIELDS)}
        sheets = [s for s in self.paged(http, "materialSheets", SHEET_FIELDS) if s["enabled"] and not s["customer"]]
        tubes = [u for u in self.paged(http, "materialTubes", TUBE_FIELDS) if u["enabled"] and not u["customer"]]
        stacks = {s["id"]: s for s in self.call(http, "tubeBendStacks")}
        tooling: dict[int, list[dict]] = {}
        for b in self.call(http, "tubeBendMaterial"):
            if b.get("bending_enabled") and b.get("tube_bend_stack_id") in stacks:
                s = stacks[b["tube_bend_stack_id"]]
                row = {"radius": mm(s["bend_radius_in"]), "min_straight": mm(s["min_bend_dist_in"])}
                if row not in tooling.setdefault(b["material_tube_id"], []):
                    tooling[b["material_tube_id"]].append(row)
        return convert(types, sheets, tubes, tooling)


def convert(types: dict[int, dict], sheets: list[dict], tubes: list[dict], tooling: dict[int, list[dict]],
            fetched: str | None = None) -> str:
    """``stock_oshcut.toml`` text from OSH Cut's material types, enabled sheets and tubes and bend tooling."""
    by_material: dict[int, dict[str, list]] = {}
    for s in sorted(sheets, key=lambda s: s["t"]):
        need(s["material_id"] in types, "OSH Cut's material list", f"sheet {s['id']} names an unknown material")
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
        need(u["shape"] in SHAPES, "OSH Cut's material list", f"tube shape {u['shape']!r} is new")
        need(u["material_id"] in types, "OSH Cut's material list", f"tube {u['id']} names an unknown material")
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
    need(by_material, "OSH Cut's material list", "no enabled sheet or tube")

    lines = [
        "# OSH Cut sheet and tube stock, downloaded on this machine by gusset.makers.stock from OSH Cut's",
        "# public material list (the list_materials tool of its MCP server). Not part of Gusset; refresh it",
        "# from Settings ▸ Manufacturers. Lengths are mm (converted from inches; `label` keeps OSH Cut's name).",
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
        'maker = "oshcut"',
        'url = "https://app.oshcut.com/api/mcp"',
        f'fetched = "{fetched or dt.date.today().isoformat()}"',
        "",
    ]
    for mid in sorted(by_material, key=lambda m: (types[m]["supertype"], types[m]["name"])):
        t = types[mid]
        need(t["supertype"] in FAMILIES, "OSH Cut's material list", f"material family {t['supertype']!r} is new")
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
    return "\n".join(lines)

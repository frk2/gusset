"""SendCutSend's stock, fetched on the user's machine.

SendCutSend publishes two JSON files for agents and tools (linked from its ``llms.txt``): an
ordering catalog (materials, SKUs, services, size limits) and engineering specs (per SKU cutting,
bending, tapping data). Its terms bar reproducing the service without written permission, so
Gusset never ships or commits them: ``SendCutSend.fetch`` downloads both on the user's machine (first use,
a stale refresh, Settings ▸ Manufacturers ▸ Refresh) and converts the sheet metals into
``stock_sendcutsend.toml`` in Gusset's maker data folder, in the same row schema as ``stock_oshcut.toml``.
Both files carry Last-Modified, so an unchanged catalog answers 304. Tests serve a small synthetic fixture.
"""

from __future__ import annotations

import datetime as dt
import json
import time
from typing import Any

from .base import Http, StockSource, need

IN = 25.4
WHAT = "SendCutSend's agent catalog"
SPACING = 1.0  # seconds between requests: SendCutSend asks agents for at least one
# SendCutSend material name (SKU prefix where one name covers two stocks) -> Gusset material.
LINKS = {
    "5052 H32 Aluminum": "5052-H32",
    "6061 T6 Aluminum": "6061-T6",
    "7075 T6 Aluminum": "7075-T6",
    "4130 Chromoly": "4130 steel",
    "G90 Galvanized": "G90 galvanized",
    "Stainless Steel (304 series)": "304 stainless",
    "Stainless Steel (316 series)": "316 stainless",
    ("A36/1008 Mild Steel", "CRS"): "1008 CRS",
    ("A36/1008 Mild Steel", "HRP"): "A36 steel",
}
FAMILIES = {"Aluminum": "aluminum", "Steel": "steel", "Stainless Steel": "stainless", "Brass": "brass",
            "Copper": "copper", "Titanium": "titanium"}


def _f(v: Any) -> float | None:
    try:
        return float(str(v).replace('"', "").strip())
    except (TypeError, ValueError):
        return None


def _mm(v: Any, nd: int = 4) -> float | None:
    x = _f(v)
    return None if x is None else round(x * IN, nd)


def _size(v: Any) -> list[float] | None:
    if not v or "x" not in str(v):
        return None
    try:
        a, b = (float(s) for s in str(v).lower().split("x")[:2])
    except ValueError:
        return None
    return [round(max(a, b) * IN, 1), round(min(a, b) * IN, 1)]


def _q(s: str) -> str:
    return json.dumps(s, ensure_ascii=False)


def _num(v: float) -> str:
    v = round(float(v), 4)
    return repr(v) if not v.is_integer() else f"{v:.1f}"


def _table(d: dict[str, Any]) -> str:
    parts = []
    for k, v in d.items():
        if v is None:
            continue
        if isinstance(v, bool):
            parts.append(f"{k} = {'true' if v else 'false'}")
        elif isinstance(v, (int, float)):
            parts.append(f"{k} = {_num(v)}")
        elif isinstance(v, str):
            parts.append(f"{k} = {_q(v)}")
        elif isinstance(v, list):
            parts.append(f"{k} = [" + ", ".join(_num(x) for x in v) + "]")
    return "{ " + ", ".join(parts) + " }"


def convert(catalog: dict[str, Any], specs: dict[str, Any], *, fetched: str | None = None) -> str:
    """``stock_sendcutsend.toml`` text from the two JSON documents: every metal sheet SKU."""
    spec = {m["sku"]: m for m in specs.get("materials", [])}
    groups: dict[str, dict[str, Any]] = {}
    for m in catalog.get("materials", []):
        if m.get("group") != "Metals" or m.get("form") != "sheet":
            continue
        s = spec.get(m["sku"], {})
        gen, cut, bend = s.get("general_specs", {}), s.get("cutting_specs", {}), s.get("bending_specs", {})
        services = set(m.get("available_services") or [])
        t = _mm(gen.get("thickness") or m.get("thickness"))
        if not t:
            continue
        prefix = m["sku"].split("-")[0]
        link = LINKS.get((m["name"], prefix)) or LINKS.get(m["name"])
        name = f"SendCutSend {m['name']}" + (f" ({prefix})" if (m["name"], prefix) in LINKS else "")
        g = groups.setdefault(name, {"alloy": m.get("grade") or m["name"], "type": m.get("category", ""),
                                     "family": FAMILIES.get(m.get("category", ""), "steel"), "link": link,
                                     "sheet": []})
        tol = [_mm(gen.get("thickness_tolerance_positive")), _mm(gen.get("thickness_tolerance_negative"))]
        bends = "bending" in services and bool(bend)
        die = _mm(bend.get("die_width"))
        row = {"t": t, "label": f'{gen.get("thickness") or m.get("thickness")}"', "tol": tol if all(tol) else None,
               "bend": bends}
        if bends:
            row.update(radius=_mm(bend.get("effective_bend_radius")), k=_f(bend.get("k_factor")),
                       flange=_mm(bend.get("min_flange_length_after_bend") or bend.get("min_flange_length_before_bend")),
                       hole_to_bend=round(die / 2, 4) if die else None, max_angle=_f(bend.get("max_bend_angle")),
                       max_bend_length=_mm(bend.get("max_bend_length"), 1))
        row.update(tap="tapping" in services, countersink="countersinking" in services,
                   min_hole=_mm(cut.get("min_hole_size")), min_hole_rec=_mm(cut.get("min_hole_size")),
                   hole_to_edge=_mm(cut.get("min_hole_to_edge")),
                   max=_size(cut.get("max_custom_quote_part_size") or m.get("max_custom_quote_part_size")),
                   id=m["sku"])
        g["sheet"].append(row)

    when = fetched or dt.date.today().isoformat()
    meta = catalog.get("_meta", {})
    lines = [
        "# SendCutSend sheet stock, converted on this machine by gusset.makers.stock from SendCutSend's",
        "# public agent catalog (sendcutsend-catalog.json and sendcutsend-specs.json). Not part of Gusset;",
        "# refresh it from Settings ▸ Manufacturers. Lengths are mm. hole_to_bend is half the die width;",
        "# hole_to_edge the minimum hole to edge; max the largest custom-quote part.",
        "",
        "[source]",
        'vendor = "SendCutSend"',
        'maker = "sendcutsend"',
        'url = "https://app.sendcutsend.com/sendcutsend-catalog.json"',
        f'fetched = "{when}"',
        f"generated_at = {_q(str(meta.get('generated_at', '')))}",
        "",
    ]
    for name in sorted(groups):
        g = groups[name]
        lines += [f"[material.{_q(name)}]", f"alloy = {_q(g['alloy'])}", f"type = {_q(g['type'])}",
                  f"family = {_q(g['family'])}"]
        if g["link"]:
            lines.append(f"link = {_q(g['link'])}")
        lines.append("sheet = [")
        lines += [f"  {_table(r)}," for r in sorted(g["sheet"], key=lambda r: r["t"])]
        lines += ["]", ""]
    return "\n".join(lines)


class SendCutSend(StockSource):
    maker = "sendcutsend"
    conditional = True  # both JSON files carry Last-Modified

    def urls(self) -> list[str]:
        from ...processes import data

        info = data.maker_table(self.maker)
        return [info["catalog_url"], info["specs_url"]]

    @property
    def url(self) -> str:
        return self.urls()[0]

    def fetch(self, http: Http) -> str | None:
        cat_url, spec_url = self.urls()
        cat = http.get(cat_url, accept="application/json")
        time.sleep(SPACING)
        spec = http.get(spec_url, accept="application/json")
        if cat.not_modified and spec.not_modified:
            return None
        if cat.not_modified:  # one changed: the converter needs both documents
            time.sleep(SPACING)
            cat = http.get(cat_url, accept="application/json", conditional=False)
        elif spec.not_modified:
            time.sleep(SPACING)
            spec = http.get(spec_url, accept="application/json", conditional=False)
        catalog, specs = cat.json(), spec.json()
        need(isinstance(catalog, dict) and isinstance(catalog.get("materials"), list), WHAT,
             "sendcutsend-catalog.json has no materials list")
        need(isinstance(specs, dict) and isinstance(specs.get("materials"), list), WHAT,
             "sendcutsend-specs.json has no materials list")
        try:
            text = convert(catalog, specs)
        except (KeyError, TypeError, ValueError, AttributeError) as exc:
            need(False, WHAT, f"a material row no longer has {exc}")
        need("sheet = [" in text, WHAT, "no metal sheet in the catalog")
        return text

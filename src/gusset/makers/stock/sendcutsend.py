"""SendCutSend's stock, fetched on the user's machine.

SendCutSend publishes two JSON files for agents and tools (linked from its ``llms.txt``): an
ordering catalog (materials, SKUs, services, size limits) and engineering specs (per SKU cutting,
bending, tapping data). Its terms bar reproducing the service without written permission, so
Gusset never ships or commits them: ``SendCutSend.fetch`` downloads both on the user's machine (first use,
a stale refresh, Settings ▸ Manufacturers ▸ Refresh) and converts every sheet material into
``stock_sendcutsend.toml`` in Gusset's maker data folder, in the same row schema as ``stock_oshcut.toml``.
Both files carry Last-Modified, so an unchanged catalog answers 304. Tests serve a small synthetic fixture.
"""

from __future__ import annotations

import datetime as dt
import math
import time
from typing import Any

from .base import Http, StockSource, need, q, table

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
    "Delrin": "Delrin",
    ("A36/1008 Mild Steel", "CRS"): "1008 CRS",
    ("A36/1008 Mild Steel", "HRP"): "A36 steel",
}
METAL_FAMILIES = {"Aluminum": "aluminum", "Steel": "steel", "Stainless Steel": "stainless", "Brass": "brass",
                  "Copper": "copper", "Titanium": "titanium"}
GROUP_FAMILIES = {"Metals": "metal", "Plastics": "plastic", "Composites": "composite",
                  "Wood and MDF": "wood", "Rubber and Gasket": "rubber"}


def _f(v: Any) -> float | None:
    try:
        x = float(str(v).replace('"', "").strip())
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) else None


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


def convert(catalog: dict[str, Any], specs: dict[str, Any], *, fetched: str | None = None) -> str:
    """``stock_sendcutsend.toml`` text from the two JSON documents: every sheet SKU."""
    spec = {m["sku"]: m for m in specs.get("materials", [])}
    groups: dict[str, dict[str, Any]] = {}
    for m in catalog.get("materials", []):
        if m.get("form") != "sheet":
            continue
        s = spec.get(m["sku"], {})
        gen, cut, bend = s.get("general_specs", {}), s.get("cutting_specs", {}), s.get("bending_specs", {})
        services = set(m.get("available_services") or [])
        thickness = gen.get("thickness") or m.get("thickness")
        t = _mm(thickness)
        need(t is not None and t > 0, WHAT, f"sheet {m['sku']} has no usable thickness")
        prefix = m["sku"].split("-")[0]
        link = LINKS.get((m["name"], prefix)) or LINKS.get(m["name"])
        name = f"SendCutSend {m['name']}" + (f" ({prefix})" if (m["name"], prefix) in LINKS else "")
        category = m.get("category", "")
        family = METAL_FAMILIES.get(category) or GROUP_FAMILIES.get(m.get("group"), "")
        g = groups.setdefault(name, {"alloy": m.get("grade") or m["name"], "type": category,
                                     "family": family, "link": link,
                                     "sheet": []})
        tol = [_mm(gen.get("thickness_tolerance_positive")), _mm(gen.get("thickness_tolerance_negative"))]
        bends = "bending" in services and bool(bend)
        die = _mm(bend.get("die_width"))
        row = {"t": t, "label": f'{thickness}"', "tol": tol if all(v is not None for v in tol) else None,
               "bend": bends, "cutting_process": cut.get("cutting_process") or m.get("cutting_process")}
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
        f"generated_at = {q(str(meta.get('generated_at', '')))}",
        "",
    ]
    for name in sorted(groups):
        g = groups[name]
        lines += [f"[material.{q(name)}]", f"alloy = {q(g['alloy'])}", f"type = {q(g['type'])}"]
        if g["family"]:
            lines.append(f"family = {q(g['family'])}")
        if g["link"]:
            lines.append(f"link = {q(g['link'])}")
        lines.append("sheet = [")
        lines += [f"  {table(r)}," for r in sorted(g["sheet"], key=lambda r: r["t"])]
        lines += ["]", ""]
    return "\n".join(lines)


class SendCutSend(StockSource):
    maker = "sendcutsend"
    conditional = True  # both JSON files carry Last-Modified
    cache_version = 2  # v1 dropped all non-metal sheets even if the upstream feeds were unchanged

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
        need("sheet = [" in text, WHAT, "no sheet stock in the catalog")
        return text

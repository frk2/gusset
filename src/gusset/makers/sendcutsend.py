"""SendCutSend's stock, fetched on the user's machine.

SendCutSend publishes two JSON files for agents and tools (linked from its ``llms.txt``): an
ordering catalog (materials, SKUs, services, size limits) and engineering specs (per SKU cutting,
bending, tapping data). Its terms bar reproducing the service without written permission, so
Gusset does not ship them: ``update()`` downloads both (when the user asks: Settings ->
Manufacturers -> Update, or ``python -m gusset.makers update sendcutsend``) and converts the sheet
metals into ``stock_sendcutsend.toml`` in Gusset's maker data folder, in the same row schema as
``stock_oshcut.toml``. Tests convert a small synthetic fixture instead and never fetch.
"""

from __future__ import annotations

import datetime as dt
import json
import urllib.request
from pathlib import Path
from typing import Any

IN = 25.4
FILE = "stock_sendcutsend.toml"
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
        "# SendCutSend sheet stock, converted on this machine by gusset.makers.sendcutsend from SendCutSend's",
        "# public agent catalog (sendcutsend-catalog.json and sendcutsend-specs.json). Not part of Gusset;",
        "# update it from Settings -> Manufacturers. Lengths are mm. hole_to_bend is half the die width;",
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


def _get(url: str) -> dict[str, Any]:
    req = urllib.request.Request(url, headers={"User-Agent": "Gusset (CAD; maker data update)",
                                               "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=60) as resp:  # noqa: S310 - fixed https URLs from makers.toml
        return json.loads(resp.read().decode("utf-8"))


def update(dest_dir: Path | None = None) -> dict[str, Any]:
    """Download SendCutSend's catalog and specs and write ``stock_sendcutsend.toml``. Only on the
    user's request; tests never call it."""
    import os
    import time

    from ..processes import data

    info = data.load("makers")["maker"]["sendcutsend"]
    if os.environ.get("GUSSET_NO_NETWORK"):
        raise RuntimeError("network access is off (GUSSET_NO_NETWORK)")
    catalog = _get(info["catalog_url"])
    time.sleep(1.0)  # SendCutSend asks agents to space requests at least a second apart
    specs = _get(info["specs_url"])
    dest = Path(dest_dir) if dest_dir else data.maker_data_dir()
    dest.mkdir(parents=True, exist_ok=True)
    text = convert(catalog, specs)
    (dest / FILE).write_text(text, encoding="utf-8")
    data.clear_caches()
    rows = text.count("{ t = ")
    return {"maker": "sendcutsend", "path": str(dest / FILE), "gauges": rows,
            "generated_at": catalog.get("_meta", {}).get("generated_at")}

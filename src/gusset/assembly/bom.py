"""Bill of materials from a solved assembly, with provenance. Pure Python.

One row per source (part or bought component), quantity = its number of instances. Made
parts show their maker (who makes them: made(by=...)), process and material (and stock: sheet
thickness, tube size, bar, stock block), grouped by maker so each maker's lines read as one order;
bought parts show the vendor, the part number or library generator and size, and the
order reference (``order_as``: a McMaster part number or search term as plain text). Hardware
that a shop presses into a made part (PEM nuts, studs, standoffs) gets its own line, its
quantity per part times that part's instances. A modified bought part (a bought part a maker machines or
turns to fit) is a made line whose stock is the bought part, plus a line for the bought part itself, "buy first",
ordered from its vendor and shipped to the maker. Mock parts (source not decided yet) come last, in their
own "to be decided" group with what they will become, their size and stated mass.

Each row also names its supplier, who it is ordered from (``supplier``: a maker, a vendor, "No vendor" for the user's
own parts, "To be decided" for mocks), for the BOM panel's groups (``groups``): each with its quantity, the maker's
lead time and the total of the prices Gusset has (``live_price``: a maker's cached live quote; ``vendor_price``: a
vendor's looked-up price breaks), "+ N unpriced" for the rest. Nothing here reaches the network.
"""

from __future__ import annotations

import csv
import io
import math
import re
from pathlib import Path
from typing import Any

COLUMNS = ["item", "qty", "name", "kind", "tag", "maker", "process", "material", "stock", "vendor", "part_number",
           "generator", "order_ref", "description", "instances"]
PROCESS_NAMES = {"sheet_metal": "sheet metal", "tube": "tube", "machined": "machined", "turned": "turned",
                 "printed": "3D printed", "cast": "cast"}


def _g(v: Any) -> str:
    return f"{v:g}" if isinstance(v, (int, float)) and not isinstance(v, bool) else str(v)


def stock_text(prov: dict[str, Any]) -> str:
    process = prov.get("process")
    if process == "sheet_metal":
        return f"{_g(prov.get('thickness'))} mm sheet"
    if process == "tube":
        size = prov.get("size")
        dims = " x ".join(_g(v) for v in size) if isinstance(size, list) else _g(size)
        wall = f" x {_g(prov['wall'])} wall" if prov.get("wall") else ""
        return f"{prov.get('profile')} tube {dims}{wall} mm"
    if process == "machined":
        stock = prov.get("stock")
        return ("stock " + " x ".join(_g(v) for v in stock) + " mm") if stock else ""
    if process == "turned":
        return f"Ø{_g(prov.get('bar_diameter'))} mm bar"
    if process == "printed":
        return f"{prov.get('technology')} {_g(prov.get('layer_height'))} mm layers"
    if process == "cast":
        return "investment cast"
    return ""


NO_VENDOR = "No vendor"
TO_BE_DECIDED = "To be decided"


def _vendor_name(vendor_id: str) -> str:
    from .. import vendors

    v = vendors.get(vendor_id)
    return v.name if v is not None else vendor_id


def _mock_size(size: Any) -> str:
    if isinstance(size, (list, tuple)) and len(size) == 3:
        return "about " + " x ".join(f"{float(v):.0f}" for v in size) + " mm"
    return ""


def second_ops_text(ops: list[dict[str, Any]] | None) -> str:
    """A made part's second operations for its BOM line: "then bore 2 × Ø32 H7 (Homegrown)"."""
    merged: dict[tuple, int] = {}  # the same op on several features (a tube's two ends): one count
    for op in ops or []:
        key = (op["kind"], float(op["diameter"]), op["class"], op.get("by_name") or op.get("by"))
        merged[key] = merged.get(key, 0) + int(op.get("count") or 1)
    parts = []
    for (kind, d, cls, by), n in merged.items():
        op = {"kind": kind, "diameter": d, "class": cls, "by": by, "count": n}
        count = f"{op['count']} × " if int(op.get("count") or 1) > 1 else ""
        parts.append(f"then {op['kind']} {count}Ø{_g(op['diameter'])} {op['class']} ({op['by']})")
    return "; ".join(parts)


def rows(assembly: dict[str, Any], hardware: dict[str, list[dict[str, Any]]] | None = None,
         sizes: dict[str, Any] | None = None, second_ops: dict[str, list[dict[str, Any]]] | None = None
         ) -> list[dict[str, Any]]:
    """BOM rows from the kernel's assembly result (instances carry their source's provenance);
    ``hardware`` maps a made part to the hardware pressed into it (its process summary), ``sizes``
    a mock part to its bounding box size (mm) and ``second_ops`` a made part to the ream or bore after its
    process (its process summary; the line's process says "then ream ...")."""
    sizes = sizes or {}
    groups: dict[str, dict[str, Any]] = {}
    for inst in assembly.get("instances", []):
        src = inst["source"]
        g = groups.setdefault(src, {"source": src, "kind": inst.get("kind"), "provenance": inst.get("provenance") or {},
                                    "instances": []})
        g["instances"].append(inst["name"])
    out = []
    made = sorted((g for g in groups.values() if (g["provenance"].get("kind") == "made")),
                  key=lambda g: (str(g["provenance"].get("maker_name") or g["provenance"].get("maker") or "~"),
                                 g["source"]))
    bought = sorted((g for g in groups.values() if g["provenance"].get("kind") not in ("made", "mock")),
                    key=lambda g: g["source"])
    mocks = sorted((g for g in groups.values() if g["provenance"].get("kind") == "mock"), key=lambda g: g["source"])
    for n, g in enumerate(made + bought + mocks, start=1):
        prov = g["provenance"]
        row = {c: "" for c in COLUMNS}
        row.update(item=n, qty=len(g["instances"]), name=g["source"], tag=prov.get("tag", ""),
                   description=prov.get("description", ""), instances=" ".join(g["instances"]),
                   supplier=TO_BE_DECIDED, supplier_kind="mock", maker_id="", buy_vendor="", buy_pn="")
        if prov.get("kind") == "mock":
            becomes = prov.get("becomes") or "either"
            row.update(kind="mock", process="" if becomes in ("either", "bought") else PROCESS_NAMES.get(becomes, becomes),
                       stock=_mock_size(sizes.get(g["source"])),
                       order_ref="to be decided: " + {"either": "bought or made", "bought": "bought part"}.get(
                           becomes, f"made ({PROCESS_NAMES.get(becomes, becomes)})"))
            if prov.get("mass"):
                row["stock"] = f"{row['stock']} · {_g(prov['mass'])} kg".strip(" ·")
        elif prov.get("kind") == "made":
            row.update(kind="made", process=PROCESS_NAMES.get(prov.get("process"), prov.get("process", "")),
                       material=prov.get("material", ""), stock=stock_text(prov),
                       maker=prov.get("maker_name") or prov.get("maker") or "")
            row.update(supplier=row["maker"] or NO_VENDOR, supplier_kind="maker" if row["maker"] else "none",
                       maker_id=prov.get("maker") or "")
            then = second_ops_text((second_ops or {}).get(g["source"]))
            if then:
                row["process"] = f"{row['process']}, {then}"
            bought = (prov.get("modified") or {}).get("bought")
            if bought:
                row["stock"] = f"bought: {bought.get('component')}"
                row["description"] = (f"{bought.get('description') or bought.get('component')}, modified: "
                                      + "; ".join((prov.get("modified") or {}).get("changes") or []))
        else:
            _bought_fields(row, prov)
        out.append(row)
    pressed: dict[str, dict[str, Any]] = {}
    for g in made:
        for hw in (hardware or {}).get(g["source"], []):
            pn = hw["part_number"]
            entry = pressed.setdefault(pn, {"qty": 0, "into": [], "makers": []})
            entry["qty"] += int(hw["quantity"]) * len(g["instances"])
            entry["into"].append(g["source"])
            mk = g["provenance"].get("maker_name") or g["provenance"].get("maker")
            if mk and mk not in entry["makers"]:
                entry["makers"].append(mk)
    for g in made:  # what a modified bought part is bought as: bought first, shipped to its maker
        mod = g["provenance"].get("modified") or {}
        bought = mod.get("bought")
        if not bought:
            continue
        row = {c: "" for c in COLUMNS}
        mk = g["provenance"].get("maker_name") or g["provenance"].get("maker") or "its maker"
        row.update(item=len(out) + 1, qty=len(g["instances"]), name=bought.get("component") or mod.get("component"),
                   tag="BOUGHT", description=f"{bought.get('description', '')} (buy first: {mk} modifies it into "
                                             f"{g['source']})".strip(),
                   instances=g["source"], maker_id="", buy_vendor="", buy_pn="", stock_for=g["source"])
        _bought_fields(row, bought)
        out.append(row)
    for pn, entry in sorted(pressed.items()):
        row = {c: "" for c in COLUMNS}
        shop = ", ".join(entry["makers"]) or "the sheet metal shop"
        row.update(item=len(out) + 1, qty=entry["qty"], name=pn, kind="hardware", tag="PEM", vendor="PennEngineering",
                   part_number=pn, order_ref=f"PEM {pn}", maker=", ".join(entry["makers"]),
                   description=f"self-clinching hardware pressed into {', '.join(entry['into'])} by {shop}",
                   instances=", ".join(entry["into"]), supplier=entry["makers"][0] if entry["makers"] else NO_VENDOR,
                   supplier_kind="maker" if entry["makers"] else "none", maker_id="", buy_vendor="", buy_pn="")
        out.append(row)
    return out


def _bought_fields(row: dict[str, Any], prov: dict[str, Any]) -> None:
    """A bought line's vendor, part number or generator, order reference and supplier."""
    lib = prov.get("library") or {}
    order = lib.get("order_as") or {}
    ref = order.get("part_number") or order.get("search") or ""
    row.update(kind="bought" if prov else "unknown", vendor=prov.get("vendor", ""),
               part_number=prov.get("part_number", ""),
               generator=(f"{lib['generator']} {lib.get('size', '')}".strip() if lib else ""))
    if prov.get("vendor") == "mcmaster" and prov.get("part_number"):
        ref = f"McMaster-Carr {prov['part_number']}"
    elif ref:
        ref = f"{'McMaster-Carr' if order.get('vendor') == 'mcmaster' else order.get('vendor', '')} {ref}".strip()
    row["order_ref"] = ref
    vendor = prov.get("vendor") or ""
    if vendor and vendor not in ("own", "library"):  # a vendor's part (McMaster's STEP): its part number
        row.update(supplier=_vendor_name(vendor), supplier_kind="vendor", buy_vendor=vendor,
                   buy_pn=prov.get("part_number") or "")
    elif order.get("vendor"):  # a library part: the vendor it is ordered from, by part number or search
        row.update(supplier=_vendor_name(order["vendor"]), supplier_kind="vendor", buy_vendor=order["vendor"],
                   buy_pn=order.get("part_number") or "")
    else:
        row.update(supplier=NO_VENDOR, supplier_kind="none")


def to_csv(table: list[dict[str, Any]]) -> str:
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=COLUMNS, lineterminator="\n", extrasaction="ignore")
    w.writeheader()
    for r in table:
        w.writerow(r)
    return buf.getvalue()


def to_markdown(table: list[dict[str, Any]], title: str = "Bill of materials") -> str:
    lines = [f"# {title}", "", "| # | qty | name | source | process / vendor | material / part number | order |",
             "|---|---|---|---|---|---|---|"]
    for r in table:
        if r["kind"] == "made":
            src, what = f"made · {r['tag']}" + (f" · {r['maker']}" if r.get("maker") else ""), f"{r['process']}"
            detail = f"{r['material']}" + (f" · {r['stock']}" if r["stock"] else "")
        elif r["kind"] == "hardware":
            src, what, detail = f"hardware in {r['instances']}", r["vendor"], r["part_number"]
        elif r["kind"] == "mock":
            src, what, detail = "mock · MOCK", r["process"] or "undecided", r["stock"]
        else:
            src, what = "bought", r["vendor"]
            detail = r["part_number"] or r["generator"]
        lines.append(f"| {r['item']} | {r['qty']} | {r['name']} | {src} | {what} | {detail} | {r['order_ref']} |")
    total = sum(int(r["qty"]) for r in table)
    by_maker: dict[str, list[str]] = {}
    for r in table:
        if r["kind"] == "made":
            by_maker.setdefault(r.get("maker") or "no maker", []).append(f"{r['qty']} x {r['name']}")
    if by_maker:
        lines += ["", "Made parts by maker: " + "; ".join(f"{m}: {', '.join(v)}" for m, v in by_maker.items())]
    mocks = [r["name"] for r in table if r["kind"] == "mock"]
    if mocks:
        lines += ["", f"{len(mocks)} part(s) not decided yet (mock): {', '.join(mocks)}. Lock them down before "
                      "ordering."]
    lines += ["", f"{len(table)} line(s), {total} component(s). Instances: "
              + "; ".join(f"{r['name']}: {r['instances']}" for r in table)]
    return "\n".join(lines) + "\n"


def write(table: list[dict[str, Any]], out_dir: Path, name: str = "bom", title: str = "Bill of materials",
          kind: str = "all") -> list[Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    files = []
    if kind in ("all", "csv"):
        p = out_dir / f"{name}.csv"
        p.write_text(to_csv(table), encoding="utf-8")
        files.append(p)
    if kind in ("all", "md", "markdown"):
        p = out_dir / f"{name}.md"
        p.write_text(to_markdown(table, title), encoding="utf-8")
        files.append(p)
    return files


# ------------------------------------------------------------------ the BOM panel: prices, lead times, groups
def money(v: float) -> str:
    return f"${v:,.2f}"


def live_price(qty: int, cached: dict[str, Any], stale: bool = False) -> dict[str, Any] | None:
    """A line's price from a maker's cached live quote (``makers/live.py``): its Standard lead time's total (else the
    first). A quote for another quantity is scaled by unit and marked an estimate, as is a quote from before the part
    changed (``stale``)."""
    price = cached.get("price") or {}
    options = [o for o in price.get("options") or [] if o.get("total") is not None]
    if not options:
        return None
    opt = next((o for o in options if str(o.get("name", "")).lower() == "standard"), options[0])
    quoted = int(price.get("quantity") or cached.get("qty") or 1)
    unit = float(opt["total"]) / max(1, quoted)
    estimate = quoted != qty or stale
    total = unit * qty if quoted != qty else float(opt["total"])
    days = opt.get("days")
    lead = f"{days} business days" if days else (f"ships {opt['ship_date']}" if opt.get("ship_date") else "")
    why = []
    if quoted != qty:
        why.append(f"from a quote for {quoted}: check live at {qty} for the real price")
    if stale:
        why.append("the part changed since this quote")
    return {"unit": unit, "total": total, "estimate": estimate, "unit_text": f"{money(unit)} ea", "lead": lead,
            "days": int(days) if days else None,
            "note": f"{cached.get('maker_name') or 'the maker'}'s live quote ({opt.get('name') or 'standard'})"
                    + (f"; {'; '.join(why)}" if why else "")}


_PACK = re.compile(r"(?:pack|package|box|bag)\s+of\s+([\d,]+)", re.I)
_RANGE = re.compile(r"([\d,]+)\s*(?:-|–|to)\s*([\d,]+)")
_MORE = re.compile(r"([\d,]+)\s*(?:or more|\+)", re.I)
_DOLLARS = re.compile(r"\$\s*([\d,]+(?:\.\d+)?)")


def _int(text: str) -> int:
    return int(text.replace(",", ""))


def vendor_price(qty: int, lookup: dict[str, Any]) -> dict[str, Any] | None:
    """A line's price from a vendor's lookup (``vendor_lookup``'s cache): whole packs for ``qty`` pieces (McMaster
    sells some parts by the pack: "$4.10 per pack of 2"), at the price break for that many packs."""
    text = str(lookup.get("price_text") or "")
    m = _PACK.search(text)
    pack = _int(m.group(1)) if m else 1
    units = math.ceil(qty / max(1, pack))
    each: float | None = None
    for b in lookup.get("price") or []:
        if b.get("price") is None:
            continue
        q = str(b.get("quantity") or "")
        r, more = _RANGE.search(q), _MORE.search(q)
        if (r and _int(r.group(1)) <= units <= _int(r.group(2))) or (more and units >= _int(more.group(1))) \
                or not (r or more):
            each = float(b["price"])
            break
    if each is None:
        d = _DOLLARS.search(text)
        if not d:
            return None
        each = float(d.group(1).replace(",", ""))
    basis = f"pack of {pack}" if pack > 1 else "ea"
    return {"unit": each, "total": each * units, "estimate": False,
            "unit_text": f"{money(each)} / {basis}" if pack > 1 else f"{money(each)} ea",
            "packs": units if pack > 1 else None, "lead": "", "days": None,
            "note": f"{lookup.get('vendor_name') or 'the vendor'}'s price" + (f": {units} pack(s) of {pack}"
                                                                               if pack > 1 else "")}


def groups(table: list[dict[str, Any]], prices: dict[str, dict[str, Any]] | None = None,
           leads: dict[str, str] | None = None) -> dict[str, Any]:
    """The BOM panel's view: one group per supplier (makers first, then vendors, "No vendor", "To be decided"), each
    with its lines (``price`` when Gusset has one), piece count, lead time and the total of its known prices; then the
    whole BOM's. ``prices`` maps a line's name to ``live_price`` or ``vendor_price``; ``leads`` a supplier to its lead
    time text (the maker's)."""
    prices, leads = prices or {}, leads or {}
    order = {"maker": 0, "vendor": 1, "none": 2, "mock": 3}
    by: dict[str, dict[str, Any]] = {}
    for r in table:
        g = by.setdefault(r.get("supplier") or NO_VENDOR, {
            "name": r.get("supplier") or NO_VENDOR, "kind": r.get("supplier_kind") or "none", "rows": [],
            "qty": 0, "total": 0.0, "priced": 0, "unpriced": 0, "estimate": False, "days": None,
            "lead": leads.get(r.get("supplier") or "", "")})
        line = dict(r, price=prices.get(r["name"]) if r["kind"] != "hardware" else None)
        g["rows"].append(line)
        g["qty"] += int(r["qty"])
    for g in by.values():
        quoted = any(x["price"] for x in g["rows"] if x["kind"] == "made")
        for x in g["rows"]:
            p = x["price"]
            if x["kind"] == "hardware":
                x["included"] = quoted  # a shop prices the hardware it presses in with the part
                if quoted:
                    continue
            if p is None:
                g["unpriced"] += 1
                continue
            g["priced"] += 1
            g["total"] += p["total"]
            g["estimate"] |= bool(p.get("estimate"))
            if p.get("days"):
                g["days"] = max(g["days"] or 0, p["days"])
            if p.get("lead") and not g["lead"]:
                g["lead"] = p["lead"]
        if g["days"]:
            g["lead"] = f"{g['days']} business days"
        g["lines"] = len(g["rows"])
    out = sorted(by.values(), key=lambda g: (order.get(g["kind"], 2), g["name"].lower()))
    days = [g["days"] for g in out if g["days"]]
    return {"groups": out, "lines": len(table), "qty": sum(g["qty"] for g in out),
            "suppliers": sum(1 for g in out if g["kind"] in ("maker", "vendor")),
            "total": sum(g["total"] for g in out), "priced": sum(g["priced"] for g in out),
            "unpriced": sum(g["unpriced"] for g in out), "estimate": any(g["estimate"] for g in out),
            "days": max(days) if days else None}

"""Bill of materials from a solved assembly, with provenance. Pure Python.

One row per source (part or bought component), quantity = its number of instances. Made
parts show their maker (who makes them: made(by=...)), process and material (and stock: sheet
thickness, tube size, bar, stock block), grouped by maker so each maker's lines read as one order;
bought parts show the vendor, the part number or library generator and size, and the
order reference (``order_as``: a McMaster part number or search term as plain text). Hardware
that a shop presses into a made part (PEM nuts, studs, standoffs) gets its own line, its
quantity per part times that part's instances. Mock parts (source not decided yet) come last, in their
own "to be decided" group with what they will become, their size and stated mass.
"""

from __future__ import annotations

import csv
import io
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


def _mock_size(size: Any) -> str:
    if isinstance(size, (list, tuple)) and len(size) == 3:
        return "about " + " x ".join(f"{float(v):.0f}" for v in size) + " mm"
    return ""


def rows(assembly: dict[str, Any], hardware: dict[str, list[dict[str, Any]]] | None = None,
         sizes: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """BOM rows from the kernel's assembly result (instances carry their source's provenance);
    ``hardware`` maps a made part to the hardware pressed into it (its process summary) and ``sizes``
    a mock part to its bounding box size (mm)."""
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
                   description=prov.get("description", ""), instances=" ".join(g["instances"]))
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
        else:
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
    for pn, entry in sorted(pressed.items()):
        row = {c: "" for c in COLUMNS}
        shop = ", ".join(entry["makers"]) or "the sheet metal shop"
        row.update(item=len(out) + 1, qty=entry["qty"], name=pn, kind="hardware", tag="PEM", vendor="PennEngineering",
                   part_number=pn, order_ref=f"PEM {pn}", maker=", ".join(entry["makers"]),
                   description=f"self-clinching hardware pressed into {', '.join(entry['into'])} by {shop}",
                   instances=", ".join(entry["into"]))
        out.append(row)
    return out


def to_csv(table: list[dict[str, Any]]) -> str:
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=COLUMNS, lineterminator="\n")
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

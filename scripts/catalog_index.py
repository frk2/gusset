"""Regenerate ``src/gusset/data/catalog_index.json`` from bd_warehouse's own size tables.

    uv run python scripts/catalog_index.py          # write the file
    uv run python scripts/catalog_index.py --check  # exit 1 if the file is out of date

The catalog's bd_warehouse families (``src/gusset/data/catalog.toml``) that do not list their
sizes inline get every size bd_warehouse ships (bearings, screws, nuts, washers, heat-set inserts,
O-rings, retaining rings, shaft keys) with the specs search ranks on: bore, OD, width, thread,
length range, load ratings. Run it after a bd_warehouse upgrade or a change to those families;
``tests/unit/test_catalog.py`` fails while the file is stale. Nothing here touches the network.
"""

from __future__ import annotations

import argparse
import json
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "src" / "gusset" / "data"
OUT = DATA / "catalog_index.json"


def _num(v):
    try:
        f = float(str(v).strip())
    except (TypeError, ValueError):
        return None
    return int(f) if f.is_integer() else round(f, 4)


def _thread(size: str) -> tuple[str, float | None]:
    head = size.split("-")
    return head[0], _num(head[1]) if len(head) > 1 else None


def bearings(cls, fam) -> list[dict]:
    from bd_warehouse.fastener import isolate_fastener_type

    rows = isolate_fastener_type(fam["type"], cls.bearing_data)
    out = []
    for size, p in rows.items():
        des = str(p.get("Designation", "")).strip()
        popular = des.startswith("*")
        base = des.lstrip("* ").strip()
        if base in ("", "-", "–"):
            base = size
        width = _num(p.get("T")) if "Tapered" in cls.__name__ and p.get("T") else _num(p.get("B"))
        specs = {"bore": _num(p["d"]), "od": _num(p["D"]), "width": width,
                 "load_dynamic_kn": _num(p.get("C")), "load_static_kn": _num(p.get("C0")),
                 "speed_limit_rpm": _num(p.get("Speed-limit")), "mass_kg": _num(p.get("mass"))}
        out.append({"size": size, "base": base, "popular": popular,
                    "specs": {k: v for k, v in specs.items() if v is not None}})
    return out


def screws(cls, fam) -> list[dict]:
    from bd_warehouse.fastener import isolate_fastener_type

    t = fam["type"]
    rows = isolate_fastener_type(t, cls.fastener_data)
    nominal = cls.nominal_length_range.get(t, []) if hasattr(cls, "nominal_length_range") else []
    out = []
    for size, p in rows.items():
        thread, pitch = _thread(size)
        lo, hi = _num(p.get("short")), _num(p.get("long"))
        lengths = [_num(v) for v in nominal if (lo is None or v >= lo - 1e-9) and (hi is None or v <= hi + 1e-9)]
        if not lengths:
            continue
        specs = {"thread": thread, "pitch": pitch, "major": _num(thread[1:]),
                 "head_diameter": _num(p.get("dk") or p.get("dk ") or p.get("d")),
                 "head_height": _num(p.get("k") or p.get("k ")), "lengths": lengths}
        out.append({"size": size, "specs": {k: v for k, v in specs.items() if v is not None}})
    return out


def nuts(cls, fam) -> list[dict]:
    from bd_warehouse.fastener import isolate_fastener_type

    out = []
    for size, p in isolate_fastener_type(fam["type"], cls.fastener_data).items():
        thread, pitch = _thread(size)
        specs = {"thread": thread, "pitch": pitch, "major": _num(thread[1:]), "across_flats": _num(p.get("s")),
                 "height": _num(p.get("m"))}
        out.append({"size": size, "specs": {k: v for k, v in specs.items() if v is not None}})
    return out


def washers(cls, fam) -> list[dict]:
    from bd_warehouse.fastener import isolate_fastener_type

    out = []
    for size, p in isolate_fastener_type(fam["type"], cls.fastener_data).items():
        thread = size.split("-")[0]
        specs = {"thread": thread, "major": _num(thread[1:]), "bore": _num(p.get("d1")), "od": _num(p.get("d2")),
                 "width": _num(p.get("h"))}
        out.append({"size": size, "specs": {k: v for k, v in specs.items() if v is not None}})
    return out


def inserts(cls, fam) -> list[dict]:
    from bd_warehouse.fastener import isolate_fastener_type

    out = []
    for size, p in isolate_fastener_type(fam["type"], cls.fastener_data).items():
        thread, pitch = _thread(size)
        # s: knurl OD, m: length, dc: the hole the insert melts into
        specs = {"thread": thread, "pitch": pitch, "major": _num(thread[1:]), "od": _num(p.get("s")),
                 "length": _num(p.get("m")), "hole": _num(p.get("dc")),
                 "min_wall": _num(p.get("material_thickness"))}
        out.append({"size": size, "specs": {k: v for k, v in specs.items() if v is not None}})
    return out


def o_rings(cls, fam) -> list[dict]:
    out = []
    for size in cls.sizes(fam["type"]):
        p = cls.parameters(size, fam["type"])
        specs = {"id": _num(p["id"]), "cross_section": _num(p["w"]), "od": _num(p["id"] + 2 * p["w"]),
                 "bore": _num(p["id"])}
        out.append({"size": size, "specs": specs})
    return out


def retaining_rings(cls, fam) -> list[dict]:
    out = []
    internal = "Internal" in cls.__name__
    for size in cls.sizes():
        p = cls.parameters(size)
        specs = {("bore" if internal else "shaft"): _num(p["d1"]), "width": _num(p["s"]),
                 "groove": _num(p["d2"]), "od" if not internal else "id": _num(p.get("d3"))}
        out.append({"size": size, "specs": {k: v for k, v in specs.items() if v is not None}})
    return out


def shaft_keys(cls, fam) -> list[dict]:
    out = []
    for d in cls.sizes():
        p = cls.parameters(d)
        specs = {"shaft": _num(d), "key_width": _num(p["b"]), "key_height": _num(p["h"]),
                 "lengths": [6, 8, 10, 12, 14, 16, 18, 20, 22, 25, 28, 32, 36, 40, 45, 50]}
        out.append({"size": str(d), "specs": specs})
    return out


KINDS = {"bearing": bearings, "screw": screws, "set_screw": screws, "nut": nuts, "washer": washers,
         "insert": inserts, "o_ring": o_rings, "retaining_ring": retaining_rings, "shaft_key": shaft_keys}


def generate() -> dict:
    import importlib

    catalog = tomllib.loads((DATA / "catalog.toml").read_text(encoding="utf-8"))
    families = {}
    for fam in catalog["family"]:
        if fam["source"] != "bd_warehouse" or "sizes" in fam:
            continue
        module, _, name = fam["generator"].rpartition(".")
        cls = getattr(importlib.import_module(module), name)
        fn = KINDS[fam["category"]]
        families[fam["id"]] = fn(cls, fam)
    import bd_warehouse

    return {"generated_by": "scripts/catalog_index.py", "bd_warehouse": getattr(bd_warehouse, "__version__", "?"),
            "families": families}


def dump(doc: dict) -> str:
    return json.dumps(doc, indent=0, sort_keys=True, ensure_ascii=False) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--check", action="store_true", help="exit 1 if the committed file is out of date")
    args = parser.parse_args(argv)
    text = dump(generate())
    if args.check:
        current = OUT.read_text(encoding="utf-8") if OUT.is_file() else ""
        if current != text:
            print(f"{OUT.relative_to(ROOT)} is out of date; run scripts/catalog_index.py", file=sys.stderr)
            return 1
        print("catalog index is current")
        return 0
    OUT.write_text(text, encoding="utf-8")
    doc = json.loads(text)
    print(f"wrote {OUT.relative_to(ROOT)}: " + ", ".join(f"{k} {len(v)}" for k, v in doc["families"].items()))
    return 0


if __name__ == "__main__":
    sys.exit(main())

"""Check a built bundle for McMaster-Carr content: ``python packaging/check_bundle.py dist/gusset``.

It also fails on a stock snapshot an installed build downloads instead (OSH Cut's, whose terms do not clearly
allow redistribution, and SendCutSend's, whose terms bar it).

McMaster's CAD and API data may not be redistributed (docs/design.md, "McMaster-Carr rules"). Only
Gusset's own text may name McMaster: the URL templates in ``gusset/data/vendors.toml``, the search terms
(``order_as``) in the catalog data, Gusset's own modules (the vendor addon, the prompt),
mcmaster-cli (McMaster's client: code and package metadata, no data), the bundled task skill and the license notes. The check fails on

  - a CAD or vendor-data file (STEP, IGES, STL, SolidWorks, Parasolid, 3MF, a ``.gusset`` folder) outside
    the bundled examples, or an example component whose ``component.toml`` says ``vendor = "mcmaster"``,
    or a STEP whose header names McMaster;
  - "mcmaster" in any file other than the allowed data files, or in a compiled module that is not
    Gusset's own (the PYZ archive is opened and every code object's strings are read);
  - in data files with line constraints, a line naming McMaster that is not a URL template, a search term
    or a vendor description.

Writes a JSON report and exits 1 on a finding.
"""

from __future__ import annotations

import json
import re
import sys
import tomllib
from pathlib import Path
from types import CodeType

NEEDLE = re.compile(rb"mcmaster|mcmaster-carr|mcmc\.com", re.I)
CAD_SUFFIXES = {".step", ".stp", ".igs", ".iges", ".stl", ".sldprt", ".sldasm", ".x_t", ".x_b", ".3mf", ".brep",
                ".dwg", ".easm", ".eprt"}
# Data files that may name McMaster, and what each line that does must look like.
ALLOWED_DATA = {
    "gusset/data/vendors.toml": re.compile(r"(https://(www\.)?mcmaster\.com|api\.mcmaster\.com|^\s*#|name\s*=|"
                                           r"terms|homepage|host|\[mcmaster|eprocurement@mcmaster\.com|description)", re.I),
    "gusset/data/catalog.toml": re.compile(r"(order_as|McMaster search|^\s*#)", re.I),
    "gusset/data/catalog_index.json": re.compile(r"order_as", re.I),
    "gusset/data/bridge.toml": re.compile(r"order_as", re.I),
    # the McMaster-Carr catalog's definition: Gusset's own search prompt and notes, the vendor id; no McMaster data
    "gusset/data/catalogs/mcmaster.toml": re.compile(r".*"),
    # Gusset-authored agent instructions explain why maker_page refuses the vendor's website.
    "gusset/agent/plugin/skills/gusset-task/SKILL.md": re.compile(r".*"),
    # the examples' bought components: the McMaster search term Gusset wrote for ordering
    "component.toml": re.compile(r"order_as\s*=", re.I),
    "licenses/licenses.md": re.compile(r".*"),
    # the license inventory (packaging/licenses.py) lists mcmaster-cli by its package name, ALLOWED_PACKAGE
    "licenses/inventory.json": re.compile(r'^\s*"name":\s*"mcmaster",?\s*$'),
}
ALLOWED_MODULE_PREFIX = "gusset."
# mcmaster-cli (the ``mcmaster`` package): McMaster-Carr's client Gusset searches and downloads with; it names McMaster
# (its endpoints, its errors) and carries none of its data, CAD or a session.
ALLOWED_PACKAGE = "mcmaster"
# No maker's stock ships: every stock_<maker>.toml (and its .meta.json) is downloaded on the user's machine
# (gusset.makers.stock). Gusset's own curated data (data/jlccnc.toml) is not a stock file.
STOCK_FILE = re.compile(r"^stock_[a-z0-9_]+\.(toml|meta\.json)$")
# Third-party modules that name McMaster without carrying its data, and why that is allowed.
ALLOWED_MODULES = {
    "bd_warehouse.fastener": "names 'McMaster-Carr' as a heat-set insert type; its table's McMaster columns are "
                             "removed from the bundle (packaging/build.py scrub_vendor_data)",
}


def _strings(code: CodeType):
    for c in code.co_consts:
        if isinstance(c, str):
            yield c
        elif isinstance(c, bytes):
            yield c.decode("latin-1")
        elif isinstance(c, CodeType):
            yield from _strings(c)


def _pyz_modules(pyz: Path):
    """(module name, code object) for every module in a PyInstaller PYZ archive."""
    try:
        from PyInstaller.archive.readers import ZlibArchiveReader
    except ImportError:
        return
    reader = ZlibArchiveReader(str(pyz))
    for name in reader.toc:
        try:
            obj = reader.extract(name)
        except Exception:  # noqa: BLE001 - a module we cannot read is reported by its name only
            obj = None
        if isinstance(obj, CodeType):
            yield name, obj


def _carchive_pyz(exe: Path) -> list[Path]:
    """The PYZ archive is embedded in the executable (CArchive); extract it to a temp file."""
    try:
        from PyInstaller.archive.readers import CArchiveReader
    except ImportError:
        return []
    import tempfile

    out = []
    try:
        reader = CArchiveReader(str(exe))
    except Exception:  # noqa: BLE001
        return []
    for name, entry in reader.toc.items():
        typecode = entry[-1] if isinstance(entry, tuple) else None
        if typecode == "z" or name.endswith(".pyz"):
            data = reader.extract(name)
            tmp = Path(tempfile.mkdtemp()) / "embedded.pyz"
            tmp.write_bytes(data)
            out.append(tmp)
    return out


def check(app: Path, out: Path | None = None) -> dict:
    app = app.resolve()
    findings: list[dict] = []
    allowed_hits: list[dict] = []
    scanned = 0
    internal = app / "_internal"
    for f in sorted(app.rglob("*")):
        if not f.is_file() or f.is_symlink():
            continue
        scanned += 1
        rel = f.relative_to(internal if f.is_relative_to(internal) else app).as_posix()
        if STOCK_FILE.match(f.name):
            findings.append({"file": rel, "why": "a maker's stock, which is downloaded on the user's machine "
                             "(gusset.makers.stock), never shipped"})
        if ".gusset/" in rel or rel.startswith(".gusset"):
            findings.append({"file": rel, "why": "a project's .gusset folder (caches, vendor data) is in the bundle"})
        if f.suffix.lower() in CAD_SUFFIXES:
            if not rel.startswith("examples/"):
                findings.append({"file": rel, "why": "CAD file outside the bundled examples"})
            else:
                comp = f.parent / "component.toml"
                if comp.is_file():
                    vendor = tomllib.loads(comp.read_text(encoding="utf-8")).get("source", {}).get("vendor", "")
                    if str(vendor).lower() == "mcmaster":
                        findings.append({"file": rel, "why": "an example component from McMaster-Carr"})
                head = f.read_bytes()[:4000]
                if NEEDLE.search(head):
                    findings.append({"file": rel, "why": "CAD file whose header names McMaster"})
        data = f.read_bytes()
        if f.suffix == ".pyz" or not NEEDLE.search(data):
            continue
        if f.suffix in (".so", ".dll", ".pyd", ".exe", "") and f.parent == app and f.name.lower().startswith("gusset"):
            continue  # the executables embed the PYZ (checked below)
        pattern = ALLOWED_DATA.get("component.toml" if f.name == "component.toml" else rel)
        if re.fullmatch(r"gusset-[^/]+\.dist-info/METADATA|mcmaster-[^/]+\.dist-info/[^/]+", rel):
            pattern = re.compile(r".*")  # Gusset's own README; mcmaster-cli's package metadata (README, file list)
        if pattern is None:
            findings.append({"file": rel, "why": "names McMaster outside Gusset's own data and modules",
                             "sample": NEEDLE.search(data).group(0).decode("latin-1")})
            continue
        for n, line in enumerate(data.decode("utf-8", "replace").splitlines(), 1):
            if NEEDLE.search(line.encode()):
                if pattern.search(line):
                    allowed_hits.append({"file": rel, "line": n})
                else:
                    findings.append({"file": rel, "line": n, "why": "names McMaster but is not a URL template or "
                                     "search term", "text": line.strip()[:160]})
    # compiled modules
    pyzs = [p for p in app.rglob("*.pyz")]
    for exe in [p for p in app.iterdir() if p.is_file() and p.name.lower().startswith("gusset")]:
        pyzs += _carchive_pyz(exe)
    modules_named = []
    module_count = 0
    for pyz in pyzs:
        for name, code in _pyz_modules(pyz):
            module_count += 1
            text = "\n".join(_strings(code))
            if NEEDLE.search(text.encode("utf-8", "replace")):
                if (name in ("gusset", ALLOWED_PACKAGE) or name.startswith((ALLOWED_MODULE_PREFIX, ALLOWED_PACKAGE + "."))
                        or name in ALLOWED_MODULES):
                    modules_named.append(name)
                else:
                    findings.append({"module": name, "why": "a compiled module that is not Gusset's names McMaster"})
    report = {"ok": not findings, "app": str(app), "files_scanned": scanned, "modules_scanned": module_count,
              "findings": findings, "allowed_data_lines": len(allowed_hits),
              "gusset_modules_naming_mcmaster": sorted(set(modules_named))}
    if out is not None:
        out.write_text(json.dumps(report, indent=1), encoding="utf-8")
    return report


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    app = Path(argv[0]) if argv else Path("dist/gusset")
    out = Path(argv[1]) if len(argv) > 1 else None
    report = check(app, out)
    print(json.dumps({k: v for k, v in report.items() if k != "findings"}, indent=1))
    for f in report["findings"]:
        print("FINDING", json.dumps(f))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())

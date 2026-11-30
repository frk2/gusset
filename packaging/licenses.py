"""Collect the license texts the installed build ships: ``build/licenses/``.

    licenses/licenses.md                  docs/licenses.md (the inventory: component, license, notes)
    licenses/python-packages/<dist>/      every bundled Python distribution's own license files
    licenses/third-party/                 texts a wheel does not carry (Qt/PySide6 LGPL-3.0, OCCT LGPL-2.1 +
                                          exception, gmsh GPL-2.0+, FreeImage, GPL texts), from packaging/licenses
    licenses/python/LICENSE.txt           the Python runtime's license
    licenses/inventory.json               dist name, version, license expression, files (machine-readable)

Only distributions in gusset's runtime dependency closure are listed (no dev or packaging tools).
"""

from __future__ import annotations

import json
import re
import shutil
import sys
from importlib import metadata
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VENDORED = ROOT / "packaging" / "licenses"
# Packages the frozen build leaves out (see gusset.spec's excludes) although a dependency names them.
EXCLUDED = {"jedi", "parso", "prompt-toolkit", "pexpect", "ptyprocess", "pyinstaller", "pyinstaller-hooks-contrib",
            "altgraph", "setuptools", "packaging"}


def _norm(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def runtime_closure(root: str = "gusset") -> list[metadata.Distribution]:
    """gusset's runtime dependencies (markers evaluated for this platform, no extras)."""
    from packaging.markers import default_environment
    from packaging.requirements import Requirement

    env = default_environment()
    seen: dict[str, metadata.Distribution] = {}
    todo = [root]
    while todo:
        name = _norm(todo.pop())
        if name in seen or name in EXCLUDED:
            continue
        try:
            dist = metadata.distribution(name)
        except metadata.PackageNotFoundError:
            continue
        seen[name] = dist
        for req in dist.requires or []:
            r = Requirement(req)
            if r.marker is not None and not r.marker.evaluate({**env, "extra": ""}):
                continue
            todo.append(r.name)
    seen.pop("gusset", None)
    return sorted(seen.values(), key=lambda d: _norm(d.metadata["Name"]))


def license_of(dist: metadata.Distribution) -> str:
    md = dist.metadata
    expr = md.get("License-Expression")
    if expr:
        return expr
    lic = (md.get("License") or "").strip()
    if lic and len(lic) < 80 and "\n" not in lic:
        return lic
    classifiers = [c.split("::")[-1].strip() for c in md.get_all("Classifier") or [] if c.startswith("License ::")]
    return "; ".join(classifiers) or (lic.splitlines()[0][:80] if lic else "see files")


def license_files(dist: metadata.Distribution) -> list[Path]:
    out = []
    for f in dist.files or []:
        parts = [p.lower() for p in f.parts]
        if not parts[0].endswith(".dist-info"):
            continue
        name = parts[-1]
        if "licenses" in parts or re.match(r"(licen[cs]e|copying|notice|authors)", name):
            p = Path(f.locate())
            if p.is_file():
                out.append(p)
    return out


def collect(dest: Path) -> dict:
    if dest.exists():
        shutil.rmtree(dest)
    (dest / "python-packages").mkdir(parents=True)
    shutil.copy2(ROOT / "docs" / "licenses.md", dest / "licenses.md")
    shutil.copytree(VENDORED, dest / "third-party")
    inventory = []
    for dist in runtime_closure():
        name = dist.metadata["Name"]
        files = license_files(dist)
        target = dest / "python-packages" / f"{_norm(name)}-{dist.version}"
        target.mkdir()
        for f in files:
            shutil.copy2(f, target / f.name)
        if not files:
            (target / "README.txt").write_text(
                f"{name} {dist.version} ships no license file in its wheel. License: {license_of(dist)}.\n"
                "See ../../licenses.md and ../../third-party/ for the full text.\n", encoding="utf-8")
        inventory.append({"name": name, "version": dist.version, "license": license_of(dist),
                          "files": [f.name for f in files]})
    py_license = next((p for p in (Path(sys.base_prefix) / "LICENSE.txt",
                                   Path(sys.base_prefix) / "lib" / f"python{sys.version_info.major}.{sys.version_info.minor}"
                                   / "LICENSE.txt") if p.is_file()), None)
    if py_license:
        (dest / "python").mkdir()
        shutil.copy2(py_license, dest / "python" / "LICENSE.txt")
    report = {"python": sys.version.split()[0], "packages": inventory}
    (dest / "inventory.json").write_text(json.dumps(report, indent=1), encoding="utf-8")
    return report


def main() -> int:
    dest = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "build" / "licenses"
    report = collect(dest)
    for p in report["packages"]:
        print(f"{p['name']:28} {p['version']:14} {p['license']}")
    print(f"{len(report['packages'])} packages -> {dest}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

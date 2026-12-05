"""Collect the license texts the installed build ships: ``build/licenses/``.

    licenses/LICENSE                      Gusset's own license (GPL-3.0-or-later)
    licenses/licenses.md                  docs/licenses.md (the inventory: component, license, notes)
    licenses/source/                      the corresponding source the GPL asks for: Gusset at this commit
                                          (git archive) and gmsh's release tarball; the diff of the OCCT build
                                          against OCCT V8_0_1 (packaging/source/, LGPL-2.1 §2)
    licenses/python-packages/<dist>/      every bundled Python distribution's own license files
    licenses/third-party/                 texts a wheel does not carry (Qt/PySide6 LGPL-3.0, OCCT LGPL-2.1 +
                                          exception, gmsh GPL-2.0+, FreeImage, GPL texts), from packaging/licenses
    licenses/python/LICENSE.txt           the Python runtime's license
    licenses/inventory.json               dist name, version, license expression, files (machine-readable)

Only distributions in gusset's runtime dependency closure are listed (no dev or packaging tools).
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import subprocess
import sys
import urllib.request
from importlib import metadata
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VENDORED = ROOT / "packaging" / "licenses"
# Packages the frozen build leaves out (see gusset.spec's excludes) although a dependency names them.
GMSH_SOURCE = ("https://gmsh.info/src/gmsh-4.15.2-source.tgz",
               "be3f66f225d27ba9fa014f07e83169285da8a051b0e8ab7103d88066b39bdd3e")
OCCT_PATCH = ROOT / "packaging" / "source" / "occt-8.0.1-frk2.4d097e1.patch"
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


def _gmsh_source(cache: Path) -> Path:
    """gmsh's source release (GPL-2.0-or-later: the installers carry the source of the gmsh they ship),
    downloaded once into build/cache and checked against its pinned SHA-256."""
    import gmsh

    url, sha = GMSH_SOURCE
    if gmsh.__version__ not in url:
        raise SystemExit(f"licenses: gmsh is {gmsh.__version__}; update GMSH_SOURCE in packaging/licenses.py")
    path = cache / url.rsplit("/", 1)[1]
    if not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != sha:
        cache.mkdir(parents=True, exist_ok=True)
        req = urllib.request.Request(url, headers={"User-Agent": "gusset-build"})
        path.write_bytes(urllib.request.urlopen(req, timeout=300).read())
    if hashlib.sha256(path.read_bytes()).hexdigest() != sha:
        raise SystemExit(f"licenses: {url} does not match its pinned SHA-256")
    return path


def _occt_patch() -> Path:
    """The diff of the bundled OCCT against OCCT V8_0_1, named for the OCP wheel version it was built into."""
    version = metadata.version("cadquery-ocp-novtk")
    if not OCCT_PATCH.stem.endswith(version.split("+")[-1]):
        raise SystemExit(f"licenses: cadquery-ocp-novtk is {version}; update OCCT_PATCH in packaging/licenses.py")
    return OCCT_PATCH


def _gusset_source(dest: Path) -> Path:
    """Gusset's own source at the commit being built (``git archive``)."""
    from gusset import __version__

    out = dest / f"gusset-{__version__}-source.tar.gz"
    subprocess.run(["git", "archive", "--format=tar.gz", f"--prefix=gusset-{__version__}/", "-o", str(out), "HEAD"],
                   cwd=ROOT, check=True)
    return out


def collect(dest: Path, sources: bool = True) -> dict:
    if dest.exists():
        shutil.rmtree(dest)
    (dest / "python-packages").mkdir(parents=True)
    shutil.copy2(ROOT / "LICENSE", dest / "LICENSE")
    shutil.copy2(ROOT / "docs" / "licenses.md", dest / "licenses.md")
    if sources:
        (dest / "source").mkdir()
        shutil.copy2(_gmsh_source(ROOT / "build" / "cache"), dest / "source")
        _gusset_source(dest / "source")
        shutil.copy2(_occt_patch(), dest / "source")
        (dest / "source" / "README.txt").write_text(
            "Corresponding source for this build of Gusset (GPL-3.0-or-later; a combined work with gmsh, "
            "GPL-2.0-or-later):\n"
            "  gusset-<version>-source.tar.gz   Gusset at the commit this build was made from\n"
            "  gmsh-<version>-source.tgz        gmsh, as released at https://gmsh.info\n"
            f"  {OCCT_PATCH.name}   the changes of this build's Open CASCADE (LGPL-2.1) to OCCT's\n"
            "                                   V8_0_1 tag (github.com/Open-Cascade-SAS/OCCT); built source at\n"
            "                                   github.com/frk2/OCCT, release ocp-8.0.1.1.0-frk2.4d097e1\n"
            "Qt, PySide6 and the other libraries are unmodified releases; licenses.md says where their source is.\n",
            encoding="utf-8")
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

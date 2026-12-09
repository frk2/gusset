"""Build Gusset's installed (frozen) app: ``dist/gusset/``.

    uv sync --locked --group package
    uv run --group package python packaging/build.py            # build, trim, report, check
    uv run --group package python packaging/build.py --check    # only the reports and the bundle check

Steps:
  1. license texts -> build/licenses (packaging/licenses.py), and on Windows the version resource
  2. PyInstaller onedir from packaging/gusset.spec
  3. trim what the app never loads: Qt translations other than English, the PySide6 type stubs, Qt's
     QML and Qt Quick plugin folders, Python test packages (debug symbols are stripped on Linux by
     PyInstaller's strip=True)
  4. dist/size-report.json and .md (the total and the largest folders and files)
  5. the bundle check (packaging/check_bundle.py): no McMaster CAD or data
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from gusset import __version__  # noqa: E402

BUILD = ROOT / "build"
DIST = ROOT / "dist"
APP = DIST / "gusset"

# Removed after PyInstaller: never loaded by Gusset (an English UI; no QML of its own). Qt WebEngine's
# page locales (qtwebengine_locales) stay: Chromium picks the user's locale for its own page strings.
_QM = ["qt_*.qm", "qtbase_*.qm", "qt_help_*.qm", "assistant_*.qm", "designer_*.qm", "linguist_*.qm",
       "qtdeclarative_*.qm", "qtmultimedia_*.qm", "qtconnectivity_*.qm", "qtlocation_*.qm", "qtserialport_*.qm",
       "qtwebsockets_*.qm", "qtwebengine_[a-df-z]*.qm"]
TRIM_GLOBS = [
    # Qt's translations: Linux wheels keep them in PySide6/Qt/translations, Windows wheels in PySide6/translations
    *(f"**/PySide6/Qt/translations/{q}" for q in _QM),
    *(f"**/PySide6/translations/{q}" for q in _QM),
    "**/*.debug.pak",          # Windows: Chromium's debug resource paks (76 MB), never loaded by a release build
    "**/PySide6/opengl32sw.dll",  # Windows: Qt's software-GL fallback; the OCCT viewer uses the system OpenGL
    "**/*.pyi",
    "**/numpy/*/tests",
    "**/scipy/*/tests",
    "**/scipy/*/*/tests",
    "**/sklearn/*/tests",
    "**/sympy/*/tests",
    # the editable install's record of the build machine's checkout path (nothing reads it in a frozen app; a
    # checkout folder named after McMaster would fail the bundle check)
    "**/gusset-*.dist-info/direct_url.json",
]
KEEP_SUFFIXES = ("_en.qm",)


def version_info_file(path: Path) -> None:
    """The Windows version resource of Gusset.exe and gusset-cli.exe."""
    nums = [int(x) for x in (__version__.split(".") + ["0", "0", "0"])[:4] if x.isdigit()]
    while len(nums) < 4:
        nums.append(0)
    tup = tuple(nums)
    path.write_text(f"""VSVersionInfo(
  ffi=FixedFileInfo(filevers={tup}, prodvers={tup}, mask=0x3f, flags=0x0, OS=0x40004, fileType=0x1,
                    subtype=0x0, date=(0, 0)),
  kids=[
    StringFileInfo([StringTable('040904B0', [
      StringStruct('CompanyName', 'Gusset'),
      StringStruct('FileDescription', 'Gusset - agent-first CAD'),
      StringStruct('FileVersion', '{__version__}'),
      StringStruct('InternalName', 'Gusset'),
      StringStruct('OriginalFilename', 'Gusset.exe'),
      StringStruct('ProductName', 'Gusset'),
      StringStruct('ProductVersion', '{__version__}')])]),
    VarFileInfo([VarStruct('Translation', [1033, 1200])])
  ]
)
""", encoding="utf-8")


def stage_examples(dest: Path) -> list[str]:
    """The examples as committed (``git ls-files``): never a local ``.gusset`` cache, an export, a task record
    made while trying an example, or a git-ignored vendor model."""
    if dest.exists():
        shutil.rmtree(dest)
    try:
        files = subprocess.run(["git", "ls-files", "examples"], cwd=ROOT, capture_output=True, text=True,
                               check=True).stdout.split("\n")
    except (OSError, subprocess.CalledProcessError):
        files = [str(p.relative_to(ROOT)) for p in (ROOT / "examples").rglob("*")
                 if p.is_file() and ".gusset" not in p.parts and "__pycache__" not in p.parts
                 and p.relative_to(ROOT / "examples").parts[1:2] not in (("tasks",), ("exports",))]
    out = []
    for rel in filter(None, files):
        src = ROOT / rel
        target = dest / Path(rel).relative_to("examples")
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, target)
        out.append(rel)
    return out


def trim(app: Path) -> dict[str, int]:
    removed = {"files": 0, "bytes": 0}
    for pattern in TRIM_GLOBS:
        for p in app.glob(pattern):
            if p.name.endswith(KEEP_SUFFIXES):
                continue
            size = sum(f.stat().st_size for f in p.rglob("*") if f.is_file()) if p.is_dir() else p.stat().st_size
            if p.is_dir():
                shutil.rmtree(p)
            else:
                p.unlink()
            removed["files"] += 1
            removed["bytes"] += size
    return removed


# Qt plugin folders Gusset never loads (QML tooling, geolocation, printing, 3D scene loaders, ...).
DROP_QT_PLUGINS = ["qmltooling", "position", "printsupport", "generic", "sceneparsers", "renderers",
                   "geometryloaders", "sqldrivers", "multimedia", "texttospeech", "sensors", "canbus",
                   "assetimporters", "renderplugins", "designer", "scxmldatamodel", "webview"]
# Chromium page-string locales kept for Qt WebEngine (catalog browser, McMaster's session): English (Chromium falls back to en-US).
KEEP_WEBENGINE_LOCALES = {"en-US.pak", "en-GB.pak"}


def _is_binary(p: Path) -> bool:
    if p.suffix.lower() in (".dll", ".pyd", ".exe"):
        return True
    try:
        with p.open("rb") as f:
            return f.read(4) == b"\x7fELF"
    except OSError:
        return False


def _qt_lib(p: Path) -> bool:
    n = p.name
    return (n.startswith("libQt6") and ".so" in n) or (n.startswith("Qt6") and n.endswith(".dll"))


def prune_qt(app: Path) -> dict[str, int]:
    """Drop Qt's QML modules, unused plugin folders, the devtools pak and extra Chromium locales, then
    every Qt library that nothing left in the bundle links to (PyInstaller's Qt hooks collect the QML
    plugins' libraries: Qt Quick 3D, Controls, Charts, ...)."""
    from PyInstaller.depend.bindepend import get_imports

    removed = {"files": 0, "bytes": 0}

    def drop(p: Path) -> None:
        size = tree_size(p)
        shutil.rmtree(p) if p.is_dir() else p.unlink()
        removed["files"] += 1
        removed["bytes"] += size

    pyside = app / "_internal" / "PySide6"
    qt = pyside / "Qt"
    for d in (qt / "qml", pyside / "qml"):
        if d.is_dir():
            drop(d)
    for root in (qt / "plugins", pyside / "plugins"):
        for name in DROP_QT_PLUGINS:
            if (root / name).is_dir():
                drop(root / name)
    for loc_dir in (qt / "translations" / "qtwebengine_locales", pyside / "translations" / "qtwebengine_locales"):
        if loc_dir.is_dir():
            for pak in loc_dir.glob("*.pak"):
                if pak.name not in KEEP_WEBENGINE_LOCALES:
                    drop(pak)
    for pak in app.rglob("qtwebengine_devtools_resources.pak"):
        drop(pak)

    binaries = [p for p in app.rglob("*") if p.is_file() and not p.is_symlink() and _is_binary(p)]
    candidates = {p.name.lower(): p for p in binaries if _qt_lib(p)}
    todo = [p for p in binaries if not _qt_lib(p)]
    reached: set[str] = set()
    while todo:
        b = todo.pop()
        try:
            imports = get_imports(str(b))
        except Exception:  # noqa: BLE001 - an unreadable binary keeps everything it might need
            continue
        for imp in imports:
            name = Path(imp[0] if isinstance(imp, tuple) else imp).name.lower()
            if name in candidates and name not in reached:
                reached.add(name)
                todo.append(candidates[name])
    for name, p in candidates.items():
        if name not in reached:
            drop(p)
    for link in [p for p in app.rglob("*") if p.is_symlink() and not p.exists()]:
        link.unlink()  # PyInstaller's top-level links to the libraries removed above
        removed["files"] += 1
    return removed


def scrub_vendor_data(app: Path) -> list[str]:
    """bd_warehouse's heat-set insert table carries McMaster-Carr part numbers and dimensions next to
    other makers'. Gusset uses the CNC Kitchen sizes only, and McMaster's data is not redistributed in
    a Gusset build, so the McMaster-Carr columns are removed from the bundled copy."""
    import csv
    import io

    done = []
    for p in app.rglob("heatset_nut_parameters.csv"):
        rows = list(csv.reader(io.StringIO(p.read_text(encoding="utf-8"))))
        if not rows:
            continue
        keep = [i for i, h in enumerate(rows[0]) if not h.lower().startswith("mcmaster")]
        buf = io.StringIO()
        writer = csv.writer(buf, lineterminator="\n")
        for row in rows:
            writer.writerow([row[i] for i in keep if i < len(row)])
        p.write_text(buf.getvalue(), encoding="utf-8")
        done.append(str(p.relative_to(app)))
    return done


def tree_size(p: Path) -> int:
    if p.is_file():
        return p.stat().st_size
    return sum(f.stat().st_size for f in p.rglob("*") if f.is_file() and not f.is_symlink())


def size_report(app: Path, out: Path) -> dict:
    total = tree_size(app)
    internal = app / "_internal"
    folders = []
    for p in [*internal.iterdir(), *(internal / "PySide6").glob("*"), *(internal / "PySide6" / "Qt").glob("*")]:
        if p.is_dir():
            folders.append((str(p.relative_to(app)), tree_size(p)))
    files = sorted(((str(f.relative_to(app)), f.stat().st_size) for f in app.rglob("*")
                    if f.is_file() and not f.is_symlink()), key=lambda t: -t[1])
    report = {"version": __version__, "platform": sys.platform, "total_bytes": total,
              "total_mb": round(total / 1e6, 1), "file_count": len(files),
              "largest_folders": [{"path": p, "mb": round(s / 1e6, 1)} for p, s in sorted(folders, key=lambda t: -t[1])[:20]],
              "largest_files": [{"path": p, "mb": round(s / 1e6, 1)} for p, s in files[:25]]}
    (out / "size-report.json").write_text(json.dumps(report, indent=1), encoding="utf-8")
    lines = [f"# Gusset {__version__} installed size ({sys.platform})", "",
             f"Total: **{report['total_mb']} MB** in {len(files)} files", "", "| largest folders | MB |", "|---|---|"]
    lines += [f"| {r['path']} | {r['mb']} |" for r in report["largest_folders"]]
    lines += ["", "| largest files | MB |", "|---|---|"] + [f"| {r['path']} | {r['mb']} |" for r in report["largest_files"]]
    (out / "size-report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return report


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--check", action="store_true", help="only the size report and the bundle check")
    p.add_argument("--trim-only", action="store_true", help="trim an existing dist/gusset again, then check")
    args = p.parse_args(argv)
    if not args.check and not args.trim_only:
        from licenses import collect  # packaging/licenses.py

        BUILD.mkdir(exist_ok=True)
        collect(BUILD / "licenses")
        stage_examples(BUILD / "examples")
        if sys.platform == "win32":
            version_info_file(BUILD / "version_info.txt")
        env = dict(os.environ, GUSSET_BUILD_DIR=str(BUILD))
        subprocess.run([sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--distpath", str(DIST),
                        "--workpath", str(BUILD / "pyinstaller"), str(ROOT / "packaging" / "gusset.spec")],
                       check=True, env=env, cwd=ROOT)
    if not args.check:
        removed = trim(APP)
        print(f"build: trimmed {removed['files']} paths, {removed['bytes'] / 1e6:.1f} MB")
        pruned = prune_qt(APP)
        print(f"build: pruned Qt {pruned['files']} paths, {pruned['bytes'] / 1e6:.1f} MB")
        print(f"build: removed McMaster-Carr columns from {scrub_vendor_data(APP)}")
    exe = APP / ("gusset-cli.exe" if sys.platform == "win32" else "gusset")
    started = subprocess.run([str(exe), "version"], capture_output=True, text=True, timeout=120)
    if started.returncode != 0 or __version__ not in started.stdout:
        print(started.stdout + started.stderr)
        raise SystemExit(f"build: the frozen app does not start ({exe} version)")
    print(f"build: {started.stdout.strip()} starts")
    report = size_report(APP, DIST)
    print(f"build: {APP} is {report['total_mb']} MB ({report['file_count']} files)")
    from check_bundle import check  # packaging/check_bundle.py

    result = check(APP, DIST / "bundle-check.json")
    print(f"build: bundle check {'PASS' if result['ok'] else 'FAIL'} ({result['files_scanned']} files)")
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    sys.exit(main())

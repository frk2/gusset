# PyInstaller spec for Gusset's installed build (onedir). Run it through packaging/build.py:
#
#     uv run --group package python packaging/build.py
#
# One folder, dist/gusset/, holds:
#   gusset (Linux) | Gusset.exe + gusset-cli.exe (Windows)   the app; "-m MODULE" runs a Gusset module
#   _internal/                                               Python, the libraries, Qt, OCCT, gmsh, data
#   _internal/examples/, _internal/licenses/                 the bundled examples and license texts
# The kernel worker, the MCP server and offscreen renders are the same executable with "-m"
# (packaging/entry.py, gusset/runtime.py). On Windows they use the console gusset-cli.exe.
# ruff: noqa
import os
import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, collect_dynamic_libs, collect_submodules, copy_metadata

ROOT = Path(SPECPATH).resolve().parent
BUILD = Path(os.environ.get("GUSSET_BUILD_DIR", ROOT / "build"))
WIN = sys.platform == "win32"

sys.path.insert(0, str(ROOT / "src"))
from gusset import __version__  # noqa: E402

hiddenimports = (
    collect_submodules("gusset", filter=lambda n: not n.startswith(("gusset.verify",)))
    + collect_submodules("build123d")
    + collect_submodules("bd_warehouse")
    + collect_submodules("skfem")
    + collect_submodules("OCP")
    + collect_submodules("ocp_gordon")
    + collect_submodules("ocpsvg")
    + collect_submodules("keyring.backends")
    # mcmaster-cli: Gusset imports it inside functions (vendors/mcmaster.py); its CLI (typer, rich) is not used
    + ["mcmaster", "mcmaster.api", "mcmaster.client", "mcmaster.models", "mcmaster.errors", "mcmaster._parse",
       "mcmaster._browse"]
    + ["gmsh", "PySide6.QtWebEngineWidgets", "PySide6.QtWebEngineCore", "PySide6.QtOpenGL",
       "PySide6.QtOpenGLWidgets", "PySide6.QtSvg"]
)

datas = [
    # no maker's stock ships (gusset.makers.stock downloads it on first use); the exclude keeps a stray
    # stock_<maker>.toml in a checkout's src/gusset/data out of the build, and check_bundle.py fails on one
    *collect_data_files("gusset", excludes=["**/__pycache__/**", "**/stock_*.toml", "**/stock_*.meta.json"]),
    *collect_data_files("build123d"),
    *collect_data_files("bd_warehouse"),
    *collect_data_files("bd_materials"),
    *collect_data_files("ocpsvg"),
    (str(BUILD / "examples"), "examples"),
    (str(BUILD / "licenses"), "licenses"),
]
for dist in ("gusset", "mcmaster", "httpx", "mcp", "keyring", "build123d", "bd_warehouse", "pydantic", "anyio", "httpx2",
             "jsonschema", "scikit-fem", "numpy", "scipy", "cryptography", "PySide6_Essentials", "shiboken6"):
    try:
        datas += copy_metadata(dist)
    except Exception as exc:  # noqa: BLE001
        print(f"spec: no metadata for {dist}: {exc}")

# Not used at run time by Gusset or the libraries it loads (checked against the import graph and the
# smoke test). Test runners, notebooks, GUI toolkits and the PySide6 Addons modules Gusset never imports.
excludes = [
    "tkinter", "_tkinter", "turtle", "pytest", "_pytest", "pytestqt", "ruff", "PyInstaller",
    "jedi", "parso", "matplotlib", "pandas", "IPython.terminal", "IPython.kernel", "ipykernel", "notebook",
    "prompt_toolkit", "pexpect", "ptyprocess",
    "PySide6.Qt3DAnimation", "PySide6.Qt3DCore", "PySide6.Qt3DExtras", "PySide6.Qt3DInput", "PySide6.Qt3DLogic",
    "PySide6.Qt3DRender", "PySide6.QtBluetooth", "PySide6.QtCharts", "PySide6.QtDataVisualization",
    "PySide6.QtDesigner", "PySide6.QtGraphs", "PySide6.QtGraphsWidgets", "PySide6.QtHelp", "PySide6.QtHttpServer",
    "PySide6.QtLocation", "PySide6.QtMultimedia", "PySide6.QtMultimediaWidgets", "PySide6.QtNetworkAuth",
    "PySide6.QtNfc", "PySide6.QtPdf", "PySide6.QtPdfWidgets", "PySide6.QtQuick3D", "PySide6.QtQuickControls2",
    "PySide6.QtQuickTest", "PySide6.QtQuickWidgets", "PySide6.QtRemoteObjects", "PySide6.QtScxml",
    "PySide6.QtSensors", "PySide6.QtSerialBus", "PySide6.QtSerialPort", "PySide6.QtSpatialAudio",
    "PySide6.QtSql", "PySide6.QtStateMachine", "PySide6.QtTest", "PySide6.QtTextToSpeech", "PySide6.QtUiTools",
    "PySide6.QtWebSockets", "PySide6.QtWebView", "PySide6.QtXml", "PySide6.QtCanvasPainter",
    "PySide6.QtLabsStyleKit", "PySide6.QtAsyncio", "PySide6.QtQmlFeatures", "PySide6.scripts",
]

a = Analysis(
    [str(ROOT / "packaging" / "entry.py")],
    pathex=[str(ROOT / "src")],
    binaries=collect_dynamic_libs("lib3mf"),  # loaded by path from its package folder (build123d's 3MF export)
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    runtime_hooks=[],
    excludes=excludes,
    noarchive=False,
    optimize=0,
)
# Linux: PyInstaller would also copy the build machine's system libraries (X11, xcb, GL, NSS, GTK, glib,
# PulseAudio, systemd, libstdc++, ...). The installed app uses the user's own instead: the .deb depends on
# their packages (packaging/linux/build_deb.py computes Depends from what the bundle links to), so the GPU
# driver's GL/EGL/X11 stack and the system's NSS are never shadowed by older copies. Only libraries from
# the Python wheels (Qt, OCCT, NumPy/SciPy, gmsh, ...) and Python itself are bundled.
if sys.platform.startswith("linux"):
    SYSTEM_DIRS = ("/lib/", "/lib64/", "/usr/lib/", "/usr/lib64/", "/usr/local/lib/")

    def from_system(entry) -> bool:
        dest, src = entry[0], entry[1]
        if os.path.basename(src).startswith("libpython") or "/python3" in src or "lib-dynload" in dest:
            return False  # Python itself and its extension modules, even from a system Python
        return src.startswith(SYSTEM_DIRS)

    system = [b for b in a.binaries if from_system(b)]
    a.binaries = [b for b in a.binaries if not from_system(b)]
    BUILD.mkdir(parents=True, exist_ok=True)
    (BUILD / "system-libs-left-out.txt").write_text("\n".join(sorted(f"{d}  <- {src}" for d, src, _ in system)) + "\n")
    print(f"spec: left out {len(system)} system libraries (see build/system-libs-left-out.txt)")

pyz = PYZ(a.pure)

icon = str(ROOT / "packaging" / "icons" / ("gusset.ico" if WIN else "gusset-256.png"))
version_file = str(BUILD / "version_info.txt") if WIN else None
strip = not WIN

app = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="Gusset" if WIN else "gusset",
    debug=False,
    strip=strip,
    upx=False,
    console=not WIN,
    icon=icon,
    version=version_file,
)
exes = [app]
if WIN:
    cli = EXE(
        pyz,
        a.scripts,
        [],
        exclude_binaries=True,
        name="gusset-cli",
        debug=False,
        strip=False,
        upx=False,
        console=True,
        icon=icon,
        version=version_file,
    )
    exes.append(cli)

coll = COLLECT(
    *exes,
    a.binaries,
    a.datas,
    strip=strip,
    upx=False,
    name="gusset",
)

"""Where Gusset runs: from a checkout (``uv run``) or from an installed, frozen build.

The installers ship a PyInstaller onedir build (``packaging/``). It has no Python
interpreter to run ``python -m ...``, so the frozen executables accept ``-m MODULE`` and
run that module instead (``packaging/entry.py``). Every child process Gusset starts (the
kernel worker, the MCP server the ``claude`` CLI launches, offscreen renders) is built with
``module_command`` so it works the same way in both.

On Windows the frozen build has two executables in one folder: ``Gusset.exe`` (the windowed
app, no console) and ``gusset-cli.exe`` (a console program with working stdin/stdout for
the worker and the MCP server). On Linux one ``gusset`` executable does both.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

from . import __version__

APP_NAME = "Gusset"
VERSION = __version__


def frozen() -> bool:
    """True inside an installed (PyInstaller) build."""
    return bool(getattr(sys, "frozen", False))


def install_dir() -> Path | None:
    """The folder holding the frozen executables, or None from a checkout."""
    return Path(sys.executable).resolve().parent if frozen() else None


def bundle_dir() -> Path | None:
    """The frozen build's data folder (PyInstaller's ``_internal``), or None from a checkout."""
    meipass = getattr(sys, "_MEIPASS", None)
    return Path(meipass) if frozen() and meipass else None


def cli_executable() -> str:
    """The executable that runs ``-m MODULE`` with working stdio: the console ``gusset-cli.exe``
    next to a windowed ``Gusset.exe`` on Windows, else the running executable (or Python)."""
    if frozen() and sys.platform == "win32":
        cli = Path(sys.executable).resolve().with_name("gusset-cli.exe")
        if cli.is_file():
            return str(cli)
    return sys.executable


def module_command(module: str, *args: str) -> list[str]:
    """The command that runs ``python -m module args`` here (also from a frozen build)."""
    return [cli_executable(), "-m", module, *args]


def child_env(env: dict[str, str] | None = None) -> dict[str, str]:
    """The environment for a Gusset child process: UTF-8 stdio and, from a checkout, ``src`` on
    ``PYTHONPATH`` so the child imports this Gusset. A frozen child imports from its own bundle,
    and Python variables of the user's own Python are dropped so they cannot leak into it."""
    env = dict(os.environ if env is None else env)
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUNBUFFERED"] = "1"
    if frozen():
        for key in ("PYTHONPATH", "PYTHONHOME", "PYTHONSTARTUP"):
            env.pop(key, None)
    else:
        src = str(Path(__file__).resolve().parents[1])
        env["PYTHONPATH"] = os.pathsep.join(p for p in (src, env.get("PYTHONPATH")) if p)
    return env


def resource_root() -> Path:
    """The folder holding ``examples/`` and ``licenses/``: the bundle when frozen, else the
    repository root."""
    b = bundle_dir()
    return b if b is not None else Path(__file__).resolve().parents[2]


def examples_dir() -> Path | None:
    d = resource_root() / "examples"
    return d if d.is_dir() else None


def example_projects() -> list[Path]:
    d = examples_dir()
    if d is None:
        return []
    return sorted(p for p in d.iterdir() if (p / "gusset.toml").is_file())


def licenses_dir() -> Path | None:
    for d in (resource_root() / "licenses", resource_root() / "docs"):
        if d.is_dir() and (d / "licenses.md").is_file():
            return d
    return None  # a checkout: docs/licenses.md (Gusset's own LICENSE is at the repository root)


def documents_dir() -> Path:
    """Where Gusset puts copies of the examples and new projects by default:
    ``~/Documents/Gusset`` (``GUSSET_DOCUMENTS`` overrides)."""
    override = os.environ.get("GUSSET_DOCUMENTS")
    if override:
        return Path(override)
    docs = Path.home() / "Documents"
    try:
        from PySide6.QtCore import QStandardPaths

        loc = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DocumentsLocation)
        if loc:
            docs = Path(loc)
    except Exception:
        pass
    return docs / APP_NAME


def copy_example(name: str, dest_root: Path | None = None) -> Path:
    """Copy the bundled example ``name`` to ``<documents>/examples/<name>`` (or the next free
    ``<name>-2`` ...) and return the copy. Installed examples are read-only, and a project
    writes its caches and history into its own folder."""
    import shutil

    src = next((p for p in example_projects() if p.name == name), None)
    if src is None:
        raise FileNotFoundError(f"no bundled example named {name!r}")
    base = (dest_root or documents_dir() / "examples")
    base.mkdir(parents=True, exist_ok=True)
    dest = base / name
    n = 2
    while dest.exists():
        dest = base / f"{name}-{n}"
        n += 1
    shutil.copytree(src, dest, ignore=shutil.ignore_patterns(".gusset", "__pycache__", "*.pyc"))
    return dest


# Variables a frozen build sets for itself (PyInstaller's bootloader and Qt run-time hook). They point
# at the bundle's own libraries and must not reach programs that are not Gusset: the ``claude`` CLI,
# the user's web browser, a file manager.
_FROZEN_VARS = ("QT_PLUGIN_PATH", "QML2_IMPORT_PATH", "QTWEBENGINEPROCESS_PATH", "QTWEBENGINE_RESOURCES_PATH",
                "QTWEBENGINE_LOCALES_PATH", "QT_QPA_PLATFORM_PLUGIN_PATH")


def external_env(env: dict[str, str] | None = None) -> dict[str, str]:
    """The environment for a program that is not part of Gusset. From a frozen build, the library
    search path is restored to what the user's session had (PyInstaller keeps it in ``*_ORIG``) and
    the bundle's Qt variables are dropped; from a checkout it is the environment unchanged."""
    env = dict(os.environ if env is None else env)
    if not frozen():
        return env
    bundle = str(bundle_dir() or "")
    for var in ("LD_LIBRARY_PATH", "LIBPATH", "DYLD_LIBRARY_PATH"):
        orig = env.pop(f"{var}_ORIG", None)
        if orig is not None:
            env[var] = orig
        elif var in env and bundle and bundle in env[var]:
            rest = [p for p in env[var].split(os.pathsep) if p and not p.startswith(bundle)]
            if rest:
                env[var] = os.pathsep.join(rest)
            else:
                env.pop(var)
    if sys.platform == "win32" and bundle and "PATH" in env:
        env["PATH"] = os.pathsep.join(p for p in env["PATH"].split(os.pathsep)
                                      if p and not os.path.normcase(p).startswith(os.path.normcase(bundle)))
    for var in _FROZEN_VARS:
        value = env.get(var, "")
        if value and (not bundle or bundle in value):
            env.pop(var)
    return env


def describe() -> dict[str, object]:
    """Where this build runs from and what it found (``gusset-cli -m gusset.runtime``)."""
    keys = ("LD_LIBRARY_PATH", "LD_LIBRARY_PATH_ORIG", "QT_PLUGIN_PATH", "QML2_IMPORT_PATH", "QT_QPA_PLATFORM",
            "QTWEBENGINE_CHROMIUM_FLAGS", "QTWEBENGINE_DISABLE_SANDBOX", "XDG_SESSION_TYPE", "WAYLAND_DISPLAY",
            "DISPLAY")
    return {"version": VERSION, "frozen": frozen(), "executable": sys.executable, "cli": cli_executable(),
            "bundle": str(bundle_dir()) if bundle_dir() else None, "resources": str(resource_root()),
            "examples": [p.name for p in example_projects()], "licenses": str(licenses_dir() or ""),
            "documents": str(documents_dir()), "env": {k: os.environ.get(k) for k in keys if k in os.environ}}


if __name__ == "__main__":
    import json

    print(json.dumps(describe(), indent=1))

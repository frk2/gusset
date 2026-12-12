"""A part's last build, reused while nothing it was built from has changed.

Opening a project runs every part script again; a mock tire with a 60-cut tread took 18 s of a swing arm's 26 s
open, the same tire every time. The kernel keeps each successful build of a part in the project's shared cache
folder (``<cache>/parts/``: its record, its BREP as the viewer reads it, and any extra BREP its build wrote, such as
a sheet part's flat pattern), and a later build of the same part reads it back instead of running the script, when
everything the build could depend on is the same:

- the key: the part's name and source, how it is built (``unmodified_import``), Gusset's own code and data (each
  file's size and time in the package: ``code_stamp``), the OCCT build, the maker data on this machine (downloaded
  stock, the makers the user added: ``data.stock_stamp``; the Homegrown machines), the project's settings and
  materials (``gusset.toml``, ``materials.toml``), and every other file of the project a part can read without
  importing it (the files beside ``assembly.py`` and under ``parts/`` that are not Python: a STEP it imports);
- recorded with the build and checked on reuse: the project's Python modules loaded when it ran (a helper it
  imports) and, for a modified bought part, its component's files.

Only a cache: a missing or broken entry is built again, the least recently used entries go past ``LIMIT``, and a
failed build is never kept. A reused build says so in the Status tab ("cached").
"""

from __future__ import annotations

import functools
import hashlib
import json
import os
import shutil
import sys
import time
from pathlib import Path
from typing import Any

from .diskcache import content_hash, occt_version, prune, read_json, write_json

DIR = "parts"
FORMAT = 1  # bump when what a build records, or how a part builds, changes outside Gusset's own files
LIMIT = 400  # builds kept per project
SKIP_DIRS = {".gusset", ".git", "__pycache__", "exports", "tasks", "components"}


@functools.cache
def code_stamp() -> str:
    """Gusset's own code and data as they are now: its version, and each file's path, size and time in the package (a
    checkout being edited; an installed build keeps its code in an archive, so its version and data files)."""
    from .. import __version__

    root = Path(__file__).resolve().parents[1]
    h = hashlib.blake2b(digest_size=16)
    h.update(f"{__version__}|{sys.executable}\n".encode())
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d != "__pycache__")
        for name in sorted(filenames):
            if name.endswith((".pyc", ".pyo")):
                continue
            path = Path(dirpath) / name
            try:
                st = path.stat()
            except OSError:
                continue
            h.update(f"{path.relative_to(root)}|{st.st_size}|{st.st_mtime_ns}\n".encode())
    h.update(occt_version().encode())
    return h.hexdigest()


def _stat(path: Path) -> list[Any]:
    try:
        st = path.stat()
        return [st.st_size, st.st_mtime_ns]
    except OSError:
        return [None, None]


def _hash(path: Path) -> str | None:
    try:
        return content_hash(path)
    except OSError:
        return None


def _data_files(folder: Path) -> list[list[Any]]:
    """The files under ``folder`` a part can read without importing them: every one that is not Python."""
    out = []
    if not folder.is_dir():
        return out
    for dirpath, dirnames, filenames in os.walk(folder):
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS and not d.startswith("."))
        for name in sorted(filenames):
            if name.endswith((".py", ".pyc")) or name.startswith("."):
                continue
            path = Path(dirpath) / name
            out.append([str(path.relative_to(folder)), *_stat(path)])
    return out


def _project_stamp(project) -> list[Any]:
    from ..makers.homegrown import shop_path
    from ..processes import data

    roots = [project.root] + ([project.overlay] if project.overlay is not None else [])
    stamp: list[Any] = [list(data.stock_stamp()), _stat(shop_path())]
    for root in roots:
        top = sorted(p for p in root.iterdir() if p.is_file() and not p.name.startswith(".")
                     and p.suffix not in (".py", ".pyc")) if root.is_dir() else []
        stamp.append([[p.name, *_stat(p)] for p in top])
        stamp.append(_data_files(root / "parts"))
        stamp.append([_hash(root / n) for n in ("gusset.toml", "materials.toml")])
    return stamp


def key(project, part, *, unmodified_import: bool = False) -> str | None:
    """The key of ``part``'s build now; None when its source cannot be read."""
    try:
        source = part.path.read_bytes()
    except OSError:
        return None
    payload = json.dumps([FORMAT, code_stamp(), part.name, hashlib.blake2b(source, digest_size=16).hexdigest(),
                          unmodified_import, _project_stamp(project)], default=str)
    return hashlib.blake2b(payload.encode(), digest_size=16).hexdigest()


def project_modules(project) -> list[Path]:
    """The project's own Python modules loaded now (a part's helpers), but not its parts and assembly. (A prefix test
    on each module's file, as given and resolved: resolving the files of every loaded module took a quarter second.)"""
    roots = {str(r) for d in [project.root] + ([project.overlay] if project.overlay is not None else [])
             for r in (Path(os.path.abspath(d)), Path(d).resolve())}
    prefixes = tuple(r.rstrip(os.sep) + os.sep for r in roots)
    out = set()
    for mod in list(sys.modules.values()):
        f = getattr(mod, "__file__", None)
        if f and os.path.abspath(f).startswith(prefixes):
            out.add(Path(f).resolve())
    return sorted(out)


def _deps(project, modules: list[Path], components: list[Path]) -> list[list[Any]]:
    """What a build read that its key does not cover: modules by content, a component's files by size and time."""
    deps: list[list[Any]] = [["module", str(p), _hash(p)] for p in modules]
    for folder in components:
        deps.append(["component", str(folder), _data_files(folder),
                     [_hash(p) for p in sorted(folder.glob("*.py"))] + [_hash(folder / "component.toml")]])
    return deps


def _deps_hold(deps: list[list[Any]]) -> bool:
    for dep in deps:
        if dep[0] == "module" and _hash(Path(dep[1])) != dep[2]:
            return False
        if dep[0] == "component":
            folder = Path(dep[1])
            now = [_hash(p) for p in sorted(folder.glob("*.py"))] + [_hash(folder / "component.toml")]
            if _data_files(folder) != dep[2] or now != dep[3]:
                return False
    return True


def _files_in(value: Any, folder: Path) -> list[str]:
    """Every string in ``value`` that names a file in ``folder`` (the BREPs a build wrote: its own, a flat pattern)."""
    if isinstance(value, dict):
        return [f for v in value.values() for f in _files_in(v, folder)]
    if isinstance(value, list):
        return [f for v in value for f in _files_in(v, folder)]
    if isinstance(value, str) and value.endswith(".brep"):
        p = Path(value)
        if p.parent == folder and p.is_file():
            return [value]
    return []


def _replace(value: Any, paths: dict[str, str]) -> Any:
    if isinstance(value, dict):
        return {k: _replace(v, paths) for k, v in value.items()}
    if isinstance(value, list):
        return [_replace(v, paths) for v in value]
    if isinstance(value, str):
        return paths.get(value, value)
    return value


def save(project, part, build_key: str, out: dict[str, Any], modules: list[Path], components: list[Path]) -> None:
    """Keep a successful build (``out``, whose BREPs are in the project's cache folder) under ``build_key``."""
    folder = project.shared_cache_dir / DIR
    try:
        folder.mkdir(parents=True, exist_ok=True)
        files = {}
        for i, f in enumerate(dict.fromkeys(_files_in(out, project.cache_dir))):
            stored = folder / f"{build_key}-{i}.brep"
            tmp = stored.with_suffix(f".{os.getpid()}.tmp")
            shutil.copyfile(f, tmp)
            os.replace(tmp, stored)
            files[f] = stored.name
        record = {k: v for k, v in out.items() if k not in ("seconds", "cached", "dfm_seconds")}
        write_json(folder / f"{build_key}.json", {"format": FORMAT, "out": record, "files": files,
                                                  "deps": _deps(project, modules, components)})
        prune(folder, LIMIT, group=lambda name: name[:32])
    except (OSError, TypeError, ValueError):
        pass  # only a cache


def load(project, part, build_key: str) -> tuple[dict[str, Any], Any] | None:
    """The kept build of ``part`` under ``build_key`` in this project's cache folder (its BREPs copied there), and its
    shape; None when there is none or what it read has changed."""
    from OCP.BRepTools import BRepTools

    from ..geometry import read_brep

    t0 = time.perf_counter()
    folder = project.shared_cache_dir / DIR
    entry = read_json(folder / f"{build_key}.json")
    if not isinstance(entry, dict) or entry.get("format") != FORMAT or not isinstance(entry.get("out"), dict):
        return None
    if not _deps_hold(entry.get("deps") or []):
        return None
    out = entry["out"]
    paths: dict[str, str] = {}
    try:
        for old, stored in (entry.get("files") or {}).items():
            target = project.cache_dir / Path(old).name
            target.parent.mkdir(parents=True, exist_ok=True)
            tmp = target.with_suffix(f".{os.getpid()}.tmp")
            shutil.copyfile(folder / stored, tmp)
            os.replace(tmp, target)
            os.utime(folder / stored)
            paths[old] = str(target)
        out = _replace(out, paths)
        brep = out.get("brep")
        if not brep or not Path(brep).is_file() or content_hash(brep) != out.get("brep_hash"):
            return None
        shape = read_brep(brep)
        BRepTools.Clean_s(shape)  # the viewer's triangles stay in the file; the kernel measures the bare shape
    except Exception:  # noqa: BLE001 - a broken entry: build it again
        return None
    out = {**out, "path": str(part.path), "cached": True, "seconds": round(time.perf_counter() - t0, 3)}
    return out, shape

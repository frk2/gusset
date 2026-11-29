"""My library: the user's own STEP parts and other vendors' parts, kept per user and dropped into
any project (a copy). Each entry is a component folder (``component.toml`` + ``model.step``)
with ``vendor`` = the vendor's name or "own" and ``cad_origin = "user_step"``.

McMaster's CAD never goes in: its terms allow a downloaded model only for deciding whether to buy,
never redistributed or made available elsewhere, so a McMaster component stays in the project it
was imported into (``add`` refuses it). Built-in catalog components need no library entry.
"""

from __future__ import annotations

import datetime as dt
import os
import shutil
import sys
import tomllib
from pathlib import Path
from typing import Any

from ..project import NAME_RE, load_component
from ..provenance import ProvenanceError
from . import component_file

ENV = "GUSSET_LIBRARY"
MCMASTER_REFUSAL = ("{name} is a McMaster-Carr download. McMaster's terms allow its CAD only for deciding "
                    "whether to buy: it may not be redistributed or made available elsewhere, so it stays in "
                    "this project's components/ and never goes into My library. Download it again from "
                    "McMaster for another project.")


class LibraryError(ValueError):
    pass


def library_dir() -> Path:
    """Linux: $XDG_DATA_HOME/gusset/library (~/.local/share/gusset/library); Windows:
    %APPDATA%\\Gusset\\library; macOS: ~/Library/Application Support/Gusset/library.
    ``GUSSET_LIBRARY`` overrides it (tests use a temporary folder)."""
    if os.environ.get(ENV):
        return Path(os.environ[ENV]).expanduser()
    if sys.platform == "win32":
        base = Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming")
        return base / "Gusset" / "library"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "Gusset" / "library"
    base = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")
    return base / "gusset" / "library"


def entries() -> list[dict[str, Any]]:
    """Every entry of My library with its provenance, spec and frame names (bad entries are
    listed with their error)."""
    root = library_dir()
    out = []
    if not root.is_dir():
        return out
    for path in sorted(p for p in root.iterdir() if p.is_dir() and not p.name.startswith(".")):
        comp = load_component(path)
        row: dict[str, Any] = {"name": path.name, "id": f"lib:{path.name}", "path": str(path)}
        if comp.error or comp.source is None:
            row["error"] = comp.error
        else:
            row.update(comp.source.to_dict())
            added = _added(path)
            if added:
                row["added"] = added
        out.append(row)
    return out


def _added(path: Path) -> str | None:
    try:
        return tomllib.loads((path / "component.toml").read_text(encoding="utf-8")).get("library_entry", {}).get("added")
    except (OSError, tomllib.TOMLDecodeError):
        return None


def get(name: str) -> Path:
    path = library_dir() / name
    if not (path / "component.toml").is_file():
        names = ", ".join(e["name"] for e in entries()) or "none"
        raise LibraryError(f"My library has no entry {name!r} (entries: {names})")
    return path


def check_addable(comp_dir: Path) -> dict[str, Any]:
    """The parsed component.toml of a project component that may go into My library; raises
    ``LibraryError`` for McMaster downloads and built-in catalog components."""
    comp = load_component(comp_dir)
    if comp.error or comp.source is None:
        raise LibraryError(f"{comp_dir.name}: {comp.error or 'no provenance'}")
    if comp.source.vendor == "mcmaster":
        raise LibraryError(MCMASTER_REFUSAL.format(name=comp_dir.name))
    if comp.source.library is not None:
        raise LibraryError(f"{comp_dir.name} is a built-in catalog component ({comp.source.library.generator}); it is "
                           "in every project's catalog already, so it needs no library entry")
    if not comp.model_path.is_file():
        raise LibraryError(f"{comp_dir.name} has no model.step")
    return tomllib.loads((comp_dir / "component.toml").read_text(encoding="utf-8"))


def add(comp_dir: Path, name: str | None = None, vendor: str | None = None, replace: bool = False) -> dict[str, Any]:
    """Copy a project component (its STEP, provenance, frames and spec) into My library."""
    doc = check_addable(comp_dir)
    name = name or comp_dir.name
    if not NAME_RE.match(name):
        raise LibraryError(f"invalid library entry name {name!r}")
    dest = library_dir() / name
    if dest.exists() and not replace:
        raise LibraryError(f"My library already has {name!r}; pass replace=True to replace it")
    src = dict(doc["source"])
    src["vendor"] = (vendor or src.get("vendor") or "own").strip().lower()
    if src["vendor"] == "mcmaster":
        raise LibraryError(MCMASTER_REFUSAL.format(name=comp_dir.name))
    src["cad_origin"] = "user_step"
    doc["source"] = src
    doc["library_entry"] = {"added": dt.date.today().isoformat(), "from_project_component": comp_dir.name}
    tmp = library_dir() / ".staging" / name  # checked under its own name, then moved in
    if tmp.exists():
        shutil.rmtree(tmp)
    tmp.mkdir(parents=True)
    shutil.copyfile(comp_dir / "model.step", tmp / "model.step")
    (tmp / "component.toml").write_text(component_file.render(doc), encoding="utf-8")
    check = load_component(tmp)
    if check.error:
        shutil.rmtree(tmp)
        raise LibraryError(check.error)
    if dest.exists():
        shutil.rmtree(dest)
    tmp.rename(dest)
    shutil.rmtree(library_dir() / ".staging", ignore_errors=True)
    return {"name": name, "id": f"lib:{name}", "path": str(dest), "vendor": src["vendor"]}


def remove(name: str) -> dict[str, Any]:
    path = get(name)
    shutil.rmtree(path)
    return {"removed": name}


def files_for_project(name: str) -> dict[str, bytes]:
    """The files a drop-in copies into a project: ``component.toml`` (without the library's own
    bookkeeping) and ``model.step``."""
    path = get(name)
    doc = tomllib.loads((path / "component.toml").read_text(encoding="utf-8"))
    doc.pop("library_entry", None)
    text = component_file.render(doc)
    try:
        from ..provenance import parse_bought

        parse_bought(tomllib.loads(text), where=f"My library/{name}/component.toml")
    except ProvenanceError as exc:
        raise LibraryError(str(exc)) from exc
    return {"component.toml": text.encode("utf-8"), "model.step": (path / "model.step").read_bytes()}


def search(query: str) -> list[dict[str, Any]]:
    """Library entries whose name, description, vendor or part number contain the query's words."""
    words = [w for w in query.lower().split() if len(w) > 1]
    out = []
    for e in entries():
        text = " ".join(str(e.get(k, "")) for k in ("name", "description", "vendor", "part_number")).lower()
        hits = sum(1 for w in words if w in text)
        if hits and not e.get("error"):
            out.append({**e, "hits": hits})
    return sorted(out, key=lambda e: -e["hits"])

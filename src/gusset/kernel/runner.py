"""Runs part scripts and builds components. Imported only inside the kernel worker."""

from __future__ import annotations

import contextlib
import importlib
import io
import sys
import time
import traceback
from pathlib import Path
from typing import Any

from ..geometry import metrics, read_step, write_brep
from ..project import ComponentDir, PartFile, Project, check_part_source, load_project
from ..provenance import MadePart, ProvenanceError

LOG_LIMIT = 8000


def _to_topods(value: Any, where: str):
    from OCP.TopoDS import TopoDS_Shape

    if value is None:
        raise ProvenanceError(f"{where}: `result` is not set")
    # build123d builders (BuildPart etc.) expose .part; shapes expose .wrapped.
    if not hasattr(value, "wrapped") and hasattr(value, "part"):
        value = value.part
    if hasattr(value, "wrapped"):
        value = value.wrapped
    if not isinstance(value, TopoDS_Shape) or value.IsNull():
        raise ProvenanceError(f"{where}: `result` must be a build123d shape, got {type(value).__name__}")
    return value


def _purge_project_modules(root: Path) -> None:
    root_s = str(root)
    for name, mod in list(sys.modules.items()):
        f = getattr(mod, "__file__", None)
        if f and str(Path(f).resolve()).startswith(root_s):
            del sys.modules[name]


def _short_traceback(exc: BaseException, path: Path) -> str:
    frames = [f for f in traceback.extract_tb(exc.__traceback__) if Path(f.filename) == path]
    lines = [f"  line {f.lineno}: {f.line}" for f in frames[-3:]]
    return "\n".join(lines)


def build_part(project: Project, part: PartFile) -> dict[str, Any]:
    where = f"parts/{part.name}.py"
    out: dict[str, Any] = {"name": part.name, "kind": "part", "path": str(part.path), "ok": False}
    t0 = time.perf_counter()
    log = io.StringIO()
    namespace: dict[str, Any] = {"__name__": f"gusset_part_{part.name}", "__file__": str(part.path)}
    try:
        source = part.path.read_text(encoding="utf-8")
        check_part_source(source, where=where)
        code = compile(source, str(part.path), "exec")
        with contextlib.redirect_stdout(log):
            exec(code, namespace)  # noqa: S102 - running the project's own part code is the point
        prov = namespace.get("PART")
        if not isinstance(prov, MadePart):
            raise ProvenanceError(f"{where}: PART must be made(process=...)")
        out["provenance"] = prov.to_dict()
        shape = _to_topods(namespace.get("result"), where)
        m = metrics(shape)
        brep = write_brep(shape, project.cache_dir / f"part-{part.name}.brep")
        out.update(ok=True, brep=str(brep), metrics=m)
        if not m["valid"]:
            out["warnings"] = ["shape is not a valid solid (BRepCheck failed)"]
    except ProvenanceError as exc:
        out["error"] = str(exc)
        out["error_kind"] = "provenance"
    except Exception as exc:  # the user's code can raise anything
        out["error"] = f"{where}: {type(exc).__name__}: {exc}"
        out["error_kind"] = "build"
        out["traceback"] = _short_traceback(exc, part.path)
    finally:
        prov = namespace.get("PART")
        if "provenance" not in out and isinstance(prov, MadePart):
            out["provenance"] = prov.to_dict()
        out["log"] = log.getvalue()[-LOG_LIMIT:]
        out["seconds"] = round(time.perf_counter() - t0, 3)
    return out


def _generate_library(source) -> Any:
    lib = source.library
    module_name, _, cls_name = lib.generator.rpartition(".")
    module = importlib.import_module(module_name)
    cls = getattr(module, cls_name, None)
    if cls is None:
        raise ProvenanceError(f"[library] generator {lib.generator} not found")
    return cls(size=lib.size, **lib.params)


def build_component(project: Project, comp: ComponentDir) -> dict[str, Any]:
    where = f"components/{comp.name}"
    out: dict[str, Any] = {"name": comp.name, "kind": "component", "path": str(comp.path), "ok": False}
    t0 = time.perf_counter()
    try:
        if comp.error or comp.source is None:
            out["error_kind"] = "provenance"
            raise ProvenanceError(comp.error or f"{where}: missing provenance")
        out["provenance"] = comp.source.to_dict()
        if comp.source.library is not None:
            shape = _to_topods(_generate_library(comp.source), where)
        else:
            shape = read_step(comp.model_path)
        m = metrics(shape)
        brep = write_brep(shape, project.cache_dir / f"component-{comp.name}.brep")
        out.update(ok=True, brep=str(brep), metrics=m)
    except ProvenanceError as exc:
        out["error"] = str(exc)
        out["error_kind"] = "provenance"
    except Exception as exc:
        out["error"] = f"{where}: {type(exc).__name__}: {exc}"
        out["error_kind"] = "build"
    out["seconds"] = round(time.perf_counter() - t0, 3)
    return out


def build_project(root: str, parts: list[str] | None = None, components: bool = True) -> dict[str, Any]:
    """Build the named parts (or all) and, optionally, all components."""
    project = load_project(root)
    sys_path_entry = str(project.root)
    if sys_path_entry not in sys.path:
        sys.path.insert(0, sys_path_entry)
    _purge_project_modules(project.root)
    wanted = None if parts is None else set(parts)
    items = []
    known = {p.name for p in project.parts}
    for name in sorted(wanted - known) if wanted else []:
        items.append({"name": name, "kind": "part", "ok": False, "error": f"no part named {name!r}"})
    for part in project.parts:
        if wanted is None or part.name in wanted:
            items.append(build_part(project, part))
    if components:
        for comp in project.components:
            items.append(build_component(project, comp))
    return {
        "project": {"name": project.name, "root": str(project.root), "units": project.units},
        "parts": [p.name for p in project.parts],
        "components": [c.name for c in project.components],
        "items": items,
    }

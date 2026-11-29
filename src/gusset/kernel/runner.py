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


def _check_builder(prov: MadePart, value: Any, where: str):
    """The process builder behind ``result``; raises ``BuilderError`` when there is none or
    when it does not match the declared process."""
    from ..processes.base import BuilderError, resolve_builder

    tag = prov.process.tag
    kind = type(prov.process).__name__
    builder = resolve_builder(value)
    if builder is None:
        got = "nothing" if value is None else type(value).__name__
        raise BuilderError(
            f"{where}: `result` must come from the {kind} builder (`b = PART.builder()` ... `result = b.part()`), "
            f"got {got}. Plain build123d is for inputs such as sketches, profiles and printed solids; a made "
            f"part's geometry comes from its process's builder so its {tag} DFM rules can run."
        )
    if type(builder.process) is not type(prov.process):
        raise BuilderError(
            f"{where}: `result` was built with the {type(builder.process).__name__} builder, but PART declares "
            f"{kind}; use PART.builder()"
        )
    if builder.process != prov.process:
        raise BuilderError(
            f"{where}: `result`'s builder was made for {builder.process!r}, not for PART's {prov.process!r}; "
            "use PART.builder()"
        )
    if value is not builder and not value.wrapped.IsSame(builder.part().wrapped):
        raise BuilderError(f"{where}: `result` is out of date; assign `result = b.part()` after the last operation")
    return builder


def run_part(project: Project, part: PartFile, log: io.StringIO | None = None) -> tuple[MadePart, Any, dict]:
    """Execute a part file; returns its provenance, its builder and its namespace."""
    where = f"parts/{part.name}.py"
    namespace: dict[str, Any] = {"__name__": f"gusset_part_{part.name}", "__file__": str(part.path)}
    source = part.path.read_text(encoding="utf-8")
    check_part_source(source, where=where)
    code = compile(source, str(part.path), "exec")
    with contextlib.redirect_stdout(log or io.StringIO()):
        exec(code, namespace)  # noqa: S102 - running the project's own part code is the point
    prov = namespace.get("PART")
    if not isinstance(prov, MadePart):
        raise ProvenanceError(f"{where}: PART must be made(process=...)")
    builder = _check_builder(prov, namespace.get("result"), where)
    return prov, builder, namespace


def build_part(project: Project, part: PartFile) -> dict[str, Any]:
    from ..processes.base import BuilderError, sort_findings, summarize

    where = f"parts/{part.name}.py"
    out: dict[str, Any] = {"name": part.name, "kind": "part", "path": str(part.path), "ok": False}
    t0 = time.perf_counter()
    log = io.StringIO()
    namespace: dict[str, Any] = {}
    try:
        source = part.path.read_text(encoding="utf-8")
        check_part_source(source, where=where)
        namespace = {"__name__": f"gusset_part_{part.name}", "__file__": str(part.path)}
        code = compile(source, str(part.path), "exec")
        with contextlib.redirect_stdout(log):
            exec(code, namespace)  # noqa: S102 - running the project's own part code is the point
        prov = namespace.get("PART")
        if not isinstance(prov, MadePart):
            raise ProvenanceError(f"{where}: PART must be made(process=...)")
        out["provenance"] = prov.to_dict()
        builder = _check_builder(prov, namespace.get("result"), where)
        shape_obj = builder.part()
        shape = _to_topods(shape_obj, where)
        m = metrics(shape)
        brep = write_brep(shape, project.cache_dir / f"part-{part.name}.brep")
        out.update(ok=True, brep=str(brep), metrics=m)
        if not m["valid"]:
            out["warnings"] = ["shape is not a valid solid (BRepCheck failed)"]
        t1 = time.perf_counter()
        try:
            findings = [f.to_dict(part.name, shape) for f in builder.dfm()]
            out["dfm"] = sort_findings(findings)
            out["dfm_summary"] = summarize(findings)
        except Exception as exc:  # a DFM bug must not hide the part
            out["dfm"] = []
            out["dfm_summary"] = {"errors": 0, "warnings": 0, "info": 0}
            out["dfm_error"] = f"DFM could not run: {type(exc).__name__}: {exc}"
        out["dfm_seconds"] = round(time.perf_counter() - t1, 3)
        try:
            out["process_info"] = builder.summary()
            out.update(builder.extras(project.cache_dir, part.name))
        except Exception as exc:
            out.setdefault("warnings", []).append(f"process summary failed: {type(exc).__name__}: {exc}")
    except BuilderError as exc:
        out["error"] = str(exc) if str(exc).startswith("parts/") else f"{where}: {exc}"
        out["error_kind"] = "builder"
        out["traceback"] = _short_traceback(exc, part.path)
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


def export_part(root: str, name: str, kind: str, out_dir: str | None = None) -> dict[str, Any]:
    """Build one part and write its export files of ``kind`` (``all`` for every kind)."""
    project = load_project(root)
    _prepare(project)
    part = next((p for p in project.parts if p.name == name), None)
    if part is None:
        raise ValueError(f"no part named {name!r}")
    _prov, builder, _ns = run_part(project, part)
    target = Path(out_dir) if out_dir else project.root / "exports"
    files = builder.export(kind, target, name)
    out = {"part": name, "kind": kind, "process": builder.process.kind, "kinds": list(builder.export_kinds),
           "files": [{"path": str(f), "name": f.name, "bytes": f.stat().st_size} for f in files]}
    if builder.process.kind == "sheet_metal":
        out["flat_size"] = list(builder.flat_size())
        out["bends"] = builder.bend_table()
    elif builder.process.kind == "tube":
        out["cut_length"] = round(builder.length, 3)
        out["bends"] = builder.bend_table()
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


def _prepare(project: Project) -> None:
    from ..processes import data

    data.set_project(project.root)  # the project's own materials.toml, if any
    sys_path_entry = str(project.root)
    if sys_path_entry not in sys.path:
        sys.path.insert(0, sys_path_entry)
    _purge_project_modules(project.root)


def build_project(root: str, parts: list[str] | None = None, components: bool = True) -> dict[str, Any]:
    """Build the named parts (or all) and, optionally, all components."""
    project = load_project(root)
    _prepare(project)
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

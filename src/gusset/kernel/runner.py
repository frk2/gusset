"""Runs part scripts and builds components. Imported only inside the kernel worker."""

from __future__ import annotations

import contextlib
import io
import json
import sys
import time
import traceback
from pathlib import Path
from typing import Any

from ..geometry import view_meshed, write_brep
from ..project import ComponentDir, PartFile, Project, check_part_source, load_project
from ..provenance import MadePart, MockPart, ModifiedPart, ProvenanceError
from . import events
from .diskcache import cached_metrics, content_hash

LOG_LIMIT = 8000
REBUILD_FILE = "rebuild.py"  # a STEP component's rebuild, next to its model.step
# A build with ``progress`` builds the sources that were quick last time first, and sends the app what it built so far
# (``_send_progress``: half a second or so for the assembly so far) before a part or component that took SLOW_SECONDS
# or more last time, or after PROGRESS_SECONDS of quicker builds since the start or the last snapshot: the viewport
# shows the model while a slow part still builds.
SLOW_SECONDS = 1.0
PROGRESS_SECONDS = 3.0
SECONDS_FILE = "build_seconds.json"  # each source's last build time, in the project's cache folder

# The last successful build of each source, per project: (item, TopoDS shape, named frames).
# The assembly solves against these, so rebuilding one part does not rebuild the others.
_BUILT: dict[str, dict[str, tuple[dict[str, Any], Any, dict[str, Any]]]] = {}
_SOLVED: dict[str, Any] = {}  # each project's last solved assembly (its ``drag_state``)
_DRAG: dict[str, Any] = {}  # the drag in progress: "drag" (assembly.drag.Drag)


def _remember(project: Project, item: dict[str, Any], shape, frames: dict[str, Any] | None) -> None:
    cache = _BUILT.setdefault(project.cache_key, {})
    if item.get("ok"):
        cache[item["name"]] = (item, shape, frames or {})
    elif item.get("missing_model"):
        cache[item["name"]] = (item, None, frames or {})  # placed from its frames, no shape
    else:
        cache[item["name"]] = (item, None, {})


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


def _write_view(project: Project, shape, stem: str, out: dict[str, Any]) -> dict[str, Any]:
    """Write a built shape's BREP for the viewer (with its mesh) and record it in ``out``: the file, its content
    hash (what the kernel's disk caches key on: ``diskcache``) and the shape's metrics, which are kept per hash
    (seconds for a big STEP component, the same on every open). ``out`` is ok from here on."""
    events.phase("meshing for the viewer")
    brep = write_brep(view_meshed(shape), project.cache_dir / f"{stem}.brep")
    brep_hash = content_hash(brep)
    m = cached_metrics(shape, brep_hash, project.shared_cache_dir)
    out.update(ok=True, brep=str(brep), brep_hash=brep_hash, metrics=m)
    return m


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
    """Execute a made part's file; returns its provenance, its builder and its namespace. A mock
    has no builder: ``MockError`` says so."""
    where = f"parts/{part.name}.py"
    namespace: dict[str, Any] = {"__name__": f"gusset_part_{part.name}", "__file__": str(part.path)}
    source = part.path.read_text(encoding="utf-8")
    check_part_source(source, where=where)
    code = compile(source, str(part.path), "exec")
    with contextlib.redirect_stdout(log or io.StringIO()), _bought_loader(project):
        exec(code, namespace)  # noqa: S102 - running the project's own part code is the point
    prov = namespace.get("PART")
    if isinstance(prov, MockPart):
        raise MockError(f"{where} is a mock part: it has no process, maker or manufacturing files until it is "
                        "locked down (lock_mock to a bought component, or rewrite it as made(by=..., process=...))")
    if not isinstance(prov, MadePart):
        raise ProvenanceError(f"{where}: PART must be made(by=..., process=...)")
    builder = _check_builder(prov, namespace.get("result"), where)
    return prov, builder, namespace


class MockError(ProvenanceError):
    """A mock part was asked for something only a made part has (a builder, DFM exports)."""


MOCK_FINDING = {
    "rule": "mock.undecided", "severity": "warning", "title": "Mock part not locked down",
    "refs": [],
}


def _build_mock(project: Project, part: PartFile, prov: MockPart, namespace: dict[str, Any],
                out: dict[str, Any], where: str):
    """A mock part's build: any build123d solid, at least one attach point, no DFM rules."""
    from ..assembly.library import part_frames

    shape = _to_topods(namespace.get("result"), where)
    frames = part_frames(namespace, where)
    if not frames:
        raise MockError(f"{where}: a mock part needs at least one attach point: name it in FRAMES = "
                        "{\"mount\": Location(...), ...} (where it meets the rest of the assembly)")
    out["frames"] = frames
    m = _write_view(project, shape, f"part-{part.name}", out)
    if not m["valid"]:
        out["warnings"] = ["shape is not a valid solid (BRepCheck failed)"]
    becomes = {"either": "a bought component or a made part", "bought": "a bought component"}.get(
        prov.becomes, f"a made {prov.becomes.replace('_', ' ')} part")
    finding = {**MOCK_FINDING, "message": (
        f"{part.name} is a mock: its source is not decided, so it has no maker, DFM rules or quote and the BOM lists "
        f"it as to be decided. Lock it down to {becomes} when it is chosen.")}
    out["dfm"] = [finding]
    out["dfm_summary"] = {"errors": 0, "warnings": 1, "info": 0}
    size = (m.get("bbox") or {}).get("size")
    out["process_info"] = {"mock": True, "becomes": prov.becomes, "attach": sorted(frames),
                           **({"size": size} if size else {}), **({"mass": prov.mass} if prov.mass else {})}
    return shape


def build_part(project: Project, part: PartFile, *, unmodified_import: bool = False,
               reuse: bool = False) -> dict[str, Any]:
    """Build a part. With ``reuse`` (a whole project's build: opening it, a rebuild of everything) read its last build
    back when nothing it was built from has changed (``partcache``), unless the Status tab's Verbose wants the
    script's debug records; a part named to build always runs, and a successful build is kept either way."""
    from . import partcache

    with events.step(f"part {part.name}"):
        build_key = partcache.key(project, part, unmodified_import=unmodified_import)
        reuse = reuse and build_key is not None and not events.verbose()
        kept = partcache.load(project, part, build_key) if reuse else None
        if kept is not None:
            out, shape = kept
            _remember(project, out, shape, out.get("frames"))
        else:
            _COMPONENTS_READ.clear()
            out = _build_part(project, part, unmodified_import=unmodified_import)
            if build_key and out.get("ok") and not out.get("dfm_error"):
                partcache.save(project, part, build_key, out, partcache.project_modules(project),
                               list(_COMPONENTS_READ))
    _report_item(out)
    return out


_COMPONENTS_READ: list[Path] = []  # the folders of the components the part being built loaded (``_bought_base``)


def _report_item(out: dict[str, Any]) -> None:
    """A row in the app's Status tab for a built part or component (``kernel/events``)."""
    if not events.attached():
        return
    kind, name, secs = out.get("kind", "part"), out.get("name"), out.get("seconds", 0)
    took = f"{secs * 1000:.0f} ms" if secs < 1 else f"{secs:.2f} s"
    printed = (out.get("log") or "").strip()
    if printed:
        lines = printed.count("\n") + 1
        events.log("info", f"{kind} {name} printed {lines} line{'s' if lines != 1 else ''}", printed, source="part")
    if out.get("missing_model"):
        events.log("warn", f"{kind} {name}: {out.get('error')}")
        return
    if not out.get("ok"):
        events.log("error", f"{kind} {name} failed after {took}: {out.get('error')}", out.get("traceback") or "")
        return
    bits = [f"{kind} {name} built in {took}"]
    prov = out.get("provenance") or {}
    if prov.get("tag"):
        maker = prov.get("maker_name") or prov.get("vendor")
        bits.append(prov["tag"] + (f" by {maker}" if maker else ""))
    if out.get("cached"):
        bits.append("cached")
    dfm = out.get("dfm_summary")
    if dfm is not None:
        counts = [_count(dfm[k], k[:-1]) for k in ("errors", "warnings") if dfm.get(k)]
        bits.append("DFM " + (", ".join(counts) if counts else "clean"))
    events.log("ok", " · ".join(bits))
    for warning in out.get("warnings") or []:
        events.log("warn", f"{kind} {name}: {warning}")
    if out.get("dfm_error"):
        events.log("error", f"{kind} {name}: {out['dfm_error']}")


def _count(n: int, noun: str) -> str:
    return f"{n} {noun}{'' if n == 1 else 's'}"


def _build_part(project: Project, part: PartFile, *, unmodified_import: bool = False) -> dict[str, Any]:
    from ..processes.base import BuilderError, sort_findings, summarize
    from ..processes.imported import OMIT_IMPORT_EDITS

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
        events.phase(f"running parts/{part.name}.py")
        with contextlib.redirect_stdout(log), _bought_loader(project):
            token = OMIT_IMPORT_EDITS.set(unmodified_import)
            try:
                exec(code, namespace)  # noqa: S102 - running the project's own part code is the point
            finally:
                OMIT_IMPORT_EDITS.reset(token)
        prov = namespace.get("PART")
        if isinstance(prov, MockPart):
            out["provenance"] = prov.to_dict()
            shape = _build_mock(project, part, prov, namespace, out, where)
            return out
        if not isinstance(prov, MadePart):
            raise ProvenanceError(f"{where}: PART must be made(by=..., process=...) or mock(...)")
        out["provenance"] = prov.to_dict()
        builder = _check_builder(prov, namespace.get("result"), where)
        imported = getattr(builder, "source", None)  # PART.imported: the STEP file the geometry comes from
        if isinstance(prov, ModifiedPart):  # a bought component machined to fit: what it is bought as
            out["provenance"]["modified"].update(bought=dict(getattr(builder, "bought", None) or {}))
        elif isinstance(imported, dict) and imported.get("file"):
            out["provenance"]["imported"] = imported["file"]
            geometry = imported.get("geometry") or {}
            out["provenance"]["geometry"] = geometry.get("source", "step")
            if geometry.get("rebuild"):
                out["provenance"]["rebuild"] = geometry["rebuild"]
        shape_obj = builder.part()
        shape = _to_topods(shape_obj, where)
        from ..assembly.library import part_frames

        frames = {**(getattr(builder, "base_frames", None) or {}), **part_frames(namespace, where)}
        out["frames"] = frames
        m = _write_view(project, shape, f"part-{part.name}", out)
        if not m["valid"]:
            out["warnings"] = ["shape is not a valid solid (BRepCheck failed)"]
        t1 = time.perf_counter()
        events.phase("DFM rules")
        try:
            findings = [f.to_dict(part.name, shape) for f in builder.dfm()]
            out["dfm"] = sort_findings(findings)
            out["dfm_summary"] = summarize(findings)
        except Exception as exc:  # a DFM bug must not hide the part
            out["dfm"] = []
            out["dfm_summary"] = {"errors": 0, "warnings": 0, "info": 0}
            out["dfm_error"] = f"DFM could not run: {type(exc).__name__}: {exc}"
        out["dfm_seconds"] = round(time.perf_counter() - t1, 3)
        events.phase("process summary and files")
        try:
            out["process_info"] = {**builder.summary(), **builder.tolerance_summary()}
            out.update(builder.extras(project.cache_dir, part.name))
        except Exception as exc:
            out.setdefault("warnings", []).append(f"process summary failed: {type(exc).__name__}: {exc}")
        try:
            out["threads"] = builder.cosmetic_threads() + list(getattr(builder, "base_threads", None) or [])
        except Exception:  # noqa: BLE001 - a thread is only drawn: one that cannot be found is left out
            out["threads"] = []
    except BuilderError as exc:
        out["error"] = str(exc) if str(exc).startswith("parts/") else f"{where}: {exc}"
        out["error_kind"] = "builder"
        out["traceback"] = _short_traceback(exc, part.path)
    except MockError as exc:
        out["error"] = str(exc)
        out["error_kind"] = "mock"
    except ProvenanceError as exc:
        out["error"] = str(exc)
        out["error_kind"] = "provenance"
    except Exception as exc:  # the user's code can raise anything
        out["error"] = f"{where}: {type(exc).__name__}: {exc}"
        out["error_kind"] = "build"
        out["traceback"] = _short_traceback(exc, part.path)
    finally:
        prov = namespace.get("PART")
        if "provenance" not in out and isinstance(prov, (MadePart, MockPart)):
            out["provenance"] = prov.to_dict()
        out["log"] = log.getvalue()[-LOG_LIMIT:]
        out["seconds"] = round(time.perf_counter() - t0, 3)
        _remember(project, out, shape if out.get("ok") else None, out.get("frames"))
    return out


def export_part(root: str, name: str, kind: str, out_dir: str | None = None) -> dict[str, Any]:
    """Build one part and write its export files of ``kind`` (``all`` for every kind)."""
    project = load_project(root)
    _prepare(project)
    part = next((p for p in project.parts if p.name == name), None)
    if part is None:
        raise ValueError(f"no part named {name!r}")
    target = Path(out_dir) if out_dir else project.root / "exports"
    mocked = _export_mock(project, part, kind, target)
    if mocked is not None:
        return mocked
    _prov, builder, _ns = run_part(project, part)
    files = builder.export(kind, target, name)
    out = {"part": name, "kind": kind, "process": builder.process.kind, "kinds": list(builder.export_kinds),
           "files": [{"path": str(f), "name": f.name, "bytes": f.stat().st_size} for f in files]}
    if builder.process.kind == "sheet_metal":
        if builder.flat_size():  # an imported bent part is not unfolded
            out["flat_size"] = list(builder.flat_size())
        out["bends"] = builder.bend_table()
    if not files:
        out["note"] = f"{name} has no {kind} file (an imported bent sheet part has no flat pattern: the maker unfolds it)"
    elif builder.process.kind == "tube":
        out["cut_length"] = round(builder.length, 3)
        out["bends"] = builder.bend_table()
    return out


def _export_mock(project: Project, part: PartFile, kind: str, target: Path) -> dict[str, Any] | None:
    """A mock exports only its STEP (to share the stand-in); None when the part is not a mock."""
    from ..geometry import write_step
    from ..project import part_header_kind

    if part_header_kind(part.path.read_text(encoding="utf-8")) != "mock":
        return None
    where = f"parts/{part.name}.py"
    if kind not in ("step", "all"):
        raise MockError(f"{where} is a mock part: it exports only its STEP until it is locked down (asked for "
                        f"{kind!r})")
    namespace: dict[str, Any] = {"__name__": f"gusset_part_{part.name}", "__file__": str(part.path)}
    with contextlib.redirect_stdout(io.StringIO()):
        exec(compile(part.path.read_text(encoding="utf-8"), str(part.path), "exec"), namespace)  # noqa: S102
    if not isinstance(namespace.get("PART"), MockPart):
        return None
    shape = _to_topods(namespace.get("result"), where)
    target.mkdir(parents=True, exist_ok=True)
    f = write_step(shape, target / f"{part.name}.step")
    return {"part": part.name, "kind": "step", "process": None, "mock": True, "kinds": ["step"],
            "files": [{"path": str(f), "name": f.name, "bytes": f.stat().st_size}],
            "note": "a mock exports only its STEP; lock it down for manufacturing files"}


class _MissingModel(Exception):
    pass


def _toml_frames(source) -> dict[str, dict[str, Any]]:
    """A component's [frames] and [datums] (a datum's frame carries ``"datum": True``)."""
    out = {k: {**v, "source": v.get("source") or "component.toml [frames]"} for k, v in source.frames.items()}
    out.update({k: {**v, "source": v.get("source") or "component.toml [datums]", "datum": True}
                for k, v in source.datums.items()})
    return out


def build_component(project: Project, comp: ComponentDir) -> dict[str, Any]:
    with events.step(f"component {comp.name}"):
        out = _build_component(project, comp)
    _report_item(out)
    return out


def _build_component(project: Project, comp: ComponentDir) -> dict[str, Any]:
    where = f"components/{comp.name}"
    out: dict[str, Any] = {"name": comp.name, "kind": "component", "path": str(comp.path), "ok": False}
    t0 = time.perf_counter()
    shape, frames = None, {}
    try:
        if comp.missing_model:
            # git-ignored vendor CAD that is not on this machine (a clone): not a build error
            out.update(missing_model=True, error_kind="missing_model", error=comp.error,
                       provenance=comp.source.to_dict(), frames=_toml_frames(comp.source))
            frames = out["frames"]
            raise _MissingModel()
        if comp.error or comp.source is None:
            out["error_kind"] = "provenance"
            raise ProvenanceError(comp.error or f"{where}: missing provenance")
        out["provenance"] = comp.source.to_dict()
        shape, frames, info = _component_shape(project, comp)
        out.update(info)
        if info.get("geometry") is not None:
            out["provenance"]["geometry"] = info["geometry"]["source"]
        _write_view(project, shape, f"component-{comp.name}", out)
        out["frames"] = frames
    except _MissingModel:
        pass
    except ProvenanceError as exc:
        out["error"] = str(exc)
        out["error_kind"] = "provenance"
    except Exception as exc:
        out["error"] = f"{where}: {type(exc).__name__}: {exc}"
        out["error_kind"] = "build"
    out["seconds"] = round(time.perf_counter() - t0, 3)
    _remember(project, out, shape if out.get("ok") else None, frames)
    return out


@contextlib.contextmanager
def _bought_loader(project: Project):
    """While a part file runs: a modified bought part (``PART = modified("<component>", ...)``) loads its bought
    component's solid and frames through this (``processes/modified.BASE_LOADER``)."""
    from ..processes.modified import BASE_LOADER

    token = BASE_LOADER.set(lambda name: _bought_base(project, name))
    try:
        yield
    finally:
        BASE_LOADER.reset(token)


def _bought_base(project: Project, name: str) -> dict[str, Any]:
    """A bought component's solid, frames and provenance, for a part that modifies it."""
    from ..processes.base import BuilderError

    comp = next((c for c in project.components if c.name == name), None)
    if comp is None:
        raise BuilderError(f"no bought component {name!r} in components/: a modified bought part starts from one the "
                           "project has (place or import it first)")
    _COMPONENTS_READ.append(comp.path)
    if comp.missing_model:
        raise BuilderError(f"components/{name}: {comp.error}")
    if comp.error or comp.source is None:
        raise BuilderError(comp.error or f"components/{name}: missing provenance")
    shape, frames, info = _component_shape(project, comp)
    return {"shape": shape, "frames": frames, "provenance": comp.source.to_dict(), "label": comp.source.label,
            "threads": info.get("threads") or []}


def _component_shape(project: Project, comp: ComponentDir) -> tuple[Any, dict[str, Any], dict[str, Any]]:
    """A bought component's shape and frames, and what its build records (``cached``, ``threads``, ``step``,
    ``geometry``)."""
    info: dict[str, Any] = {}
    if comp.source.library is not None:
        from ..catalog.build import build

        events.phase(f"generating {comp.source.library.generator.rsplit('.', 1)[-1]} {comp.source.library.size}")
        built = build(comp.source.library, project.shared_cache_dir)
        info.update(cached=built["cached"], threads=built["threads"])
        return built["shape"], {**built["frames"], **_toml_frames(comp.source)}, info
    from ..catalog.stepfile import load_step

    events.phase(f"reading {comp.model_path.name}")
    shape, step = load_step(comp.model_path, project.shared_cache_dir)
    info["step"] = step
    shape, geometry = _component_rebuild(project, comp, shape)
    if geometry is not None:
        info["geometry"] = geometry
    return shape, _toml_frames(comp.source), info


def _component_rebuild(project: Project, comp: ComponentDir, shape):
    """A STEP component's ``rebuild.py`` (its ``rebuild()`` makes the same solid from first principles in the
    STEP's coordinates): the rebuilt shape when it matches ``model.step`` (``processes/rebuild.py``), else the
    STEP; and the comparison, or None when there is no rebuild."""
    path = comp.path / REBUILD_FILE
    if not path.is_file():
        return shape, None
    from build123d import Shape

    from ..processes.rebuild import choose

    step = Shape.cast(shape)
    if comp.source.geometry_use == "step":
        return shape, {"source": "step", "rebuild": "kept", "chosen": True,
                       "reason": "switched back to the STEP ([geometry] use = \"step\")"}

    def rebuild():
        namespace = {"__name__": f"gusset_rebuild_{comp.name}", "__file__": str(path)}
        exec(compile(path.read_text(encoding="utf-8"), str(path), "exec"), namespace)  # noqa: S102 - the kernel
        fn = namespace.get("rebuild")
        if not callable(fn):
            raise ValueError(f"{REBUILD_FILE} defines no rebuild() function")
        return fn()

    if len(step.solids()) == 1:
        step = step.solids()[0]
    chosen, record = choose(step, rebuild, "rebuild", cache_dir=project.shared_cache_dir)
    return (chosen.wrapped if record["source"] == "rebuild" else shape), record


_ROOTS: set[Path] = set()  # every project root this worker has built (a project and its task sandboxes)


def _prepare(project: Project) -> None:
    from ..processes import data

    data.set_project(project.root)  # the project's own materials.toml, if any
    # This project's folder comes first on sys.path, and no module of another project (a task's sandbox is a
    # copy of the project, with the same module names) stays imported.
    sys_path_entry = str(project.root)
    while sys_path_entry in sys.path:
        sys.path.remove(sys_path_entry)
    sys.path.insert(0, sys_path_entry)
    _ROOTS.add(project.root)
    roots = tuple(str(r) for r in _ROOTS)
    for name, mod in list(sys.modules.items()):  # one pass over the modules for every root
        f = getattr(mod, "__file__", None)
        if f and str(Path(f).resolve()).startswith(roots):
            del sys.modules[name]


def build_assembly(project: Project, *, motion: bool = True,
                   overrides: dict[str, dict[str, float]] | None = None,
                   known_only: bool = False) -> dict[str, Any] | None:
    """Run ``assembly.py`` and solve it against the last build of each source (building the
    sources it needs that have not been built yet). None when the project has no assembly. ``known_only``: the
    interference pairs not known yet wait (``solve``'s ``pending``)."""
    if not project.assembly_path.is_file():
        return None
    with events.step("assembly"):
        out = _build_assembly(project, motion=motion, overrides=overrides, known_only=known_only)
    if out is not None and events.attached():
        secs = out.get("build_seconds", 0)
        took = f"{secs * 1000:.0f} ms" if secs < 1 else f"{secs:.2f} s"
        printed = (out.get("log") or "").strip()
        if printed:
            events.log("info", "assembly.py printed output", printed, source="part")
        if out.get("error"):
            events.log("error", f"assembly failed after {took}: {out['error']}", out.get("traceback") or "")
        else:
            summary = out.get("summary") or {}
            counts = [_count(summary[k], k[:-1]) for k in ("errors", "warnings") if summary.get(k)]
            events.log("ok", f"assembly solved in {took} · {(out.get('dof') or {}).get('total', '?')} DOF · checks "
                       + (", ".join(counts) if counts else "clean"))
    return out


def _build_assembly(project: Project, *, motion: bool = True,
                    overrides: dict[str, dict[str, float]] | None = None,
                    known_only: bool = False, partial: bool = False) -> dict[str, Any] | None:
    from ..assembly import ASSEMBLY_FILE
    from ..assembly.model import Assembly
    from ..assembly.solve import solve, sources_from

    path = project.assembly_path
    if not path.is_file():
        return None
    t0 = time.perf_counter()
    out: dict[str, Any] = {"ok": False, "path": str(path)}
    log = io.StringIO()
    try:
        source = path.read_text(encoding="utf-8")
        namespace: dict[str, Any] = {"__name__": "gusset_assembly", "__file__": str(path)}
        code = compile(source, str(path), "exec")
        events.phase("running assembly.py")
        with contextlib.redirect_stdout(log):
            exec(code, namespace)  # noqa: S102 - the project's own assembly file
        asm = namespace.get("ASSEMBLY")
        if not isinstance(asm, Assembly):
            raise ValueError(f"{ASSEMBLY_FILE}: assign the assembly to ASSEMBLY (`ASSEMBLY = Assembly()`)")
        cache = _BUILT.setdefault(project.cache_key, {})
        parts = {p.name: p for p in project.parts}
        comps = {c.name: c for c in project.components}
        for inst in asm.instances.values():
            if inst.source in cache or partial:  # partial: the sources built so far (_send_progress)
                continue
            if inst.source in parts:
                build_part(project, parts[inst.source])
            elif inst.source in comps:
                build_component(project, comps[inst.source])
        known = set(parts) | set(comps)
        sources = sources_from({k: v for k, v in cache.items() if k in known})
        events.phase("solving joints and checks")
        out = solve(asm, sources, motion=motion, overrides=overrides, cache_dir=project.shared_cache_dir,
                    known_only=known_only)
        out["path"] = str(path)
        if partial:
            out["unplaced"] = _unplaced(asm, set(cache) & known)
        elif out.get("ok"):
            _SOLVED[project.cache_key] = asm  # what a Ctrl-drag starts from (drag_start)
            events.phase("weld beads and cosmetics")
        # (a partial solve's are left to the whole build: their meshes take seconds in the app the first time)
        out["cosmetics"] = _cosmetics(out, asm, sources, project) if out.get("ok") and not partial else []
    except Exception as exc:  # the file can raise anything; report it like a part error
        out["error"] = f"{ASSEMBLY_FILE}: {type(exc).__name__}: {exc}"
        out["error_kind"] = "assembly"
        out["traceback"] = _short_traceback(exc, path)
    out["log"] = log.getvalue()[-LOG_LIMIT:]
    out["build_seconds"] = round(time.perf_counter() - t0, 3)
    return out


def _unplaced(asm, have: set[str]) -> list[str]:
    """The instances a partial solve cannot place yet: joined to the grounded (or fixed) ones only through an instance
    whose source is not built. A component no joint connects to them stays: it is placed by its own pose either way."""
    names = set(asm.instances)
    edges: dict[str, set[str]] = {n: set() for n in names}
    for j in asm.joints.values():
        a, b = getattr(j.a, "instance", None), getattr(j.b, "instance", None)
        if a in names and b in names:
            edges[a].add(b)
            edges[b].add(a)
    roots = [n for n, inst in asm.instances.items() if inst.ground or getattr(inst, "fixed", False)]

    def reach(skip: set[str]) -> set[str]:
        seen = {n for n in roots if n not in skip}
        todo = list(seen)
        while todo:
            for m in edges[todo.pop()] - seen - skip:
                seen.add(m)
                todo.append(m)
        return seen

    missing = {n for n, inst in asm.instances.items() if inst.source not in have}
    return sorted(reach(set()) - reach(missing) - missing)


def _cosmetics(solved: dict[str, Any], asm, sources, project: Project) -> list[dict[str, Any]]:
    """What the viewer draws besides the parts (weld beads); never part of a part, and never fails the build."""
    try:
        from ..assembly.welds import build as build_welds

        return build_welds(solved, asm, sources, project.cache_dir)
    except Exception as exc:  # noqa: BLE001 - a cosmetic is only drawn
        return [{"kind": "error", "error": f"{type(exc).__name__}: {exc}"}]


def _seed_overlay(project: Project) -> None:
    """A staging overlay starts from the project's last builds of every source it does not
    replace, so a variant only builds its own parts."""
    base = _BUILT.get(str(project.root), {})
    mine = _BUILT.setdefault(project.cache_key, {})
    overlay = project.overlay
    replaced = ({p.stem for p in (overlay / "parts").glob("*.py")} if (overlay / "parts").is_dir() else set())
    replaced |= ({p.name for p in (overlay / "components").iterdir()} if (overlay / "components").is_dir() else set())
    for name, entry in base.items():
        if name not in replaced and name not in mine:
            mine[name] = entry


def build_project(root: str, parts: list[str] | None = None, components: bool | list[str] = True,
                  assembly: bool = True,
                  motion: bool = True, overrides: dict[str, dict[str, float]] | None = None,
                  overlay: str | None = None, unmodified_import: bool = False,
                  known_only: bool = False, progress: bool = False) -> dict[str, Any]:
    """Build the named parts (or all) and, optionally, all components, then solve the assembly.
    With ``overlay`` (a bridge variant's staging folder) its files stand in for the project's. With
    ``known_only`` the solve checks only the interference pairs it already knows (``solve``). With ``progress``
    the sources that were quick last time build first, and the app gets what is built so far (a ``progress``
    event) before a slow one (``SLOW_SECONDS``)."""
    if unmodified_import and (overlay is None or not parts):
        raise ValueError("an unmodified import build needs a part and a scratch overlay")
    project = load_project(root, overlay)
    _prepare(project)
    if project.overlay is not None:
        _seed_overlay(project)
    wanted = None if parts is None else set(parts)
    items = []
    known = {p.name for p in project.parts}
    for name in sorted(wanted - known) if wanted else []:
        items.append({"name": name, "kind": "part", "ok": False, "error": f"no part named {name!r}"})
    todo: list[tuple[str, Any]] = [("part", p) for p in project.parts if wanted is None or p.name in wanted]
    if components:
        only = set(components) if isinstance(components, (list, tuple, set)) else None
        todo += [("component", c) for c in project.components if only is None or c.name in only]
    last = _last_seconds(project) if progress else {}
    if progress:  # the quick ones first (sorted is stable: the project's order among equals)
        todo = sorted(todo, key=lambda ks: last.get(f"{ks[0]}:{ks[1].name}", 0.0))
    built: dict[tuple[str, str], dict[str, Any]] = {}
    shown, since, took = time.perf_counter(), 0, 0.0  # the last snapshot; sources built since; the last one's time
    for i, (kind, src) in enumerate(todo):
        slow = last.get(f"{kind}:{src.name}", 0.0) >= SLOW_SECONDS
        # (a long wait that was one slow source, not known before, is over: what follows is not known to be slow)
        steady = time.perf_counter() - shown >= PROGRESS_SECONDS and took < PROGRESS_SECONDS
        if progress and assembly and since and (slow or steady):
            _send_progress(project, [s.name for _, s in todo[i:]])
            shown, since = time.perf_counter(), 0
        t0 = time.perf_counter()
        built[(kind, src.name)] = (build_part(project, src, unmodified_import=unmodified_import,
                                              reuse=wanted is None) if kind == "part"
                                   else build_component(project, src))
        since, took = since + 1, time.perf_counter() - t0
    order = [("part", p.name) for p in project.parts] + [("component", c.name) for c in project.components]
    items += [built[key] for key in order if key in built]  # the project's order, whatever order they built in
    if progress:
        _save_seconds(project, last, built)
    failed = [i["name"] for i in items if not i.get("ok") and not i.get("missing_model")]
    if failed:
        events.log("warn", f"{len(failed)} of {len(items)} failed to build: {', '.join(failed)}")
    return {
        "project": {"name": project.name, "root": str(project.root), "units": project.units},
        "parts": [p.name for p in project.parts],
        "components": [c.name for c in project.components],
        "items": items,
        "assembly": (build_assembly(project, motion=motion, overrides=overrides, known_only=known_only)
                     if assembly else None),
    }


def _last_seconds(project: Project) -> dict[str, float]:
    """Each source's build time last time (``"part:<name>"``, ``"component:<name>"``); {} when not known."""
    try:
        data = json.loads((project.shared_cache_dir / SECONDS_FILE).read_text(encoding="utf-8"))
        return {str(k): float(v) for k, v in data.items()} if isinstance(data, dict) else {}
    except (OSError, ValueError, TypeError):
        return {}


def _save_seconds(project: Project, last: dict[str, float], built: dict[tuple[str, str], dict[str, Any]]) -> None:
    keep = {f"{kind}:{p.name}" for kind, group in (("part", project.parts), ("component", project.components))
            for p in group}
    out = {k: v for k, v in last.items() if k in keep}
    out.update({f"{kind}:{name}": round(float(item.get("seconds") or 0.0), 3) for (kind, name), item in built.items()})
    path = project.shared_cache_dir / SECONDS_FILE
    try:  # only a hint for the next build's order: a failed write costs nothing
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(out, sort_keys=True), encoding="utf-8")
        tmp.replace(path)
    except OSError:
        pass


def _send_progress(project: Project, waiting: list[str]) -> None:
    """What is built so far, for the app's viewport while ``waiting`` still build: each source's latest build (this
    build's, else an earlier one this worker still holds), and the assembly solved with them (no motion, only the
    interference pairs already known, no weld beads). A component whose place depends on a source not built at all has no placement
    in it (``_unplaced``), so it does not show at a wrong place first."""
    if not events.attached():
        return
    cache = _BUILT.get(project.cache_key, {})
    order = [p.name for p in project.parts] + [c.name for c in project.components]
    items = [cache[name][0] for name in order if name in cache]
    with events.step("assembly so far"):
        asm = _build_assembly(project, motion=False, known_only=True, partial=True)
    if asm is not None and asm.get("ok"):
        unplaced = set(asm.get("unplaced") or ())
        for inst in asm.get("instances", []):
            if inst["name"] in unplaced:
                inst["placement"] = None
        # a source with no placed instance is left out (else the viewport would show it loose, at the origin)
        placed = {i["source"] for i in asm.get("instances", []) if i.get("placement")}
        used = {i["source"] for i in asm.get("instances", [])}
        items = [i for i in items if i["name"] in placed or i["name"] not in used]
        if not placed:
            return  # (its grounded component is still to build): nothing worth showing yet
    events.progress({"project": {"name": project.name, "root": str(project.root), "units": project.units},
                     "parts": [p.name for p in project.parts], "components": [c.name for c in project.components],
                     "items": items, "assembly": asm, "waiting": waiting})


def _last_solve(root: str):
    """A newly seeded task may have the builds but no solved assembly yet."""
    project = load_project(root)
    asm = _SOLVED.get(project.cache_key)
    if asm is None:
        _prepare(project)
        out = build_assembly(project, motion=False, known_only=True)
        if not out or not out.get("ok"):
            raise ValueError((out or {}).get("error") or "the project has no assembly")
        asm = _SOLVED[project.cache_key]
    return asm


def measure(root: str, queries: list[dict]) -> dict[str, Any]:
    """Use the same dimensions as assembly.py, without adding any to the solved model."""
    from ..assembly.annotations import measure_dimension, tolerances
    from ..assembly.model import Assembly, ref_from

    asm = _last_solve(root)
    state = asm.drag_state
    tol = tolerances()
    # Assembly.dimension validates arity and recognizes lengths of reference lines.
    scratch = Assembly()
    scratch.references = asm.references
    rows = []
    for i, query in enumerate(queries, 1):
        if "error" in query:
            rows.append(query)
            continue
        try:
            refs = [ref_from(r) for r in query["refs"]]
            dim = scratch.dimension(f"measurement_{i}", *refs, kind=query["kind"])
            result = measure_dimension(dim, state["sources"], asm, state["placements"], tol)
            rows.append({k: result[k] for k in ("kind", "value", "unit", "note", "status", "error") if k in result})
        except (ValueError, TypeError) as exc:
            rows.append({"status": "error", "error": str(exc)})
    return {"measurements": rows}


def drag_start(root: str, instance: str, grab: list[float]) -> dict[str, Any]:
    """Start a Ctrl-drag of ``instance`` at ``grab`` (a world point on it) from the project's last solve."""
    from ..assembly.drag import Drag, DragError

    try:
        asm = _last_solve(root)
    except ValueError as exc:
        raise DragError(str(exc)) from exc
    _DRAG.clear()
    drag = Drag(asm, instance, grab)
    _DRAG["drag"] = drag
    return drag.result()


def drag_move(origin: list[float], direction: list[float]) -> dict[str, Any]:
    """The cursor's line of sight now: the dragged component pulled toward it (``Drag.pull``)."""
    from ..assembly.drag import DragError

    drag = _DRAG.get("drag")
    if drag is None:
        raise DragError("no drag in progress")
    return drag.pull(origin, direction)


def drag_end() -> dict[str, Any]:
    """The drag's end: what it changes in assembly.py (``Drag.changes``); the drag is over."""
    drag = _DRAG.pop("drag", None)
    if drag is None:
        return {"poses": {}, "joints": {}}
    return {**drag.changes(), "instance": drag.instance, "moved": drag.result()["moved"]}


def drop_overlay(overlay: str) -> dict[str, Any]:
    """Forget a staging overlay's builds (after a bridge is applied or discarded)."""
    key = str(Path(overlay).resolve())
    _SOLVED.pop(key, None)
    return {"dropped": _BUILT.pop(key, None) is not None}


def seed_project(src: str, dst: str) -> dict[str, Any]:
    """Start a task's sandbox (``dst``, a copy of the project ``src``) from the project's last builds: each
    source's build is shared, and the files it names in the project's cache are copied into the sandbox's
    cache, so the sandbox only builds what its task changes. Returns the copied build results."""
    import copy
    import shutil

    src_p, dst_p = load_project(src), load_project(dst)
    base = _BUILT.get(src_p.cache_key, {})
    mine = _BUILT.setdefault(dst_p.cache_key, {})
    old, new = str(src_p.cache_dir), str(dst_p.cache_dir)
    dst_p.cache_dir.mkdir(parents=True, exist_ok=True)

    def move(value: Any) -> Any:
        if isinstance(value, dict):
            return {k: move(v) for k, v in value.items()}
        if isinstance(value, list):
            return [move(v) for v in value]
        if isinstance(value, str) and value.startswith(old):
            target = new + value[len(old):]
            source, dest = Path(value), Path(target)
            if source.is_file() and not dest.exists():
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source, dest)
            elif source.is_dir() and not dest.exists():
                shutil.copytree(source, dest)
            return target
        return value

    items = []
    for name, (item, shape, frames) in base.items():
        moved = move(copy.deepcopy(item))
        mine[name] = (moved, shape, frames)
        items.append(moved)
    return {"items": items}

"""Project folder format.

::

    my-mechanism/
      gusset.toml            # project name, units, default materials
      parts/<name>.py        # made parts: provenance header + build123d code
      components/<name>/     # bought parts: component.toml + model.step
      exports/               # generated outputs
      .gusset/               # history, caches and bridge staging (local only)

This module only reads files and checks them statically; it never runs part
code. Running parts is the kernel worker's job (``gusset.kernel``).
"""

from __future__ import annotations

import ast
import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .provenance import BoughtSource, ProvenanceError, parse_bought

PROJECT_FILE = "gusset.toml"
NAME_RE = re.compile(r"^[a-z][a-z0-9_]{0,63}$")
UNITS = ("mm",)


class ProjectError(ValueError):
    """The project folder or gusset.toml is invalid."""


@dataclass
class PartFile:
    name: str
    path: Path


@dataclass
class ComponentDir:
    name: str
    path: Path
    source: BoughtSource | None = None
    error: str | None = None
    missing_model: bool = False  # git-ignored vendor CAD not downloaded here (error says how to re-fetch)

    @property
    def model_path(self) -> Path:
        return self.path / "model.step"


@dataclass
class Project:
    root: Path
    name: str
    units: str = "mm"
    defaults: dict[str, Any] = field(default_factory=dict)
    makers: dict[str, Any] = field(default_factory=dict)  # [makers]: allowed, default, ship_to
    parts: list[PartFile] = field(default_factory=list)
    components: list[ComponentDir] = field(default_factory=list)
    overlay: Path | None = None  # a staging folder whose files stand in for the project's

    @property
    def parts_dir(self) -> Path:
        return self.root / "parts"

    @property
    def components_dir(self) -> Path:
        return self.root / "components"

    @property
    def cache_dir(self) -> Path:
        return (self.overlay / "cache") if self.overlay else self.root / ".gusset" / "cache"

    @property
    def shared_cache_dir(self) -> Path:
        """The content-addressed caches' folder (``shared_cache_dir``): the project's own, also for a task sandbox
        or an overlay staged inside it."""
        return shared_cache_dir(self.root)

    @property
    def assembly_path(self) -> Path:
        if self.overlay is not None and (self.overlay / "assembly.py").is_file():
            return self.overlay / "assembly.py"
        return self.root / "assembly.py"

    @property
    def cache_key(self) -> str:
        """Key of this project's build cache in the kernel (a staging overlay has its own)."""
        return str(self.overlay) if self.overlay else str(self.root)

    @property
    def history_dir(self) -> Path:
        return self.root / ".gusset" / "history"

    def part_path(self, name: str) -> Path:
        check_name(name)
        return self.parts_dir / f"{name}.py"


def shared_cache_dir(root: str | Path) -> Path:
    """Where a project keeps the caches whose files are named by what they were made from: STEP reads
    (``step/``), library builds (``library/``), rebuild comparisons (``rebuild/``), shape metrics (``metrics/``)
    and interference pairs (``interference/``). A copy staged inside a project (a task's sandbox in
    ``.gusset/staging/tasks/T-<n>/``, a scratch or bridge copy) uses its project's folder, so a task does not read
    every STEP file and intersect every pair again. The same key always holds the same result, so sharing is
    safe (metrics and pairs prune their least recently used files; the others keep one file per STEP file,
    library size or comparison). Files named after a part or component (its BREP, its weld beads) stay in each
    copy's ``cache_dir``."""
    root = Path(root)
    parts = root.parts
    for i in range(len(parts) - 1):
        if parts[i] == ".gusset" and parts[i + 1] == "staging" and i > 0:
            return Path(*parts[:i]) / ".gusset" / "cache"
    return root / ".gusset" / "cache"


def check_name(name: str) -> str:
    if not isinstance(name, str) or not NAME_RE.match(name):
        raise ProjectError(
            f"invalid name {name!r}: use lowercase letters, digits and underscores, starting with a letter"
        )
    return name


def find_project_root(start: Path) -> Path | None:
    start = start.resolve()
    for candidate in (start, *start.parents):
        if (candidate / PROJECT_FILE).is_file():
            return candidate
    return None


def load_project(root: str | Path, overlay: str | Path | None = None) -> Project:
    """Read gusset.toml and list the project's parts and components.

    ``overlay`` is a staging folder (a bridge variant): its ``parts/*.py``,
    ``components/<name>/`` and ``assembly.py`` stand in for the project's own, so a variant
    builds and solves without touching the project's files until it is applied.
    """
    root = Path(root).resolve()
    config_path = root / PROJECT_FILE
    if not config_path.is_file():
        raise ProjectError(f"{root} is not a Gusset project (no {PROJECT_FILE})")
    try:
        config = tomllib.loads(config_path.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as exc:
        raise ProjectError(f"{PROJECT_FILE}: {exc}") from exc
    meta = config.get("project")
    if not isinstance(meta, dict):
        raise ProjectError(f"{PROJECT_FILE}: missing [project] table")
    name = meta.get("name")
    if not isinstance(name, str) or not name.strip():
        raise ProjectError(f"{PROJECT_FILE}: [project] name is required")
    units = meta.get("units", "mm")
    if units not in UNITS:
        raise ProjectError(f"{PROJECT_FILE}: units must be one of {UNITS}, got {units!r}")
    defaults = config.get("defaults", {})
    if not isinstance(defaults, dict):
        raise ProjectError(f"{PROJECT_FILE}: [defaults] must be a table")

    makers = parse_makers(config, PROJECT_FILE)

    project = Project(root=root, name=name.strip(), units=units, defaults=defaults, makers=makers)
    if project.parts_dir.is_dir():
        for path in sorted(project.parts_dir.glob("*.py")):
            if path.stem.startswith("_"):
                continue
            project.parts.append(PartFile(name=path.stem, path=path))
    if project.components_dir.is_dir():
        for path in sorted(p for p in project.components_dir.iterdir() if p.is_dir()):
            project.components.append(load_component(path))
    if overlay is not None:
        project.overlay = Path(overlay).resolve()
        parts = {p.name: p for p in project.parts}
        for path in sorted((project.overlay / "parts").glob("*.py")):
            if not path.stem.startswith("_"):
                parts[path.stem] = PartFile(name=path.stem, path=path)
        project.parts = [parts[k] for k in sorted(parts)]
        comps = {c.name: c for c in project.components}
        odir = project.overlay / "components"
        for path in sorted(p for p in odir.iterdir() if p.is_dir()) if odir.is_dir() else []:
            comps[path.name] = load_component(path)
        project.components = [comps[k] for k in sorted(comps)]
    return project


def _vendor_hint(source) -> str:
    """Why a vendor's model can be missing (git-ignored, not redistributable) and how to get it back."""
    from . import vendors

    v = vendors.get(source.vendor)
    if v is None or v.policy.cad_redistributable or not source.part_number:
        return ""
    return (f" ({v.name} CAD is git-ignored, so the model is not downloaded here: re-fetch "
            f"{source.part_number} from the Components panel, or vendor_fetch_cad)")


def load_component(path: Path) -> ComponentDir:
    comp = ComponentDir(name=path.name, path=path)
    toml_path = path / "component.toml"
    try:
        if not NAME_RE.match(path.name):
            raise ProvenanceError(f"component folder name {path.name!r} is not a valid name")
        if not toml_path.is_file():
            raise ProvenanceError(f"components/{path.name}: missing component.toml (provenance is required)")
        try:
            data = tomllib.loads(toml_path.read_text(encoding="utf-8"))
        except tomllib.TOMLDecodeError as exc:
            raise ProvenanceError(f"components/{path.name}/component.toml: {exc}") from exc
        comp.source = parse_bought(data, where=f"components/{path.name}/component.toml")
        if comp.source.library is None and not comp.model_path.is_file():
            hint = _vendor_hint(comp.source)
            comp.missing_model = bool(hint)  # git-ignored vendor CAD: a state, not a build error
            raise ProvenanceError(f"components/{path.name}: missing model.step{hint}")
    except ProvenanceError as exc:
        comp.error = str(exc)
    return comp


def parse_makers(config: dict[str, Any], where: str = PROJECT_FILE) -> dict[str, Any]:
    """Validate ``[makers]`` (``allowed`` maker ids, ``default`` a maker id or a table of process ->
    maker id, ``ship_to`` an ISO country code) and ``[homegrown]`` (the project's own shop) of a
    gusset.toml. Returns ``{"allowed": [...] | None, "default": {process: id}, "ship_to": str | None}``."""
    from .makers import registry
    from .makers.base import MakerError
    from .makers.homegrown import resolve

    table = config.get("makers", {})
    if not isinstance(table, dict):
        raise ProjectError(f"{where}: [makers] must be a table")
    bad = set(table) - {"allowed", "default", "ship_to"}
    if bad:
        raise ProjectError(f"{where}: [makers] unknown key(s) {', '.join(sorted(bad))} (allowed, default, ship_to)")
    known = registry.ids()

    def check(mid: Any, what: str) -> str:
        if not isinstance(mid, str) or registry.get(mid) is None:
            raise ProjectError(f"{where}: [makers] {what} {mid!r} is not a maker; makers: {', '.join(known)}")
        return mid.strip().lower()

    allowed = table.get("allowed")
    if allowed is not None:
        if not isinstance(allowed, list) or not allowed:
            raise ProjectError(f"{where}: [makers] allowed must be a list of maker ids")
        allowed = [check(m, "allowed") for m in allowed]
    default: dict[str, str] = {}
    raw = table.get("default")
    if isinstance(raw, str):
        m = registry.get(check(raw, "default"))
        default = {p: m.id for p in m.processes}
    elif isinstance(raw, dict):
        for proc, mid in raw.items():
            m = registry.get(check(mid, f"default.{proc}"))
            if not m.offers(proc):
                raise ProjectError(f"{where}: [makers] default.{proc} = {mid!r}: {m.name} does not make {proc}")
            default[proc] = m.id
    elif raw is not None:
        raise ProjectError(f"{where}: [makers] default must be a maker id or a table of process = maker id")
    ship_to = table.get("ship_to")
    if ship_to is not None and not (isinstance(ship_to, str) and len(ship_to.strip()) == 2):
        raise ProjectError(f"{where}: [makers] ship_to must be a two-letter country code such as \"US\"")
    hg = config.get("homegrown")
    if hg is not None:
        if not isinstance(hg, dict) or set(hg) - {"machine"}:
            raise ProjectError(f"{where}: [homegrown] takes [[homegrown.machine]] tables only")
        try:
            resolve(hg.get("machine", []), f"{where} [homegrown]")
        except MakerError as e:
            raise ProjectError(str(e)) from e
    return {"allowed": allowed, "default": default, "ship_to": ship_to.strip().upper() if ship_to else None}


# ------------------------------------------------------------- static part checks


def _is_header_safe(node: ast.stmt) -> bool:
    """Statements allowed before ``PART = made(...)``: no calls, so no geometry."""
    if isinstance(node, (ast.Import, ast.ImportFrom)):
        return True
    if isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant):
        return True  # docstring
    if isinstance(node, (ast.Assign, ast.AnnAssign)):
        value = node.value
        return value is not None and not any(isinstance(n, ast.Call) for n in ast.walk(value))
    return False


def _header_call(node: ast.stmt) -> str | None:
    """``"made"``, ``"mock"`` or ``"modified"`` when ``node`` is ``PART = made(...)``, ``PART = mock(...)`` or
    ``PART = modified(...)`` (a modified bought part)."""
    if not isinstance(node, ast.Assign) or len(node.targets) != 1:
        return None
    target = node.targets[0]
    if not (isinstance(target, ast.Name) and target.id == "PART"):
        return None
    call = node.value
    if not isinstance(call, ast.Call):
        return None
    name = call.func.id if isinstance(call.func, ast.Name) else (
        call.func.attr if isinstance(call.func, ast.Attribute) else None)
    return name if name in ("made", "mock", "modified") else None


def _is_part_assign(node: ast.stmt) -> bool:
    return _header_call(node) is not None


def _assigns(tree: ast.Module, name: str, *, top_level: bool = False) -> bool:
    nodes = tree.body if top_level else ast.walk(tree)
    return any(
        isinstance(node, (ast.Assign, ast.AnnAssign))
        and any(
            isinstance(t, ast.Name) and t.id == name
            for t in (node.targets if isinstance(node, ast.Assign) else [node.target])
        )
        for node in nodes
    )


def part_header_kind(source: str) -> str | None:
    """``"made"``, ``"mock"`` or ``"modified"``: what a part file's header declares (None when it has none or
    does not parse). Static, for the UI and tools; the kernel's build is the authority."""
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return None
    return next((k for k in map(_header_call, tree.body) if k), None)


def modified_component(source: str) -> str | None:
    """The bought component a modified bought part's header names (``PART = modified("<component>", ...)``), or
    None for any other part file. Static, like ``part_header_kind``."""
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return None
    for node in tree.body:
        if _header_call(node) == "modified":
            call = node.value
            arg = call.args[0] if call.args else next((k.value for k in call.keywords if k.arg == "component"), None)
            return arg.value if isinstance(arg, ast.Constant) and isinstance(arg.value, str) else None
    return None


def check_part_source(source: str, *, where: str = "part") -> None:
    """Check a part file without running it.

    Raises ``ProvenanceError`` unless the file parses, declares
    ``PART = made(by=..., process=...)`` (or ``PART = mock(...)``) at top level before any
    geometry, and assigns ``result``. A mock also names its attach points in ``FRAMES``.
    """
    try:
        tree = ast.parse(source, filename=where)
    except SyntaxError as exc:
        raise ProvenanceError(f"{where}: syntax error at line {exc.lineno}: {exc.msg}") from exc
    part_index = None
    for i, node in enumerate(tree.body):
        if _is_part_assign(node):
            part_index = i
            break
    if part_index is None:
        raise ProvenanceError(
            f"{where}: missing provenance header; add `PART = made(by=..., process=...)` at the top of the file"
            " (or `PART = mock(...)` for a part whose source is not decided yet)"
        )
    call = tree.body[part_index].value
    header = _header_call(tree.body[part_index])
    is_mock = header == "mock"
    if not is_mock and not any(k.arg == "by" for k in call.keywords) and not any(k.arg is None for k in call.keywords):
        raise ProvenanceError(
            f"{where}: line {call.lineno}: the provenance header names no maker; add `by=\"<maker>\"` "
            "(oshcut, rmfg, sendcutsend, jlccnc, arthan, jlc3dp or homegrown), e.g. "
            "`PART = made(by=\"oshcut\", process=SheetMetal(...))`"
        )
    for node in tree.body[:part_index]:
        if not _is_header_safe(node):
            raise ProvenanceError(
                f"{where}: line {node.lineno}: the provenance header `PART = {header}(...)` "
                "must come before any geometry (only imports and constants may precede it)"
            )
    if not _assigns(tree, "result"):
        raise ProvenanceError(f"{where}: the part must assign its final shape to `result`")
    if is_mock and not _assigns(tree, "FRAMES", top_level=True):
        raise ProvenanceError(
            f"{where}: a mock part needs at least one attach point: name it in `FRAMES = {{\"mount\": "
            "Location(...), ...}` (where it meets the rest of the assembly)"
        )

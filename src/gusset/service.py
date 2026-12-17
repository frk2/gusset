"""Project operations shared by the app and the MCP tools.

Every agent tool acts through this service: it edits part files, asks the
kernel worker to rebuild, and keeps the last build result of every part and
component. The app subscribes to results to refresh the tree and viewport.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from .assembly.tools import AssemblyToolsMixin
from .bridge.tools import BridgeToolsMixin
from .catalog.tools import CatalogToolsMixin
from .history import History, HistoryError
from .kernel.client import KernelClient, KernelError
from .makers.tools import MakerToolsMixin
from .mocks import MockToolsMixin
from .modify import ModifyToolsMixin
from .part_import import PartImportMixin
from .processes import data
from .project import ProjectError, check_name, check_part_source, load_project
from .provenance import ProvenanceError
from .skills import SkillToolsMixin
from .vendors.tools import VendorToolsMixin
from .versions import VersionError, VersionStore

PART_TEMPLATE_HINT = (
    "A part file starts with its provenance header, builds with its process's builder "
    "(PART.builder()) and assigns the builder's part to `result`:\n\n"
    "from build123d import *\n"
    "from gusset import made, Machined\n\n"
    'PART = made(by="jlccnc", process=Machined(material="6061-T6", stock=(60, 40, 6), min_tool_diameter=6))\n\n'
    "m = PART.builder()\nm.stock()\ntop = m.setup(\"top\", \"+Z\")\ntop.face(1)\n"
    "top.drill(5.5, through=True, at=[(-24, -14), (24, 14)])\n\nresult = m.part()\n\n"
    "A part whose source is not decided yet is a mock (new_mock): PART = mock(\"what it is\", becomes=...), "
    "plain build123d, and at least one attach point in FRAMES.\n"
)


class ServiceError(RuntimeError):
    pass


def read_many(names: list[str], read: Callable[[str], dict[str, Any]]) -> dict[str, Any]:
    """Keep the single-item checks and report missing entries alongside the successful reads."""
    results = []
    for name in names:
        try:
            if not name:
                raise ServiceError("expected a name")
            results.append(read(name))
        except ServiceError as exc:
            results.append({"name": name, "error": str(exc)})
    return {"results": results}


def item_summary(item: dict[str, Any]) -> dict[str, Any]:
    """The part of a build result that the agent and the tree need."""
    out: dict[str, Any] = {"name": item["name"], "kind": item["kind"], "ok": item.get("ok", False)}
    prov = item.get("provenance")
    if prov:
        out["provenance"] = prov
    if item.get("ok"):
        m = item.get("metrics", {})
        out["metrics"] = {
            k: m.get(k) for k in ("volume", "area", "bbox", "solids", "faces", "edges", "valid")
        }
    else:
        out["error"] = item.get("error")
        if item.get("traceback"):
            out["traceback"] = item["traceback"]
    if item.get("warnings"):
        out["warnings"] = item["warnings"]
    if "dfm_summary" in item:
        out["dfm"] = {**item["dfm_summary"], "findings": [compact_finding(f) for f in item.get("dfm", [])]}
        if item.get("dfm_error"):
            out["dfm"]["error"] = item["dfm_error"]
    if item.get("process_info"):
        out["process_info"] = item["process_info"]
    if item.get("log"):
        out["log"] = item["log"][-2000:]
    return out


def compact_finding(f: dict[str, Any]) -> dict[str, Any]:
    """A DFM finding without the geometry signatures (refs become ids)."""
    out = {k: f[k] for k in ("rule", "severity", "message", "measured", "limit", "unit") if k in f}
    out["refs"] = [r["id"] for r in f.get("refs", [])]
    return out


def assembly_summary(asm: dict[str, Any] | None) -> dict[str, Any] | None:
    """What a build result says about the assembly: DOF, floating, check counts and errors."""
    if asm is None:
        return None
    if not asm.get("ok"):
        return {"ok": False, "error": asm.get("error")}
    return {"ok": True, "instances": len(asm["instances"]), "joints": len(asm["joints"]),
            "dof": asm["dof"]["total"], "floating": asm["floating"], "summary": asm["summary"],
            "errors": [f["message"] for f in asm["findings"] if f["severity"] == "error"][:10]}


class ProjectService(AssemblyToolsMixin, BridgeToolsMixin, CatalogToolsMixin, VendorToolsMixin, MakerToolsMixin,
                     MockToolsMixin, ModifyToolsMixin, PartImportMixin, SkillToolsMixin):
    def __init__(self, root: str | Path, kernel: KernelClient):
        self.root = Path(root).resolve()
        self.kernel = kernel
        self.results: dict[str, dict[str, Any]] = {}
        self.stock_notes: dict[str, str] = {}  # part -> a maker stock change it rebuilt with (refresh_stock)
        self.assembly: dict[str, Any] | None = None
        self.listeners: list[Callable[[dict[str, Any]], None]] = []
        self.history_listeners: list[Callable[[], None]] = []  # told after an undo or redo
        self._lock = threading.RLock()
        self.project = load_project(self.root)
        self.history = History(self.root)
        # each part's built shape per change (not in a task's sandbox: a task's versions are made when it applies)
        self.versions: VersionStore | None = None if ".gusset" in self.root.parts else VersionStore(self.root, self.history)
        if self.versions is not None:
            self.history.listeners.append(self.versions.on_step)
        data.set_project(self.root)

    # ----------------------------------------------------------------- build
    def regen(self, parts: list[str] | None = None, motion: bool = True,
              components: bool | list[str] | None = None, *, early: bool = False,
              progress: bool = False) -> dict[str, Any]:
        """Rebuild the named parts, or the whole project when ``parts`` is None, and re-solve
        the assembly (``parts=[]`` only re-solves it). ``components`` also rebuilds every bought
        component (default: only with the whole project), or the named ones.

        ``early`` (opening a project or a task): when some interference pairs are not known yet, the listeners
        get the build first with the assembly's ``pending`` checks (the model shows while OCCT intersects the
        rest), then the full solve. The call returns only after the full solve, as without it.

        ``progress`` (opening a project): while a slow part or component still builds, the listeners also get what
        is built so far, as an event marked ``partial`` (the viewport shows it; the service keeps only full builds).
        """
        with self._lock:
            self.project = load_project(self.root)
            t0 = time.perf_counter()
            stamp = data.stock_stamp()

            def so_far(raw: dict[str, Any]) -> None:
                event = self._partial(raw, t0)
                for listener in list(self.listeners):
                    listener(event)

            try:
                raw = self.kernel.build(self.root, parts=parts,
                                        components=(parts is None) if components is None else components,
                                        motion=motion, known_only=early, on_progress=so_far if progress else None)
                if early and (raw.get("assembly") or {}).get("pending"):
                    first = self._take(raw, t0, stamp)
                    for listener in list(self.listeners):
                        listener(first)
                    raw["assembly"] = self.kernel.build(self.root, parts=[], components=False,
                                                        motion=motion)["assembly"]
            except KernelError as exc:
                raise ServiceError(str(exc)) from exc
            event = self._take(raw, t0, stamp)
            for item in raw["items"]:
                if self.versions is not None and item["name"] in raw["parts"] and item["name"] in self.results:
                    try:
                        self.versions.record(item, self.assembly)
                    except OSError:  # a full disk: no version this time, the build still counts
                        pass
        for listener in list(self.listeners):
            listener(event)
        out = {
            "built": [item_summary(i) for i in raw["items"]],
            "seconds": event["seconds"],
        }
        if self.assembly is not None:
            out["assembly"] = assembly_summary(self.assembly)
        return out

    def _take(self, raw: dict[str, Any], t0: float, stamp: Any) -> dict[str, Any]:
        """Keep a kernel build's results and assembly; the event for the listeners."""
        self.assembly = raw.get("assembly")
        known = set(raw["parts"]) | set(raw["components"])
        self.results = {k: v for k, v in self.results.items() if k in known}
        for item in raw["items"]:
            if item["name"] in known:
                self.results[item["name"]] = item
        return {
            "project": raw["project"],
            "items": [self.results[k] for k in raw["parts"] + raw["components"] if k in self.results],
            "changed": [i["name"] for i in raw["items"]],
            "seconds": round(time.perf_counter() - t0, 3),
            "assembly": self.assembly,
            "stock_notes": dict(self.stock_notes),
            # a maker's stock arrived while this build ran (the first download on a first start): rebuild
            "stock_changed": data.stock_stamp() != stamp,
        }

    @staticmethod
    def _partial(raw: dict[str, Any], t0: float) -> dict[str, Any]:
        """A build's results so far (``KernelClient.build``'s ``on_progress``) as an event: ``partial`` names what
        still builds. Only the viewport shows it; the service's results and assembly wait for the whole build."""
        return {
            "project": raw.get("project") or {},
            "items": list(raw.get("items") or []),
            "changed": [],
            "seconds": round(time.perf_counter() - t0, 3),
            "assembly": raw.get("assembly"),
            "partial": {"waiting": list(raw.get("waiting") or []),
                        "total": len(raw.get("parts") or []) + len(raw.get("components") or [])},
        }

    # ------------------------------------------------------------------ tools
    def list_project(self) -> dict[str, Any]:
        with self._lock:
            project = load_project(self.root)
            parts = []
            for p in project.parts:
                res = self.results.get(p.name)
                parts.append(item_summary(res) if res else {"name": p.name, "kind": "part", "ok": None})
            components = []
            for c in project.components:
                res = self.results.get(c.name)
                if res:
                    components.append(item_summary(res))
                else:
                    entry: dict[str, Any] = {"name": c.name, "kind": "component", "ok": None}
                    if c.source:
                        entry["provenance"] = c.source.to_dict()
                    if c.error:
                        entry.update(ok=False, error=c.error)
                    components.append(entry)
            return {
                "project": {"name": project.name, "root": str(project.root), "units": project.units},
                "defaults": project.defaults,
                "makers": project.makers,
                "parts": parts,
                "components": components,
                "assembly": assembly_summary(self.assembly) if self.has_assembly() else None,
                "part_file_format": PART_TEMPLATE_HINT,
            }

    def read_part(self, name: str | list[str]) -> dict[str, Any]:
        if isinstance(name, list):
            return read_many(name, self.read_part)
        path = self._part_path(name, must_exist=True)
        return {"name": name, "path": str(path), "source": path.read_text(encoding="utf-8")}

    def new_part(self, name: str, code: str) -> dict[str, Any]:
        path = self._part_path(name, must_exist=False)
        if path.exists():
            raise ServiceError(f"part {name!r} already exists; use edit_part to change it")
        self._check(code, name)
        self._guard_modified(code, name)
        with self.history.transaction(f"new part {name}", kind="part") as tx:
            tx.write(path, code)
        return self._built(name)

    def edit_part(
        self, name: str, code: str | None = None, find: str | None = None, replace: str | None = None
    ) -> dict[str, Any]:
        path = self._part_path(name, must_exist=True)
        old = path.read_text(encoding="utf-8")
        if code is None:
            if find is None or replace is None:
                raise ServiceError("edit_part needs either `code`, or both `find` and `replace`")
            count = old.count(find)
            if count != 1:
                raise ServiceError(f"`find` must match exactly once in parts/{name}.py; it matched {count} times")
            code = old.replace(find, replace)
        self._check(code, name)
        self._guard_modified(code, name, old)
        with self.history.transaction(f"edit part {name}", kind="part") as tx:
            tx.write(path, code)
        return self._built(name)

    def delete_part(self, name: str) -> dict[str, Any]:
        path = self._part_path(name, must_exist=True)
        with self.history.transaction(f"delete part {name}", kind="part") as tx:
            tx.delete(path)
        self.regen([])
        return {"deleted": name}

    def dfm(self, part: str) -> dict[str, Any]:
        """The DFM results of a part's last build, rule by rule."""
        from .processes.rules import SEVERITY_RANK, rules_for

        self._part_path(part, must_exist=True)
        item = self.results.get(part)
        if item is None:
            self.regen([part])
            item = self.results.get(part)
        if item is None or not item.get("ok"):
            raise ServiceError(f"part {part!r} does not build: {(item or {}).get('error', 'not built')}")
        prov = item.get("provenance") or {}
        findings = item.get("dfm", [])
        if prov.get("kind") == "mock":
            return {"part": part, "process": None, "tag": "MOCK", "mock": True, "becomes": prov.get("becomes"),
                    "summary": item.get("dfm_summary", {}), "findings": findings,
                    "rules": [{"rule": "mock.undecided", "title": "Mock part not locked down", "status": "warning"}],
                    "process_info": item.get("process_info", {}),
                    "note": "a mock has no process, maker or DFM rules until it is locked down"}
        rules = []
        # an imported part (PART.imported): rules that need the part's operations do not run on the file
        skipped = set(((item.get("process_info") or {}).get("imported") or {}).get("not_checked") or ())
        for rule in rules_for(prov.get("process", "")):
            mine = [f for f in findings if f["rule"] == rule.id]
            worst = min((f["severity"] for f in mine), key=lambda s: SEVERITY_RANK[s], default=None)
            rules.append({"rule": rule.id, "title": rule.title,
                          "status": worst or ("not checked" if rule.id in skipped else "pass")})
        return {
            "part": part,
            "process": prov.get("process"),
            "tag": prov.get("tag"),
            "summary": item.get("dfm_summary", {}),
            "findings": findings,
            "rules": rules,
            "process_info": item.get("process_info", {}),
            **({"error": item["dfm_error"]} if item.get("dfm_error") else {}),
        }

    def export(self, part: str, kind: str = "all") -> dict[str, Any]:
        """Write a part's manufacturing files to exports/ (kind: all, step, dxf, bend_table,
        setup_sheet, drawing, 3mf, stl)."""
        self._part_path(part, must_exist=True)
        try:
            out = self.kernel.export(self.root, part, kind)
        except KernelError as exc:
            raise ServiceError(str(exc)) from exc
        for f in out["files"]:
            path = Path(f["path"]).resolve()
            f["path"] = path.relative_to(self.root).as_posix() if path.is_relative_to(self.root) else str(path)
        return out

    def materials(self, query: str = "", process: str | None = None, maker: str | None = None) -> dict[str, Any]:
        """Materials and their stock (sheet gauges, tubes) for a process: Gusset's materials, every
        maker's stock and the project's materials.toml. ``query`` filters by name, alias, code or
        family; ``maker`` keeps that maker's stock only (and the materials it machines or prints)."""
        from .makers import registry as maker_registry

        if process is not None and process not in data.PROCESS_KINDS:
            raise ServiceError(f"process must be one of {', '.join(data.PROCESS_KINDS)}")
        mk = None
        if maker is not None:
            mk = maker_registry.get(maker)
            if mk is None:
                raise ServiceError(f"no maker {maker!r}; makers: {', '.join(maker_registry.ids())}")
        try:
            found = data.find_materials(query, process)
        except ProvenanceError as exc:
            raise ServiceError(str(exc)) from exc
        out = []
        for m in found:
            entry: dict[str, Any] = {"name": m["name"], "family": m["family"], "processes": m["processes"]}
            if m["aliases"]:
                entry["aliases"] = m["aliases"][:6]
            if m.get("code"):
                entry["code"] = m["code"]
            entry["source"] = "project" if m.get("project") else (m["vendor"] or "gusset")
            if m.get("makers"):
                entry["makers"] = m["makers"]
            sheet = [r for r in m["sheet"] if mk is None or r.get("maker") in (mk.id, None)]
            tube = [r for r in m["tube"] if mk is None or r.get("maker") in (mk.id, None)]
            if mk is not None:
                offered = mk.materials(process) if process in ("machined", "turned", "cast") else None
                if process == "printed" and mk.kind != "homegrown":
                    offered = sorted({a for t in mk.technologies().values() for a in t.get("materials", [])})
                if offered is not None and m["name"] not in {data.material(a)[0] or a for a in offered}:
                    continue
                if process == "sheet_metal" and not sheet and mk.kind != "homegrown":
                    continue
                if process == "tube" and not tube and mk.kind != "homegrown":
                    continue
            if process in (None, "sheet_metal") and sheet:
                entry["sheet"] = [{k: r[k] for k in ("t", "label", "bend", "radius", "k", "flange", "min_hole",
                                                     "hole_to_bend", "cutting_process", "maker")
                                   if r.get(k) is not None} for r in sheet]
            if process in (None, "tube") and tube:
                entry["tube"] = [{k: r[k] for k in ("shape", "size", "wall", "label", "bends", "max_length", "maker")
                                  if r.get(k) is not None} for r in tube]
            if process in (None, "turned") and m["bars"]:
                entry["bars"] = m["bars"]
            out.append(entry)
        return {"count": len(out), "materials": out, **({"maker": mk.id} if mk else {}),
                "note": "sizes are mm; tube size is [od] or [x, y]; tube bends list the tooling's centreline "
                        "radius and minimum straight; each stock row names its maker. define_material adds your "
                        "own."}

    def define_material(self, name: str, family: str | None = None, processes: list[str] | None = None,
                        aliases: list[str] | None = None, sheet: list[dict[str, Any]] | None = None,
                        tube: list[dict[str, Any]] | None = None, bars: list[float] | None = None) -> dict[str, Any]:
        """Add or replace a material in the project's materials.toml (any material, sheet thickness
        or tube profile the user can source), then rebuild every part."""
        import tomllib

        if not (isinstance(name, str) and name.strip()):
            raise ServiceError("define_material needs a name")
        path = self.root / data.PROJECT_FILE
        try:
            doc = tomllib.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
        except tomllib.TOMLDecodeError as exc:
            raise ServiceError(f"{data.PROJECT_FILE}: {exc}") from exc
        mats = dict(doc.get("material", {}))
        entry = {k: v for k, v in (("family", family), ("processes", processes), ("aliases", aliases),
                                   ("sheet", sheet), ("tube", tube), ("bars", bars)) if v is not None}
        mats[name.strip()] = entry
        try:
            data.validate_materials({"material": {k: dict(v) for k, v in mats.items()}})
        except ProvenanceError as exc:
            raise ServiceError(str(exc)) from exc
        with self.history.transaction(f"define material {name.strip()}", kind="material") as tx:
            tx.write(path, data.dump_materials(mats))
        built = self.regen()
        return {"material": name.strip(), "path": data.PROJECT_FILE, "definition": entry, **built}

    # -------------------------------------------------------------- versions
    def version_timeline(self, part: str | None = None) -> dict[str, Any]:
        """A part's versions, oldest first (each history step that changed its shape, linked to its task or
        edit; undone ones stay, marked undone), or every part's current version."""
        if self.versions is None:
            raise ServiceError("versions belong to the project, not to a task's staged copy")
        if part is None:
            return {"parts": [{"part": name, "current": v, "versions": len(self.versions.timeline(name))}
                              for name, v in sorted(self.versions.parts().items())]}
        timeline = self.versions.timeline(part)
        if not timeline:
            raise ServiceError(f"part {part!r} has no versions (it has not built in this project)")
        return {"part": part, "versions": timeline,
                "note": "part_diff(part, from_version, to_version) shows what changed between two of them"}

    def part_diff(self, part: str, from_version: int | None = None, to_version: int | None = None) -> dict[str, Any]:
        """What changed in a part's shape between two versions (default: the current one and the one before):
        material added and removed, changed holes and bosses, as numbered changes."""
        from .partdiff import compact

        if self.versions is None:
            raise ServiceError("versions belong to the project, not to a task's staged copy")
        try:
            raw = self.versions.diff(self.kernel, part, from_version, to_version)
        except (VersionError, KernelError) as exc:
            raise ServiceError(str(exc)) from exc
        return {"part": part, "from": raw["before"], "to": raw["after"], **compact(raw)}

    # --------------------------------------------------------------- history
    def history_summary(self, limit: int = 30) -> dict[str, Any]:
        """The project's history steps, newest first, and what undo and redo would do."""
        return self.history.summary(limit)

    def undo(self, steps: int = 1, force: bool = False) -> dict[str, Any]:
        """Undo the newest step(s): every file each step changed goes back byte-for-byte, then
        the project rebuilds."""
        return self._step_history("undo", int(steps), force)

    def redo(self, steps: int = 1, force: bool = False) -> dict[str, Any]:
        """Redo undone step(s)."""
        return self._step_history("redo", int(steps), force)

    def _step_history(self, which: str, steps: int, force: bool) -> dict[str, Any]:
        if steps < 1 or steps > 50:
            raise ServiceError(f"{which}: steps must be 1..50")
        done, paths = [], []
        with self._lock:
            try:
                for _ in range(steps):
                    step = getattr(self.history, which)(force)
                    done.append({"id": step["id"], "title": step["title"], "files": [f["path"] for f in step["files"]]})
                    paths += [f["path"] for f in step["files"]]
            except HistoryError as exc:
                if not done:
                    raise ServiceError(str(exc)) from exc
            out = self._rebuild_paths(paths)
            self.sync_bridge_applied()
        for fn in list(self.history_listeners):
            fn()
        key = "undone" if which == "undo" else "redone"
        return {key: done, "history": self.history.summary(10), **out}

    def revert_to(self, step_id: int, title: str, info: dict[str, Any] | None = None) -> dict[str, Any]:
        """Put every file a later applied step changed back as it was right after step ``step_id``, as one new
        step (``kind="revert"``; undo takes the revert back), then rebuild. Files changed outside the history
        since are overwritten too (the step keeps their bytes, so undo restores them)."""
        with self._lock:
            try:
                plan = self.history.revert_plan(int(step_id))
            except HistoryError as exc:
                raise ServiceError(str(exc)) from exc
            if not plan["files"]:
                raise ServiceError("nothing changed since that step")
            paths = sorted(plan["files"])
            tx = self.history.transaction(title, kind="revert", info=dict(info or {}, step=int(step_id)))
            for rel in paths:
                sha = plan["files"][rel]
                if sha is None:
                    tx.delete(rel)
                else:
                    tx.write(rel, self.history.blob(sha))
            try:
                out = self._rebuild_paths(paths)
            except Exception:
                tx.rollback()
                self._rebuild_paths(paths)
                raise
            step = tx.commit()
            self.sync_bridge_applied()
        for fn in list(self.history_listeners):
            fn()
        return {"reverted_to": int(step_id), "step": step["id"] if step else None, "files": paths,
                "history": self.history.summary(10), **out}

    def _rebuild_paths(self, paths: list[str], *, early: bool = False) -> dict[str, Any]:
        """Rebuild what changed files affect: the parts (``parts/<name>.py`` or its STEP) and components
        (``components/<name>/...``) they belong to, or everything when another file changed (the materials, the
        project file); the assembly always re-solves. ``early``: see ``regen``."""
        self.project = load_project(self.root)
        parts: set[str] = set()
        components: set[str] = set()
        for p in paths:
            rel = Path(p)
            if p == "assembly.py":
                continue
            if rel.parts[0] == "parts":
                parts.add(rel.stem)
            elif rel.parts[0] == "components" and len(rel.parts) > 1:
                components.add(rel.parts[1])
            else:
                return self.regen(early=early)
        existing = {p.name for p in self.project.parts}
        return self.regen(sorted(parts & existing), components=sorted(components), early=early)

    # --------------------------------------------------------------- helpers
    def _part_path(self, name: str, must_exist: bool) -> Path:
        try:
            path = self.project.part_path(check_name(name))
        except ProjectError as exc:
            raise ServiceError(str(exc)) from exc
        if must_exist and not path.is_file():
            raise ServiceError(f"no part named {name!r}")
        return path

    @staticmethod
    def _check(code: str, name: str) -> None:
        try:
            check_part_source(code, where=f"parts/{name}.py")
        except ProvenanceError as exc:
            raise ServiceError(f"{exc}\n\n{PART_TEMPLATE_HINT}") from exc

    def _built(self, name: str) -> dict[str, Any]:
        out = self.regen([name])
        item = next((i for i in out["built"] if i["name"] == name), None)
        return {"part": item, "seconds": out["seconds"]}

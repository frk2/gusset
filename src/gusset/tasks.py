"""Agent tasks: a request that changes the project, staged and reviewed like a pull request.

When the agent's first tool call in a turn would change the project, Gusset opens a *task*. The
task's *sandbox* (``.gusset/staging/tasks/<id>/``) is a copy of the project's files. The agent's
edits go there, and the sandbox has its own service, build cache and history. That history starts
from the project's, so the agent can also undo applied steps inside a task.
``propose_task`` turns what is staged into a revision. A revision holds the files and parts that
changed and the agent's note per change, with before/after numbers and pictures. The user then
approves it, requests changes (the agent revises the same task) or rejects it. Applying a task is
one history step in the project. Nothing changes the project's files before that.

Layout. A task's record is part of the project and goes with it (in git, a copy, an archive); its sandbox is
local only::

    tasks/T-<n>/task.json                the task, its revisions and the user's feedback
    tasks/T-<n>/*.png, *.brep            the report's pictures, the user's markup and the diff's shapes
    .gusset/staging/tasks/T-<n>/         the sandbox while the task is open
    .gusset/staging/markup-pending.png   marks drawn before any task opened

Records written before they moved into the project (``.gusset/tasks/``) move to ``tasks/`` when the project opens
(``migrate_tasks``). The records are Gusset's log of the project, not files the agent edits: a task's sandbox, its
base and its changes leave ``tasks/`` out, and undo does not touch it.

Pure Python: the app adds pictures through ``renderer`` and runs it on its own thread.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import shutil
import tempfile
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

from . import import_review
from .kernel.client import KernelError
from .taskdiff import assembly_changes, names_in, number_changes, scene_of, task_spec


def maker_summary(mid: str, table: dict[str, Any]) -> dict[str, Any]:
    from .makers.added import summary

    return summary(mid, table)

TASKS_DIR = Path("tasks")
LEGACY_TASKS_DIR = Path(".gusset") / "tasks"  # where records were kept before they moved into the project
STAGING_DIR = Path(".gusset") / "staging" / "tasks"
PENDING_MARKUP = Path(".gusset") / "staging" / "markup-pending.png"
SKIP_TOP = {".gusset", ".git", "exports", ".gusset-verify", ".venv", TASKS_DIR.name}
SKIP_ANY = {"__pycache__"}
OPEN = ("open", "proposed", "blocked", "changes")  # a task whose sandbox is live
STATUSES = (*OPEN, "applied", "undone", "reverted", "rejected", "failed")

# Agent tools that only read the project (or act outside its files). Every other tool changes the
# project, so its first call in a turn opens a task.
READ_TOOLS = frozenset({
    "list_project", "get_selection", "read_part", "regen", "dfm", "materials", "list_assembly",
    "joint_frames", "check_assembly", "bridge_context", "propose_bridge", "history", "catalog_search",
    "my_library", "vendor_lookup", "vendor_browse", "makers", "compare_makers", "maker_quote", "maker_page", "mocks",
    "render_view", "part_diff", "catalogs", "inspect_step_parts",
})
# Exports write manufacturing files for the user (exports/, not a project file): in a task they are written from
# its staged parts and copied to the project's exports/ when it is applied.
EXPORT_TOOLS = frozenset({"export", "export_bom"})
# Tools that act on the user's setup rather than the project: always the project's service.
PROJECT_TOOLS = frozenset({"maker_stock", "versions", "catalog_save", "catalog_remove"})
TASK_TOOLS = frozenset({"propose_task", "get_task", "view_markup", "task_review_choice"})


class TaskError(RuntimeError):
    pass


def _now() -> str:
    return dt.datetime.now().astimezone().isoformat(timespec="seconds")


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def migrate_tasks(root: Path) -> list[str]:
    """Move the task records of a project from ``.gusset/tasks/`` into ``tasks/``; returns the ids moved. A record
    already in ``tasks/`` wins; the old copy stays where it was."""
    old, new = Path(root) / LEGACY_TASKS_DIR, Path(root) / TASKS_DIR
    if not old.is_dir():
        return []
    moved = []
    for d in sorted(old.iterdir()):
        if d.is_dir() and (d / "task.json").is_file() and not (new / d.name).exists():
            new.mkdir(parents=True, exist_ok=True)
            shutil.move(str(d), str(new / d.name))
            moved.append(d.name)
    pending = old / "markup-pending.png"
    if pending.is_file():
        pending.unlink()
    try:
        old.rmdir()  # only when nothing is left
    except OSError:
        pass
    return moved


def tasks_dir(root: Path) -> Path:
    """The folder of a project's task records: ``tasks/``, or ``.gusset/tasks/`` for a project whose records have
    not moved yet (read-only callers such as the render CLI do not move them)."""
    new, old = Path(root) / TASKS_DIR, Path(root) / LEGACY_TASKS_DIR
    return old if not new.is_dir() and old.is_dir() else new


def project_files(root: Path) -> dict[str, str]:
    """Every project file under ``root`` (not .gusset/, exports/, the task records or caches), as rel path ->
    sha256."""
    out: dict[str, str] = {}
    for dirpath, dirnames, filenames in os.walk(root):
        rel_dir = Path(dirpath).relative_to(root)
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_ANY and not (rel_dir == Path(".") and d in SKIP_TOP))
        for name in filenames:
            if name.endswith((".gusset-tmp", ".pyc")):
                continue
            rel = (rel_dir / name).as_posix()
            out[rel] = _sha((Path(dirpath) / name).read_bytes())
    return out


def copy_project(src: Path, dst: Path) -> dict[str, str]:
    """Copy the project's files (``project_files``) to ``dst``; returns their manifest."""
    manifest = project_files(src)
    for rel in manifest:
        target = dst / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src / rel, target)
    return manifest


def is_mutating(tool: str, args: dict[str, Any] | None = None) -> bool:
    """Whether an agent tool call changes the project's files (and so belongs in a task)."""
    if tool in READ_TOOLS or tool in PROJECT_TOOLS or tool in TASK_TOOLS or tool in EXPORT_TOOLS:
        return False
    if tool == "component_frames":
        a = args or {}
        return any(a.get(k) for k in ("frames", "spec", "remove")) or bool(a.get("propose"))
    return True


def what_changed(files: list[dict[str, str]]) -> dict[str, Any]:
    """The parts, components and other files a list of changed files touches."""
    parts: dict[str, str] = {}
    comps: dict[str, str] = {}
    other: list[str] = []
    assembly = False
    for f in files:
        p = Path(f["path"])
        if p.parts[0] == "parts" and len(p.parts) == 2 and p.suffix in (".py", ".step", ".stp"):
            # a part's .py decides added/deleted; its imported STEP only modifies it
            if p.suffix == ".py" or p.stem not in parts:
                parts[p.stem] = f["status"] if p.suffix == ".py" else "modified"
        elif p.parts[0] == "components" and len(p.parts) >= 3:
            name = p.parts[1]
            if p.name == "component.toml" or name not in comps:
                comps[name] = f["status"] if p.name == "component.toml" else "modified"
        elif f["path"] == "assembly.py":
            assembly = True
        else:
            other.append(f["path"])
    return {"parts": parts, "components": comps, "assembly": assembly, "other": other}


def snapshot(item: dict[str, Any] | None) -> dict[str, Any] | None:
    """What a report compares for one build of a part or component."""
    if not item:
        return None
    prov = item.get("provenance") or {}
    out: dict[str, Any] = {"ok": bool(item.get("ok")), "tag": prov.get("tag"), "maker": prov.get("maker"),
                           "process": prov.get("process"), "material": prov.get("material")}
    if not item.get("ok"):
        out["error"] = str(item.get("error") or "")[:300]
        return out
    m = item.get("metrics") or {}
    out["volume"] = round(float(m.get("volume") or 0.0), 1)
    size = (m.get("bbox") or {}).get("size")
    if size:
        out["size"] = [round(float(v), 2) for v in size]
    try:
        from .bridge.context import mass_of

        out["mass_g"] = mass_of(item)["grams"]
    except Exception:  # noqa: BLE001 - a material without a density: no mass
        pass
    if "dfm_summary" in item:
        s = item["dfm_summary"]
        out["dfm"] = {"errors": s.get("errors", 0), "warnings": s.get("warnings", 0)}
    return out


def explain_by_name(entries: list[dict[str, Any]], asm_notes: list[dict[str, Any]],
                    scene: dict[str, dict[str, Any]]) -> None:
    """A part or component with no note of its own that another note names (by its name, else by one of its
    instances', "Added 4 × shcs_m3x5 (screw_1, …)" for the component shcs_m3x5) is explained by that note:
    ``explained_by`` lists the notes' numbers, and its changes Gusset measured take the first one's number."""
    notes = [(c["n"], names_in({"part": e["name"], "what": c.get("what", "")}), e["name"])
             for e in entries for c in e["changes"] if c.get("n")]
    notes += [(c["n"], names_in(c), None) for c in asm_notes if c.get("n")]
    for e in entries:
        if e["changes"]:
            continue
        instances = {i.lower() for i, x in scene.items() if x.get("source") == e["name"]}
        others = [(n, words) for n, words, owner in notes if owner != e["name"]]
        # notes that name the component itself; else those naming one of its instances (whose name may be a word)
        by = [n for n, words in others if e["name"].lower() in words] or [n for n, words in others
                                                                          if instances & words]
        if not by:
            continue
        e["explained_by"] = by
        for g in (e.get("diff") or {}).get("groups", []):
            if g.get("pin") == "?":
                g["pin"] = by[0]


def unexplained_parts(entries: list[dict[str, Any]], asm_changes: list[dict[str, Any]],
                      asm_notes: list[dict[str, Any]]) -> list[str]:
    """What a proposal leaves unexplained, which ``propose_task`` refuses: a part or component the task adds,
    removes or changes that no note explains, one it adds or removes with no note saying why, and a component or
    screw the assembly gains or loses with no note (or no why)."""
    why = {c["n"]: bool(str(c.get("why") or "").strip()) for e in entries for c in e["changes"] if c.get("n")}
    why.update({c["n"]: bool(str(c.get("why") or "").strip()) for c in asm_notes if c.get("n")})
    word = {"added": "added", "deleted": "removed", "modified": "changed"}
    out = []
    for e in entries:
        what = f"{e['name']} ({e.get('kind', 'part')} {word[e['status']]})"
        by = [c["n"] for c in e["changes"] if c.get("n")] or e.get("explained_by") or []
        if not by:
            out.append(f"{what}: no note explains it")
        elif e["status"] != "modified" and not any(why.get(n) for n in by):
            out.append(f"{what}: its note does not say why")
    for c in asm_changes:
        if c["kind"] not in ("component", "fastener") or c["change"] not in ("added", "removed"):
            continue
        if c.get("pin") == "?":
            out.append(f"assembly {c['text']}: no note explains it")
        elif not why.get(c["pin"]):
            out.append(f"assembly {c['text']}: note {c['pin']} does not say why")
    return out


def diff_view(task_dir: Path, entry: dict[str, Any], **extra: Any) -> dict[str, Any]:
    """Absolute BREP paths and the text and targets of each matched note (or unexplained group)."""
    diff = entry.get("diff") or {}
    regions = {r["id"]: r for r in diff.get("regions", [])}
    notes = entry.get("changes", [])
    prov = (entry.get("after") or entry.get("before") or {})
    out = {"part": entry["name"], "kind": entry.get("kind", "part"), "pins": [], "groups": [],
           "provenance": {k: prov.get(k) for k in ("tag", "maker", "material", "process") if prov.get(k)}, **extra}
    if entry.get("status") == "added":
        # A new part has no geometric delta. Anchor its review notes to the body, not to individual features.
        # Older tasks kept a region for the whole solid, so its centroid can stand in for the saved anchor.
        point = diff.get("anchor") or next(iter(regions.values()), {}).get("centroid")
        if point is not None:
            out["pins"] = [{"label": str(c["n"]), "point": point, "side": "added", "text": c.get("what", "")}
                           for c in notes if c.get("n")]
            if not notes and entry.get("explained_by"):
                out["pins"] = [{"label": str(entry["explained_by"][0]), "point": point, "side": "added",
                                "text": f"New {entry['name']}"}]
        after = str(task_dir / diff["after"]) if diff.get("after") else None
        return dict(out, additions_only=True, before=None, after=after, added=None, removed=None)
    locations = (diff.get("match") or {}).get("points") or []
    pins = []
    for g in diff.get("groups", []):
        points = g.get("points") or [regions[i]["centroid"] for i in g.get("regions", []) if i in regions]
        if not points:
            continue
        pin = g.get("pin", "?")
        side = "removed" if g.get("kind") == "removed" else "added"
        matched = [(i, note) for i, note in enumerate(notes)
                   if note.get("group") == g["id"] or (pin != "?" and note.get("n") == pin)]
        if matched:
            for i, note in matched:
                at = locations[i] if i < len(locations) else None
                pins.append({"label": str(note["n"]), "point": at or points[0], "unexplained": False,
                             "points": [at, *points] if at and at not in points else points,
                             "side": side, "text": note.get("what") or g.get("text", "")})
        else:
            pins.append({"label": str(pin), "point": points[0], "unexplained": pin == "?",
                         "points": points, "side": side, "text": g.get("text", "")})
    out.update(pins=pins, groups=diff.get("groups", []))
    for key in ("before", "after", "added", "removed"):
        out[key] = str(task_dir / diff[key]) if diff.get(key) else None
    return out


def compact_entry(entry: dict[str, Any]) -> dict[str, Any]:
    """A part entry for the agent: the geometric diff as the changes Gusset found, each with its pin."""
    out = {k: v for k, v in entry.items() if k != "diff"}
    diff = entry.get("diff")
    if diff:
        out["found"] = [{"pin": g.get("pin"), "change": g["text"], "kind": g.get("kind"),
                         "at": (g.get("points") or [None])[0]} for g in diff.get("groups", [])]
        if diff.get("error"):
            out["diff_error"] = diff["error"]
    return out


def assembly_snapshot(asm: dict[str, Any] | None) -> dict[str, Any] | None:
    if asm is None:
        return None
    if not asm.get("ok"):
        return {"ok": False, "error": str(asm.get("error") or "")[:300]}
    return {"ok": True, "instances": len(asm.get("instances", [])), "joints": len(asm.get("joints", [])),
            "dof": asm.get("dof", {}).get("total"), "floating": list(asm.get("floating") or []),
            "errors": asm.get("summary", {}).get("errors", 0), "warnings": asm.get("summary", {}).get("warnings", 0)}


def _error_findings(findings: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    return [f for f in findings or [] if f.get("severity") == "error"]


def _new_by_rule(before: list[dict[str, Any]], after: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The error findings in ``after`` beyond what ``before`` already had, rule by rule."""
    had: dict[str, int] = {}
    for f in before:
        had[f.get("rule", "")] = had.get(f.get("rule", ""), 0) + 1
    out = []
    for f in after:
        rule = f.get("rule", "")
        if had.get(rule, 0) > 0:
            had[rule] -= 1
        else:
            out.append(f)
    return out


def added_errors(touched: dict[str, Any], before: dict[str, dict[str, Any]], after: dict[str, dict[str, Any]],
                 asm_before: dict[str, Any] | None, asm_after: dict[str, Any] | None) -> list[dict[str, Any]]:
    """The errors a staged change adds to the project: a changed part or component that does not build, a DFM error
    its project build did not have, an assembly that stops building or an assembly check error it did not have.
    Errors the project already had do not count. A revision with any of them cannot be approved."""
    out: list[dict[str, Any]] = []
    for name, status in sorted({**touched["parts"], **touched["components"]}.items()):
        if status == "deleted":
            continue
        new = after.get(name) or {}
        old = {} if status == "added" else (before.get(name) or {})
        if not new.get("ok"):
            if status == "added" or old.get("ok"):
                out.append({"part": name, "rule": "build",
                            "message": f"does not build: {str(new.get('error') or 'no result')[:300]}"})
            continue
        for f in _new_by_rule(_error_findings(old.get("dfm")) if old.get("ok") else [], _error_findings(new.get("dfm"))):
            out.append(_blocker(name, f, "dfm"))
    if asm_after is not None:
        if not asm_after.get("ok"):
            if asm_before is None or asm_before.get("ok"):
                out.append({"part": "assembly", "rule": "build",
                            "message": f"does not build: {str(asm_after.get('error') or 'no result')[:300]}"})
        else:
            old = _error_findings((asm_before or {}).get("findings")) if (asm_before or {}).get("ok") else []
            for f in _new_by_rule(old, _error_findings(asm_after.get("findings"))):
                out.append(_blocker("assembly", f, "assembly"))
    return out


def _blocker(part: str, finding: dict[str, Any], default_rule: str) -> dict[str, Any]:
    return {"part": part, "rule": finding.get("rule", default_rule), "message": finding.get("message", ""),
            "refs": [r["id"] for r in finding.get("refs") or [] if r.get("id")],
            **({"components": finding["components"]} if finding.get("components") else {})}


def blocking(task: dict[str, Any]) -> list[dict[str, Any]]:
    """The errors that keep a task's latest revision from being applied (none: it can be approved)."""
    revs = task.get("revisions") or []
    return list(revs[-1].get("errors") or []) if revs else []


def errors_text(errors: list[dict[str, Any]]) -> str:
    return "; ".join(f"{e['part']}: {e['message']}" + (f" [{e['rule']}]" if e["rule"] != "build" else "")
                     for e in errors)


class TaskManager:
    """The project's tasks and the open one's sandbox.

    ``service`` is the project's ``ProjectService``. ``renderer(entries)`` (set by the app) returns
    before/after PNG bytes per part: ``{name: {"before": bytes | None, "after": bytes | None}}``.
    ``listeners`` get ``(kind, task)`` with kind opened, proposed, applied, rejected, changed or discarded.
    """

    def __init__(self, service, auto_apply: bool = False):
        self.service = service
        self.root: Path = service.root
        migrate_tasks(self.root)
        self.dir = self.root / TASKS_DIR
        self.pending_path = self.root / PENDING_MARKUP
        self.auto_apply = auto_apply
        self.renderer: Callable[[list[dict[str, Any]]], dict[str, dict[str, bytes | None]]] | None = None
        self.listeners: list[Callable[[str, dict[str, Any]], None]] = []
        self.sandbox_listeners: list[Callable[[Any], None]] = []  # told when a sandbox service is created
        self.request: str = ""  # the user's message of the turn in progress
        self.turn_active = False
        self.pending_markup: dict[str, Any] | None = None  # marks sent before any task opened
        self._lock = threading.RLock()
        self._sandbox = None
        self.review_choice: tuple[str, int, int] | None = None
        self._open: str | None = next((t["id"] for t in self.tasks() if t["status"] in OPEN), None)
        if self._open and not self.sandbox_root(self._open).is_dir():
            self._set_status(self.get(self._open), "failed", error="its staged files are gone")
            self._open = None
        service.history_listeners.append(self.sync_history)

    # ---------------------------------------------------------------- storage
    def task_dir(self, task_id: str) -> Path:
        return self.dir / task_id

    def sandbox_root(self, task_id: str) -> Path:
        return self.root / STAGING_DIR / task_id

    def _load(self, task_id: str) -> dict[str, Any]:
        path = self.task_dir(task_id) / "task.json"
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise TaskError(f"no task {task_id!r}") from exc

    def _save(self, task: dict[str, Any]) -> None:
        d = self.task_dir(task["id"])
        d.mkdir(parents=True, exist_ok=True)
        task["updated"] = _now()
        tmp = d / "task.json.tmp"
        tmp.write_text(json.dumps(task, indent=1), encoding="utf-8")
        os.replace(tmp, d / "task.json")

    def tasks(self) -> list[dict[str, Any]]:
        """Every task, newest first."""
        out = []
        if self.dir.is_dir():
            for d in self.dir.iterdir():
                f = d / "task.json"
                if f.is_file():
                    try:
                        out.append(json.loads(f.read_text(encoding="utf-8")))
                    except (OSError, json.JSONDecodeError):
                        continue
        return sorted(out, key=lambda t: -int(t.get("n", 0)))

    def get(self, task_id: str | None = None) -> dict[str, Any]:
        task_id = task_id or self._open or next((t["id"] for t in self.tasks()), None)
        if task_id is None:
            raise TaskError("there are no tasks yet")
        return self._load(task_id)

    def public(self, task: dict[str, Any]) -> dict[str, Any]:
        """A task as the agent and the UI read it (without the base manifest)."""
        return {k: v for k, v in task.items()
                if k not in ("base", "proposal_draft", "draft_pending", "choice_notes", "review_followup",
                             "confirmed_materials")}

    @property
    def open_id(self) -> str | None:
        return self._open

    def _emit(self, kind: str, task: dict[str, Any]) -> None:
        for fn in list(self.listeners):
            fn(kind, self.public(task))

    def _set_status(self, task: dict[str, Any], status: str, **extra: Any) -> dict[str, Any]:
        task["status"] = status
        task.update(extra)
        self._save(task)
        self._emit("changed", task)
        return task

    # ---------------------------------------------------------------- sandbox
    def sandbox(self):
        """The open task's service (created, seeded from the project's builds, on first use)."""
        with self._lock:
            if self._open is None:
                return None
            if self._sandbox is None:
                self._sandbox = self._make_sandbox(self._open)
            return self._sandbox

    def _make_sandbox(self, task_id: str):
        from .processes import data
        from .service import ProjectService

        main = self.service
        root = self.sandbox_root(task_id)
        sb = ProjectService(root, main.kernel)
        data.set_project(main.root)  # the UI's materials stay the project's
        sb.history.blobs = main.history.blobs  # content-addressed and shared: undo reaches applied steps
        sb.selection_provider = main.selection_provider
        sb.adopt_bridge_proposals(main)  # a variant proposed before the task opened can be used in it
        for fn in list(self.sandbox_listeners):
            fn(sb)
        seeded = main.kernel.request("seed", src=str(main.root), dst=str(root))
        with sb._lock:
            sb.results = {i["name"]: i for i in seeded["items"]}
        changed = [f["path"] for f in self.changed_files(task_id)]
        if not seeded["items"]:
            sb.regen()  # a new kernel worker has no builds to share
        elif changed:
            sb._rebuild_paths(changed)
        else:
            sb.regen([])
        return sb

    def current(self):
        """The service the agent works on: the open task's sandbox, else the project."""
        return self.sandbox() or self.service

    def ensure_open(self) -> Any:
        """Open a task for a change (the first change of a turn), or reuse the open one."""
        with self._lock:
            if self._open is not None:
                task = self._load(self._open)
                if task["status"] != "open":
                    self._set_status(task, "open")
                return self.sandbox()
            n = max((int(t.get("n", 0)) for t in self.tasks()), default=0) + 1
            task_id = f"T-{n}"
            root = self.sandbox_root(task_id)
            if root.exists():
                shutil.rmtree(root)
            base = copy_project(self.root, root)
            for sub in ("makers",):  # the user's maker consent and live caches
                src = self.root / ".gusset" / sub
                if src.is_dir():
                    shutil.copytree(src, root / ".gusset" / sub)
            log = self.service.history.log_path
            if log.is_file():
                (root / ".gusset" / "history").mkdir(parents=True, exist_ok=True)
                shutil.copy2(log, root / ".gusset" / "history" / "log.json")
            request = self.request.strip()
            title = request.splitlines()[0][:80] if request else f"Task {n}"
            task = {"id": task_id, "n": n, "title": title, "request": request, "status": "open",
                    "created": _now(), "base": base, "revisions": [], "step": None}
            if self.pending_markup:
                markup = dict(self.pending_markup)
                pending = self.pending_path
                if markup.get("image") and pending.is_file():
                    self.task_dir(task_id).mkdir(parents=True, exist_ok=True)
                    os.replace(pending, self.task_dir(task_id) / "r0-markup.png")
                    markup["image"] = "r0-markup.png"
                task["request_markup"] = markup
                self.pending_markup = None
            self._save(task)
            self._open, self._sandbox = task_id, None
            sb = self.sandbox()
            self._emit("opened", task)
            return sb

    def changed_files(self, task_id: str | None = None) -> list[dict[str, str]]:
        """The sandbox's files that differ from the project's when the task opened."""
        task_id = task_id or self._open
        if task_id is None:
            return []
        task = self._load(task_id)
        root = self.sandbox_root(task_id)
        if not root.is_dir():
            return []
        now = project_files(root)
        base = task.get("base", {})
        out = [{"path": p, "status": "added"} for p in now if p not in base]
        out += [{"path": p, "status": "modified"} for p in now if p in base and now[p] != base[p]]
        out += [{"path": p, "status": "deleted"} for p in base if p not in now]
        return sorted(out, key=lambda f: f["path"])

    def staged_makers(self, task_id: str | None = None) -> dict[str, dict[str, Any]]:
        """The makers the task adds for the user (``add_maker``): not project files, saved to the user's
        ``added.toml`` when the task is applied."""
        from .makers import added

        task_id = task_id or self._open
        if task_id is None:
            return {}
        try:
            return added.staged(self.sandbox_root(task_id))
        except Exception:  # noqa: BLE001 - a damaged staged file adds nothing
            return {}

    def _fingerprint(self, files: list[dict[str, str]]) -> str:
        from .makers.added import STAGED

        root = self.sandbox_root(self._open or "")
        h = hashlib.sha256()
        if (root / STAGED).is_file():
            h.update(_sha((root / STAGED).read_bytes()).encode())
        for f in files:
            h.update(f["path"].encode())
            p = root / f["path"]
            h.update(_sha(p.read_bytes()).encode() if p.is_file() else b"-")
        return h.hexdigest()

    def _drop_sandbox(self, task_id: str) -> None:
        root = self.sandbox_root(task_id)
        try:
            self.service.kernel.drop_overlay(root)
        except Exception:  # noqa: BLE001 - a dead kernel forgets everything anyway
            pass
        shutil.rmtree(root, ignore_errors=True)
        if self._open == task_id:
            self._open, self._sandbox = None, None

    # ---------------------------------------------------------------- propose
    def propose(self, title: str | None = None, summary: str = "", changes: list[dict[str, Any]] | None = None,
                auto: bool = False, fix_options: list[dict[str, Any]] | None = None) -> dict[str, Any]:
        """Make what is staged the task's next revision: the changed files and parts, before and after,
        the agent's notes per change and the report's pictures. Then it waits for the user."""
        with self._lock:
            if self._open is None:
                raise TaskError("no task is open: make a change first (it opens a task), then propose it")
            task = self._load(self._open)
            sb = self.sandbox()
            files = self.changed_files()
            makers = self.staged_makers()
            if not files and not makers:
                raise TaskError(f"{task['id']} has no changes to propose")
            last = (task.get("revisions") or [None])[-1]
            draft = task.get("proposal_draft") or {}
            remembered = draft.get("changes") or []
            choice_notes = task.get("choice_notes") or []
            notes = [dict(c) for c in (changes or []) if isinstance(c, dict)]
            if auto or task.get("review_followup"):
                # An automatic revision or an exact card choice must not erase the review the user was reading.
                notes = [c for c in remembered if c not in notes] + notes
                title = title or draft.get("title")
                summary = summary or draft.get("summary") or ""
            notes += [c for c in choice_notes if c not in notes]
            fixes = fix_options if fix_options is not None else draft.get("fix_options") or []
            task["proposal_draft"] = {"title": title, "summary": summary, "changes": notes, "fix_options": fixes}
            task["draft_pending"] = True
            self._save(task)  # also retain a refused attempt's notes for the end-of-turn fallback
            touched = what_changed(files)
            names = sorted(n for n, s in {**touched["parts"], **touched["components"]}.items() if s != "deleted")
            built = {}
            if names:
                parts = [n for n in names if n in touched["parts"]]
                sb.regen(parts, components=[n for n in names if n in touched["components"]] or None)
                built = dict(sb.results)
            main = self.service
            errors = added_errors(touched, main.results, built, main.assembly, sb.assembly)
            entries = []
            rev = len(task["revisions"]) + 1
            for kind, group in (("part", touched["parts"]), ("component", touched["components"])):
                for name, status in sorted(group.items()):
                    mine = [c for c in notes if c.get("part") == name]
                    entry = {"name": name, "kind": kind, "status": status,
                             "before": snapshot(main.results.get(name)) if status != "added" else None,
                             "after": snapshot(built.get(name)) if status != "deleted" else None,
                             "changes": [{k: c[k] for k in ("what", "why", "mark", "where") if c.get(k)}
                                         for c in mine]}
                    if kind == "part" and status != "deleted":
                        meta = {k: v for c in mine if isinstance(c.get("import_review"), dict)
                                for k, v in c["import_review"].items()}
                        imported = import_review.review(sb, built.get(name) or {}, meta,
                                                        task.get("confirmed_materials", {}).get(name))
                        if imported:
                            entry["import_review"] = imported
                            entry["material_alternatives"] = meta.get("alternatives") or []
                    # Keep a new part's build too, even though there is no prior geometry to compare.
                    entry["diff"] = self._diff_part(task["id"], rev, name,
                                                    main.results.get(name) if status != "added" else None,
                                                    built.get(name) if status != "deleted" else None, mine,
                                                    addition=status == "added")
                    entries.append(entry)
            unexplained, no_change = self._number(entries, notes)
            names_known = {e["name"] for e in entries}
            after_asm = sb.assembly
            asm_changes = self._assembly_changes(task["id"], rev, main, sb, {**touched["parts"],
                                                                                **touched["components"]})
            asm_names = {n for c in asm_changes for n in (c["name"], *c["instances"])}
            asm_notes = [c for c in notes if c.get("what") and (
                c.get("part") in ("assembly", "project") or (c.get("part") not in names_known
                                                             and c.get("part") in asm_names))]
            first = 1 + sum(len(e["changes"]) for e in entries)
            numbered = number_changes(asm_changes, asm_notes, first)
            if asm_notes:
                unexplained += [{"part": "assembly", "text": c["text"], "group": c["id"]} for c in asm_changes
                                if c["pin"] == "?"]
            unmatched = [c for c in notes if c.get("part") and c["part"] not in names_known
                         and c["part"] not in ("assembly", "project") and not any(c is a for a in asm_notes)]
            explain_by_name(entries, numbered, {**scene_of(main.assembly), **scene_of(after_asm)})
            undescribed = ([e["name"] for e in entries if not e["changes"] and not e.get("explained_by")]
                           if notes or not auto else [])
            if asm_changes and not asm_notes and (notes or not auto):
                undescribed.append("assembly")
            if not auto and not errors:
                missing = unexplained_parts(entries, asm_changes, numbered)
                if missing:
                    raise TaskError(
                        f"{task['id']} was not proposed: every part or component the task adds, removes or changes "
                        "needs a note, and one that is added or removed needs a short why. "
                        + "; ".join(missing) + ". Add the notes to changes ({\"part\": <its name, or \"assembly\" "
                        "naming the instance or joint>, \"what\": ..., \"why\": ...}) and call propose_task again.")
            marks_open = []
            feedback = (last or {}).get("feedback") or task.get("request_markup")
            if feedback:
                used = {str(c.get("mark", "")).upper() for c in notes if c.get("mark")}
                marks_open = [m["label"] for m in feedback.get("marks", []) if m["label"].upper() not in used]
            revision = {
                "rev": rev, "when": _now(), "title": (title or task["title"]).strip()[:120],
                "summary": summary.strip() or ("The agent staged these changes but did not describe them."
                                                if auto and not notes else ""), "files": files, "parts": entries,
                "assembly": {"changed": touched["assembly"],
                             "before": assembly_snapshot(main.assembly),
                             "after": assembly_snapshot(after_asm),
                             "changes": asm_changes,
                             "notes": [{k: c[k] for k in ("n", "what", "why", "mark", "changes") if c.get(k)}
                                       for c in numbered]},
                "scene": {"before": scene_of(main.assembly), "after": scene_of(after_asm)},
                "other": touched["other"],
                "makers": [maker_summary(mid, t) for mid, t in makers.items()],
                "assembly_notes": [c["what"] for c in asm_notes],
                "checks": {"unmatched": unmatched, "undescribed": undescribed, "marks_open": marks_open,
                           "unexplained": unexplained, "no_change": no_change},
                "errors": errors, "auto": auto and not notes, "images": {}, "feedback": None,
                "fingerprint": self._fingerprint(files),
            }
            revision["review_options"] = self._review_options(task, revision, fixes, built, sb)
            task["title"] = revision["title"]
            task["revisions"].append(revision)
            for key in ("choice_notes", "review_followup", "draft_pending"):
                task.pop(key, None)
            self._save(task)
        self._render(task, revision, built)
        with self._lock:
            task = self._load(task["id"])
            task["status"] = "blocked" if errors else "proposed"
            self._save(task)
        self._emit("proposed", task)
        if self.auto_apply and not self.turn_active and not errors:
            return self.apply(task["id"])
        return self.report(task)

    def _review_options(self, task, rev, fixes, built, sb) -> list[dict[str, Any]]:
        options = []
        for entry in rev["parts"]:
            alternate = entry.pop("material_alternatives", [])
            if not (review := entry.get("import_review")):
                continue
            name = entry["name"]
            plan = import_review.recipe(sb, name)
            if plan and review["material_status"] == "suggested":
                options.append({"kind": "confirm", "part": name, "maker": review["maker"], "material": review["material"],
                                "label": f"Confirm {review['material_label']}", "why": "Keep the current material and maker.",
                                "stock": review["stock"]})
            seen = {(review["maker"], review["material"])}
            for alt in alternate if plan and isinstance(alternate, list) else []:
                if not isinstance(alt, dict) or not all(isinstance(alt.get(k), str) and alt[k].strip()
                                                        for k in ("maker", "material", "tradeoff")):
                    continue
                chosen = import_review.material_option(sb, built[name], alt["maker"], alt["material"])
                if chosen is None or (key := (chosen["maker"], chosen["material"])) in seen:
                    continue
                seen.add(key)
                options.append({**chosen, "kind": "material", "part": name, "label": f"Use {chosen['material']}",
                                "why": alt["tradeoff"]})
            corners = next((i for i, e in enumerate(rev["errors"])
                            if e["part"] == name and e["rule"] == "machined.internal_radius"), None)
            if plan and corners is not None and not plan.options.get("round_corners"):
                candidate = self._repair_option(task["id"], rev["rev"], sb, built[name], plan)
                if candidate:
                    options.append({**candidate, "kind": "repair", "part": name, "blocker": corners,
                                    "edits_geometry": True})
        for fix in fixes:
            if not isinstance(fix, dict) or not all(isinstance(fix.get(k), str) and fix[k].strip()
                                                    for k in ("part", "rule", "label", "what", "why")):
                continue
            refs = fix.get("refs", [])
            if (not isinstance(refs, list) or not all(isinstance(r, str) for r in refs)
                    or not isinstance(fix.get("edits_geometry"), bool)):
                continue
            # Never attach a suggestion meant for another finding of the same rule.
            matches = [i for i, err in enumerate(rev["errors"])
                       if (err["part"], err["rule"]) == (fix["part"], fix["rule"])
                       and ("blocker_message" not in fix or err["message"] == fix["blocker_message"])]
            if len(matches) > 1 and refs:
                matches = [i for i in matches if set(refs).intersection(rev["errors"][i].get("refs", []))]
            if len(matches) == 1:
                options.append({**{k: fix[k] for k in ("part", "label", "what", "why", "edits_geometry")},
                                "kind": "fix", "blocker": matches[0],
                                "refs": refs or rev["errors"][matches[0]].get("refs", [])})
        return options

    def _repair_option(self, tid, rev, sb, item, plan) -> dict[str, Any] | None:
        with tempfile.TemporaryDirectory(prefix="gusset-review-repair-") as folder:
            try:
                candidate = sb.kernel.request("preview_import_repair", project=str(sb.root), name=plan.name,
                                              path=str(sb.root / "parts" / plan.file), maker=plan.maker,
                                              args=plan.args, options=plan.options, baseline=item["dfm"], out=folder)
            except KernelError:
                return None  # an unverified repair isn't actionable
            if not candidate:
                return None
            out = {k: candidate[k] for k in ("what", "why", "refs", "metrics", "remaining", "added_volume")}
            out.update(label="Use verified corner repair", plan=candidate["options"])
            if self.renderer:
                try:
                    pictures = self.renderer([candidate["render"]]).get(plan.name, {})
                    for side in ("before", "after"):
                        if pictures.get(side):
                            name = f"r{rev}-{plan.name}-repair-{side}.png"
                            (self.task_dir(tid) / name).write_bytes(pictures[side])
                            out.setdefault("preview", {})[side] = name
                except Exception:  # noqa: BLE001 - the kernel verification still holds without a picture
                    pass
            return out

    def _review_option(self, task_id: str, rev: int, option: int) -> dict[str, Any]:
        if self._open != task_id:
            raise TaskError("This task is no longer open for review.")
        task = self._load(task_id)
        last = (task["revisions"] or [{}])[-1]
        options = last.get("review_options") or []
        if (task["status"] not in ("proposed", "blocked") or last.get("rev") != rev
                or not 0 <= option < len(options) or last.get("fingerprint") != self._fingerprint(self.changed_files())):
            raise TaskError("This option is no longer current. Use the latest task card.")
        return options[option]

    def select_review_option(self, task_id: str, rev: int, option: int) -> dict[str, Any]:
        """Only the app can grant one choice, for the exact card the user clicked."""
        with self._lock:
            self._require_open(task_id)
            chosen = self._review_option(task_id, rev, option)
            self.review_choice = (task_id, rev, option)
            return chosen

    def take_review_option(self, task: str, rev: int, option: int) -> dict[str, Any]:
        with self._lock:
            if not self.turn_active or self.review_choice != (task, rev, option):
                raise TaskError("No matching task card option was selected by the user.")
            chosen = self._review_option(task, rev, option)
            self.review_choice = None
            record = self._load(task)
            record["review_followup"] = True
            if chosen["kind"] == "fix":
                self._save(record)
                return {"task": task, **chosen, "note": "Stage only this chosen option and propose this task again."}
            sb = self.sandbox()
            if chosen["part"] not in sb.results:
                sb.regen([chosen["part"]])
            result = import_review.revise(sb, chosen["part"], chosen)
            prov = result["provenance"]
            note = {"part": chosen["part"], "what": chosen.get("what", chosen["label"]), "why": chosen["why"]}
            if chosen["kind"] in ("confirm", "material"):
                record.setdefault("confirmed_materials", {})[chosen["part"]] = {
                    "maker": prov["maker"], "material": prov["material"]}
                if chosen["kind"] == "material":
                    note["import_review"] = {"reason": chosen["why"], "material_status": "confirmed"}
            record.setdefault("choice_notes", []).append(note)
            self._save(record)
            return {"task": task, **result, "change": note, "note": "Recheck the assembly and propose this task again."}

    def _diff_part(self, task_id: str, rev: int, name: str, before: dict[str, Any] | None,
                   after: dict[str, Any] | None, notes: list[dict[str, Any]], *,
                   addition: bool = False) -> dict[str, Any] | None:
        """Keep the builds, geometry changes and note matches with the task. For an addition in a proposal,
        only keep its build and a whole-part anchor. The staged diff tools can still ask for the measured delta."""
        from .partdiff import match_notes, settings, where_faces

        d = self.task_dir(task_id)
        d.mkdir(parents=True, exist_ok=True)
        prefix = f"r{rev}-{name}-"
        kept: dict[str, str] = {}
        for side, item in (("before", before), ("after", after)):
            if item and item.get("ok") and item.get("brep") and Path(item["brep"]).is_file():
                shutil.copy2(item["brep"], d / f"{prefix}{side}.brep")
                kept[side] = f"{prefix}{side}.brep"
        if not kept:
            return None
        if addition:
            box = ((after or {}).get("metrics") or {}).get("bbox") or {}
            anchor = [(a + b) / 2 for a, b in zip(box["min"], box["max"], strict=True)] if box else None
            return {**kept, "anchor": anchor, "regions": [], "features": [], "groups": []}
        faces = sorted({i for c in notes for i in where_faces(c.get("where"))})
        try:
            raw = self.service.kernel.diff(d / kept["before"] if "before" in kept else None,
                                           d / kept["after"] if "after" in kept else None, d, prefix, faces)
        except Exception as exc:  # noqa: BLE001 - a boolean that fails: the report says so and keeps its pictures
            return {**kept, "error": str(exc)[:300], "groups": [], "regions": [], "features": []}
        match = match_notes(raw["groups"], raw["regions"], notes, raw.get("faces"), settings()["match_distance"])
        return {**kept, "added": Path(raw["added"]).name if raw.get("added") else None,
                "removed": Path(raw["removed"]).name if raw.get("removed") else None,
                "regions": raw["regions"], "features": raw["features"], "groups": raw["groups"], "match": match}

    def _assembly_changes(self, task_id: str, rev: int, main, sb, touched: dict[str, str]) -> list[dict[str, Any]]:
        """The assembly's changes (``taskdiff.assembly_changes``) with the BREPs of the instances they add, remove or
        move kept with the task (``file``), as the part diffs' builds are."""
        centers: dict[str, list[float]] = {}
        for results in (main.results, sb.results):
            for name, item in results.items():
                box = ((item or {}).get("metrics") or {}).get("bbox") or {}
                if box.get("min") and box.get("max"):
                    centers[name] = [(a + b) / 2.0 for a, b in zip(box["min"], box["max"], strict=False)]
        changes = assembly_changes(main.assembly, sb.assembly, centers, touched)
        d = self.task_dir(task_id)
        for c in changes:
            for b in c["bodies"]:
                brep = b.pop("brep", None)
                side = "before" if b["kind"] == "removed" else "after"
                fname = f"r{rev}-{b['source']}-{side}.brep"
                if brep and Path(brep).is_file():
                    d.mkdir(parents=True, exist_ok=True)
                    if not (d / fname).is_file():
                        shutil.copy2(brep, d / fname)
                    b["file"] = fname
        return changes

    def task_diff_spec(self, task_id: str, rev: int | None = None) -> dict[str, Any]:
        """What the viewer needs to show a whole task's diff (``taskdiff.task_spec``)."""
        try:
            return task_spec(self.task_dir(task_id), self._load(task_id), rev)
        except ValueError as exc:
            raise TaskError(str(exc)) from exc

    @staticmethod
    def _number(entries: list[dict[str, Any]], notes: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        """Number the notes as the card does (in part order, then the assembly's) and give each change group the
        number of the note that answers it: ``pin`` is that number, or "?" for a change no note explains.
        Returns the unexplained changes and the located notes with no change near them."""
        n = 0
        unexplained, no_change = [], []
        for e in entries:
            diff = e.get("diff") or {}
            match = diff.get("match") or {"notes": [], "unexplained": [], "no_change": []}
            pins: dict[str, int] = {}
            for i, c in enumerate(e["changes"]):
                n += 1
                c["n"] = n
                gid = match["notes"][i] if i < len(match["notes"]) else None
                if gid:
                    c["group"] = gid
                    pins.setdefault(gid, n)
                if i in match.get("no_change", []):
                    no_change.append({"part": e["name"], "what": c.get("what", ""), "n": n})
            also = {gid: e["changes"][i]["n"] for gid, i in (match.get("also") or {}).items()
                    if i < len(e["changes"])}
            for g in diff.get("groups", []):
                g["pin"] = pins.get(g["id"], also.get(g["id"], "?"))
                if g["pin"] == "?" and e["changes"]:
                    unexplained.append({"part": e["name"], "text": g["text"], "group": g["id"]})
        return unexplained, no_change

    def _staged(self, part: str) -> dict[str, Any]:
        """The diff of one part so far in the open task (the project's build against the staged one); its
        changes are numbered in order."""
        with self._lock:
            sb = self.sandbox()
            if sb is None:
                raise TaskError("no task is open")
            before, after = self.service.results.get(part), sb.results.get(part)
            if before is None and after is None:
                raise TaskError(f"no part named {part!r} in the project or the task")
            d = self._diff_part(self._open, 0, part, before, after, [])
        if d is None:
            raise TaskError(f"{part!r} does not build in the project or the task")
        if d.get("error"):
            raise TaskError(f"the diff of {part!r} failed: {d['error']}")
        for i, g in enumerate(d["groups"], 1):
            g["pin"] = i
        return {"diff": d, "after": snapshot(after), "before": snapshot(before)}

    def staged_diff(self, part: str) -> dict[str, Any]:
        """What the open task changed in one part so far (``part_diff`` in a task)."""
        from .partdiff import compact

        d = self._staged(part)["diff"]
        return {"part": part, "from": "project", "to": f"{self._open} (staged)", **compact(d)}

    def staged_view(self, part: str) -> dict[str, Any]:
        """The open task's diff of one part so far, as the viewer shows it (``render_view(diff=part)``)."""
        entry = {"name": part, **self._staged(part)}
        return diff_view(self.task_dir(self._open or ""), entry)

    def diff_spec(self, task_id: str, part: str, rev: int | None = None) -> dict[str, Any]:
        """What the viewer needs to show a task's diff of one part: the revision's two builds, the added and
        removed solids (absolute paths) and the pins."""
        task = self._load(task_id)
        revs = [r for r in task["revisions"] if rev is None or r["rev"] == rev]
        if not revs:
            raise TaskError(f"{task_id} has no revision {rev}")
        r = revs[-1]
        e = next((x for x in r["parts"] if x["name"] == part), None)
        if e is None or not e.get("diff"):
            raise TaskError(f"{task_id} rev {r['rev']} has no diff of {part!r}")
        return diff_view(self.task_dir(task_id), e, title=f"{part} · {task_id} rev {r['rev']}", task=task_id,
                         rev=r["rev"])

    def _render(self, task: dict[str, Any], revision: dict[str, Any], built: dict[str, dict[str, Any]]) -> None:
        if self.renderer is None:
            return
        d = self.task_dir(task["id"])
        jobs = []
        for e in revision["parts"]:
            if e.get("diff") and (e["diff"].get("before") or e["diff"].get("after")):
                job = diff_view(d, e)
                job["name"] = e["name"]
                jobs.append(job)
        if not jobs:
            return
        try:
            pictures = self.renderer(jobs)
        except Exception as exc:  # noqa: BLE001 - a report without pictures is still a report
            pictures, revision["render_error"] = {}, str(exc)
        d = self.task_dir(task["id"])
        images: dict[str, dict[str, str]] = {}
        for name, pair in pictures.items():
            for side in ("before", "after"):
                if pair.get(side):
                    fname = f"r{revision['rev']}-{name}-{side}.png"
                    (d / fname).write_bytes(pair[side])
                    images.setdefault(name, {})[side] = fname
        with self._lock:
            task = self._load(task["id"])
            for r in task["revisions"]:
                if r["rev"] == revision["rev"]:
                    r["images"] = images
                    if revision.get("render_error"):
                        r["render_error"] = revision["render_error"]
            self._save(task)

    def report(self, task: dict[str, Any] | str) -> dict[str, Any]:
        """What the agent gets back from propose_task: the revision's summary, without pictures."""
        task = self._load(task) if isinstance(task, str) else task
        r = task["revisions"][-1]
        asm = {k: v for k, v in r["assembly"].items() if k not in ("changes", "notes")}
        if r["assembly"].get("changes"):
            asm["found"] = [{"pin": c.get("pin"), "change": c["text"], "at": c.get("point")}
                            for c in r["assembly"]["changes"]]
        return {"task": task["id"], "rev": r["rev"], "status": task["status"], "title": r["title"],
                "files": r["files"], "parts": [compact_entry(e) for e in r["parts"]], "assembly": asm,
                **({"makers": r["makers"]} if r.get("makers") else {}),
                "checks": r["checks"], "errors": r.get("errors") or [],
                "note": ("Shown to the user as a card with part pictures. Wait for them to approve, ask "
                         "for changes or reject it; never apply it yourself.") if task["status"] == "proposed" else
                        "Shown as a blocked card with your notes and options. No approval is possible until "
                        "the new errors are resolved." if task["status"] == "blocked" else
                        f"{task['id']} is {task['status']}"}

    def end_turn(self) -> dict[str, Any] | None:
        """The agent's turn ended: propose what it staged but did not propose (or changed after
        proposing); forget a task that staged nothing."""
        with self._lock:
            self.turn_active = False
            self.review_choice = None
            if self._open is None:
                return None
            task = self._load(self._open)
            files = self.changed_files()
            makers = self.staged_makers()
            last = task["revisions"][-1] if task["revisions"] else None
            stale = bool(files or makers) and (
                task.get("choice_notes") or task.get("draft_pending")
                or not (last and last.get("fingerprint") == self._fingerprint(files)))
            if not files and not makers and not task["revisions"]:
                tid = task["id"]
                self._drop_sandbox(tid)
                shutil.rmtree(self.task_dir(tid), ignore_errors=True)
                self._emit("discarded", task)
                return None
            status = "blocked" if blocking(task) else "proposed"
            if not stale and task["status"] != status:
                self._set_status(task, status)
        if stale:
            self.propose(auto=True)
        task = self._load(task["id"])
        if (self.auto_apply and task["status"] == "proposed" and self._open == task["id"]
                and not blocking(task)):
            try:
                self.apply(task["id"])
            except TaskError as exc:
                self._set_status(task, "proposed", error=str(exc))
            task = self._load(task["id"])
        return task

    # ------------------------------------------------------------------ apply
    def _require_open(self, task_id: str) -> dict[str, Any]:
        if self.turn_active:
            raise TaskError("the agent is still working on it: wait for its turn to end (or stop it)")
        task = self._load(task_id)
        if task["status"] not in OPEN or self._open != task_id:
            raise TaskError(f"{task_id} is {task['status']}, not open for review")
        return task

    def apply(self, task_id: str) -> dict[str, Any]:
        """Write the task's staged files into the project as one history step, rebuild, and roll it
        back if anything that built in the sandbox fails to build here. Only the user's click (or
        auto-apply, which the user turned on) calls this."""
        main = self.service
        with self._lock:
            task = self._require_open(task_id)
            files = self.changed_files(task_id)
            makers = self.staged_makers(task_id)
            if not files and not makers:
                raise TaskError(f"{task_id} has no changes to apply")
            if blocking(task):
                raise TaskError(f"{task_id} cannot be applied: it adds errors ({errors_text(blocking(task))}). "
                                "Ask the agent to fix them (Change), or reject it")
            base = task.get("base", {})
            conflicts = []
            for f in files:
                p = self.root / f["path"]
                cur = _sha(p.read_bytes()) if p.is_file() else None
                if cur != base.get(f["path"]):
                    conflicts.append(f["path"])
            if conflicts:
                raise TaskError(f"{', '.join(conflicts)} changed in the project since {task_id} opened; reject it "
                                "and ask again")
            sb_root = self.sandbox_root(task_id)
            rev = task["revisions"][-1]["rev"] if task["revisions"] else 0
            title = f"{task_id}: {task['title']}"
            paths = [f["path"] for f in files]
            touched = what_changed(files)
            sandbox = self._sandbox
            store = main.versions
            had = store.latest() if store is not None else {}
            cur_before = store.parts() if store is not None else {}
            info: dict[str, Any] = {"task": task_id, "rev": rev}
            bridges = sandbox.applied_bridges() if sandbox is not None else []
            if bridges:
                info["bridges"] = bridges  # the bridge variants the task applied: their cards show Applied
            if makers:
                info["makers"] = sorted(makers)
            step = None
            with main._lock:
                if files:
                    step = self._apply_files(task_id, main, files, sandbox, touched, title, info, had, sb_root)
                if makers:
                    self._save_makers(main, makers)
            exported = self._copy_exports(sb_root)
            self._drop_sandbox(task_id)
            task = self._load(task_id)
            if store is not None:
                now = store.parts()
                task["versions"] = {n: [cur_before.get(n), now.get(n)] for n in sorted(touched["parts"])
                                    if now.get(n) != cur_before.get(n) or n not in now}
            task.update(status="applied", step=step["id"] if step else None, applied_rev=rev, applied=_now())
            self._save(task)
        self._emit("applied", task)
        return {"task": task_id, "applied": True, "rev": rev, "step": task["step"], "files": paths,
                "makers": sorted(makers), "exports": exported, "assembly": assembly_snapshot(main.assembly)}

    def _apply_files(self, task_id: str, main, files: list[dict[str, str]], sandbox, touched: dict[str, Any],
                     title: str, info: dict[str, Any], had: dict[str, int], sb_root: Path) -> dict[str, Any] | None:
        """Write the task's files into the project as one history step and rebuild; roll back when something
        that built in the sandbox does not build here."""
        paths = [f["path"] for f in files]
        tx = main.history.transaction(title, kind="task", info=info)
        for f in files:
            if f["status"] == "deleted":
                tx.delete(f["path"])
            else:
                tx.write(f["path"], (sb_root / f["path"]).read_bytes())
        try:
            main._rebuild_paths(paths)
        except Exception as exc:
            tx.rollback()
            main._rebuild_paths(paths)
            self._forget_versions(had)
            raise TaskError(f"{task_id} was rolled back: {exc}") from exc
        staged_ok = {n for n, i in (sandbox.results.items() if sandbox else []) if i.get("ok")}
        names = set(touched["parts"]) | set(touched["components"])
        failed = [n for n in names if n in staged_ok and not (main.results.get(n) or {}).get("ok")]
        sb_asm_ok = bool(sandbox and (sandbox.assembly or {}).get("ok"))
        if failed or (sb_asm_ok and not (main.assembly or {}).get("ok")):
            tx.rollback()
            main._rebuild_paths(paths)
            self._forget_versions(had)
            why = ", ".join(failed) or "assembly.py"
            raise TaskError(f"{task_id} was rolled back (no files changed): {why} did not build in the project")
        return tx.commit()

    @staticmethod
    def _save_makers(main, makers: dict[str, dict[str, Any]]) -> None:
        """The makers a task adds go to the user's ``added.toml`` (every project), not the project; a part that
        already names one of them (a maker replaced) rebuilds with its new data."""
        from .makers import added
        from .makers.base import MakerError

        try:
            added.save(makers)
        except MakerError as exc:
            raise TaskError(f"the maker could not be saved: {exc}") from exc
        users = [n for n, i in main.results.items() if (i.get("provenance") or {}).get("maker") in makers]
        if users:
            main.regen(users)

    def _forget_versions(self, had: dict[str, int]) -> None:
        """An apply that rolled back: drop the versions its rebuild recorded."""
        store = self.service.versions
        if store is None:
            return
        for name, last in store.latest().items():
            for v in range(had.get(name, 0) + 1, last + 1):
                store.forget(name, v)

    def _copy_exports(self, sb_root: Path) -> list[str]:
        """Manufacturing files the agent exported from the staged parts go to the project's exports/."""
        src = sb_root / "exports"
        out = []
        if src.is_dir():
            for f in sorted(src.rglob("*")):
                if f.is_file():
                    rel = f.relative_to(sb_root)
                    (self.root / rel).parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(f, self.root / rel)
                    out.append(rel.as_posix())
        return out

    def reject(self, task_id: str) -> dict[str, Any]:
        with self._lock:
            task = self._require_open(task_id)
            self._drop_sandbox(task_id)
            task = self._set_status(task, "rejected", rejected=_now())
        self._emit("rejected", task)
        return {"task": task_id, "rejected": True}

    def request_changes(self, task_id: str | None, note: str, marks: list[dict[str, Any]] | None = None,
                        image: bytes | None = None, camera: dict[str, Any] | None = None) -> dict[str, Any]:
        """The user's feedback: a note and marks drawn on the view (each with a label, its kind,
        note and the faces under it), with the marked-up picture. On an open task it goes on its latest
        revision and the agent revises the task; without one it goes with the next request."""
        feedback = {"when": _now(), "note": (note or "").strip(), "marks": list(marks or []),
                    "camera": camera, "image": None}
        with self._lock:
            if task_id is None:
                if image:
                    self.pending_path.parent.mkdir(parents=True, exist_ok=True)
                    self.pending_path.write_bytes(image)
                    feedback["image"] = self.pending_path.name
                self.pending_markup = feedback
                return feedback
            task = self._require_open(task_id)
            rev = task["revisions"][-1] if task["revisions"] else None
            if image:
                fname = f"r{rev['rev'] if rev else 0}-markup.png"
                (self.task_dir(task_id) / fname).write_bytes(image)
                feedback["image"] = fname
            if rev is not None:
                rev["feedback"] = feedback
            else:
                task["request_markup"] = feedback
            self._set_status(task, "changes")
        return feedback

    def markup_image(self, task_id: str | None = None) -> bytes:
        """The latest marked-up picture of a task (or the one sent before any task opened)."""
        if task_id is None and self.pending_markup and self.pending_markup.get("image"):
            return self.pending_path.read_bytes()
        task = self.get(task_id)
        candidates = [r.get("feedback") for r in reversed(task["revisions"])] + [task.get("request_markup")]
        for fb in candidates:
            if fb and fb.get("image"):
                return (self.task_dir(task["id"]) / fb["image"]).read_bytes()
        raise TaskError(f"{task['id']} has no markup")

    # ---------------------------------------------------------------- history
    def revert_plan(self, task_id: str) -> dict[str, Any]:
        """What Revert to ``task_id`` would do: the files it writes back (``files``), the ones changed outside
        Gusset since (``outside``), and the later tasks and other steps it takes back (``tasks``, ``steps``)."""
        task = self._load(task_id)
        if task["status"] not in ("applied", "reverted") or task.get("step") is None:
            raise TaskError(f"{task_id} is {task['status']}: only an applied task can be reverted to")
        try:
            plan = self.service.history.revert_plan(task["step"])
        except Exception as exc:  # noqa: BLE001 - a HistoryError, said plainly
            raise TaskError(str(exc)) from exc
        later_tasks = [(s.get("info") or {}).get("task") for s in plan["later"] if s.get("kind") == "task"]
        return {"task": task_id, "step": task["step"], "files": sorted(plan["files"]), "outside": plan["outside"],
                "tasks": [t for t in later_tasks if t],
                "steps": [s["title"] for s in plan["later"] if s.get("kind") != "task"]}

    def revert_to(self, task_id: str) -> dict[str, Any]:
        """Put the project back as it was right after ``task_id`` was applied, as one undoable step. Later tasks
        stay recorded, marked reverted (undoing the revert brings them back). Only the user's click calls this;
        no task may be open."""
        with self._lock:
            if self._open is not None:
                raise TaskError(f"{self._open} is open: approve or reject it before reverting")
            task = self._load(task_id)
            plan = self.revert_plan(task_id)
            if not plan["files"]:
                raise TaskError(f"nothing changed since {task_id}")
            out = self.service.revert_to(task["step"], f"Revert to {task_id}: {task['title']}",
                                         info={"revert_to": task_id})
        self._emit("reverted", self._load(task_id))
        return {"task": task_id, "reverted": True, "step": out["step"], "files": out["files"],
                "tasks": plan["tasks"]}

    def sync_history(self) -> None:
        """After an undo, redo or revert in the project: an applied task whose step is undone is undone; one a
        later revert took back is reverted; either is applied again when its step is live again."""
        try:
            history = self.service.history
            steps = {s["id"]: s for s in history.steps()}
            live = history.live_steps()
        except Exception:  # noqa: BLE001 - an unreadable log: leave the tasks as they are
            return
        for task in self.tasks():
            if task.get("step") is None or task["status"] not in ("applied", "undone", "reverted"):
                continue
            step = steps.get(task["step"])
            applied = bool(step and step.get("applied") and (step.get("info") or {}).get("task") == task["id"])
            status = "undone" if not applied else "applied" if task["step"] in live else "reverted"
            if status != task["status"]:
                self._set_status(task, status)

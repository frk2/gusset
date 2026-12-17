"""Agent tasks: a request that changes the project, staged and reviewed like a pull request.

Every agent conversation that changes the project is a *task*: its own agent (a Claude session), its own
conversation and its own *sandbox*. Several tasks can be open at once; each agent's tools work on its task's
sandbox. A task starts when the dispatcher (the main agent) hands a request to a new task agent, when a UI shortcut
starts one, or (without an agent id, as the standalone tests do) on the first change. The
task's *sandbox* (``.gusset/staging/tasks/<id>/``) is a copy of the project's files. The agent's
edits go there, and the sandbox has its own service, build cache and history. That history starts
from the project's, so the agent can also undo applied steps inside a task.
``propose_task`` turns what is staged into a revision. A revision holds the files and parts that
changed and the agent's note per change, with before/after numbers and pictures. The user then
approves it, requests changes (the agent revises the same task) or rejects it. Applying a task is
one history step in the project. Nothing changes the project's files before that.

Layout. A task's record is part of the project and goes with it (in git, a copy, an archive); its sandbox is
local only::

    tasks/T-<n>/task.json                the task, its revisions, the user's feedback and the agent's cards
    tasks/T-<n>/chat.json                the task agent's conversation, as the app shows it
    tasks/T-<n>/drawn/<part>.py          the fallback "before" source for new parts without an import step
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
import threading
import tomllib
from collections.abc import Callable
from importlib.resources import files
from pathlib import Path
from time import sleep
from typing import Any

from .cosmeticdiff import capture_welds, weld_paths
from .taskdiff import (
    assembly_changes,
    group_boxes,
    group_kind,
    names_in,
    number_changes,
    playback_context,
    scene_of,
    task_spec,
)


def maker_summary(mid: str, table: dict[str, Any]) -> dict[str, Any]:
    from .makers.added import summary

    return summary(mid, table)


def skill_summary(name: str, entry: dict[str, str] | None) -> dict[str, Any]:
    from .skills import summary

    return summary(name, entry)


TASKS_DIR = Path("tasks")
LEGACY_TASKS_DIR = Path(".gusset") / "tasks"  # where records were kept before they moved into the project
STAGING_DIR = Path(".gusset") / "staging" / "tasks"
PENDING_MARKUP = Path(".gusset") / "staging" / "markup-pending.png"
_TASK_RECORD_RETRY_DELAYS = (0.01, 0.02, 0.04, 0.08) if os.name == "nt" else ()
SKIP_TOP = {".gusset", ".git", "exports", ".gusset-verify", ".venv", TASKS_DIR.name}
SKIP_ANY = {"__pycache__"}
OPEN = ("open", "proposed", "blocked", "changes")  # a task whose sandbox is live
STATUSES = (*OPEN, "applied", "undone", "reverted", "rejected", "failed")

# Agent tools that only read the project (or act outside its files). Every other tool changes the
# project, so its first call in a turn opens a task.
READ_TOOLS = frozenset({
    "list_project", "get_selection", "read_part", "regen", "dfm", "materials", "list_assembly", "measure",
    "joint_frames", "check_assembly", "bridge_context", "propose_bridge", "history", "catalog_search",
    "my_library", "vendor_lookup", "makers", "compare_makers", "maker_quote", "maker_step", "maker_upload",
    "record_quote", "maker_page", "mocks",
    "render_view", "part_diff", "catalogs", "inspect_step_parts", "repair_options",
    "try_part", "show_me", "step_faces", "skills",
})
# Exports write manufacturing files for the user (exports/, not a project file): in a task they are written from
# its staged parts and copied to the project's exports/ when it is applied.
EXPORT_TOOLS = frozenset({"export", "export_bom"})
# Tools that act on the user's setup rather than the project: always the project's service.
PROJECT_TOOLS = frozenset({"maker_stock", "versions", "catalog_save", "catalog_remove"})
TASK_TOOLS = frozenset({"propose_task", "get_task", "view_markup", "show_part_options", "show_ready_parts",
                        "preview_staged", "ask_position", "ask_interference", "ask_modify_bought"})
# The dispatcher's own tools: it hands requests to task agents and never changes the project itself.
DISPATCH_TOOLS = frozenset({"start_task", "message_task", "list_tasks"})


class TaskError(RuntimeError):
    pass


def _now() -> str:
    return dt.datetime.now().astimezone().isoformat(timespec="seconds")


def _task_record_io[T](op: Callable[[], T]) -> T:
    """On Windows an open reader can block replace, and a replace can briefly block open."""
    for delay in _TASK_RECORD_RETRY_DELAYS:
        try:
            return op()
        except PermissionError:
            sleep(delay)
    return op()  # after at most 150 ms of backoff, let the original caller handle any error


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


def asking_position(task: dict[str, Any]) -> list[str]:
    """The components whose position card the user has not answered yet (the task waits for them)."""
    cards = (task.get("cards") or {}).get("positions") or {}
    return sorted(n for n, c in cards.items() if c.get("answer") is None)


def asking_modify(task: dict[str, Any]) -> list[str]:
    """The bought components whose modify card the user has not answered yet (the task waits for them)."""
    cards = (task.get("cards") or {}).get("modify") or {}
    return sorted(n for n, c in cards.items() if c.get("answer") is None)


# An interference the user allowed on its card (``interference_card``) stops blocking the task: the rules it covers,
# and how much more than the volume the card showed a later build of the pair may overlap (data/interference.toml).
INTERFERENCE_RULES = ("assembly.interference", "assembly.motion_interference")
_INTERFERENCE = tomllib.loads(files("gusset.data").joinpath("interference.toml").read_text(encoding="utf-8"))
ALLOWED_SLACK, _MIN_VOLUME = _INTERFERENCE["allowed_slack"], _INTERFERENCE["min_volume"]


def pair_key(a: str, b: str) -> str:
    """An interference card's key: the pair's two instance names, sorted, as ``a/b``."""
    return "/".join(sorted((a, b)))


def asking_interference(task: dict[str, Any]) -> list[str]:
    """The pairs (``a/b``) whose interference card the user has not answered yet (the task waits for them)."""
    cards = (task.get("cards") or {}).get("interferences") or {}
    return sorted(k for k, c in cards.items() if c.get("answer") is None)


def interference_allowed(finding: dict[str, Any], grants: dict[str, dict[str, Any]]) -> bool:
    """Whether the user allowed this interference error: its pair's card said Allow, and it overlaps no more than the
    volume the card showed (``ALLOWED_SLACK`` above it for a rebuild's noise)."""
    comps = finding.get("components") or []
    if finding.get("rule") not in INTERFERENCE_RULES or finding.get("severity", "error") != "error" or len(comps) != 2:
        return False
    grant = grants.get(pair_key(*comps))
    return grant is not None and float(finding.get("measured") or 0) <= (
        float(grant["volume"]) * (1 + ALLOWED_SLACK) + _MIN_VOLUME)


def is_mutating(tool: str, args: dict[str, Any] | None = None) -> bool:
    """Whether an agent tool call changes the project's files (and so belongs in a task)."""
    if (tool in READ_TOOLS or tool in PROJECT_TOOLS or tool in TASK_TOOLS or tool in EXPORT_TOOLS
            or tool in DISPATCH_TOOLS):
        return False
    if tool == "component_frames":
        a = args or {}
        return any(a.get(k) for k in ("frames", "spec", "remove", "datums")) or bool(a.get("propose"))
    return True


def staging_error(tool: str, args: dict) -> str | None:
    """Validate the review text before an agent opens or mutates a sandbox."""
    if not is_mutating(tool, args):
        return None
    reason, what = args.get("reason"), args.get("what")
    if not isinstance(reason, str) or not reason.strip():
        return f"{tool} needs a reason. Explain why this change is needed."
    words = what.strip().lower().strip(".!") if isinstance(what, str) else ""
    if (not words or words == reason.strip().lower().strip(".!") or
            words in {"change", "changed", "modified", "updated", "added", "removed", "edited", "fixed", tool}):
        return f"{tool} needs what changed. Name the edit and give old and new values with units where applicable."
    return None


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


def _part_reasons(entry: dict, reasons: dict[str, str], paths: list[str]) -> None:
    """Prefer a matched proposal's purpose when it names a staged reason. For live round
    features use the sizes in the edit, then fall back to the file's purpose."""
    name = entry["name"]
    entry["reason"] = next((reasons[p] for p in paths if p in reasons), "")
    diff = entry.get("diff") or {}
    notes = entry.get("changes") or []
    matches = (diff.get("match") or {}).get("notes") or []
    named = {gid: note["why"] for gid, note in zip(matches, notes, strict=False)
             if gid and note.get("why") in reasons.values()}
    for g in diff.get("groups", []):
        if g["id"] in named:
            g["reason"] = named[g["id"]]
            continue
        feature = g.get("feature") or {}
        for value in (feature.get("to"), feature.get("from")):
            if value is not None and (purpose := reasons.get(f"parts/{name}.py:{value:g}")):
                g["reason"] = purpose
                break


def review_body(item: dict[str, Any]) -> dict[str, Any]:
    """The thumbnail and identifying details still needed after the source has been removed."""
    prov = item.get("provenance") or {}
    box = (item.get("metrics") or {}).get("bbox") or {}
    return {"brep_hash": item.get("brep_hash"), "box": [box["min"], box["max"]] if box.get("min") else None,
            "provenance": {k: prov[k] for k in ("kind", "tag", "maker", "maker_name", "material", "process",
                           "vendor", "part_number", "library", "spec", "description", "thickness", "size",
                           "profile", "wall", "bar_diameter", "stock") if k in prov}}


def snapshot(item: dict[str, Any] | None) -> dict[str, Any] | None:
    """What a report compares for one build of a part or component."""
    if not item:
        return None
    prov = item.get("provenance") or {}
    out: dict[str, Any] = {"ok": bool(item.get("ok")), "tag": prov.get("tag"), "maker": prov.get("maker"),
                           "process": prov.get("process"), "material": prov.get("material")}
    out.update(review_body(item))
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
           "status": entry.get("status"), "reason": entry.get("reason"), "what": entry.get("what"),
           "brep_hash": prov.get("brep_hash"), "box": prov.get("box"),
           "provenance": prov.get("provenance") or {k: prov.get(k) for k in ("tag", "maker", "material", "process") if prov.get(k)}, **extra}
    out["why"] = {str(c["n"]): c.get("why") for c in notes if c.get("n")}
    before, after = entry.get("before") or {}, entry.get("after") or {}
    if entry.get("status") == "modified":
        fields = [f"{k} {before[k]} → {after[k]}" for k in ("maker", "material", "process")
                  if before.get(k) and after.get(k) and before[k] != after[k]]
        if before.get("size") and after.get("size"):
            fields += [f"{axis} {a:g} → {b:g} mm" for axis, a, b in zip("XYZ", before["size"], after["size"], strict=False)
                       if a != b]
        out["measurements"] = fields
        # Tolerances, machining instructions and frame edits can leave the solid unchanged.
        out["what"] = entry.get("what") or " · ".join(c["what"] for c in notes if c.get("what"))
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
        measured = g.get("text", "")
        feature = g.get("feature") or {}
        if feature and "mm" not in measured:
            measured += " mm"
        for a, b in zip(feature.get("was", []), feature.get("at", []), strict=False):
            measured += "".join(f" · {k} {x:g} → {y:g} mm" for k, x, y in zip("XYZ", a, b, strict=True) if x != y)
        look = {"reason": g.get("reason"), "detail": measured, "kind": group_kind(g), "boxes": group_boxes(g, regions)}
        matched = [(i, note) for i, note in enumerate(notes)
                   if note.get("group") == g["id"] or (pin != "?" and note.get("n") == pin)]
        if matched:
            for i, note in matched:
                at = locations[i] if i < len(locations) else None
                pins.append({"label": str(note["n"]), "point": at or points[0], "unexplained": False,
                             "points": [at, *points] if at and at not in points else points,
                             "side": side, "text": note.get("what") or g.get("text", ""), **look})
        else:
            pins.append({"label": str(pin), "point": points[0], "unexplained": pin == "?",
                         "points": points, "side": side, "text": g.get("text", ""), **look})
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
                 asm_before: dict[str, Any] | None, asm_after: dict[str, Any] | None,
                 allowed: Callable[[dict[str, Any]], bool] | None = None) -> list[dict[str, Any]]:
    """The errors a staged change adds to the project: a changed part or component that does not build, a DFM error
    its project build did not have, an assembly that stops building or an assembly check error it did not have.
    Errors the project already had do not count, nor an assembly error ``allowed`` accepts (an interference the user
    allowed on its card). A revision with any of them cannot be approved."""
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
            new = [f for f in _error_findings(asm_after.get("findings")) if not (allowed and allowed(f))]
            for f in _new_by_rule(old, new):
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


def joins_of(asm: dict[str, Any] | None, scene: dict[str, dict[str, Any]], names: set[str]) -> list[dict[str, Any]]:
    """How the task's parts are held, for its card: each joint with a side whose instance comes from a part or
    component the task adds or changes ({a, b, how}), and those of its instances that float (joined to nothing)."""
    if not asm or not asm.get("ok"):
        return []
    out = []
    for j in asm.get("joints") or []:
        a, b = (str((j.get(k) or {}).get("instance") or "") for k in ("a", "b"))
        if not ({(scene.get(a) or {}).get("source"), (scene.get(b) or {}).get("source")} & names):
            continue
        how = j.get("join_label") or ("fastened" if j.get("fasten") else j.get("type", "joint"))
        out.append({"a": a, "b": b, "how": str(how), "joint": j.get("name")})
    for inst in asm.get("floating") or []:
        if (scene.get(inst) or {}).get("source") in names:
            out.append({"a": inst, "b": None, "how": "not joined yet"})
    return out


ANY_TURN = "*"  # in ``TaskManager.active``: one agent's turn that covers every open task


class TaskManager:
    """The project's tasks and the open ones' sandboxes.

    ``service`` is the project's ``ProjectService``. ``renderer(entries)`` (set by the app) returns
    before/after PNG bytes per part: ``{name: {"before": bytes | None, "after": bytes | None}}``; for an option
    card's job (with ``zoom``) its zoomed pictures (``zoom-1``…) or, with no change, ``after``.
    ``listeners`` get ``(kind, task)`` with kind opened, proposed, applied, rejected, changed, discarded or card
    (a part card or the ready card changed). Several tasks can be open at once, each with its own sandbox; a call
    names its task (``task_id``), and without one the newest open task is meant (the standalone tools' view).

    Two locks: ``_lock`` is held through a task's long work (building its sandbox, proposing, wrapping up a turn,
    applying), ``_project_lock`` while the project's files change or a task copies them (start, apply, revert). The
    app's UI thread waits for neither: ``begin_turn`` and a built ``sandbox`` take no lock, and ``start`` waits only
    for ``_project_lock``. The app runs every other locking call on its thread pool.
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
        self.request: str = ""  # the user's message of the turn in progress (a task opened by a change is titled after it)
        self.active: set[str] = set()  # tasks whose agent's turn is running
        self.pending_markup: dict[str, Any] | None = None  # marks sent before any task opened
        self._lock = threading.RLock()
        self._scratch: dict[str, tuple[str, dict[str, Any]]] = {}  # a task's live scratchpad spec, by fingerprint
        self._project_lock = threading.RLock()  # taken after _lock, never before it
        self._sandboxes: dict[str, Any] = {}
        self._open: list[str] = []  # open tasks, oldest first
        for t in sorted(self.tasks(), key=lambda t: int(t.get("n", 0))):
            if t["status"] not in OPEN:
                continue
            if self.sandbox_root(t["id"]).is_dir():
                self._open.append(t["id"])
            else:
                self._set_status(t, "failed", error="its staged files are gone")
        service.history_listeners.append(self.sync_history)

    # ---------------------------------------------------------------- storage
    def task_dir(self, task_id: str) -> Path:
        return self.dir / task_id

    def sandbox_root(self, task_id: str) -> Path:
        return self.root / STAGING_DIR / task_id

    def _load(self, task_id: str) -> dict[str, Any]:
        path = self.task_dir(task_id) / "task.json"
        try:
            return json.loads(_task_record_io(lambda: path.read_text(encoding="utf-8")))
        except (OSError, json.JSONDecodeError) as exc:
            raise TaskError(f"no task {task_id!r}") from exc

    def _save(self, task: dict[str, Any]) -> None:
        d = self.task_dir(task["id"])
        d.mkdir(parents=True, exist_ok=True)
        task["updated"] = _now()
        tmp = d / "task.json.tmp"
        tmp.write_text(json.dumps(task, indent=1), encoding="utf-8")
        _task_record_io(lambda: os.replace(tmp, d / "task.json"))

    def tasks(self) -> list[dict[str, Any]]:
        """Every task, newest first."""
        out = []
        if self.dir.is_dir():
            for d in self.dir.iterdir():
                try:
                    out.append(self._load(d.name))
                except TaskError:
                    continue
        return sorted(out, key=lambda t: -int(t.get("n", 0)))

    def get(self, task_id: str | None = None) -> dict[str, Any]:
        task_id = task_id or self.open_id or next((t["id"] for t in self.tasks()), None)
        if task_id is None:
            raise TaskError("there are no tasks yet")
        return self._load(task_id)

    def public(self, task: dict[str, Any]) -> dict[str, Any]:
        """A task as the agent and the UI read it (without the base manifest)."""
        return {k: v for k, v in task.items() if k not in ("base", "proposal_draft", "draft_pending")}

    @property
    def open_ids(self) -> list[str]:
        """The open tasks, newest first."""
        return list(reversed(self._open))

    @property
    def open_id(self) -> str | None:
        """The newest open task (where a call that names no task goes)."""
        return self._open[-1] if self._open else None

    def is_open(self, task_id: str | None) -> bool:
        return bool(task_id) and task_id in self._open

    @property
    def turn_active(self) -> bool:
        return bool(self.active)

    @turn_active.setter
    def turn_active(self, on: bool) -> None:
        """One agent for every task (the MCP server alone, scripts and tests): its turn covers each open task."""
        with self._lock:
            if on:
                self.active.add(ANY_TURN)
            else:
                self.active.clear()

    def in_turn(self, task_id: str | None) -> bool:
        """Whether an agent's turn is running on ``task_id``."""
        return task_id in self.active or ANY_TURN in self.active

    def _emit(self, kind: str, task: dict[str, Any]) -> None:
        for fn in list(self.listeners):
            fn(kind, self.public(task))

    def _set_status(self, task: dict[str, Any], status: str, **extra: Any) -> dict[str, Any]:
        task["status"] = status
        task.update(extra)
        self._save(task)
        self._emit("changed", task)
        return task

    def _id(self, task_id: str | None) -> str:
        """The task a call means: ``task_id``, else the newest open one."""
        tid = task_id or self.open_id
        if tid is None:
            raise TaskError("no task is open: make a change first (it opens a task), then propose it")
        if tid not in self._open:
            raise TaskError(f"{tid} is not open")
        return tid

    # ---------------------------------------------------------------- sandbox
    def sandbox(self, task_id: str | None = None):
        """An open task's service (created, seeded from the project's builds, on first use); the newest open
        task's without ``task_id``. A built one is returned at once, without the lock: the UI thread reads it
        while another thread proposes, wraps up a turn or builds a sandbox."""
        tid = task_id or self.open_id
        built = self._sandboxes.get(tid) if tid in self._open else None
        if built is not None:
            return built
        with self._lock:
            tid = task_id or self.open_id
            if tid is None or tid not in self._open:
                return None
            if tid not in self._sandboxes:
                self._sandboxes[tid] = self._make_sandbox(tid)
            return self._sandboxes[tid]

    def has_sandbox(self, task_id: str) -> bool:
        return task_id in self._sandboxes

    def _make_sandbox(self, task_id: str):
        from .processes import data
        from .service import ProjectService

        main = self.service
        root = self.sandbox_root(task_id)
        sb = ProjectService(root, main.kernel)
        data.set_project(main.root)  # the UI's materials stay the project's
        sb.history.staging = True
        sb.history.blobs = main.history.blobs  # content-addressed and shared: undo reaches applied steps
        sb.selection_provider = main.selection_provider
        sb.adopt_bridge_proposals(main)  # a variant proposed before the task opened can be used in it
        sb.task_id = task_id
        sb.position_grants = lambda: self.position_grants(task_id)  # what the user allowed on a position card
        sb.modify_grants = lambda: self.modify_grants(task_id)  # the bought parts the user allowed to modify
        for fn in list(self.sandbox_listeners):
            fn(sb)
        seeded = main.kernel.request("seed", src=str(main.root), dst=str(root))
        with sb._lock:
            sb.results = {i["name"]: i for i in seeded["items"]}
        changed = [f["path"] for f in self.changed_files(task_id)]
        # early: the task's model shows before the interference pairs its change made are all checked
        if not seeded["items"]:
            sb.regen(early=True)  # a new kernel worker has no builds to share
        elif changed:
            sb._rebuild_paths(changed, early=True)
        else:
            sb.regen([], early=True)
        return sb

    def current(self, task_id: str | None = None):
        """The service an agent works on: its open task's sandbox, else the project."""
        return self.sandbox(task_id) or self.service

    def start(self, title: str = "", request: str = "", *, markup: dict[str, Any] | None = None) -> dict[str, Any]:
        """Open a new task for a task agent: its record, a copy of the project as its sandbox and its base. It waits
        only while the project's files change (``_project_lock``), not for another task's work: the UI thread calls it
        for a shortcut."""
        with self._project_lock:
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
            request = request.strip()
            title = (title or "").strip()[:80] or (request.splitlines()[0][:80] if request else f"Task {n}")
            task = {"id": task_id, "n": n, "title": title, "request": request, "status": "open",
                    "created": _now(), "base": base, "revisions": [], "step": None, "cards": {}}
            markup = markup or self.pending_markup
            if markup:
                markup = dict(markup)
                pending = self.pending_path
                if markup.get("image") and pending.is_file():
                    self.task_dir(task_id).mkdir(parents=True, exist_ok=True)
                    os.replace(pending, self.task_dir(task_id) / "r0-markup.png")
                    markup["image"] = "r0-markup.png"
                task["request_markup"] = markup
                self.pending_markup = None
            self._save(task)
            self._open.append(task_id)
        self._emit("opened", task)
        return self.public(task)

    def ensure_open(self, task_id: str | None = None) -> Any:
        """The sandbox a change goes to: ``task_id``'s (back to staging if it was proposed), else the newest open
        task's, else a new task's (titled after the user's request)."""
        with self._lock:
            tid = task_id or self.open_id
            if tid is None:
                tid = self.start(request=self.request)["id"]
            elif tid not in self._open:
                raise TaskError(f"{tid} is {self._load(tid)['status']}: it cannot take more changes")
            task = self._load(tid)
            if task["status"] != "open":
                self._set_status(task, "open")
            return self.sandbox(tid)

    def set_session(self, task_id: str, session_id: str | None) -> None:
        """The task agent's Claude session, so its conversation resumes after a restart."""
        with self._lock:
            task = self._load(task_id)
            if task.get("session_id") != session_id:
                task["session_id"] = session_id
                self._save(task)

    def chat_path(self, task_id: str) -> Path:
        return self.task_dir(task_id) / "chat.json"

    def save_chat(self, task_id: str, entries: list[dict[str, Any]]) -> None:
        d = self.task_dir(task_id)
        if not d.is_dir():
            return
        tmp = d / "chat.json.tmp"
        tmp.write_text(json.dumps(entries, indent=1, default=str), encoding="utf-8")
        os.replace(tmp, d / "chat.json")

    def load_chat(self, task_id: str) -> list[dict[str, Any]]:
        try:
            return json.loads(self.chat_path(task_id).read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return []

    def changed_files(self, task_id: str | None = None) -> list[dict[str, str]]:
        """The sandbox's files that differ from the project's when the task opened."""
        task_id = task_id or self.open_id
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

        task_id = task_id or self.open_id
        if task_id is None:
            return {}
        try:
            return added.staged(self.sandbox_root(task_id))
        except Exception:  # noqa: BLE001 - a damaged staged file adds nothing
            return {}

    def staged_skills(self, task_id: str | None = None) -> dict[str, dict[str, str] | None]:
        """The user's skills the task adds, changes (name -> {description, body}) or removes (None): not project
        files, written to the user's skills folder when the task is applied (``skills.py``)."""
        from . import skills

        task_id = task_id or self.open_id
        if task_id is None:
            return {}
        return skills.staged(self.sandbox_root(task_id))

    def _staged_user(self, task_id: str) -> tuple[dict[str, dict[str, Any]], dict[str, dict[str, str] | None]]:
        """What a task changes for the user rather than the project: its makers and skills."""
        return self.staged_makers(task_id), self.staged_skills(task_id)

    def _fingerprint(self, files: list[dict[str, str]], task_id: str | None = None) -> str:
        from .makers.added import STAGED
        from .skills import STAGED as STAGED_SKILLS

        root = self.sandbox_root(task_id or self.open_id or "")
        h = hashlib.sha256()
        tid = task_id or self.open_id
        if tid and self.has_sandbox(tid):
            reasons = self.sandbox(tid).history.reasons() | self._load(tid).get("reasons", {})
            details = self.sandbox(tid).history.details() | self._load(tid).get("details", {})
            for data in (reasons, details):
                if data:
                    h.update(json.dumps(data, sort_keys=True).encode())
        for staged in (STAGED, STAGED_SKILLS):
            if (root / staged).is_file():
                h.update(_sha((root / staged).read_bytes()).encode())
        for f in files:
            h.update(f["path"].encode())
            p = root / f["path"]
            h.update(_sha(p.read_bytes()).encode() if p.is_file() else b"-")
        return h.hexdigest()

    def _drop_sandbox(self, task_id: str) -> None:
        """Close a task's sandbox: it leaves the open tasks first, so the UI thread (which reads ``sandbox`` without
        the lock) turns to the project before the sandbox's files go."""
        root = self.sandbox_root(task_id)
        self._sandboxes.pop(task_id, None)
        if task_id in self._open:
            self._open.remove(task_id)
        try:
            self.service.kernel.drop_overlay(root)
        except Exception:  # noqa: BLE001 - a dead kernel forgets everything anyway
            pass
        shutil.rmtree(root, ignore_errors=True)

    # ---------------------------------------------------------------- propose
    def propose(self, title: str | None = None, summary: str = "", changes: list[dict[str, Any]] | None = None,
                auto: bool = False, task_id: str | None = None) -> dict[str, Any]:
        """Make what is staged the task's next revision: the changed files and parts, before and after,
        the agent's notes per change and the report's pictures. Then it waits for the user."""
        with self._lock:
            tid = self._id(task_id)
            task = self._load(tid)
            sb = self.sandbox(tid)
            files = self.changed_files(tid)
            makers, skills = self._staged_user(tid)
            if not files and not makers and not skills:
                raise TaskError(f"{task['id']} has no changes to propose")
            for plan in self.replacement_plans(tid):
                if set(plan["parts"]).intersection(scene_of(sb.assembly)):
                    raise TaskError(f"Finish fitting {plan['intent']!r} with place_group before proposing.")
            if asked := asking_position(task):
                raise TaskError(f"you asked the user whether to hold {', '.join(asked)} at a position: end your turn "
                                "and wait for their answer before you propose")
            if asked := asking_interference(task):
                raise TaskError(f"you asked the user whether to allow the overlap of {', '.join(asked)}: end your "
                                "turn and wait for their answer before you propose")
            if asked := asking_modify(task):
                raise TaskError(f"you asked the user whether to modify the bought part {', '.join(asked)}: end your "
                                "turn and wait for their answer before you propose")
            last = (task.get("revisions") or [None])[-1]
            draft = task.get("proposal_draft") or {}
            remembered = draft.get("changes") or []
            notes = [dict(c) for c in (changes or []) if isinstance(c, dict)]
            if auto:
                # An automatic revision must not erase the notes of the review the user was reading.
                notes = [c for c in remembered if c not in notes] + notes
                title = title or draft.get("title")
                summary = summary or draft.get("summary") or ""
            task["proposal_draft"] = {"title": title, "summary": summary, "changes": notes}
            task["draft_pending"] = True
            self._save(task)  # also retain a refused attempt's notes for the end-of-turn fallback
            c = self._compare(task, sb, files, makers, notes, len(task["revisions"]) + 1, title=title,
                              summary=summary, auto=auto, last=last)
            revision, built, errors = c["revision"], c["built"], c["errors"]
            entries, asm_changes, numbered = c["entries"], c["asm_changes"], c["numbered"]
            if not auto and not errors:
                missing = unexplained_parts(entries, asm_changes, numbered)
                if missing:
                    raise TaskError(
                        f"{task['id']} was not proposed: every part or component the task adds, removes or changes "
                        "needs a note, and one that is added or removed needs a short why. "
                        + "; ".join(missing) + ". Add the notes to changes ({\"part\": <its name, or \"assembly\" "
                        "naming the instance or joint>, \"what\": ..., \"why\": ...}) and call propose_task again.")
            task["title"] = revision["title"]
            task["revisions"].append(revision)
            task.pop("draft_pending", None)
            self._save(task)
        self._render(task, revision, built)
        with self._lock:
            task = self._load(task["id"])
            task["status"] = "blocked" if errors else "proposed"
            self._save(task)
        self._emit("proposed", task)
        if self.auto_apply and not self.in_turn(tid) and not errors:
            return self.apply(task["id"])
        return self.report(task)

    def _compare(self, task: dict[str, Any], sb, files: list[dict[str, str]], makers: dict[str, dict[str, Any]],
                 notes: list[dict[str, Any]], rev: int, *, title: str | None = None, summary: str = "",
                 auto: bool = False, last: dict[str, Any] | None = None, regen: bool = True) -> dict[str, Any]:
        """Compare what ``task`` staged with the project: the revision ``propose`` records (each touched part's
        builds and diff, the assembly's changes, the notes numbered and matched) and what its checks need. The
        scratchpad's live view uses it too (``rev`` 0, before anything is proposed)."""
        tid = task["id"]
        reasons = sb.history.reasons() | task.get("reasons", {})
        details = sb.history.details() | task.get("details", {})
        touched = what_changed(files)
        touched_all = {**touched["parts"], **touched["components"]}
        names = sorted(n for n, s in {**touched["parts"], **touched["components"]}.items() if s != "deleted")
        built = {}
        if names:
            parts = [n for n in names if n in touched["parts"]]
            if regen:
                sb.regen(parts, components=[n for n in names if n in touched["components"]] or None)
            built = dict(sb.results)
        main = self.service
        grants = self.interference_grants(tid)
        errors = added_errors(touched, main.results, built, main.assembly, sb.assembly,
                              allowed=lambda f: interference_allowed(f, grants))
        allowed = [{"rule": f["rule"], "components": sorted(f["components"]), "measured": f.get("measured"),
                    "message": f.get("message", ""), "volume": grants[pair_key(*f["components"])]["volume"]}
                   for f in _error_findings((sb.assembly or {}).get("findings")) if interference_allowed(f, grants)]
        entries = []
        for kind, group in (("part", touched["parts"]), ("component", touched["components"])):
            for name, status in sorted(group.items()):
                mine = [c for c in notes if c.get("part") == name]
                entry = {"name": name, "kind": kind, "status": status,
                         "before": snapshot(main.results.get(name)) if status != "added" else None,
                         "after": snapshot(built.get(name)) if status != "deleted" else None,
                         "changes": [{k: c[k] for k in ("what", "why", "mark", "where") if c.get(k)}
                                     for c in mine]}
                paths = [f["path"] for f in files if f["path"].startswith(f"components/{name}/")
                         or Path(f["path"]).parent == Path("parts") and Path(f["path"]).stem == name]
                # Keep a new part's build too, even though there is no prior geometry to compare.
                entry["diff"] = self._diff_part(task["id"], rev, name,
                                                main.results.get(name) if status != "added" else None,
                                                built.get(name) if status != "deleted" else None, mine,
                                                addition=status == "added")
                entry["what"] = next((details[p] for p in paths if p in details), "")
                _part_reasons(entry, reasons, paths)
                entries.append(entry)
        unexplained, no_change = self._number(entries, notes)
        names_known = {e["name"] for e in entries}
        after_asm = sb.assembly
        asm_changes = self._assembly_changes(task["id"], rev, main, sb, {**touched["parts"],
                                                                            **touched["components"]})
        placed = {i["placed_by"]: i["name"] for asm in (main.assembly, after_asm)
                  for i in (asm or {}).get("instances", []) if i.get("placed_by")}
        for change in asm_changes:
            change["reason"] = (reasons.get("assembly:" + change["name"]) or
                                reasons.get("assembly.py", ""))
            change["what"] = details.get("assembly:" + change["name"]) or details.get("assembly.py")
            if change["kind"] == "joint" and change["name"] in placed:
                change["placed"] = placed[change["name"]]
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
        marks_open = []
        feedback = (last or {}).get("feedback") or task.get("request_markup")
        if feedback:
            used = {str(c.get("mark", "")).upper() for c in notes if c.get("mark")}
            marks_open = [m["label"] for m in feedback.get("marks", []) if m["label"].upper() not in used]
        assemblies = {"before": main.assembly, "after": after_asm}
        scene = {side: scene_of(asm) for side, asm in assemblies.items()}
        weld_instances = {n for c in asm_changes for n in c["instances"]}
        weld_instances.update(n for instances in scene.values() for n, i in instances.items()
                              if i["source"] in touched_all)

        revision = {
            "playback": playback_context(assemblies, weld_instances, self.ways(tid)),
            "rev": rev, "when": _now(), "title": (title or task["title"]).strip()[:120],
            "summary": summary.strip() or ("The agent staged these changes but did not describe them."
                                            if auto and not notes else ""), "files": files, "parts": entries,
            "assembly": {"changed": touched["assembly"],
                         "before": assembly_snapshot(main.assembly),
                         "after": assembly_snapshot(after_asm),
                         "changes": asm_changes,
                         "notes": [{k: c[k] for k in ("n", "what", "why", "mark", "changes") if c.get(k)}
                                   for c in numbered]},
            "scene": scene, "reasons": reasons, "details": details,
            "welds": {side: capture_welds(asm, self.task_dir(tid), affected=weld_instances)
                      for side, asm in assemblies.items()},
            "other": touched["other"],
            "makers": [maker_summary(mid, t) for mid, t in makers.items()],
            "skills": [skill_summary(n, e) for n, e in self.staged_skills(tid).items()],
            "assembly_notes": [c["what"] for c in asm_notes],
            "checks": {"unmatched": unmatched, "undescribed": undescribed, "marks_open": marks_open,
                       "unexplained": unexplained, "no_change": no_change},
            "errors": errors, "allowed": allowed, "auto": auto and not notes, "images": {}, "feedback": None,
            "fingerprint": self._fingerprint(files, tid), "joins": joins_of(after_asm, scene_of(after_asm),
                                                                             {n for n, st in touched_all.items()
                                                                              if st != "deleted"}),
        }
        return {"revision": revision, "built": built, "errors": errors, "entries": entries,
                "asm_changes": asm_changes, "numbered": numbered}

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
        sources = {i["name"]: i["source"] for asm in (main.assembly, sb.assembly)
                   for i in (asm or {}).get("instances", [])}
        for c in changes:
            # A relation can change without moving either end. Keep its part details too.
            c["parts"] = {n: review_body(item) for n in c["instances"]
                          if (item := sb.results.get(sources.get(n)) or main.results.get(sources.get(n)))}
            for b in c["bodies"]:
                results = main.results if b["kind"] == "removed" else sb.results
                if item := results.get(b["source"]):
                    b.update(review_body(item))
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

    def scratch_spec(self, task_id: str) -> dict[str, Any] | None:
        """The task's scratchpad as the viewer shows it (``taskdiff.task_spec``): what the task staged against the
        project, as a whole-task diff. While the staged files are the proposed revision's, that revision (numbered as
        its card); otherwise a live comparison (``_compare`` as revision 0, cached by the staged files' fingerprint),
        where a change the agent's draft notes do not explain gets the next number and Gusset's measured wording, so
        each one is green, red or orange by its kind. None when nothing is staged."""
        with self._lock:
            task = self._load(task_id)
            if not self.is_open(task_id):
                return None
            sb = self.sandbox(task_id)
            files = self.changed_files(task_id)
            makers, skills = self._staged_user(task_id)
            if not files and not makers and not skills:
                return None
            fingerprint = self._fingerprint(files, task_id)
            last = (task.get("revisions") or [None])[-1]
            if last is not None and last.get("fingerprint") == fingerprint and not task.get("draft_pending"):
                spec = task_spec(self.task_dir(task_id), task, last["rev"])
                return dict(spec, staged=True, proposed=True)
            notes = [dict(c) for c in (task.get("proposal_draft") or {}).get("changes") or [] if isinstance(c, dict)]
            key = fingerprint + _sha(json.dumps(notes, sort_keys=True).encode())
            cached = self._scratch.get(task_id)
            if cached is not None and cached[0] == key:
                return cached[1]
            d = self.task_dir(task_id)
            for old in d.glob("r0-*"):
                old.unlink(missing_ok=True)
            c = self._compare(task, sb, files, makers, notes, 0, auto=True, last=last, regen=False)
            revision = c["revision"]
            self._number_rest(revision)
            spec = task_spec(d, {"id": task_id, "revisions": [revision], "versions": {}}, 0)
            spec = dict(spec, staged=True, proposed=False, fingerprint=fingerprint, title=f"{task_id} staged")
            self._scratch[task_id] = (key, spec)
            return spec

    @staticmethod
    def _number_rest(revision: dict[str, Any]) -> None:
        """Number every change of a live comparison that no note explains, after the notes' numbers: a new part is
        "New <part>", a part's change and the assembly's keep Gusset's measured wording."""
        notes = revision["assembly"].get("notes") or []
        n = max([int(c["n"]) for e in revision["parts"] for c in e.get("changes", []) if c.get("n")]
                + [int(x["n"]) for x in notes if x.get("n")] + [0])
        for e in revision["parts"]:
            diff = e.get("diff") or {}
            if e["status"] == "added" and not e.get("changes") and not e.get("explained_by"):
                n += 1
                e["changes"] = [{"what": f"New {e['kind']} {e['name']}", "n": n}]
                continue
            for g in diff.get("groups", []):
                if g.get("pin", "?") == "?":
                    n += 1
                    g["pin"] = n
        for c in revision["assembly"].get("changes") or []:
            if c.get("pin", "?") == "?":
                n += 1
                c["pin"] = n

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

    def _staged(self, part: str, task_id: str | None = None) -> dict[str, Any]:
        """The diff against the project's build, or the geometry edited on a new STEP import."""
        with self._lock:
            tid = self._id(task_id)
            sb = self.sandbox(tid)
            before, after = self.service.results.get(part), sb.results.get(part)
            if before is None and after is None:
                raise TaskError(f"no part named {part!r} in the project or the task")
            baseline = "project"
            if before is None and (sb.root / "parts" / f"{part}.step").is_file():
                work = sb.root / ".gusset" / "staged-diff" / part
                drawn = self.task_dir(tid) / "drawn" / f"{part}.py"
                imported = self._import_baseline(tid, sb, part)
                try:
                    if (after or {}).get("provenance", {}).get("geometry") == "rebuild":
                        code = (sb.root / "parts" / f"{part}.py").read_text(encoding="utf-8")
                        before = self._option_build(sb, part, code, work, unmodified_import=True)
                        baseline = "reconstructed import"
                    elif imported is not None or drawn.is_file():
                        code, step = imported if imported is not None else (drawn.read_text(encoding="utf-8"), None)
                        before = self._option_build(sb, part, code, work, step_bytes=step)
                        baseline = "original import"
                    if before is not None and not before.get("brep"):
                        raise TaskError(f"cannot build the {baseline} for {part!r}: {before.get('error', 'no shape')}")
                    d = self._diff_part(tid, 0, part, before, after, [])
                finally:
                    self._drop_option_build(work)
            else:
                d = self._diff_part(tid, 0, part, before, after, [])
        if d is None:
            raise TaskError(f"{part!r} does not build in the project or the task")
        if d.get("error"):
            raise TaskError(f"the diff of {part!r} failed: {d['error']}")
        for i, g in enumerate(d["groups"], 1):
            g["pin"] = i
        return {"diff": d, "after": snapshot(after), "before": snapshot(before), "baseline": baseline}

    def staged_diff(self, part: str, task_id: str | None = None) -> dict[str, Any]:
        """What an open task changed in one part so far (``part_diff`` in a task)."""
        from .partdiff import compact

        tid = self._id(task_id)
        entry = self._staged(part, tid)
        return {"part": part, "from": entry["baseline"], "to": f"{tid} (staged)", **compact(entry["diff"])}

    def staged_view(self, part: str, task_id: str | None = None) -> dict[str, Any]:
        """An open task's diff of one part so far, as the viewer shows it (``render_view(diff=part)``)."""
        tid = self._id(task_id)
        entry = {"name": part, **self._staged(part, tid)}
        d = self.task_dir(tid)
        sb = self.sandbox(tid)
        reasons = sb.history.reasons()
        paths = [f"parts/{part}.py", *(p for p in reasons if p.startswith(f"components/{part}/"))]
        _part_reasons(entry, reasons, paths)
        if entry.get("reason"):
            entry["status"] = "added" if not entry["before"] else "deleted" if not entry["after"] else "modified"
        welds = {"before": capture_welds(self.service.assembly, d, part),
                 "after": capture_welds(sb.assembly, d, part)}
        return diff_view(d, entry, welds=weld_paths(d, welds, part=part))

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
        d = self.task_dir(task_id)
        return diff_view(d, e, title=f"{part} · {task_id} rev {r['rev']}", task=task_id, rev=r["rev"],
                         welds=weld_paths(d, r.get("welds"), part=part, instances=r.get("scene")))

    def _render(self, task: dict[str, Any], revision: dict[str, Any], built: dict[str, dict[str, Any]]) -> None:
        if self.renderer is None:
            return
        d = self.task_dir(task["id"])
        jobs = []
        for e in revision["parts"]:
            if e.get("diff") and (e["diff"].get("before") or e["diff"].get("after")):
                job = diff_view(d, e, welds=weld_paths(d, revision.get("welds"), part=e["name"],
                                                     instances=revision.get("scene")))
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
                **({"skills": r["skills"]} if r.get("skills") else {}),
                "checks": r["checks"], "errors": r.get("errors") or [],
                **({"allowed": r["allowed"]} if r.get("allowed") else {}),
                "note": ("Shown to the user as a card with part pictures. Wait for them to approve, ask "
                         "for changes or reject it; never apply it yourself.") if task["status"] == "proposed" else
                        "Shown as a blocked card with your notes and options. No approval is possible until "
                        "the new errors are resolved." + (
                            " If an overlap is meant (a press fit, a deliberate crush), ask the user to allow it with "
                            "ask_interference(a, b, why); never ask to dodge one you can fix."
                            if any(e.get("rule") in INTERFERENCE_RULES for e in r.get("errors") or []) else "")
                        if task["status"] == "blocked" else
                        f"{task['id']} is {task['status']}"}

    def begin_turn(self, task_id: str | None, request: str = "") -> None:
        """A task agent's turn starts (``task_id`` None: an agent whose first change opens a task). No lock: the UI
        thread calls it when a turn starts, also while another thread holds the lock through a task's long work."""
        self.request = request
        if task_id:
            self.active.add(task_id)

    def end_turn(self, task_id: str | None = None, *, keep_empty: bool = False) -> dict[str, Any] | None:
        """A task agent's turn ended: propose what it staged but did not propose (or changed after
        proposing). A task that staged nothing is forgotten, unless ``keep_empty`` (a task agent's conversation
        that has not changed anything yet stays open)."""
        with self._lock:
            if task_id:
                self.active.discard(task_id)
                self.active.discard(ANY_TURN)
            else:
                self.active.clear()
            tid = task_id or self.open_id
            if tid is None or tid not in self._open:
                return None
            task = self._load(tid)
            files = self.changed_files(tid)
            makers, skills = self._staged_user(tid)
            for_user = bool(makers or skills)  # staged for the user rather than the project
            last = task["revisions"][-1] if task["revisions"] else None
            stale = bool(files or for_user) and (
                task.get("draft_pending") or not (last and last.get("fingerprint") == self._fingerprint(files, tid)))
            if not files and not for_user and not task["revisions"]:
                if keep_empty:
                    return task
                with self._project_lock:  # a new task may not take this number while its folders go
                    self._drop_sandbox(tid)
                    shutil.rmtree(self.task_dir(tid), ignore_errors=True)
                self._emit("discarded", task)
                return None
            if asking_position(task) or asking_interference(task) or asking_modify(task):
                return task  # the agent asked the user (a position, an overlap, a bought part to modify): it waits, unproposed
            status = "blocked" if blocking(task) else "proposed"
            if not stale and task["status"] != status:
                self._set_status(task, status)
        if stale:
            self.propose(auto=True, task_id=tid)
        task = self._load(tid)
        if (self.auto_apply and task["status"] == "proposed" and tid in self._open and not self.in_turn(tid)
                and not blocking(task)):
            try:
                self.apply(task["id"])
            except TaskError as exc:
                self._set_status(task, "proposed", error=str(exc))
            task = self._load(task["id"])
        return task

    # ------------------------------------------------------------------ cards
    def note_reason(self, task_id: str, key: str, reason: str, what: str) -> None:
        """Skills and manufacturers are staged outside project history."""
        with self._lock:
            task = self._load(task_id)
            task.setdefault("reasons", {})[key] = reason
            task.setdefault("details", {})[key] = what
            self._save(task)

    def replacement_plans(self, task_id: str | None) -> list[dict]:
        """Pending collect_group calls only. Ignore legacy animation groups."""
        if not task_id:
            return []
        try:
            saved = json.loads((self.task_dir(task_id) / "groups.json").read_text(encoding="utf-8"))
            return [g for g in saved if "replacements" in g]
        except (OSError, ValueError):
            return []

    def note_plan(self, task_id: str, group: dict) -> None:
        with self._lock:
            groups = [g for g in self.replacement_plans(task_id) if not set(g["parts"]).intersection(group["parts"])]
            if "replacements" in group:
                groups.append(group)
            path = self.task_dir(task_id) / "groups.json"
            tmp = path.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(groups, indent=1), encoding="utf-8")
            os.replace(tmp, path)
            self._scratch.pop(task_id, None)

    def note_way(self, task_id: str | None, keys: list[str], way: list[float] | tuple[float, ...]) -> None:
        """The way the agent said a part comes in as it joins (a joint tool's ``comes_from``: a world direction from
        its place), by the joint that places it or the part (app/staged.py ``way_keys``): the viewport flies
        it in from there. Kept with the task (``ways.json``), never in the project's files."""
        if not keys or way is None or not self.is_open(task_id):
            return
        with self._lock:
            ways = self.ways(task_id)
            ways.update(dict.fromkeys(keys, [float(x) for x in way]))
            d = self.task_dir(task_id)
            d.mkdir(parents=True, exist_ok=True)
            tmp = d / "ways.json.tmp"
            tmp.write_text(json.dumps(ways, indent=1), encoding="utf-8")
            os.replace(tmp, d / "ways.json")
            self._scratch.pop(task_id, None)

    def ways(self, task_id: str | None) -> dict[str, list[float]]:
        """``note_way``'s directions of a task: joint or instance name -> [x, y, z]."""
        if not task_id:
            return {}
        try:
            data = json.loads((self.task_dir(task_id) / "ways.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        if not isinstance(data, dict):
            return {}
        return {str(k): [float(x) for x in v] for k, v in data.items()
                if isinstance(v, list) and len(v) == 3 and all(isinstance(x, (int, float)) for x in v)}

    def note_drawn(self, task_id: str | None) -> None:
        """Keep each new part's source as it was first staged: its part card's "before" (the part as drawn)."""
        if not self.is_open(task_id):
            return
        root = self.sandbox_root(task_id)
        drawn = self.task_dir(task_id) / "drawn"
        for f in self.changed_files(task_id):
            path = Path(f["path"])
            if f["status"] != "added" or path.parent.as_posix() != "parts" or path.suffix != ".py":
                continue
            if not (drawn / path.name).is_file() and (root / path).is_file():
                drawn.mkdir(parents=True, exist_ok=True)
                shutil.copy2(root / path, drawn / path.name)

    def _card_seq(self, task: dict[str, Any]) -> int:
        task["card_seq"] = int(task.get("card_seq", 0)) + 1
        return task["card_seq"]

    def _import_baseline(self, tid: str, sb, part: str) -> tuple[str, bytes] | None:
        """Recover a newly imported part's generated source and STEP from the same history step."""
        source, model = f"parts/{part}.py", f"parts/{part}.step"
        if source in self._load(tid).get("base", {}):
            return None  # a part already in the project is not this task's import
        for step in reversed(sb.history.steps()):
            if not step["applied"]:
                continue
            files = {f["path"]: f for f in step["files"]}
            created = files.get(source)
            if created and created["before"] is None and created["after"]:
                step_file = files.get(model, {}).get("after")
                if step.get("kind") == "import" and step_file:
                    return sb.history.blob(created["after"]).decode("utf-8"), sb.history.blob(step_file)
                break
        return None

    def _option_build(self, sb, part: str, code: str, stage: Path, *, step_bytes: bytes | None = None,
                      assembly: bool = False, unmodified_import: bool = False) -> dict[str, Any]:
        """Build one version of a part in an overlay of the sandbox (nothing staged changes)."""
        shutil.rmtree(stage, ignore_errors=True)
        target = stage / "parts"
        target.mkdir(parents=True)
        (target / f"{part}.py").write_text(code, encoding="utf-8")
        if step_bytes is not None:
            (target / f"{part}.step").write_bytes(step_bytes)
        else:
            for f in (sb.root / "parts").glob(f"{part}.*"):  # the STEP goes next to its part file
                if f.suffix != ".py" and f.is_file():
                    shutil.copy2(f, target / f.name)
        try:
            built = self.service.kernel.build(sb.root, parts=[part], components=False, assembly=assembly,
                                              motion=False, overlay=stage, unmodified_import=unmodified_import)
            item = next((i for i in built["items"] if i["name"] == part), None)
            if item is not None and assembly:
                item["assembly"] = built.get("assembly")
        except Exception as exc:  # noqa: BLE001 - an option that does not build is shown as such
            item = {"name": part, "ok": False, "error": str(exc)[:300]}
        return item or {"name": part, "ok": False, "error": "no result"}

    def _drop_option_build(self, stage: Path) -> None:
        if not stage.is_dir():
            return
        shutil.rmtree(stage, ignore_errors=True)
        try:
            self.service.kernel.drop_overlay(stage)
        except Exception:  # noqa: BLE001 - a dead kernel forgets its builds
            pass

    def part_card(self, task_id: str | None, part: str, problem: str = "",
                  options: list[dict[str, Any]] | None = None) -> dict[str, Any]:
        """A part card in the task's conversation: what keeps ``part`` from being added as drawn (its DFM errors)
        and each option that would fix it, built and checked by Gusset, with a picture against the geometry that
        option edits (added material green, removed red, zoomed onto the change). ``options``: [{"label", "what",
        "why", "code": <the whole part file for this option; omit for the part as it is staged now>}]. Calling it
        again for the part replaces its card."""
        from .partdiff import focus
        from .partdiff import settings as diff_settings

        tid = self._id(task_id)
        sb = self.sandbox(tid)
        self.note_drawn(tid)
        path = sb.root / "parts" / f"{part}.py"
        if not path.is_file():
            raise TaskError(f"no part named {part!r} in {tid}")
        staged_code = path.read_text(encoding="utf-8")
        opts = [o for o in (options or []) if isinstance(o, dict)]
        if not opts:
            raise TaskError("give at least one option: {label, what, why, code}")
        for o in opts:
            if not all(isinstance(o.get(k), str) and o[k].strip() for k in ("label", "why")):
                raise TaskError("every option needs a label and a why")
        d = self.task_dir(tid) / "cards"
        d.mkdir(parents=True, exist_ok=True)
        work = sb.root / ".gusset" / "options" / part
        drawn_file = self.task_dir(tid) / "drawn" / f"{part}.py"
        imported = self._import_baseline(tid, sb, part)
        main_item = self.service.results.get(part)
        staged_asm = sb.assembly or {}
        instances = {n for n, inst in scene_of(staged_asm).items() if inst["source"] == part}
        welded = any((j.get("join") or {}).get("kind") == "welded"
                     and any((j.get(s) or {}).get("instance") in instances for s in ("a", "b"))
                     for j in staged_asm.get("joints", []))
        if imported is not None:
            code, step_bytes = imported
            before = self._option_build(sb, part, code, work / "drawn", step_bytes=step_bytes, assembly=welded)
            before_asm = before.get("assembly")
            if not before.get("brep"):
                raise TaskError(f"cannot build the original STEP for {part!r}: {before.get('error', 'no shape')}")
        elif main_item and main_item.get("ok"):
            before = main_item
            before_asm = self.service.assembly
        elif drawn_file.is_file() and drawn_file.read_text(encoding="utf-8") != staged_code:
            before = self._option_build(sb, part, drawn_file.read_text(encoding="utf-8"), work / "drawn",
                                        assembly=welded)
            before_asm = before.get("assembly")
        else:
            before = sb.results.get(part) or {}
            before_asm = sb.assembly
        stamp = _now().replace(":", "").replace("-", "")[:15]
        before_file = None
        if before.get("ok") and before.get("brep"):
            before_file = f"{part}-{stamp}-before.brep"
            shutil.copy2(before["brep"], d / before_file)
        out_opts, jobs = [], []
        before_welds = capture_welds(before_asm, d, part) if before_file else []
        card_baseline = before
        before_prov = before.get("provenance") or {}
        for k, o in enumerate(opts):
            code = o.get("code") if isinstance(o.get("code"), str) and o["code"].strip() else staged_code
            if code == staged_code:
                item = sb.results.get(part) or {}
                after_asm = sb.assembly
            else:
                item = self._option_build(sb, part, code, work / str(k), assembly=welded)
                after_asm = item.get("assembly")
            prov = item.get("provenance") or {}
            opt = {"label": o["label"].strip()[:80], "what": str(o.get("what") or "").strip()[:300],
                   "why": o["why"].strip()[:300], "code": code, "ok": bool(item.get("ok")),
                   "maker": prov.get("maker"), "material": prov.get("material"), "process": prov.get("process"),
                   "dfm": {k2: (item.get("dfm_summary") or {}).get(k2, 0) for k2 in ("errors", "warnings")},
                   "errors": [f.get("message", "") for f in item.get("dfm") or [] if f.get("severity") == "error"],
                   "images": {}}
            if not item.get("ok"):
                opt["error"] = str(item.get("error") or "does not build")[:300]
            elif item.get("brep"):
                name = f"{part}-{stamp}-o{k}"
                shutil.copy2(item["brep"], d / f"{name}.brep")
                base_file, base_welds, baseline = before_file, before_welds, before
                # Use the kernel's actual choice, not the presence of a rebuild= argument. A rejected or
                # explicitly disabled rebuild is still an edit of the STEP. If the option switches source
                # (or carries a different rebuild), build its unedited input with the same process.
                source = prov.get("geometry")
                keep_project = before is main_item and prov.get("imported") == before_prov.get("imported")
                baseline_error = None
                if source and (source != before_prov.get("geometry")
                               or prov.get("imported") != before_prov.get("imported")
                               or (source == "rebuild" and not keep_project)):
                    baseline = self._option_build(sb, part, code, work / f"baseline-{k}",
                                                  assembly=welded, unmodified_import=True)
                    if baseline.get("brep"):
                        base_file = f"{name}-before.brep"
                        shutil.copy2(baseline["brep"], d / base_file)
                        base_welds = capture_welds(baseline.get("assembly"), d, part)
                    else:
                        base_file, base_welds = None, []
                        baseline_error = baseline.get("error", "no baseline shape")
                if not jobs or code == staged_code:
                    card_baseline = baseline
                opt["diff"] = {"before": base_file, "after": f"{name}.brep"}
                if baseline_error:
                    opt["diff"]["error"] = baseline_error
                opt["welds"] = {"before": base_welds, "after": capture_welds(after_asm, d, part)}
                if base_file:
                    try:
                        raw = self.service.kernel.diff(d / base_file, d / f"{name}.brep", d, f"{name}-")
                        groups = [g for g in raw["groups"] if g.get("text")]
                        for i, g in enumerate(groups, 1):
                            g["pin"] = i
                        opt["diff"].update(added=Path(raw["added"]).name if raw.get("added") else None,
                                           removed=Path(raw["removed"]).name if raw.get("removed") else None,
                                           groups=groups,
                                           focus=focus(raw, groups, diff_settings()))
                        opt["changes"] = [g["text"] for g in groups][:6]
                    except Exception as exc:  # noqa: BLE001 - the option still shows its build and DFM
                        opt["diff"]["error"] = str(exc)[:200]
                jobs.append((k, self._option_job(part, opt, d, prov)))
            out_opts.append(opt)
        if work.is_dir():
            for stage in work.iterdir():
                self._drop_option_build(stage)
        shutil.rmtree(work, ignore_errors=True)
        findings = [{"rule": f.get("rule"), "message": f.get("message", "")} for f in card_baseline.get("dfm") or []
                    if f.get("severity") == "error"]
        if jobs and self.renderer is not None:
            try:
                pictures = self.renderer([j for _, j in jobs])
            except Exception:  # noqa: BLE001 - a card without pictures still lists its options
                pictures = {}
            for k, job in jobs:
                for side, data in (pictures.get(job["name"]) or {}).items():
                    if data:
                        fname = f"{job['name']}-{side}.png"
                        (d / fname).write_bytes(data)
                        out_opts[k]["images"][side] = fname
        with self._lock:
            task = self._load(tid)
            cards = task.setdefault("cards", {})
            card = {"part": part, "problem": problem.strip()[:400], "findings": findings, "options": out_opts,
                    "seq": self._card_seq(task), "when": _now()}
            cards.setdefault("parts", {})[part] = card
            self._mark_staged(task)
            self._save(task)
        self._emit("card", task)
        return {"task": tid, "part": part, "options": [
            {"option": i, "label": o["label"], "builds": o["ok"], "dfm": o["dfm"], "errors": o["errors"][:5],
             "staged": o.get("staged", False), "changes": o.get("changes", [])} for i, o in enumerate(out_opts)],
            "note": "Shown to the user as a card with a picture per option, zoomed onto its change (added material green, removed red). use_part_option(part, "
                    "option) stages one when the user picks it (their click sends you that call)."}

    @staticmethod
    def _option_job(part: str, opt: dict[str, Any], d: Path, prov: dict[str, Any]) -> dict[str, Any]:
        diff = opt.get("diff") or {}
        job = {"name": diff["after"].removesuffix(".brep"), "part": part,
               "provenance": {k: prov.get(k) for k in ("tag", "maker", "material", "process") if prov.get(k)}}
        for key in ("before", "after", "added", "removed"):
            job[key] = str(d / diff[key]) if diff.get(key) else None
        job["pins"] = [{"label": str(g["pin"]), "point": (g.get("points") or [None])[0], "side":
                        "removed" if g.get("kind") == "removed" else "added", "text": g.get("text", "")}
                       for g in diff.get("groups") or [] if (g.get("points") or [None])[0] is not None]
        job["zoom"] = diff.get("focus") or {}  # one red/green picture zoomed onto each change (or the part)
        job["welds"] = weld_paths(d, opt.get("welds"), part=part)
        return job

    def _mark_staged(self, task: dict[str, Any]) -> None:
        """Mark the option on each part card that is staged now (its code is the sandbox's part file)."""
        root = self.sandbox_root(task["id"])
        for card in ((task.get("cards") or {}).get("parts") or {}).values():
            path = root / "parts" / f"{card['part']}.py"
            now = path.read_text(encoding="utf-8") if path.is_file() else None
            for o in card["options"]:
                o["staged"] = now is not None and o.get("code") == now

    def option_spec(self, task_id: str, part: str, option: int) -> dict[str, Any]:
        """What the viewer needs to show one option of a part card against the geometry it edits."""
        task = self._load(task_id)
        card = ((task.get("cards") or {}).get("parts") or {}).get(part)
        if card is None or not 0 <= option < len(card["options"]):
            raise TaskError(f"{task_id} has no option {option} for {part!r}")
        opt = card["options"][option]
        diff = opt.get("diff") or {}
        if not diff.get("after"):
            raise TaskError(f"option {opt['label']!r} for {part} does not build")
        entry = {"name": part, "status": "modified" if diff.get("before") else "added", "diff": diff, "changes": [],
                 "after": {k: opt.get(k) for k in ("maker", "material", "process")}}
        d = self.task_dir(task_id) / "cards"
        return diff_view(d, entry, title=f"{part} · {opt['label']} · {task_id}", task=task_id, option=option,
                         welds=weld_paths(d, opt.get("welds"), part=part))

    def use_part_option(self, task_id: str | None, part: str, option: int) -> dict[str, Any]:
        """Stage one option of a part card (the user's pick): its code becomes the part's file in the sandbox."""
        tid = self._id(task_id)
        task = self._load(tid)
        card = ((task.get("cards") or {}).get("parts") or {}).get(part)
        if card is None or not 0 <= int(option) < len(card["options"]):
            raise TaskError(f"{tid} has no option {option} for {part!r}: show_part_options first")
        opt = card["options"][int(option)]
        sb = self.ensure_open(tid)
        out = sb.edit_part(part, code=opt["code"])
        with self._lock:
            task = self._load(tid)
            self._mark_staged(task)
            self._save(task)
        self._emit("card", task)
        return {"task": tid, "part": part, "option": opt["label"], **out,
                "note": "Staged. Check DFM and the assembly, then propose_task with a note for this choice."}

    def ready_card(self, task_id: str | None, parts: list[str]) -> dict[str, Any]:
        """The one card for parts that need no change: each part's picture, process, maker, material and stock,
        and every material its maker offers for that process that fits it (from Gusset's data)."""
        from . import import_review
        from .makers import registry

        tid = self._id(task_id)
        sb = self.sandbox(tid)
        d = self.task_dir(tid) / "cards"
        d.mkdir(parents=True, exist_ok=True)
        rows, jobs = [], []
        for name in dict.fromkeys(p for p in parts or [] if isinstance(p, str)):
            item = sb.results.get(name)
            if not item or not item.get("ok"):
                raise TaskError(f"{name!r} does not build in {tid}")
            prov = item.get("provenance") or {}
            mk = registry.get(prov.get("maker") or "")
            row = {"part": name, "process": prov.get("process"), "maker": prov.get("maker"),
                   "maker_name": mk.name if mk else prov.get("maker"), "material": prov.get("material"),
                   "dfm": {k: (item.get("dfm_summary") or {}).get(k, 0) for k in ("errors", "warnings")},
                   "materials": import_review.material_choices(sb, item), "image": None}
            stock = import_review.stock_label(sb, item)
            if stock:
                row["stock"] = stock
            geometry = ((item.get("process_info") or {}).get("imported") or {}).get("geometry")
            if geometry:
                row["geometry"] = {k: geometry[k] for k in ("source", "rebuild", "reason", "max_deviation",
                                                            "spline_faces_rebuild", "spline_faces_step")
                                   if k in geometry}
            if item.get("brep"):
                stamp = _now().replace(":", "").replace("-", "")[:15]
                fname = f"ready-{name}-{stamp}"
                shutil.copy2(item["brep"], d / f"{fname}.brep")
                jobs.append((len(rows), {"name": fname, "part": name, "after": str(d / f"{fname}.brep"),
                                         "before": None, "added": None, "removed": None, "pins": [],
                                         "provenance": {k: prov.get(k) for k in ("tag", "maker", "material",
                                                                                 "process")}}))
            rows.append(row)
        if not rows:
            raise TaskError("name the parts that need no change")
        if jobs and self.renderer is not None:
            try:
                pictures = self.renderer([j for _, j in jobs])
            except Exception:  # noqa: BLE001
                pictures = {}
            for i, job in jobs:
                png = (pictures.get(job["name"]) or {}).get("after")
                if png:
                    (d / f"{job['name']}.png").write_bytes(png)
                    rows[i]["image"] = f"{job['name']}.png"
        with self._lock:
            task = self._load(tid)
            task.setdefault("cards", {})["ready"] = {"parts": rows, "seq": self._card_seq(task), "when": _now()}
            self._save(task)
        self._emit("card", task)
        return {"task": tid, "parts": [{k: r.get(k) for k in ("part", "process", "maker", "material", "stock")}
                                       | {"materials": [m["material"] for m in r["materials"]]} for r in rows],
                "note": "Shown to the user as one card with each part's picture and its material choices. A click "
                        "on a material sends you set_material(part, material)."}

    # -------------------------------------------------------------- positions
    def position_card(self, task_id: str | None, component: str, at: Any, rotate: Any = None,
                      why: str = "") -> dict[str, Any]:
        """The agent asks before it holds ``component`` at a position instead of by a joint: a card in the task's
        conversation with Use a joint and Allow. Only the user's click answers it (``answer_position``); asking
        again for the component replaces its card and its answer."""
        from .assembly import source as src
        from .assembly.tools import _fmt, _vec3

        tid = self._id(task_id)
        sb = self.sandbox(tid)
        if not isinstance(why, str) or not why.strip():
            raise TaskError("say why no joint can place it (why=...): the user decides on it")
        text = sb.assembly_path.read_text(encoding="utf-8") if sb.has_assembly() else ""
        stmt = src.find(text, component) if text else None
        if stmt is None or stmt.kind != "add":
            raise TaskError(f"assembly.py has no component named {component!r}: add_component first, without a "
                            "position, then ask")
        if src.literal({k.arg: k.value for k in stmt.call.keywords}.get("ground")) is True:
            raise TaskError(f"{component} is the grounded component: it has its position already")
        try:
            at, rotate = _vec3(at, "at"), _vec3(rotate, "rotate")
        except Exception as exc:  # noqa: BLE001 - ServiceError: the agent is told
            raise TaskError(str(exc)) from exc
        with self._lock:
            task = self._load(tid)
            cards = task.setdefault("cards", {}).setdefault("positions", {})
            cards[component] = {"component": component, "at": at, "rotate": rotate, "why": why.strip(),
                                "answer": None, "seq": self._card_seq(task), "when": _now()}
            self._save(task)
        self._emit("card", task)
        return {"task": tid, "component": component, "at": at, "rotate": rotate, "asked": True,
                "note": f"Shown to the user as a card: hold {component} at {_fmt(at)}, rotate {_fmt(rotate)}? with "
                        "Use a joint and Allow. End your turn now and say in one line what you asked and why; their "
                        "click comes back as your next message. fix_position refuses until they allow it."}

    def answer_position(self, task_id: str, component: str, allow: bool) -> dict[str, Any]:
        """The user's click on a position card: ``allow`` lets fix_position hold the component there; Use a joint
        does not."""
        with self._lock:
            task = self._load(task_id)
            card = ((task.get("cards") or {}).get("positions") or {}).get(component)
            if card is None:
                raise TaskError(f"{task_id} has not asked about {component!r}")
            card["answer"] = "allow" if allow else "joint"
            card["answered"] = _now()
            self._save(task)
        self._emit("card", task)
        return dict(card)

    def position_grants(self, task_id: str) -> dict[str, dict[str, Any]]:
        """The positions the user allowed in a task: {component: {"at", "rotate"}}."""
        try:
            task = self._load(task_id)
        except TaskError:
            return {}
        cards = (task.get("cards") or {}).get("positions") or {}
        return {n: {"at": c["at"], "rotate": c["rotate"]} for n, c in cards.items() if c.get("answer") == "allow"}

    # ---------------------------------------------------------- interferences
    def interference_card(self, task_id: str | None, a: str, b: str, why: str = "") -> dict[str, Any]:
        """The agent asks the user to allow an interference its change makes on purpose (a press fit, a crush rib):
        a card in the task's conversation with the pair's overlap now and over motion, the agent's why, Fix the
        overlap and Allow this overlap. Only the user's click answers it (``answer_interference``); allowed, the pair's
        interference errors up to the volume shown stop blocking the task. Asking again replaces the card and its
        answer."""
        tid = self._id(task_id)
        if not isinstance(why, str) or not why.strip():
            raise TaskError("say why the overlap is meant (why=...): the user decides on it")
        if not a or not b or a == b:
            raise TaskError("name the two components that overlap (a, b)")
        asm = self.sandbox(tid).assembly or {}
        found = [f for f in _error_findings(asm.get("findings")) if f.get("rule") in INTERFERENCE_RULES
                 and sorted(f.get("components") or []) == sorted((a, b))]
        if not found:
            raise TaskError(f"check_assembly shows no interference between {a} and {b} in this task: nothing to allow")
        key = pair_key(a, b)
        volume = max(float(f.get("measured") or 0) for f in found)
        with self._lock:
            task = self._load(tid)
            cards = task.setdefault("cards", {}).setdefault("interferences", {})
            cards[key] = {"pair": key, "components": sorted((a, b)), "volume": round(volume, 3),
                          "found": [f.get("message", "") for f in found], "why": why.strip(), "answer": None,
                          "seq": self._card_seq(task), "when": _now()}
            self._save(task)
        self._emit("card", task)
        first, second = sorted((a, b))
        return {"task": tid, "pair": key, "volume": round(volume, 3), "asked": True,
                "note": f"Shown to the user as a card: allow {first} and {second} to overlap (up to {volume:.2f} mm³)? "
                        "with Fix the overlap and Allow this overlap. End your turn now and say in one line what you "
                        "asked and why; their click comes back as your next message. Until they allow it, the task "
                        "stays blocked by this interference."}

    def answer_interference(self, task_id: str, pair: str, allow: bool) -> dict[str, Any]:
        """The user's click on an interference card: ``allow`` lets the pair overlap in this task up to the volume the
        card showed; Fix the overlap does not."""
        with self._lock:
            task = self._load(task_id)
            card = ((task.get("cards") or {}).get("interferences") or {}).get(pair)
            if card is None:
                raise TaskError(f"{task_id} has not asked about the overlap of {pair!r}")
            card["answer"] = "allow" if allow else "fix"
            card["answered"] = _now()
            self._save(task)
        self._emit("card", task)
        return dict(card)

    def interference_grants(self, task_id: str) -> dict[str, dict[str, Any]]:
        """The overlaps the user allowed in a task: {"a/b": {"components", "volume"}}."""
        try:
            task = self._load(task_id)
        except TaskError:
            return {}
        cards = (task.get("cards") or {}).get("interferences") or {}
        return {k: {"components": c["components"], "volume": c["volume"]} for k, c in cards.items()
                if c.get("answer") == "allow"}

    def modify_card(self, task_id: str | None, component: str, changes: Any, why: str = "", tried: Any = None,
                    process: str | None = None, maker: str | None = None) -> dict[str, Any]:
        """The agent asks before it modifies a bought part (``ask_modify_bought``): a card in the task's conversation
        with what it would do, why no made part can, what it tried, Find another way and Allow: modify it. Only the
        user's click answers it (``answer_modify``); asking again for the component replaces its card."""
        tid = self._id(task_id)
        sb = self.sandbox(tid)
        comp = next((c for c in sb.project.components if c.name == component), None)
        if comp is None or comp.source is None:
            raise TaskError(f"no bought component {component!r} in components/: ask about one the project has")
        if isinstance(changes, str):
            changes = [changes]
        changes = [str(c).strip() for c in (changes or []) if str(c).strip()]
        if not changes:
            raise TaskError("say what the maker would do to it (changes=[\"Cut to 280 mm\", ...]): the user decides on it")
        if not isinstance(why, str) or not why.strip():
            raise TaskError("say why no made part can do it (why=...): modifying a bought part is the last resort")
        if isinstance(tried, str):
            tried = [tried]
        tried = [str(t).strip() for t in (tried or []) if str(t).strip()]
        if not tried:
            raise TaskError("say what you tried with the made parts first (tried=[...]): changing a made part always "
                            "comes before modifying a bought one")
        with self._lock:
            task = self._load(tid)
            cards = task.setdefault("cards", {}).setdefault("modify", {})
            cards[component] = {"component": component, "label": comp.source.label,
                                "description": comp.source.description, "changes": changes, "why": why.strip(),
                                "tried": tried, "process": process, "maker": maker, "answer": None,
                                "seq": self._card_seq(task), "when": _now()}
            self._save(task)
        self._emit("card", task)
        return {"task": tid, "component": component, "asked": True,
                "note": f"Shown to the user as a card: modify {component} ({comp.source.label})? with Find another way "
                        "and Allow: modify it. End your turn now and say in one line what you asked and why; their "
                        "click comes back as your next message. modify_bought refuses until they allow it."}

    def answer_modify(self, task_id: str, component: str, allow: bool) -> dict[str, Any]:
        """The user's click on a modify card: ``allow`` lets the task's agent modify the bought part; Find another way
        does not."""
        with self._lock:
            task = self._load(task_id)
            card = ((task.get("cards") or {}).get("modify") or {}).get(component)
            if card is None:
                raise TaskError(f"{task_id} has not asked about {component!r}")
            card["answer"] = "allow" if allow else "other"
            card["answered"] = _now()
            self._save(task)
        self._emit("card", task)
        return dict(card)

    def grant_modify(self, task_id: str, component: str, request: str = "") -> dict[str, Any]:
        """The user chose to modify a bought part themselves (Modify… on its process panel): their Allow for the task
        that does it, recorded as an answered card."""
        with self._lock:
            task = self._load(task_id)
            cards = task.setdefault("cards", {}).setdefault("modify", {})
            card = {"component": component, "changes": [request] if request else [], "why": "", "tried": [],
                    "answer": "allow", "answered": _now(), "by_user": True, "seq": self._card_seq(task),
                    "when": _now()}
            cards[component] = card
            self._save(task)
        return dict(card)

    def modify_grants(self, task_id: str) -> dict[str, dict[str, Any]]:
        """The bought components the user allowed to modify in a task: {component: card}."""
        try:
            task = self._load(task_id)
        except TaskError:
            return {}
        cards = (task.get("cards") or {}).get("modify") or {}
        return {n: dict(c) for n, c in cards.items() if c.get("answer") == "allow"}

    # ------------------------------------------------------------------ apply
    def _require_open(self, task_id: str) -> dict[str, Any]:
        if self.in_turn(task_id):
            raise TaskError("the agent is still working on it: wait for its turn to end (or stop it)")
        task = self._load(task_id)
        if task["status"] not in OPEN or task_id not in self._open:
            raise TaskError(f"{task_id} is {task['status']}, not open for review")
        return task

    def apply(self, task_id: str) -> dict[str, Any]:
        """Write the task's staged files into the project as one history step, rebuild, and roll it
        back if anything that built in the sandbox fails to build here. Only the user's click (or
        auto-apply, which the user turned on) calls this."""
        main = self.service
        with self._lock, self._project_lock:
            task = self._require_open(task_id)
            files = self.changed_files(task_id)
            makers, skills = self._staged_user(task_id)
            if not files and not makers and not skills:
                raise TaskError(f"{task_id} has no changes to apply")
            if blocking(task):
                raise TaskError(f"{task_id} cannot be applied: it adds errors ({errors_text(blocking(task))}). "
                                "Ask its agent to fix them (reply, or Mark up), or reject it")
            grants = self.interference_grants(task_id)
            if lost := [a for a in (task["revisions"][-1].get("allowed") if task["revisions"] else None) or []
                        if not interference_allowed({**a, "severity": "error"}, grants)]:
                raise TaskError(f"{task_id} cannot be applied: you no longer allow the overlap of "
                                f"{', '.join(pair_key(*a['components']) for a in lost)}; ask its agent to propose again")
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
            sandbox = self._sandboxes.get(task_id)
            store = main.versions
            had = store.latest() if store is not None else {}
            cur_before = store.parts() if store is not None else {}
            info: dict[str, Any] = {"task": task_id, "rev": rev}
            bridges = sandbox.applied_bridges() if sandbox is not None else []
            if bridges:
                info["bridges"] = bridges  # the bridge variants the task applied: their cards show Applied
            if makers:
                info["makers"] = sorted(makers)
            if skills:
                info["skills"] = sorted(skills)
            step = None
            with main._lock:
                if files:
                    step = self._apply_files(task_id, main, files, sandbox, touched, title, info, had, sb_root)
                if makers:
                    self._save_makers(main, makers)
                if skills:
                    self._save_skills(skills)
            exported = self._copy_exports(sb_root)
            if sandbox is not None:  # a variant its agent proposed stays usable, and undo reaches its card
                main.adopt_bridge_proposals(sandbox)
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
                "makers": sorted(makers), "skills": sorted(skills), "exports": exported,
                "assembly": assembly_snapshot(main.assembly)}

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

    @staticmethod
    def _save_skills(skills: dict[str, dict[str, str] | None]) -> None:
        """The skills a task adds, changes or removes are the user's (every project), not the project's."""
        from . import skills as user_skills

        try:
            user_skills.apply_staged(skills)
        except (user_skills.SkillError, OSError) as exc:
            raise TaskError(f"the skill could not be saved: {exc}") from exc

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
        with self._lock, self._project_lock:
            if self._open:
                raise TaskError(f"{', '.join(self.open_ids)} {'is' if len(self._open) == 1 else 'are'} open: "
                                "approve or reject it before reverting")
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

"""Project history: undoable steps that can span several files.

Every change Gusset makes to a project's files (a part edit, an assembly edit, a bridge that
adds a part, joints, fasteners and holes in another part) is one *step*. A step records each
file it touched as the bytes before and after, so undo and redo restore every file
byte-for-byte. Pure Python; the UI and the service share it.

Layout (local only, not in git)::

    .gusset/history/log.json      {"version": 1, "head": N, "steps": [...]}
    .gusset/history/blobs/<sha256>

``steps[:head]`` are applied; ``steps[head:]`` can be redone. A new step after an undo drops
the steps that could have been redone. Paths are relative to the project root, with ``/``.

Changes go through a :class:`Transaction`: it remembers each file's bytes the first time the
transaction touches it, and either commits (one step with every changed file) or rolls back
(every file restored, files it created removed).
"""

from __future__ import annotations

import ast
import datetime as dt
import hashlib
import json
import os
import threading
from collections import Counter
from contextvars import ContextVar
from pathlib import Path
from typing import Any

# One tool can commit several transactions. Concurrent tasks and hand edits must not share its purpose.
stage_what: ContextVar[str] = ContextVar("stage_what", default="")
stage_reason: ContextVar[str] = ContextVar("stage_reason", default="")

LOG_VERSION = 1
MAX_STEPS = 500


class HistoryError(RuntimeError):
    pass


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _rel(root: Path, path: str | Path) -> str:
    p = Path(path)
    if p.is_absolute():
        p = p.resolve().relative_to(root)
    rel = p.as_posix()
    if rel.startswith("../") or rel.startswith("/") or rel in ("", "."):
        raise HistoryError(f"{path} is not inside the project")
    if rel.startswith(".gusset/"):
        raise HistoryError(f"{rel}: files under .gusset/ are not project files")
    return rel


def live_after(steps: list[dict[str, Any]]) -> tuple[set[int], dict[int, set[int]]]:
    """Over ``History.steps()``: the applied steps whose changes are in the project's files now, and the same set
    right after each applied step. A revert step (``kind == "revert"``, ``info["step"]``: the step it went back
    to) makes the set what it was right after that step, plus itself."""
    live: set[int] = set()
    after: dict[int, set[int]] = {}
    for s in steps:
        if not s.get("applied", True):
            break
        target = (s.get("info") or {}).get("step") if s.get("kind") == "revert" else None
        if target in after:
            live = set(after[target])
        live.add(s["id"])
        after[s["id"]] = set(live)
    return live, after


class History:
    """The step log of one project."""

    def __init__(self, root: str | Path):
        self.root = Path(root).resolve()
        self.dir = self.root / ".gusset" / "history"
        self.blobs = self.dir / "blobs"
        self.log_path = self.dir / "log.json"
        self._lock = threading.RLock()
        self.staging = False
        self.listeners: list = []  # told each new step (the part versions link to it)

    # ---------------------------------------------------------------- storage
    def _load(self) -> dict[str, Any]:
        if not self.log_path.is_file():
            return {"version": LOG_VERSION, "head": 0, "steps": []}
        try:
            doc = json.loads(self.log_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise HistoryError(f"{self.log_path}: unreadable history ({exc})") from exc
        doc.setdefault("steps", [])
        doc["head"] = max(0, min(int(doc.get("head", len(doc["steps"]))), len(doc["steps"])))
        return doc

    def _save(self, doc: dict[str, Any]) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        tmp = self.log_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(doc, indent=1), encoding="utf-8")
        os.replace(tmp, self.log_path)

    def _put(self, data: bytes) -> str:
        sha = _sha(data)
        path = self.blobs / sha
        if not path.is_file():
            self.blobs.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(".tmp")
            tmp.write_bytes(data)
            os.replace(tmp, path)
        return sha

    def _get(self, sha: str) -> bytes:
        path = self.blobs / sha
        if not path.is_file():
            raise HistoryError(f"history blob {sha[:12]} is missing; that step cannot be restored")
        return path.read_bytes()

    def _current(self, rel: str) -> bytes | None:
        path = self.root / rel
        return path.read_bytes() if path.is_file() else None

    def _restore(self, rel: str, sha: str | None) -> None:
        path = self.root / rel
        if sha is None:
            if path.is_file():
                path.unlink()
            self._prune_dirs(path.parent)
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        data = self._get(sha)
        tmp = path.with_name(path.name + ".gusset-tmp")
        tmp.write_bytes(data)
        os.replace(tmp, path)

    def _prune_dirs(self, d: Path) -> None:
        """Remove directories a step created that are empty again (a component's folder)."""
        while d != self.root and d.is_relative_to(self.root) and d.name not in ("parts", "components"):
            try:
                d.rmdir()
            except OSError:
                return
            d = d.parent

    # ------------------------------------------------------------------ steps
    def steps(self) -> list[dict[str, Any]]:
        """Every step, oldest first, each with ``applied`` (False once undone)."""
        with self._lock:
            doc = self._load()
            return [dict(s, applied=i < doc["head"]) for i, s in enumerate(doc["steps"])]

    def summary(self, limit: int = 30) -> dict[str, Any]:
        with self._lock:
            doc = self._load()
            head = doc["head"]
            steps = doc["steps"]
            rows = [{"id": s["id"], "title": s["title"], "kind": s.get("kind", "edit"), "when": s.get("when"),
                     "files": [f["path"] for f in s["files"]], "applied": i < head}
                    for i, s in enumerate(steps)]
            return {"head": head, "count": len(steps), "can_undo": head > 0, "can_redo": head < len(steps),
                    "undo": steps[head - 1]["title"] if head > 0 else None,
                    "redo": steps[head]["title"] if head < len(steps) else None,
                    "steps": list(reversed(rows))[:limit]}

    def reasons(self) -> dict[str, str]:
        """Purpose of each staged file and named assembly statement, independent of the undo limit."""
        with self._lock:
            return self._load().get("reasons", {})

    def details(self) -> dict[str, str]:
        """What changed, by the same keys as the purpose, including non-geometric edits."""
        with self._lock:
            return self._load().get("details", {})

    def _changed_numbers(self, file):
        """Literal sizes introduced or removed by this edit. Never execute a part in the app."""
        def numbers(sha):
            if not sha:
                return Counter()
            return Counter(n.value for n in ast.walk(ast.parse(self.blob(sha)))
                           if isinstance(n, ast.Constant) and type(n.value) in (int, float))

        try:
            a, b = numbers(file["before"]), numbers(file["after"])
        except (SyntaxError, ValueError, HistoryError):
            return set()
        return (a - b).keys() | (b - a).keys()

    def _stage(self, doc, step, action="edit"):
        if not self.staging:
            return
        from .assembly.source import statements

        reasons = doc.setdefault("reasons", {})
        details = doc.setdefault("details", {})
        if action != "edit" and "previous_reasons" in step:
            for key, values in (("reasons", reasons), ("details", details)):
                for name, previous in step.get("previous_" + key, {}).items():
                    value = previous if action == "undo" else step["reason" if key == "reasons" else "what"]
                    if value:
                        values[name] = value
                    else:
                        values.pop(name, None)
            return
        # The UI's direct actions have no agent. Use the purpose of the chosen command.
        title = step["title"]
        verb, _, target = title.partition(" ")
        purpose = {"drag": f"Keep {target} in the position you chose.",
                   "dimension": f"Record the requested dimension {target}.",
                   "constraint": f"Hold the requested relation {target}.",
                   "place": f"Include {target} in the assembly.",
                   "import": f"Use the imported model in the assembly · {target}",
                   "move": f"Make {target} easier to read.",
                   "rename": f"Use the new name for {target}.",
                   "remove": f"Drop {target} from the design."}
        if verb in ("point", "line", "plane", "axis") or verb.isdigit():
            manual = f"Use {title} as a reference for the assembly."
        else:
            manual = purpose.get(verb, f"Apply your edit · {title}")
        reason = stage_reason.get() or (manual if action == "edit" else f"{action.title()} {title}")
        keys = {f["path"] for f in step["files"]}
        for f in step["files"]:
            if f["path"].startswith("parts/") and f["path"].endswith(".py") and f["before"] and f["after"]:
                keys.update(f"{f['path']}:{n:g}" for n in self._changed_numbers(f))
            if f["path"] != "assembly.py":
                continue
            def named(sha):
                text = self.blob(sha).decode("utf-8") if sha else ""
                return {s.name: text[s.start:s.end] for s in statements(text)}
            try:
                a, b = named(f["before"]), named(f["after"])
            except (ValueError, HistoryError):
                continue  # a broken old assembly can still be repaired
            keys.update("assembly:" + n for n in a.keys() | b.keys() if a.get(n) != b.get(n))
        what = stage_what.get() or title
        if action == "edit":
            step["previous_details"] = {key: details.get(key) for key in sorted(keys)}
            step["what"] = what
            step["previous_reasons"] = {key: reasons.get(key) for key in sorted(keys)}
            step["reason"] = reason
        reasons.update(dict.fromkeys(keys, reason))
        details.update(dict.fromkeys(keys, what))

    def record(self, title: str, files: dict[str, tuple[bytes | None, bytes | None]], kind: str = "edit",
               info: dict[str, Any] | None = None) -> dict[str, Any] | None:
        """Add a step: ``files`` maps a project-relative path to (before, after) bytes (None = no
        file). Files whose bytes did not change are left out; with none left, no step."""
        changed = {rel: ba for rel, ba in files.items() if ba[0] != ba[1]}
        if not changed:
            return None
        with self._lock:
            doc = self._load()
            steps = doc["steps"][: doc["head"]]
            next_id = max((s["id"] for s in doc["steps"]), default=0) + 1
            entry = {"id": next_id, "title": title, "kind": kind,
                     "when": dt.datetime.now().astimezone().isoformat(timespec="seconds"),
                     "files": [{"path": rel,
                                "before": self._put(b) if b is not None else None,
                                "after": self._put(a) if a is not None else None}
                               for rel, (b, a) in sorted(changed.items())]}
            if info:
                entry["info"] = info
            self._stage(doc, entry)
            steps.append(entry)
            if len(steps) > MAX_STEPS:
                steps = steps[-MAX_STEPS:]
            doc["steps"], doc["head"] = steps, len(steps)
            self._save(doc)
        for fn in list(self.listeners):
            fn(dict(entry, applied=True))
        return entry

    def _check(self, step: dict[str, Any], key: str, force: bool) -> None:
        if force:
            return
        changed = []
        for f in step["files"]:
            cur = self._current(f["path"])
            want = f[key]
            if (cur is None) != (want is None) or (cur is not None and _sha(cur) != want):
                changed.append(f["path"])
        if changed:
            what = "undo" if key == "after" else "redo"
            raise HistoryError(f"cannot {what} step {step['id']} ({step['title']}): "
                               f"{', '.join(changed)} changed since; save or discard those edits first "
                               f"(or {what} with force=True to overwrite them)")

    def undo(self, force: bool = False) -> dict[str, Any]:
        """Restore every file of the newest applied step to its bytes before the step."""
        with self._lock:
            doc = self._load()
            if doc["head"] == 0:
                raise HistoryError("nothing to undo")
            step = doc["steps"][doc["head"] - 1]
            self._check(step, "after", force)
            for f in step["files"]:
                self._restore(f["path"], f["before"])
            self._stage(doc, step, "undo")
            doc["head"] -= 1
            self._save(doc)
            return step

    def redo(self, force: bool = False) -> dict[str, Any]:
        """Apply the next undone step again (every file to its bytes after the step)."""
        with self._lock:
            doc = self._load()
            if doc["head"] >= len(doc["steps"]):
                raise HistoryError("nothing to redo")
            step = doc["steps"][doc["head"]]
            self._check(step, "before", force)
            for f in step["files"]:
                self._restore(f["path"], f["after"])
            self._stage(doc, step, "redo")
            doc["head"] += 1
            self._save(doc)
            return step

    def blob(self, sha: str) -> bytes:
        """A file's bytes as a step recorded them."""
        return self._get(sha)

    def revert_plan(self, step_id: int) -> dict[str, Any]:
        """What reverting to just after applied step ``step_id`` writes: ``files`` maps each path a later applied
        step touched to its sha right after ``step_id`` (None: no file), leaving out the ones already so;
        ``later`` the later applied steps; ``outside`` the paths that changed outside the history since."""
        with self._lock:
            doc = self._load()
            applied = doc["steps"][: doc["head"]]
            k = next((i for i, s in enumerate(applied) if s["id"] == step_id), None)
            if k is None:
                raise HistoryError(f"step {step_id} is not in the project's history (undone or too old)")
            later = applied[k + 1:]
            target: dict[str, str | None] = {}
            last: dict[str, str | None] = {}
            for st in later:
                for f in st["files"]:
                    target.setdefault(f["path"], f["before"])
                    last[f["path"]] = f["after"]
            files, outside = {}, []
            for rel, sha in target.items():
                cur = self._current(rel)
                cur_sha = _sha(cur) if cur is not None else None
                if cur_sha != last[rel]:
                    outside.append(rel)
                if cur_sha != sha:
                    files[rel] = sha
            return {"step": dict(applied[k]), "later": [dict(s) for s in later], "files": files,
                    "outside": sorted(outside)}

    def live_steps(self) -> set[int]:
        """The applied steps whose changes are in the project's files (``live_after``)."""
        live, _ = live_after(self.steps())
        return live

    def transaction(self, title: str, kind: str = "edit", info: dict[str, Any] | None = None) -> Transaction:
        return Transaction(self, title, kind, info)


class Transaction:
    """File changes that become one history step (or are all rolled back).

    ``with history.transaction("bridge A") as tx: tx.write("parts/x.py", text)``. Leaving the
    block with an exception restores every touched file; ``tx.rollback()`` does the same by
    hand. ``tx.commit()`` (or a clean exit) records the step.
    """

    def __init__(self, history: History, title: str, kind: str, info: dict[str, Any] | None):
        self.history = history
        self.root = history.root
        self.title = title
        self.kind = kind
        self.info = dict(info or {})
        self.before: dict[str, bytes | None] = {}
        self.done = False
        self.step: dict[str, Any] | None = None

    def __enter__(self) -> Transaction:
        return self

    def __exit__(self, exc_type, exc, tb) -> bool:
        if self.done:
            return False
        if exc_type is not None:
            self.rollback()
        else:
            self.commit()
        return False

    def path(self, rel: str | Path) -> Path:
        return self.root / _rel(self.root, rel)

    def _touch(self, rel: str) -> None:
        if self.done:
            raise HistoryError("the transaction is finished")
        if rel not in self.before:
            self.before[rel] = self.history._current(rel)

    def write(self, rel: str | Path, data: str | bytes) -> Path:
        rel = _rel(self.root, rel)
        self._touch(rel)
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        raw = data.encode("utf-8") if isinstance(data, str) else data
        tmp = path.with_name(path.name + ".gusset-tmp")
        tmp.write_bytes(raw)
        os.replace(tmp, path)
        return path

    def delete(self, rel: str | Path) -> None:
        rel = _rel(self.root, rel)
        self._touch(rel)
        path = self.root / rel
        if path.is_file():
            path.unlink()
        self.history._prune_dirs(path.parent)

    def changed(self) -> list[str]:
        return [rel for rel, b in self.before.items() if self.history._current(rel) != b]

    def rollback(self) -> None:
        """Put every touched file back as it was before the transaction."""
        if self.done:
            return
        for rel, data in self.before.items():
            path = self.root / rel
            if data is None:
                if path.is_file():
                    path.unlink()
                self.history._prune_dirs(path.parent)
            else:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(data)
        self.done = True

    def commit(self) -> dict[str, Any] | None:
        if self.done:
            return self.step
        files = {rel: (b, self.history._current(rel)) for rel, b in self.before.items()}
        self.step = self.history.record(self.title, files, self.kind, self.info)
        self.done = True
        return self.step


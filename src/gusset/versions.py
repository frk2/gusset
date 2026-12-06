"""Part versions: the built shape of each part after every change, linked to the history step that made it.

A *version* is a part's source and its built BREP. When a build gives a part a source (or a shape) it has not
had before, the store saves the BREP as the next version and links it to the history step that wrote that
source: an agent task (``T-n``), a bridge, or an edit from the app or the agent. The first build of a part
records how it was when the project opened. Building an earlier source again (an undo) makes that earlier
version current again; a version whose step is undone stays in the timeline, marked undone, so a task never
loses its record. The BREP is kept, so an old version diffs at once without rebuilding old code against
today's materials.

Layout (local only, not in git)::

    .gusset/versions/index.json                   every part's versions
    .gusset/versions/<part>/v<n>.brep             the built shape of each version
    .gusset/versions/diffs/<part>/v<a>-v<b>/      a diff between two versions (diff.json, added/removed BREPs)

Pure Python: diffs go through the kernel (``KernelClient.diff``).
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import shutil
import threading
from pathlib import Path
from typing import Any

from .cosmeticdiff import capture_welds, weld_paths
from .taskdiff import group_boxes, group_kind

VERSIONS_DIR = Path(".gusset") / "versions"
INDEX_VERSION = 1


class VersionError(RuntimeError):
    pass


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _now() -> str:
    return dt.datetime.now().astimezone().isoformat(timespec="seconds")


def part_files(root: Path, name: str) -> dict[str, str]:
    """The files a part's build comes from (its .py and any imported STEP), as rel path -> sha256."""
    out = {}
    for suffix in (".py", ".step", ".stp"):
        p = root / "parts" / f"{name}{suffix}"
        if p.is_file():
            out[f"parts/{name}{suffix}"] = _sha(p.read_bytes())
    return out


def fingerprint(item: dict[str, Any]) -> str:
    """What makes two builds of one source the same shape: volume, size and face count."""
    m = item.get("metrics") or {}
    size = [round(float(v), 2) for v in ((m.get("bbox") or {}).get("size") or [])]
    return f"{round(float(m.get('volume') or 0.0), 2)}|{size}|{m.get('faces')}"


def step_label(step: dict[str, Any] | None) -> str:
    if step is None:
        return "as opened"
    info = step.get("info") or {}
    if info.get("task"):
        return str(info["task"])
    return {"bridge": "bridge", "task": "task"}.get(step.get("kind", ""), "edit")


class VersionStore:
    """The versions of one project's parts (``ProjectService.versions``)."""

    def __init__(self, root: str | Path, history=None):
        self.root = Path(root).resolve()
        self.dir = self.root / VERSIONS_DIR
        self.index_path = self.dir / "index.json"
        self.history = history
        self._lock = threading.RLock()

    # ---------------------------------------------------------------- storage
    def _load(self) -> dict[str, Any]:
        if not self.index_path.is_file():
            return {"version": INDEX_VERSION, "parts": {}}
        try:
            doc = json.loads(self.index_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {"version": INDEX_VERSION, "parts": {}}
        doc.setdefault("parts", {})
        return doc

    def _save(self, doc: dict[str, Any]) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        tmp = self.index_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(doc, indent=1), encoding="utf-8")
        os.replace(tmp, self.index_path)

    def _steps(self) -> list[dict[str, Any]]:
        if self.history is None:
            return []
        try:
            return self.history.steps()
        except Exception:  # noqa: BLE001 - an unreadable log: no links
            return []

    # ---------------------------------------------------------------- record
    def record(self, item: dict[str, Any], assembly: dict | None = None) -> dict[str, Any] | None:
        """After a part built: its new version, or None when the build is one it already had (that version is
        current again)."""
        if item.get("kind") != "part" or not item.get("ok") or not item.get("brep"):
            return None
        name = item["name"]
        brep = Path(item["brep"])
        if not brep.is_file():
            return None
        files = part_files(self.root, name)
        if not files:
            return None
        geo = fingerprint(item)
        with self._lock:
            doc = self._load()
            versions = doc["parts"].setdefault(name, [])
            for v in reversed(versions):
                if v["files"] == files and v["geo"] == geo:
                    if doc.get("current", {}).get(name) != v["v"]:
                        doc.setdefault("current", {})[name] = v["v"]
                        self._save(doc)
                    return None
            n = max((v["v"] for v in versions), default=0) + 1
            rel = f"{name}/v{n}.brep"
            target = self.dir / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(brep, target)
            from .tasks import snapshot

            step = self._step_for(name, files, versions)
            entry = {"v": n, "files": files, "geo": geo, "brep": rel, "when": _now(),
                     "step": step["id"] if step else None,
                     "title": step["title"] if step else ("As the project opened" if not versions else
                                                          "Rebuilt (its source did not change)"),
                     "label": step_label(step) if step or not versions else "rebuild",
                     "task": (step.get("info") or {}).get("task") if step else None,
                     "snapshot": snapshot(item), "welds": capture_welds(assembly, self.dir, name)}
            versions.append(entry)
            doc.setdefault("current", {})[name] = n
            self._save(doc)
            return entry

    def _step_for(self, name: str, files: dict[str, str], versions: list[dict[str, Any]]) -> dict[str, Any] | None:
        """The newest applied step that wrote this part's files as they are now, and is not already an earlier
        version's step; else the newest applied step that changed project-wide files (materials, stock)."""
        linked = {v.get("step") for v in versions}
        steps = [s for s in self._steps() if s.get("applied")]
        for s in reversed(steps):
            if s["id"] in linked:
                continue
            for f in s["files"]:
                if f["path"] in files and f["after"] == files[f["path"]]:
                    return s
        if versions:
            for s in reversed(steps):
                if s["id"] in linked or s["id"] < max((v.get("step") or 0) for v in versions):
                    continue
                if any(not (f["path"].startswith(("parts/", "components/")) or f["path"] == "assembly.py")
                       for f in s["files"]):
                    return s
        return None

    def on_step(self, step: dict[str, Any]) -> None:
        """A history step was recorded: link it to the current version of each part it wrote, when that version
        was built before the step was recorded (a task's apply rebuilds first, then commits)."""
        with self._lock:
            doc = self._load()
            changed = False
            for f in step.get("files", []):
                p = Path(f["path"])
                if p.parts[0] != "parts" or len(p.parts) != 2 or f.get("after") is None:
                    continue
                versions = doc["parts"].get(p.stem) or []
                cur = doc.get("current", {}).get(p.stem)
                v = next((x for x in versions if x["v"] == cur), None)
                if v is None or v.get("step") is not None or v["files"].get(f["path"]) != f["after"]:
                    continue
                v.update(step=step["id"], title=step["title"], label=step_label(step),
                         task=(step.get("info") or {}).get("task"))
                changed = True
            if changed:
                self._save(doc)

    def forget(self, name: str, v: int) -> None:
        """Drop a version that never happened (a task's apply that rolled back)."""
        with self._lock:
            doc = self._load()
            versions = doc["parts"].get(name) or []
            keep = [x for x in versions if x["v"] != v]
            if len(keep) == len(versions):
                return
            doc["parts"][name] = keep
            if doc.get("current", {}).get(name) == v:
                doc["current"][name] = keep[-1]["v"] if keep else None
            (self.dir / name / f"v{v}.brep").unlink(missing_ok=True)
            self._save(doc)

    # ------------------------------------------------------------------ read
    def latest(self) -> dict[str, int]:
        """Each part's newest version number (to undo a rolled-back apply)."""
        doc = self._load()
        return {name: max((v["v"] for v in vs), default=0) for name, vs in doc["parts"].items()}

    def timeline(self, name: str) -> list[dict[str, Any]]:
        """A part's versions, oldest first, each with ``state``: current, applied (an earlier version still in
        the history) or undone (its step was undone or dropped)."""
        doc = self._load()
        versions = doc["parts"].get(name) or []
        steps = {s["id"]: s for s in self._steps()}
        cur = doc.get("current", {}).get(name)
        out = []
        for v in versions:
            step = steps.get(v.get("step")) if v.get("step") is not None else None
            if v["v"] == cur:
                state = "current"
            elif v.get("step") is not None and not (step and step.get("applied")):
                state = "undone"
            else:
                state = "applied"
            out.append({k: v[k] for k in ("v", "title", "label", "task", "step", "when", "snapshot") if k in v}
                       | {"state": state})
        return out

    def parts(self) -> dict[str, int | None]:
        """Every part with versions and its current version."""
        doc = self._load()
        return {name: doc.get("current", {}).get(name) for name in doc["parts"]}

    def get(self, name: str, v: int | str | None = None) -> dict[str, Any]:
        """One version (default: the current one) with the absolute path of its BREP."""
        doc = self._load()
        versions = doc["parts"].get(name)
        if not versions:
            raise VersionError(f"part {name!r} has no versions yet (it has not built)")
        if v is None or v == "current":
            v = doc.get("current", {}).get(name) or versions[-1]["v"]
        if isinstance(v, str):
            v = int(v.lstrip("vV"))
        found = next((x for x in versions if x["v"] == v), None)
        if found is None:
            raise VersionError(f"part {name!r} has no version v{v} (it has v1..v{versions[-1]['v']})")
        return dict(found, path=str(self.dir / found["brep"]))

    def previous(self, name: str, v: int) -> int | None:
        """The version before ``v`` in the timeline."""
        nums = [x["v"] for x in (self._load()["parts"].get(name) or []) if x["v"] < v]
        return max(nums) if nums else None

    def diff(self, kernel, name: str, a: int | str | None, b: int | str | None = None) -> dict[str, Any]:
        """The diff of version ``a`` to ``b`` (default: the one before ``b``, and ``b`` the current one), cached."""
        vb = self.get(name, b)
        if a is None:
            prev = self.previous(name, vb["v"])
            if prev is None:
                raise VersionError(f"{name} v{vb['v']} is its first version: nothing to compare it with")
            a = prev
        va = self.get(name, a)
        welds = weld_paths(self.dir, {"before": va.get("welds", []), "after": vb.get("welds", [])}, part=name)
        d = self.dir / "diffs" / name / f"v{va['v']}-v{vb['v']}"
        cached = d / "diff.json"
        if cached.is_file():
            try:
                return dict(json.loads(cached.read_text(encoding="utf-8")), welds=welds)
            except (OSError, json.JSONDecodeError):
                pass
        d.mkdir(parents=True, exist_ok=True)
        out = kernel.diff(va["path"], vb["path"], d)
        out.update(part=name, before={"v": va["v"], "path": va["path"], "label": va.get("label"), "title": va.get("title")},
                   after={"v": vb["v"], "path": vb["path"], "label": vb.get("label"), "title": vb.get("title")})
        cached.write_text(json.dumps(out, indent=1), encoding="utf-8")
        return dict(out, welds=welds)


def version_spec(raw: dict[str, Any], provenance: dict[str, Any] | None = None) -> dict[str, Any]:
    """A diff between two versions (``VersionStore.diff``) as the viewer shows it (``ViewerCore.set_diff``):
    BREP paths and one annotated pin per measured change group, numbered in order."""
    regions = {r["id"]: r for r in raw.get("regions", [])}
    groups = [dict(g, pin=i) for i, g in enumerate(raw.get("groups", []), 1)]
    pins = []
    for g in groups:
        points = g.get("points") or [regions[i]["centroid"] for i in g.get("regions", []) if i in regions]
        if points:
            pins.append({"label": str(g["pin"]), "point": points[0], "unexplained": False,
                         "points": points, "side": "removed" if g.get("kind") == "removed" else "added",
                         "text": g.get("text", ""), "kind": group_kind(g), "boxes": group_boxes(g, regions)})
    return {"part": raw.get("part"), "before": (raw.get("before") or {}).get("path"),
            "after": (raw.get("after") or {}).get("path"), "added": raw.get("added"), "removed": raw.get("removed"),
            "pins": pins, "groups": groups, "provenance": provenance or {}, "captions": True,
            "welds": raw.get("welds") or {}}

"""Project operations shared by the app and the MCP tools.

Every agent tool acts through this service: it edits part files, asks the
kernel worker to rebuild, and keeps the last build result of every part and
component. The app subscribes to results to refresh the tree and viewport.
"""

from __future__ import annotations

import shutil
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from .kernel.client import KernelClient, KernelError
from .project import ProjectError, check_name, check_part_source, load_project
from .provenance import ProvenanceError

PART_TEMPLATE_HINT = (
    "A part file starts with its provenance header, then build123d code, and assigns the final "
    "shape to `result`:\n\n"
    "from build123d import *\n"
    "from gusset import made, Machined\n\n"
    'PART = made(process=Machined(material="6061-T6"))\n\n'
    "with BuildPart() as p:\n    Box(60, 40, 5)\n\nresult = p.part\n"
)


class ServiceError(RuntimeError):
    pass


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
    if item.get("log"):
        out["log"] = item["log"][-2000:]
    return out


class ProjectService:
    def __init__(self, root: str | Path, kernel: KernelClient):
        self.root = Path(root).resolve()
        self.kernel = kernel
        self.results: dict[str, dict[str, Any]] = {}
        self.listeners: list[Callable[[dict[str, Any]], None]] = []
        self._lock = threading.RLock()
        self.project = load_project(self.root)

    # ----------------------------------------------------------------- build
    def regen(self, parts: list[str] | None = None) -> dict[str, Any]:
        """Rebuild the named parts, or the whole project when ``parts`` is None."""
        with self._lock:
            self.project = load_project(self.root)
            t0 = time.perf_counter()
            try:
                raw = self.kernel.build(self.root, parts=parts, components=parts is None)
            except KernelError as exc:
                raise ServiceError(str(exc)) from exc
            known = set(raw["parts"]) | set(raw["components"])
            self.results = {k: v for k, v in self.results.items() if k in known}
            for item in raw["items"]:
                if item["name"] in known:
                    self.results[item["name"]] = item
            event = {
                "project": raw["project"],
                "items": [self.results[k] for k in raw["parts"] + raw["components"] if k in self.results],
                "changed": [i["name"] for i in raw["items"]],
                "seconds": round(time.perf_counter() - t0, 3),
            }
        for listener in list(self.listeners):
            listener(event)
        return {
            "built": [item_summary(i) for i in raw["items"]],
            "seconds": event["seconds"],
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
                "parts": parts,
                "components": components,
                "part_file_format": PART_TEMPLATE_HINT,
            }

    def read_part(self, name: str) -> dict[str, Any]:
        path = self._part_path(name, must_exist=True)
        return {"name": name, "path": str(path), "source": path.read_text(encoding="utf-8")}

    def new_part(self, name: str, code: str) -> dict[str, Any]:
        path = self._part_path(name, must_exist=False)
        if path.exists():
            raise ServiceError(f"part {name!r} already exists; use edit_part to change it")
        self._check(code, name)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(code, encoding="utf-8")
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
        history = self.project.history_dir
        history.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, history / f"{name}.{time.strftime('%Y%m%d-%H%M%S')}.py")
        path.write_text(code, encoding="utf-8")
        return self._built(name)

    def delete_part(self, name: str) -> dict[str, Any]:
        path = self._part_path(name, must_exist=True)
        history = self.project.history_dir
        history.mkdir(parents=True, exist_ok=True)
        shutil.move(str(path), history / f"{name}.{time.strftime('%Y%m%d-%H%M%S')}.deleted.py")
        self.regen([])
        return {"deleted": name}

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

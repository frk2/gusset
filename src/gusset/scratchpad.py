"""Agent scratchpads: what an agent has staged, shown in the viewport, and its Show me's that explain it.

A task agent has one scratchpad: its task's staged model, coloured as a diff against the project (green added, red
removed, orange changed), updated as it stages. It stages anything it likes there with its ordinary tools; Approve still
holds the task to Gusset's rules. ``scratchpad(title, views)`` adds the agent's **Show me's**: points of interest, each
with a short explanation, text notes and dimensions on the real geometry. Gusset measures every dimension
(``showme_geometry``), so its number is the model's. The agent links them in its conversation (``gusset:view/<id>``)
and each one is a Show me pill there and in the scratchpad's list: a click glides the camera there, turns the other
parts see-through and draws its notes and dimensions until Esc.

* **One per conversation.** Each task agent's (``T-n``: its staged model) and the main agent's (``main``: the project
  as applied, which it never stages into: Show me's only, no diff colours).
* **Lifetime.** A task's record is kept in ``tasks/T-n/scratchpad.json`` until the task is applied or rejected
  (``release``); the main agent's in ``.gusset/scratchpad/main.json`` until it writes another or the user starts a
  new chat.
"""

from __future__ import annotations

import json
import os
import re
import threading
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .taskdiff import TASK_ID, scene_of
from .tasks import TASKS_DIR

MAIN = "main"  # the main agent's (the dispatcher's) scratchpad
MAX_VIEWS = 24
MAX_NOTES = 6  # text notes on the geometry per Show me
MAX_DIMENSIONS = 6
VIEWS = ("iso", "front", "back", "top", "bottom", "left", "right")
_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,31}$")


class ScratchpadError(RuntimeError):
    pass


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def agent_key(agent: str | None) -> str:
    """The scratchpad's owner: a task agent's task id, else the main agent's."""
    return agent if agent and TASK_ID.match(agent) else MAIN


def link_target(url: str) -> tuple[str, str] | None:
    """A clicked link's (kind, target) when it is a Show me link (``gusset:view/<id>``)."""
    if not url.startswith("gusset:"):
        return None
    kind, _, target = url[len("gusset:"):].partition("/")
    kind, target = kind.lower(), target.split("?")[0].split("#")[0]
    return (kind, target) if kind == "view" and target else None


def _xyz(value: Any, what: str) -> list[float]:
    try:
        out = [float(v) for v in value]
    except (TypeError, ValueError) as exc:
        raise ScratchpadError(f"{what} must be [x, y, z] in mm") from exc
    if len(out) != 3:
        raise ScratchpadError(f"{what} must be [x, y, z] in mm")
    return out


def _ref(value: Any, what: str) -> dict[str, Any]:
    """A face, edge or body as ``get_selection`` gives it: {component, topology, index}."""
    if not isinstance(value, dict) or not value.get("component"):
        raise ScratchpadError(f"{what}: a ref is {{component, topology: face|edge|body, index}}")
    topo = str(value.get("topology") or "body")
    if topo not in ("face", "edge", "body"):
        raise ScratchpadError(f"{what}: a ref's topology is face, edge or body")
    r: dict[str, Any] = {"component": str(value["component"]), "topology": topo}
    if topo != "body":
        if value.get("near") is not None and not value.get("index"):
            r["near"] = _xyz(value["near"], f"{what}: near")  # the nearest face or edge, in the part's coordinates
        else:
            try:
                r["index"] = int(value.get("index") or 0)
            except (TypeError, ValueError) as exc:
                raise ScratchpadError(f"{what}: a {topo}'s index is a number (1 and up, as get_selection gives)") \
                    from exc
            if r["index"] < 1:
                raise ScratchpadError(f"{what}: a {topo} ref needs its index (1 and up, as get_selection gives) or "
                                      "near: [x, y, z] in the part's coordinates")
    r["id"] = f"{r['component']}/{topo}" + (f"/{r['index']}" if "index" in r else "/near" if "near" in r else "")
    return r


def _target(value: Any, what: str) -> dict[str, Any] | list[float]:
    """A note's or a dimension's end: a ref, or a world point [x, y, z] in mm."""
    if isinstance(value, dict):
        return _ref(value, what)
    return _xyz(value, what)


def check_view(view: Any) -> dict[str, Any]:
    """A Show me as the viewer uses it: {id, label, text, parts, refs, point, size, direction, notes, dimensions}."""
    if not isinstance(view, dict):
        raise ScratchpadError("each view is {id, label, parts | refs | point, text, notes, dimensions, ...}")
    vid = str(view.get("id") or "")
    if not _ID.match(vid):
        raise ScratchpadError(f"view id {vid!r}: use letters, digits, - and _ (the link is gusset:view/<id>)")
    out: dict[str, Any] = {"id": vid, "label": " ".join(str(view.get("label") or vid).split())[:60]}
    text = " ".join(str(view.get("text") or "").split())
    if text:
        out["text"] = text[:400]
    parts = view.get("parts") or []
    if isinstance(parts, str):
        parts = [parts]
    out["parts"] = [str(p) for p in parts]
    out["refs"] = [_ref(r, f"view {vid}") for r in view.get("refs") or []]
    if view.get("point") is not None:
        out["point"] = _xyz(view["point"], f"view {vid}: point")
    if view.get("size") is not None:
        try:
            out["size"] = float(view["size"])
        except (TypeError, ValueError) as exc:
            raise ScratchpadError(f"view {vid}: size is the width to show around the point, in mm") from exc
        if out["size"] <= 0:
            raise ScratchpadError(f"view {vid}: size must be more than 0 mm")
    notes = view.get("notes") or []
    if len(notes) > MAX_NOTES:
        raise ScratchpadError(f"view {vid}: at most {MAX_NOTES} notes")
    out["notes"] = []
    for k, n in enumerate(notes, 1):
        if not isinstance(n, dict) or not str(n.get("text") or "").strip() or n.get("at") is None:
            raise ScratchpadError(f"view {vid}, note {k}: a note is {{text, at: ref or [x, y, z]}}")
        out["notes"].append({"text": " ".join(str(n["text"]).split())[:160],
                             "at": _target(n["at"], f"view {vid}, note {k}")})
    dims = view.get("dimensions") or []
    if len(dims) > MAX_DIMENSIONS:
        raise ScratchpadError(f"view {vid}: at most {MAX_DIMENSIONS} dimensions")
    out["dimensions"] = []
    for k, d in enumerate(dims, 1):
        what = f"view {vid}, dimension {k}"
        if not isinstance(d, dict) or (d.get("of") is None) == (d.get("between") is None):
            raise ScratchpadError(f'{what}: a dimension is {{"between": [a, b]}} or {{"of": ref}} (Gusset measures '
                                  "it; you may add a label, never the number)")
        dim: dict[str, Any] = {"label": " ".join(str(d.get("label") or "").split())[:40]}
        if d.get("of") is not None:
            dim["of"] = _ref(d["of"], what)
        else:
            ends = d["between"]
            if not isinstance(ends, list | tuple) or len(ends) != 2:
                raise ScratchpadError(f"{what}: between takes two ends, each a ref or [x, y, z]")
            dim["between"] = [_target(e, what) for e in ends]
        out["dimensions"].append(dim)
    if not (out["parts"] or out["refs"] or "point" in out or out["notes"] or out["dimensions"]):
        raise ScratchpadError(f"view {vid}: name what to show: parts, refs (faces, edges, bodies), a point, notes "
                              "or dimensions")
    direction = view.get("direction")
    if direction is not None:
        if isinstance(direction, str):
            if direction not in VIEWS:
                raise ScratchpadError(f"view {vid}: direction is one of {', '.join(VIEWS)} or [dx, dy, dz]")
            out["direction"] = direction
        else:
            dv = _xyz(direction, f"view {vid}: direction")
            if not any(dv):
                raise ScratchpadError(f"view {vid}: direction [0, 0, 0] has no direction")
            out["direction"] = dv
    return out


def view_names(view: dict[str, Any]) -> list[str]:
    """Every part, component or instance a Show me names: what stays solid while the rest turns see-through."""
    names = list(view.get("parts") or []) + [r["component"] for r in view.get("refs") or []]
    for n in view.get("notes") or []:
        if isinstance(n["at"], dict):
            names.append(n["at"]["component"])
    for d in view.get("dimensions") or []:
        for end in ([d["of"]] if d.get("of") else d.get("between") or []):
            if isinstance(end, dict):
                names.append(end["component"])
    return list(dict.fromkeys(names))


def _pin_refs(view: dict[str, Any], lookup) -> None:
    """Give every ref in ``view`` that names its face or edge by ``near`` (a point in the part's own coordinates)
    that face's or edge's index in the build, so what is saved names topology the way ``get_selection`` does."""
    from .showme_geometry import MeasureError, index_near

    def pin(ref: Any) -> Any:
        if not isinstance(ref, dict) or "near" not in ref:
            return ref
        found = lookup(ref["component"])
        if found is None:
            raise MeasureError(f"{ref['component']} is not in the model shown")
        index = index_near(found[0], ref["topology"], ref["near"])
        if not index:
            raise MeasureError(f"{ref['component']} has no {ref['topology']} near {ref['near']}")
        out = {k: x for k, x in ref.items() if k != "near"}
        return {**out, "index": index, "id": f"{ref['component']}/{ref['topology']}/{index}"}

    view["refs"] = [pin(r) for r in view["refs"]]
    for n in view["notes"]:
        n["at"] = pin(n["at"])
    for d in view["dimensions"]:
        if "of" in d:
            d["of"] = pin(d["of"])
        if "between" in d:
            d["between"] = [pin(e) for e in d["between"]]


class Scratchpads:
    """Every conversation's scratchpad record (its title and Show me's) in an open project.

    ``base(agent)`` (set by the app) returns the service an agent's scratchpad shows: its task's sandbox, else the
    project's. ``listeners`` get ``(agent, record or None)`` when a scratchpad is written or released.
    """

    def __init__(self, service, base: Callable[[str], Any] | None = None):
        self.service = service
        self.root: Path = service.root
        self.base = base or (lambda _agent: service)
        self.listeners: list[Callable[[str, dict[str, Any] | None], None]] = []
        self._lock = threading.RLock()

    # ---------------------------------------------------------------- storage
    def path(self, agent: str) -> Path:
        if agent == MAIN:
            return self.root / ".gusset" / "scratchpad" / "main.json"
        return self.root / TASKS_DIR / agent / "scratchpad.json"

    def get(self, agent: str) -> dict[str, Any] | None:
        try:
            return json.loads(self.path(agent).read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None

    def agents(self) -> list[str]:
        """The conversations that have a scratchpad record."""
        out = [MAIN] if self.path(MAIN).is_file() else []
        tasks = self.root / TASKS_DIR
        if tasks.is_dir():
            out += sorted((p.parent.name for p in tasks.glob("T-*/scratchpad.json")),
                          key=lambda t: int(t.split("-")[1]) if t.split("-")[1].isdigit() else 0)
        return out

    def _save(self, agent: str, record: dict[str, Any]) -> None:
        path = self.path(agent)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(record, indent=1), encoding="utf-8")
        os.replace(tmp, path)

    def _emit(self, agent: str, record: dict[str, Any] | None) -> None:
        for fn in list(self.listeners):
            fn(agent, record)

    # ------------------------------------------------------------------ write
    def write(self, agent: str, title: str, views: list[Any] | None = None) -> dict[str, Any]:
        """Write (or replace) ``agent``'s scratchpad: check its Show me's against the model it shows and measure
        their dimensions there."""
        from .showme_geometry import MeasureError, instance_lookup, measure, point_of

        title = " ".join(str(title or "").split())
        if not title:
            raise ScratchpadError("give the scratchpad a short title")
        views = [check_view(v) for v in views or []]
        if len(views) > MAX_VIEWS:
            raise ScratchpadError(f"at most {MAX_VIEWS} views")
        if len({v["id"] for v in views}) != len(views):
            raise ScratchpadError("each view needs its own id")
        svc = self.base(agent)
        scene = scene_of(svc.assembly)
        known = set(svc.results) | set(scene)
        where = "project" if agent == MAIN else "staged"
        lookup = instance_lookup(svc.results, scene)
        measured: list[dict[str, Any]] = []
        for v in views:
            missing = [n for n in view_names(v) if n not in known]
            if missing:
                raise ScratchpadError(f"view {v['id']}: {', '.join(missing)} not in the {where} model "
                                      "(name parts, components or assembly instances)")
            try:
                _pin_refs(v, lookup)  # a ref by its nearest point: the face's or edge's index, as the viewer needs it
                for n in v["notes"]:
                    point_of(n["at"], lookup)  # the ref exists
                dims = []
                for d in v["dimensions"]:
                    m = measure(d, lookup)
                    dims.append(f"{m['text']}{' (' + d['label'] + ')' if d['label'] else ''}")
            except MeasureError as exc:
                raise ScratchpadError(f"view {v['id']}: {exc}") from exc
            if dims:
                measured.append({"view": v["id"], "dimensions": dims})
        with self._lock:
            old = self.get(agent)
            record = {"agent": agent, "title": title[:120], "views": views, "updated": _now(),
                      "seq": int((old or {}).get("seq", 0)) + 1}
            self._save(agent, record)
        self._emit(agent, record)
        staged = ("your task's staged model, coloured as a diff against the project as it stands; stage with your "
                  "ordinary tools and it updates") if agent != MAIN else "the project as applied (you never stage)"
        return {"scratchpad": agent, "title": record["title"], "shows": staged, "views": [v["id"] for v in views],
                "measured": measured,
                "note": "Each view is a Show me pill in your conversation and in the scratchpad's list: a click glides "
                        "the camera there, turns the other parts see-through and draws its notes and dimensions. "
                        "Your final reply this turn explains the scratchpad: what you staged, the numbers that "
                        "decide (the measured ones above), your pick and why, linking [a label](gusset:view/<id>). "
                        "It replaces your earlier scratchpad."}

    # ---------------------------------------------------------------- release
    def release(self, agent: str) -> bool:
        """Remove ``agent``'s scratchpad (its task was applied or rejected, or the main agent's chat was reset)."""
        with self._lock:
            had = self.path(agent).is_file()
            try:
                self.path(agent).unlink()
            except FileNotFoundError:
                pass
        if had:
            self._emit(agent, None)
        return had

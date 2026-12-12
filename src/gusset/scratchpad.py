"""What an agent shows in the viewport: what it has staged (a task's Diff) and its Show me's that explain it.

"Scratchpad" is only the code's name: the app says Diff and Show me's, and no skill, prompt or tool the agents get
says scratchpad (the tool is ``show_me``, its skill ``gusset:gusset-show-me``).

A task agent has one scratchpad: its task's staged model, coloured as a diff against the project (green added, red
removed, orange changed), updated as it stages. It stages anything it likes there with its ordinary tools; Approve still
holds the task to Gusset's rules. ``show_me(title, views)`` adds the agent's **Show me's**: points of interest, each
with a short explanation, text notes and dimensions on the real geometry. Gusset measures every dimension
(``showme_geometry``), so its number is the model's. The agent links them in its conversation (``gusset:view/<id>``)
and each one is a Show me pill there and in the scratchpad's list: a click glides the camera there, turns the other
parts see-through and draws its notes and dimensions until Esc.

* **One per conversation.** Each task agent's (``T-n``: its staged model) and the main agent's (``main``: the project
  as applied, which it never stages into: Show me's only, no diff colours).
* **Lifetime.** A task's record is kept in ``tasks/T-n/scratchpad.json`` until the task is applied or rejected
  (``release``); the main agent's in ``.gusset/scratchpad/main.json`` until it writes another or the user starts a
  new chat.
* **Older links keep working.** A write replaces the scratchpad's Show me's, but the ones it drops stay in the record
  (``earlier``), and a released task's go to ``tasks/T-n/showme.json``, so a link in an older reply still finds its
  Show me (``find_view``). Every face and edge it names remembers a point on it and its kind of surface or curve
  (``was``), so after a rebuild renumbers them ``refresh_view`` finds them again; a Show me whose parts, faces or
  edges are gone no longer applies, and its pill is drawn gray (``gone_links``).
"""

from __future__ import annotations

import json
import math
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
MAX_EARLIER = 48  # Show me's an agent's later scratchpads dropped, kept for the links in its older replies
REFIND_TOL = 0.01  # mm: a face or edge is the same one when the point it remembers is on it (and of its kind)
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


def _refs_of(view: dict[str, Any]) -> list[dict[str, Any]]:
    """Every face, edge or body ref in a Show me: its refs, its notes' and its dimensions' ends."""
    out = [r for r in view.get("refs") or []]
    out += [n["at"] for n in view.get("notes") or [] if isinstance(n.get("at"), dict)]
    for d in view.get("dimensions") or []:
        out += [e for e in ([d["of"]] if d.get("of") else d.get("between") or []) if isinstance(e, dict)]
    return out


def _kind(sub) -> str:
    """A face's kind of surface or an edge's kind of curve (``GeomAbs_Plane``, ``GeomAbs_Circle``, ...)."""
    from OCP.BRepAdaptor import BRepAdaptor_Curve, BRepAdaptor_Surface
    from OCP.TopAbs import TopAbs_FACE
    from OCP.TopoDS import TopoDS

    if sub.ShapeType() == TopAbs_FACE:
        return str(BRepAdaptor_Surface(TopoDS.Face(sub)).GetType().name)
    return str(BRepAdaptor_Curve(TopoDS.Edge(sub)).GetType().name)


def _sub(shape, topology: str, index: int):
    from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE

    from .geometry import indexed_map

    m = indexed_map(shape, TopAbs_FACE if topology == "face" else TopAbs_EDGE)
    return m.FindKey(index) if 1 <= index <= m.Extent() else None


def _remember_refs(view: dict[str, Any], lookup) -> None:
    """Each face or edge ref remembers a point on it (in the part's own coordinates) and its kind (``was``), so a
    rebuild that renumbers the part's faces and edges does not lose it (``refresh_view``)."""
    from .showme_geometry import anchor

    for ref in _refs_of(view):
        if ref.get("topology") not in ("face", "edge") or not ref.get("index"):
            continue
        found = lookup(ref["component"])
        sub = _sub(found[0], ref["topology"], int(ref["index"])) if found is not None else None
        if sub is not None:
            ref["was"] = {"at": [round(c, 6) for c in anchor(sub)], "kind": _kind(sub)}


def _same(sub, was: dict[str, Any]) -> bool:
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeVertex
    from OCP.BRepExtrema import BRepExtrema_DistShapeShape
    from OCP.gp import gp_Pnt
    from OCP.TopAbs import TopAbs_FACE

    from .showme_geometry import face_middle

    if sub is None or _kind(sub) != was.get("kind"):
        return False
    dist = BRepExtrema_DistShapeShape(sub, BRepBuilderAPI_MakeVertex(gp_Pnt(*was["at"])).Vertex())
    if dist.IsDone() and dist.Value() <= REFIND_TOL:
        return True
    # a ref written before its point had to be on the face: a face's middle in its parameters, which is in the hole of
    # a face with one (an axle's end with a centre hole)
    return sub.ShapeType() == TopAbs_FACE and math.dist(face_middle(sub), was["at"]) <= REFIND_TOL


def _refind(shape, topology: str, was: dict[str, Any]) -> int:
    """The face or edge of ``shape`` that is the one ``was`` remembers (its kind, its point on it): the one nearest
    to that point when it is, else the first that is; 0 when none is."""
    from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE

    from .geometry import indexed_map
    from .showme_geometry import index_near

    near = index_near(shape, topology, was["at"])
    if near and _same(_sub(shape, topology, near), was):
        return near
    m = indexed_map(shape, TopAbs_FACE if topology == "face" else TopAbs_EDGE)
    return next((i for i in range(1, m.Extent() + 1) if _same(m.FindKey(i), was)), 0)


def refresh_view(view: dict[str, Any], lookup) -> tuple[dict[str, Any], str | None]:
    """A Show me as it applies to the model ``lookup`` gives (``showme_geometry``): a copy whose faces and edges are
    found again where a rebuild renumbered them, and None; or the view and why it no longer applies (a part it
    names, or a face or edge it points at, is gone; a dimension cannot be measured)."""
    import copy

    from .showme_geometry import MeasureError, measure

    out = copy.deepcopy(view)
    for name in view_names(out):
        if lookup(name) is None:
            return view, f"{name} is no longer in the model"
    for ref in _refs_of(out):
        topo = ref.get("topology")
        if topo not in ("face", "edge"):
            continue
        shape = lookup(ref["component"])[0]
        index, was = int(ref.get("index") or 0), ref.get("was")
        if was is None:  # written before refs remembered a point: its number is all there is
            if _sub(shape, topo, index) is None:
                return view, f"{ref['component']} has no {topo} {index} now"
            continue
        if _same(_sub(shape, topo, index), was):
            continue
        again = _refind(shape, topo, was)
        if not again:
            return view, f"the {topo} of {ref['component']} it points at is gone"
        ref["index"], ref["id"] = again, f"{ref['component']}/{topo}/{again}"
    for d in out.get("dimensions") or []:
        try:
            measure(d, lookup)
        except MeasureError as exc:
            return view, str(exc)
    return out, None


def _earlier(views: list[dict[str, Any]], old: dict[str, Any] | None) -> list[dict[str, Any]]:
    """The Show me's a write drops (an id it does not use again), newest first, for the links in older replies."""
    ids = {v["id"] for v in views}
    out: list[dict[str, Any]] = []
    for v in list((old or {}).get("views") or []) + list((old or {}).get("earlier") or []):
        if v["id"] not in ids:
            ids.add(v["id"])
            out.append(v)
    return out[:MAX_EARLIER]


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
    def write(self, agent: str, title: str, views: list[Any] | None = None, *, groups=()) -> dict[str, Any]:
        """Write (or replace) ``agent``'s scratchpad: check its Show me's against the model it shows and measure
        their dimensions there."""
        from .showme_geometry import MeasureError, instance_lookup, measure, point_of

        title = " ".join(str(title or "").split())
        if not title:
            raise ScratchpadError("give your Show me's a short title")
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
            # Save the expansion with the view so older links keep the same scope after review.
            named = set(view_names(v))
            sources = named - scene.keys()
            named.update(n for n, i in scene.items() if i["source"] in sources)
            for group in groups:
                parts = group["parts"]
                if len(parts) > 1 and named.intersection(parts) and set(parts) <= scene.keys():
                    v["parts"].extend(n for n in parts if n not in v["parts"])
                    v.setdefault("join_groups", []).append(group)
                    if v["label"] == v["id"]:
                        v["label"] = group["intent"]
            missing = [n for n in view_names(v) if n not in known]
            if missing:
                raise ScratchpadError(f"view {v['id']}: {', '.join(missing)} not in the {where} model "
                                      "(name parts, components or assembly instances)")
            try:
                _pin_refs(v, lookup)  # a ref by its nearest point: the face's or edge's index, as the viewer needs it
                _remember_refs(v, lookup)  # and a point on it, to find it again after a rebuild renumbers it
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
            seq = int((old or {}).get("seq", 0)) + 1
            for v in views:
                v["seq"] = seq
            record = {"agent": agent, "title": title[:120], "views": views, "updated": _now(), "seq": seq,
                      "earlier": _earlier(views, old)}
            self._save(agent, record)
        self._emit(agent, record)
        staged = ("your task's staged model, coloured as a diff against the project as it stands; stage with your "
                  "ordinary tools and it updates") if agent != MAIN else "the project as applied (you never stage)"
        return {"show_me": agent, "title": record["title"], "shows": staged, "views": [v["id"] for v in views],
                "measured": measured,
                "note": "Each view is a Show me pill in your conversation and in the list beside the viewport: a click glides "
                        "the camera there, turns the other parts see-through and draws its notes and dimensions. "
                        "Your final reply this turn explains them: what you staged, the numbers that "
                        "decide (the measured ones above), your pick and why, linking [a label](gusset:view/<id>). "
                        "They replace your earlier Show me's."}

    # ------------------------------------------------------------ older links
    def archive_path(self, agent: str) -> Path:
        """A released task's Show me's, for the links in its conversation."""
        return self.root / TASKS_DIR / agent / "showme.json"

    def all_views(self, agent: str) -> list[dict[str, Any]]:
        """Every Show me a link in ``agent``'s conversation can name, newest first: its scratchpad's, then the ones
        its later scratchpads dropped, else (a released task) the archived ones."""
        record = self.get(agent)
        if record is None:
            if agent == MAIN:
                return []
            try:
                return list(json.loads(self.archive_path(agent).read_text(encoding="utf-8")).get("views") or [])
            except (OSError, json.JSONDecodeError):
                return []
        return list(record.get("views") or []) + list(record.get("earlier") or [])

    def find_view(self, agent: str, vid: str) -> tuple[dict[str, Any], bool] | None:
        """The Show me ``gusset:view/<vid>`` names in ``agent``'s conversation and whether it is in its scratchpad
        now (an older link: the newest Show me of that id, as it was written)."""
        record = self.get(agent) or {}
        current = {v["id"] for v in record.get("views") or []}
        view = next((v for v in self.all_views(agent) if v["id"] == vid), None)
        return (view, vid in current) if view is not None else None

    def gone_links(self, agent: str) -> dict[str, str]:
        """The Show me's of ``agent``'s conversation that no longer apply to the model its scratchpad shows (a
        released task's: the project), by id, with the reason: their parts, faces or edges are gone."""
        from .showme_geometry import instance_lookup

        views = self.all_views(agent)
        if not views:
            return {}
        svc = self.base(agent)
        lookup = instance_lookup(svc.results, scene_of(svc.assembly))
        out: dict[str, str] = {}
        for v in views:
            if v["id"] not in out:
                _view, why = refresh_view(v, lookup)
                if why:
                    out[v["id"]] = why
        return out

    # ---------------------------------------------------------------- release
    def release(self, agent: str) -> bool:
        """Remove ``agent``'s scratchpad (its task was applied or rejected, or the main agent's chat was reset). A
        task's Show me's stay in ``showme.json`` for the links in its conversation."""
        with self._lock:
            had = self.path(agent).is_file()
            if had and agent != MAIN and (views := self.all_views(agent)):
                archive = self.archive_path(agent)
                tmp = archive.with_suffix(".json.tmp")
                tmp.write_text(json.dumps({"agent": agent, "views": views, "released": _now()}, indent=1),
                               encoding="utf-8")
                os.replace(tmp, archive)
            try:
                self.path(agent).unlink()
            except FileNotFoundError:
                pass
        if had:
            self._emit(agent, None)
        return had

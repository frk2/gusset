"""Agent scratchpads: one page per agent conversation, shown beside the viewport.

A scratchpad is where an agent shows what fits nowhere else (research, proposals, a comparison): a short HTML page
and the 3D model it is about. The app shows the model on the left of the centre area and the page on the right;
links in the page (``gusset:view/<id>``) glide the camera to a point of interest and highlight it.

* **One per conversation.** The main agent's (``main``) and each task agent's (``T-n``). ``scratchpad(...)`` writes
  it or replaces it.
* **Always a model.** ``model`` names what the viewport shows: ``staged`` (a task's staged model), ``project``, a
  proposal's id, or ``{"diff": part or "T-n"}``.
* **Proposals.** A proposal is a list of the agent's own tool calls (``new_part``, ``edit_part``, ``add_joint``…)
  that Gusset runs on a scratch copy of the agent's model in ``.gusset/staging/scratchpad/<agent>/<id>/``. It
  follows Gusset's rules as a task does: each part it adds or changes is a made part with a process, maker and
  material that builds without new errors, and each part or component it adds is joined to the assembly (a rigid
  joint says how it is held). It never reaches the project: picking one is a request to the task's agent.
* **Lifetime.** A task's scratchpad is kept in ``tasks/T-n/scratchpad.json`` until the task is applied or rejected
  (``release``); the main agent's in ``.gusset/scratchpad/main.json`` until it writes another or the user starts a
  new chat. Proposal copies are rebuilt from their calls when needed (after a restart).
"""

from __future__ import annotations

import json
import os
import re
import shutil
import threading
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .taskdiff import TASK_ID, scene_of
from .tasks import (
    TASKS_DIR,
    added_errors,
    copy_project,
    joins_of,
    project_files,
    snapshot,
    what_changed,
)

SCRATCH_DIR = Path(".gusset") / "staging" / "scratchpad"  # the proposals' scratch copies, per agent
MAIN = "main"  # the main agent's (the dispatcher's) scratchpad
MAX_HTML = 1_000_000  # bytes: Qt WebEngine's setHtml takes up to 2 MB
MAX_PROPOSALS = 4
MAX_VIEWS = 24
VIEWS = ("iso", "front", "back", "top", "bottom", "left", "right")
# the agent tools a proposal may run: changes to parts and the assembly, each checked as in a task
PROPOSAL_TOOLS = frozenset({
    "new_part", "edit_part", "set_maker", "set_material", "add_component", "place", "add_joint", "edit_joint",
    "set_joint_value", "fasten", "remove",
})
_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,31}$")
# links in the page: gusset:view/<id> (a point of interest) and gusset:model/<staged|project|proposal id>
_LINK = re.compile(r"""href\s*=\s*(["'])gusset:([a-z]+)/([^"']*)\1""", re.IGNORECASE)
# where the page's links go in the browser: a reserved name (RFC 6761) that never resolves; the page catches them
LINK_HOST = "link.gusset.invalid"


class ScratchpadError(RuntimeError):
    pass


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def agent_key(agent: str | None) -> str:
    """The scratchpad's owner: a task agent's task id, else the main agent's."""
    return agent if agent and TASK_ID.match(agent) else MAIN


def links_in(html: str) -> list[tuple[str, str]]:
    """The ``gusset:`` links of a page: (kind, target), such as ("view", "bend")."""
    return [(m.group(2).lower(), m.group(3)) for m in _LINK.finditer(html)]


def browser_html(html: str) -> str:
    """The page as the browser loads it: its ``gusset:`` links point at ``LINK_HOST``, where the page's navigation
    handler catches them (Chromium drops a click on a scheme it does not know)."""
    return _LINK.sub(lambda m: f'href={m.group(1)}https://{LINK_HOST}/{m.group(2).lower()}/{m.group(3)}{m.group(1)}',
                     html)


def link_target(url: str) -> tuple[str, str] | None:
    """A clicked link's (kind, target) when it is one of the page's ``gusset:`` links, else None."""
    for prefix in (f"https://{LINK_HOST}/", f"http://{LINK_HOST}/", "gusset:"):
        if url.startswith(prefix):
            kind, _, target = url[len(prefix):].partition("/")
            return kind.lower(), target.split("?")[0].split("#")[0]
    return None


def _xyz(value: Any, what: str) -> list[float]:
    try:
        out = [float(v) for v in value]
    except (TypeError, ValueError) as exc:
        raise ScratchpadError(f"{what} must be [x, y, z] in mm") from exc
    if len(out) != 3:
        raise ScratchpadError(f"{what} must be [x, y, z] in mm")
    return out


def check_view(view: Any) -> dict[str, Any]:
    """A point of interest as the viewer uses it: {id, label, parts, refs, point, size, direction, highlight,
    model}."""
    if not isinstance(view, dict):
        raise ScratchpadError("each view is {id, label, parts | refs | point, ...}")
    vid = str(view.get("id") or "")
    if not _ID.match(vid):
        raise ScratchpadError(f"view id {vid!r}: use letters, digits, - and _ (the link is gusset:view/<id>)")
    out: dict[str, Any] = {"id": vid, "label": str(view.get("label") or vid)[:80]}
    parts = view.get("parts") or []
    if isinstance(parts, str):
        parts = [parts]
    out["parts"] = [str(p) for p in parts]
    refs = []
    for ref in view.get("refs") or []:
        if not isinstance(ref, dict) or not ref.get("component"):
            raise ScratchpadError(f"view {vid}: each ref is {{component, topology: face|edge|body, index}}")
        topo = str(ref.get("topology") or "body")
        if topo not in ("face", "edge", "body"):
            raise ScratchpadError(f"view {vid}: a ref's topology is face, edge or body")
        r = {"component": str(ref["component"]), "topology": topo}
        if topo != "body":
            r["index"] = int(ref.get("index") or 0)
            if r["index"] < 1:
                raise ScratchpadError(f"view {vid}: a {topo} ref needs its index (1 and up, as get_selection gives)")
        r["id"] = f"{r['component']}/{topo}" + (f"/{r['index']}" if topo != "body" else "")
        refs.append(r)
    out["refs"] = refs
    if view.get("point") is not None:
        out["point"] = _xyz(view["point"], f"view {vid}: point")
    if view.get("size") is not None:
        try:
            out["size"] = float(view["size"])
        except (TypeError, ValueError) as exc:
            raise ScratchpadError(f"view {vid}: size is the width to show around the point, in mm") from exc
        if out["size"] <= 0:
            raise ScratchpadError(f"view {vid}: size must be more than 0 mm")
    if not (out["parts"] or refs or "point" in out):
        raise ScratchpadError(f"view {vid}: name what to show: parts, refs (faces, edges, bodies) or a point")
    direction = view.get("direction")
    if direction is not None:
        if isinstance(direction, str):
            if direction not in VIEWS:
                raise ScratchpadError(f"view {vid}: direction is one of {', '.join(VIEWS)} or [dx, dy, dz]")
            out["direction"] = direction
        else:
            d = _xyz(direction, f"view {vid}: direction")
            if not any(d):
                raise ScratchpadError(f"view {vid}: direction [0, 0, 0] has no direction")
            out["direction"] = d
    out["highlight"] = bool(view.get("highlight", True))
    if view.get("model") is not None:
        out["model"] = str(view["model"])
    return out


def check_model(model: Any, agent: str) -> dict[str, Any]:
    """``model`` as stored: {"show": "staged" | "project" | <proposal id>} or {"diff": part or "T-n"}."""
    if model is None or model == "":
        model = "project" if agent == MAIN else "staged"
    if isinstance(model, dict):
        if model.get("diff"):
            return {"diff": str(model["diff"])}
        if model.get("show"):
            model = str(model["show"])
        else:
            raise ScratchpadError('model is "staged", "project", a proposal\'s id, or {"diff": part or "T-n"}')
    model = str(model)
    if model == "staged" and agent == MAIN:
        raise ScratchpadError('the main agent has no staged model: show "project", a proposal or a diff')
    return {"show": model}


class Scratchpads:
    """Every conversation's scratchpad in an open project.

    ``base(agent)`` (set by the app) returns the service an agent's proposals start from: its task's sandbox, else
    the project's. ``sandbox_listeners`` are told about each proposal's service (the app shows its builds), and
    ``listeners`` get ``(agent, record or None)`` when a scratchpad is written or released.
    """

    def __init__(self, service, base: Callable[[str], Any] | None = None):
        self.service = service
        self.root: Path = service.root
        self.base = base or (lambda _agent: service)
        self.listeners: list[Callable[[str, dict[str, Any] | None], None]] = []
        self.sandbox_listeners: list[Callable[[str, str, Any], None]] = []
        self._lock = threading.RLock()
        self._services: dict[tuple[str, str], Any] = {}

    # ---------------------------------------------------------------- storage
    def path(self, agent: str) -> Path:
        if agent == MAIN:
            return self.root / ".gusset" / "scratchpad" / "main.json"
        return self.root / TASKS_DIR / agent / "scratchpad.json"

    def staging(self, agent: str, proposal: str | None = None) -> Path:
        d = self.root / SCRATCH_DIR / agent
        return d / proposal if proposal else d

    def get(self, agent: str) -> dict[str, Any] | None:
        try:
            return json.loads(self.path(agent).read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None

    def agents(self) -> list[str]:
        """The conversations that have a scratchpad."""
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
    def write(self, agent: str, title: str, html: str, model: Any = None, views: list[Any] | None = None,
              proposals: list[Any] | None = None) -> dict[str, Any]:
        """Write (or replace) ``agent``'s scratchpad: build its proposals, check its views and links, save it."""
        title = str(title or "").strip()
        if not title:
            raise ScratchpadError("give the scratchpad a short title")
        if not isinstance(html, str) or not html.strip():
            raise ScratchpadError("html is the page: a brief visual description of what the model shows")
        if len(html.encode("utf-8")) > MAX_HTML:
            raise ScratchpadError(f"the page is over {MAX_HTML // 1000} kB: keep it brief, and inline small images")
        shown = check_model(model, agent)
        views = [check_view(v) for v in views or []]
        if len(views) > MAX_VIEWS:
            raise ScratchpadError(f"at most {MAX_VIEWS} views")
        if len({v["id"] for v in views}) != len(views):
            raise ScratchpadError("each view needs its own id")
        specs = self._check_proposals(proposals or [])
        ids = {p["id"] for p in specs}
        models = {"project", *(["staged"] if agent != MAIN else []), *ids}
        if "show" in shown and shown["show"] not in models:
            raise ScratchpadError(f"model {shown['show']!r} is not one of {', '.join(sorted(models))}")
        if "diff" in shown:
            self._check_diff(shown["diff"])
        for v in views:
            if v.get("model") and v["model"] not in models:
                raise ScratchpadError(f"view {v['id']}: model {v['model']!r} is not one of {', '.join(sorted(models))}")
        bad = [f"gusset:{k}/{t}" for k, t in links_in(html)
               if not ((k == "view" and t in {v["id"] for v in views}) or (k == "model" and t in models))]
        if bad:
            raise ScratchpadError(f"the page links to {', '.join(sorted(set(bad)))}, which it does not define: link "
                                  "gusset:view/<a view's id> or gusset:model/<staged, project or a proposal's id>")
        with self._lock:
            self._drop_proposals(agent)
            built = [self._build_proposal(agent, p) for p in specs]
            names = self._names(agent, built)
            for v in views:
                where = v.get("model") or shown.get("show") or "project"
                known = names.get(where, set())
                missing = [n for n in v["parts"] + [r["component"] for r in v["refs"]] if n not in known]
                if missing:
                    raise ScratchpadError(f"view {v['id']}: {', '.join(missing)} not in the {where} model "
                                          "(name parts, components or assembly instances)")
            old = self.get(agent)
            record = {"agent": agent, "title": title[:120], "html": html, "model": shown, "views": views,
                      "proposals": built, "updated": _now(), "seq": int((old or {}).get("seq", 0)) + 1}
            self._save(agent, record)
        self._emit(agent, record)
        out = {"scratchpad": agent, "title": record["title"], "model": shown, "views": [v["id"] for v in views],
               "proposals": [{k: p[k] for k in ("id", "label", "parts", "joins")} for p in built],
               "note": "The user sees a Show scratchpad card in your conversation. Tell them in one line what it "
                       "shows; it replaces your earlier scratchpad."}
        return out

    def _check_diff(self, target: str) -> None:
        if TASK_ID.match(target):
            return  # the app checks that the task has a revision to diff when it shows it
        if target not in self.service.results:
            raise ScratchpadError(f"no part {target!r} to diff")

    def _names(self, agent: str, built: list[dict[str, Any]]) -> dict[str, set[str]]:
        def of(svc) -> set[str]:
            out = set(svc.results)
            out |= set(scene_of(svc.assembly))
            return out

        names = {"project": of(self.service)}
        if agent != MAIN:
            names["staged"] = of(self.base(agent))
        for p in built:
            svc = self._services.get((agent, p["id"]))
            names[p["id"]] = of(svc) if svc is not None else set()
        return names

    # -------------------------------------------------------------- proposals
    @staticmethod
    def _check_proposals(proposals: list[Any]) -> list[dict[str, Any]]:
        if len(proposals) > MAX_PROPOSALS:
            raise ScratchpadError(f"at most {MAX_PROPOSALS} proposals")
        out = []
        for p in proposals:
            if not isinstance(p, dict):
                raise ScratchpadError("each proposal is {id, label, calls: [{tool, args}]}")
            pid = str(p.get("id") or "")
            if not _ID.match(pid) or pid in ("staged", "project"):
                raise ScratchpadError(f"proposal id {pid!r}: a short name such as A, B or rib")
            calls = p.get("calls") or []
            if not calls:
                raise ScratchpadError(f"proposal {pid}: calls lists the tool calls that make it")
            clean = []
            for k, c in enumerate(calls, 1):
                if not isinstance(c, dict) or c.get("tool") not in PROPOSAL_TOOLS:
                    raise ScratchpadError(f"proposal {pid}, call {k}: tool is one of {', '.join(sorted(PROPOSAL_TOOLS))}")
                args = c.get("args") or {}
                if not isinstance(args, dict):
                    raise ScratchpadError(f"proposal {pid}, call {k}: args is an object")
                clean.append({"tool": c["tool"], "args": args})
            out.append({"id": pid, "label": str(p.get("label") or pid)[:80], "calls": clean})
        if len({p["id"] for p in out}) != len(out):
            raise ScratchpadError("each proposal needs its own id")
        return out

    def _build_proposal(self, agent: str, spec: dict[str, Any]) -> dict[str, Any]:
        """Run a proposal's calls on a scratch copy of the agent's model and check it as a task is checked."""
        from .service import ServiceError

        base = self.base(agent)
        svc = self._sandbox(agent, spec["id"], base)
        pid = spec["id"]
        for k, call in enumerate(spec["calls"], 1):
            fn = getattr(svc, call["tool"], None)
            try:
                if fn is None:
                    raise ServiceError("not available")
                fn(**{a: v for a, v in call["args"].items() if v is not None})
            except (ServiceError, TypeError, ValueError, KeyError) as exc:
                self._drop_proposal(agent, pid)
                raise ScratchpadError(f"proposal {pid}, call {k} ({call['tool']}): {exc}") from exc
        before = project_files(base.root)
        after = project_files(svc.root)
        files = [{"path": p, "status": "added" if p not in before else "modified"}
                 for p, h in after.items() if before.get(p) != h]
        files += [{"path": p, "status": "deleted"} for p in before if p not in after]
        touched = what_changed(files)
        problems = self._requirements(svc, base, touched)
        if not files:
            problems.insert(0, "it changes nothing")
        if problems:
            self._drop_proposal(agent, pid)
            raise ScratchpadError(f"proposal {pid} does not meet Gusset's rules: " + "; ".join(problems))
        scene = scene_of(svc.assembly)
        names = {n for n, s in {**touched["parts"], **touched["components"]}.items() if s != "deleted"}
        parts = []
        for name, status in sorted({**touched["parts"], **touched["components"]}.items()):
            snap = snapshot(svc.results.get(name)) or {}
            parts.append({"name": name, "status": status,
                          **{k: snap.get(k) for k in ("tag", "process", "maker", "material", "mass_g", "dfm")
                             if snap.get(k) is not None}})
        return {**spec, "parts": parts, "joins": joins_of(svc.assembly, scene, names),
                "changed": sorted(names), "assembly": bool(touched["assembly"])}

    @staticmethod
    def _requirements(svc, base, touched: dict[str, Any]) -> list[str]:
        """What keeps a proposal from following Gusset's rules: a part it adds or changes that is not a made part
        with a process, maker and material, new errors (as a task's Approve checks), and an added part or component
        that is not joined to the assembly."""
        out: list[str] = []
        for name, status in sorted(touched["parts"].items()):
            if status == "deleted":
                continue
            prov = (svc.results.get(name) or {}).get("provenance") or {}
            if prov.get("kind") == "mock":
                out.append(f"{name} is a mock: a proposal's parts name their maker, process and material")
                continue
            missing = [k for k in ("maker", "process", "material") if not prov.get(k)]
            if missing and (svc.results.get(name) or {}).get("ok"):
                out.append(f"{name} has no {' or '.join(missing)}")
        for e in added_errors(touched, base.results, svc.results, base.assembly, svc.assembly):
            out.append(f"{e['part']}: {e['message']}")
        asm = svc.assembly or {}
        scene = scene_of(asm)
        if asm.get("ok"):
            used = {s.get("source") for s in scene.values()}
            floating = set(asm.get("floating") or [])
            for name, status in sorted({**touched["parts"], **touched["components"]}.items()):
                if status != "added":
                    continue
                if name not in used:
                    out.append(f"{name} is not in the assembly: add it (add_component or place) and join it")
                    continue
                loose = sorted(i for i, s in scene.items() if s.get("source") == name and i in floating)
                if loose:
                    out.append(f"{', '.join(loose)} is not joined: join it to the assembly (a rigid joint says how "
                               "it is held)")
        return out

    def _sandbox(self, agent: str, pid: str, base):
        """A fresh scratch copy of ``base`` (a project or a task's sandbox) for one proposal, seeded with its builds."""
        from .processes import data
        from .service import ProjectService

        root = self.staging(agent, pid)
        self._drop_proposal(agent, pid)
        root.mkdir(parents=True, exist_ok=True)
        copy_project(base.root, root)
        kernel = self.service.kernel
        svc = ProjectService(root, kernel)
        data.set_project(self.service.root)  # the UI's materials stay the project's
        svc.selection_provider = getattr(self.service, "selection_provider", None)
        svc.proposal = (agent, pid)
        self._services[(agent, pid)] = svc
        for fn in list(self.sandbox_listeners):
            fn(agent, pid, svc)
        seeded = kernel.request("seed", src=str(base.root), dst=str(root))
        with svc._lock:
            svc.results = {i["name"]: i for i in seeded["items"]}
        if seeded["items"]:
            svc.regen([])
        else:
            svc.regen()
        return svc

    def proposal_service(self, agent: str, pid: str):
        """A proposal's scratch service: built from its calls again when the app restarted since it was written."""
        with self._lock:
            svc = self._services.get((agent, pid))
            if svc is not None:
                return svc
            record = self.get(agent) or {}
            spec = next((p for p in record.get("proposals") or [] if p["id"] == pid), None)
            if spec is None:
                raise ScratchpadError(f"no proposal {pid!r} in {agent}'s scratchpad")
            self._build_proposal(agent, {k: spec[k] for k in ("id", "label", "calls")})
            return self._services[(agent, pid)]

    def _drop_proposal(self, agent: str, pid: str) -> None:
        root = self.staging(agent, pid)
        self._services.pop((agent, pid), None)
        if root.exists():
            try:
                self.service.kernel.drop_overlay(root)
            except Exception:  # noqa: BLE001 - a dead kernel forgets everything anyway
                pass
            shutil.rmtree(root, ignore_errors=True)

    def _drop_proposals(self, agent: str) -> None:
        for key in [k for k in self._services if k[0] == agent]:
            self._drop_proposal(*key)
        d = self.staging(agent)
        if d.is_dir():
            for sub in list(d.iterdir()):
                self._drop_proposal(agent, sub.name)
            shutil.rmtree(d, ignore_errors=True)

    # ---------------------------------------------------------------- release
    def release(self, agent: str) -> bool:
        """Remove ``agent``'s scratchpad (its task was applied or rejected, or the main agent's chat was reset)."""
        with self._lock:
            had = self.path(agent).is_file()
            self._drop_proposals(agent)
            try:
                self.path(agent).unlink()
            except FileNotFoundError:
                pass
        if had:
            self._emit(agent, None)
        return had

"""Play each part of a task diff, on staging or on demand from a saved review."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from PySide6.QtCore import QVariantAnimation

from . import flyin, motion

WAY_TOOLS = frozenset({"new_mock", "add_joint", "edit_joint", "fasten", "place", "fix_position", "add_constraint", "lock_mock"})


def _ref(value: Any) -> str:
    """A tool's reference in few words: "plate/face/4" stays, a selection dict gives its component."""
    if isinstance(value, dict):
        for key in ("id", "component", "instance", "name"):
            if isinstance(value.get(key), str):
                return value[key]
        return ""
    if isinstance(value, (list, tuple)):
        return ", ".join(r for r in (_ref(v) for v in value) if r)
    return str(value) if value is not None else ""


def needs_way(tool: str, args: dict[str, Any]) -> bool:
    """A call that places or moves a part, so its ``comes_from`` is required in a task (decided with Faraz on
    2026-12-10): every joint, fasten and position, a place onto a target, a constraint on a part, a mock's lock-down
    (2026-12-11); not a release, a place that floats the part beside the assembly, or a constraint between two of the
    assembly's references."""
    if tool not in WAY_TOOLS:
        return False
    if tool == "place":
        return args.get("target") not in (None, "", {})
    if tool == "fix_position":
        return not args.get("release")
    if tool == "add_constraint":
        return any(isinstance(v, dict) or (isinstance(v, str) and v and not v.startswith("ref:"))
                   for v in (args.get("a"), args.get("b")))
    return True


def _instance(ref: Any) -> str:
    return _ref(ref).split("/", 1)[0]


def way_keys(tool: str, args: dict[str, Any], out: Any) -> list[str]:
    """What a ``comes_from`` is kept under (``tasks.note_way``): the joint a call makes or changes (the viewport looks a joined part's way up by the joint that places it), else the parts it holds or constrains."""
    joint = None
    if tool == "new_mock":
        return [out["instance"]]
    if tool == "lock_mock":  # the joints that place the mock's instances, now the bought part's; else the instances
        placed = out.get("placed_by") if isinstance(out, dict) else None
        insts = out.get("instances") if isinstance(out, dict) else None
        keys = [*(placed or {}).values(), *(i for i in insts or [] if not (placed or {}).get(i))]
        return [k for k in dict.fromkeys(keys) if isinstance(k, str) and k]
    if tool in ("add_joint", "edit_joint", "place"):
        found = out.get("joint") if isinstance(out, dict) else None
        joint = found.get("name") if isinstance(found, dict) else None
        if not joint and tool != "place":  # place's name is the instance's
            joint = args.get("name")
    elif tool == "fasten":
        made = out.get("changed", []) if isinstance(out, dict) else []
        joint = args.get("name") or next((n for n in made if n.startswith("fasten_")), None)
        if not joint and isinstance(args.get("screw"), str):
            joint = f"fasten_{args['screw']}"
    if isinstance(joint, str) and joint:
        return [joint]
    names = [args.get("component")] if tool == "fix_position" else []
    if tool == "add_constraint":
        names = [_instance(args.get(k)) for k in ("a", "b")]
    return [n for n in dict.fromkeys(names) if isinstance(n, str) and n and not n.startswith("ref:")]


def _moved(trsf, move: Iterable[float]):
    """A copy of ``trsf`` moved by ``move`` (world)."""
    from OCP.gp import gp_Trsf, gp_Vec

    dx, dy, dz = move
    out = trsf.Multiplied(gp_Trsf())  # a copy
    v = trsf.TranslationPart()
    out.SetTranslationPart(gp_Vec(v.X() + dx, v.Y() + dy, v.Z() + dz))
    return out


@dataclass
class Turn:
    kind: str
    item: Any
    target: dict
    direction: list | None
    line: dict
    riders: tuple = ()
    copy: Any = None
    before: Any = None


def _identity(line):
    return line["reason"], line["name"]


def _signature(line, spec):
    # Proposal numbers, cache paths and row indices can all change without a new edit.
    return (line["kind"], line["text"], line["brep_hash"], line["notes"],
            [spec["bodies"][i].get("placement") for i in line["bodies"]])


class StageMotion:
    """One queue for automatic playback, a purpose, or an individual part."""

    def __init__(self, window):
        self.window = window
        self.queue: list[Turn] = []
        self.current: Turn | None = None
        self.selected = None
        self.manual = False
        self.copies = []
        self.animation = QVariantAnimation(window)
        self.animation.setStartValue(0.0)
        self.animation.setEndValue(1.0)
        self.animation.valueChanged.connect(self.frame)
        self.animation.finished.connect(self.finish)

    @property
    def core(self):
        return self.window.viewer.core

    @property
    def playing(self):
        return bool(self.current or self.queue)

    @property
    def hidden(self):
        return self.core.stage_hidden if self.core else set()

    def rebind(self):
        """Follow the same part when a fresh comparison renumbers the rows."""
        w = self.window
        lines = {_identity(c): c for it in w.diff_list.items for c in it["children"] if c["name"]}
        if self.selected:
            line = lines.get(_identity(self.selected))
            if line:
                self._select(line, refresh=True)
            else:
                self.stop()
        for turn in self.queue[:]:
            if updated := lines.get(_identity(turn.line)):
                turn.line = updated
            else:
                self.queue.remove(turn)
                if turn.copy is not None:
                    self.core.context.Remove(turn.copy, False)

    def stage(self, previous, old_items):
        """Only new or edited lines play. A proposal by itself never replays."""
        w = self.window
        if self.manual or w.diff["mode"] == "before" or not motion.enabled():
            return
        old = {_identity(c): _signature(c, previous["spec"]) for it in old_items for c in it["children"]
               if c["name"]} if previous else {}
        pending = [c for it in w.diff_list.items for c in it["children"]
                   if c["name"] and old.get(_identity(c)) != _signature(c, w.diff["spec"])]
        self.enqueue(pending)

    def _turns(self, line):
        from ..assembly.pose import from_list
        from .scene import SceneItem

        w = self.window
        name = line["name"]
        spec = w.diff["spec"]
        body = spec["bodies"][line["bodies"][0]] if line["bodies"] else {}
        info = line["playback"]
        direction = info.get("direction")
        live = self.core.items.get(name)
        kind = line["kind"]
        side = "before" if kind == "removed" else "after"
        target = info.get(side) or {}
        if (kind == "added" and (direction or target)) or (kind == "changed" and direction):
            kind = "join"

        def item(side):
            if not body.get(side):
                return live
            placement = body.get("before_placement") if side == "before" else None
            placement = placement or body.get("placement")
            where = from_list(placement) if placement else live.trsf() if live else None
            return SceneItem(name, body["kind"], "", self.core._ghost_shape(body[side]), placement=where,
                             source=body["part"], provenance=line["provenance"])

        if body.get("replaces") and body.get("before"):
            yield Turn("removed", item("before"), info.get("before") or {}, direction, line)
        part = item(side)
        if part is not None:
            riders = tuple(self.core.items[n] for n in info.get("riders", []) if n in self.core.items)
            before = item("before") if kind == "changed" and body.get("before") else None
            yield Turn(kind, part, target, direction, line, riders, before=before)

    def enqueue(self, lines):
        pending = [turn for line in lines for turn in self._turns(line)]
        if not pending:
            return False
        if not motion.enabled():
            self._select(pending[-1].line)
            self.window._apply_diff()
            self._focus()
            return True
        for turn in pending:
            if turn.kind == "removed":
                turn.copy = self.core.stage_body(turn.item, "removed")
        self.queue.extend(pending)
        self.queue.sort(key=lambda t: t.kind != "removed")
        self.hidden.update(i.name for t in pending if t.kind != "changed" for i in (t.item, *t.riders))
        self.core.mask_stage()
        self.start()
        return True

    def _select(self, line, *, refresh=False):
        w = self.window
        self.selected = line
        w.diff["focus"] = line["key"]
        w.diff_list.set_focus(line["key"])
        w.diff_bubble.explain(line, refresh=refresh)

    def _focus(self):
        core = self.core
        box = flyin.as_box(core.diff_focus_box)
        if box is None:
            return None
        plan = flyin.plan_on(core, self.window.assembly, core.diff_focus_about, subject=box)
        if plan and not motion.enabled():
            self.window.viewer.fly_to(plan.camera, lambda k: flyin.fade(core, plan.in_the_way, k))
        return plan

    def start(self):
        if self.current or not self.queue:
            return
        from OCP.Bnd import Bnd_Box
        from OCP.BRepBndLib import BRepBndLib
        from OCP.TopLoc import TopLoc_Location

        w = self.window
        self.current = turn = self.queue.pop(0)
        core = self.core
        w.viewer.stop_glide()
        self.took = w.viewer.took_camera
        self.start_camera = core.camera()
        self._select(turn.line)
        w._apply_diff()
        box = Bnd_Box()
        BRepBndLib.Add_s(turn.item.shape.Moved(TopLoc_Location(turn.item.trsf())), box)
        own = flyin.as_box(box)
        target = turn.target
        self.move = flyin.approach(own, target.get("axis"), core.box_of(skip=self.hidden), turn.direction)
        if turn.kind == "changed":
            # Dissolve the previous solid to reveal the actual measured regions. This
            # also plays when the camera is already on this part.
            self.fly = self._focus()
            if turn.before:
                self.copies = [(core.stage_body(turn.before, "changed"), turn.before.trsf())]
        else:
            tint = turn.line["kind"] if turn.kind == "join" else turn.kind
            self.copies = [(turn.copy or core.stage_body(turn.item, tint), turn.item.trsf())]
            self.copies.extend((core.stage_body(r, "changed"), r.trsf()) for r in turn.riders)
            origin = target.get("origin")
            aim = None
            if turn.kind == "join":
                core.show_target(target.get("ref"), origin, target.get("axis"), own, turn.item.trsf())

                def aim(camera):
                    return core.centred_on(camera, origin or flyin.centre(own), own, 0.8)

            off = flyin.shifted(own, self.move) if turn.kind != "added" else own
            self.fly = flyin.plan(core, own, self.move, around=[off], skip=self.hidden,
                                  points=flyin.sight_points(own) + flyin.sight_points(off), aim=aim)
        self.animation.setDuration({"join": 3400, "removed": 2150, "added": 1700, "changed": 1800}[turn.kind])
        self.frame(0.0)
        self.animation.start()

    def frame(self, t):
        from .viewer import blend_cameras

        if not self.current:
            return
        if self.window.viewer.took_camera != self.took:
            self.stop(keep_selection=True)
            return
        core = self.core
        kind = self.current.kind

        def ease(x):
            x = max(0.0, min(x, 1.0))
            return x * x * (3 - 2 * x)

        progress = ease((t - 0.28) / 0.58)
        zoom = ease(t / 0.3)
        if self.fly:
            blend_cameras(self.start_camera, self.fly.camera, zoom, core.view.Camera())
            flyin.fade(core, self.fly.in_the_way, zoom)
        distance = {"removed": progress, "join": 1 - progress}.get(kind, 0)
        fade = {"removed": progress, "added": 1 - progress, "changed": progress}.get(kind, 0)
        for ais, final in self.copies:
            ais.SetLocalTransformation(_moved(final, (x * distance for x in self.move)))
            if kind != "join":
                core.context.SetTransparency(ais, fade, False)
        core.view.ZFitAll()
        core.redraw()

    def finish(self):
        self._clear()
        self.start()

    def _clear(self):
        core = self.core
        for ais, _ in self.copies:
            core.context.Remove(ais, False)
        self.copies.clear()
        self.current = None
        core.clear_target(redraw=False)
        self.hidden.clear()
        self.hidden.update(i.name for t in self.queue if t.kind != "changed" for i in (t.item, *t.riders))
        if core.diff_spec:
            core.set_diff(core.diff_spec)

    def stop(self, *, keep_selection=False):
        if not keep_selection:
            self.selected = None
            self.manual = False
            self.window.diff_bubble.hide()
        if not self.playing:
            return
        self.animation.stop()
        for turn in self.queue:
            if turn.copy is not None:
                self.core.context.Remove(turn.copy, False)
        self.queue.clear()
        self._clear()

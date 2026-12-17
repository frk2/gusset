"""Stage motion for one solve at a time, independent of the review's purpose rows."""

from __future__ import annotations

import math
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


MOVED_MM = 0.1  # a part re-placed less than this (and turned less than MOVED_DEG) did not move: no turn of its own
MOVED_DEG = 0.1
# what defines a joint, not its value: a change to any of these re-arranges what it places
JOINT_KEYS = ("type", "a", "b", "offset", "offset_rotate", "flip")


def _rows(placement: list[float]) -> list[list[float]]:
    m = [float(x) for x in placement]
    return [m[0:4], m[4:8], m[8:12]]


def relative(parent: list[float], child: list[float]) -> list[float]:
    """``child``'s placement in ``parent``'s coordinates (12 floats, row major, as the assembly gives them)."""
    p, c = _rows(parent), _rows(child)
    rt = [[p[j][i] for j in range(3)] for i in range(3)]  # a rigid placement's turn: its inverse is its transpose
    out = []
    for i in range(3):
        row = [sum(rt[i][k] * c[k][j] for k in range(3)) for j in range(3)]
        row.append(sum(rt[i][k] * (c[k][3] - p[k][3]) for k in range(3)))
        out.extend(row)
    return out


def moved_from(old: list[float] | None, new: list[float] | None) -> bool:
    """Whether a placement moved: more than ``MOVED_MM`` or turned more than ``MOVED_DEG``."""
    if not old or not new or len(old) != 12 or len(new) != 12:
        return False
    a, b = _rows(old), _rows(new)
    if math.dist([r[3] for r in a], [r[3] for r in b]) > MOVED_MM:
        return True
    # the angle of the turn between them, from the trace of a's turn transposed times b's
    trace = sum(a[k][i] * b[k][i] for i in range(3) for k in range(3))
    return math.degrees(math.acos(max(-1.0, min(1.0, (trace - 1) / 2)))) > MOVED_DEG


def rearranged(before: dict[str, Any] | None, after: dict[str, Any] | None, skip: Iterable[str] = ()
               ) -> dict[str, list[str]]:
    """The parts a task's agent re-arranged from one build to the next (asked for by Faraz on 2026-12-10: "do the fly
    join animation any time the agent calls joint or constrain, not just for new parts"): each one a joint, a
    constraint or a position placed somewhere new takes a join turn, with the parts that hang on it and kept their
    place on it (they move with it). Returns each such part -> those that move with it. Not one only a joint's value
    moved (a hinge turned: its joint's motion, not a new place), not one that moved because a part it is joined to
    changed shape, not the ground, and not ``skip`` (new parts, those in play)."""
    if not before or not after or not before.get("ok") or not after.get("ok"):
        return {}
    skip = set(skip)
    old = {i["name"]: i for i in before.get("instances") or [] if i.get("placement")}
    new = {i["name"]: i for i in after.get("instances") or [] if i.get("placement")}
    old_joints = {j.get("name"): j for j in before.get("joints") or []}
    joints = {j.get("name"): j for j in after.get("joints") or []}
    moved = [n for n, i in new.items() if n in old and moved_from(old[n]["placement"], i["placement"])]
    moving = set(moved)
    leaders: list[str] = []
    rides: dict[str, str] = {}  # a part -> the moved part it hangs on and moves with
    for n in moved:
        inst = new[n]
        by = inst.get("placed_by")
        jd = joints.get(by) if by else None
        if inst.get("ground"):
            continue
        if jd is None:  # constraints, a fixed position, floating: the agent placed it somewhere new
            leaders.append(n)
            continue
        parent = jd.get("parent")
        was = old_joints.get(by)
        same = was is not None and all(was.get(k) == jd.get(k) for k in JOINT_KEYS) \
            and old[n].get("placed_by") == by
        if parent in moving and parent in old:
            kept = not moved_from(relative(old[parent]["placement"], old[n]["placement"]),
                                  relative(new[parent]["placement"], inst["placement"]))
            if same or kept:
                rides[n] = parent
                continue
        if not same:
            leaders.append(n)  # a new or changed joint placed it
    out: dict[str, list[str]] = {n: [] for n in leaders if n not in skip}
    for n in rides:
        top, seen = rides[n], {n}
        while top in rides and top not in out and top not in seen:
            seen.add(top)
            top = rides[top]
        if top in out and n not in skip:
            out[top].append(n)
    return out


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
    riders: tuple = ()
    copy: Any = None


def turns(before, old_scene, event, ways):
    """Compare successive solves, not the cumulative diff. Reused slots leave first."""
    after = event.get("assembly")
    if (before and not before.get("ok")) or (after and not after.get("ok")):
        return []
    old = {i.name: i for i in old_scene if i.instance or not before}
    new = {i.name: i for i in event["scene"] if i.instance or not after}
    added = {n for n, i in new.items() if n not in old or old[n].source != i.source}
    moved = rearranged(before, after, added)
    riders = {r for group in moved.values() for r in group}
    result = []
    for name, item in old.items():
        if name not in new or name in added:
            joint = flyin.placing_joint(before, name)
            direction = ways.get(flyin.placing_joint(after, name)) or ways.get(joint) or ways.get(name)
            result.append(Turn("removed", item, flyin.joint_side(before, joint) or {}, direction))
    for name in sorted(new, key=lambda n: n not in added):
        item = new[name]
        if name in riders:
            continue
        joint = flyin.placing_joint(after, name)
        direction = ways.get(joint) or ways.get(name)
        placed = joint and joint != flyin.placing_joint(before, name)
        if name in added or (direction and (name in moved or placed)):
            result.append(Turn("join" if direction or joint else "added", item,
                               flyin.joint_side(after, joint) or {}, direction,
                               tuple(new[r] for r in moved.get(name, []) if r in new)))
        elif item.shape is not old[name].shape or item.source in event.get("changed", []):
            result.append(Turn("changed", item, {}, None))
    # Loose parts being built or edited are displayed beside the assembly.
    # A component collected as stock only joins when the agent actually fits it.
    if after and event.get("staged") in {"new_part", "import_part_step", "edit_part", "set_part_geometry"}:
        loose = {i.name for i in old_scene if not i.instance}
        for item in event["scene"]:
            if not item.instance and item.name in event.get("changed", []):
                result.append(Turn("changed" if item.name in loose else "added", item, {}, None))
    return result


class StageMotion:
    """Temporary presentations survive a new solve or an asynchronous Diff refresh."""

    def __init__(self, window):
        self.window = window
        self.queue: list[Turn] = []
        self.current: Turn | None = None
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

    def enqueue(self, before, scene, event):
        w = self.window
        if (not motion.enabled() or not self.core or event["staged"] == "collect_group"
                or w.showing_me or (w.diff and (w.diff.get("focus") or w.diff["mode"] == "before"))):
            return
        ways = w.controller.tasks.ways(w.controller.preview_id)
        pending = turns(before, scene, event, ways)
        # Keep every departing part seated until its own exit. Only the temporary
        # copy moves, so the assembly and its pickable replacements stay solved.
        for turn in pending:
            if turn.kind == "removed":
                turn.copy = self.core.stage_body(turn.item, "removed")
        self.queue.extend(pending)
        self.queue.sort(key=lambda t: t.kind != "removed")
        self.hidden.update(i.name for t in pending for i in (t.item, *t.riders))

    def start(self):
        if self.current or not self.queue:
            return
        from OCP.Bnd import Bnd_Box
        from OCP.BRepBndLib import BRepBndLib
        from OCP.TopLoc import TopLoc_Location

        self.current = turn = self.queue.pop(0)
        core = self.core
        self.took = self.window.viewer.took_camera
        self.start_camera = core.camera()
        self.copies = [(turn.copy or core.stage_body(turn.item, "added" if turn.kind == "join" else turn.kind),
                        turn.item.trsf())]
        self.copies.extend((core.stage_body(r, "changed"), r.trsf()) for r in turn.riders)
        box = Bnd_Box()
        BRepBndLib.Add_s(turn.item.shape.Moved(TopLoc_Location(turn.item.trsf())), box)
        own = flyin.as_box(box)
        target = turn.target
        self.move = flyin.approach(own, target.get("axis"), core.box_of(skip=self.hidden), turn.direction)
        origin = target.get("origin")
        aim = None
        if turn.kind == "join":
            core.show_target(target.get("ref"), origin, target.get("axis"), own, turn.item.trsf())
            def aim(camera):
                return core.centred_on(camera, origin or flyin.centre(own), own, 0.8)
        off = flyin.shifted(own, self.move)
        self.fly = flyin.plan(core, own, self.move, around=[off], skip=self.hidden,
                              points=flyin.sight_points(own) + flyin.sight_points(off), aim=aim)
        self.animation.setDuration({"join": 3400, "removed": 1950, "added": 950, "changed": 800}[turn.kind])
        self.frame(0.0)
        self.animation.start()

    def frame(self, t):
        from .viewer import blend_cameras

        if not self.current:
            return
        if self.window.viewer.took_camera != self.took:
            self.stop()
            return
        core = self.core
        kind = self.current.kind

        def ease(x):
            x = max(0.0, min(x, 1.0))
            return x * x * (3 - 2 * x)

        progress = ease((t - 0.24) / 0.49)
        zoom = ease(min(t / 0.22, (1 - t) / 0.22)) if kind in ("join", "removed") else 0
        if zoom:
            blend_cameras(self.start_camera, self.fly.camera, zoom, core.view.Camera())
            flyin.fade(core, self.fly.in_the_way, zoom)
        distance = {"removed": progress, "join": 1 - progress}.get(kind, 0)
        fade = {"removed": progress, "added": 1 - progress, "changed": 0.6 * ease(t)}.get(kind, 0)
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
        if self.current and self.window.viewer.took_camera == self.took:
            core.view.Camera().Copy(self.start_camera)
        self.current = None
        core.clear_target(redraw=False)
        core.clear_see_through(redraw=False)
        self.hidden.clear()
        self.hidden.update(i.name for t in self.queue for i in (t.item, *t.riders))
        if core.diff_spec:
            core.set_diff(core.diff_spec)
        else:
            self.window._display()

    def stop(self):
        if not self.playing:
            return
        self.animation.stop()
        for turn in self.queue:
            if turn.copy is not None:
                self.core.context.Remove(turn.copy, False)
        self.queue.clear()
        self._clear()

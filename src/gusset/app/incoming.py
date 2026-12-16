"""The guided assembly: a task agent's parts join by shared intent (asked for by Faraz on 2026-12-09;
decided the same day, Scratchpad mockup "Guided assembly — mockup", answers A, A, A). It replaces the Incoming row
of pull request 163.

Each shared purpose takes one turn. The guide holds the group's members until their mates are ready, then
frames and moves them together. A lone part hovers beside the assembly in a bubble with its plain-English name and what it does (a tool's ``title`` and ``use``, kept with
the task; without them its name or description, never a bare part number). When a joint, a constraint or a position
places it, the camera flies in to the joint's target (a face lit, a ring where its frame lands), the part flies from
where it hovered to just off its place, slides slowly into it and pulses, and the view zooms out to the whole assembly
before the next part's turn. A mock locked down to a bought part (asked for by Faraz on 2026-12-10, "replace the
McMaster part") is such a join: the bought part flies into the mock's place. While a part joins (asked for by Faraz on
2026-12-10), the camera looks at the face it joins isometrically, from the side it comes from (``iso_view``), centred
on the joint and as close as leaves at least ``JOIN_SEEN`` of the part in view once it is in (asked for on 2026-12-11),
and the parts in its way, there or just off its place, turn see-through until it is in. The way it comes in is the agent's to
say (a joint tool's ``comes_from``, kept with the task: asked for by Faraz on 2026-12-10, "ask the agent to understand
the part and give you this direction instead of codifying it"); without one, along the joint's axis from the side away
from the assembly. A part the agent re-arranges (a new or changed joint, a constraint or a position puts it somewhere
new) takes the same turn from where it was, with what hangs on it (``rearranged``). The bubble names the part with its
sizes and says who makes or sells it (``details_of``, ``made_by``), still in the view's lower left, as tall as the
busy gears. A part the agent
adds while another plays waits for its turn, not shown. Every rebuild pulses what it changed, and a line in the viewport's top-left corner
says what the agent did.

All of it is drawn only: nothing here changes a file. The pure parts (which parts wait, the timeline, the approach,
the bubble's words, the ticker's words) need no OCCT; ``GuideOverlay`` draws the bubble and the ticker.
"""

from __future__ import annotations

import math
import re
import time
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from . import flyin
from .flyin import GAP, Box, _unit, approach, centre, shifted, size_of, union

# the tools that add a part: they take its ``title`` and ``use`` (the controller keeps them with the task)
# (and a bought component's STEP: it hovers beside the assembly until a joint or a mock's lock-down places it)
USE_TOOLS = frozenset({"new_part", "add_component", "place", "new_mock", "import_part_step", "vendor_fetch_cad",
                       "import_step"})
# the tools that place or move a part: they take ``comes_from``, the way it comes in as it joins (app/flyin.py
# ``parse_way``; the agent's to say, from what the part is: asked for by Faraz on 2026-12-10)
# (and a mock's lock-down: the bought part flies into the mock's place, asked for by Faraz on 2026-12-11)
WAY_TOOLS = frozenset({"new_mock", "add_joint", "edit_joint", "fasten", "place", "fix_position", "add_constraint", "lock_mock"})
WHY_AGENT = "the agent's way in"
WHY_MOVED = "from where it was"
WHY_AXIS = "along the joint's axis, from the side away from the assembly"
ARRIVE_MS = 1200  # a new part dropping in beside the assembly, the camera taking it in
# a part joining: the camera zooms in where it goes, it hovers just off its place, slides in, lands, the view zooms out
JOIN_SEEN = 0.8  # the least share of a joined part in view once it is in, centred on its joint (asked by Faraz on
# 2026-12-11: at least half, then 0.8)
JOIN_PHASES = (("zoom", 1400), ("hold", 800), ("join", 2400), ("landed", 800), ("out", 1400))
STILL_MS = 3000  # reduced motion: how long a joined part's bubble stays
PULSE_MS = 700  # a changed part's accent outline
FRAME_MS = 33  # a hovering part's bob: one frame
BOB_MS = 1800  # its period
BOB_FOR_MS = 15000  # it bobs this long, then rests
TICKER_MS = 6000  # how long a ticker line stays
TICKER_LINES = 3
# the bubble: a strip in the view's lower left as tall as the busy gears in its lower right, and level with them
# (asked for by Faraz on 2026-12-11: "move the bubble to the bottom left - reduce its height to match the gears so the
# viewport is not cut off"); one width through a turn, so it never changes size; its lines cut short with "…"
BUBBLE_W_PX = 440  # logical pixels
BUBBLE_LEFT_PX = 14  # in from the view's left edge
BUBBLE_CLEAR_PX = 340  # kept free at the right for the gears and their caption (a narrow view's bubble is narrower)


# ------------------------------------------------------------------------------------------------ the agent's words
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


def named_in(args: dict[str, Any], out: Any) -> list[str]:
    """The part, component and instance names a call added (its arguments' and its result's), for ``note_use``."""
    names: list[str] = []
    for key in ("name", "source", "component", "instance"):
        if isinstance(args.get(key), str):
            names.append(args[key])
    if isinstance(out, dict):
        for key in ("placed", "instance", "mock", "part", "name", "component"):
            if isinstance(out.get(key), str):
                names.append(out[key])
        if isinstance(out.get("changed"), list):
            names += [n for n in out["changed"] if isinstance(n, str)]
        if isinstance(out.get("parts"), list):
            names += [p["name"] for p in out["parts"] if isinstance(p, dict) and isinstance(p.get("name"), str)]
    return list(dict.fromkeys(n for n in names if n and "/" not in n))


def change_words(tool: str, args: dict[str, Any], out: Any = None) -> str:
    """What a task agent's change did, in a few words (the viewport's ticker): "added part plate",
    "joint motor_mount: stepper/frame/pilot → plate/face/4"."""
    a = args or {}
    o = out if isinstance(out, dict) else {}
    name = str(a.get("name") or "")
    if tool == "new_part":
        return f"added part {name}"
    if tool == "edit_part":
        return f"edited {name}"
    if tool == "add_component":
        made = [n for n in o.get("changed") or [] if isinstance(n, str)] or [str(a.get("source") or "")]
        return f"added {', '.join(made)}"
    if tool == "place":
        placed = str(o.get("placed") or name or a.get("component") or "")
        target = _ref(a.get("target"))
        return f"dropped in {placed}" + (f" on {target}" if target else "")
    if tool == "new_mock":
        return f"added mock {o.get('mock') or name}"
    if tool in ("import_part_step", "import_step_parts", "import_step", "vendor_fetch_cad"):
        return f"imported {o.get('part') or o.get('component') or name or 'a STEP'}"
    if tool == "add_joint":
        moves = f"{_ref(a.get('b'))} → {_ref(a.get('a'))}"  # side b moves onto side a
        return f"{a.get('type') or 'joint'} joint {name}: {moves}" if name else f"{a.get('type') or ''} joint {moves}".strip()
    if tool == "edit_joint":
        return f"changed joint {name}"
    if tool == "set_joint_value":
        return f"moved joint {name}"
    if tool == "fasten":
        return f"fastened {a.get('screw') or ''} in {_ref(a.get('hole'))}".strip()
    if tool == "add_constraint":
        return f"constraint {a.get('kind') or ''} {name}".replace("  ", " ").strip()
    if tool == "add_dimension":
        return f"dimension {name}"
    if tool == "set_dimension":
        return f"set dimension {name}"
    if tool == "fix_position":
        comp = a.get("component") or ""
        return f"released {comp}" if a.get("release") else f"fixed {comp} in place"
    if tool == "remove":
        return f"removed {name}"
    if tool == "set_material":
        return f"{a.get('part') or ''}: material {a.get('material') or ''}"
    if tool == "set_maker":
        return f"{a.get('part') or ''}: maker {a.get('maker') or ''}"
    target = next((str(a[k]) for k in ("part", "name", "component", "joint", "instance") if isinstance(a.get(k), str)),
                  "")
    return f"{tool.replace('_', ' ')} {target}".strip()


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


def join_group(tool: str, args: dict, intent: Any, together: Any, assembly: dict | None, groups: list[dict]
               ) -> dict | None:
    """Check the agent's plan before changing the assembly. The agent decides which jobs match. We can
    check the names, the shared wording and the connections, including a stack fitted from the host out."""
    intent = " ".join(intent.split()) if isinstance(intent, str) else ""
    if not intent:
        raise ValueError(f"{tool} needs `intent`: the shared purpose of every part in this step. Give `together` "
                         "with all moving instance names for the same job on one host or on each other.")
    if together is not None and (not isinstance(together, list) or len(together) < 2
                                 or any(not isinstance(n, str) or not re.fullmatch(r"[a-z][a-z0-9_]*", n)
                                        for n in together) or len(set(together)) != len(together)):
        raise ValueError("`together` needs at least two distinct instance names. Omit it for one part.")
    members = set(together or [])
    asm = assembly or {}
    if any(i.get("ground") and i["name"] in members for i in asm.get("instances", [])):
        raise ValueError("Leave the stationary host out of `together`.")
    # The mover and host for the common placing tools. Either side of a joint can be the moving one.
    locked = []
    a, b = _instance(args.get("a")), _instance(args.get("b"))
    if tool == "edit_joint":
        joint = next((j for j in asm.get("joints", []) if j["name"] == args.get("name")), {})
        a, b = a or _instance(joint.get("a")), b or _instance(joint.get("b"))
    if tool == "place":
        a, b = _instance(args.get("target")), args.get("name")
    elif tool == "fasten":
        a, b = _instance(args.get("hole")), args.get("screw")
    elif tool == "new_mock":
        attach = (args.get("attach") or [{}])[0]
        a, b = _instance(attach.get("to") if isinstance(attach, dict) else None), args.get("instance") or args.get("name")
    elif tool == "fix_position":
        b = args.get("component")
    elif tool == "lock_mock":
        locked = [n for n, src in sources_of(asm).items() if src == args.get("part")]
        if members and not members.issuperset(locked):
            raise ValueError("`together` must include the mock's instances")
        b = next(iter(locked), None)
        if len(locked) > 1 and not members:
            raise ValueError("Include every moving mock instance in `together`.")
    if tool in ("add_joint", "edit_joint", "add_constraint"):
        fixed = {i["name"] for i in asm.get("instances", []) if i.get("ground") or i.get("fixed")}
        floating = set(asm.get("floating") or [])
        if (b in fixed or (a in members and b not in members) or b.startswith("ref:")
                or (a in floating and b not in floating)):
            a, b = b, a
    if members and tool == "fasten" and b not in sources_of(asm):
        raise ValueError("For grouped fasteners add named instances with add_component first, or use place(target=...).")
    if members and tool == "place" and b not in members:
        raise ValueError("Give place an explicit instance name from `together`.")
    if members and needs_way(tool, args) and b not in members:
        raise ValueError(f"Include the moving instance {b or '(give it a name)'} in `together`.")
    if tool == "add_component" and members:
        base = args.get("name") or args.get("source")
        count = int(args.get("count", 1))
        if count > 100:
            raise ValueError("count must be 1..100")
        added = {f"{base}_{i + 1}" for i in range(count)} if count > 1 else {base}
        if not added <= members:
            raise ValueError("Include every added instance in `together`.")
    plan = {"intent": intent, "parts": together or ([b] if b else [])}
    for old in groups:
        prior = set(old["parts"])
        same = old["intent"].casefold() == intent.casefold()
        if "replacements" in old and prior.intersection(plan["parts"]):
            raise ValueError("Use place_group to fit all collected instances and edit their joints together.")
        if old.get("fitted") and tool == "edit_joint" and b in prior:
            # A later adjustment to one seat must not split a replacement across its different hosts.
            if members and members != prior:
                raise ValueError(f"Keep the whole fitted group {old['parts']} or omit together for an adjustment.")
            return dict(old, mates={**old["mates"], b: a})
        if prior == set(plan["parts"]) and same:
            plan = old
            break
        if prior.intersection(plan["parts"]) and (len(prior) > 1 or members):
            # An edit can revise the plan (also how to correct a bad list). A new mate must match it.
            if tool == "edit_joint":
                if same:
                    plan["mates"] = {n: h for n, h in old.get("mates", {}).items() if n in members}
                continue
            raise ValueError(f"Repeat the group's `intent` {old['intent']!r} and `together` {old['parts']}.")
        if same and a and (a in prior or a in old.get("mates", {}).values()):
            raise ValueError("Group all parts with that intent on the same host or each other in one `together` list.")
    if needs_way(tool, args):
        movers = locked or ([b] if b else [])
        mates = {**plan.get("mates", {}), **dict.fromkeys(movers, a)}
        outside = set(mates.values()) - members - {""}
        if members and len(outside) > 1:
            raise ValueError("Parts in `together` must join the same host or each other.")
        plan = dict(plan, mates=mates)
    return plan


def group_contents(parts: list[str], assembly: dict, uses: dict) -> str:
    """Count copies by source, keeping different sizes separate and each size beside its part."""
    instances = {i["name"]: i for i in assembly.get("instances", [])}
    counts = Counter()
    titles = {}
    for name in parts:
        item = instances.get(name) or {}
        source = item.get("source") or name
        counts[source] += 1
        if source not in titles:
            title = words_of(name, source, uses, item.get("provenance"))["title"]
            titles[source] = title + " mm" if re.search(r" · M[\d.]+ × [\d.]+$", title) else title
    return "   •   ".join((f"{n} × " if n > 1 else "") + titles[s] for s, n in counts.items())


def way_keys(tool: str, args: dict[str, Any], out: Any) -> list[str]:
    """What a ``comes_from`` is kept under (``tasks.note_way``): the joint a call makes or changes (the guided
    assembly looks a joined part's way up by the joint that places it), else the parts it holds or constrains."""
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


# ------------------------------------------------------------------------------------------------ what waits
def sources_of(assembly: dict[str, Any] | None) -> dict[str, str]:
    """An assembly's instances: name -> the part or component it is an instance of."""
    return {i["name"]: i.get("source") or i["name"] for i in ((assembly or {}).get("instances") or [])}


def is_new(inst: dict[str, Any], before: dict[str, str]) -> bool:
    """An instance the task added: one the project does not have, or one whose part or component it replaced (a mock
    locked down to a bought part, a part removed and added again under the same name)."""
    return before.get(inst["name"]) != (inst.get("source") or inst["name"])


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


def incoming_names(assembly: dict[str, Any] | None, results: Iterable[dict[str, Any]],
                   project_assembly: dict[str, Any] | None, project_results: Iterable[str],
                   order: list[str] | None = None) -> list[str]:
    """What waits in the row: the task's new instances that nothing holds (floating, not grounded, not fixed, no
    dimension or constraint holding them, and nothing of theirs joined to them) and its new parts and components that no
    instance uses. ``order`` keeps the order they first came in; newcomers go at its end."""
    if not assembly or not assembly.get("ok"):
        return []
    before = sources_of(project_assembly)
    old_items = set(project_results)
    instances = assembly.get("instances") or []
    hangs_on = {(i.get("hold") or {}).get("on") for i in instances}
    waiting = []
    for inst in instances:
        if not is_new(inst, before) or not inst.get("placement") or inst.get("ground") or inst.get("fixed"):
            continue
        if not inst.get("floating") or inst.get("placed_by") != "floating":
            continue
        if (inst.get("hold") or {"kind": "floating"}).get("kind") != "floating" or inst["name"] in hangs_on:
            continue
        waiting.append(inst["name"])
    used = {i["source"] for i in instances}
    for r in results:
        if r.get("ok") and r.get("brep") and r["name"] not in used and r["name"] not in old_items:
            waiting.append(r["name"])
    kept = [n for n in (order or []) if n in waiting]
    return kept + [n for n in waiting if n not in kept]


def humanize(name: str) -> str:
    """A name in words, for a part without a title: "lead_screw_bearing" -> "Lead screw bearing"."""
    words = " ".join(re.sub(r"[_\-/]+", " ", name or "").split())
    return words[:1].upper() + words[1:]


def described(description: str) -> tuple[str, str]:
    """A part's description as a title and the rest: "Steel Oversized Washer, for 1/2" Screw Size, 1.000" OD" ->
    ("Steel Oversized Washer", "for 1/2" Screw Size, 1.000" OD"). The title is its first clause, at most 60 letters."""
    text = " ".join(str(description or "").split())
    if not text:
        return "", ""
    head, _sep, rest = text.partition(", ")
    if len(head) > 60:  # a long first clause: cut at a word
        cut = head[:60].rsplit(" ", 1)[0]
        head, rest = cut, (head[len(cut):].strip() + (", " + rest if rest else "")).strip()
    return head[:1].upper() + head[1:], rest


def _vendor_name(vendor: str) -> str:
    """A vendor's own name ("McMaster-Carr"), its id when no addon has it."""
    try:
        from ..vendors import registry

        found = registry.get(vendor)
    except Exception:  # noqa: BLE001 - an addon that fails to load: its id will do
        found = None
    return getattr(found, "name", None) or vendor


def _n(v: Any) -> str:
    """A number as the bubble writes it: 1.6, 30, 3.175."""
    try:
        return f"{float(v):g}"
    except (TypeError, ValueError):
        return str(v)


def details_of(provenance: dict[str, Any] | None) -> str:
    """A part's sizes in short, for its name in the bubble (asked for by Faraz on 2026-12-10: "numerical part details
    too (m6, length, bore, etc) as part of its name"): a catalog part's own label ("M12 × 30", "12 mm × 400"; a
    bearing's bore × OD × width too), a STEP's thread and length or its box, a made part's stock ("1.6 mm sheet",
    "Ø25.4 × 3.175 tube", "Ø12 bar", "85 × 65 × 10 block"); empty when none is known."""
    prov = provenance or {}
    lib = prov.get("library") or {}
    spec = prov.get("spec") or {}
    text = ""
    if lib:
        try:
            from ..catalog.index import entry_for_library

            entry = entry_for_library(lib)
            if entry is not None:
                params = lib.get("params") or {}
                chosen = {k: v for k, v in params.items() if k in entry.variable}
                chosen.update({k: v for k, v in (lib.get("options") or {}).items() if k in entry.variable})
                text = entry.title(chosen)
                vals = entry.values(chosen)
                if entry.category == "bearing" and all(vals.get(k) is not None for k in ("bore", "od", "width")):
                    text = f"{text}, {_n(vals['bore'])} × {_n(vals['od'])} × {_n(vals['width'])}"
        except Exception:  # noqa: BLE001 - a catalog that does not know it: its own numbers below
            text = ""
    thread = str(spec.get("thread") or "")
    if not text and re.fullmatch(r"M\d+(\.\d+)?", thread) and spec.get("length"):
        text = f"{thread} × {_n(spec['length'])}"
    elif not text and isinstance(spec.get("bbox"), list) and len(spec["bbox"]) == 3:
        text = " × ".join(_n(v) for v in spec["bbox"])
    elif not text and prov.get("kind") == "made":
        process = prov.get("process")
        if process == "sheet_metal" and prov.get("thickness"):
            text = f"{_n(prov['thickness'])} mm sheet"
        elif process == "tube" and prov.get("size"):
            shape = "Ø" if prov.get("profile", "round") == "round" else "□"
            text = f"{shape}{_n(prov['size'])} × {_n(prov.get('wall'))} tube" if prov.get("wall") else \
                f"{shape}{_n(prov['size'])} tube"
        elif process == "turned" and prov.get("bar_diameter"):
            text = f"Ø{_n(prov['bar_diameter'])} bar"
        elif process == "machined" and isinstance(prov.get("stock"), list) and len(prov["stock"]) == 3:
            text = " × ".join(_n(v) for v in prov["stock"]) + " block"
    if not text and prov.get("kind") == "bought":  # a vendor's own words: "M6 x 1 mm Thread, 20 mm Long"
        words = " ".join(str(prov.get("description") or "").split())
        found = re.search(r"\bM(\d+(?:\.\d+)?)\b", words)
        long = re.search(r"(\d+(?:\.\d+)?) mm Long", words)
        text = " × ".join(x for x in (f"M{found.group(1)}" if found else "", long.group(1) if long else "") if x)
    return text.replace(" x ", " × ").strip()


def made_by(provenance: dict[str, Any] | None) -> str:
    """Who makes or sells a part, for its bubble (asked for by Faraz on 2026-12-10: "and the vendor or maker of the
    part"): a made part's maker and material ("OSH Cut · 6063-T52"), a bought part's vendor and part number
    ("McMaster-Carr 91251A540"; a catalog part: who it is ordered from), a STEP of the user's own, a mock's "Mock: not
    decided"; empty when none is known."""
    prov = provenance or {}
    kind = prov.get("kind")
    if kind == "mock":
        return "Mock: source not decided"
    if kind in ("made", "modified"):
        maker = prov.get("maker_name") or prov.get("maker") or ""
        return " · ".join(x for x in (str(maker), str(prov.get("material") or "")) if x)
    if kind == "bought":
        vendor = str(prov.get("vendor") or "")
        if vendor == "library":
            order = ((prov.get("library") or {}).get("order_as") or {}).get("vendor")
            return f"Catalog part · from {_vendor_name(order)}" if order else "Catalog part"
        if vendor == "own":
            return "Your own STEP"
        return f"{_vendor_name(vendor)} {prov.get('part_number') or ''}".strip()
    return ""


def numbered(name: str) -> bool:
    """A name made of a part number ("washer_91201a033", "mcm_6659k712_bushing"): no name to show a person."""
    low = (name or "").lower()  # McMaster's 91201A033, 6659K712; a long catalog number
    return bool(re.search(r"\d{3,}[a-z]{1,2}\d{2,}", low) or re.search(r"\d{7,}", low))


def words_of(name: str, source: str, uses: dict[str, dict[str, str]],
             provenance: dict[str, Any] | None = None) -> dict[str, str]:
    """A part's title and use, from what the agent said of its instance or its source. Without them: its source's or
    its instance's name in words, but never a part number ("washer_91201a033"): then its description's first clause
    (a McMaster part's own title, "Steel Oversized Washer"). The use without one: its description, else its vendor
    and part number."""
    said = uses.get(name) or uses.get(source) or {}
    title, use = said.get("title") or "", said.get("use") or ""
    prov = provenance or {}
    head, rest = described(prov.get("description") or "")
    if not title:
        named = next((n for n in (source, name) if n and not numbered(n)), "")
        if named:
            title = humanize(named)
            use = use or " ".join(str(prov.get("description") or "").split())
        elif head:
            title, use = head, use or rest
        else:
            title = humanize(source or name)
    source_line = made_by(prov)
    if not use and prov.get("kind") == "bought" and prov.get("part_number"):
        use = f"{_vendor_name(prov.get('vendor') or '')} {prov['part_number']}".strip()
    if use == source_line:
        source_line = ""  # said already
    plain, sizes = title, details_of(prov)
    numbers = set(re.findall(r"\d+(?:\.\d+)?", sizes))
    if numbers and not numbers <= set(re.findall(r"\d+(?:\.\d+)?", title)):  # not in its name already ("Axle 12x400")
        title = f"{title} · {sizes}"
    return {"title": title, "use": use, "by": source_line, "name": plain}


def target_words(title: str, ref: dict[str, Any] | None) -> str:
    """The joint's target in words: the other part's title, and its frame, datum or reference by name ("Swing arm
    bracket: swingarm pivot axis"); a face or an edge says only the part."""
    ref = ref or {}
    entity = ""
    if ref.get("kind") in ("frame", "reference") and "·" in str(ref.get("label") or ""):
        entity = humanize(str(ref["label"]).split("·", 1)[1]).lower()
    return f"{title}: {entity}" if title and entity else title


def join_words(to: str, replaces: str = "", moves: bool = False) -> tuple[str, str]:
    """The bubble's last line while a part joins, and once it is in: where it goes, or what it takes the place of;
    ``moves``: a part already in the assembly that the agent re-arranged."""
    if replaces:
        return f"→ in place of {replaces}", f"✓ Replaced {replaces}"
    if moves:
        return (f"→ moves onto {to}", f"✓ Moved onto {to}") if to else ("→ moves to its new place", "✓ Moved")
    return (f"→ onto {to}", f"✓ Joined to {to}") if to else ("→ into place", "✓ In place")


# ------------------------------------------------------------------------------------------------ the timeline
def phase_at(ms: float, phases: tuple[tuple[str, int], ...]) -> tuple[str, float]:
    """Which phase ``ms`` into a part's turn falls in, and how far through it (0-1)."""
    for name, length in phases:
        if ms < length:
            return name, (ms / length if length else 1.0)
        ms -= length
    return phases[-1][0], 1.0


def total_ms(phases: tuple[tuple[str, int], ...]) -> int:
    return sum(length for _name, length in phases)


def smooth(t: float) -> float:
    """Slow in, slow out (smootherstep): no jerk at either end."""
    t = min(max(t, 0.0), 1.0)
    return t * t * t * (t * (6 * t - 15) + 10)


def ease_out(t: float) -> float:
    t = min(max(t, 0.0), 1.0)
    return 1 - (1 - t) ** 3


def bob(ms: float, size: float) -> float:
    """How high a hovering part is above its spot, ``ms`` after it started hovering (mm)."""
    return min(max(0.04 * size, 0.5), 4.0) * math.sin(2 * math.pi * ms / BOB_MS)


# ------------------------------------------------------------------------------------------------ where it hovers
def hover_move(rest: Box | None, part: Box, right: tuple[float, float, float]) -> tuple[float, float, float]:
    """Where a new part hovers while it waits for its joint: beside the assembly (``rest``), to the screen's right
    (``right``), a little above its middle. Returns the move of the part from where its box ``part`` is."""
    pc = centre(part)
    if rest is None:
        return (-pc[0], -pc[1], -pc[2] + (part[1][2] - part[0][2]))
    rc = centre(rest)
    r = _unit(right) or (1.0, 0.0, 0.0)

    def reach(box: Box) -> float:
        return sum(abs(box[1][i] - box[0][i]) * abs(r[i]) for i in range(3)) / 2

    gap = max(GAP, 0.25 * max(size_of(rest), size_of(part)))
    along = reach(rest) + gap + reach(part)
    lift = 0.15 * (rest[1][2] - rest[0][2])
    target = tuple(rc[i] + r[i] * along for i in range(3))
    return (target[0] - pc[0], target[1] - pc[1], target[2] + lift - pc[2])


# ------------------------------------------------------------------------------------------------ drawing
def elided(text: str, size: int, available: float) -> str:
    """``text`` as much of it as fits ``available`` pixels at ``size``, cut short with "…"; "" when not even that."""
    from .diff_callouts import _width

    if _width(text, size) <= available:
        return text
    words = text
    while words and _width(words.rstrip(" ·,") + "…", size) > available:
        words = words[:-1]
    return words.rstrip(" ·,") + "…" if words.strip(" ·,") else ""


def _run(runs: list, text: str, x: float, right: float, y: float, size: int, ink: str, bold: bool) -> float:
    """One run of a bubble's line from ``x``, cut short to end before ``right``; where it ends."""
    from .diff_callouts import _width

    wider = 1.07 if bold else 1.0  # measured in the regular face: the bold one runs about this much wider
    s = elided(text, size, (right - x) / wider) if text else ""
    if not s:
        return x
    runs.append((s, x, y, size, ink, bold))
    return x + _width(s, size) * wider


class GuideOverlay:
    """The part's bubble (its step, title with sizes, use, maker and where it goes) in the view's lower left, as tall
    as the busy gears, still while the part moves (decided with Faraz on 2026-12-10: a bubble that follows the part
    bounces around; 2026-12-11: at the lower left, the gears' height, so it hides little of the view), and the
    ticker (the agent's last changes in the top-left corner): one non-pickable 2D structure in OCCT's TopOSD layer, so
    screenshots and the agent's renders of the live view show them too."""

    def __init__(self, manager):
        self.manager = manager
        self.structure = None
        self.bubble: dict[str, Any] | None = None  # {"step", "title", "use", "by", "to", "done", "corners"}
        self.ticker: list[str] = []  # newest last
        self._drawn: Any = None
        self.box: dict[str, Any] | None = None  # the bubble as last drawn (``layout``), None when it is not

    def set_bubble(self, bubble: dict[str, Any] | None) -> None:
        self.bubble = dict(bubble) if bubble is not None else None

    def set_ticker(self, lines: list[str]) -> None:
        self.ticker = list(lines)

    @property
    def active(self) -> bool:
        return bool(self.bubble or self.ticker)

    def clear(self) -> None:
        self.bubble, self.ticker, self.box = None, [], None
        self._drawn = None
        if self.structure is not None:
            self.structure.Clear()
            self.structure.Erase()

    def _structure(self):
        from OCP.Aspect import Aspect_TOTP_LEFT_UPPER
        from OCP.Graphic3d import (
            Graphic3d_DisplayPriority_Topmost,
            Graphic3d_Structure,
            Graphic3d_TMF_2d,
            Graphic3d_TransformPers,
            Graphic3d_ZLayerId_TopOSD,
        )

        if self.structure is None:
            self.structure = Graphic3d_Structure(self.manager)
            self.structure.SetMutable(True)
            self.structure.SetZLayer(Graphic3d_ZLayerId_TopOSD)
            # over the dimensions' and datums' labels, which share the layer: the still bubble may sit on one
            self.structure.SetDisplayPriority(Graphic3d_DisplayPriority_Topmost)
            self.structure.SetTransformPersistence(Graphic3d_TransformPers(Graphic3d_TMF_2d, Aspect_TOTP_LEFT_UPPER))
        return self.structure

    def layout(self, camera, width: int, height: int, scale: float) -> dict[str, Any] | None:
        """The bubble on screen: its box in the view's lower left, as tall as the busy gears and level with them, and
        its two lines (``runs``: text, x, y, size, ink, bold); None when no part is drawn for it. Line one: the step,
        the title with its sizes and who makes or sells it; line two: where it goes, then what it does. ``camera`` is
        not needed: the bubble does not follow the part."""
        from .busy_gear import band
        from .diff_callouts import wrap_caption

        b = self.bubble
        if not b or not b.get("corners"):
            return None
        low, high = band()
        h = (high - low) * scale
        w = min(BUBBLE_W_PX * scale, max(width - (BUBBLE_LEFT_PX + BUBBLE_CLEAR_PX) * scale, 160 * scale))
        x, y = BUBBLE_LEFT_PX * scale, height - high * scale
        big, small = max(11, round(13 * scale)), max(10, round(11.5 * scale))
        gap = 3 * scale
        top = y + (h - big - small - gap) / 2
        row1, row2 = top + big / 2, top + big + gap + small / 2
        pad = 9 * scale
        chip = big / 2 + 2 * scale  # the step's dot, beside the title
        runs: list[tuple[str, float, float, int, str, bool]] = []
        left, right = x + pad + 2 * chip + 6 * scale, x + w - pad
        if b.get("group"):
            from .diff_callouts import _width

            # Measure the status too. The full purpose and the counted parts always wrap, never elide.
            indent = max(_width(word, small) for word in ("Joining", "Joined")) * 1.1 + 8 * scale
            # Keep the lower edge fixed. Extra rows grow up only when the whole list will not fit.
            titles = wrap_caption(b["title"], big, (right - left) / 1.15)
            lines = wrap_caption(b["use"], small, (right - left - indent) / 1.04)
            extra = (len(titles) - 1) * (big + gap) + (len(lines) - 1) * (small + gap)
            y, h, row1 = y - extra, h + extra, row1 - extra
            for i, line in enumerate(titles):
                runs.append((line, left, row1 + i * (big + gap), big, "text", True))
            row2 -= (len(lines) - 1) * (small + gap)
            _run(runs, b["to"], left, right, row2, small, "accent", True)
            for i, line in enumerate(lines):
                runs.append((line, left + indent, row2 + i * (small + gap), small, "text", False))
        else:
            at = _run(runs, b["title"], left, right, row1, big, "text", True)
            if b.get("by"):  # who makes or sells it
                _run(runs, f"·  {b['by']}", at + 6 * scale, right, row1, small, "mute", False)
            at = _run(runs, b.get("to") or "", left, right, row2, small, "accent", True)
            if b.get("use"):
                _run(runs, f"·  {b['use']}", at + 6 * scale, right, row2, small, "mute", False)
        return {"x": x, "y": y, "w": w, "h": h, "runs": runs, "chip": (x + pad + chip, row1, chip),
                "by": b.get("by") or "", "to": b.get("to") or ""}

    def update(self, camera, width: int, height: int, scale: float, hide_bubble: bool = False) -> None:
        box = None if hide_bubble else self.layout(camera, width, height, scale)
        self.box = box
        key = (box and (round(box["x"]), round(box["y"]), round(box["w"]), round(box["h"]), self.bubble.get("title"),
                        self.bubble.get("use"), box["by"], box["to"], self.bubble.get("step"), self.bubble.get("done")),
               tuple(self.ticker), width, height, scale)
        if key == self._drawn:
            return
        self._drawn = key
        self._draw(box, scale)

    def _draw(self, box: dict[str, Any] | None, scale: float) -> None:
        from OCP.Font import Font_FA_Bold, Font_FA_Regular
        from OCP.gp import gp_Pnt
        from OCP.Graphic3d import (
            Graphic3d_AspectText3d,
            Graphic3d_HTA_CENTER,
            Graphic3d_HTA_LEFT,
            Graphic3d_Text,
            Graphic3d_VTA_CENTER,
        )
        from PySide6.QtCore import QPointF, QRectF

        from .diff_callouts import FONT, _box, _circle, _fill, _ink, _width
        from .theme import CURRENT

        structure = self._structure()
        structure.Clear()
        if not (box or self.ticker):
            structure.Erase()
            return
        texts: dict[tuple[str, bool, bool], list[tuple[str, float, float, int]]] = {}

        def text(s: str, x: float, y: float, size: int, ink: str, bold: bool = False, middle: bool = False) -> None:
            texts.setdefault((ink, bold, middle), []).append((s, x, y, size))

        tick_size = max(11, round(12.5 * scale))
        line_h = tick_size + 10 * scale
        ticks = []
        for i, line in enumerate(self.ticker[-TICKER_LINES:]):
            y = 12 * scale + i * (line_h + 4 * scale)
            ticks.append((QRectF(12 * scale, y, _width(line, tick_size) + 30 * scale, line_h), line))
        rect = QRectF(box["x"], box["y"], box["w"], box["h"]) if box else None
        accent = CURRENT.ok if box and self.bubble.get("done") else CURRENT.accent
        # no leader to the part (asked for by Faraz on 2026-12-10: "the arrow ... overlaps with the part - lose the
        # arrow"); the card stays in the view's lower left
        border = _fill(structure, accent if rect is not None else CURRENT.border)
        if rect is not None:
            _box(border, rect, 7 * scale)
        edge = _fill(structure, CURRENT.border)
        for r, _line in ticks:
            _box(edge, r, r.height() / 2)
        body = _fill(structure, CURRENT.surface)
        if rect is not None:
            _box(body, rect.adjusted(1.5 * scale, 1.5 * scale, -1.5 * scale, -1.5 * scale), 6 * scale)
        for r, _line in ticks:
            _box(body, r.adjusted(scale, scale, -scale, -scale), r.height() / 2 - scale)
        dots: dict[str, list[tuple[QPointF, float]]] = {}
        if rect is not None:
            cx, cy, chip = box["chip"]
            dots.setdefault(accent, []).append((QPointF(cx, cy), chip))
            mark = "✓" if self.bubble.get("done") else str(self.bubble.get("step") or "")
            text(mark, cx, cy, max(10, round(11 * scale)), CURRENT.on_accent, True, True)
            inks = {"text": CURRENT.text, "mute": CURRENT.mute, "accent": accent}
            for s, x, y, size, ink, bold in box["runs"]:
                text(s, x, y, size, inks[ink], bold)
        newest = len(ticks) - 1
        for i, (r, line) in enumerate(ticks):
            dots.setdefault(CURRENT.accent if i == newest else CURRENT.mute, []).append(
                (QPointF(r.left() + 13 * scale, r.center().y()), 3.5 * scale))
            text(line, r.left() + 23 * scale, r.center().y(), tick_size, CURRENT.text if i == newest else CURRENT.mute)
        for ink, marks in dots.items():
            group = _fill(structure, ink)
            for c, radius in marks:
                _circle(group, c, radius, steps=24)
        for (ink, bold, middle), items in texts.items():
            group = structure.NewGroup()
            style = Graphic3d_AspectText3d()
            style.SetFont(FONT)
            style.SetTextFontAspect(Font_FA_Bold if bold else Font_FA_Regular)
            style.SetColor(_ink(ink))
            group.SetPrimitivesAspect(style)
            for s, x, y, size in items:
                t = Graphic3d_Text(size)
                t.SetPosition(gp_Pnt(x, -y, 0))
                t.SetText(s)
                t.SetHorizontalAlignment(Graphic3d_HTA_CENTER if middle else Graphic3d_HTA_LEFT)
                t.SetVerticalAlignment(Graphic3d_VTA_CENTER)
                group.AddText(t, True)
        structure.Display()


def _pnt(xyz):
    from OCP.gp import gp_Pnt

    return gp_Pnt(*xyz)


def _trsf_key(trsf) -> tuple[float, ...]:
    return tuple(round(trsf.Value(r, c), 6) for r in (1, 2, 3) for c in (1, 2, 3, 4))


def _moved(trsf, move: Iterable[float]):
    """A copy of ``trsf`` moved by ``move`` (world)."""
    from OCP.gp import gp_Trsf, gp_Vec

    dx, dy, dz = move
    out = trsf.Multiplied(gp_Trsf())  # a copy
    v = trsf.TranslationPart()
    out.SetTranslationPart(gp_Vec(v.X() + dx, v.Y() + dy, v.Z() + dz))
    return out


def _corners(box: Box, trsf) -> list[tuple[float, float, float]]:
    """The eight corners of a body's own box, where ``trsf`` puts them."""
    from OCP.gp import gp_Pnt

    out = []
    for x in (box[0][0], box[1][0]):
        for y in (box[0][1], box[1][1]):
            for z in (box[0][2], box[1][2]):
                p = gp_Pnt(x, y, z).Transformed(trsf)
                out.append((p.X(), p.Y(), p.Z()))
    return out


# ------------------------------------------------------------------------------------------------ the window's side
@dataclass
class _Approach:
    """One independently moving member of a join, in world coordinates."""

    start: Any  # where it was, if already shown
    off: Any  # where it hovers
    final: Any  # where it mates
    own: Box
    move: tuple[float, float, float]
    target: dict
    riders: list[str]

    def at(self, phase: str, t: float):
        from ..assembly import pose

        if phase == "zoom":
            return pose.between(self.start, self.off, smooth(t)) if self.start is not None else self.off
        if phase == "hold":
            return _moved(self.off, (0, 0, bob(t * JOIN_PHASES[1][1], size_of(self.own))))
        if phase == "join":
            return pose.between(self.off, self.final, smooth(t))
        return self.final


class LiveChanges:
    """The window's side of the guided assembly and the ticker. Before a build shows (``prepare``) it works out which
    parts take a turn (one that arrived loose: ``arrive``; one a joint placed: ``join``) and where the viewer draws
    the parts in play; after (``land``) it pulses what changed and plays the next turn. One turn plays at a time; the
    others wait in ``queue``. Only for the task the viewport previews, and only from one of its builds to the next
    (switching what the viewport shows just shows it)."""

    def __init__(self, window):
        from PySide6.QtCore import QTimer

        self.w = window
        self.source: str | None = None  # whose build the viewport showed last ("task:T-n", "project")
        self.seen: dict[str, list[str]] = {}  # each task's new parts in the order they came: their step numbers
        self.unheld: dict[str, list[str]] = {}  # each task's new parts nothing held at its last build
        self.collecting: dict[str, dict] = {}  # joined members waiting for the rest of their group
        self.queue: list[dict[str, Any]] = []  # turns waiting: {"kind": "arrive" | "join", "name", "task"}
        self.step: dict[str, Any] | None = None  # the turn playing
        self.hover: dict[str, Any] | None = None  # the part that arrived and waits for its joint
        self.anim = None
        self.landed: set[str] = set()  # what a joint placed in the last build shown (its turn joins it)
        self.ticker: list[tuple[float, str, str]] = []  # (when, task, line)
        self._live = False
        self._shown: dict[str, Any] = {}  # what the build before this one showed: name -> (shape, placement key, source, kind,
        # placement)
        self._last: dict[str, Any] = {}  # what the last whole build showed, kept by ``land`` (a partial build's display
        # shows a slow build's parts early: they are still new to the guide)
        self._event: dict[str, Any] = {}
        self._pulse_timer = QTimer(window)
        self._pulse_timer.setSingleShot(True)
        self._pulse_timer.timeout.connect(self._unpulse)
        self._ticker_timer = QTimer(window)
        self._ticker_timer.setSingleShot(True)
        self._ticker_timer.timeout.connect(self.refresh_ticker)
        self._bob_timer = QTimer(window)
        self._bob_timer.setInterval(FRAME_MS)
        self._bob_timer.timeout.connect(self._bob)
        self._still_timer = QTimer(window)  # reduced motion: a joined part's bubble, then the next turn
        self._still_timer.setSingleShot(True)
        self._still_timer.timeout.connect(self._still_done)

    @property
    def live_build(self) -> bool:
        """The build being shown continues the previewed task's last one (``prepare``): the guided assembly moves the
        camera, not the window's fit."""
        return self._live

    @property
    def waiting(self) -> list[str]:
        """The parts in play (hovering, joining, waiting their turn): the window shows them, loose parts too."""
        return list(dict.fromkeys(self._names()))

    @property
    def playing(self) -> bool:
        return self.step is not None or bool(self.queue)

    @property
    def core(self):
        return self.w.viewer.core

    def _turns(self):
        for step in self.queue:
            yield step
            yield from step.get("others", [])
        yield from self.collecting.values()

    def _names(self) -> list[str]:
        turns = list(self._turns())
        if self.step:
            turns.extend([self.step, *self.step.get("others", [])])
        out = [n for q in turns for n in [q["name"], *q.get("followers", [])]]
        if self.hover is not None:
            out.append(self.hover["name"])
        return out

    def _collect(self, groups: list[dict], names: set[str]) -> None:
        """Hold loose additions and intermediate solves off screen. Only complete joins enter the play queue."""
        plans = {n: g for g in groups if len(g["parts"]) > 1 for n in g["parts"]}
        # A STEP first appears under its source name. Its eventual instances can have entirely different names.
        sources = {n for g in groups for n in g.get("sources", [])}
        for n in list(self.collecting):
            if n not in names:
                del self.collecting[n]
            elif n not in plans and n not in sources:
                self.queue.append(self.collecting.pop(n))
        ready = []
        pending = {q["name"] for q in self.queue}
        for q in self.queue:
            n = q["name"]
            if q["kind"] == "arrive" and n in sources:
                # A held download has no visible step. Only the eventual group gets a number.
                seen = self.seen[q["task"]]
                if n in seen:
                    seen.remove(n)
                self.collecting[n] = q
                continue
            if q.get("group") or n not in plans:
                ready.append(q)
                continue
            self.collecting[n] = q
            group = plans[n]
            parts = group["parts"]
            if not set(parts) <= names & group.get("mates", {}).keys():
                continue
            # A preview reopened mid-group may already show the first members at their seats.
            for p in parts:
                if p not in pending and p not in self.collecting and p in self._shown:
                    self.collecting[p] = {"kind": "join", "name": p, "task": q["task"], "from": self._shown[p][4]}
            if all(self.collecting.get(p, {}).get("kind") == "join" for p in parts):
                head, *others = [self.collecting.pop(p) for p in parts]
                seen = self.seen[head["task"]]
                seen[:] = [p for p in seen if p not in parts[1:]]
                if parts[0] not in seen:
                    seen.append(parts[0])
                ready.append(dict(head, others=others, group=group))
        self.queue = ready

    def shown_task(self, event: dict[str, Any]) -> str | None:
        source = str(event.get("source") or "")
        c = self.w.controller
        if source.startswith("task:") and c.preview_id == source[5:] and c.scratch_source is None and self.w.diff is None:
            return source[5:]
        return None

    # ---------------------------------------------------------------- a build
    def prepare(self, event: dict[str, Any], first: bool) -> None:
        """Before the window shows a build: the turns it starts, and where the viewer draws the parts in play."""
        core = self.core
        task = self.shown_task(event)
        same = task is not None and event.get("source") == self.source and not first
        self.source = event.get("source")
        self._live = same
        if not same:
            self.stop()
        if core is None:
            return
        if task is None:
            core.set_drawn({})
            self.refresh_ticker(redraw=False)
            return
        c = self.w.controller
        project = c._last_event.get("project") or {}
        asm = event.get("assembly") or {}
        before = sources_of(project.get("assembly"))
        prev = list(self.unheld.get(task) or []) if same else []
        unheld = incoming_names(asm, event.get("items") or [], project.get("assembly"),
                                [i["name"] for i in project.get("items") or []], prev)
        self.unheld[task] = unheld
        before_asm = self._event.get("assembly") if same else None  # the last whole build shown, this task's
        self._event = event
        self.landed = set()
        seen = self.seen.setdefault(task, [])
        if not same:
            seen.extend(n for n in unheld if n not in seen)
            core.set_drawn({})
            self.refresh_ticker(redraw=False)
            return
        self._shown = dict(self._last)
        shown = set(self._shown)
        sources = {i.name: i.source for i in event.get("scene") or []}
        names = {i.name for i in event.get("scene") or []}
        # gone (an undo, a remove): out of play
        self.queue = [q for q in self.queue if q["name"] in names and
                      all(m["name"] in names for m in q.get("others", []))]
        if self.hover is not None and self.hover["name"] not in unheld:
            joined = self.hover["name"]  # a part or component: an instance of it took it (its joint plays from here)
            if not any(sources.get(n) == joined or n == joined for n in names if n not in unheld):
                self._drop_hover()
        for n in unheld:
            if n not in prev and n not in self._names() and n not in shown:
                self.queue.append({"kind": "arrive", "name": n, "task": task})
                if n not in seen:
                    seen.append(n)
        hovering = self.hover["name"] if self.hover is not None else None
        joining = {q["name"] for q in self._turns() if q["kind"] == "join"}
        if self.step and self.step["kind"] == "join":
            joining.update(m["name"] for m in [self.step, *self.step.get("others", [])])
        for inst in asm.get("instances") or []:
            n = inst["name"]
            if not is_new(inst, before) or n in unheld or not inst.get("placement"):
                continue
            if n in joining:
                continue
            arriving = self.step is not None and self.step["name"] == n  # it joins once it has dropped in
            was_loose = (n in prev or hovering in (n, sources.get(n)) or any(q["name"] == n for q in self.queue)
                         or arriving)
            was = self._shown.get(n)
            replaced = was is not None and was[2] != sources.get(n, n)  # a mock locked down, a part swapped
            if not was_loose and n in shown and not replaced:
                continue  # held already when it was shown: not new to the guide
            self.queue = [q for q in self.queue if q["name"] != n]  # its arrival, if it had not played: it joins
            self.queue.append({"kind": "join", "name": n, "task": task,
                               "replaces": {"source": was[2], "kind": was[3]} if replaced else None})
            self.landed.add(n)
            source = sources.get(n, n)
            if n not in seen and source not in seen:
                seen.append(n)
        # parts the agent re-arranged (a joint, a constraint, a position placed them somewhere new): each joins in its
        # turn from where it was, the parts that hang on it moving with it
        busy = set(self._names()) | set(unheld) | {i["name"] for i in asm.get("instances") or [] if is_new(i, before)}
        for n, riders in rearranged(before_asm, asm, busy).items():
            was = self._shown.get(n)
            if was is None or n not in names:
                continue
            riders = [r for r in riders if r in self._shown and r in names and r not in busy]
            self.queue.append({"kind": "join", "name": n, "task": task, "replaces": None, "moves": True,
                               "from": was[4], "followers": riders,
                               "followers_from": {r: self._shown[r][4] for r in riders}})
            busy |= {n, *riders}
            self.landed.add(n)
            if n not in seen and sources.get(n, n) not in seen:
                seen.append(n)
        self._collect(c.tasks.join_groups(task) if c.tasks else [], names)
        drawn: dict[str, Any] = {}
        for q in self._turns():
            if self.step is not None and q["name"] == self.step["name"]:
                continue
            drawn[q["name"]] = q.get("from")  # a new part: not shown until its turn; a re-arranged one: where it was
            drawn.update(q.get("followers_from") or {})
        if self.hover is not None:
            drawn[self.hover["name"]] = self.hover["now"]
        if self.step is not None:
            drawn.update(self.step.get("drawn") or {})
        core.set_drawn(drawn)
        self.refresh_ticker(redraw=False)

    def partial(self, event: dict[str, Any]) -> None:
        """Before the window shows a slow build's results so far: what is new since the last whole build stays hidden,
        so its turn plays when the whole build lands (shown early, it would sit in place and never join)."""
        core = self.core
        if core is None or not self._last or self.shown_task(event) is None or event.get("source") != self.source:
            return
        drawn = dict(core.drawn_at)
        for item in event.get("scene") or []:
            if item.name not in self._last and item.name not in drawn:
                drawn[item.name] = None
        core.set_drawn(drawn)

    def land(self) -> set[str]:
        """After the window showed the build: pulse what it changed and play the next turn. Returns the parts in play
        (the constraints' glide leaves them alone)."""
        core = self.core
        if core is None:
            return set()
        self._last = {n: (i.shape, _trsf_key(core.placed(n)), i.source, (i.provenance or {}).get("kind"),
                          core.placed(n)) for n, i in core.items.items()}  # those waiting their turn too: the queue holds them
        if not self._live:
            return set()
        play = set(self._names())
        changed = []
        for name, item in core.items.items():
            if name in play:
                continue
            was = self._shown.get(name)
            if was is None or was[0] is not item.shape or was[1] != _trsf_key(core.placed(name)):
                changed.append(name)
        if changed:
            core.pulse(changed, redraw=False)
            self._pulse_timer.start(PULSE_MS)
        if self.step is None and self.queue:
            self._next()
        elif self.step is None and self.hover is not None:
            self._show_hover()
        else:
            core.redraw()
        return play

    # ---------------------------------------------------------------- turns
    def _next(self) -> None:
        from . import motion

        core = self.core
        self.step = None
        while self.queue:
            step = self.queue.pop(0)
            if step["name"] in core.items:
                break
        else:
            if self.hover is not None:
                self._show_hover()
            else:
                core.set_bubble(None)
            return
        self.step = step
        step["took"] = self.w.viewer.took_camera
        step["box"] = core.local_box(step["name"])
        if step["box"] is None:
            core.release(step["name"])
            self._next()
            return
        animate = motion.enabled() and self.w.viewer.isVisible()
        if step["kind"] == "arrive":
            self._arrive(step, animate)
        else:
            self._join(step, animate)

    def _words(self, name: str) -> dict[str, str]:
        c = self.w.controller
        task = self.source[5:] if self.source and self.source.startswith("task:") else None
        uses = c.tasks.uses(task) if c.tasks is not None and task else {}
        scene = {i.name: i for i in self._event.get("scene") or []}
        item = scene.get(name)
        source = item.source if item is not None else name
        provenance = item.provenance if item is not None else None
        if not provenance:  # a part or component's own build result
            found = next((r for r in self._event.get("items") or [] if r.get("name") == source), None)
            provenance = (found or {}).get("provenance")
        return words_of(name, source, uses, provenance)

    def _number(self, name: str) -> int:
        task = self.source[5:] if self.source and self.source.startswith("task:") else ""
        seen = self.seen.get(task) or []
        sources = {i.name: i.source for i in self._event.get("scene") or []}
        for key in (name, sources.get(name)):
            if key in seen:
                return seen.index(key) + 1
        return len(seen) + 1

    def _target(self, name: str) -> dict[str, Any]:
        """Where a placed part goes: the joint's other side (``ref``: its instance, kind and id), in words ("Base
        plate: pivot axis"), the joint's world frame (``origin``, ``axis``) and the way the agent said the part comes
        in (``toward``: its ``comes_from``, by that joint, else by the part); only ``toward`` without a joint."""
        asm = self._event.get("assembly") or {}
        c = self.w.controller
        task = self.source[5:] if self.source and self.source.startswith("task:") else None
        ways = c.tasks.ways(task) if c.tasks is not None and task else {}
        joint = flyin.placing_joint(asm, name)
        toward = ways.get(joint or "") or ways.get(name)
        side = flyin.joint_side(asm, joint)
        if not side:
            return {"toward": toward} if toward else {}
        ref = side["ref"]
        other = ref.get("instance")
        return {"words": target_words(self._words(other)["name"] if other else "", ref), "ref": ref,
                "origin": side["origin"], "axis": side["axis"], "toward": toward}

    def _replaced_words(self, replaces: dict[str, Any] | None) -> str:
        """What a part took the place of, in words ("the Pivot washer mock"); empty when it replaced nothing."""
        if not replaces:
            return ""
        what = humanize(replaces.get("source") or "")
        return f"the {what} mock" if replaces.get("kind") == "mock" else what

    def _bubble(self, name: str, to: str, done: bool, trsf, box: Box) -> dict[str, Any]:
        """The part's bubble (``corners``: where the part is drawn, so it shows only while the part does)."""
        words = self._words(name)
        return {"step": self._number(name), "title": words["title"], "use": words["use"], "by": words.get("by") or "",
                "to": to, "done": done, "corners": _corners(box, trsf)}

    def _camera(self, step: dict[str, Any], start, end, t: float):
        """The camera a fraction ``t`` of a glide, unless the user took the camera during this turn."""
        from .viewer import blend_cameras

        if self.w.viewer.took_camera != step["took"] or start is None or end is None:
            return None
        cam = self.core.camera()
        blend_cameras(start, end, smooth(t), cam)
        return cam

    def _fade(self, names: list[str], t: float) -> None:
        """The bodies in the way, a fraction ``t`` of the way to see-through (app/flyin.py ``fade``)."""
        flyin.fade(self.core, names, smooth(t))

    def _right(self) -> tuple[float, float, float]:
        cam = self.core.view.Camera()
        d, up = cam.Direction(), cam.Up()
        return (d.Y() * up.Z() - d.Z() * up.Y(), d.Z() * up.X() - d.X() * up.Z(), d.X() * up.Y() - d.Y() * up.X())

    def _arrive(self, step: dict[str, Any], animate: bool) -> None:
        """A new part drops in beside the assembly and hovers there in its bubble until its joint."""
        core, name = self.core, step["name"]
        if self.hover is not None:
            self._drop_hover()
        placed = core.placed(name)
        rest = core.box_of(skip=set(self._names()) | {name})
        own = core.box_of([name], at={name: placed})
        hover = _moved(placed, hover_move(rest, own, self._right()))
        size = size_of(own)
        lift = 0.6 * (own[1][2] - own[0][2]) + GAP
        words_to = "Waits for its joint"
        self.hover = {"name": name, "trsf": hover, "now": hover, "size": size, "box": step["box"], "to": words_to,
                      "since": time.monotonic()}
        if not animate:
            core.reveal(name, hover)
            core.set_bubble(self._bubble(name, words_to, False, hover, step["box"]), redraw=False)
            self._next() if self.queue else self._show_hover()
            return
        at = core.box_of([name], at={name: hover})
        cam0 = core.camera()
        core.set_bubble(self._bubble(name, words_to, False, hover, step["box"]), redraw=False)
        cam1 = core.clear_of_bubble(core.camera_for(union(rest, at), margin=0.12), at)  # the part not under it
        core.reveal(name, _moved(hover, (0, 0, lift)))

        def frame(ms: float) -> None:
            if self.hover is None or self.hover["name"] != name:
                return  # an instance of it came while it dropped in (an imported STEP, then add_component): it went
            k = ease_out(ms / ARRIVE_MS)
            now = _moved(hover, (0, 0, lift * (1 - k)))
            self.hover["now"] = now
            core.set_bubble(self._bubble(name, words_to, False, now, step["box"]), redraw=False)
            core.guide_frame(self._camera(step, cam0, cam1, ms / ARRIVE_MS), {name: now})

        def done() -> None:
            if self.hover is not None and self.hover["name"] == name:
                self.hover["since"] = time.monotonic()
            self._next()

        self._play(ARRIVE_MS, frame, done)

    def _join(self, step: dict[str, Any], animate: bool) -> None:
        """One camera and clock for the whole step. Each member keeps its own way in and its riders."""
        from ..assembly import pose

        core = self.core
        members = [step, *step.get("others", [])]
        names = [m["name"] for m in members]
        rest = core.box_of(skip=set(self._names()))
        paths = {}
        points, around = [], []
        # Equal travel keeps a stack on the same side in order. Individual box lengths can make
        # a wide washer overtake its nut or pass through the head of the screw.
        boxes = {n: core.box_of([n], at={n: core.placed(n)}) for n in names}
        travel = max(map(flyin.approach_distance, boxes.values())) if step.get("group") else None
        for member in members:
            name = member["name"]
            final = core.placed(name)
            start = member.get("from")
            h = self.hover
            if h is not None and h["name"] in (name, core.items[name].source):
                start = h["now"]
                self._drop_hover()
            target = self._target(name)
            own = boxes[name]
            toward = target.get("toward")
            member["why"] = WHY_AGENT if toward is not None else WHY_AXIS
            if toward is None and start is not None and not target.get("ref"):
                was = core.box_of([name], at={name: start})
                toward = _unit(centre(was)[i] - centre(own)[i] for i in range(3)) if was is not None else None
                member["why"] = WHY_MOVED if toward is not None else WHY_AXIS
            move = approach(own, target.get("axis"), rest, toward, distance=travel)
            off = _moved(final, move)
            origin = target.get("origin")
            mark = core.target_box(target.get("ref"), origin, size_of(own))
            points.extend(flyin.sight_points(own))
            if animate:
                points.extend(flyin.sight_points(shifted(own, move)))
            if origin is not None:
                points.append(tuple(origin))
            around.extend([shifted(own, move), mark])
            riders = [r for r in member.get("followers") or [] if r in core.items and r not in names]
            paths[name] = _Approach(start, off, final, own, move, target, riders)

        first = step["name"]
        lead = paths[first]
        subject = union(*(path.own for path in paths.values()))
        to, landed = join_words(lead.target.get("words") or "", self._replaced_words(step.get("replaces")),
                                bool(step.get("moves")))
        group = step.get("group")
        if group:
            to, landed = "Joining", "Joined"
        bubble = self._bubble(first, to, False, lead.off, step["box"])
        if group:
            bubble.update(title=group["intent"], use=group["contents"], by="", group=True)

        def release() -> None:
            for n, path in paths.items():
                core.release(n)
                for rider in path.riders:
                    core.release(rider)

        if not animate:
            for n, path in paths.items():
                core.reveal(n, path.final)
            release()
            self._fade(flyin.in_the_way(core, core.camera(), points, self._names()), 1.0)
            core.pulse(names, redraw=False)
            self._pulse_timer.start(PULSE_MS)
            core.set_bubble(dict(bubble, to=landed, done=True))
            self._still_timer.start(STILL_MS)
            return

        cam0 = core.camera()
        # A single join centres the joint. A group frames every approach and seat from the first join's side.
        at = lead.target.get("origin")
        at = at if at is not None else centre(around[1] or lead.own)
        step["aim"] = centre(subject) if group else tuple(at)
        core.set_bubble(bubble, redraw=False)

        def aim(cam):
            if not group:
                return core.centred_on(cam, at, lead.own, JOIN_SEEN)
            # Leave room for the balloon even with opposing approaches on a short viewport.
            width, height = core.window.Size()
            card = core.guide_overlay.layout(cam, width, height, core.scale)
            if card:
                cam.SetScale(cam.Scale() * (1 + (height - card["y"] + 24 * core.scale) / max(height, 1)))
            return core.clear_of_bubble(cam, union(subject, *around))

        fly = flyin.plan(core, subject, lead.move, around=around, skip=self._names(), points=points,
                         face="joint", aim=aim)
        for i, (n, path) in enumerate(paths.items()):
            target = path.target
            core.reveal(n, path.start if path.start is not None else path.off)
            core.show_target(target.get("ref"), target.get("origin"), target.get("axis"), path.own, path.final,
                             append=i > 0)
        entered: set[str] = set()
        out: dict[str, Any] = {}

        def frame(ms: float) -> None:
            phase, t = phase_at(ms, JOIN_PHASES)
            if phase == "out" and "landed" not in entered:
                phase = "landed"
            step["phase"] = phase
            cam = None
            if phase == "zoom":
                cam = self._camera(step, cam0, fly.camera, t)
                self._fade(fly.in_the_way, t)
            elif "zoomed" not in entered:
                entered.add("zoomed")
                cam = self._camera(step, cam0, fly.camera, 1.0)
                self._fade(fly.in_the_way, 1.0)
            if phase == "landed" and "landed" not in entered:
                entered.add("landed")
                core.clear_target(redraw=False)
                core.pulse(names, redraw=False)
                core.set_bubble(dict(bubble, to=landed, done=True), redraw=False)
            if phase == "out":
                if not out:
                    core.clear_pulse(redraw=False)
                    core.clear_see_through(redraw=False)
                    release()
                    step["drawn"] = {}
                    out["from"], out["to"] = core.camera(), core.camera_for(None)
                    core.set_bubble(None, redraw=False)
                core.guide_frame(self._camera(step, out["from"], out["to"], t), {})
                return
            drawn = {}
            for n, path in paths.items():
                drawn[n] = path.off if group and phase == "hold" else path.at(phase, t)
                if path.riders:
                    back = pose.mul(drawn[n], pose.inv(path.final))
                    drawn.update({r: pose.mul(back, core.placed(r)) for r in path.riders if r in core.items})
            step["drawn"] = drawn
            core.guide_frame(cam, drawn)

        def done() -> None:
            if not out:
                release()
            core.clear_target(redraw=False)
            core.clear_see_through(redraw=False)
            core.clear_pulse(redraw=False)
            if self.w.viewer.took_camera == step["took"] and out.get("to") is not None:
                core.view.Camera().Copy(out["to"])
                core.view.ZFitAll()
            self._next()

        self._play(total_ms(JOIN_PHASES), frame, done)

    def _play(self, duration: int, frame, done) -> None:
        from PySide6.QtCore import QVariantAnimation

        step = self.step
        anim = QVariantAnimation(self.w)
        anim.setDuration(duration)
        anim.setStartValue(0.0)
        anim.setEndValue(1.0)

        def tick(v) -> None:
            if self.anim is not anim or self.core is None or self.core.closed:
                return
            if self.w.diff is not None:  # a diff took the viewport: the guide ends here
                self.stop()
                return
            frame(float(v) * duration)

        def finished() -> None:
            if self.anim is not anim or self.step is not step or self.core is None or self.core.closed:
                return
            frame(float(duration))
            self.anim = None
            done()

        anim.valueChanged.connect(tick)
        anim.finished.connect(finished)
        self.anim = anim
        frame(0.0)
        anim.start()

    def _still_done(self) -> None:
        if self.core is None or self.core.closed or self.step is None:
            return
        self.core.clear_pulse(redraw=False)
        self.core.clear_see_through(redraw=False)
        self._next()

    # ---------------------------------------------------------------- hovering
    def _show_hover(self) -> None:
        h, core = self.hover, self.core
        if h is None or core is None:
            return
        core.set_bubble(self._bubble(h["name"], h["to"], False, h["now"], h["box"]), redraw=False)
        core.redraw()
        from . import motion

        if motion.enabled() and self.w.viewer.isVisible() and not self._bob_timer.isActive():
            self._bob_timer.start()

    def _bob(self) -> None:
        h, core = self.hover, self.core
        if h is None or core is None or core.closed or self.step is not None:
            self._bob_timer.stop()
            return
        ms = (time.monotonic() - h["since"]) * 1000
        now = h["trsf"] if ms > BOB_FOR_MS else _moved(h["trsf"], (0, 0, bob(ms, h["size"])))
        if ms > BOB_FOR_MS:
            self._bob_timer.stop()
        h["now"] = now
        core.set_bubble(self._bubble(h["name"], h["to"], False, now, h["box"]), redraw=False)
        core.guide_frame(None, {h["name"]: now})

    def _drop_hover(self) -> None:
        """The hovering part leaves the guide (another part arrived, or it went): drawn where the assembly has it."""
        h, self.hover = self.hover, None
        self._bob_timer.stop()
        if h is not None and self.core is not None:
            self.core.release(h["name"])

    def stop(self) -> None:
        """End the guide at once: every part where it is placed, no bubble (a new view shows its own build)."""
        anim, self.anim = self.anim, None
        if anim is not None:
            anim.stop()
        self._bob_timer.stop()
        self._still_timer.stop()
        self.collecting.clear()
        self.step, self.hover, self.queue = None, None, []
        core = self.core
        if core is not None:
            for name in list(core.drawn_at):
                if name in core.items:
                    core.release(name)
            core.set_drawn({})
            core.clear_target(redraw=False)
            core.clear_see_through(redraw=False)
            core.set_bubble(None, redraw=False)

    def _unpulse(self) -> None:
        if self.core is not None and (self.step is None or self.step.get("kind") != "join"):
            self.core.clear_pulse()

    # ---------------------------------------------------------------- ticker
    def agent_changed(self, task: str, line: str) -> None:
        if not line:
            return
        self.ticker.append((time.monotonic(), task, f"{task} {line}"))
        self.ticker = self.ticker[-12:]
        self.refresh_ticker()

    def refresh_ticker(self, redraw: bool = True) -> None:
        """The previewed task's lines younger than ``TICKER_MS``, and a timer for the oldest one's end."""
        now = time.monotonic()
        self.ticker = [t for t in self.ticker if now - t[0] < TICKER_MS / 1000]
        shown = self.w.controller.preview_id
        lines = [t for t in self.ticker if t[1] == shown and self.w.diff is None][-TICKER_LINES:]
        if self.core is not None:
            self.core.set_ticker([t[2] for t in lines], redraw=redraw)
        if lines:
            self._ticker_timer.start(max(50, int((lines[0][0] + TICKER_MS / 1000 - now) * 1000) + 20))
        else:
            self._ticker_timer.stop()

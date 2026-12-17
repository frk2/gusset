"""The diff of a whole task: every part it touched, before and after where the assembly puts it, with the rest of
the assembly dimmed, and the assembly's own changes (joints, fasteners, components added, removed or moved) as pins.

``assembly_changes`` compares the solved assembly before and after a task. ``number_changes`` gives each change the
number of the agent's note that explains it, continuing the report's numbers after the parts' notes ("?" where no
note does). ``task_spec`` is what the viewer shows (``ViewerCore.set_diff`` with ``bodies``) and what
``render_view(diff="T-n")`` and ``python -m gusset.render --task`` draw.

Pure Python: a placement is the solver's 3 × 4 matrix as a flat list (``assembly.pose.to_list``).
"""

from __future__ import annotations

import json
import math
import re
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from .cosmeticdiff import weld_paths

MOVE_MM = 0.01  # an instance whose origin moved less than this, and turned less than MOVE_DEG, did not move
MOVE_DEG = 0.05
GHOST_MM = 0.5  # a moved instance's old place is drawn only when its centre moved at least this far
UNITS = {"angle": "°", "rx": "°", "ry": "°", "rz": "°", "position": " mm", "x": " mm", "y": " mm", "z": " mm"}
TASK_ID = re.compile(r"^T-\d+$")


# ------------------------------------------------------------------ placements
def apply(placement: list[float] | None, point: list[float]) -> list[float]:
    """A point in an instance's own coordinates, where its placement puts it."""
    if not placement:
        return [float(v) for v in point]
    m, (x, y, z) = placement, point
    return [m[0] * x + m[1] * y + m[2] * z + m[3], m[4] * x + m[5] * y + m[6] * z + m[7],
            m[8] * x + m[9] * y + m[10] * z + m[11]]


def movement(a: list[float] | None, b: list[float] | None) -> tuple[float, float]:
    """How far one placement is from another: the origin's distance (mm) and the turn between them (degrees)."""
    if not a or not b:
        return 0.0, 0.0
    dist = math.dist((a[3], a[7], a[11]), (b[3], b[7], b[11]))
    ra = [a[0:3], a[4:7], a[8:11]]
    rb = [b[0:3], b[4:7], b[8:11]]
    trace = sum(ra[i][k] * rb[i][k] for i in range(3) for k in range(3))  # trace(Ra^T Rb)
    angle = math.degrees(math.acos(max(-1.0, min(1.0, (trace - 1.0) / 2.0))))
    return dist, angle


def scene_of(asm: dict[str, Any] | None) -> dict[str, dict[str, Any]]:
    """Where a solved assembly puts each instance that builds: {instance: {source, placement}}."""
    if not asm or not asm.get("ok"):
        return {}
    return {e["name"]: {"source": e.get("source"), "placement": e.get("placement")}
            for e in asm.get("instances", []) if e.get("ok")}


# ---------------------------------------------------------------- the changes
def _fmt(v: Any) -> str:
    return f"{float(v):.12g}" if isinstance(v, (int, float)) else str(v)


def _sides(j: dict[str, Any]) -> tuple[str, str]:
    return (str(j.get("a", {}).get("instance") or j.get("a", {}).get("label", "?")),
            str(j.get("b", {}).get("instance") or j.get("b", {}).get("label", "?")))


def _joint_key(j: dict[str, Any]) -> dict[str, Any]:
    return {"type": j.get("type"), "a": (j.get("a") or {}).get("label"), "b": (j.get("b") or {}).get("label"),
            "offset": j.get("offset"), "offset_rotate": j.get("offset_rotate"), "limits": j.get("limits"),
            "fasten": j.get("fasten"), "join": j.get("join")}


def _join_follows(old: dict[str, Any], new: dict[str, Any], came_or_went: set[str]) -> bool:
    """Is the only change to a rigid joint's join a screw or clamp added or removed in the same task
    (its own change already says so)?"""
    a, b = old.get("join") or {}, new.get("join") or {}
    if a.get("kind") != b.get("kind") or a.get("edge") != b.get("edge"):
        return False
    key = "screws" if a.get("kind") == "fastened" else "clamps"
    return set(a.get(key) or []) ^ set(b.get(key) or []) <= came_or_went


def _delta(label, before, after, unit=""):
    def fmt(value):
        if isinstance(value, (list, tuple)):
            return "(" + ", ".join(map(fmt, value)) + ")"
        return "–" if value is None else _fmt(value)
    return f"{label} {fmt(before)} → {fmt(after)}{unit}"


def _axes(label, before, after, unit):
    if before == after:
        return []
    if all(isinstance(v, (list, tuple)) and len(v) == 3 for v in (before, after)):
        return [_delta(f"{label} {axis}", a, b, unit)
                for axis, a, b in zip("XYZ", before, after, strict=True) if a != b]
    return [_delta(label, before, after, unit)]


def _joint_text(change: str, j: dict[str, Any], old: dict[str, Any] | None = None) -> str:
    a, b = _sides(j)
    if change != "changed":
        added = change == "added"
        if j.get("fasten"):
            screw = j["fasten"].get("screw") or b
            hole = a if a != screw else b
            depth = j["fasten"].get("depth")
            return (f"+ fastener {screw} in {hole}" if added else f"− fastener {screw} from {hole}") + (
                f", depth {_fmt(depth)} mm" if depth else "")
        values = [f"{k} {_fmt(v)}{UNITS.get(k, '')}" for k, v in (j.get("values") or {}).items()]
        for key, label, unit in (("offset", "offset", " mm"), ("offset_rotate", "offset turn", "°")):
            for axis, v in zip("XYZ", j.get(key) or [], strict=False):
                if v:
                    values.append(f"{label} {axis} {_fmt(v)}{unit}")
        return ", ".join([f"{'+' if added else '−'} {j.get('type')} joint {a}↔{b}", *values])
    old = old or {}
    was, now = _joint_key(old), _joint_key(j)
    bits = [_delta(label, was[k], now[k]) for k, label in
            (("type", "type"), ("a", "side a"), ("b", "side b")) if was[k] != now[k]]
    depths = [(x.get("fasten") or {}).get("depth") for x in (old, j)]
    if depths[0] != depths[1]:
        bits.append(_delta("depth", *depths, " mm"))
    bits += _axes("offset", was["offset"], now["offset"], " mm")
    bits += _axes("offset turn", was["offset_rotate"], now["offset_rotate"], "°")
    for key, suffix in (("values", ""), ("limits", " limits")):
        left, right = old.get(key) or {}, j.get(key) or {}
        bits.extend(_delta(k + suffix, left.get(k), right.get(k), UNITS.get(k, ""))
                    for k in left | right if left.get(k) != right.get(k))
    if old.get("join") != j.get("join"):
        def hold(joint):
            return joint.get("join_label") or (joint.get("join") or {}).get("kind", "unassigned")
        bits.append(_delta("held", hold(old), hold(j)))
    if not bits:
        bits.append(_delta("fastener seat", was["fasten"], now["fasten"]))
    return j["name"] + (": " if was == now else " changed: ") + ", ".join(bits)


def _move_text(name: str, dist: float, angle: float) -> str:
    bits = []
    if dist >= MOVE_MM:
        bits.append(f"moved {dist:.1f} mm")
    if angle >= MOVE_DEG:
        bits.append(f"turned {angle:.0f}°")
    return f"{name} " + " and ".join(bits)


def _subject(name: str | None, ai: dict[str, Any], bi: dict[str, Any]) -> dict[str, Any]:
    """The instance a change is about (a fastener's screw, a component added, removed or moved) and its source."""
    if not name:
        return {}
    e = ai.get(name) or bi.get(name) or {}
    return {"subject": name, "source": e.get("source") or name}


def _annotation_key(kind: str, d: dict[str, Any]) -> tuple:
    """What the user set on a dimension, constraint or reference (not what it measures now)."""
    if kind == "reference":
        return tuple(str(d.get(k)) for k in ("kind", "on", "near", "offset", "along", "about"))
    if kind == "dimension":
        return d.get("kind"), tuple(d.get("refs") or ()), d.get("target"), d.get("tol")
    return d.get("kind"), tuple(d.get("refs") or ()), d.get("tol")


def _annotation_text(kind: str, change: str, d: dict[str, Any], old: dict[str, Any] | None) -> str:
    sign = {"added": "+ ", "removed": "− ", "changed": ""}[change]
    if old and change == "changed":
        unit = "°" if d.get("unit") == "deg" or d.get("kind") == "angle" else " mm"
        fields = (("near", "position"), ("offset", "offset")) if kind == "reference" else (
            ("target", "target"), ("tol", "tolerance"))
        bits = []
        for key, label in fields:
            a, b = old.get(key), d.get(key)
            if a == b:
                continue
            if key == "tol" and isinstance(a, dict) and isinstance(b, dict):
                bits.extend(_delta(label, a.get(k), b.get(k), suffix) for k, suffix in (("mm", " mm"), ("deg", "°"))
                            if a.get(k) != b.get(k))
            else:
                bits.append(_delta(label, a, b, unit))
        bits += [_delta(k, old.get(k), d.get(k)) for k in ("kind", "refs", "on", "along", "about")
                 if old.get(k) != d.get(k)]
        if bits:
            return f"{kind} {d['name']} · " + ", ".join(bits)
    if kind == "reference":
        text = f"{sign}reference {d.get('kind')} {d['name']}"
        if d.get("on"):
            text += f" on the {d['on']} plane"
        if d.get("near") is not None:
            text += f" at {d['near']} mm"
        if d.get("offset"):
            text += f", offset {_fmt(d['offset'])} mm"
        return text
    if kind == "constraint":
        text = f"{sign}{d.get('kind')} {d['name']}: " + " ↔ ".join(d.get("refs") or [])
    else:
        value = d.get("text") or "?"
        if d.get("target") is not None:
            value += f" (target {d['target']:g} ±{d['tol']:g})"
        text = f"{sign}dimension {d['name']} {value}"
    return text


def _annotation_changes(before: dict[str, Any], after: dict[str, Any], ai: dict[str, Any],
                        bi: dict[str, Any]) -> list[dict[str, Any]]:
    """Reference geometry, dimensions and constraints the task added, removed or changed (a new target, tolerance,
    reference or placement); a value that changed only because a part did is that part's change, not a new one."""
    out: list[dict[str, Any]] = []
    for kind, table in (("reference", "references"), ("dimension", "dimensions"), ("constraint", "constraints")):
        bd = {d["name"]: d for d in before.get(table) or []}
        ad = {d["name"]: d for d in after.get(table) or []}
        for name in [n for n in ad if n not in bd] + [n for n in ad if n in bd] + [n for n in bd if n not in ad]:
            d, old = ad.get(name), bd.get(name)
            if d is not None and old is not None:
                if _annotation_key(kind, d) == _annotation_key(kind, old):
                    continue
                change = "changed"
            else:
                change = "added" if d is not None else "removed"
            cur = d if d is not None else old
            insts = ai if d is not None else bi
            anchors = cur.get("anchors") or ([["", cur["origin"]]] if cur.get("origin") else [])
            points = [list(a[1]) if a[0] == "" else apply(insts[a[0]].get("placement"), a[1]) for a in anchors
                      if a[0] == "" or a[0] in insts]  # "": a world point (the assembly's reference geometry)
            point = [round(sum(p[k] for p in points) / len(points), 3) for k in range(3)] if points else None
            names = list(dict.fromkeys(a[0] for a in anchors if a[0]))
            out.append({"kind": kind, "change": change, "name": name, "text": _annotation_text(kind, change, cur, old),
                        "point": point, "instances": names, "bodies": []})
    return out


def assembly_changes(before: dict[str, Any] | None, after: dict[str, Any] | None,
                     centers: dict[str, list[float]] | None = None,
                     touched: dict[str, str] | None = None) -> list[dict[str, Any]]:
    """What a task changed in the assembly, from the solver's results before and after it: joints and fasteners
    added, removed or changed (a joint's moved values move what hangs on it, named in ``moves``), instances added or
    removed (a fastener's own screw goes with its fastener), instances that moved for another reason, and
    dimensions and constraints added, removed or given a new target.

    ``centers``: each part or component's bounding-box centre in its own coordinates (the pins sit there);
    ``touched``: the parts and components whose files changed ({name: added | modified | deleted}), whose own entry
    in the report already covers an instance added with a new part. Each change: ``id`` (A1, A2, …), ``kind``
    (joint, fastener, component, moved, reference, dimension, constraint), ``change`` (added, removed, changed, moved), ``name``, ``text``, ``point``
    (world, where its pin goes), ``instances`` it involves and ``bodies`` the whole-task diff draws for it."""
    if not before and after:
        before = {"ok": True}
    if not (before and before.get("ok")) or not (after and after.get("ok")):
        return []
    centers, touched = centers or {}, touched or {}
    bi = {e["name"]: e for e in before.get("instances", []) if e.get("ok")}
    ai = {e["name"]: e for e in after.get("instances", []) if e.get("ok")}
    bj = {j["name"]: j for j in before.get("joints", [])}
    aj = {j["name"]: j for j in after.get("joints", [])}

    def center(e: dict[str, Any]) -> list[float]:
        return [round(v, 3) for v in apply(e.get("placement"), centers.get(e.get("source") or "", [0.0, 0.0, 0.0]))]

    def joint_point(j: dict[str, Any], insts: dict[str, dict[str, Any]]) -> list[float] | None:
        origin = (j.get("world") or {}).get("origin")
        if origin:
            return [round(float(v), 3) for v in origin]
        for side in _sides(j)[::-1]:
            if side in insts:
                return center(insts[side])
        return None

    def body(kind: str, e: dict[str, Any], **extra: Any) -> dict[str, Any]:
        prov = e.get("provenance") or {}
        return {"kind": kind, "instance": e["name"], "source": e.get("source"), "brep": e.get("brep"),
                "placement": e.get("placement"), "item": e.get("kind") or "component",
                "provenance": {k: prov.get(k) for k in ("tag", "maker", "material", "process") if prov.get(k)},
                **extra}

    changes: list[dict[str, Any]] = []
    came_or_went = set(ai) ^ set(bi)
    for name in [n for n in aj if n not in bj] + [n for n in aj if n in bj] + [n for n in bj if n not in aj]:
        j, old = aj.get(name), bj.get(name)
        if j is not None and old is not None:
            same = {**_joint_key(j), "join": None} == {**_joint_key(old), "join": None}
            if same and j.get("values") == old.get("values") and (
                    j.get("join") == old.get("join") or _join_follows(old, j, came_or_went)):
                continue
            change = "changed"
        else:
            change = "added" if j is not None else "removed"
        cur = j if j is not None else old
        insts = ai if j is not None else bi
        screw = (cur.get("fasten") or {}).get("screw")
        changes.append({"kind": "fastener" if cur.get("fasten") else "joint", "change": change, "name": name,
                        "text": _joint_text(change, cur, old), "point": joint_point(cur, insts),
                        "instances": [s for s in _sides(cur) if s in ai or s in bi], "bodies": [],
                        **_subject(screw, ai, bi)})
        if cur.get("fasten"):
            changes[-1]["screw"] = cur["fasten"].get("screw")
    # a fastener added or removed with its own screw: one change
    screws = {(c["change"], (aj.get(c["name"]) or bj.get(c["name"]) or {}).get("fasten", {}).get("screw")): c
              for c in changes if c["kind"] == "fastener" and c["change"] in ("added", "removed")}
    # A lock-down keeps the instance name. If the bought source already exists,
    # no new component file will contribute its body to the review.
    replaced = {n for n in ai.keys() & bi.keys() if ai[n]["source"] != bi[n]["source"]}
    for name in [n for n in ai if n not in bi or n in replaced] + [n for n in bi if n not in ai]:
        added = name in ai
        e = ai[name] if added else bi[name]
        if touched.get(e.get("source") or "") in ("added", "deleted") or (name in replaced and touched.get(e["source"])):
            continue  # a new or deleted part: its own entry shows it, green or red
        b = body("added" if added else "removed", e)
        owner = screws.get(("added" if added else "removed", name))
        if owner is not None:
            owner["bodies"].append(b)
            continue
        src = e.get("source")
        text = f"{'+' if added else '−'} {name}" + (f" ({src})" if src and src != name else "")
        changes.append({"kind": "component", "change": "added" if added else "removed", "name": name, "text": text,
                        "point": center(e), "instances": [name], "bodies": [b], **_subject(name, ai, bi)})
    # instances that moved: under a joint the task changed (named by that joint's change), or on their own
    children: dict[str, list[tuple[str, str]]] = {}
    for s in after.get("tree", []):
        children.setdefault(s["parent"], []).append((s["child"], s["joint"]))
    by_joint = {c["name"]: c for c in changes if c["kind"] in ("joint", "fastener") and c["change"] != "removed"}

    def cause(inst: str) -> dict[str, Any] | None:
        parent = {child: (p, j) for p, kids in children.items() for child, j in kids}
        cur, seen = inst, set()
        while cur in parent and cur not in seen:
            seen.add(cur)
            p, j = parent[cur]
            if j in by_joint:
                return by_joint[j]
            cur = p
        return None

    for name, e in ai.items():
        if name not in bi or name in replaced:
            continue
        dist, angle = movement(bi[name].get("placement"), e.get("placement"))
        if dist < MOVE_MM and angle < MOVE_DEG:
            continue
        far = math.dist(center(bi[name]), center(e)) >= GHOST_MM
        bodies = []
        if not touched.get(e.get("source") or ""):  # a changed part's own entry draws it, before and after
            bodies.append(body("moved", e, before_placement=bi[name].get("placement"), far=far))
        from .assembly.pose import describe, from_list

        was, now = (describe(from_list(i["placement"])) for i in (bi[name], e))
        deltas = _axes("position", was["position"], now["position"], " mm")
        deltas += _axes("rotation", was["rotation"], now["rotation"], "°")
        detail = name + " · " + ", ".join(deltas)
        owner = cause(name)
        if owner is not None:
            owner.setdefault("moves", []).append(name)
            owner.setdefault("placements", {})[name] = detail
            owner["bodies"] += bodies
            if name not in owner["instances"]:
                owner["instances"].append(name)
            continue
        changes.append({"detail": detail, "kind": "moved", "change": "moved", "name": name,
                        "text": _move_text(name, dist, angle),
                        "point": center(e), "instances": [name], "bodies": bodies, **_subject(name, ai, bi)})
    changes += _annotation_changes(before.get("annotations") or {}, after.get("annotations") or {}, ai, bi)
    for i, c in enumerate(changes, 1):
        c["id"] = f"A{i}"
        if c.get("moves"):
            c["text"] += " (moves " + ", ".join(c["moves"]) + ")"
    return changes


# --------------------------------------------------------------- the numbers
def _words(text: str) -> set[str]:
    return set(re.findall(r"[a-z0-9_]+", text.lower()))


def names_in(note: dict[str, Any]) -> set[str]:
    """The names a note gives: the words of its part and what (instances, joints and components are words)."""
    return _words(f"{note.get('part', '')} {note.get('what', '')}")


def _score(change: dict[str, Any], words: set[str]) -> tuple[int, int, int]:
    """How plainly a note names an assembly change: 3 its joint or fastener by name, 2 the instance it is about (a
    fastener's screw, the component added, removed or moved) or that instance's part or component, 1 another
    instance it involves (the plate a screw goes into names every screw in it, so it counts least), else 0; then
    how many of the screw's or component's names it gives, then how many names in all (a note naming the screw and
    its component beats one whose "set screw" happens to be the screw's name)."""
    about = {str(change.get(k) or "").lower() for k in ("subject", "source")} - {""}
    others = {i.lower() for i in change.get("instances", [])}
    named = ({change["name"].lower()} | about | others) & words
    level = 3 if change["name"].lower() in words else 2 if about & words else 1 if others & words else 0
    return level, len(about & words), len(named)


def _screw(change: dict[str, Any]) -> str | None:
    # The screw is side B of a fastener. Old revisions only stored its two sides.
    instances = change.get("instances") or []
    return change.get("screw") or (instances[1] if len(instances) > 1 else None)


def _named_note(change, notes, *, instances: bool = True):
    """A joint name beats a mention of its parts, and a screw beats the part its hole is in."""
    keys = [{change["name"].lower()}]
    screw = _screw(change) if change["kind"] == "fastener" else None
    if screw:
        keys.append({screw.lower()})
    if instances:
        keys.append({i.lower() for i in change.get("instances", [])})
    words = [_words(f"{n.get('part', '')} {n.get('what', '')}") for n in notes]
    return next((n for group in keys for n, names in zip(notes, words, strict=True) if group & names), None)


def number_changes(changes: list[dict[str, Any]], notes: list[dict[str, Any]], first: int) -> list[dict[str, Any]]:
    """Give each assembly change the number of the note that explains it: the agent's assembly notes are numbered
    from ``first`` (after the parts' notes, as the report numbers them). Each change takes the note that names it
    most plainly (``_score``: its joint, then the screw or component it is about, then any instance it involves;
    the first such note on a tie); the notes left then take the changes left in order, and a change no note
    explains gets "?". Returns the notes with their numbers and the changes each one explains."""
    numbered = [dict(c, n=first + i, changes=[]) for i, c in enumerate(notes)]
    words = [names_in(note) for note in numbered]
    for c in changes:
        c["pin"] = "?"
        scores = [_score(c, w) for w in words]
        if scores and max(scores)[0] > 0:
            note = numbered[scores.index(max(scores))]
            c["pin"] = note["n"]
            note["changes"].append(c["id"])
    idle = [note for note in numbered if not note["changes"]]
    for c in changes:
        if c["pin"] == "?" and idle:
            note = idle.pop(0)
            c["pin"] = note["n"]
            note["changes"].append(c["id"])
    return numbered


# ------------------------------------------------------------- the viewer's spec
def additions_only(revision: dict[str, Any]) -> bool:
    """Does this review add new parts without editing or moving anything already in the project?"""
    parts = revision.get("parts") or []
    changes = (revision.get("assembly") or {}).get("changes") or []
    return bool(parts) and all(p["status"] == "added" for p in parts) and all(c["change"] == "added" for c in changes)


def _rel(task_dir: Path, name: str | None) -> str | None:
    return str(task_dir / name) if name else None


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


def playback_context(assemblies, affected, ways):
    """Save the seat, approach and connections, even for a part that will be gone on reopen."""
    from .app.flyin import joint_side

    context = {}
    for side, asm in assemblies.items():
        if not asm or not asm.get("ok"):
            continue
        for inst in asm.get("instances", []):
            name = inst["name"]
            if name not in affected:
                continue
            joint = inst.get("placed_by")
            entry = context.setdefault(name, {})
            entry[side] = joint_side(asm, joint)
            direction = ways.get(joint) or ways.get(name)
            if direction:
                entry["direction"] = direction
            # Prefer the final connections. Departures retain the old ones.
            entry["joints"] = {
                j["name"]: j["name"] + " · " + _joint_text("added", j).removeprefix("+ ")
                for j in asm.get("joints", []) if name in _sides(j)
            }
            entry["constraints"] = {
                c["name"]: _annotation_text("constraint", "added", c, None).removeprefix("+ ")
                for c in (asm.get("annotations") or {}).get("constraints", [])
                if any(a[0] == name for a in c.get("anchors") or [])
            }
    for leader, riders in rearranged(assemblies["before"], assemblies["after"]).items():
        if riders and leader in context:
            context[leader]["riders"] = riders
    return context


def task_spec(task_dir: Path, task: dict[str, Any], rev: int | None = None) -> dict[str, Any]:
    """What the viewer needs to show a whole task's diff (``ViewerCore.set_diff`` with ``bodies``): each part the
    revision changed where the assembly puts it after the task (before it, for a deleted part), its added and
    removed material and its pins in part coordinates (``before_placement``: where it was, for Before); the instances the assembly added, removed or moved; the pins
    of the assembly's changes in world coordinates; ``hide``, the scene's instances the diff draws itself (the rest
    is dimmed); and ``groups``, every measured change with its matching note number."""
    from .tasks import diff_view

    revs = [r for r in task.get("revisions") or [] if rev is None or r["rev"] == rev]
    if not revs:
        raise ValueError(f"{task['id']} has no revision {rev}" if rev else f"{task['id']} has nothing proposed yet")
    r = revs[-1]
    new_only = additions_only(r)
    scene = r.get("scene") or {}
    versions = task.get("versions") or {}
    bodies: list[dict[str, Any]] = []
    hide: set[str] = set()
    hide_sources: set[str] = set()
    groups: list[dict[str, Any]] = []
    parts: list[dict[str, Any]] = []
    part_anchors: dict[str, list[float]] = {}
    word = {"added": "new", "deleted": "removed", "modified": "changed"}
    extra = []
    reasons = r.get("reasons", {})
    details = r.get("details", {})

    def describe(key, title):
        return f"{title} · {details[key]}" if details.get(key) else title
    for e in r.get("parts", []):
        diff = e.get("diff") or {}
        if not (diff.get("before") or diff.get("after")):
            what = e.get("what") or " · ".join(c["what"] for c in e.get("changes", []) if c.get("what"))
            extra.append((e.get("reason"), word[e["status"]], f"{e['name']} · {what or 'No build available'}"))
            continue
        view = diff_view(task_dir, e)
        vs = versions.get(e["name"])
        label = f"{e['name']} · {word[e['status']]}"
        if vs:
            label = f"{e['name']} v{vs[0] or '–'} → v{vs[1] or '–'}" if vs[0] else f"{e['name']} v{vs[1]}"
        side = scene.get("before" if e["status"] == "deleted" else "after") or {}
        insts = [n for n, i in side.items() if i.get("source") == e["name"]]
        base = dict(view, kind=e.get("kind", "part"), label=label)
        if not insts:
            bodies.append(dict(base, instance=None, placement=None))
            hide_sources.add(e["name"])
        was = scene.get("before") or {}
        for k, n in enumerate(insts):
            # Several placements can share one newly purchased source but serve different purposes.
            if e["status"] in ("added", "deleted"):
                base["reason"] = reasons.get("assembly:" + n) or view.get("reason")
            bodies.append(dict(base, instance=n, placement=side[n].get("placement"),
                               before_placement=(was.get(n) or {}).get("placement"),
                               label=label if k == 0 else None))
            if e["status"] in ("added", "deleted") and view["pins"]:
                part_anchors[n] = apply(side[n].get("placement"), view["pins"][0]["point"])
            hide.add(n)
        parts.append({"name": e["name"], "status": e["status"], "label": label, "kind": e.get("kind", "part")})
        groups += [dict(g, part=e["name"]) for g in view["groups"]]
    assembly = r.get("assembly") or {}
    notes = [n for n in assembly.get("notes") or [] if n.get("n") and n.get("what")]
    note_text = {n["n"]: n["what"] for n in notes}
    assembly_pins: dict[str | int, dict[str, Any]] = {}
    targets: dict[str | int, set[str | None]] = {}
    for c in assembly.get("changes") or []:
        for b in c.get("bodies", []):
            path = _rel(task_dir, b.get("file"))
            if not path:
                continue
            common = {"part": b.get("source"), "instance": b["instance"], "kind": b.get("item", "component"),
                      "brep_hash": b.get("brep_hash"), "box": b.get("box"),
                      "provenance": b.get("provenance") or {}, "pins": [], "label": None}
            if b["kind"] == "added":
                bodies.append(dict(common, after=path, added=path, reason=c.get("reason"), placement=b.get("placement")))
            elif b["kind"] == "removed":
                bodies.append(dict(common, before=path, removed=path, placement=b.get("placement")))
            else:  # moved: where it is now, and where it was (Before; in the overlay see-through red when far)
                bodies.append(dict(common, after=path, placement=b.get("placement")))
                if b.get("before_placement"):
                    bodies.append(dict(common, before=path, removed=path if b.get("far") else None,
                                       placement=b["before_placement"], ghost=True))
            hide.add(b["instance"])
        pin = c.get("pin", "?")
        if c["kind"] == "fastener":
            # Older tasks could match a fastener to a note naming only the host, before the screw's own note.
            named = _named_note(c, notes, instances=False)
            if named is not None:
                pin = named["n"]
            instance = _screw(c)
        else:
            instance = c["name"] if c["kind"] in ("component", "moved") else None
        point = part_anchors.get(instance) if c["kind"] == "fastener" else None
        point = point or c.get("point")
        if not point and c.get("instances"):
            name = c["instances"][-1]
            pose = (scene.get("after") or {}).get(name) or (scene.get("before") or {}).get(name)
            if pose:
                point = apply(pose.get("placement"), [0, 0, 0])
        if not point:
            extra.append((c.get("reason"), c["change"], c.get("detail") or c["text"]))
        elif pin != "?" or not new_only or c.get("reason"):
            side = "before" if c["change"] == "removed" else "after"
            source = ((scene.get(side) or {}).get(instance) or {}).get("source")
            key = c["id"] if pin == "?" else pin
            if c.get("reason"):
                key = (key, c["reason"])
            targets.setdefault(key, set()).add(source)
            p = assembly_pins.setdefault(key, {"label": str(pin), "point": point, "points": [],
                                              "unexplained": pin == "?", "text": note_text.get(pin, c["text"]),
                                              "side": "removed" if side == "before" else "added",
                                              "kinds": [], "subjects": [], "instances": []})
            if point not in p["points"]:
                p["points"].append(point)
            _note_change(p, c)
            p.setdefault("members", []).append(c)
            p["reason"] = p.get("reason") or c.get("reason")
            p["why"] = next((n.get("why") for n in notes if n["n"] == pin), None)
        groups.append({"id": c["id"], "pin": pin, "text": c["text"], "part": "assembly", "kind": c["change"]})
    for key, sources in targets.items():
        if len(sources) == 1 and None not in sources:
            assembly_pins[key]["part"] = next(iter(sources))
    # notes no change took (an instance added with its new part, say): listed too, framed on the instances they name
    numbered = {str(p["label"]) for p in assembly_pins.values()}
    numbered |= {str(c.get("n")) for e in r.get("parts", []) for c in e.get("changes", []) if c.get("n")}
    numbered |= {str(n) for e in r.get("parts", []) for n in e.get("explained_by") or []}
    names = set(scene.get("after") or {}) | set(scene.get("before") or {})
    loose = []
    for note in notes:
        if str(note["n"]) in numbered:
            continue
        named = sorted(n for n in names if n.lower() in names_in(note))
        new = [n for n in named if n not in (scene.get("before") or {})]
        gone = [n for n in named if n not in (scene.get("after") or {})]
        kind = "added" if new and not gone else "removed" if gone and not new else "changed"
        loose.append({"label": str(note["n"]), "text": note["what"], "reason": note.get("why"), "kind": kind, "subjects": new + gone,
                      "instances": named})
    # The assembly statements that place new parts or remove deleted ones are already
    # represented by their bodies. Keep the file fallback for edits with no solved change.
    placements = set(scene.get("after") or {}) ^ set(scene.get("before") or {})
    for f in r.get("files", []):
        path = f["path"]
        if path in r.get("other", []) or (path == "assembly.py" and not assembly.get("changes") and not (placements & hide)):
            extra.append((reasons.get(path), word[f["status"]], describe(path, path)))
    for maker in r.get("makers", []):
        key = "maker:" + maker["id"]
        extra.append((reasons.get(key), "added", describe(key, maker["name"])))
    for skill in r.get("skills", []):
        kind = {"add": "added", "remove": "removed"}.get(skill["action"], "changed")
        key = "skill:" + skill["name"]
        extra.append((reasons.get(key), kind, describe(key, skill["skill"])))
    # Fold a replaced mock into the bought instance. Keep the old shape and pose for
    # Before, but never let its removal claim the new part's slot or tint.
    removed = {b["instance"]: b for b in bodies if b.get("instance") and b.get("status") == "deleted"}
    for b in bodies:
        old = removed.get(b.get("instance"))
        if old and b.get("after") and old["part"] != b["part"]:
            b.update(before=old.get("before"), before_placement=old.get("placement"),
                     replaces=old["part"], status="added", removed=None, added=None, additions_only=False)
            old["replaced"] = True
            b["pins"] = [dict(p, side="added", kind="added") for p in b.get("pins", [])]
    bodies = [b for b in bodies if not b.get("replaced")]
    title = f"{task['id']} rev {r['rev']}"
    return {"task": task["id"], "rev": r["rev"], "title": title, "scope": "task", "bodies": bodies,
            "playback": r.get("playback", {}), "extra": extra, "summary": r.get("summary"), "additions_only": new_only,
            "welds": weld_paths(task_dir, r.get("welds")),
            "pins": list(assembly_pins.values()), "notes": loose,
            "hide": sorted(hide), "hide_sources": sorted(hide_sources), "groups": groups, "parts": parts}


KIND = {"added": "added", "removed": "removed"}  # anything else (moved, changed, mixed, a resized feature): changed


def change_kind(kind: str | None) -> str:
    """The colour class of a change: added, removed or changed."""
    return KIND.get(kind or "", "changed")


def group_kind(group: dict[str, Any]) -> str:
    """A part diff's change group as added, removed or changed (a resized or moved feature, or both kinds)."""
    feature = group.get("feature")
    return change_kind(feature.get("change") if feature else group.get("kind"))


def group_boxes(group: dict[str, Any], regions: dict[str, dict[str, Any]]) -> list[list[list[float]]]:
    """The boxes of a change group's regions, [lo, hi] in the part's coordinates: what a zoom onto it frames."""
    return [[list(regions[i]["min"]), list(regions[i]["max"])] for i in group.get("regions", [])
            if i in regions and regions[i].get("min") and regions[i].get("max")]


def _note_change(pin: dict[str, Any], c: dict[str, Any]) -> None:
    """Record on an assembly pin what one of its changes is and which instances it is about: the ones it added,
    removed or moved (``subjects``), and every instance it involves (a joint's two sides, a dimension's ends)."""
    pin["kinds"].append(change_kind(c.get("change")))
    subjects = [b["instance"] for b in c.get("bodies", [])] or ([c["subject"]] if c.get("subject") else [])
    if c["kind"] == "fastener" and c.get("screw"):
        subjects = [c["screw"]]
    for key, names in (("subjects", subjects), ("instances", c.get("instances") or [])):
        pin[key] += [n for n in names if n and n not in pin[key]]


def _label_key(label: str) -> tuple[int, float]:
    return (0, float(label)) if label.isdigit() else (1, 0.0)


def change_items(spec: dict[str, Any]) -> list[dict[str, Any]]:
    """One row per purpose with independently focusable children. Older diffs fall back to note numbers. Each row has ``key`` (the label, or ``?<n>``), ``label``, ``text`` (the note), ``kind`` (added, removed,
    changed, or unexplained), ``targets`` [{``body``: index into the spec's bodies, or None for world points;
    ``points``; ``boxes`` [[lo, hi]] in the body's own coordinates}], ``subjects`` (the instances it added, removed
    or moved: the viewer tints them) and ``instances`` (every instance it involves: the viewer frames the small
    ones), and ``bodies`` (the bodies whose added and removed material it shows)."""
    bodies = spec["bodies"] if "bodies" in spec else [spec]
    items: dict[str, dict[str, Any]] = {}

    purposes = {}

    def item(label: str, text: str, reason: str = "") -> dict[str, Any]:
        key = label if label != "?" else f"?{sum(k.startswith('?') for k in items) + 1}"
        if label == "?" and text:  # equal unexplained changes on several instances of one part: one row
            same = next((k for k, it in items.items() if k.startswith("?") and it["text"] == text), None)
            key = same or key
        if reason:
            if key in items and items[key].get("reason") != reason:
                key = f"{key}:{len(items)}"
            key = purposes.setdefault(reason, key)
        it = items.setdefault(key, {"key": key, "label": label, "text": "", "kinds": [], "targets": [],
                                    "subjects": [], "instances": [], "bodies": [], "children": [],
                                    "reason": reason})
        text = " ".join((text or "").split())
        if len(text) > len(it["text"]):  # the fullest wording of the note (the assembly's, over "New <part>")
            it["text"] = text
        return it

    def member(it, kind, text, *, name="", indices=(), targets=(), instances=(), notes=(), info=None):
        """Merge all evidence for one part within this purpose. Keep separate instances of a shared source."""
        body = bodies[indices[0]] if indices else info or {}
        children = it["children"]
        child = next((c for c in children if name and c["name"] == name), None)
        if child is None:
            child = {"name": name, "kind": kind, "text": text, "subjects": [name] if name else [],
                     "instances": list(instances), "targets": [], "bodies": [], "notes": [],
                     "provenance": body.get("provenance", {}), "brep_hash": body.get("brep_hash"),
                     "brep": body.get("after") or body.get("before"), "box": body.get("box")}
            children.append(child)
        elif kind in ("added", "removed") and child["kind"] == "changed":
            child.update(kind=kind, text=text)
        elif "→" in text and "→" not in child["text"] and child["kind"] == "changed":
            child["text"] = text
        for field, values in (("targets", targets), ("bodies", indices), ("notes", notes), ("instances", instances)):
            for value in values:
                if value is not None and value != "" and value not in child[field]:
                    child[field].append(value)
        return child

    for i, b in enumerate(bodies):
        pins = b.get("pins") or []
        if not pins and b.get("status"):
            kind = {"added": "added", "deleted": "removed"}.get(b["status"], "changed")
            pins = [{"label": "?", "text": b["part"], "point": None, "kind": kind}]
        for pin in pins:
            label = str(pin["label"])
            reason = pin.get("reason") or b.get("reason") or (b.get("why") or {}).get(label)
            it = item(label, pin.get("text", ""), reason)
            it["kinds"].append("added" if b.get("additions_only") else change_kind(pin.get("kind") or pin.get("side")))
            it["targets"].append({"body": i, "points": pin.get("points") or [pin["point"]],
                                  "boxes": pin.get("boxes") or []})
            if b.get("status"):
                name = b.get("instance") or b["part"]
                title = name if name == b["part"] else f"{name} ({b['part']})"
                kind = {"added": "added", "deleted": "removed"}.get(b["status"], "changed")
                fields = list(b.get("measurements", []))
                if b.get("replaces"):
                    fields = [f"replaces {b['replaces']}"]
                if kind == "changed" and pin.get("detail"):
                    fields.append(pin["detail"])
                if kind == "changed" and not fields:
                    fields.append(b.get("what") or "No dimensions or edit description recorded")
                target = it["targets"][-1]
                if b.get("box") and not target["boxes"]:
                    target["boxes"] = [b["box"]]
                note = pin.get("text")
                if note == b["part"] or (note and any(f.startswith(note) for f in fields)):
                    note = None
                description = b.get("what") if not pin.get("reason") or pin["reason"] == b.get("reason") else None
                member(it, kind, " · ".join([title, *fields]), indices=[i], targets=[target],
                       name=name, notes=[description, note, *fields])
            if i not in it["bodies"]:
                it["bodies"].append(i)
            if b.get("additions_only") and b.get("instance") and b["instance"] not in it["subjects"]:
                it["subjects"].append(b["instance"])
    for pin in spec.get("pins") or [] if "bodies" in spec else []:
        it = item(str(pin["label"]), pin.get("text", ""),
                  pin.get("reason") or pin.get("why"))
        for c in pin.get("members", []):
            names = c.get("instances") or []
            owner = c.get("screw") or c.get("subject") or c.get("placed")
            if not owner:
                # A constraint may only mention the ends. Prefer the part already in this
                # group, then the moving end, then the last end (usually away from ground).
                owner = next((m["name"] for m in it["children"] if m["name"] in names), None)
                owner = owner or next(iter(c.get("moves", [])), None) or (names[-1] if names else "")
            for part in dict.fromkeys([owner, *c.get("moves", [])]):
                indices = [i for i, b in enumerate(bodies) if part and b.get("instance") == part and not b.get("ghost")]
                body = bodies[indices[0]] if indices else {}
                if body.get("status") == "added" or (body.get("added") and not body.get("before")):
                    kind = "added"
                elif body.get("before") and not body.get("after"):
                    kind = "removed"
                else:
                    kind = "changed"
                target = {"body": None, "points": [c.get("point")], "boxes": []}
                if body.get("box"):
                    target = {"body": indices[0], "points": [], "boxes": [body["box"]]}
                detail = c.get("detail") or c["text"]
                if part != owner:
                    detail = c.get("placements", {}).get(part, detail)
                brief = detail.partition(" (moves ")[0].replace(" changed: ", " · ", 1)
                if part:
                    if "→" in brief:
                        brief = brief.split(" · ", 1)[-1].split(": ", 1)[-1]
                    elif c["kind"] == "dimension":
                        brief = brief.partition(c["name"])[2].strip()
                    else:
                        brief = kind.capitalize()
                    brief = f"{part} · {brief}"
                child = member(it, kind, brief, name=part, indices=indices, targets=[target],
                               instances=names if c["kind"] == "constraint" or not part else [],
                               info=c.get("parts", {}).get(part),
                               notes=[c.get("what"), pin.get("text"), detail, c.get("placements", {}).get(part)])
                if c["kind"] in ("joint", "fastener", "constraint"):
                    field = "constraints" if c["kind"] == "constraint" else "joints"
                    child.setdefault(field, {})[c["name"]] = c["text"]
        it["kinds"] += pin.get("kinds") or [change_kind(pin.get("side"))]
        it["targets"].append({"body": None, "points": pin.get("points") or [pin["point"]], "boxes": []})
        for key in ("subjects", "instances"):
            it[key] += [n for n in pin.get(key) or [] if n not in it[key]]
    for note in spec.get("notes") or []:
        it = item(str(note["label"]), note.get("text", ""), note.get("reason"))
        it["kinds"].append(note.get("kind", "changed"))
        for key in ("subjects", "instances"):
            it[key] += [n for n in note.get(key) or [] if n not in it[key]]
    for reason, kind, text in spec.get("extra", []):
        kind = "added" if kind == "new" else change_kind(kind)
        it = item("?", text, reason=reason)
        it["kinds"].append(kind)
        member(it, kind, text)
    # a moved or removed instance's own diff body carries its material: show it with the change
    for it in items.values():
        for i, b in enumerate(bodies):
            if b.get("instance") in it["subjects"] and i not in it["bodies"]:
                it["bodies"].append(i)
    out = []
    for it in sorted(items.values(), key=lambda it: _label_key(it["label"])):
        kinds = set(it.pop("kinds"))
        it["kind"] = next(iter(kinds)) if len(kinds) == 1 else "changed"
        if not it["reason"] and it["label"] == "?":
            it["kind"] = "unexplained"
        if it["children"] and not it["reason"]:
            it["reason"] = spec.get("summary") or "No purpose recorded for this earlier change."
        out.append(it)
    if purposes:
        for n, it in enumerate(out, 1):
            it["label"] = str(n)
    for it in out:
        for i, child in enumerate(it["children"]):
            saved = spec.get("playback", {}).get(child["name"], {})
            child.update(key=f"member:{it['key']}:{i}", label=it["label"], reason=it["reason"], playback=saved)
            for field in ("joints", "constraints"):
                edits = child.get(field, {})
                child[field] = list((saved.get(field, {}) | edits).values())
    return out


def load_spec(root: Path, task_id: str, rev: int | None = None) -> dict[str, Any]:
    """``task_spec`` for a task of the project at ``root`` read from its folder (no app needed: the render CLI)."""
    from .tasks import tasks_dir

    d = tasks_dir(Path(root)) / task_id
    try:
        task = json.loads((d / "task.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"no task {task_id!r}") from exc
    return task_spec(d, task, rev)

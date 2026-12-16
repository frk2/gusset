"""One fly-in for every zoom onto one thing (asked for by Faraz on 2026-12-10: "make this a common zoom method in
gusset so all zooms/fly in work the same way"): a part joining in the guided assembly (``app/incoming.py``), a
double-click on a model tree row (``MainWindow.focus_row``) and a click on one change of a diff
(``MainWindow.focus_change``).

Each frames the thing as close as a join does (its box with ``ROOM`` of its size around it, ``MARGIN`` of the view
to spare) and looks at a face of it isometrically (``iso_view``: the face's normal 54.7° from the line of sight, as a
cube's face in an iso view). Which face (``face_for``): the face of the joint that places it, from the side its part
comes in from, as it joined; else (a grounded part, a part held by ``at=``) its largest flat face, from the side the
camera is on; else (no flat face) across its thinnest extent. The shown bodies in its way from there
(``in_the_way``: a line of sight from it to the eye passes through them) turn see-through grey (``SEE_THROUGH``),
every shown body when that cannot be worked out, while the camera flies, and get their finish back when it ends (a
join: once the part is in; a tree row or a change: at the next click, or Esc).

The pure parts (boxes, the iso view, the points the lines of sight start from, the joint's sides) need no OCCT;
``plan`` and ``plan_on`` ask a ``ViewerCore`` for the camera and for what is in the way."""

from __future__ import annotations

import math
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

ROOM = 0.35  # the room around what a fly-in frames, a share of its size (the guided assembly's join: an iso view
# sees a box at its widest)
MARGIN = 0.08  # the view's edge to spare around that
SEE_THROUGH = 0.8  # how see-through the bodies in its way turn (asked for by Faraz on 2026-12-10)
WORLD_UP = (0.0, 0.0, 1.0)
GAP = 15.0  # the least gap between a part just off its place and its place (mm)

Box = tuple[tuple[float, float, float], tuple[float, float, float]]


# ------------------------------------------------------------------------------------------------------ boxes
def centre(box: Box) -> tuple[float, float, float]:
    return tuple((a + b) / 2 for a, b in zip(box[0], box[1], strict=True))  # type: ignore[return-value]


def size_of(box: Box) -> float:
    return math.dist(box[0], box[1])


def union(*boxes: Box | None) -> Box | None:
    real = [b for b in boxes if b is not None]
    if not real:
        return None
    return (tuple(min(b[0][i] for b in real) for i in range(3)),  # type: ignore[return-value]
            tuple(max(b[1][i] for b in real) for i in range(3)))


def shifted(box: Box, move: tuple[float, float, float]) -> Box:
    return (tuple(a + m for a, m in zip(box[0], move, strict=True)),  # type: ignore[return-value]
            tuple(a + m for a, m in zip(box[1], move, strict=True)))


def grown(box: Box, by: float) -> Box:
    return tuple(a - by for a in box[0]), tuple(a + by for a in box[1])  # type: ignore[return-value]


def within(box: Box, bounds: Box | None) -> Box:
    """``box`` cut to ``bounds`` (the room around a thing never reaches past the whole model); as it is when they do
    not meet or there are no bounds."""
    if bounds is None:
        return box
    lo = tuple(max(box[0][i], bounds[0][i]) for i in range(3))
    hi = tuple(min(box[1][i], bounds[1][i]) for i in range(3))
    return box if any(lo[i] > hi[i] for i in range(3)) else (lo, hi)  # type: ignore[return-value]


def as_box(bnd) -> Box | None:
    """An OCCT ``Bnd_Box`` as (lo, hi); a (lo, hi) as it is; None for none or a void box."""
    if bnd is None or isinstance(bnd, tuple):
        return bnd
    if bnd.IsVoid():
        return None
    lo, hi = bnd.CornerMin(), bnd.CornerMax()
    return (lo.X(), lo.Y(), lo.Z()), (hi.X(), hi.Y(), hi.Z())


# ------------------------------------------------------------------------------------------------------ vectors
def _unit(v: Iterable[float]) -> tuple[float, float, float] | None:
    v = tuple(float(x) for x in v)
    n = math.sqrt(sum(x * x for x in v))
    return tuple(x / n for x in v) if n > 1e-9 else None  # type: ignore[return-value]


def _dot(a: Iterable[float], b: Iterable[float]) -> float:
    return sum(x * y for x, y in zip(a, b, strict=True))


def _cross(a, b) -> tuple[float, float, float]:
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def facing(normal: Iterable[float], eye_now: Iterable[float]) -> tuple[float, float, float]:
    """A face's normal turned to the side the camera is on (``eye_now``: from the target toward the eye)."""
    n = _unit(normal) or WORLD_UP
    return n if _dot(n, eye_now) >= 0 else (-n[0], -n[1], -n[2])


def thinnest(box: Box) -> tuple[float, float, float]:
    """The world axis across a box's thinnest extent (a plate's normal, a level arm's up)."""
    extent = [box[1][i] - box[0][i] for i in range(3)]
    i = min(range(3), key=lambda k: (extent[k], -k))  # level things: up wins a tie
    return tuple(1.0 if k == i else 0.0 for k in range(3))  # type: ignore[return-value]


def approach_distance(final: Box) -> float:
    return max(1.2 * size_of(final), 2 * GAP)


def approach(final: Box, axis: Iterable[float] | None, rest: Box | None,
             toward: Iterable[float] | None = None, *, distance: float | None = None) -> tuple[float, float, float]:
    """Where a part hovers just before it joins: off its place toward ``toward`` when the way in is known (the
    agent's ``comes_from``, or where a re-arranged part was); else along the joint's axis (a
    face's normal, a shaft's axis), on the side away from the rest of the assembly; without an axis, straight out from
    the assembly. Returns the move from its place (its direction: the side the joint's face is seen from)."""
    fc = centre(final)
    d = approach_distance(final) if distance is None else distance
    known = _unit(toward) if toward is not None else None
    if known is not None:
        return tuple(x * d for x in known)  # type: ignore[return-value]
    n = _unit(axis) if axis is not None else None
    rc = centre(rest) if rest is not None else None
    if n is None:
        out = _unit(fc[i] - rc[i] for i in range(3)) if rc is not None else None
        n = out or (0.0, 0.0, 1.0)
        return tuple(x * d for x in n)  # type: ignore[return-value]
    if rc is not None:
        plus = math.dist([fc[i] + n[i] * d for i in range(3)], rc)
        minus = math.dist([fc[i] - n[i] * d for i in range(3)], rc)
        sign = 1.0 if plus >= minus - 1e-9 else -1.0
    else:
        sign = 1.0 if n[2] >= 0 else -1.0  # from above
    return tuple(sign * x * d for x in n)  # type: ignore[return-value]


def iso_view(normal: Iterable[float], eye_now: Iterable[float], up_now: Iterable[float] = WORLD_UP
             ) -> tuple[tuple[float, float, float], tuple[float, float, float]]:
    """The camera that looks at a face isometrically (asked for by Faraz on 2026-12-10, "always have the viewport iso
    to the jointing face"): its eye direction (from the face toward the eye) at the iso angle, 54.7°, from the face's
    ``normal`` (toward the side it is seen from), as a cube's face is in an isometric view, and its up. Around the
    normal it turns to the side the camera is now (``eye_now``, from the target toward the eye) and, for a face that
    is not level, keeps the world's up up (seen from above); a level face keeps the camera's heading."""
    n = _unit(normal) or WORLD_UP

    def flat(v: Iterable[float]) -> tuple[float, float, float] | None:
        v = tuple(v)
        k = _dot(v, n)
        return _unit(v[i] - k * n[i] for i in range(3))

    if abs(_dot(n, WORLD_UP)) < 0.9:  # a wall, a slope: up the face and across it toward the camera's side
        z = flat(WORLD_UP)
        t = _unit(_cross(n, z))
        side = 1.0 if _dot(t, eye_now) >= 0 else -1.0
        h = _unit(z[i] + side * t[i] for i in range(3))
    else:  # a floor or a ceiling: from the camera's side, or the iso view's
        h = flat(eye_now) or flat((1.0, -1.0, 0.0)) or flat((1.0, 0.0, 0.0))
    eye = _unit(n[i] + math.sqrt(2) * h[i] for i in range(3))
    up = WORLD_UP if abs(_dot(eye, WORLD_UP)) < 0.95 else (_unit(up_now) or (0.0, 1.0, 0.0))
    return eye, up  # type: ignore[return-value]


def sight_points(box: Box, steps: int = 3, inset: float = 0.1) -> list[tuple[float, float, float]]:
    """Points through a thing's box, a little in from its faces: the lines of sight to them find what is in its
    way."""
    lo, hi = box
    out = []
    for i in range(steps):
        for j in range(steps):
            for k in range(steps):
                f = [inset + (1 - 2 * inset) * (n / (steps - 1) if steps > 1 else 0.5) for n in (i, j, k)]
                out.append(tuple(lo[a] + f[a] * (hi[a] - lo[a]) for a in range(3)))
    return out  # type: ignore[return-value]


# ------------------------------------------------------------------------------------------------------ joints
def placing_joint(assembly: dict[str, Any] | None, instance: str) -> str | None:
    """The joint that places ``instance`` (``placed_by``), None when nothing joins it (ground, fixed, floating)."""
    inst = next((i for i in (assembly or {}).get("instances") or [] if i.get("name") == instance), {})
    by = inst.get("placed_by")
    joints = {j.get("name") for j in (assembly or {}).get("joints") or []}
    return by if by in joints else None


def joint_side(assembly: dict[str, Any] | None, joint: str | None) -> dict[str, Any] | None:
    """A joint's part that comes in and where it goes: ``instance`` (the one the joint places, else its side b, the
    side away from the ground), ``ref`` (the other side: its instance and the frame, face or edge it joins to), and
    the joint's world frame (``origin``, ``axis``). None for no such joint."""
    found = next((j for j in (assembly or {}).get("joints") or [] if j.get("name") == joint), None) if joint else None
    if found is None:
        return None
    a, b = found.get("a") or {}, found.get("b") or {}
    placed = {i.get("name"): i.get("placed_by") for i in (assembly or {}).get("instances") or []}
    mover, ref = (a, b) if placed.get(a.get("instance")) == joint != placed.get(b.get("instance")) else (b, a)
    world = found.get("world") or {}
    return {"joint": joint, "instance": mover.get("instance"), "ref": ref, "origin": world.get("origin"),
            "axis": world.get("z")}


# ------------------------------------------------------------------------------------------------------ the way in
# The way a part comes in as it joins is the agent's to say (asked for by Faraz on 2026-12-10: "ask the agent to
# understand the part and give you this direction instead of codifying it"): a joint tool's ``comes_from``, kept with
# the task (``tasks.note_way``), never in a file. Without one, ``approach``'s own rule.
NAMED_WAYS = {"+x": (1.0, 0.0, 0.0), "-x": (-1.0, 0.0, 0.0), "+y": (0.0, 1.0, 0.0), "-y": (0.0, -1.0, 0.0),
              "+z": (0.0, 0.0, 1.0), "-z": (0.0, 0.0, -1.0), "above": (0.0, 0.0, 1.0), "below": (0.0, 0.0, -1.0)}


def parse_way(value: Any) -> tuple[float, float, float] | None:
    """A ``comes_from``: a world direction [x, y, z] (from the part's place toward where it comes from) or one of
    ``NAMED_WAYS`` ("+x", "x", "-z", "above", "below"), as a unit vector; None for none. Raises ValueError for anything
    else, with what it takes."""
    if value is None or value == "" or value == []:
        return None
    if isinstance(value, str):
        key = value.strip().lower()
        key = key if key[:1] in "+-" or key in NAMED_WAYS else f"+{key}"
        if key in NAMED_WAYS:
            return NAMED_WAYS[key]
    elif isinstance(value, (list, tuple)) and len(value) == 3 \
            and all(isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x) for x in value):
        way = _unit(value)
        if way is not None:
            return way
    raise ValueError(f"comes_from must be a world direction [x, y, z] (not zero) or one of {', '.join(NAMED_WAYS)}; "
                     f"got {value!r}")


# ------------------------------------------------------------------------------------------------------ with a view
@dataclass
class FlyIn:
    """Where a fly-in goes: the ``camera`` it ends at, the shown bodies ``in_the_way`` of what it frames from there,
    and the face it is iso to (``normal``, and ``face`` in words: "joint", "largest flat face", "thinnest side")."""

    camera: Any
    in_the_way: list[str] = field(default_factory=list)
    normal: tuple[float, float, float] = WORLD_UP
    face: str = ""


def eye_of(core) -> tuple[tuple[float, float, float], tuple[float, float, float]]:
    """The view's direction from its target toward its eye, and its up."""
    cam = core.view.Camera()
    d, up = cam.Direction(), cam.Up()
    return (-d.X(), -d.Y(), -d.Z()), (up.X(), up.Y(), up.Z())


def in_the_way(core, camera, points: Iterable[Iterable[float]], skip: Iterable[str] = ()) -> list[str]:
    """The shown bodies but ``skip`` between ``camera`` and any of ``points``; every one of them when OCCT cannot cut
    one with a line (asked for by Faraz on 2026-12-10: "if it's hard to figure out what parts would be occluding,
    make everything someway transparent")."""
    skip = set(skip)
    try:
        return core.occluders(camera, [tuple(float(x) for x in p) for p in points], skip)
    except Exception:  # noqa: BLE001 - a body OCCT cannot cut with a line: all of them
        return [n for n, ais in core.ais.items() if n not in skip and core.context.IsDisplayed(ais)]


def fade(core, names: Iterable[str], k: float) -> None:
    """The bodies in a fly-in's way, a fraction ``k`` (eased) of the way to see-through as the camera flies; in
    tenths, so only a tenth's step restyles them. Not drawn: the camera's next frame draws it."""
    names = list(names)
    amount = round(SEE_THROUGH * min(max(k, 0.0), 1.0), 1)
    if not names or amount <= 0.0 or all(core.guide_faded.get(n) == amount for n in names):
        return
    core.set_see_through({n: amount for n in names}, redraw=False)


def plan(core, subject: Box, normal: Iterable[float], around: Iterable[Box | None] = (), skip: Iterable[str] = (),
         points: Iterable[Iterable[float]] | None = None, face: str = "", aim=None) -> FlyIn:
    """The fly-in onto ``subject`` (a world box): framed with ``around`` (more boxes to see: a joint's target face, a
    part just off its place) and ``ROOM`` of the subject's size, but not past the whole model, iso to the face with ``normal``; what is in its way
    (the lines of sight from ``points``, by default through the subject) but ``skip``. ``aim`` (camera -> camera)
    frames it otherwise from that direction: a join centres its joint (``ViewerCore.centred_on``)."""
    eye_now, up_now = eye_of(core)
    seen = union(subject, *around)
    # room around it, never past the whole model (a part that is most of it is framed as the model is, not smaller)
    near = union(within(grown(seen, ROOM * size_of(subject)), core.box_of()), seen)
    camera = core.camera_for(near, margin=MARGIN, eye=iso_view(normal, eye_now, up_now))
    if aim is not None:
        camera = aim(camera)
    sights = list(points) if points is not None else sight_points(subject)
    n = _unit(normal) or WORLD_UP
    return FlyIn(camera, in_the_way(core, camera, sights, skip), n, face)


def face_for(core, assembly: dict[str, Any] | None, names: list[str], joint: str | None = None
             ) -> dict[str, Any]:
    """Which face a fly-in onto ``names`` (instances) is iso to, and what else it frames:

    - ``joint`` (a joint row), or the joint that places the first of ``names`` that one places: the face it joins,
      seen from the side its part comes in from (``approach``, as the guided assembly showed it joining), framed
      with the part (``own``) and its target face or edge (``around``);
    - else the largest flat face of ``names``, from the camera's side;
    - else (nothing flat) across their thinnest extent, from the camera's side.

    Returns ``normal``, ``face`` (in words), ``own`` (the box to frame), ``around``, ``points`` (where its lines of
    sight start) and ``keep`` (never in its own way)."""
    eye_now, _up = eye_of(core)
    side = joint_side(assembly, joint) if joint else None
    if side is None and not joint:
        side = next((s for s in (joint_side(assembly, placing_joint(assembly, n)) for n in names) if s), None)
    if side is not None and side.get("instance") in core.items:
        mover = side["instance"]
        own = core.box_of([mover])
        if own is not None:
            rest = core.box_of(skip={mover})
            move = approach(own, side.get("axis"), rest)
            mark = core.target_box(side.get("ref"), side.get("origin"), size_of(own))
            points = sight_points(own) + ([tuple(side["origin"])] if side.get("origin") is not None else [])
            other = (side.get("ref") or {}).get("instance")
            return {"normal": _unit(move) or WORLD_UP, "face": "joint", "own": own, "around": [mark],
                    "points": points, "keep": {mover, *([other] if joint and other else [])}}
    own = core.box_of(names) if names else None
    flat = core.flat_face(names) if names else None
    if flat is not None:
        normal, face = flat, "largest flat face"
    elif own is not None:
        normal, face = thinnest(own), "thinnest side"
    else:
        normal, face = WORLD_UP, "top"
    return {"normal": facing(normal, eye_now), "face": face, "own": own, "around": [], "points": None,
            "keep": set(names)}


def plan_on(core, assembly: dict[str, Any] | None, names: list[str], subject: Box | None = None,
            joint: str | None = None) -> FlyIn | None:
    """The fly-in onto instances ``names`` (a tree row's part or joint, a change's), or onto ``subject`` (a world
    box: a dimension, a change's material) on them, iso to the face ``face_for`` chooses. None when none of it is
    shown."""
    names = [n for n in names if n in core.items]
    chosen = face_for(core, assembly, names, joint)
    box = subject if subject is not None else chosen["own"]
    if box is None:
        return None
    points = chosen["points"] if subject is None else None
    if points is None:
        points = sight_points(box)
    return plan(core, box, chosen["normal"], around=chosen["around"] if subject is None else (),
                skip=chosen["keep"] | set(names), points=points, face=chosen["face"])

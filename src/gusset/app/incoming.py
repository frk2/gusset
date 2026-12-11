"""The guided assembly: a task agent's parts join the assembly one at a time (asked for by Faraz on 2026-12-09;
decided the same day, Scratchpad mockup "Guided assembly — mockup", answers A, A, A). It replaces #163's Incoming row.

While the viewport previews an open task, each part its agent adds takes its turn, like an assembly guide. It hovers
beside the assembly in a bubble with its plain-English name and what it does (a tool's ``title`` and ``use``, kept with
the task; without them its name or description, never a bare part number). When a joint, a constraint or a position
places it, the camera flies in to the joint's target (a face lit, a ring where its frame lands), the part flies from
where it hovered to just off its place, slides slowly into it and pulses, and the view zooms out to the whole assembly
before the next part's turn. A mock locked down to a bought part (asked for by Faraz on 2026-12-10, "replace the
McMaster part") is such a join: the bought part flies into the mock's place. While a part joins (asked for by Faraz on
2026-12-10), the camera looks at the face it joins isometrically, from the side it comes from (``iso_view``), and the
parts in its way, there or just off its place, turn see-through until it is in. A part the agent adds while another
plays waits for its turn, not shown. Every rebuild pulses what it changed, and a line in the viewport's top-left corner
says what the agent did.

All of it is drawn only: nothing here changes a file. The pure parts (which parts wait, the timeline, the approach,
where the bubble goes, the ticker's words) need no OCCT; ``GuideOverlay`` draws the bubble and the ticker.
"""

from __future__ import annotations

import math
import re
import time
from collections.abc import Iterable
from typing import Any

# the tools that add a part: they take its ``title`` and ``use`` (the controller keeps them with the task)
# (and a bought component's STEP: it hovers beside the assembly until a joint or a mock's lock-down places it)
USE_TOOLS = frozenset({"new_part", "add_component", "place", "new_mock", "import_part_step", "vendor_fetch_cad",
                       "import_step"})
ARRIVE_MS = 1200  # a new part dropping in beside the assembly, the camera taking it in
# a part joining: the camera zooms in where it goes, it hovers just off its place, slides in, lands, the view zooms out
JOIN_PHASES = (("zoom", 1400), ("hold", 800), ("join", 2400), ("landed", 800), ("out", 1400))
STILL_MS = 3000  # reduced motion: how long a joined part's bubble stays
PULSE_MS = 700  # a changed part's accent outline
FRAME_MS = 33  # a hovering part's bob: one frame
BOB_MS = 1800  # its period
BOB_FOR_MS = 15000  # it bobs this long, then rests
TICKER_MS = 6000  # how long a ticker line stays
TICKER_LINES = 3
BUBBLE_PX = 200  # the bubble's text wraps at this width (logical pixels)
GAP = 15.0  # the least gap between a hovering part and the assembly (mm)
SEE_THROUGH = 0.8  # how see-through the bodies in a joining part's way turn (asked for by Faraz on 2026-12-10)
WORLD_UP = (0.0, 0.0, 1.0)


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


# ------------------------------------------------------------------------------------------------ what waits
def sources_of(assembly: dict[str, Any] | None) -> dict[str, str]:
    """An assembly's instances: name -> the part or component it is an instance of."""
    return {i["name"]: i.get("source") or i["name"] for i in ((assembly or {}).get("instances") or [])}


def is_new(inst: dict[str, Any], before: dict[str, str]) -> bool:
    """An instance the task added: one the project does not have, or one whose part or component it replaced (a mock
    locked down to a bought part, a part removed and added again under the same name)."""
    return before.get(inst["name"]) != (inst.get("source") or inst["name"])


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
    if not use and prov.get("kind") == "bought" and prov.get("part_number"):
        use = f"{_vendor_name(prov.get('vendor') or '')} {prov['part_number']}".strip()
    return {"title": title, "use": use}


def target_words(title: str, ref: dict[str, Any] | None) -> str:
    """The joint's target in words: the other part's title, and its frame, datum or reference by name ("Swing arm
    bracket: swingarm pivot axis"); a face or an edge says only the part."""
    ref = ref or {}
    entity = ""
    if ref.get("kind") in ("frame", "reference") and "·" in str(ref.get("label") or ""):
        entity = humanize(str(ref["label"]).split("·", 1)[1]).lower()
    return f"{title}: {entity}" if title and entity else title


def join_words(to: str, replaces: str = "") -> tuple[str, str]:
    """The bubble's last line while a part joins, and once it is in: where it goes, or what it takes the place of."""
    if replaces:
        return f"→ in place of {replaces}", f"✓ Replaced {replaces}"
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
Box = tuple[tuple[float, float, float], tuple[float, float, float]]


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


def _unit(v: Iterable[float]) -> tuple[float, float, float] | None:
    v = tuple(float(x) for x in v)
    n = math.sqrt(sum(x * x for x in v))
    return tuple(x / n for x in v) if n > 1e-9 else None  # type: ignore[return-value]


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


def approach(final: Box, axis: Iterable[float] | None, rest: Box | None) -> tuple[float, float, float]:
    """Where a part hovers just before it joins: off its place along the joint's axis (a face's normal, a shaft's
    axis), on the side away from the rest of the assembly; without an axis, straight out from the assembly.
    Returns the move from its place."""
    fc = centre(final)
    d = max(1.2 * size_of(final), 2 * GAP)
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


def _dot(a: Iterable[float], b: Iterable[float]) -> float:
    return sum(x * y for x, y in zip(a, b, strict=True))


def _cross(a, b) -> tuple[float, float, float]:
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def iso_view(normal: Iterable[float], eye_now: Iterable[float], up_now: Iterable[float] = WORLD_UP
             ) -> tuple[tuple[float, float, float], tuple[float, float, float]]:
    """The camera that looks at a joint face isometrically (asked for by Faraz on 2026-12-10, "always have the viewport
    iso to the jointing face"): its eye direction (from the face toward the eye) at the iso angle, 54.7°, from the face's
    ``normal`` (toward the side the part comes from), as a cube's face is in an isometric view, and its up. Around the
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
    """Points through a part's box, a little in from its faces: the lines of sight to them find what is in its way."""
    lo, hi = box
    out = []
    for i in range(steps):
        for j in range(steps):
            for k in range(steps):
                f = [inset + (1 - 2 * inset) * (n / (steps - 1) if steps > 1 else 0.5) for n in (i, j, k)]
                out.append(tuple(lo[a] + f[a] * (hi[a] - lo[a]) for a in range(3)))
    return out  # type: ignore[return-value]


def bubble_place(part: tuple[float, float, float, float], size: tuple[float, float], view: tuple[float, float],
                 side: str | None = None, gap: float = 28.0, margin: float = 10.0,
                 away: tuple[float, float] | None = None, top: float | None = None
                 ) -> tuple[tuple[float, float], str, tuple[float, float]]:
    """Where the bubble goes beside the part's box on screen (``part``: x0, y0, x1, y1). ``away``: a screen point it
    should not cover (where the part goes, or the rest of the assembly): the side facing away from it comes first,
    then the sides across, left and right before above and below; it keeps the side it had (``side``) while that
    fits. ``top``: the least y it may start at (the ticker is above). Returns its top-left
    corner, the side, and where its leader meets the part."""
    x0, y0, x1, y1 = part
    top = margin if top is None else max(top, margin)
    w, h = size
    width, height = view
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    spots = {"left": (x0 - gap - w, cy - h / 2), "right": (x1 + gap, cy - h / 2),
             "above": (cx - w / 2, y0 - gap - h), "below": (cx - w / 2, y1 + gap)}

    def fits(spot: tuple[float, float]) -> bool:
        x, y = spot
        return x >= margin and y >= top and x + w <= width - margin and y + h <= height - margin

    ax, ay = (cx - away[0], cy - away[1]) if away is not None else (cx - width / 2, 0.0)
    n = math.hypot(ax, ay)
    ax, ay = (ax / n, ay / n) if n > 1e-6 else (0.0, 0.0)
    facing = {"left": -ax, "right": ax, "above": -ay, "below": ay}  # 1: away from the point, -1: toward it
    order = sorted(spots, key=lambda k: -(facing[k] + (0.05 if k in ("left", "right") else 0.0)))
    if side in spots:  # kept through a turn while it fits: a bubble that jumps sides is hard to follow
        order = [side] + [k for k in order if k != side]
    chosen = next((k for k in order if fits(spots[k])), order[0])
    x, y = spots[chosen]
    x = min(max(x, margin), max(margin, width - w - margin))
    y = min(max(y, top), max(top, height - h - margin))
    inset = 0.18
    anchor = {"left": (x0 + inset * (x1 - x0), cy), "right": (x1 - inset * (x1 - x0), cy),
              "above": (cx, y0 + inset * (y1 - y0)), "below": (cx, y1 - inset * (y1 - y0))}[chosen]
    return (x, y), chosen, anchor


# ------------------------------------------------------------------------------------------------ drawing
class GuideOverlay:
    """The part's bubble (its step, title, use and where it goes, a leader to the part) and the ticker (the agent's
    last changes in the top-left corner): one non-pickable 2D structure in OCCT's TopOSD layer, so screenshots and the
    agent's renders of the live view show them too. ``update`` projects the part's box again for each frame."""

    def __init__(self, manager):
        self.manager = manager
        self.structure = None
        self.bubble: dict[str, Any] | None = None  # {"step", "title", "use", "to", "done", "corners", "avoid"}
        self.ticker: list[str] = []  # newest last
        self.side: str | None = None  # where the bubble sits beside the part: it keeps it while it fits
        self._drawn: Any = None

    def set_bubble(self, bubble: dict[str, Any] | None) -> None:
        if bubble is None or self.bubble is None or bubble.get("title") != self.bubble.get("title"):
            self.side = None
        self.bubble = dict(bubble) if bubble is not None else None

    def set_ticker(self, lines: list[str]) -> None:
        self.ticker = list(lines)

    @property
    def active(self) -> bool:
        return bool(self.bubble or self.ticker)

    def clear(self) -> None:
        self.bubble, self.ticker, self.side = None, [], None
        self._drawn = None
        if self.structure is not None:
            self.structure.Clear()
            self.structure.Erase()

    def _structure(self):
        from OCP.Aspect import Aspect_TOTP_LEFT_UPPER
        from OCP.Graphic3d import (
            Graphic3d_Structure,
            Graphic3d_TMF_2d,
            Graphic3d_TransformPers,
            Graphic3d_ZLayerId_TopOSD,
        )

        if self.structure is None:
            self.structure = Graphic3d_Structure(self.manager)
            self.structure.SetMutable(True)
            self.structure.SetZLayer(Graphic3d_ZLayerId_TopOSD)
            self.structure.SetTransformPersistence(Graphic3d_TransformPers(Graphic3d_TMF_2d, Aspect_TOTP_LEFT_UPPER))
        return self.structure

    def layout(self, camera, width: int, height: int, scale: float) -> dict[str, Any] | None:
        """The bubble on screen: its box, lines, leader and sizes; None when it has no part to point at."""
        from .diff_callouts import _width, wrap_caption

        b = self.bubble
        if not b or not b.get("corners"):
            return None
        pts = []
        for xyz in b["corners"]:
            p = camera.Project(_pnt(xyz))
            pts.append(((p.X() + 1) * width / 2, (1 - p.Y()) * height / 2))
        part = (min(p[0] for p in pts), min(p[1] for p in pts), max(p[0] for p in pts), max(p[1] for p in pts))
        title_size, use_size, to_size = max(12, round(14 * scale)), max(11, round(12.5 * scale)), max(11, round(12 * scale))
        pad, chip = 11 * scale, 10 * scale
        uses = wrap_caption(b.get("use") or "", use_size, BUBBLE_PX * scale)[:3] if b.get("use") else ()
        to = b.get("to") or ""
        w = max([_width(b["title"], title_size) + 2 * chip + 8 * scale] + [_width(u, use_size) for u in uses]
                + [_width(to, to_size)] + [150 * scale]) + 2 * pad
        h = 2 * pad + max(title_size, 2 * chip) + len(uses) * (use_size + 5 * scale) + (to_size + 9 * scale if to else 0)
        away = None
        pc = ((part[0] + part[2]) / 2, (part[1] + part[3]) / 2)
        for xyz in b.get("avoid") or ():  # the first that is not where the part is
            p = camera.Project(_pnt(xyz))
            at = ((p.X() + 1) * width / 2, (1 - p.Y()) * height / 2)
            if math.dist(at, pc) > 20 * scale:
                away = at
                break
        lines = min(len(self.ticker), TICKER_LINES)  # the ticker's band in the top-left corner
        top = 12 * scale + lines * (max(11, round(12.5 * scale)) + 14 * scale) + 6 * scale if lines else None
        (x, y), side, anchor = bubble_place(part, (w, h), (width, height), self.side, gap=24 * scale,
                                            margin=10 * scale, away=away, top=top)
        if self.side is None:
            self.side = side  # kept as the turn's side; a frame where it does not fit uses another, then back
        return {"x": x, "y": y, "w": w, "h": h, "anchor": anchor, "side": side, "uses": uses, "to": to,
                "sizes": (title_size, use_size, to_size), "pad": pad, "chip": chip}

    def update(self, camera, width: int, height: int, scale: float, hide_bubble: bool = False) -> None:
        box = None if hide_bubble else self.layout(camera, width, height, scale)
        key = (box and (round(box["x"]), round(box["y"]), round(box["w"]), round(box["h"]),
                        round(box["anchor"][0]), round(box["anchor"][1]), self.bubble.get("title"),
                        self.bubble.get("use"), box["to"], self.bubble.get("step"), self.bubble.get("done")),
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

        from .diff_callouts import FONT, _box, _circle, _fill, _ink, _polygon, _width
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
        if rect is not None:  # the leader first: the card sits over its end
            ax, ay = box["anchor"]
            end = QPointF(min(max(ax, rect.left()), rect.right()), min(max(ay, rect.top()), rect.bottom()))
            tip = QPointF(ax, ay)
            dx, dy = tip.x() - end.x(), tip.y() - end.y()
            length = math.hypot(dx, dy)
            lead = _fill(structure, accent)
            if length > 1:
                nx, ny = -dy / length * 0.9 * scale, dx / length * 0.9 * scale
                _polygon(lead, [QPointF(end.x() + nx, end.y() + ny), QPointF(tip.x() + nx, tip.y() + ny),
                                QPointF(tip.x() - nx, tip.y() - ny), QPointF(end.x() - nx, end.y() - ny)])
            _circle(lead, tip, 4.5 * scale, steps=20)
            ring = _fill(structure, CURRENT.surface)
            _circle(ring, tip, 2 * scale, steps=16)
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
            title_size, use_size, to_size = box["sizes"]
            pad, chip = box["pad"], box["chip"]
            row = rect.top() + pad + max(title_size, 2 * chip) / 2
            centre_ = QPointF(rect.left() + pad + chip, row)
            dots.setdefault(accent, []).append((centre_, chip))
            mark = "✓" if self.bubble.get("done") else str(self.bubble.get("step") or "")
            text(mark, centre_.x(), centre_.y(), max(10, round(11.5 * scale)), CURRENT.on_accent, True, True)
            text(self.bubble["title"], rect.left() + pad + 2 * chip + 8 * scale, row, title_size, CURRENT.text, True)
            y = row + max(title_size, 2 * chip) / 2 + 5 * scale
            for line in box["uses"]:
                text(line, rect.left() + pad, y + use_size / 2, use_size, CURRENT.mute)
                y += use_size + 5 * scale
            if box["to"]:
                text(box["to"], rect.left() + pad, y + 4 * scale + to_size / 2, to_size, accent, True)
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
        self.queue: list[dict[str, Any]] = []  # turns waiting: {"kind": "arrive" | "join", "name", "task"}
        self.step: dict[str, Any] | None = None  # the turn playing
        self.hover: dict[str, Any] | None = None  # the part that arrived and waits for its joint
        self.anim = None
        self.landed: set[str] = set()  # what a joint placed in the last build shown (its turn joins it)
        self.ticker: list[tuple[float, str, str]] = []  # (when, task, line)
        self._live = False
        self._shown: dict[str, Any] = {}  # what the build before this one showed: name -> (shape, placement, source, kind)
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

    def _names(self) -> list[str]:
        out = [q["name"] for q in self.queue]
        if self.step is not None:
            out.append(self.step["name"])
        if self.hover is not None:
            out.append(self.hover["name"])
        return out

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
        self.queue = [q for q in self.queue if q["name"] in names]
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
        for inst in asm.get("instances") or []:
            n = inst["name"]
            if not is_new(inst, before) or n in unheld or not inst.get("placement"):
                continue
            if self.step is not None and self.step["name"] == n and self.step["kind"] == "join":
                continue
            if any(q["name"] == n and q["kind"] == "join" for q in self.queue):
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
        drawn: dict[str, Any] = {q["name"]: None for q in self.queue
                                 if not (self.step is not None and q["name"] == self.step["name"])}
        if self.hover is not None:
            drawn[self.hover["name"]] = self.hover["now"]
        if self.step is not None and self.step.get("now") is not None:
            drawn[self.step["name"]] = self.step["now"]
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
        self._last = {n: (i.shape, _trsf_key(core.placed(n)), i.source, (i.provenance or {}).get("kind"))
                      for n, i in core.items.items()}  # those waiting their turn too: the queue holds them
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
        core.guide_overlay.side = None  # each turn picks its bubble's side afresh, then keeps it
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
        plate: pivot axis"), and the joint's world frame (``origin``, ``axis``); empty without a joint."""
        asm = self._event.get("assembly") or {}
        inst = next((i for i in asm.get("instances") or [] if i["name"] == name), {})
        joint = next((j for j in asm.get("joints") or [] if j.get("name") == inst.get("placed_by")), None)
        if not joint:
            return {}
        a, b = joint.get("a") or {}, joint.get("b") or {}
        ref = a if b.get("instance") == name else b
        other = ref.get("instance")
        world = joint.get("world") or {}
        return {"words": target_words(self._words(other)["title"] if other else "", ref), "ref": ref,
                "origin": world.get("origin"), "axis": world.get("z")}

    def _replaced_words(self, replaces: dict[str, Any] | None) -> str:
        """What a part took the place of, in words ("the Pivot washer mock"); empty when it replaced nothing."""
        if not replaces:
            return ""
        what = humanize(replaces.get("source") or "")
        return f"the {what} mock" if replaces.get("kind") == "mock" else what

    def _bubble(self, name: str, to: str, done: bool, trsf, box: Box, avoid: Iterable[Any] = ()) -> dict[str, Any]:
        """The part's bubble; ``avoid``: world points it should not cover, the first not at the part counting."""
        words = self._words(name)
        return {"step": self._number(name), "title": words["title"], "use": words["use"], "to": to, "done": done,
                "corners": _corners(box, trsf), "avoid": [a for a in avoid if a is not None]}

    def _camera(self, step: dict[str, Any], start, end, t: float):
        """The camera a fraction ``t`` of a glide, unless the user took the camera during this turn."""
        from .viewer import blend_cameras

        if self.w.viewer.took_camera != step["took"] or start is None or end is None:
            return None
        cam = self.core.camera()
        blend_cameras(start, end, smooth(t), cam)
        return cam

    def _eye(self) -> tuple[float, float, float]:
        """The direction from the view's target toward its eye."""
        d = self.core.view.Camera().Direction()
        return (-d.X(), -d.Y(), -d.Z())

    def _up(self) -> tuple[float, float, float]:
        up = self.core.view.Camera().Up()
        return (up.X(), up.Y(), up.Z())

    def _in_the_way(self, camera, own: Box | None, off: Box | None, origin, name: str) -> list[str]:
        """The shown bodies between ``camera`` and a joining part, at its place (``own``) and just off it (``off``),
        and its joint's origin; every other shown body when that cannot be worked out (asked for by Faraz on
        2026-12-10: "if it's hard to figure out what parts would be occluding, make everything someway transparent")."""
        core = self.core
        skip = set(self._names()) | {name}
        points = [p for b in (own, off) if b is not None for p in sight_points(b)]
        if origin is not None:
            points.append(tuple(float(x) for x in origin))
        try:
            return core.occluders(camera, points, skip)
        except Exception:  # noqa: BLE001 - a body OCCT cannot cut with a line: all of them
            return [n for n, ais in core.ais.items() if n not in skip and core.context.IsDisplayed(ais)]

    def _fade(self, names: list[str], t: float) -> None:
        """The bodies in the way, a fraction ``t`` of the way to see-through (in tenths: each step redraws them)."""
        if not names:
            return
        amount = round(SEE_THROUGH * smooth(t), 1)
        if amount <= 0.0 or all(self.core.guide_faded.get(n) == amount for n in names):
            return
        self.core.set_see_through({n: amount for n in names}, redraw=False)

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
                      "since": time.monotonic(), "avoid": [centre(rest)] if rest is not None else []}
        if not animate:
            core.reveal(name, hover)
            core.set_bubble(self._bubble(name, words_to, False, hover, step["box"], self.hover["avoid"]), redraw=False)
            self._next() if self.queue else self._show_hover()
            return
        self.hover["avoid"] = [centre(rest)] if rest is not None else []
        at = core.box_of([name], at={name: hover})
        r = _unit(self._right()) or (1.0, 0.0, 0.0)
        room = 0.35 * size_of(union(rest, at))  # beside the part, for its bubble
        cam0 = core.camera()
        cam1 = core.camera_for(union(rest, at, shifted(at, tuple(room * x for x in r))), margin=0.12)
        core.set_bubble(self._bubble(name, words_to, False, hover, step["box"], self.hover["avoid"]), redraw=False)
        core.pick_bubble_side(cam1)  # where it hovers, as the turn ends
        core.reveal(name, _moved(hover, (0, 0, lift)))

        def frame(ms: float) -> None:
            if self.hover is None or self.hover["name"] != name:
                return  # an instance of it came while it dropped in (an imported STEP, then add_component): it went
            k = ease_out(ms / ARRIVE_MS)
            now = _moved(hover, (0, 0, lift * (1 - k)))
            self.hover["now"] = now
            core.set_bubble(self._bubble(name, words_to, False, now, step["box"], self.hover["avoid"]), redraw=False)
            core.guide_frame(self._camera(step, cam0, cam1, ms / ARRIVE_MS), {name: now})

        def done() -> None:
            if self.hover is not None and self.hover["name"] == name:
                self.hover["since"] = time.monotonic()
            self._next()

        self._play(ARRIVE_MS, frame, done)

    def _join(self, step: dict[str, Any], animate: bool) -> None:
        """A placed part: zoom in where it goes, hover just off its place, slide in, land, zoom out."""
        core, name = self.core, step["name"]
        sources = {i.name: i.source for i in self._event.get("scene") or []}
        final = core.placed(name)
        start = None
        h = self.hover
        if h is not None and h["name"] in (name, sources.get(name)):
            start = h["now"]  # it flies from where it hovered (a bought STEP hovers as its component)
            self._bob_timer.stop()
            self.hover = None
            if h["name"] != name:  # its component, now the instance's: no more drawn on its own
                core.release(h["name"])
        target = self._target(name)
        axis = target.get("axis")
        to_words, done_words = join_words(target.get("words") or "", self._replaced_words(step.get("replaces")))
        if not animate:
            core.release(name)
            own = core.box_of([name], at={name: final})
            self._fade(self._in_the_way(core.camera(), own, None, target.get("origin"), name), 1.0)
            core.pulse([name], redraw=False)
            self._pulse_timer.start(PULSE_MS)
            core.set_bubble(self._bubble(name, done_words, True, final, step["box"]))
            self._still_timer.start(STILL_MS)
            return
        own = core.box_of([name], at={name: final})
        rest = core.box_of(skip=set(self._names()) | {name})
        move = approach(own, axis, rest)
        off = _moved(final, move)
        size = size_of(own)
        # the camera flies in to where it goes: the joint's target (a face of the other part, its axis), the part
        # just off it, room around to see what it joins
        mark = core.target_box(target.get("ref"), target.get("origin"), size)
        near = grown(union(own, shifted(own, move), mark), 0.35 * size)  # an iso view sees a box at its widest
        cam0 = core.camera()
        # isometric to the face it joins, from the side it comes from: where it goes, and it going there, both show
        cam_in = core.camera_for(near, margin=0.08, eye=iso_view(move, self._eye(), self._up()))
        # what is in its way, there and just off its place, turns see-through
        fade = self._in_the_way(cam_in, own, shifted(own, move), target.get("origin"), name)
        avoid = [centre(own), centre(rest) if rest is not None else None]  # where it goes, else the assembly
        core.set_bubble(self._bubble(name, to_words, False, off, step["box"], avoid), redraw=False)
        core.pick_bubble_side(cam_in)  # just off its place, zoomed in
        if start is None:
            core.reveal(name, off)
        else:
            core.reveal(name, start)
        core.show_target(target.get("ref"), target.get("origin"), axis, own, final)
        from ..assembly import pose

        entered: set[str] = set()
        out: dict[str, Any] = {}

        def frame(ms: float) -> None:
            phase, t = phase_at(ms, JOIN_PHASES)
            cam = None
            if phase == "zoom":
                now = pose.between(start, off, smooth(t)) if start is not None else off
                cam = self._camera(step, cam0, cam_in, t)
            elif phase == "hold":
                now = _moved(off, (0, 0, bob(t * JOIN_PHASES[1][1], size)))
            elif phase == "join":
                now = pose.between(off, final, smooth(t))
            else:
                now = final
            if phase == "zoom":
                self._fade(fade, t)
            elif phase != "out" and "faded" not in entered:
                entered.add("faded")
                self._fade(fade, 1.0)
            if phase in ("landed", "out") and "landed" not in entered:
                entered.add("landed")
                core.clear_target(redraw=False)
                core.pulse([name], redraw=False)
            if phase == "out" and "out" not in entered:
                entered.add("out")
                core.clear_pulse(redraw=False)
                core.clear_see_through(redraw=False)
                core.release(name)
                out["from"], out["to"] = core.camera(), core.camera_for(None)
            step["now"] = now
            if phase == "out":
                core.set_bubble(None, redraw=False)
                core.guide_frame(self._camera(step, out["from"], out["to"], t), {})
                return
            done_ = phase == "landed"
            core.set_bubble(self._bubble(name, done_words if done_ else to_words, done_, now, step["box"], avoid),
                            redraw=False)
            core.guide_frame(cam, {name: now})

        def done() -> None:
            if "out" not in entered:
                core.release(name)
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
        core.set_bubble(self._bubble(h["name"], h["to"], False, h["now"], h["box"], h.get("avoid") or ()), redraw=False)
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
        core.set_bubble(self._bubble(h["name"], h["to"], False, now, h["box"], h.get("avoid") or ()), redraw=False)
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

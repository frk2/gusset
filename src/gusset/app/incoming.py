"""Agent changes as they land, and the Incoming row (decided with Faraz on 2026-12-09, Scratchpad mockup "Incoming
parts — mockup", all four answers A).

While the viewport previews an open task, the parts its agent added that nothing holds yet (no joint, fixed position,
dimension or constraint), and a new part not in the assembly, wait in a row on the ground in front of the assembly, each
labelled with its name and what the agent said it is for (a tool's ``use``, kept with the task). When a joint, a
constraint or a position places one, it flies along an arc to where the solver put it. Every rebuild of the previewed
task pulses what it changed, and a line in the viewport's top-left corner says what the agent did.

All of it is drawn only: nothing here changes a file, and the row moves only where the viewer draws a body. The pure
parts (which names wait, the row's layout, the ticker's words) need no OCCT; ``IncomingOverlay`` draws the labels.
"""

from __future__ import annotations

import math
from collections.abc import Iterable
from typing import Any

# the tools whose ``use`` (what a new part is for) labels it in the row; the controller keeps it with the task
USE_TOOLS = frozenset({"new_part", "add_component", "place", "new_mock", "import_part_step"})
FLY_MS = 900  # a part's flight from its slot to its place
SETTLE_MS = 450  # the row closing up, and a new part dropping into its slot
PULSE_MS = 700  # a changed part's accent outline
HOLD_MS = 300  # a part placed as it was added shows in the row this long before it flies
TICKER_MS = 6000  # how long a ticker line stays
TICKER_LINES = 3
LABEL_PX = 170  # a label's use wraps at this width (logical pixels); the row spaces its slots at least this wide
GAP = 15.0  # the least gap between two parts of the row, and from the row to the assembly (mm)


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
def incoming_names(assembly: dict[str, Any] | None, results: Iterable[dict[str, Any]],
                   project_assembly: dict[str, Any] | None, project_results: Iterable[str],
                   order: list[str] | None = None) -> list[str]:
    """What waits in the row: the task's new instances that nothing holds (floating, not grounded, not fixed, no
    dimension or constraint holding them, and nothing of theirs joined to them) and its new parts and components that no
    instance uses. ``order`` keeps the order they first came in; newcomers go at its end."""
    if not assembly or not assembly.get("ok"):
        return []
    before = {i["name"] for i in ((project_assembly or {}).get("instances") or [])}
    old_items = set(project_results)
    instances = assembly.get("instances") or []
    hangs_on = {(i.get("hold") or {}).get("on") for i in instances}
    waiting = []
    for inst in instances:
        if inst["name"] in before or not inst.get("placement") or inst.get("ground") or inst.get("fixed"):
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


def use_of(name: str, source: str, uses: dict[str, str]) -> str:
    return uses.get(name) or uses.get(source) or ""


# ------------------------------------------------------------------------------------------------ the row
def row_axes(right: tuple[float, float, float], toward: tuple[float, float, float],
             up: tuple[float, float, float]) -> tuple[tuple[float, float], tuple[float, float]]:
    """The row's direction on the ground (the screen's right, flattened) and its front (toward the viewer, or the
    screen's bottom looking straight down), so the row reads along the bottom of the view it was laid out in."""
    rx, ry = right[0], right[1]
    n = math.hypot(rx, ry)
    if n < 1e-6:  # looking along the ground's right: any ground direction
        rx, ry, n = 1.0, 0.0, 1.0
    rx, ry = rx / n, ry / n
    fx, fy = toward[0], toward[1]
    if math.hypot(fx, fy) < 0.2:  # from above: the screen's bottom
        fx, fy = -up[0], -up[1]
    front = (-ry, rx) if (-ry * fx + rx * fy) >= 0 else (ry, -rx)
    return (rx, ry), front


def _extent(lo: tuple[float, ...], hi: tuple[float, ...], d: tuple[float, float]) -> float:
    return abs(hi[0] - lo[0]) * abs(d[0]) + abs(hi[1] - lo[1]) * abs(d[1])


def row_layout(placed: tuple[tuple[float, float, float], tuple[float, float, float]] | None,
               boxes: list[tuple[tuple[float, float, float], tuple[float, float, float]]],
               right: tuple[float, float] = (1.0, 0.0), front: tuple[float, float] = (0.0, -1.0),
               pitch: float = 0.0) -> dict[str, Any]:
    """Lay the row out: ``boxes`` are the waiting parts' world boxes where they are drawn now (min, max), ``placed``
    the rest of the scene's. Each part moves (``moves``: a translation) to its slot, in a row along ``right``, centred
    on the assembly, in front of it (``front``), standing on its lowest point. ``tray`` is the row's outline on the
    ground (four corners), ``anchors`` the front of each slot on the ground (its label hangs there), ``caption`` the
    tray's back left corner (its caption sits there). ``pitch``: the least width of a slot (a label's, in mm at the
    view's zoom), so the labels under the parts stand side by side."""
    if not boxes:
        return {"moves": [], "tray": [], "anchors": [], "caption": None}
    if placed is not None:
        (x0, y0, z0), (x1, y1, _z1) = placed
        cx, cy, ground = (x0 + x1) / 2, (y0 + y1) / 2, z0
        reach = max((px - cx) * front[0] + (py - cy) * front[1] for px in (x0, x1) for py in (y0, y1))
        size = math.hypot(x1 - x0, y1 - y0)
    else:
        cx = cy = ground = reach = 0.0
        size = 0.0
    widths = [max(_extent(lo, hi, right), 1.0, pitch) for lo, hi in boxes]
    depths = [max(_extent(lo, hi, front), 1.0) for lo, hi in boxes]
    gap = max(GAP, 0.06 * max(size, sum(widths)))
    total = sum(widths) + gap * (len(boxes) - 1)
    deep = max(depths)
    v = reach + 1.5 * gap + deep / 2 if placed is not None else 0.0
    moves, anchors = [], []
    u = -total / 2
    for (lo, hi), w in zip(boxes, widths, strict=True):
        u += w / 2
        tx, ty = cx + right[0] * u + front[0] * v, cy + right[1] * u + front[1] * v
        moves.append((tx - (lo[0] + hi[0]) / 2, ty - (lo[1] + hi[1]) / 2, ground - lo[2]))
        anchors.append((tx + front[0] * deep / 2, ty + front[1] * deep / 2, ground))
        u += w / 2 + gap
    pad = 0.6 * gap
    corners = []
    for su, sv in ((-1, 1), (1, 1), (1, -1), (-1, -1)):
        uu, vv = su * (total / 2 + pad), v + sv * (deep / 2 + pad)
        corners.append((cx + right[0] * uu + front[0] * vv, cy + right[1] * uu + front[1] * vv, ground))
    return {"moves": moves, "tray": corners, "anchors": anchors, "caption": corners[3]}


def arc(t: float, lift: float) -> float:
    """How high a flying part is above the straight line from its slot to its place, a fraction ``t`` of the way."""
    return 4.0 * lift * t * (1.0 - t)


# ------------------------------------------------------------------------------------------------ drawing
class IncomingOverlay:
    """The row's labels (a part's name and use under its slot), the tray's caption and the ticker (the agent's last
    changes in the top-left corner): one non-pickable 2D structure in OCCT's TopOSD layer, so screenshots and
    the agent's renders of the live view show them too. ``update`` projects the anchors again for each frame."""

    def __init__(self, manager):
        self.manager = manager
        self.structure = None
        self.labels: list[dict[str, Any]] = []  # {"at": (x, y, z), "name", "use", "tag"}
        self.caption: tuple[tuple[float, float, float], str] | None = None
        self.ticker: list[str] = []  # newest last
        self._drawn: Any = None

    def set(self, labels: list[dict[str, Any]], caption: tuple[tuple[float, float, float], str] | None) -> None:
        self.labels, self.caption = list(labels), caption

    def set_ticker(self, lines: list[str]) -> None:
        self.ticker = list(lines)

    @property
    def active(self) -> bool:
        return bool(self.labels or self.caption or self.ticker)

    def clear(self) -> None:
        self.labels, self.caption, self.ticker = [], None, []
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

    def update(self, camera, width: int, height: int, scale: float) -> None:
        from PySide6.QtCore import QPointF, QRectF

        from .diff_callouts import _width, wrap_caption

        name_size, use_size = max(11, round(13 * scale)), max(10, round(12 * scale))
        pad = 8 * scale
        boxes: list[tuple[QRectF, dict[str, Any]]] = []
        for label in self.labels:
            p = camera.Project(_pnt(label["at"]))
            x, y = (p.X() + 1) * width / 2, (1 - p.Y()) * height / 2
            if not (-50 <= x <= width + 50 and -50 <= y <= height + 50):
                continue
            uses = wrap_caption(label["use"], use_size, LABEL_PX * scale)[:2] if label["use"] else ()
            w = max([_width(label["name"], name_size) + 16 * scale] + [_width(u, use_size) for u in uses])
            w += 2 * pad
            h = name_size + len(uses) * (use_size + 4 * scale) + 2 * pad * 0.75
            label = {**label, "lines": uses}
            rect = QRectF(x - w / 2, y + 8 * scale, w, h)
            rect.moveLeft(min(max(rect.left(), 4 * scale), max(4 * scale, width - w - 4 * scale)))
            for other, _ in boxes:  # a neighbour's label in the way: hang this one lower
                if rect.intersects(other.adjusted(-3 * scale, -3 * scale, 3 * scale, 3 * scale)):
                    rect.moveTop(other.bottom() + 4 * scale)
            rect.moveTop(min(rect.top(), height - h - 4 * scale))
            boxes.append((rect, label))
        caption = None
        if self.caption is not None:
            p = camera.Project(_pnt(self.caption[0]))
            caption = (QPointF((p.X() + 1) * width / 2 + 2 * scale, (1 - p.Y()) * height / 2 - 9 * scale),
                       self.caption[1])
        key = ([(round(r.x()), round(r.y()), round(r.width()), lab["name"], lab["lines"], lab["tag"]) for r, lab in boxes],
               caption and (round(caption[0].x()), round(caption[0].y()), caption[1]), tuple(self.ticker), width,
               height, scale)
        if key == self._drawn:
            return
        self._drawn = key
        self._draw(boxes, caption, width, scale, name_size, use_size, pad)

    def _draw(self, boxes, caption, width: int, scale: float, name_size: int, use_size: int, pad: float) -> None:
        from OCP.Font import Font_FA_Bold, Font_FA_Regular
        from OCP.gp import gp_Pnt
        from OCP.Graphic3d import Graphic3d_AspectText3d, Graphic3d_HTA_LEFT, Graphic3d_Text, Graphic3d_VTA_CENTER
        from PySide6.QtCore import QPointF, QRectF

        from .diff_callouts import FONT, _box, _circle, _fill, _width
        from .theme import CURRENT

        structure = self._structure()
        structure.Clear()
        if not (boxes or caption or self.ticker):
            structure.Erase()
            return
        texts: dict[tuple[str, bool], list[tuple[str, float, float, int]]] = {}

        def text(s: str, x: float, y: float, size: int, ink: str, bold: bool = False) -> None:
            texts.setdefault((ink, bold), []).append((s, x, y, size))

        tick_size = max(11, round(12.5 * scale))
        line_h = tick_size + 10 * scale
        ticks = []
        for i, line in enumerate(self.ticker[-TICKER_LINES:]):
            y = 12 * scale + i * (line_h + 4 * scale)
            ticks.append((QRectF(12 * scale, y, _width(line, tick_size) + 30 * scale, line_h), line))
        border = _fill(structure, CURRENT.border)
        for rect, _ in boxes:
            _box(border, rect, 5 * scale)
        for rect, _line in ticks:
            _box(border, rect, rect.height() / 2)
        body = _fill(structure, CURRENT.surface)
        for rect, _ in boxes:
            _box(body, rect.adjusted(scale, scale, -scale, -scale), 4 * scale)
        for rect, _line in ticks:
            _box(body, rect.adjusted(scale, scale, -scale, -scale), rect.height() / 2 - scale)
        dots: dict[str, list[tuple[QPointF, float]]] = {}
        for rect, lab in boxes:
            top = rect.top() + pad * 0.75 + name_size / 2
            dots.setdefault(lab["tag"], []).append((QPointF(rect.left() + pad + 4 * scale, top), 4 * scale))
            text(lab["name"], rect.left() + pad + 13 * scale, top, name_size, CURRENT.text, True)
            for i, line in enumerate(lab["lines"]):
                text(line, rect.left() + pad, top + name_size / 2 + 4 * scale + use_size / 2
                     + i * (use_size + 4 * scale), use_size, CURRENT.mute)
        newest = len(ticks) - 1
        for i, (rect, line) in enumerate(ticks):
            dots.setdefault(CURRENT.accent if i == newest else CURRENT.mute, []).append(
                (QPointF(rect.left() + 13 * scale, rect.center().y()), 3.5 * scale))
            text(line, rect.left() + 23 * scale, rect.center().y(), tick_size, CURRENT.text if i == newest else
                 CURRENT.mute)
        for ink, marks in dots.items():
            group = _fill(structure, ink)
            for centre, r in marks:
                _circle(group, centre, r, steps=16)
        if caption is not None:
            text(caption[1], caption[0].x(), caption[0].y(), max(10, round(11 * scale)), CURRENT.mute, True)
        for (ink, bold), items in texts.items():
            from .diff_callouts import _ink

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
                t.SetHorizontalAlignment(Graphic3d_HTA_LEFT)
                t.SetVerticalAlignment(Graphic3d_VTA_CENTER)
                group.AddText(t, True)
        structure.Display()


def _pnt(xyz):
    from OCP.gp import gp_Pnt

    return gp_Pnt(*xyz)


# ------------------------------------------------------------------------------------------------ the window's side
def _ease_in_out(t: float) -> float:
    t = min(max(t, 0.0), 1.0)
    return 4 * t * t * t if t < 0.5 else 1 - (-2 * t + 2) ** 3 / 2


def _ease_out(t: float) -> float:
    t = min(max(t, 0.0), 1.0)
    return 1 - (1 - t) ** 3


def _trsf_key(trsf) -> tuple[float, ...]:
    return tuple(round(trsf.Value(r, c), 6) for r in (1, 2, 3) for c in (1, 2, 3, 4))


class LiveChanges:
    """The window's side of the row and the ticker: before a build shows (``prepare``) it works out what waits in the
    row; after (``land``) it flies what left the row to its place, slides the rest together, drops newcomers in, and
    pulses what changed. ``agent_changed`` keeps the ticker. Only for the task the viewport previews, and only from
    one of its builds to the next (switching what the viewport shows just shows it)."""

    def __init__(self, window):
        from PySide6.QtCore import QTimer

        self.w = window
        self.order: dict[str, list[str]] = {}  # each task's waiting names, in the order they came
        self.waiting: list[str] = []  # what waits in the row now (the window shows these loose parts)
        self.new: set[str] = set()  # the previewed task's new instances (not in the project), but the grounded one
        self.source: str | None = None  # whose build the viewport showed last ("task:T-n", "project")
        self._before: dict[str, Any] | None = None
        self.anim = None
        self.flying: set[str] = set()
        self.landed: set[str] = set()  # what flew to its place in the last build shown
        self.ticker: list[tuple[float, str, str]] = []  # (when, task, line)
        self._pulse_timer = QTimer(window)
        self._pulse_timer.setSingleShot(True)
        self._pulse_timer.timeout.connect(self._unpulse)
        self._ticker_timer = QTimer(window)
        self._ticker_timer.setSingleShot(True)
        self._ticker_timer.timeout.connect(self.refresh_ticker)

    @property
    def live_build(self) -> bool:
        """The build being shown continues the previewed task's last one (``prepare``): it animates, and a new part
        makes the camera glide to take it in rather than jump."""
        return self._before is not None

    @property
    def core(self):
        return self.w.viewer.core

    def shown_task(self, event: dict[str, Any]) -> str | None:
        source = str(event.get("source") or "")
        c = self.w.controller
        if source.startswith("task:") and c.preview_id == source[5:] and c.scratch_source is None and self.w.diff is None:
            return source[5:]
        return None

    def prepare(self, event: dict[str, Any], first: bool) -> None:
        """Before the window shows a build: what waits in the row, and what the viewport showed (for ``land``)."""
        core = self.core
        task = self.shown_task(event)
        same = task is not None and event.get("source") == self.source and not first
        self.source = event.get("source")
        self.stop()
        self._before = None
        if core is None:
            self.waiting = []
            return
        if same:
            self._before = {"row": dict(core.row_trsf),
                            "shown": {n: (i.shape, _trsf_key(core.ais[n].LocalTransformation()))
                                      for n, i in core.items.items() if n in core.ais}}
        if task is None:
            self.waiting, self.new = [], set()
            core.set_incoming(None)
            self.refresh_ticker(redraw=False)
            return
        c = self.w.controller
        project = c._last_event.get("project") or {}
        names = incoming_names(event.get("assembly"), event.get("items") or [], project.get("assembly"),
                               [i["name"] for i in project.get("items") or []], self.order.get(task))
        self.order[task] = names
        before = {i["name"] for i in (project.get("assembly") or {}).get("instances") or []}
        self.new = {i["name"] for i in (event.get("assembly") or {}).get("instances") or []
                    if i["name"] not in before and not i.get("ground")}
        uses = c.tasks.uses(task) if c.tasks is not None else {}
        sources = {i.name: i.source for i in event.get("scene") or []}
        self.waiting = names
        core.set_incoming([{"name": n, "use": use_of(n, sources.get(n, n), uses)} for n in names])
        self.refresh_ticker(redraw=False)

    def land(self) -> set[str]:
        """After the window showed the build: animate it from what ``prepare`` saw. Returns the names that fly (the
        constraints' glide leaves them alone)."""
        from PySide6.QtCore import QVariantAnimation

        from ..assembly import pose
        from . import motion

        core, before = self.core, self._before
        self._before = None
        if core is None or before is None:
            return set()
        row, shown = before["row"], before["shown"]
        flights, slides, arrivals = {}, {}, {}
        for name, start in row.items():
            item = core.items.get(name)
            if item is None:
                continue
            end = core.row_trsf.get(name)
            if end is None:  # left the row: fly to where the solver put it
                end = item.trsf()
                a, b = start.TranslationPart(), end.TranslationPart()
                dist = math.dist((a.X(), a.Y(), a.Z()), (b.X(), b.Y(), b.Z()))
                flights[name] = (start, end, max(0.35 * dist, 2 * GAP))
            elif _trsf_key(start) != _trsf_key(end):
                slides[name] = (start, end)
        held = {}  # placed as it was added: shown in the row a moment, then it flies
        for name, item in core.items.items():
            if name in shown or name in core.row_trsf or name not in self.new or item.placement is None:
                continue
            start = core.slot_for(name)
            if start is not None:
                end = item.trsf()
                a, b = start.TranslationPart(), end.TranslationPart()
                dist = math.dist((a.X(), a.Y(), a.Z()), (b.X(), b.Y(), b.Z()))
                flights[name] = (start, end, max(0.35 * dist, 2 * GAP))
                held[name] = True
        for name, end in core.row_trsf.items():
            if name not in row and name in core.items:
                box = core.items[name].shape
                arrivals[name] = (end, _height(box) * 0.6 + GAP)
        changed = []
        for name, item in core.items.items():
            if name in flights or name in core.row_trsf and name not in arrivals:
                continue
            was = shown.get(name)
            if was is None or was[0] is not item.shape or was[1] != _trsf_key(core.ais[name].LocalTransformation()):
                changed.append(name)
        self.landed = set(flights)
        animate = bool(flights or slides or arrivals) and motion.enabled()
        pulsed = changed if animate else changed + list(flights)  # a flight pulses when it lands
        if pulsed:
            core.pulse(pulsed, redraw=False)
            self._pulse_timer.start(PULSE_MS)
        if not animate:
            core.redraw()
            return set(flights)
        hold = HOLD_MS if held else 0
        duration = FLY_MS + hold if flights else SETTLE_MS

        def frame(t: float) -> None:
            trsfs = {}
            ms = t * duration
            for name, (a, b, lift) in flights.items():
                k = _ease_in_out((ms - hold) / (duration - hold))
                trsfs[name] = _raised(pose.between(a, b, k), arc(k, lift))
            k = _ease_out(t * duration / SETTLE_MS)
            for name, (a, b) in slides.items():
                trsfs[name] = pose.between(a, b, k)
            for name, (b, h) in arrivals.items():
                trsfs[name] = _raised(b, h * (1 - k))
            core.move_bodies(trsfs)

        def done() -> None:
            if self.anim is not anim:
                return
            self.anim = None
            self.flying = set()
            if self.core is not core:
                return
            core.move_bodies({n: b for n, (_a, b, _l) in flights.items()}
                             | {n: b for n, (_a, b) in slides.items()} | {n: b for n, (b, _h) in arrivals.items()},
                             redraw=False)
            core.set_row_labels_visible(True, redraw=False)
            if flights:  # it landed
                core.pulse(list(flights), redraw=False)
                self._pulse_timer.start(PULSE_MS)
            core.redraw()

        anim = QVariantAnimation(self.w)
        anim.setDuration(duration)
        anim.setStartValue(0.0)
        anim.setEndValue(1.0)
        anim.valueChanged.connect(lambda t: frame(float(t)))
        anim.finished.connect(done)
        self.anim = anim
        self.flying = set(flights)
        if slides or flights:
            core.set_row_labels_visible(False, redraw=False)  # they go back under the parts where these end
        frame(0.0)
        anim.start()
        return set(flights)

    def stop(self) -> None:
        """End a running animation where it ends (a new build shows its own positions anyway)."""
        anim, self.anim = self.anim, None
        self.flying = set()
        if anim is not None:
            anim.stop()

    def _unpulse(self) -> None:
        if self.core is not None:
            self.core.clear_pulse()

    # ---------------------------------------------------------------- ticker
    def agent_changed(self, task: str, line: str) -> None:
        import time

        if not line:
            return
        self.ticker.append((time.monotonic(), task, f"{task} {line}"))
        self.ticker = self.ticker[-12:]
        self.refresh_ticker()

    def refresh_ticker(self, redraw: bool = True) -> None:
        """The previewed task's lines younger than ``TICKER_MS``, and a timer for the oldest one's end."""
        import time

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


def _raised(trsf, dz: float):
    """A copy of ``trsf`` ``dz`` higher (world Z)."""
    from OCP.gp import gp_Trsf, gp_Vec

    out = trsf.Multiplied(gp_Trsf())  # a copy
    v = trsf.TranslationPart()
    out.SetTranslationPart(gp_Vec(v.X(), v.Y(), v.Z() + dz))
    return out


def _height(shape) -> float:
    from ..geometry import bbox

    b = bbox(shape)
    return float(b["max"][2] - b["min"][2])

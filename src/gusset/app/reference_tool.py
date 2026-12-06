"""The Point, Axis and Plane tools: the user adds the assembly's reference geometry. OCP and Qt only.

Each tool (the main toolbar's **Point**, **Axis** and **Plane**) starts with a primary plane: Top (XY), Front (XZ) or
Right (YZ), drawn at the origin small and dimmed (``app/annotations.py``). Hovering one lights it; a click picks it,
and where the click meets it is the new point's or axis's position on it (whole millimetres). With a plane picked, a
click elsewhere on that plane's line of sight moves the position; a click on another primary plane picks that one.

The **Reference bar** then shows the plane and the values (``assembly/references.py``): a point's position and
offset, an axis's position and direction (the plane's normal or one of its own axes), a plane's offset and tilt, and
the name. The viewport previews the result, in the datum colour, from the same numbers the kernel uses, and **Add**
writes it into assembly.py as one undoable step (``add_reference``): reference geometry never changes a part
(design.md, "Reference geometry").
"""

from __future__ import annotations

import math
import weakref
from typing import Any

from OCP.AIS import AIS_DisplayMode, AIS_Shape, AIS_TextLabel
from OCP.Aspect import Aspect_TODT_SUBTITLE, Aspect_TOL_DASH, Aspect_TOL_SOLID
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace, BRepBuilderAPI_MakePolygon
from OCP.Graphic3d import Graphic3d_ZLayerId_Topmost, Graphic3d_ZLayerId_TopOSD
from OCP.Prs3d import Prs3d_LineAspect
from OCP.TCollection import TCollection_ExtendedString
from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QDoubleValidator
from PySide6.QtWidgets import QButtonGroup, QFrame, QHBoxLayout, QLabel, QLineEdit, QPushButton, QToolButton, QWidget

from ..assembly.references import AXES, PRIMARY, GeometryError, check, frame, in_plane
from .annotations import COLORS, _color, _compound, _pnt, label_font
from .theme import ACCENT, ACCENT_TINT, MUTE, ON_ACCENT

KINDS = ("point", "axis", "plane")
TITLE = {"point": "Point", "axis": "Axis", "plane": "Plane"}


def _ray(view, x: int, y: int) -> tuple[list[float], list[float]]:
    """The line of sight through the pixel (x, y): a point on it and its direction (into the scene)."""
    px, py, pz, vx, vy, vz = view.ConvertWithProj(int(x), int(y))
    return [px, py, pz], [vx, vy, vz]


def _hit(origin, direction, on: str) -> tuple[float, list[float]] | None:
    """Where the line meets the (infinite) primary plane ``on``: its parameter along the line and the point."""
    n = PRIMARY[on]["n"]
    denom = sum(direction[i] * n[i] for i in range(3))
    if abs(denom) < 1e-9:
        return None
    t = -sum(origin[i] * n[i] for i in range(3)) / denom
    return t, [origin[i] + t * direction[i] for i in range(3)]


def plane_uv(on: str, world) -> tuple[float, float]:
    """A world point's position (u, v) on the primary plane ``on``."""
    u, v = in_plane(on)
    return (sum(world[i] * AXES[u][i] for i in range(3)), sum(world[i] * AXES[v][i] for i in range(3)))


def primary_hit(view, x: int, y: int, half: float, keep: str | None = None) -> dict[str, Any] | None:
    """The primary plane under (x, y) (physical pixels), the nearest along the line of sight within its drawn
    square (``half``: its half size), with where the line meets it. ``keep``: with no square under the cursor, where
    the line meets that plane (it is picked already)."""
    origin, direction = _ray(view, x, y)
    best = None
    for on in PRIMARY:
        hit = _hit(origin, direction, on)
        if hit is None:
            continue
        t, world = hit
        u, v = plane_uv(on, world)
        if abs(u) <= half and abs(v) <= half and (best is None or t < best[0]):
            best = (t, on, world, (u, v))
    if best is None and keep in PRIMARY:
        hit = _hit(origin, direction, keep)
        if hit is not None:
            best = (hit[0], keep, hit[1], plane_uv(keep, hit[1]))
    if best is None:
        return None
    _t, on, world, (u, v) = best
    return {"on": on, "world": world, "at": (float(round(u)) + 0.0, float(round(v)) + 0.0)}


def default_spec(kind: str, on: str, at=(0.0, 0.0), half: float = 50.0) -> dict[str, Any]:
    """A new reference's values when its primary plane is picked: a point or axis where the click was, a plane a
    round distance off the primary one (so the preview shows apart from it)."""
    spec: dict[str, Any] = {"kind": kind, "on": on, "at": [float(at[0]), float(at[1])], "offset": 0.0}
    if kind == "axis":
        spec["along"] = "normal"
    if kind == "plane":
        spec.update(at=[0.0, 0.0], offset=float(max(10, round(half / 10) * 10)), tilt=0.0, about=in_plane(on)[0])
    return spec


def describe(spec: dict[str, Any]) -> str:
    return f"{TITLE[spec['kind']]} on {PRIMARY[spec['on']]['label']} ({PRIMARY[spec['on']]['plane']})"


# ---------------------------------------------------------------------- picks for the Dimension tool
def reference_target(name: str, fr: dict[str, Any]) -> dict[str, Any]:
    return {"component": "", "topology": "reference", "name": name, "marker": "datum", "world": list(fr["origin"]),
            "element": {"kind": fr["kind"], "p": list(fr["origin"]), "d": list(fr["z"])}}


def shown_references(core) -> list[tuple[str, dict[str, Any]]]:
    """The reference geometry the viewport draws now, as (name, world frame): the assembly's own, then the primary
    planes (while drawn)."""
    ann = core.annotations
    if not ann.references_visible:
        return []
    out = [(r["name"], r) for r in (ann.data.get("references") or []) if r.get("origin") and r.get("z")]
    if ann.primary_planes:
        from ..assembly.references import primary_frame

        out += [(on, primary_frame(on)) for on in PRIMARY]
    return out


def reference_near(core, x: int, y: int, radius: float, px, distance: bool = False):
    """A reference axis or point drawn near (x, y) (physical pixels; ``px`` projects a world point), for the
    Dimension tool: like a datum, it wins over a plain face or edge. With ``distance``, (its distance in pixels, it)."""
    from .dimension_tool import seg_distance

    best = None
    size = core.annotations._scene_size()
    for name, fr in shown_references(core):
        if fr["kind"] == "point":
            d = math.dist(px(fr["origin"]), (x, y))
        elif fr["kind"] == "axis":
            edges = core.annotations.reference_edges(fr, size)[0]
            from OCP.BRep import BRep_Tool
            from OCP.TopExp import TopExp

            ends = [BRep_Tool.Pnt_s(TopExp.FirstVertex_s(edges[0])), BRep_Tool.Pnt_s(TopExp.LastVertex_s(edges[0]))]
            d = seg_distance(x, y, px([ends[0].X(), ends[0].Y(), ends[0].Z()]),
                             px([ends[1].X(), ends[1].Y(), ends[1].Z()]))
        else:
            continue
        if d <= radius and (best is None or d < best[0]):
            best = (d, name, fr)
    if best is None:
        return None
    target = reference_target(best[1], best[2])
    return (best[0], target) if distance else target


def plane_under(core, x: int, y: int) -> dict[str, Any] | None:
    """The reference or primary plane whose drawn square is under (x, y), the nearest along the line of sight."""
    origin, direction = _ray(core.view, x, y)
    half = core.annotations.primary_half or core.annotations.primary_size()
    best = None
    for name, fr in shown_references(core):
        if fr["kind"] != "plane":
            continue
        o, n = fr["origin"], fr["z"]
        denom = sum(direction[i] * n[i] for i in range(3))
        if abs(denom) < 1e-9:
            continue
        t = sum((o[i] - origin[i]) * n[i] for i in range(3)) / denom
        p = [origin[i] + t * direction[i] - o[i] for i in range(3)]
        ax = fr.get("x") or [1.0, 0.0, 0.0]
        ay = [n[1] * ax[2] - n[2] * ax[1], n[2] * ax[0] - n[0] * ax[2], n[0] * ax[1] - n[1] * ax[0]]
        if (abs(sum(p[i] * ax[i] for i in range(3))) <= half and abs(sum(p[i] * ay[i] for i in range(3))) <= half
                and (best is None or t < best[0])):
            best = (t, name, fr)
    return reference_target(best[1], best[2]) if best else None


# ---------------------------------------------------------------------------------------- the tool
class ReferenceTool:
    """The tool's state in a ``ViewerCore``: which tool is on, the primary plane under the cursor, the one picked
    and the new reference's values; it draws the highlight and the preview on the topmost layer, never pickable."""

    def __init__(self, core) -> None:
        self._core = weakref.ref(core)  # the core owns the tool (see Snapper)
        self.kind: str | None = None
        self.hover: str | None = None  # the primary plane under the cursor
        self.spec: dict[str, Any] | None = None  # the picked plane and values
        self.name = ""
        self.ais: list[Any] = []
        self.drawn: list[str] = []  # for tests: "hover:top", "pick:front", "preview:plane"

    @property
    def core(self):
        return self._core()

    @property
    def half(self) -> float:
        ann = self.core.annotations
        return ann.primary_half or ann.primary_size()

    def set_kind(self, kind: str | None) -> None:
        self.kind = kind if kind in KINDS else None
        self.hover, self.spec = None, None
        self.draw()

    def at(self, x: int, y: int) -> dict[str, Any] | None:
        return primary_hit(self.core.view, x, y, self.half, keep=(self.spec or {}).get("on"))

    def move(self, x: int, y: int) -> None:
        hit = primary_hit(self.core.view, x, y, self.half)
        on = hit["on"] if hit else None
        if on != self.hover:
            self.hover = on
            self.draw()

    def click(self, x: int, y: int) -> dict[str, Any] | None:
        """Pick a primary plane, or move the position on the picked one; returns the new values or None."""
        if self.kind is None:
            return None
        hit = self.at(x, y)
        if hit is None:
            return None
        if self.spec is not None and hit["on"] == self.spec["on"]:
            if self.kind != "plane":
                self.spec["at"] = list(hit["at"])
        else:
            self.spec = default_spec(self.kind, hit["on"], hit["at"], self.half)
        self.draw()
        return dict(self.spec)

    def set_spec(self, spec: dict[str, Any] | None, name: str = "") -> None:
        self.spec, self.name = (dict(spec) if spec else None), name
        self.draw()

    def clear(self) -> None:
        self.hover, self.spec = None, None
        self.draw()

    # ---------------------------------------------------------------- drawing
    def erase(self) -> None:
        ctx = self.core.context
        for ais in self.ais:
            ctx.Remove(ais, False)
        self.ais, self.drawn = [], []

    def draw(self) -> None:
        self.erase()
        if self.kind is None:
            return
        picked = (self.spec or {}).get("on")
        if self.hover and self.hover != picked:
            self._square(self.hover, COLORS["snap"], 0.7)
            self.drawn.append(f"hover:{self.hover}")
        if picked:
            self._square(picked, COLORS["pick"], 0.85)
            self.drawn.append(f"pick:{picked}")
            self._preview()

    def _square(self, on: str, color: str, transparency: float) -> None:
        """A primary plane lit: its square filled in ``color`` behind the parts, and outlined over them."""
        h = self.half
        p = PRIMARY[on]
        u, v = AXES[p["u"]], AXES[p["v"]]
        poly = BRepBuilderAPI_MakePolygon()
        for su, sv in ((-1, -1), (1, -1), (1, 1), (-1, 1)):
            poly.Add(_pnt([su * h * u[i] + sv * h * v[i] for i in range(3)]))
        poly.Close()
        c = _color(color)
        face = AIS_Shape(BRepBuilderAPI_MakeFace(poly.Wire(), True).Face())
        face.SetColor(c)
        face.SetTransparency(transparency)
        face.Attributes().SetFaceBoundaryDraw(False)
        self.core.context.Display(face, AIS_DisplayMode.AIS_Shaded.value, -1, False)  # depth-tested: parts in front
        self.core.context.Deactivate(face)
        self.ais.append(face)
        edge = AIS_Shape(poly.Wire())
        edge.SetColor(c)
        edge.SetWidth(2.0)
        edge.Attributes().SetWireAspect(Prs3d_LineAspect(c, Aspect_TOL_SOLID, 2.0))
        self._show(edge, AIS_DisplayMode.AIS_WireFrame.value)

    def _preview(self) -> None:
        """The new reference as it will be drawn, dashed, with its name."""
        spec = self.spec or {}
        try:
            fr = frame(spec["kind"], spec["on"], spec.get("at"), spec.get("offset", 0.0), spec.get("along"),
                       spec.get("tilt", 0.0), spec.get("about"))
        except (GeometryError, KeyError):
            return
        ann = self.core.annotations
        edges, _style, at = ann.reference_edges(fr, ann._scene_size())
        style = Aspect_TOL_DASH if fr["kind"] != "point" else Aspect_TOL_SOLID
        ais = AIS_Shape(_compound(edges))
        c = _color(COLORS["datum"])
        ais.SetColor(c)
        ais.SetWidth(2.5)
        ais.Attributes().SetWireAspect(Prs3d_LineAspect(c, style, 2.5))
        self._show(ais, AIS_DisplayMode.AIS_WireFrame.value)
        if self.name:
            tag = AIS_TextLabel()
            tag.SetText(TCollection_ExtendedString(f" {self.name.replace('_', ' ')} ", True))
            tag.SetPosition(_pnt(at))
            tag.SetHeight(max(12.0, 13.5 * self.core.scale))
            tag.SetFont(label_font())
            tag.SetDisplayType(Aspect_TODT_SUBTITLE)
            tag.SetColor(_color(COLORS["datum_text"]))
            tag.SetColorSubTitle(_color(COLORS["datum_fill"]))
            tag.SetZLayer(Graphic3d_ZLayerId_TopOSD)
            self.core.context.Display(tag, 0, -1, False)
            self.core.context.Deactivate(tag)
            self.ais.append(tag)
        self.drawn.append(f"preview:{fr['kind']}")

    def _show(self, ais, mode: int) -> None:
        ais.SetZLayer(Graphic3d_ZLayerId_Topmost)
        self.core.context.Display(ais, mode, -1, False)
        self.core.context.Deactivate(ais)
        self.ais.append(ais)


# ----------------------------------------------------------------------------------------- the bar
def _number(text: str) -> float | None:
    try:
        v = float(text.strip())
    except ValueError:
        return None
    return v if math.isfinite(v) else None


def _fmt(v: float) -> str:
    return f"{v:.3f}".rstrip("0").rstrip(".") if v != int(v) else str(int(v))


class ReferenceBar(QFrame):
    """Shown while Point, Axis or Plane is on: first what to pick (a primary plane), then the picked plane, the
    values, the name and Add."""

    changed = Signal(dict, str)  # the values as typed (for the preview) and the name
    addRequested = Signal(dict)  # {"name", "kind", "on", "at", "offset", "along", "tilt", "about"}
    dismissed = Signal()

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("referenceBar")
        self.setStyleSheet(f"QFrame#referenceBar {{ background:{ACCENT_TINT}; border-bottom:1px solid {ACCENT}; }}"
                           " QLabel { background:transparent; }")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(10, 4, 10, 4)
        layout.setSpacing(6)
        self.label = QLabel()
        self.label.setObjectName("referenceWhat")
        self.label.setTextFormat(Qt.TextFormat.RichText)
        self.label.setMinimumWidth(40)
        layout.addWidget(self.label, 1)
        number = QDoubleValidator(self)
        number.setNotation(QDoubleValidator.Notation.StandardNotation)

        def field(name: str, label: str, width: int = 56) -> tuple[QLabel, QLineEdit]:
            lab = QLabel(label)
            edit = QLineEdit()
            edit.setObjectName(f"reference_{name}")
            edit.setFixedWidth(width)
            edit.setValidator(number)
            edit.textEdited.connect(self._edited)
            edit.returnPressed.connect(self._add)
            layout.addWidget(lab)
            layout.addWidget(edit)
            return lab, edit

        self.u_label, self.u = field("u", "x")
        self.v_label, self.v = field("v", "y")
        self.offset_label, self.offset = field("offset", "offset")
        self.mm = QLabel("mm")
        layout.addWidget(self.mm)
        self.tilt_label, self.tilt = field("tilt", "tilt", 48)
        self.about_label = QLabel("° about")
        layout.addWidget(self.about_label)
        self.direction: dict[str, QToolButton] = {}
        self.direction_group = QButtonGroup(self)
        self.direction_group.setExclusive(True)
        for key in ("normal", "x", "y", "z"):
            b = QToolButton(text="Normal" if key == "normal" else f"Along {key.upper()}", checkable=True)
            b.setObjectName(f"reference_dir_{key}")
            b.clicked.connect(self._edited)
            self.direction_group.addButton(b)
            layout.addWidget(b)
            self.direction[key] = b
        self.name_label = QLabel("name")
        layout.addWidget(self.name_label)
        self.name = QLineEdit()
        self.name.setObjectName("reference_name")
        self.name.setFixedWidth(100)
        self.name.textEdited.connect(self._edited)
        self.name.returnPressed.connect(self._add)
        layout.addWidget(self.name)
        self.add = QPushButton("Add")
        self.add.setObjectName("referenceAdd")
        self.add.setStyleSheet(f"QPushButton {{ border:1px solid {ACCENT}; color:{ON_ACCENT}; background:{ACCENT}; "
                               "border-radius:5px; padding:3px 14px; font-weight:600; }")
        self.add.clicked.connect(self._add)
        layout.addWidget(self.add)
        close = QToolButton(text="✕")
        close.setObjectName("referenceClose")
        close.setToolTip("Done adding (Esc)")
        close.clicked.connect(self.dismissed.emit)
        layout.addWidget(close)
        self.kind: str | None = None
        self.spec: dict[str, Any] | None = None
        self.used: set[str] = set()
        self._fields = (self.u_label, self.u, self.v_label, self.v, self.offset_label, self.offset, self.mm,
                        self.tilt_label, self.tilt, self.about_label, *self.direction.values(), self.name_label,
                        self.name, self.add)

    def keyPressEvent(self, event) -> None:  # noqa: N802 - Qt API
        if event.key() == Qt.Key.Key_Escape:  # also while typing in a field
            self.dismissed.emit()
            return
        super().keyPressEvent(event)

    # ------------------------------------------------------------------ state
    def show_hint(self, kind: str, used: set[str]) -> None:
        """The tool is on and no primary plane is picked: say what to pick."""
        self.kind, self.spec, self.used = kind, None, set(used)
        for w in self._fields:
            w.setVisible(False)
        self.label.setText(f"<b>{TITLE[kind]}</b>: pick a primary plane, Top, Front or Right, at the origin "
                           f'<span style="color:{MUTE}">(Esc ends)</span>')
        self.show()

    def show_for(self, spec: dict[str, Any], used: set[str] | None = None) -> None:
        """A primary plane is picked: its values, ready to edit (a new name only when the plane changed)."""
        same = self.spec is not None and self.spec.get("on") == spec["on"] and self.spec.get("kind") == spec["kind"]
        self.kind, self.spec = spec["kind"], dict(spec)
        if used is not None:
            self.used = set(used)
        kind, on = spec["kind"], spec["on"]
        u, v = in_plane(on)
        plane = kind == "plane"
        for w in (self.u_label, self.u, self.v_label, self.v):
            w.setVisible(not plane)
        for w in (self.offset_label, self.offset, self.mm, self.name_label, self.name, self.add):
            w.setVisible(True)
        for w in (self.tilt_label, self.tilt, self.about_label):
            w.setVisible(plane)
        self.u_label.setText(u)
        self.v_label.setText(v)
        self.u.setText(_fmt(spec["at"][0]))
        self.v.setText(_fmt(spec["at"][1]))
        self.offset.setText(_fmt(spec.get("offset", 0.0)))
        self.tilt.setText(_fmt(spec.get("tilt", 0.0)))
        keys = ("normal", u, v) if kind == "axis" else (u, v)
        for key, b in self.direction.items():
            b.setVisible(key in keys and kind in ("axis", "plane"))
            b.setMinimumWidth(b.sizeHint().width())  # never elided: the label gives way first
            b.setText(("Normal" if key == "normal" else f"Along {key.upper()}") if kind == "axis" else key.upper())
            b.setToolTip(f"The axis {'along the plane’s normal' if key == 'normal' else 'along ' + key.upper()}"
                         if kind == "axis" else f"Tilt about {key.upper()}")
        current = spec.get("along") if kind == "axis" else spec.get("about")
        if current in self.direction:
            self.direction[current].setChecked(True)
        if not same or not self.name.text().strip():
            self.name.setText(next_name(kind, self.used))
        self.label.setText(f"<b>{describe(spec)}</b>")
        self.show()

    def values(self) -> dict[str, Any] | None:
        """The values as typed, made whole; None while one is not a number."""
        if self.spec is None:
            return None
        spec = dict(self.spec)
        nums = {k: _number(w.text()) for k, w in (("u", self.u), ("v", self.v), ("offset", self.offset),
                                                  ("tilt", self.tilt))}
        if any(nums[k] is None for k in ("offset",)) or (spec["kind"] != "plane" and None in (nums["u"], nums["v"])):
            return None
        if spec["kind"] == "plane" and nums["tilt"] is None:
            return None
        spec["offset"] = nums["offset"]
        if spec["kind"] != "plane":
            spec["at"] = [nums["u"], nums["v"]]
        checked = next((k for k, b in self.direction.items() if b.isChecked() and b.isVisible()), None)
        if spec["kind"] == "axis":
            spec["along"] = checked or "normal"
        if spec["kind"] == "plane":
            spec["tilt"] = nums["tilt"]
            spec["about"] = checked or in_plane(spec["on"])[0]
        return spec

    def _edited(self) -> None:
        spec = self.values()
        if spec is not None:
            self.spec = spec
            self.changed.emit(spec, self.name.text().strip())

    def _add(self) -> None:
        spec = self.values()
        name = self.name.text().strip()
        if spec is None:
            return
        try:
            check(spec["kind"], spec["on"], spec.get("at"), spec.get("offset", 0.0), spec.get("along"),
                  spec.get("tilt", 0.0), spec.get("about"))
        except GeometryError:
            return
        if not name:
            self.name.setFocus()
            return
        self.addRequested.emit({"name": name, **spec})


def next_name(kind: str, used: set[str]) -> str:
    n = 1
    while f"{kind}_{n}" in used:
        n += 1
    return f"{kind}_{n}"

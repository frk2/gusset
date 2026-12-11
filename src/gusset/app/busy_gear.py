"""The busy gears: gears turning in the viewport's bottom-right corner while the kernel or an agent works.

The kernel's gear (the larger, in the theme's ``gear[0]``) turns while the kernel worker runs a request (the activity
log's ``KERNEL`` key, as the Status tab's top line shows it), with that request's innermost step as its caption; an
agent's (the smaller, ``gear[1]``) while any agent's turn runs, captioned "Agent working" when the kernel is idle.
Both busy, the two mesh and turn together. Each shows only after ``SHOW_AFTER`` of work, so a quick rebuild never
flickers, and goes once its side has been idle for ``LINGER`` (back-to-back requests keep it turning).

``GearOverlay`` is the drawing: OCCT presentations in the immediate TopOSD layer, fixed to the view's corner
(``Graphic3d_TMF_2d``), never pickable. Turning them redraws only that layer (``V3d_View::RedrawImmediate``), not the
model. Gusset's own renders (``ViewerCore.render_png``: the agent's renders, Capture) leave them out.
``BusyGear`` is the clock: it reads who is busy and turns the gears of the widget's current view.
"""

from __future__ import annotations

import math
import time
from collections.abc import Iterator
from contextlib import contextmanager
from typing import TYPE_CHECKING

from PySide6.QtCore import QObject, QTimer

from ..activity import KERNEL, LOG, ActivityLog
from .theme import CURRENT

if TYPE_CHECKING:
    from OCP.AIS import AIS_InteractiveContext, AIS_Shape
    from OCP.gp import gp_Trsf
    from OCP.Graphic3d import Graphic3d_TransformPers
    from OCP.Quantity import Quantity_Color
    from OCP.TopoDS import TopoDS_Face

    from .viewer import OCCViewerWidget

SHOW_AFTER = 0.3  # s of work before a gear shows
LINGER = 0.25  # s a gear stays after its side went idle (the next request may follow at once)
POLL_MS = 100  # how often the clock reads who is busy
FRAME_MS = 40  # a frame of the turning gears (25 a second)
TURN = math.radians(150)  # the kernel's gear, radians a second (a turn in 2.4 s)
AGENT_CAPTION = "Agent working"
CAPTION_MAX = 36  # characters

# The two gears (logical pixels; the view's are physical, so each is scaled): teeth, module (pitch radius = m z / 2)
KERNEL_TEETH, AGENT_TEETH, MODULE = 10, 7, 2.6
ANCHOR = (34, 32)  # the kernel's gear centre, in from the view's bottom-right corner
MESH_AT = math.radians(60)  # where the agent's gear sits around the kernel's when both turn (up and to the right)
CAPTION_GAP = 8.0


def band() -> tuple[float, float]:
    """How far the gears reach up from the view's bottom edge (logical pixels): the kernel's gear's lowest tooth tip,
    and the agent's gear's highest when the two mesh. The guided assembly's bubble (app/incoming.py) spans the same."""
    kernel_r, agent_r = (KERNEL_TEETH / 2 + 1) * MODULE, (AGENT_TEETH / 2 + 1) * MODULE
    mesh = MODULE * (KERNEL_TEETH + AGENT_TEETH) / 2 * math.sin(MESH_AT)
    return ANCHOR[1] - kernel_r, ANCHOR[1] + mesh + agent_r
# a step's first word -> what the caption says it is doing (the kernel's steps: kernel/worker.py, kernel/runner.py)
VERBS = {"build": "Building", "part": "Building", "component": "Loading", "assembly": "Solving the assembly"}


def caption_of(now: str | None) -> str:
    """The caption for what the kernel runs now: its innermost step without the phase, in words
    ("build demo › part bracket: meshing" -> "Building bracket"), at most ``CAPTION_MAX`` characters."""
    if not now:
        return ""
    step = now.split(" › ")[-1].split(": ", 1)[0].strip()
    word, _, rest = step.partition(" ")
    verb = VERBS.get(word.lower())
    text = (f"{verb} {rest}" if rest else verb) if verb else step[:1].upper() + step[1:]
    return text if len(text) <= CAPTION_MAX else text[:CAPTION_MAX - 1].rstrip() + "…"


def gear_face(teeth: int, module: float) -> TopoDS_Face:
    """A flat gear in the XY plane about the origin, a tooth centred on +X, with a bore."""
    from OCP.BRepBuilderAPI import (
        BRepBuilderAPI_MakeEdge,
        BRepBuilderAPI_MakeFace,
        BRepBuilderAPI_MakePolygon,
        BRepBuilderAPI_MakeWire,
    )
    from OCP.gp import gp_Ax2, gp_Circ, gp_Dir, gp_Pnt

    pitch = module * teeth / 2
    tip, root = pitch + module, pitch - 1.1 * module
    step = 2 * math.pi / teeth
    poly = BRepBuilderAPI_MakePolygon()
    for i in range(teeth):
        for f, r in ((-0.3, root), (-0.18, tip), (0.18, tip), (0.3, root), (0.5, root)):
            a = (i + f) * step
            poly.Add(gp_Pnt(r * math.cos(a), r * math.sin(a), 0.0))
    poly.Close()
    face = BRepBuilderAPI_MakeFace(poly.Wire(), True)
    bore = gp_Circ(gp_Ax2(gp_Pnt(0, 0, 0), gp_Dir(0, 0, -1)), root * 0.42)  # clockwise: a hole
    face.Add(BRepBuilderAPI_MakeWire(BRepBuilderAPI_MakeEdge(bore).Edge()).Wire())
    return face.Face()


def _hex(value: str) -> Quantity_Color:
    from OCP.Quantity import Quantity_Color

    out = Quantity_Color()
    Quantity_Color.ColorFromHex_s(value, out)
    return out


class GearOverlay:
    """The gears and their caption in one view (``ViewerCore.gear``): shown, turned and hidden without a redraw."""

    def __init__(self, context: AIS_InteractiveContext, scale: float = 1.0):
        from OCP.AIS import AIS_TextLabel
        from OCP.Aspect import Aspect_TOTP_RIGHT_LOWER
        from OCP.collections import Vec2_int
        from OCP.Graphic3d import (
            Graphic3d_HTA_RIGHT,
            Graphic3d_TMF_2d,
            Graphic3d_TransformPers,
            Graphic3d_VTA_CENTER,
            Graphic3d_ZLayerId_TopOSD,
        )

        self.context = context
        self.scale = scale
        self.state: tuple[bool, bool, str] = (False, False, "")  # (kernel's gear, agent's gear, caption) shown
        self.angle = 0.0
        pers = Graphic3d_TransformPers(Graphic3d_TMF_2d, Aspect_TOTP_RIGHT_LOWER,
                                       Vec2_int(round(ANCHOR[0] * scale), round(ANCHOR[1] * scale)))
        self.kernel = self._gear(KERNEL_TEETH, CURRENT.gear[0], pers)
        self.agent = self._gear(AGENT_TEETH, CURRENT.gear[1], pers)
        self.caption = AIS_TextLabel()
        self.caption.SetHeight(max(11.0, 12.0 * scale))
        from .annotations import label_font

        self.caption.SetFont(label_font())
        self.caption.SetColor(_hex(CURRENT.mute))
        self.caption.SetHJustification(Graphic3d_HTA_RIGHT)
        self.caption.SetVJustification(Graphic3d_VTA_CENTER)
        self.caption.SetZLayer(Graphic3d_ZLayerId_TopOSD)
        self.caption.SetTransformPersistence(pers)
        self._caption_text: tuple[str, float] = ("", 0.0)  # what the label was last given
        self.kernel_r = (KERNEL_TEETH / 2 + 1) * MODULE * scale  # tip radii, physical pixels
        self.agent_r = (AGENT_TEETH / 2 + 1) * MODULE * scale
        # meshed: the agent's gear's centre, and its turn when the kernel's has a tooth pointing at it (a gap facing it)
        distance = MODULE * (KERNEL_TEETH + AGENT_TEETH) / 2 * scale
        self.mesh_at = (distance * math.cos(MESH_AT), distance * math.sin(MESH_AT))
        self.agent_phase = MESH_AT + math.pi - math.pi / AGENT_TEETH

    def _gear(self, teeth: int, color: str, pers: Graphic3d_TransformPers) -> AIS_Shape:
        from OCP.AIS import AIS_Shape
        from OCP.BRepBuilderAPI import BRepBuilderAPI_Transform
        from OCP.gp import gp_Pnt, gp_Trsf
        from OCP.Graphic3d import Graphic3d_TypeOfShadingModel_Unlit, Graphic3d_ZLayerId_TopOSD

        scaled = gp_Trsf()
        scaled.SetScale(gp_Pnt(0, 0, 0), self.scale)
        ais = AIS_Shape(BRepBuilderAPI_Transform(gear_face(teeth, MODULE), scaled).Shape())
        ais.SetColor(_hex(color))
        drawer = ais.Attributes()
        drawer.SetFaceBoundaryDraw(False)
        drawer.ShadingAspect().Aspect().SetShadingModel(Graphic3d_TypeOfShadingModel_Unlit)
        ais.SetZLayer(Graphic3d_ZLayerId_TopOSD)
        ais.SetTransformPersistence(pers)
        return ais

    @property
    def shown(self) -> bool:
        return self.state[0] or self.state[1]

    def objects(self) -> list[tuple[object, int]]:
        """The presentations shown now, each with its display mode."""
        kernel, agent, caption = self.state
        return [(o, mode) for on, o, mode in ((kernel, self.kernel, 1), (agent, self.agent, 1),
                                              (bool(caption), self.caption, 0)) if on]

    def show(self, kernel: bool, agent: bool, caption: str) -> None:
        """Show the kernel's gear, the agent's, or both (meshed), with ``caption`` to their left; nothing redrawn."""
        from OCP.gp import gp_Pnt
        from OCP.TCollection import TCollection_ExtendedString

        if (kernel, agent, caption) == self.state:
            return
        for obj, _mode in self.objects():
            self.context.Erase(obj, False)
        self.state = (kernel, agent, caption)
        if caption:
            left = (self.kernel_r if kernel else self.agent_r) + CAPTION_GAP * self.scale
            if (caption, left) != self._caption_text:
                self._caption_text = (caption, left)
                self.caption.SetText(TCollection_ExtendedString(caption, True))
                self.caption.SetPosition(gp_Pnt(-left, 0.0, 0.0))
                self.caption.SetToUpdate()  # Display alone shows the text it was computed with
        for obj, mode in self.objects():
            self.context.Display(obj, mode, -1, False)  # no selection mode: never pickable
            self.context.Deactivate(obj)
        self.turn(self.angle)

    def turn(self, angle: float) -> None:
        """Turn the kernel's gear to ``angle`` (radians) and the agent's with it, meshed; nothing redrawn."""
        from OCP.gp import gp_Trsf, gp_Vec

        self.angle = angle
        kernel, agent, _caption = self.state
        if kernel:
            self.kernel.SetLocalTransformation(_rotation(angle))
        if agent:
            spin = self.agent_phase - angle * KERNEL_TEETH / AGENT_TEETH
            trsf = _rotation(spin)
            if kernel:  # beside the kernel's gear, meshed with it; alone it takes the kernel's place
                move = gp_Trsf()
                move.SetTranslation(gp_Vec(self.mesh_at[0], self.mesh_at[1], 0.0))
                trsf = move.Multiplied(trsf)
            self.agent.SetLocalTransformation(trsf)

    @contextmanager
    def hidden(self) -> Iterator[None]:
        """Leave the gears out of what is drawn inside (an offscreen render); nothing redrawn."""
        shown = self.objects()
        for obj, _mode in shown:
            self.context.Erase(obj, False)
        try:
            yield
        finally:
            for obj, mode in shown:
                self.context.Display(obj, mode, -1, False)
                self.context.Deactivate(obj)


def _rotation(angle: float) -> gp_Trsf:
    from OCP.gp import gp_Ax1, gp_Dir, gp_Pnt, gp_Trsf

    trsf = gp_Trsf()
    trsf.SetRotation(gp_Ax1(gp_Pnt(0, 0, 0), gp_Dir(0, 0, 1)), angle)
    return trsf


class BusyGear(QObject):
    """Turns the viewport's gears while the kernel (``log``'s ``KERNEL`` key) or an agent (``set_agent``) works."""

    def __init__(self, widget: OCCViewerWidget, log: ActivityLog | None = None):
        super().__init__(widget)
        self.widget = widget
        self.log = log or LOG
        self.agent = False
        # per side: when its current work began and when it was last seen busy (monotonic seconds), or None
        self._since: dict[str, float | None] = {"kernel": None, "agent": None}
        self._seen: dict[str, float | None] = {"kernel": None, "agent": None}
        self.wanted: tuple[bool, bool, str] = (False, False, "")
        self._last = time.monotonic()
        self._poll = QTimer(self, interval=POLL_MS)
        self._poll.timeout.connect(self.update)
        self._poll.start()
        self._frame = QTimer(self, interval=FRAME_MS)
        self._frame.timeout.connect(self._turn)

    def set_agent(self, busy: bool) -> None:
        """An agent's turn started (any agent) or every agent is idle."""
        if busy != self.agent:
            self.agent = busy
            self.update()

    @property
    def turning(self) -> bool:
        return self._frame.isActive()

    def _side(self, key: str, busy: bool, now: float) -> bool:
        """Whether ``key``'s gear shows: busy for ``SHOW_AFTER``, or idle for less than ``LINGER`` after that."""
        if busy:
            if self._since[key] is None:
                self._since[key] = now
            self._seen[key] = now
        elif self._seen[key] is not None and now - self._seen[key] >= LINGER:
            self._since[key] = self._seen[key] = None
        since = self._since[key]
        return since is not None and (self._seen[key] or now) - since >= SHOW_AFTER

    def update(self) -> None:
        now = time.monotonic()
        text = self.log.running(KERNEL)
        kernel = self._side("kernel", bool(text), now)
        agent = self._side("agent", self.agent, now)
        caption = (caption_of(text) or self.wanted[2]) if kernel else (AGENT_CAPTION if agent else "")
        self.wanted = (kernel, agent, caption)
        overlay = self._overlay()
        if overlay is None:
            self._frame.stop()
            return
        if overlay.state != self.wanted:
            overlay.show(*self.wanted)
            self.widget.redraw_overlay()
        if overlay.shown and not self._frame.isActive():
            self._last = now
            self._frame.start()
        elif not overlay.shown:
            self._frame.stop()

    def _overlay(self) -> GearOverlay | None:
        core = self.widget.core
        if core is None or not self.widget.view_started or core.closed:
            return None
        if core.gear is None:
            if not any(self.wanted[:2]):
                return None
            core.gear = GearOverlay(core.context, core.scale)
        return core.gear

    def _turn(self) -> None:
        now = time.monotonic()
        dt, self._last = min(now - self._last, 0.2), now
        overlay = self._overlay()
        if overlay is None or not overlay.shown:
            self._frame.stop()
            return
        if not self.widget.isVisible():
            return
        overlay.turn(overlay.angle + TURN * dt)
        self.widget.redraw_overlay()

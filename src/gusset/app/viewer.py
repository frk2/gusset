"""OCCT V3d/AIS viewer embedded in a Qt widget (hardware OpenGL).

Mouse: left-drag orbits, middle- or right-drag pans, the wheel zooms at the
cursor, a left click selects and Ctrl+click adds or removes. The view cube in
the top-right corner snaps to standard views. Selection filters choose which
of bodies, faces and edges are pickable.
"""

from __future__ import annotations

import ctypes
import math
import sys
from collections.abc import Callable, Iterator
from contextlib import contextmanager, nullcontext
from functools import lru_cache
from pathlib import Path
from typing import Any

from OCP.AIS import (
    AIS_DisplayMode,
    AIS_InteractiveContext,
    AIS_SelectionScheme,
    AIS_Shape,
    AIS_ViewCube,
)
from OCP.Aspect import (
    Aspect_DisplayConnection,
    Aspect_GFM_VER,
    Aspect_POM_Fill,
    Aspect_TOL_DASH,
    Aspect_TOL_SOLID,
    Aspect_TypeOfTriedronPosition,
)
from OCP.collections import Vec2_int
from OCP.Font import Font_FA_Bold
from OCP.Graphic3d import (
    Graphic3d_BufferType,
    Graphic3d_MaterialAspect,
    Graphic3d_NameOfMaterial,
    Graphic3d_TMF_TriedronPers,
    Graphic3d_TransformPers,
    Graphic3d_ZLayerId_Top,
    Graphic3d_ZLayerId_Topmost,
)
from OCP.Image import Image_AlienPixMap
from OCP.OpenGl import OpenGl_GraphicDriver
from OCP.Prs3d import Prs3d_Drawer, Prs3d_LineAspect, Prs3d_TypeOfHighlight
from OCP.Quantity import Quantity_Color, Quantity_TOC_RGB
from OCP.TCollection import TCollection_AsciiString
from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE, TopAbs_VERTEX
from OCP.V3d import V3d_TypeOfOrientation, V3d_View, V3d_Viewer
from PySide6.QtCore import QCoreApplication, QEasingCurve, QEvent, QPoint, Qt, QTimer, QVariantAnimation, Signal
from PySide6.QtGui import QMouseEvent, QOpenGLContext, QWheelEvent
from PySide6.QtWidgets import QWidget

from .. import topology
from ..geometry import indexed_map
from . import look, motion
from .diff_callouts import DiffCallouts
from .scene import BODY_COLORS, SceneItem, arrange, tag_group
from .theme import (
    ACCENT,
    CURRENT,
    HOVER_LIFT,
    HOVER_WIDTH,
    LINE_HOVER,
    LINE_PICK,
    MUTE,
    PICK_LIFT,
    PICK_WIDTH,
    lift,
    stronger,
)
from .turns import next_turn

VIEWS = {
    "iso": V3d_TypeOfOrientation.V3d_XposYnegZpos,
    "front": V3d_TypeOfOrientation.V3d_Yneg,
    "back": V3d_TypeOfOrientation.V3d_Ypos,
    "top": V3d_TypeOfOrientation.V3d_Zpos,
    "bottom": V3d_TypeOfOrientation.V3d_Zneg,
    "right": V3d_TypeOfOrientation.V3d_Xpos,
    "left": V3d_TypeOfOrientation.V3d_Xneg,
}


def sketch_view(kind: str | None, plane) -> Any:
    """The view a tool takes of its locked plane (a primary plane's name, or a sketch plane, ``references.basis``):
    Point and Line see it square-on, to draw on it; Axis sees it in the iso view, so an axis square to the plane shows
    as a line, not a dot (requested by Faraz on 2026-12-08). Any other plane (a part's face, a datum, a reference
    plane) is seen from its own side, as ``("eye", eye, up)``: square-on against its normal with its ``v`` up; for
    Axis tilted 45° from its normal toward the iso view, world Z up, so a face that looks away from the iso view is
    still seen from the front."""
    if isinstance(plane, dict):
        key = plane.get("key")
        if key in VIEWS and key in ("top", "front", "right"):
            return "iso" if kind == "axis" else key
        n, v = list(plane["n"]), list(plane["v"])
        if kind != "axis":
            return ("eye", tuple(n), tuple(v))
        iso = [1.0, -1.0, 1.0]
        along = sum(iso[i] * n[i] for i in range(3))
        side = [iso[i] - along * n[i] for i in range(3)]
        size = math.sqrt(sum(c * c for c in side))
        side = [c / size for c in side] if size > 1e-9 else list(plane["u"])
        eye = [n[i] + side[i] for i in range(3)]
        up = [0.0, 0.0, 1.0]
        norm = math.sqrt(sum(c * c for c in eye))
        if abs(eye[2]) / norm > 0.999:
            up = [0.0, 1.0, 0.0]
        return ("eye", tuple(round(c / norm, 9) for c in eye), tuple(up))
    return "iso" if kind == "axis" else plane


MODE_BODY = 0
MODE_FACE = AIS_Shape.SelectionMode_s(TopAbs_FACE)
MODE_EDGE = AIS_Shape.SelectionMode_s(TopAbs_EDGE)
MODE_VERTEX = AIS_Shape.SelectionMode_s(TopAbs_VERTEX)
CLICK_SLOP = 4
MARK_SLOP = 6  # how near (pixels) the cursor must come to a datum's, dimension's or joint glyph's line to hover it
MARKS = ("datum", "reference", "dimension", "constraint", "joint")  # what the viewer selects besides bodies
COSMETIC_CACHE = 64  # weld presentations kept for models not shown now (the project, open tasks)
HIGHLIGHT = CURRENT.highlight
NEUTRAL = (0.62, 0.61, 0.58)  # what lights up a body without a finish of its own (the highlight styles' fallback)
BEND_LINE = (0.80, 0.20, 0.15)
BACKGROUND = (CURRENT.view_top, CURRENT.view_bottom)  # gradient, top to bottom (the theme's)
GHOST_FASTENER = (0.42, 0.41, 0.38)
GHOST_CHANGED = (0.95, 0.50, 0.08)  # new holes in a bridged part
DIFF = CURRENT.diff  # a part diff: added and removed material, unexplained pins
DIFF_MODES = ("overlay", "side", "before", "after")
DIFF_CONTEXT = (0.20, 0.20, 0.20)  # a dark grey: what it is in front of shows through it
CONTEXT_FINISH = {"color": DIFF_CONTEXT, "metallic": 0.0, "roughness": 0.9}  # the parts around a diff
SHOW_ME_FADE = 0.86  # how see-through Show me leaves the parts it is not about  # the rest of the assembly around a part diff
FOCUS_AROUND = 0.5  # one change of a diff shown alone: how see-through the parts around it are (never hidden)
DIFF_GAP = 0.25  # side by side: the gap between before and after, as a share of the part's width
GLYPH_COLORS = {
    "rigid": (0.42, 0.41, 0.38),
    "revolute": (0.18, 0.44, 0.87),
    "linear": (0.16, 0.55, 0.30),
    "cylindrical": (0.10, 0.52, 0.56),
    "ball": (0.55, 0.30, 0.70),
}
GLYPH_WIDTH = 3.5


@lru_cache(maxsize=64)
def _body_anchor(shape):
    """Anchor near the part's weight centre without pointing into a void in tubes or concave shapes."""
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeVertex
    from OCP.BRepExtrema import BRepExtrema_DistShapeShape
    from OCP.BRepGProp import BRepGProp
    from OCP.GProp import GProp_GProps

    volume = GProp_GProps()
    BRepGProp.VolumeProperties_s(shape, volume)
    center = volume.CentreOfMass()
    distance = BRepExtrema_DistShapeShape(BRepBuilderAPI_MakeVertex(center).Vertex(), shape)
    return distance.PointOnShape2(1) if distance.IsDone() and distance.NbSolution() else center


def glyph_shape(joint_type: str, size: float):
    """Wire glyph of a joint in its frame's coordinates (z = the joint axis)."""
    from OCP.BRep import BRep_Builder
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeEdge
    from OCP.gp import gp_Ax2, gp_Circ, gp_Dir, gp_Pnt
    from OCP.TopoDS import TopoDS_Compound

    comp = TopoDS_Compound()
    builder = BRep_Builder()
    builder.MakeCompound(comp)

    def line(a, b) -> None:
        builder.Add(comp, BRepBuilderAPI_MakeEdge(gp_Pnt(*a), gp_Pnt(*b)).Edge())

    def circle(r: float, z: float = 0.0, normal=(0, 0, 1)) -> None:
        ax = gp_Ax2(gp_Pnt(0, 0, z), gp_Dir(*normal))
        builder.Add(comp, BRepBuilderAPI_MakeEdge(gp_Circ(ax, r)).Edge())

    s = size
    if joint_type == "rigid":
        line((0, 0, 0), (0.6 * s, 0, 0))
        line((0, 0, 0), (0, 0.6 * s, 0))
        line((0, 0, 0), (0, 0, 0.6 * s))
    elif joint_type == "revolute":
        line((0, 0, -0.4 * s), (0, 0, 1.2 * s))
        circle(0.3 * s)
        line((0.3 * s, 0, 0), (0.3 * s, 0.12 * s, 0.08 * s))  # turning arrow
    elif joint_type == "linear":
        line((0, 0, -0.8 * s), (0, 0, 0.8 * s))
        for z in (-0.8 * s, 0.8 * s):
            sign = 1 if z > 0 else -1
            line((0, 0, z), (0.12 * s, 0, z - sign * 0.2 * s))
            line((0, 0, z), (-0.12 * s, 0, z - sign * 0.2 * s))
    elif joint_type == "cylindrical":
        line((0, 0, -0.8 * s), (0, 0, 1.0 * s))
        circle(0.3 * s)
        line((0, 0, 1.0 * s), (0.12 * s, 0, 0.8 * s))
        line((0, 0, 1.0 * s), (-0.12 * s, 0, 0.8 * s))
    elif joint_type == "ball":
        circle(0.35 * s)
        circle(0.35 * s, normal=(1, 0, 0))
        circle(0.35 * s, normal=(0, 1, 0))
    return comp


def _orientation(cam):
    """The camera's orientation as a quaternion (its frame: right, up, back)."""
    from OCP.gp import gp_Mat, gp_Quaternion, gp_Vec

    d = gp_Vec(cam.Direction())
    up = gp_Vec(cam.OrthogonalizedUp())
    right = d.Crossed(up)
    back = d.Reversed()
    m = gp_Mat(right.X(), up.X(), back.X(), right.Y(), up.Y(), back.Y(), right.Z(), up.Z(), back.Z())
    return gp_Quaternion(m)


def blend_cameras(start, end, t: float, out) -> None:
    """Set ``out`` to the camera a fraction ``t`` (0-1) of the way from ``start`` to ``end``:
    the orientation turns along the shortest arc, the centre and distance move linearly and the
    zoom (scale) changes geometrically, so a glide feels even at any size."""
    from OCP.gp import gp_Dir, gp_Pnt, gp_QuaternionSLerp, gp_Vec

    t = min(max(t, 0.0), 1.0)
    q = gp_QuaternionSLerp.Interpolate_s(_orientation(start), _orientation(end), t)
    up = q.Multiply(gp_Vec(0, 1, 0))
    back = q.Multiply(gp_Vec(0, 0, 1))
    c0, c1 = start.Center(), end.Center()
    centre = gp_Pnt(c0.X() + (c1.X() - c0.X()) * t, c0.Y() + (c1.Y() - c0.Y()) * t, c0.Z() + (c1.Z() - c0.Z()) * t)
    dist = start.Distance() + (end.Distance() - start.Distance()) * t
    s0, s1 = start.Scale(), end.Scale()
    scale = s0 * (s1 / s0) ** t if s0 > 0 and s1 > 0 else s0 + (s1 - s0) * t
    out.Copy(end)
    out.SetEyeAndCenter(centre.Translated(back.Multiplied(dist)), centre)
    out.SetUp(gp_Dir(up))
    out.SetScale(scale)


def _glyph_joints(joints: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The solved joints whose axes and frames are drawn as glyphs."""
    return [j for j in joints if j.get("frame_a") and j.get("status") in ("ok", "loop_ok", "loop")]


def _hex_color(value: str) -> Quantity_Color:
    color = Quantity_Color()
    Quantity_Color.ColorFromHex_s(value, color)
    return color


def _color(rgb) -> Quantity_Color:
    return Quantity_Color(rgb[0], rgb[1], rgb[2], Quantity_TOC_RGB)


def _capsule(handle: int):
    """Wrap a native window handle (HWND) in a PyCapsule, as OCP's void* casts expect."""
    new = ctypes.pythonapi.PyCapsule_New
    new.restype = ctypes.py_object
    new.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_void_p]
    return new(handle, None, None)


def release_qt_gl() -> None:
    """Let go of Qt's OpenGL context before OCCT draws.

    OCCT makes its own GLX/WGL context current behind Qt's back. Qt caches which of its contexts is
    current per thread and skips ``makeCurrent`` when it believes its context still is, so once Qt
    composites a window with OpenGL (any Qt WebEngine view, such as the vendor browser) it would issue
    its GL calls into OCCT's context: OCCT's buffers and textures then fail ("glBufferData ... failed",
    "Main FBO ... initialization has failed") and the window flickers. Releasing Qt's context first
    clears that cache, so Qt makes its own context current again before its next GL call."""
    ctx = QOpenGLContext.currentContext()
    if ctx is not None:
        ctx.doneCurrent()


def is_geometry(key: str | None) -> bool:
    """Whether a mark's key is reference geometry a constraint can take: the assembly's reference (or a line's end),
    a primary plane, the Origin, or a part's datum."""
    return bool(key) and key.split(":", 1)[0] in ("reference", "datum")


class ViewerCore:
    """The OCCT viewer, view and interactive context bound to one native window.

    ``view``, ``viewer`` and ``context`` release Qt's OpenGL context (``release_qt_gl``) on every access, so
    each OCCT call that may draw, here or in the app, starts with Qt's cache clear."""

    _display: Aspect_DisplayConnection | None = None
    _driver: OpenGl_GraphicDriver | None = None
    closed = False  # close() ran: the core holds no OCCT object

    @property
    def view(self) -> V3d_View:
        release_qt_gl()
        return self._view

    @property
    def viewer(self) -> V3d_Viewer:
        release_qt_gl()
        return self._viewer

    @property
    def context(self) -> AIS_InteractiveContext:
        release_qt_gl()
        return self._context

    @staticmethod
    def make_driver() -> None:
        """The OpenGL driver every view shares (loads OpenGL and connects to the display: most of a tenth of a second)."""
        if ViewerCore._driver is None:
            ViewerCore._display = Aspect_DisplayConnection()
            ViewerCore._driver = OpenGl_GraphicDriver(ViewerCore._display, True)

    def __init__(self, window_handle: int, scale: float = 1.0, show: bool = True):
        ViewerCore.make_driver()
        self._viewer = V3d_Viewer(ViewerCore._driver)
        self._view: V3d_View = self.viewer.CreateView()
        if sys.platform == "win32":
            from OCP.WNT import WNT_Window

            self.window = WNT_Window(_capsule(window_handle))
        else:
            from OCP.Xw import Xw_Window

            self.window = Xw_Window(ViewerCore._display, int(window_handle))
        self.view.SetWindow(self.window)
        # Map the window only for a view on screen. Xw_Window::Map() bypasses Qt, so it would put a widget
        # that is not meant to be on screen (WA_DontShowOnScreen: the task report's pictures, the render CLI)
        # on the desktop as a blank top-level window; those render offscreen (render_png) unmapped.
        if show and not self.window.IsMapped():
            self.window.Map()
        # Draw only when asked. By default V3d_View draws a frame inside each camera call (SetProj,
        # FitAll even with update off, Rotation, Pan): a glide that sets its end camera first would
        # flash that end view before it starts from the old one (a click on a view cube face).
        self.view.SetImmediateUpdate(False)
        self.view.SetProj(VIEWS["iso"])
        self.quality = look.quality(self.view)  # "high" on a hardware GPU: the ground and its shadow
        look.setup_lights(self.viewer, self.quality)
        self.pbr = look.setup_view(self.view, ViewerCore._driver, self._set_background, self.quality)
        self._set_background()
        self._context = AIS_InteractiveContext(self.viewer)
        look.setup_meshing(self.context.DefaultDrawer(), self.quality)
        self.ground = look.Ground(self.context) if self.quality == "high" else None
        self.context.SetDisplayMode(AIS_DisplayMode.AIS_Shaded.value, False)
        self.context.SetAutoActivateSelection(False)
        # The highlight styles' shape (layer, mode, see-through); each body gets their colour from its own finish,
        # a little brighter (``_style_highlights``), and anything else lit falls back on a neutral grey lifted alike.
        dyn = self.context.HighlightStyle(Prs3d_TypeOfHighlight.Prs3d_TypeOfHighlight_LocalDynamic)
        # Match whole-body hover: redraw immediately without clearing the scene's depth buffer.
        dyn.SetZLayer(Graphic3d_ZLayerId_Top)
        dyn.SetColor(_color(lift(NEUTRAL, HOVER_LIFT)))
        dyn.SetDisplayMode(AIS_DisplayMode.AIS_Shaded.value)
        dyn.SetTransparency(0.4)
        dyn2 = self.context.HighlightStyle(Prs3d_TypeOfHighlight.Prs3d_TypeOfHighlight_Dynamic)
        dyn2.SetColor(_color(lift(NEUTRAL, HOVER_LIFT)))
        dyn2.SetTransparency(0.3)
        for kind in (
            Prs3d_TypeOfHighlight.Prs3d_TypeOfHighlight_LocalSelected,
            Prs3d_TypeOfHighlight.Prs3d_TypeOfHighlight_Selected,
        ):
            sel = self.context.HighlightStyle(kind)
            sel.SetColor(_color(lift(NEUTRAL, PICK_LIFT)))
            sel.SetDisplayMode(AIS_DisplayMode.AIS_Shaded.value)
            sel.SetTransparency(0.0)
        self._hilight_drawers: dict[tuple[str, bool, bool], Prs3d_Drawer] = {}
        self._materials: dict[str, Graphic3d_MaterialAspect] = {}
        self.scale = scale
        self.cube = AIS_ViewCube()
        self.cube.SetBoxColor(_color(CURRENT.cube[0]))
        self.cube.SetTextColor(_color(CURRENT.cube[1]))
        self._scale_cube(scale)
        self.context.Display(self.cube, 0, 0, False)
        self.items: dict[str, SceneItem] = {}
        self.ais: dict[str, AIS_Shape] = {}
        self.overlays: list[AIS_Shape] = []
        self.highlights: list[tuple[str, AIS_Shape]] = []  # (reference id, presentation)
        self.glyphs: dict[str, AIS_Shape] = {}  # joint name -> glyph
        self.glyph_joints: list[dict[str, Any]] = []
        self.glyph_segments: dict[str, list[tuple[Any, Any]]] = {}  # joint name -> its glyph's lines (own frame)
        self.joints: list[dict[str, Any]] = []  # the assembly's joints (a selected joint's reference)
        self.show_glyphs = True
        from .annotations import Annotations

        self.annotations = Annotations(self.context, scale)  # datums, dimensions and constraints (always drawn)
        # Selected besides bodies (each a key: "datum:<instance>/<name>", "reference:<name>", "dimension:<name>",
        # "constraint:<name>" or "joint:<name>"), and the one under the cursor. The viewer finds them on the screen
        # (``mark_at``), before any part: they are drawn over the parts.
        self.marks: list[str] = []
        self.mirror_pick = False  # the pair's Symmetric…: a plain click on a plane, axis or line adds it as the third
        self.mark_hover: str | None = None
        # Show me (``show_me``): the measured dimensions it draws, and the presentations it faded with what they were
        self.show_me_marks = Annotations(self.context, scale)
        self.show_me_marks.references_visible = False
        self.show_me_state: dict[str, Any] | None = None
        self.filters = {"body": True, "face": True, "edge": False, "vertex": False}
        # The bodies' selection (what hover and picks find) is made after a scene shows, not with it: it builds a
        # sensitive copy of each face's triangles, ~0.06 s of a big model's first view. ``defer_selection`` (the
        # widget's ``next_turn``) runs ``ensure_selection`` in a later turn; anything that picks makes it at once.
        self.defer_selection: Callable[[Callable[[], None]], None] | None = None
        self._selection_due = False
        self.dimension_mode = False  # the Dimension tool: hover snaps, clicks pick (app/dimension_tool.py)
        from .dimension_tool import Snapper

        self.snapper = Snapper(self)
        from .reference_tool import ReferenceTool

        self.reftool = ReferenceTool(self)  # the Point, Axis and Plane tools (app/reference_tool.py)
        self.cosmetic_specs: list[dict[str, Any]] = []  # the assembly's cosmetics (weld beads; app/cosmetics.py)
        self.cosmetic_ais: list[tuple[str, Any]] = []  # (instance, presentation), never pickable
        self.diff_welds: list[tuple[dict, Any, bool]] = []  # (weld, placement, removed ghost)
        self.diff_weld_ais: list[Any] = []
        # (mesh file's name, finishes) -> each instance's presentations, the most recently drawn last. The names are content keys
        # (assembly/welds.py), the same in the project and a task's sandbox, so switching between them reuses
        # the beads instead of building them again on the UI thread (most of a second on a welded frame)
        self._cosmetic_cache: dict[tuple, list[list[Any]]] = {}
        self.thread_ais: list[tuple[str, Any]] = []  # (item, a thread's ridges): never pickable
        self._thread_cache: dict[tuple, Any] = {}  # (item, thread, finish) -> presentation
        self.show_cosmetics = True
        self.ghosts: list[AIS_Shape] = []  # a bridge variant's preview (not pickable)
        self.ghost_spec: dict[str, Any] | None = None
        self._ghost_shapes: dict[str, Any] = {}
        self.drag_marks: list[AIS_Shape] = []  # a Ctrl-drag: the ghost where it started, the band (``set_drag``)
        self.drag_ghost: AIS_Shape | None = None
        self.diff_callouts = DiffCallouts(self.viewer.StructureManager())
        from .markup import MarkupOverlay

        self.markup = MarkupOverlay(self.viewer.StructureManager(), scale)  # Mark up's pen lines
        self.markup_mode = False  # Mark up: a left drag draws with the pen; the view holds still once there is one
        self.diff_ais: list[Any] = []  # a part diff's presentations
        self.diff_bodies: list[tuple[Any, Any, Any, str, str, str]] = []  # (ais, shape, placement, side, part,
        # kind): marks pick these
        self.diff_spec: dict[str, Any] | None = None
        self.diff_box = None  # the shown part's world bounding box in diff mode (fit_diff)
        self.diff_changes: list = []  # (shape, placement) of the added and removed material drawn (fit_change)
        self.diff_items: list[dict[str, Any]] = []  # the shown diff's changes (taskdiff.change_items), with bubbles
        self.diff_focus_box = None  # the change shown alone (``focus``): what fit_diff frames
        self._diff_placed: list = []  # where each diff body's pins are
        self._diff_swapped: dict[str, tuple[Any, Any]] = {}  # instance -> the scene's own (item, presentation)
        self.diff_owner: dict[int, str] = {}  # id(a diff presentation) -> the instance or part it shows (Show me)
        self.gear = None  # the busy gears in the corner (app/busy_gear.py: GearOverlay), made when they first show
        self.hint_label = None  # a tool's hint in the bottom-left corner (``set_hint``): the Dimension tool's
        self.hint = ""  # its text

    def _material(self, provenance: dict[str, Any]) -> Graphic3d_MaterialAspect:
        name = look.finish_name(provenance)
        if name not in self._materials:
            self._materials[name] = look.material(look.finishes()[name])
        return self._materials[name]

    def _ground_aside(self):
        """Fit to the scene without the ground (``look.Ground.aside``)."""
        return self.ground.aside(self.view) if self.ground is not None else nullcontext()

    def _set_background(self) -> None:
        self.view.SetBgGradientColors(_color(BACKGROUND[0]), _color(BACKGROUND[1]), Aspect_GFM_VER, False)

    def _scale_cube(self, scale: float) -> None:
        self.cube.SetSize(55 * scale)
        self.cube.SetFontHeight(max(6, int(11 * scale)))
        self.cube.SetTransformPersistence(
            Graphic3d_TransformPers(
                Graphic3d_TMF_TriedronPers,
                Aspect_TypeOfTriedronPosition.Aspect_TOTP_RIGHT_UPPER,
                Vec2_int(int(85 * scale), int(85 * scale)),
            )
        )

    # ------------------------------------------------------------------ scene
    def items_for(self, name: str) -> list[SceneItem]:
        """The scene items a name means: the instance of that name, else every instance of the
        part or component of that name (references from DFM findings name the part)."""
        if name in self.items:
            return [self.items[name]]
        return [i for i in self.items.values() if i.source == name]

    def _look_key(self, item: SceneItem) -> tuple:
        """What a body's presentation shows besides its shape: a body keeps its presentation while this holds."""
        spec = look.finish(item.provenance)
        return (look.finish_name(item.provenance), float(spec.get("transparency") or 0.0), look.edge_color(spec),
                item.flat, self.quality)

    def set_scene(self, items: list[SceneItem], joints: list[dict[str, Any]] | None = None,
                  cosmetics: list[dict[str, Any]] | None = None, annotations: dict[str, Any] | None = None,
                  fit: bool | list[str] = False) -> None:
        """Show a build: its bodies with their joint glyphs, cosmetics and annotations, each drawn once and the view
        redrawn once (one call each redrew a big model four times, and froze the UI for most of a second)."""
        from .cosmetics import welds

        self.joints = list(joints or [])
        self.glyph_joints = _glyph_joints(self.joints)
        self.cosmetic_specs = welds(cosmetics)
        self.annotations.data = annotations or {}
        self.annotations.moving = {}  # a dragged dimension's new place is saved in what came now
        self.set_items(items, fit=fit)

    def set_items(self, items: list[SceneItem], fit: bool | list[str] = False) -> None:
        """Show ``items`` with the scene's joint glyphs, cosmetics and annotations, and redraw once. ``fit``: fit the
        view to everything (True) or to the named items."""
        if self.show_me_state is not None:
            self.show_me_state = None  # its presentations go with the scene
            self.show_me_marks.clear()
            if self.diff_spec is None:
                self.diff_callouts.clear()
        self.clear_highlight(redraw=False)
        self._swap_out()  # a diff's builds in the scene's place: the scene's own again (set_diff swaps them back)
        # a body whose shape is the one shown (``scene.read_shape``: same bytes) keeps its presentation as it is:
        # building it again (meshing, presenting) is most of what showing a big model costs on the UI thread
        kept: dict[str, AIS_Shape] = {}
        if self.diff_spec is None:  # a diff restyles the bodies it shows: build them afresh
            for item in items:
                prev, ais = self.items.get(item.name), self.ais.get(item.name)
                if (prev is not None and ais is not None and prev.shape is item.shape
                        and self._look_key(prev) == self._look_key(item)):
                    kept[item.name] = ais
        self.context.ClearDetected(False)  # as when the bodies were removed: a new build starts unselected
        self.context.ClearSelected(False)
        for ais in [a for n, a in self.ais.items() if kept.get(n) is not a] + self.overlays + list(self.glyphs.values()):
            self.context.Remove(ais, False)
        self.items, self.ais, self.overlays, self.glyphs = {}, {}, [], {}
        arrange(items)
        for item in items:
            ais = kept.get(item.name)
            if ais is not None:
                ais.SetLocalTransformation(item.trsf())
                if not self.context.IsDisplayed(ais):
                    self._display_body(ais)
            else:
                ais = AIS_Shape(item.shape)
                ais.SetLocalTransformation(item.trsf())
                ais.SetMaterial(self._material(item.provenance))
                spec = look.finish(item.provenance)
                see_through = float(spec.get("transparency") or 0.0)
                if see_through:
                    ais.SetTransparency(see_through)  # a mock part: not the real thing yet
                look.body_edges(ais.Attributes(), spec, self.quality)
                self._display_body(ais)
            self.items[item.name] = item
            self.ais[item.name] = ais
            if item.overlay is not None:
                lines = AIS_Shape(item.overlay)
                lines.SetLocalTransformation(item.trsf())
                lines.SetColor(_color(BEND_LINE))
                lines.SetWidth(2.0)
                lines.Attributes().SetWireAspect(Prs3d_LineAspect(_color(BEND_LINE), Aspect_TOL_DASH, 2.0))
                lines.SetZLayer(Graphic3d_ZLayerId_Topmost)
                self.context.Display(lines, AIS_DisplayMode.AIS_WireFrame.value, -1, False)
                self.overlays.append(lines)
        if self.defer_selection is None:
            self.apply_filters()
        else:
            self._selection_due = True
            self.defer_selection(self.ensure_selection)
        self._draw_glyphs()
        self._draw_cosmetics()
        self.annotations.items = dict(self.items)
        self._draw_annotations()
        self.snapper.clear()  # picks were on the shapes shown before
        self.reftool.draw()  # the primary planes' size follows the model
        if self.diff_spec is not None:
            self.set_diff(self.diff_spec, redraw=False)
        if isinstance(fit, list):
            self.fit_to(fit, redraw=False)
        elif fit:
            self.fit(redraw=False)
        self.redraw()

    # ------------------------------------------------------------------ diff
    def set_diff(self, spec: dict[str, Any] | None, redraw: bool = True) -> None:
        """Show one part's diff in place, a whole task's, or (None) the scene again.

        One part: ``part`` (its own items are hidden), ``placement`` (a placement list; default: where the scene
        shows the part, else its origin), BREP paths ``before``, ``after``, ``added`` and ``removed``, ``pins``
        [{label, point, points (part coordinates), unexplained, side, text}] and ``provenance`` for the part's finish.
        A whole task (``taskdiff.task_spec``): ``bodies``, each like one part with its ``instance``, ``placement``,
        ``kind`` and ``label`` (drawn with a dashed outline, or a name balloon in an additions-only review),
        ``pins`` in world coordinates (the assembly's
        changes), and ``hide`` and ``hide_sources``, the scene's instances the diff draws itself.
        Both: ``mode`` (overlay: after with added material green and removed red; before; after; side: before and
        after next to each other, one part only) and ``context``: how see-through the rest of the scene is (0
        solid, 1 hidden). ``user_hidden``: the instances the user hid in the diff (Hide, Isolate): neither the scene's
        nor the diff's build of them is drawn, and a change about nothing else loses its bubble.

        The build a diff shows of each scene instance it touched takes that instance's place in the scene
        (``_swap_in``): it is an ordinary body, so selection, Mark up, the Dimension and Measure tools and the
        reference tools pick it as in the model; the rest of the scene stays pickable too. What is not in the scene
        (a removed instance, a moved one's old place, the before build side by side) is drawn and not pickable.

        ``bubbles`` (the app): the changes (``taskdiff.change_items``) are numbered bubbles instead of captions, and
        ``focus`` (a change's key) shows that change alone: its material, its instances tinted by kind, no bubbles;
        ``fit_diff`` then frames it (``diff_focus_box``), and its note is written on the model beside it."""
        self.clear_show_me(redraw=False)
        self.diff_callouts.clear()
        self.diff_owner = {}
        for ais in self.diff_ais:
            self.context.Remove(ais, False)
        self._swap_out()
        self.diff_ais = []
        self.diff_bodies = []
        self.diff_changes = []
        self.diff_welds = []
        self.diff_box = None
        self.diff_focus_box = None
        self.diff_items = []
        was = self.diff_spec
        self.diff_spec = spec
        if spec is not None:
            self._draw_cosmetics()  # replace live cosmetics with the comparison's own
        if spec is None:
            if was is not None:
                for name, ais in self.ais.items():
                    if not self.context.IsDisplayed(ais):
                        self.context.Display(ais, AIS_DisplayMode.AIS_Shaded.value, MODE_BODY, False)
                    base = float(look.finish(self.items[name].provenance).get("transparency") or 0.0)
                    self._paint(ais, None, self.items[name].provenance)
                    self.context.SetTransparency(ais, base, False)
                for ais in self.overlays:
                    if not self.context.IsDisplayed(ais):
                        self.context.Display(ais, AIS_DisplayMode.AIS_WireFrame.value, -1, False)
                self.apply_filters()
                self._draw_glyphs()
                self._draw_cosmetics()
                self._draw_diff_welds()
                self._draw_annotations()
            if redraw:
                self.redraw()
            return
        from OCP.Bnd import Bnd_Box
        from OCP.gp import gp_Trsf

        from ..taskdiff import change_items

        task = "bodies" in spec
        bodies = spec["bodies"] if task else [spec]
        hidden = set(spec.get("hide") or [])
        hidden_sources = set(spec.get("hide_sources") or [])
        off = set(spec.get("user_hidden") or [])  # what the user hid in the diff: drawn neither way
        placed = []
        claimed: set[str] = set()
        for b in bodies:
            mine = ([self.items[b["instance"]]] if b.get("instance") in self.items else
                    [] if b.get("instance") else
                    [i for i in self.items.values() if i.source == b.get("part") or i.name == b.get("part")])
            if not b.get("instance"):
                hidden.update(i.name for i in mine)
            if b.get("placement") is not None:
                from ..assembly.pose import from_list

                trsf = from_list(b["placement"])
            elif mine:
                trsf = mine[0].trsf()
            else:
                trsf = gp_Trsf()
            # the scene instance whose place this body's build takes (the first body of each)
            slot = next((i.name for i in mine if i.name not in claimed), None)
            if slot is not None:
                claimed.add(slot)
            placed.append((b, trsf, slot))
        context = float(spec.get("context", 0.85))
        bubbles = bool(spec.get("bubbles"))
        items = change_items(spec) if bubbles else []
        focus = next((it for it in items if it["key"] == spec.get("focus")), None)
        shown = [focus] if focus is not None else items
        material = {i for it in shown for i in it["bodies"]} if bubbles else None
        tints = {n: k for n, k in (self._diff_tints(shown, joined=focus is not None) if bubbles else {}).items()
                 if n not in off}
        # one change shown alone: the parts around it a little see-through, so what they hide (a shaft in its
        # bearing, a pocket inside a part) shows through them; the parts the change is about stay solid
        around = FOCUS_AROUND if focus is not None else 0.0
        for name, ais in self.ais.items():
            self.context.Deactivate(ais)
            item = self.items[name]
            if (name in hidden or name in off or item.source in hidden_sources
                    or (context >= 0.99 and name not in tints)):
                self.context.Erase(ais, False)
            else:
                if not self.context.IsDisplayed(ais):
                    self.context.Display(ais, AIS_DisplayMode.AIS_Shaded.value, -1, False)
                if name in tints:  # an instance a change is about, outside the diffed builds: in its colour
                    self._paint(ais, tints[name])
                    self.context.SetTransparency(ais, 0.0, False)
                else:
                    self._see_through(ais, max(context, around))
        for ais in self.overlays + list(self.glyphs.values()):
            self.context.Erase(ais, False)
        self._draw_annotations()  # a diff shows the change, not the datums and dimensions (but for the tools)
        mode = spec.get("mode") if spec.get("mode") in DIFF_MODES else "overlay"
        additions = bool(spec.get("additions_only"))
        if additions:
            mode = "after"
        elif mode == "side" and len(bodies) > 1:
            mode = "overlay"  # side by side is for one part
        box = Bnd_Box()
        captions = bool(spec.get("task") or spec.get("captions")) and not bubbles  # report thumbnails: numbers only
        self._diff_placed = []
        for i, (b, trsf, slot) in enumerate(placed):
            if (b.get("instance") or slot) in off:
                self._diff_placed.append(trsf)  # hidden by the user: not drawn (its changes keep their index)
                continue
            where = self._diff_body(b, trsf, mode, box, outline=task and not additions and not bubbles,
                                    identify=task and additions and not bubbles, captions=captions, slot=slot,
                                    material=material is None or i in material,
                                    tint=tints.get(b.get("instance") or slot or ""), pins=not bubbles,
                                    dim=0.0 if material is None or i in material
                                    or tints.get(b.get("instance") or slot or "") else around)
            self._diff_placed.append(where)
        if task:
            self._diff_weld_placements(spec, mode)
        if off:  # a hidden part's weld beads go with it, as in the model
            self.diff_welds = [w for w in self.diff_welds if w[0].get("instance") not in off]
        self._draw_diff_welds(box)
        for pin in spec.get("pins") or [] if task and not bubbles else []:
            self._pin(pin, gp_Trsf(), captions)
        self.diff_box = None if box.IsVoid() else box
        if bubbles:
            self.diff_items = items
            owners = [b.get("instance") or slot for b, _, slot in placed]

            def gone(it: dict[str, Any]) -> bool:
                """A change about nothing the diff still shows: every instance and build it is about hidden."""
                about = set(it["instances"]) | {owners[i] for i in it["bodies"] if i < len(owners)}
                return bool(off) and bool(about) and about <= off

            if focus is None:
                for it in items:
                    if gone(it):
                        continue
                    points = self._item_anchors(it)
                    if points:
                        self.diff_callouts.add(None, {"label": it["label"], "bubble": it["kind"]}, points)
            else:
                self.diff_focus_box = self._item_box(focus)
                points = self._item_anchors(focus, limit=2)
                if points and focus.get("text"):  # Show me on a change: its note on the model, as the list words it
                    self.diff_callouts.add(None, {"label": focus["label"] if focus["label"] != "?" else "",
                                                  "text": focus["text"]}, points)
        self.apply_filters()
        if redraw:
            self.redraw()

    # what a change's colour is in the viewport
    KIND_COLOR = {"added": "added", "removed": "removed", "changed": "changed", "unexplained": "unlisted"}

    def _tint(self, kind: str) -> Graphic3d_MaterialAspect:
        material = Graphic3d_MaterialAspect(Graphic3d_NameOfMaterial.Graphic3d_NameOfMaterial_Plastified)
        material.SetColor(_color(DIFF[self.KIND_COLOR.get(kind, "changed")]))
        return material

    def _paint(self, ais, kind: str | None, provenance: dict[str, Any] | None = None) -> None:
        """A body in a change's colour (``kind``), or (None) in its own finish (``provenance``) again. A physical
        material keeps its own colour, so the colour is set on the presentation too."""
        if kind:
            ais.SetMaterial(self._tint(kind))
            ais.SetColor(_color(DIFF[self.KIND_COLOR.get(kind, "changed")]))
        else:
            if ais.HasColor():
                ais.UnsetColor()
            ais.SetMaterial(self._material(provenance or {}))

    def _world_box(self, name: str):
        """An instance's world bounding box, as the scene shows it (None when it is not in the scene)."""
        from OCP.Bnd import Bnd_Box
        from OCP.BRepBndLib import BRepBndLib
        from OCP.TopLoc import TopLoc_Location

        item = self.items.get(name)
        if item is None:
            return None
        box = Bnd_Box()
        BRepBndLib.Add_s(item.shape.Moved(TopLoc_Location(item.trsf())), box)
        return None if box.IsVoid() else box

    def _small(self, names: list[str]) -> list[str]:
        """The instances among ``names`` a change is about rather than set in: of two or more, all but the largest,
        and none more than three times the size of the smallest (a joint between a bolt and a frame: the bolt)."""
        sized = []
        for n in names:
            box = self._world_box(n)
            if box is not None:
                sized.append((box.CornerMin().Distance(box.CornerMax()), n))
        if len(sized) < 2:
            return [n for _, n in sized]
        sized.sort()
        return [n for d, n in sized[:-1] if d <= 3.0 * max(sized[0][0], 1e-6)]

    def _diff_tints(self, shown: list[dict[str, Any]], joined: bool) -> dict[str, str]:
        """The instances the shown changes are about, each with its change's kind: the instances a change added,
        removed or moved; with ``joined`` (one change opened), else the smaller ones a joint, constraint or
        dimension involves (among every change they would read as new parts)."""
        tints: dict[str, str] = {}
        for it in shown:
            if it["kind"] == "unexplained":
                continue
            for n in it["subjects"] or (self._small(it["instances"]) if joined else []):
                tints.setdefault(n, it["kind"])
        return tints

    def _item_points(self, it: dict[str, Any], world: bool | None = None) -> list:
        """A change's points in world coordinates (``gp_Pnt``): its pins' targets where their bodies are drawn;
        ``world``: only the assembly's (True) or only the parts' (False)."""
        from OCP.gp import gp_Pnt, gp_Trsf

        out = []
        for t in it["targets"]:
            on_body = t["body"] is not None and t["body"] < len(self._diff_placed)
            if world is not None and world == on_body:
                continue
            where = self._diff_placed[t["body"]] if on_body else gp_Trsf()
            out += [gp_Pnt(*[float(v) for v in p]).Transformed(where) for p in t["points"] if p]
        return out

    def _item_frame(self, it: dict[str, Any]) -> list:
        """The world boxes of the instances a change is about (what its bubble and zoom fall back on)."""
        names = it["subjects"] or self._small(it["instances"]) or it["instances"]
        return [b for b in (self._world_box(n) for n in names) if b is not None]

    def _item_anchors(self, it: dict[str, Any], limit: int = 4) -> list:
        """Where a change's bubble goes: its points on the parts, and the assembly's points that lie on or near the
        instances it is about (a joint with no frame of its own sits at the origin); else the middle of the first
        of those instances. Each distinct point once, up to ``limit``."""
        from OCP.gp import gp_Pnt

        frames = self._item_frame(it)

        def near(p) -> bool:
            for f in frames:
                g = f.CornerMin().Distance(f.CornerMax()) * 0.1
                lo, hi = f.CornerMin(), f.CornerMax()
                if (lo.X() - g <= p.X() <= hi.X() + g and lo.Y() - g <= p.Y() <= hi.Y() + g
                        and lo.Z() - g <= p.Z() <= hi.Z() + g):
                    return True
            return not frames

        points = self._item_points(it, world=False) + [p for p in self._item_points(it, world=True) if near(p)]
        if not points and frames:
            lo, hi = frames[0].CornerMin(), frames[0].CornerMax()
            points = [gp_Pnt((lo.X() + hi.X()) / 2, (lo.Y() + hi.Y()) / 2, (lo.Z() + hi.Z()) / 2)]
        out = []
        for p in points:
            if all(p.Distance(q) > 1e-6 for q in out):
                out.append(p)
        return out[:limit]

    def _item_box(self, it: dict[str, Any]):
        """What a zoom onto one change frames: its points and changed regions, the instances it is about, and at
        least a margin around a point (a joint, a dimension's end) the size of the smaller instance it involves."""
        from OCP.Bnd import Bnd_Box
        from OCP.gp import gp_Pnt

        box = Bnd_Box()
        for p in self._item_anchors(it, limit=64):
            box.Add(p)
        for t in it["targets"]:
            if t["body"] is None or t["body"] >= len(self._diff_placed):
                continue
            where = self._diff_placed[t["body"]]
            for lo, hi in t["boxes"]:
                for x in (lo[0], hi[0]):
                    for y in (lo[1], hi[1]):
                        for z in (lo[2], hi[2]):
                            box.Add(gp_Pnt(x, y, z).Transformed(where))
        frames = self._item_frame(it)
        if it["subjects"]:
            for f in frames:
                box.Add(f)
        if box.IsVoid():
            return None
        size = box.CornerMin().Distance(box.CornerMax())
        whole = self.diff_box.CornerMin().Distance(self.diff_box.CornerMax()) if self.diff_box is not None else 100.0
        least = min([f.CornerMin().Distance(f.CornerMax()) for f in frames], default=0.15 * whole)
        pad = max(0.0, (max(least * 0.6, 0.04 * whole, 5.0) - size) / 2)
        if pad:
            box.Enlarge(pad)
        return box

    def _swap_in(self, slot: str, shape, where, tint: str | None):
        """Show ``shape`` at ``where`` in place of the scene instance ``slot``: a scene item like it (same name,
        part, datums), so every tool picks it as that instance. ``_swap_out`` puts the scene's own back."""
        from dataclasses import replace

        item, original = self.items[slot], self.ais[slot]
        self._diff_swapped[slot] = (item, original)
        self.context.Erase(original, False)
        swapped = replace(item, shape=shape, placement=where, offset=(0.0, 0.0, 0.0), flat=False, overlay=None)
        ais = AIS_Shape(shape)
        ais.SetLocalTransformation(where)
        self._paint(ais, tint, item.provenance)
        look.body_edges(ais.Attributes(), look.finish(item.provenance), self.quality)
        self._display_body(ais)
        self.items[slot], self.ais[slot] = swapped, ais
        self.snapper.clear()
        return ais

    def _swap_out(self) -> None:
        for slot, (item, original) in self._diff_swapped.items():
            ais = self.ais.get(slot)
            if ais is not None and ais is not original:
                self.context.Remove(ais, False)
            self.items[slot], self.ais[slot] = item, original
        if self._diff_swapped:
            self.snapper.clear()
        self._diff_swapped = {}

    def _diff_body(self, spec: dict[str, Any], trsf, mode: str, box, *, outline: bool, identify: bool,
                   captions: bool, slot: str | None = None, material: bool = True, tint: str | None = None,
                   pins: bool = True, dim: float = 0.0):
        """Draw one part's diff at ``trsf`` (``set_diff``) and add what it shows to ``box``; returns where its
        pins are (``trsf``, or the before copy's place in Before). The build shown takes the place of the scene
        instance ``slot``; ``material``: show its added and removed material; ``tint``: the build in a change's
        colour; ``dim``: how see-through the build is (a part around the change shown alone)."""
        from OCP.BRepBndLib import BRepBndLib
        from OCP.gp import gp_Trsf, gp_Vec
        from OCP.TopLoc import TopLoc_Location

        if mode == "before" and spec.get("additions_only"):
            return trsf
        shapes = {k: self._ghost_shape(spec[k]) for k in ("before", "after", "added", "removed") if spec.get(k)}
        side_shift = gp_Trsf()
        if mode == "side" and "before" in shapes and "after" in shapes:
            from ..geometry import bbox

            sb, sa = bbox(shapes["before"]), bbox(shapes["after"])
            width = max(sb["size"][0], sa["size"][0], 1.0)
            side_shift.SetTranslation(gp_Vec(-(sa["min"][0] - sb["min"][0]) - width * (1 + DIFF_GAP), 0, 0))
        before_trsf = trsf.Multiplied(side_shift)
        if mode == "before" and spec.get("before_placement"):  # a whole task's Before: where the assembly had it
            from ..assembly.pose import from_list

            trsf = before_trsf = from_list(spec["before_placement"])
        if "welds" in spec:
            self._diff_weld_placements(spec, mode, before_trsf, trsf)
        provenance = spec.get("provenance") or {}
        part = spec.get("part") or ""
        kind = spec.get("kind") or "part"
        main = "before" if mode == "before" else "after"

        owner = slot or spec.get("instance") or part

        def body(key: str, where) -> None:
            if key == main and slot is not None and slot in self.items and slot not in self._diff_swapped:
                ais = self._swap_in(slot, shapes[key], where, tint)
            else:
                ais = AIS_Shape(shapes[key])
                ais.SetLocalTransformation(where)
                self._paint(ais, tint, provenance)
                look.body_edges(ais.Attributes(), look.finish(provenance), self.quality)
                self.context.Display(ais, AIS_DisplayMode.AIS_Shaded.value, MODE_BODY, False)
                self.context.Deactivate(ais)  # not in the model: pickable only while marks are picked (pick_refs)
                self.diff_ais.append(ais)
                self.diff_owner[id(ais)] = owner
            if dim:  # a part in the way of the change shown alone: see-through grey, as the rest of the scene
                self._see_through(ais, dim)
            self.diff_bodies.append((ais, shapes[key], where, key, part, kind))

        def change(key: str, where, transparency: float) -> None:
            if not material:
                return
            color = _color(DIFF[key])
            ais = AIS_Shape(shapes[key])
            ais.SetLocalTransformation(where)
            mat = Graphic3d_MaterialAspect(Graphic3d_NameOfMaterial.Graphic3d_NameOfMaterial_Plastified)
            mat.SetColor(color)
            ais.SetMaterial(mat)
            ais.SetColor(color)
            if transparency:
                ais.SetTransparency(transparency)
            ais.Attributes().SetFaceBoundaryDraw(True)
            ais.Attributes().SetFaceBoundaryAspect(Prs3d_LineAspect(color, Aspect_TOL_SOLID, 1.5))
            ais.SetPolygonOffsets(Aspect_POM_Fill, -1.0, -2.0)  # wins over the part's coincident faces
            if spec.get("highlight_hidden"):
                ais.SetZLayer(Graphic3d_ZLayerId_Topmost)  # show a tiny repair even behind the part's surface
            self.context.Display(ais, AIS_DisplayMode.AIS_Shaded.value, -1, False)
            self.diff_ais.append(ais)
            self.diff_owner[id(ais)] = owner
            self.diff_changes.append((shapes[key], where))

        ghost = bool(spec.get("ghost"))  # a moved instance's old place: in the overlay only see-through red
        if mode in ("overlay", "after", "side") and "after" in shapes:
            body("after", trsf)
            if "added" in shapes:
                change("added", trsf, 0.0)
        if mode in ("before", "side") and "before" in shapes:
            body("before", before_trsf if mode == "side" else trsf)
        if "removed" in shapes:
            if mode in ("before", "side"):
                change("removed", before_trsf if mode == "side" else trsf, 0.0)
            elif mode == "overlay":
                change("removed", trsf, 0.45)
        if mode == "overlay" and "after" not in shapes and "before" in shapes and not ghost:
            body("before", trsf)  # a deleted part: what was there
        if mode == "after" and "after" not in shapes and "removed" in shapes and not ghost:
            change("removed", trsf, 0.45)
        if identify and "after" in shapes:
            name = (spec.get("instance") or part).replace("_", " ")
            if name:
                point = _body_anchor(shapes["after"]).Transformed(trsf)
                self.diff_callouts.add(None, {"label": name, "addition": True}, [point])
        elif pins:
            for pin in spec.get("pins") or []:
                where = before_trsf if (mode == "side" and pin.get("side") == "removed") else trsf
                self._pin(pin, where, captions, part or None)
        from OCP.Bnd import Bnd_Box

        mine = Bnd_Box()
        for key, shape in shapes.items():
            if ghost and not material and mode != "before":
                continue  # a moved instance's old place frames the view only with its change
            BRepBndLib.Add_s(shape.Moved(TopLoc_Location(trsf)), mine)
            if mode == "side" and key in ("before", "removed"):
                BRepBndLib.Add_s(shape.Moved(TopLoc_Location(before_trsf)), mine)
        if mine.IsVoid():
            return trsf
        box.Add(mine)
        if outline and spec.get("label"):
            self._outline(mine, str(spec["label"]))
        return trsf

    def _outline(self, box, label: str) -> None:
        """A whole-task diff's dashed box around a part it touched, with the part's name and versions."""
        from OCP.AIS import AIS_TextLabel
        from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
        from OCP.gp import gp_Pnt
        from OCP.TCollection import TCollection_ExtendedString

        c0, c1 = box.CornerMin(), box.CornerMax()
        x0, y0, z0, x1, y1, z1 = c0.X(), c0.Y(), c0.Z(), c1.X(), c1.Y(), c1.Z()
        pad = 0.04 * max(x1 - x0, y1 - y0, z1 - z0, 1.0)
        lo, hi = gp_Pnt(x0 - pad, y0 - pad, z0 - pad), gp_Pnt(x1 + pad, y1 + pad, z1 + pad)
        color = _color(DIFF["outline"])
        frame = AIS_Shape(BRepPrimAPI_MakeBox(lo, hi).Shape())
        frame.SetColor(color)
        frame.Attributes().SetWireAspect(Prs3d_LineAspect(color, Aspect_TOL_DASH, 1.0))
        self.context.Display(frame, AIS_DisplayMode.AIS_WireFrame.value, -1, False)
        self.diff_ais.append(frame)
        text = AIS_TextLabel()
        text.SetText(TCollection_ExtendedString(label, True))
        text.SetPosition(gp_Pnt(hi.X(), hi.Y(), hi.Z()))
        text.SetColor(color)
        text.SetHeight(max(11.0, 12.0 * self.scale))
        text.SetZLayer(Graphic3d_ZLayerId_Topmost)
        self.context.Display(text, 0, -1, False)
        self.diff_ais.append(text)

    def _see_through(self, ais, transparency: float) -> None:
        """A body around a diff's change: one plain see-through grey, never its own finish. A physical (PBR) finish
        adds the studio's reflections at full strength whatever its transparency, so a metal part in the way (a
        tube round a bearing) would stay as good as opaque; and a dark metal stays faint."""
        if ais.HasColor():
            ais.UnsetColor()
        ais.SetMaterial(self._context_material())
        self.context.SetTransparency(ais, transparency, False)

    def _context_material(self) -> Graphic3d_MaterialAspect:
        """The see-through grey: a physical, rough, not metallic one. A plain (non-physical) material keeps
        OCCT's own dark PBR colour whatever colour it is given, and a body without a colour of its own then shows
        OCCT's default, a brown under PBR shading."""
        return look.material(CONTEXT_FINISH)

    def _pin(self, pin: dict[str, Any], where, captions: bool, part: str | None = None) -> None:
        """Add a note and its targets to the part's balloon, or draw one numbered thumbnail pin."""
        from OCP.AIS import AIS_TextLabel
        from OCP.Aspect import Aspect_TODT_SUBTITLE
        from OCP.gp import gp_Pnt
        from OCP.TCollection import TCollection_ExtendedString

        if captions:
            points = [gp_Pnt(*p).Transformed(where) for p in pin.get("points") or [pin["point"]]]
            self.diff_callouts.add(part or pin.get("part"), pin, points)
            return
        p = gp_Pnt(*[float(v) for v in pin["point"]]).Transformed(where)
        label = str(pin["label"])
        ais = AIS_TextLabel()
        ais.SetText(TCollection_ExtendedString(f" {label} ", True))
        ais.SetPosition(p)
        ais.SetHeight(max(12.0, 14.0 * self.scale))
        ais.SetDisplayType(Aspect_TODT_SUBTITLE)
        foreground = Quantity_Color()
        Quantity_Color.ColorFromHex_s(CURRENT.on_accent, foreground)
        ais.SetColor(foreground)
        background = _color(DIFF["unexplained"] if pin.get("unexplained") else CURRENT.select)
        ais.SetColorSubTitle(background)
        ais.SetFontAspect(Font_FA_Bold)
        ais.SetZLayer(Graphic3d_ZLayerId_Topmost)
        self.context.Display(ais, 0, -1, False)
        self.diff_ais.append(ais)

    def fit_diff(self, redraw: bool = True, margin: float = 0.25) -> None:
        """Fit the view around the diffed part (and, side by side, its before copy), or the change shown alone."""
        if self.diff_focus_box is not None:
            self.view.FitAll(self.diff_focus_box, 0.3, False)
        elif self.diff_box is None:
            with self._ground_aside():
                self.view.FitAll(0.08, False)
        else:
            self.view.FitAll(self.diff_box, margin, False)
        self.view.ZFitAll()
        if redraw:
            self.redraw()

    def fit_change(self, lo: list[float], hi: list[float], fill: float = 0.8, redraw: bool = True) -> None:
        """Zoom onto one change of a part diff: the added and removed material drawn inside the box ``lo``–``hi``
        (the part's own coordinates) spans ``fill`` of the view's width or height, centred. Fits the projected
        mesh, not the box, so a thin change seen at an angle still fills the view."""
        from OCP.Bnd import Bnd_Box
        from OCP.gp import gp_Pnt, gp_Vec

        points = self._change_points(lo, hi)
        box = Bnd_Box()
        for p in points:
            box.Add(p)
        if box.IsVoid():
            box.Update(*lo, *hi)
        self.view.FitAll(box, 0.01, False)
        cam = self.view.Camera()
        if len(points) > 1:
            ndc = [cam.Project(p) for p in points]
            x0, x1 = min(p.X() for p in ndc), max(p.X() for p in ndc)
            y0, y1 = min(p.Y() for p in ndc), max(p.Y() for p in ndc)
            z = cam.Project(cam.Center()).Z()
            shift = gp_Vec(cam.UnProject(gp_Pnt(0.0, 0.0, z)), cam.UnProject(gp_Pnt((x0 + x1) / 2, (y0 + y1) / 2, z)))
            cam.SetEyeAndCenter(cam.Eye().Translated(shift), cam.Center().Translated(shift))
            span = max(x1 - x0, y1 - y0) / 2  # the change's share of the view (NDC runs -1..1 on both axes)
            if span > 1e-9:
                cam.SetScale(cam.Scale() * span / fill)
        self.view.ZFitAll()
        if redraw:
            self.redraw()

    def _change_points(self, lo: list[float], hi: list[float]) -> list:
        """The mesh nodes and vertices of the drawn change material inside ``lo``–``hi`` (part coordinates), placed
        where the diff draws them."""
        from OCP.BRep import BRep_Tool
        from OCP.BRepMesh import BRepMesh_IncrementalMesh
        from OCP.TopAbs import TopAbs_FACE, TopAbs_VERTEX
        from OCP.TopExp import TopExp_Explorer
        from OCP.TopLoc import TopLoc_Location
        from OCP.TopoDS import TopoDS

        pad = 1e-3 * max(1.0, *(b - a for a, b in zip(lo, hi, strict=True)))

        def inside(p) -> bool:
            return all(a - pad <= v <= b + pad for v, a, b in zip((p.X(), p.Y(), p.Z()), lo, hi, strict=True))

        out = []
        for shape, where in self.diff_changes:
            found = []
            exp = TopExp_Explorer(shape, TopAbs_FACE)
            while exp.More():
                face = TopoDS.Face(exp.Current())
                loc = TopLoc_Location()
                tri = BRep_Tool.Triangulation_s(face, loc)
                if tri is None:
                    BRepMesh_IncrementalMesh(shape, 0.1, False, 0.5, False)
                    tri = BRep_Tool.Triangulation_s(face, loc)
                if tri is not None:
                    t = loc.Transformation()
                    for i in range(1, tri.NbNodes() + 1):
                        found.append(tri.Node(i).Transformed(t))
                exp.Next()
            exp = TopExp_Explorer(shape, TopAbs_VERTEX)
            while exp.More():
                found.append(BRep_Tool.Pnt_s(TopoDS.Vertex(exp.Current())))
                exp.Next()
            out += [p.Transformed(where) for p in found if inside(p)]
        return out

    # ---------------------------------------------------------------- ghosts
    def _ghost_shape(self, path: str):
        from ..geometry import read_brep

        key = str(path)
        if key not in self._ghost_shapes:
            if len(self._ghost_shapes) > 32:
                self._ghost_shapes.clear()
            self._ghost_shapes[key] = read_brep(path)
        return self._ghost_shapes[key]

    def set_ghost(self, spec: dict[str, Any] | None, redraw: bool = True) -> None:
        """Show a bridge variant's ghost: the new part translucent in its process colour, its
        screws, and the bridged parts' new features (holes) on top in orange. None clears it."""
        from ..assembly.pose import from_list

        if not spec and not self.ghosts:  # nothing shown, nothing to show (a project opening): no redraw
            self.ghost_spec = spec
            return
        for ais in self.ghosts:
            self.context.Remove(ais, False)
        self.ghosts = []
        self.ghost_spec = spec
        if spec:
            part = spec.get("part") or {}
            if part.get("brep"):
                color = _color(BODY_COLORS[tag_group(part.get("tag", "BOUGHT"))])
                ais = AIS_Shape(self._ghost_shape(part["brep"]))
                ais.SetLocalTransformation(from_list(part["placement"]))
                material = Graphic3d_MaterialAspect(Graphic3d_NameOfMaterial.Graphic3d_NameOfMaterial_Plastified)
                material.SetColor(color)
                ais.SetMaterial(material)
                ais.SetColor(color)
                ais.SetTransparency(0.45)
                ais.Attributes().SetFaceBoundaryDraw(True)
                ais.Attributes().SetFaceBoundaryAspect(Prs3d_LineAspect(_color(GHOST_CHANGED), Aspect_TOL_DASH, 1.5))
                self.context.Display(ais, AIS_DisplayMode.AIS_Shaded.value, -1, False)
                self.ghosts.append(ais)
            for f in spec.get("fasteners") or []:
                if not f.get("brep") or not f.get("placement"):
                    continue
                ais = AIS_Shape(self._ghost_shape(f["brep"]))
                ais.SetLocalTransformation(from_list(f["placement"]))
                ais.SetColor(_color(GHOST_FASTENER))
                ais.SetTransparency(0.3)
                self.context.Display(ais, AIS_DisplayMode.AIS_Shaded.value, -1, False)
                self.ghosts.append(ais)
            for c in spec.get("changed") or []:
                shape = self._ghost_shape(c["brep"])
                m = indexed_map(shape, TopAbs_FACE)
                for index in c.get("faces") or []:
                    if not 1 <= index <= m.Extent():
                        continue
                    ais = AIS_Shape(m.FindKey(index))
                    ais.SetLocalTransformation(from_list(c["placement"]))
                    ais.SetColor(_color(GHOST_CHANGED))
                    ais.SetWidth(3.0)
                    ais.SetZLayer(Graphic3d_ZLayerId_Topmost)
                    self.context.Display(ais, AIS_DisplayMode.AIS_Shaded.value, -1, False)
                    self.ghosts.append(ais)
        if redraw:
            self.redraw()

    # ------------------------------------------------------------- assembly
    def set_placements(self, placements: dict[str, Any], redraw: bool = True) -> None:
        """Move instances to new placements (slider preview, animation) without rebuilding."""
        from OCP.TopLoc import TopLoc_Location

        moved = False
        for name, trsf in placements.items():
            item = self.items.get(name)
            if item is None or item.placement is None:
                continue
            item.placement = trsf
            self.context.SetLocation(self.ais[name], TopLoc_Location(trsf))
            moved = True
        for ref_id, ais in self.highlights:
            name = ref_id.split("/")[0]
            if name in self.items and self.items[name].placement is not None:
                self.context.SetLocation(ais, TopLoc_Location(self.items[name].trsf()))
        if moved:
            self._place_glyphs()
            self._place_cosmetics()
            if self.diff_spec is None:
                self.annotations.moved()
            self.snapper.clear()
        if redraw:
            self.redraw()

    # ------------------------------------------------------------- Ctrl-drag
    def component_at(self, x: int, y: int) -> tuple[str, list[float]] | None:
        """The component under the pixel (x, y) and the point of it there (world): what a Ctrl-drag grabs. None over
        nothing, in a diff, or on a flat (unplaced) part."""
        if self.diff_spec is not None:
            return None
        refs = self.pick_refs([(x, y)], limit=1)
        if not refs or not refs[0].get("point"):
            return None
        name = refs[0].get("component")
        item = self.items.get(name)
        if item is None or item.placement is None or item.flat:
            return None
        return name, list(refs[0]["point"])

    def set_drag(self, instance: str | None, start: Any = None, grab: list[float] | None = None,
                 cursor: list[float] | None = None) -> None:
        """Draw a Ctrl-drag (decided with Faraz on 2026-12-08, Q2 A of "Component DOF and Ctrl-drag"): the dragged
        component's ghost where it started (``start``, its placement then) and a band from the grabbed point to the
        cursor, the pull. ``instance`` None clears it."""
        from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeEdge
        from OCP.gp import gp_Pnt

        if instance is None:
            for ais in self.drag_marks:
                self.context.Remove(ais, False)
            self.drag_marks = []
            self.drag_ghost = None
            return
        item = self.items.get(instance)
        if item is None:
            return
        if self.drag_ghost is None and start is not None:
            ghost = AIS_Shape(item.shape)
            ghost.SetLocalTransformation(start)
            ghost.SetColor(_hex_color(MUTE))
            ghost.SetTransparency(0.8)
            ghost.Attributes().SetFaceBoundaryDraw(True)
            ghost.Attributes().SetFaceBoundaryAspect(Prs3d_LineAspect(_hex_color(MUTE), Aspect_TOL_DASH, 1.0))
            self.context.Display(ghost, AIS_DisplayMode.AIS_Shaded.value, -1, False)
            self.drag_ghost = ghost
            self.drag_marks.append(ghost)
        for ais in self.drag_marks[1 if self.drag_ghost is not None else 0:]:
            self.context.Remove(ais, False)
        self.drag_marks = self.drag_marks[:1] if self.drag_ghost is not None else []
        if grab is not None and cursor is not None and math.dist(grab, cursor) > 1e-6:
            band = AIS_Shape(BRepBuilderAPI_MakeEdge(gp_Pnt(*grab), gp_Pnt(*cursor)).Edge())
            band.SetColor(_hex_color(ACCENT))
            band.SetWidth(2.0)
            band.Attributes().SetLineAspect(Prs3d_LineAspect(_hex_color(ACCENT), Aspect_TOL_DASH, 2.0))
            band.Attributes().SetWireAspect(Prs3d_LineAspect(_hex_color(ACCENT), Aspect_TOL_DASH, 2.0))
            band.SetZLayer(Graphic3d_ZLayerId_Topmost)
            self.context.Display(band, AIS_DisplayMode.AIS_WireFrame.value, -1, False)
            self.drag_marks.append(band)

    def set_joints(self, joints: list[dict[str, Any]]) -> None:
        """Joints whose axes and frames are drawn as glyphs (the kernel's solved joints)."""
        self.joints = list(joints)
        self.glyph_joints = _glyph_joints(joints)
        self._draw_glyphs()
        self.redraw()

    def _glyph_size(self) -> float:
        from OCP.Bnd import Bnd_Box
        from OCP.BRepBndLib import BRepBndLib
        from OCP.TopLoc import TopLoc_Location

        box = Bnd_Box()
        for item in self.items.values():
            if item.placement is not None:
                BRepBndLib.Add_s(item.shape.Moved(TopLoc_Location(item.trsf())), box)
        if box.IsVoid():
            return 10.0
        return max(6.0, min(60.0, box.CornerMin().Distance(box.CornerMax()) / 6))

    def _draw_glyphs(self) -> None:
        from .annotations import wire_segments

        for ais in self.glyphs.values():
            self.context.Remove(ais, False)
        self.glyphs = {}
        self.glyph_segments = {}
        if not self.show_glyphs or self.diff_spec is not None:
            return
        size = self._glyph_size()
        for j in self.glyph_joints:
            a = j["a"].get("instance")
            if a not in self.items or self.items[a].placement is None or f"joint:{j['name']}" in self.hidden:
                continue
            shape = glyph_shape(j["type"], size)
            ais = AIS_Shape(shape)
            self.glyphs[j["name"]] = ais
            self.glyph_segments[j["name"]] = wire_segments(shape)
            self._style_glyph(j["name"], j["type"], redisplay=False)
            ais.SetZLayer(Graphic3d_ZLayerId_Topmost)
            self.context.Display(ais, AIS_DisplayMode.AIS_WireFrame.value, -1, False)
        self._place_glyphs()

    def _style_glyph(self, name: str, joint_type: str | None = None, redisplay: bool = True) -> None:
        """A joint's glyph in its type's colour; selected or under the cursor, that colour a little stronger
        (``theme.stronger``) and the glyph a little wider."""
        ais = self.glyphs.get(name)
        if ais is None:
            return
        if joint_type is None:
            joint_type = next((j["type"] for j in self.glyph_joints if j["name"] == name), "rigid")
        key = f"joint:{name}"
        base, width = GLYPH_COLORS.get(joint_type, GLYPH_COLORS["rigid"]), GLYPH_WIDTH
        if key in self.marks:
            base, width = stronger(base, LINE_PICK), width + PICK_WIDTH
        elif key == self.mark_hover:
            base, width = stronger(base, LINE_HOVER), width + HOVER_WIDTH
        color = _color(base)
        ais.SetColor(color)
        ais.SetWidth(width)
        ais.Attributes().SetWireAspect(Prs3d_LineAspect(color, Aspect_TOL_SOLID, width))
        if redisplay:
            self.context.Redisplay(ais, False)

    def _place_glyphs(self) -> None:
        from OCP.TopLoc import TopLoc_Location

        from ..assembly.pose import joint_parts, mul

        joints = {j["name"]: j for j in self.glyph_joints}
        for name, ais in self.glyphs.items():
            j = joints[name]
            la, _lb = joint_parts(j)
            self.context.SetLocation(ais, TopLoc_Location(mul(self.items[j["a"]["instance"]].trsf(), la)))

    def _glyph_hit(self, x: float, y: float, slop: float) -> tuple[float, str] | None:
        """The joint whose glyph has a line within ``slop`` pixels of (x, y), as (distance, "joint:<name>")."""
        from OCP.gp import gp_Pnt

        from ..assembly.pose import joint_parts, mul
        from .annotations import segment_distance

        joints = {j["name"]: j for j in self.glyph_joints}
        best: tuple[float, str] | None = None
        for name, segments in self.glyph_segments.items():
            j = joints.get(name)
            if j is None or j["a"].get("instance") not in self.items:
                continue
            trsf = mul(self.items[j["a"]["instance"]].trsf(), joint_parts(j)[0])
            for a, b in segments:
                pa, pb = (gp_Pnt(*p).Transformed(trsf) for p in (a, b))
                d = segment_distance(self.view.Convert(pa.X(), pa.Y(), pa.Z()),
                                     self.view.Convert(pb.X(), pb.Y(), pb.Z()), (x, y))
                if d <= slop and (best is None or d < best[0]):
                    best = (d, f"joint:{name}")
        return best

    # ------------------------------------------------------------------ marks
    def mark_at(self, x: int, y: int) -> str | None:
        """The datum, reference, dimension, constraint or joint glyph under (x, y), physical pixels: its tag, or the
        nearest of their lines within ``MARK_SLOP``. They are drawn over the parts, so they come first."""
        slop = MARK_SLOP * self.scale
        found = [h for h in (self.annotations.hit(self.view, x, y, slop), self._glyph_hit(x, y, slop)) if h]
        if not found and self.annotations.behind and not self._part_at(x, y):
            found = [h for h in (self.annotations.hit_behind(self.view, x, y, slop),) if h]
        key = min(found)[1] if found else None
        return self._line_end(key, x, y, 1.5 * slop) if key else None

    def _part_at(self, x: float, y: float) -> bool:
        """Whether a part is under (x, y): a primary plane's outline behind it takes no click there."""
        self.context.MoveTo(int(x), int(y), self.view, False)
        detected = self.context.DetectedInteractive() if self.context.HasDetected() else None
        return detected is not None and self._name_of(detected) is not None

    def _line_end(self, key: str, x: float, y: float, slop: float) -> str:
        """A reference line's start or end under (x, y) on its own (``reference:line_1/end``: a point a constraint
        can take, as a sketch's end point), else ``key`` as it is."""
        if not key.startswith("reference:"):
            return key
        best = None
        for r in self.annotations.chain_lines(key):  # a chain's: each of its lines' ends
            if r.get("kind") != "line" or not r.get("ends"):
                continue
            for at, p in zip(("start", "end"), r["ends"], strict=True):
                d = math.dist(self.view.Convert(*[float(v) for v in p]), (x, y))
                if d <= slop and (best is None or d < best[0] - 1e-9):
                    best = (d, f"reference:{r['name']}/{at}")
        return best[1] if best else key

    def set_mark_hover(self, key: str | None) -> bool:
        """Draw this one in the hover colour (None: none); whether that changed anything."""
        if key == self.mark_hover:
            return False
        old, self.mark_hover = self.mark_hover, key
        if self.annotations.set_hover(key if key and not key.startswith("joint:") else None):
            self._draw_annotations()
        for k in (old, key):
            if k and k.startswith("joint:"):
                self._style_glyph(k.split(":", 1)[1])
        return True

    def set_marks(self, keys: list[str]) -> None:
        """Select these (none: the empty list), drawn in the pick colour."""
        keys = list(dict.fromkeys(k for k in keys if k))
        if keys == self.marks:
            return
        old, self.marks = self.marks, keys
        if self.annotations.set_picked([k for k in keys if not k.startswith("joint:")]):
            self._draw_annotations()
        for k in set(old) ^ set(keys):
            if k.startswith("joint:"):
                self._style_glyph(k.split(":", 1)[1])

    def set_part_related(self, keys: list[str]) -> None:
        """Light what relates to the selected component (``annotations.related_keys``; none: the empty list), one step
        stronger, as under the cursor. Drawn again only when it changes."""
        if self.annotations.set_part_related(keys):
            self._draw_annotations()
            self.redraw()

    def pairs_with(self, key: str) -> bool:
        """Whether a plain click on ``key`` adds it to the selection as the second of a pair to constrain: it is
        reference geometry (a reference, a line's end, a primary plane, the Origin, a part's datum) and so is the one
        thing selected now (decided with Faraz on 2026-12-07, Scratchpad mockup "Constrain two references", Q1). A
        third click starts a new pair; Ctrl still adds or takes away. After the pair's Symmetric… (``mirror_pick``) a
        plane, axis or line is the third: the mirror (Scratchpad mockup "Symmetric constraint", Q2 A)."""
        if not is_geometry(key) or key in self.marks:
            return False
        picked = self._picked()
        if self.mirror_pick and len(picked) == 2 and all(picked):
            return self.can_mirror(key)
        return picked == [True]

    def _picked(self) -> list[bool]:
        """What is selected now, one entry each (the marks, then the bodies' selection): whether it is geometry a
        constraint takes (reference geometry, or a part's face, edge or vertex)."""
        out = [is_geometry(k) for k in self.marks]
        self.context.InitSelected()
        while self.context.MoreSelected():
            out.append(self._part_geometry(self.context.SelectedInteractive(), self.context.SelectedOwner(),
                                           self.context.SelectedShape() if self.context.HasSelectedShape() else None))
            self.context.NextSelected()
        return out

    def _part_geometry(self, interactive, owner, sub) -> bool:
        """Whether a selected (or detected) owner is a face, edge or vertex of a part (not a body, a flat pattern)."""
        name = self._name_of(interactive) if interactive is not None else None
        if name is None or self.items[name].flat or sub is None:
            return False
        mode = owner.SelectionMode() if owner is not None and hasattr(owner, "SelectionMode") else None
        return mode != MODE_BODY and sub.ShapeType() in (TopAbs_FACE, TopAbs_EDGE, TopAbs_VERTEX)

    def select_sub(self, name: str, topo: str, index: int) -> bool:
        """Add face, edge or vertex ``index`` of the scene's ``name`` to the selection (its owner in the body's
        selection, while that kind is pickable): a pair stays selected after the scene is shown again."""
        self.ensure_selection()
        ais, item = self.ais.get(name), self.items.get(name)
        mode = {"face": MODE_FACE, "edge": MODE_EDGE, "vertex": MODE_VERTEX}.get(topo)
        if ais is None or item is None or mode is None or not ais.HasSelection(mode):
            return False
        maps = self.snapper.maps(item.shape)
        if not 1 <= index <= maps[topo].Extent():
            return False
        sub = maps[topo].FindKey(index)
        for entity in ais.Selection(mode).Entities():
            owner = entity.BaseSensitive().OwnerId()
            if hasattr(owner, "Shape") and owner.HasShape() and owner.Shape().IsSame(sub):
                if not owner.IsSelected():
                    self.context.AddOrRemoveSelected(owner, False)
                return True
        return False

    def pairs_with_detected(self) -> bool:
        """Whether a plain click on the face, edge or vertex under the cursor adds it as the pair's second: one face,
        edge, vertex or reference is selected, and this is another (decided with Faraz on 2026-12-08, Scratchpad
        mockup "Constrain any two", Q3 A). A body, a third click, or the same one again: it replaces, as before."""
        if not (self.context.HasDetected() and self.context.HasDetectedShape()):
            return False
        owner = self.context.DetectedOwner()
        if not self._part_geometry(self.context.DetectedInteractive(), owner, self.context.DetectedShape()):
            return False
        if owner is not None and owner.IsSelected():
            return False
        return self._picked() == [True]

    def can_mirror(self, key: str) -> bool:
        """Whether a mark is reference geometry two others can be symmetric about: a plane, an axis or a line."""
        if not is_geometry(key):
            return False
        ref = self.mark_ref(key)
        return ref is not None and ref.get("kind") in ("plane", "axis", "line")

    def select_mark(self, key: str, toggle: bool = False) -> None:
        """Select a datum, reference, dimension, constraint or joint: alone (the bodies' selection goes), or with
        ``toggle`` added to (or taken from) what is selected."""
        if toggle:
            self.set_marks([k for k in self.marks if k != key] if key in self.marks else [*self.marks, key])
        else:
            self.context.ClearSelected(False)
            self.set_marks([key])
        self.redraw()

    def mark_ref(self, key: str) -> dict[str, Any] | None:
        """A selected datum, reference, dimension, constraint or joint as a selection reference for the agent (None:
        it is gone)."""
        kind, _, name = key.partition(":")
        ann = self.annotations.data or {}
        if kind == "reference":
            from ..assembly.references import BUILTIN, primary_frame

            base, _, at = name.partition("/")
            if base in BUILTIN:  # the Origin or a primary plane: built in, fixed
                if not self.annotations.primary_planes:
                    return None
                return {"id": key, "component": "", "topology": "reference", "name": base,
                        "kind": primary_frame(base)["kind"], "builtin": True, "status": "fixed"}
            if at:  # a line's start or end: a point
                d = next((x for x in ann.get("references") or [] if x.get("name") == base), None)
                if d is None or d.get("kind") != "line":
                    return None
                return {"id": key, "component": "", "topology": "reference", "name": base, "at": at, "kind": "point",
                        "of": "line", **{f: d[f] for f in ("status", "free") if d.get(f) is not None}}
        if kind in ("dimension", "constraint", "reference"):
            d = next((x for x in ann.get(kind + "s") or [] if x.get("name") == name), None)
            if d is None:
                return None
            ref = {"id": key, "component": "", "topology": kind, "name": name, "kind": d.get("kind")}
            fields = {"dimension": ("text", "value", "unit", "status", "target", "tol", "refs"),
                      "constraint": ("status", "refs"),
                      "reference": ("on", "status", "free", "driven_by", "length")}[kind]
            ref.update({f: d[f] for f in fields if d.get(f) is not None})
            if kind == "reference" and len(d.get("chain") or []) > 1:  # a chain of lines, selected as one
                lines = self.annotations.chain_lines(key)
                ref.update(kind="chain", lines=[x["name"] for x in lines],
                           free=int(d.get("chain_free", sum(int(x.get("free") or 0) for x in lines))),
                           length=round(sum(float(x.get("length") or 0.0) for x in lines), 6))
            return ref
        if kind == "datum":
            inst, _, datum = name.partition("/")
            item = self.items.get(inst)
            fr = (item.datums or {}).get(datum) if item is not None else None
            if fr is None:
                return None
            ref = {"id": key, "component": inst, "topology": "datum", "name": datum, "kind": fr.get("kind"),
                   "ref": f"{inst}/datum/{datum}"}
            if item.source != inst:
                ref["source"] = item.source
            if item.instance:
                ref["instance"] = True
            return ref
        if kind == "joint":
            j = next((x for x in self.joints if x.get("name") == name), None)
            if j is None:
                return None
            return {"id": key, "component": "", "topology": "joint", "name": name, "type": j.get("type"),
                    "a": j["a"].get("label"), "b": j["b"].get("label")}
        return None

    # ---------------------------------------------- datums, dimensions, constraints
    def set_annotations(self, data: dict[str, Any] | None, redraw: bool = True) -> None:
        """The assembly's ``annotations`` (dimensions and constraints, measured by the kernel); datums come with the
        scene items. Drawn while ``annotations.visible``, hidden in a diff."""
        self.annotations.data = data or {}
        self.annotations.moving = {}  # a dragged dimension's new place is saved in what came now
        self._draw_annotations()
        if redraw:
            self.redraw()

    def set_annotations_visible(self, on: bool, redraw: bool = True) -> None:
        self.annotations.visible = bool(on)
        self._draw_annotations()
        if redraw:
            self.redraw()

    def set_references_visible(self, on: bool, redraw: bool = True) -> None:
        """Datums, the assembly's reference geometry and the primary planes (the view bar's Reference)."""
        self.annotations.references_visible = bool(on)
        self._draw_annotations()
        if redraw:
            self.redraw()

    def set_reference_kind_visible(self, kind: str, on: bool, redraw: bool = True) -> None:
        """One kind of reference geometry (``annotations.REFERENCE_KINDS``: the view bar's Reference ▾ menu), drawn
        while Reference is on."""
        self.annotations.reference_kinds[kind] = bool(on)
        self._draw_annotations()
        if redraw:
            self.redraw()

    def _draw_annotations(self) -> None:
        """Datums, references, dimensions and the primary planes: a diff shows the change, not these, except the
        datums, references and primary planes while the Dimension, Measure, Point, Axis or Plane tool is on (they
        pick them)."""
        tool = self.dimension_mode or bool(self.reftool.kind)
        if self.diff_spec is None or not tool:
            self.annotations.draw(hidden=self.diff_spec is not None)
            return
        shown = self.annotations.visible  # the tools pick datums and planes: the dimensions stay out of the diff
        self.annotations.visible = False
        try:
            self.annotations.draw()
        finally:
            self.annotations.visible = shown

    @property
    def hidden(self) -> set[str]:
        """What the user hid one at a time (``app/visibility.py``'s keys): datums, references, dimensions,
        constraints and joint glyphs are not drawn, picked or snapped to. Hidden parts are not in the scene at all
        (the window leaves them out of ``set_scene``)."""
        return self.annotations.hidden

    def set_hidden(self, keys: set[str], redraw: bool = True) -> None:
        if set(keys) == self.annotations.hidden:
            return
        self.annotations.hidden = set(keys)
        self.set_marks([k for k in self.marks if k not in self.annotations.hidden])
        self._draw_glyphs()
        self._draw_annotations()
        if redraw:
            self.redraw()

    def part_at(self, x: float, y: float) -> str | None:
        """The scene instance under (x, y), physical pixels, or None."""
        self.ensure_selection()
        self.context.MoveTo(int(x), int(y), self.view, False)
        detected = self.context.DetectedInteractive() if self.context.HasDetected() else None
        return None if detected is None else self._name_of(detected)

    def set_glyphs_visible(self, on: bool, redraw: bool = True) -> None:
        self.show_glyphs = on
        self._draw_glyphs()
        if redraw:
            self.redraw()

    # -------------------------------------------------------------- cosmetics
    def set_cosmetics(self, specs: list[dict[str, Any]] | None, redraw: bool = True) -> None:
        """The assembly's cosmetics (its ``cosmetics``: weld beads), drawn on their components while
        ``show_cosmetics``. A diff draws its own saved cosmetics instead."""
        from .cosmetics import welds

        self.cosmetic_specs = welds(specs)
        self._draw_cosmetics()
        if redraw:
            self.redraw()

    def set_cosmetics_visible(self, on: bool, redraw: bool = True) -> None:
        self.show_cosmetics = on
        self._draw_cosmetics()
        self._draw_diff_welds()
        if redraw:
            self.redraw()

    def _diff_weld_placements(self, spec: dict, mode: str, before_trsf=None, after_trsf=None) -> None:
        """Use assembly placements for a task, or re-anchor to the drawn copy of one part."""
        from ..assembly.pose import from_list, mul

        sides = spec.get("welds") or {}
        after = sides.get("after", [])
        present = {(w["joint"], w["instance"], w["other"]) for w in after}
        for side, body in (("after", after_trsf), ("before", before_trsf)):
            if mode not in (side, "side", "overlay"):
                continue
            if body is not None and not spec.get(side):  # no part body on this side
                continue
            ghost = mode == "overlay" and side == "before"
            for w in sides.get(side, []):
                if ghost and (w["joint"], w["instance"], w["other"]) in present:
                    continue  # show a surviving weld once in overlay, with the after build
                where = from_list(w["placement"])
                if body is not None:
                    where = mul(body, from_list(w["anchor"]).Inverted(), where)
                self.diff_welds.append((w, where, ghost))

    def _draw_diff_welds(self, box=None) -> None:
        for ais in self.diff_weld_ais:
            self.context.Remove(ais, False)
        self.diff_weld_ais = []
        if not self.show_cosmetics or not self.diff_welds:
            return
        from .cosmetics import weld_presentations  # numpy: only for something to draw

        for spec, where, ghost in self.diff_welds:
            try:
                shown = weld_presentations(spec, spec["provenance"], spec["other_provenance"], zones=False,
                                           ghost_color=DIFF["removed"] if ghost else None)
            except Exception:  # noqa: BLE001 - an unavailable cosmetic must not prevent the comparison
                continue
            for ais in shown:
                ais.SetLocalTransformation(where)
                if box is not None:
                    ais.GetTriangulation().MinMax(box, where)
                self.context.Display(ais, 0, -1, False)
                if ghost:
                    self.context.SetTransparency(ais, 0.45, False)
                self.context.Deactivate(ais)
                self.diff_weld_ais.append(ais)

    def _draw_cosmetics(self) -> None:
        for _name, ais in self.cosmetic_ais:
            self.context.Remove(ais, False)
        self.cosmetic_ais = []
        self._draw_threads()
        if not self.show_cosmetics or self.diff_spec is not None:
            return
        keep: dict[tuple, list[list[Any]]] = {}  # each instance of a weld has its own presentations (placement)
        for spec in self.cosmetic_specs:
            a, b = self.items.get(spec["instance"]), self.items.get(spec.get("other", ""))
            if a is None or b is None or a.placement is None or a.flat or b.flat:
                continue
            key = (Path(spec["mesh"]).name, spec.get("tint"), spec.get("roughness"), look.finish_name(a.provenance),
                   look.finish_name(b.provenance))
            drawn = keep.setdefault(key, [])
            cached = self._cosmetic_cache.get(key) or []
            shown = cached[len(drawn)] if len(drawn) < len(cached) else None
            if shown is None:
                # imported only for something to draw: it imports numpy (a tenth of a second on the UI thread as the
                # window opened); a build's scene imported it on its own thread first (``scene.prepare_scene``)
                from .cosmetics import weld_presentations

                try:
                    shown = weld_presentations(spec, a.provenance, b.provenance)
                except Exception:  # noqa: BLE001 - a mesh file gone or unreadable: draw the rest
                    continue
            drawn.append(shown)
            for ais in shown:
                self.context.Display(ais, 0, -1, False)  # display mode 0, no selection mode: never picked
                self.context.Deactivate(ais)
                self.cosmetic_ais.append((spec["instance"], ais))
        cache = self._cosmetic_cache
        for key, drawn in keep.items():
            if drawn:
                cache[key] = drawn + (cache.pop(key, None) or [])[len(drawn):]
        while len(cache) > max(COSMETIC_CACHE, len(keep)):
            cache.pop(next(iter(cache)))
        self._place_cosmetics()

    def _draw_threads(self) -> None:
        """Every shown body's threads (its ``threads``: tapped holes, screws, nuts, turned threads) as ridges in
        its finish, while ``show_cosmetics`` and not in a diff; never on a flat pattern."""
        import json

        for _name, ais in self.thread_ais:
            self.context.Remove(ais, False)
        self.thread_ais = []
        if not self.show_cosmetics or self.diff_spec is not None:
            return
        keep: dict[tuple, Any] = {}
        for name, item in self.items.items():
            if item.flat:
                continue
            for spec in item.threads:
                key = (name, json.dumps(spec, sort_keys=True), look.finish_name(item.provenance))
                ais = self._thread_cache.get(key)
                if ais is None:
                    from .cosmetics import thread_presentation  # numpy: only for something to draw

                    try:
                        ais = thread_presentation(spec, item.provenance)
                    except Exception:  # noqa: BLE001 - a thread is only drawn: draw the rest
                        continue
                keep[key] = ais
                self.context.Display(ais, 0, -1, False)  # display mode 0, no selection mode: never picked
                self.context.Deactivate(ais)
                self.thread_ais.append((name, ais))
        self._thread_cache = keep

    def _place_cosmetics(self) -> None:
        from OCP.TopLoc import TopLoc_Location

        for name, ais in self.cosmetic_ais + self.thread_ais:
            item = self.items.get(name)
            if item is not None:
                self.context.SetLocation(ais, TopLoc_Location(item.trsf()))

    def _display_body(self, ais: AIS_Shape) -> None:
        """Show a body without making its selection yet (``apply_filters`` does): registered with the selection
        manager, so that activating a mode later makes it pickable, but no mode computed."""
        self.context.Display(ais, AIS_DisplayMode.AIS_Shaded.value, -1, False)
        self.context.SelectionManager().Load(ais, -1)

    def ensure_selection(self) -> None:
        """Make the bodies' selection if a scene shown since has none yet (``defer_selection``)."""
        if getattr(self, "_selection_due", False):  # a closed core has no attributes left
            self.apply_filters()

    def apply_filters(self) -> None:
        self._selection_due = False
        for name, ais in self.ais.items():
            self.context.Deactivate(ais)
            if self.diff_spec is not None and not self.context.IsDisplayed(ais):
                continue  # a diff hides it (the build it shows of it takes its place)
            if (self.dimension_mode or self.reftool.kind in ("point", "axis", "plane", "line")) and not self.items[name].flat:
                # the Dimension tool snaps on faces and edges, and so do Point, Axis and Line; all four pick a face
                self._style_highlights(name, local=True)
                self.context.Activate(ais, MODE_FACE, False)
                self.context.Activate(ais, MODE_EDGE, False)
                continue
            self._style_highlights(name, local=not (self.filters["body"] or self.items[name].flat))
            if self.filters["body"] or self.items[name].flat:
                self.context.Activate(ais, MODE_BODY, False)
            if self.items[name].flat:
                continue  # faces of a flat pattern are not the part's faces
            if self.filters["face"]:
                self.context.Activate(ais, MODE_FACE, False)
            if self.filters["edge"]:
                self.context.Activate(ais, MODE_EDGE, False)
            if self.filters.get("vertex"):
                self.context.Activate(ais, MODE_VERTEX, False)

    def base_color(self, name: str) -> tuple[float, float, float] | None:
        """The finish colour (linear RGB) of the scene instance ``name``: what its highlights brighten."""
        item = self.items.get(name)
        return None if item is None else tuple(float(c) for c in look.finish(item.provenance)["color"])

    def _hilight_drawer(self, kind, color) -> Prs3d_Drawer:
        """A copy of the context's highlight style ``kind`` in ``color``."""
        style = self.context.HighlightStyle(kind)
        drawer = Prs3d_Drawer()
        drawer.SetLink(self.context.DefaultDrawer())
        drawer.SetMethod(style.Method())
        drawer.SetDisplayMode(style.DisplayMode())
        drawer.SetZLayer(style.ZLayer())
        drawer.SetTransparency(style.Transparency())
        drawer.SetColor(_color(color))
        from OCP.Prs3d import Prs3d_PointAspect

        from .annotations import DOT_PX, disc

        px = max(5, int(round(DOT_PX * self.scale)))
        px += 1 - px % 2  # a vertex (the Vertices pill) lit as a dot, the size of a reference point's
        drawer.SetPointAspect(Prs3d_PointAspect(_color(color), px, px, disc(px)))
        return drawer

    def _style_highlights(self, name: str, local: bool) -> None:
        """Body ``name`` lit in its own finish, a little brighter: under the cursor a small step, selected a larger
        one (``local``: its faces and edges are what light up, else the whole body). One drawer per finish."""
        finish = look.finish_name(self.items[name].provenance)
        base = self.base_color(name) or NEUTRAL
        ais = self.ais[name]
        T = Prs3d_TypeOfHighlight
        drawers = []
        for pick in (False, True):
            key = (finish, local, pick)
            if key not in self._hilight_drawers:
                kind = ((T.Prs3d_TypeOfHighlight_LocalSelected if local else T.Prs3d_TypeOfHighlight_Selected) if pick
                        else (T.Prs3d_TypeOfHighlight_LocalDynamic if local else T.Prs3d_TypeOfHighlight_Dynamic))
                self._hilight_drawers[key] = self._hilight_drawer(kind, lift(base, PICK_LIFT if pick else HOVER_LIFT))
            drawers.append(self._hilight_drawers[key])
        ais.SetDynamicHilightAttributes(drawers[0])
        ais.SetHilightAttributes(drawers[1])

    def fit(self, redraw: bool = True) -> None:
        if self.diff_box is not None:
            self.fit_diff(redraw)
            return
        with self._ground_aside():
            self.view.FitAll(0.08, False)
        self.view.ZFitAll()
        if redraw:
            self.redraw()

    def set_view(self, name: Any, redraw: bool = True) -> None:
        """A named view, or ``("eye", eye, up)``: looking from ``eye`` (a direction) toward the model, ``up`` up."""
        if isinstance(name, tuple):
            _, eye, up = name
            self.view.SetProj(*eye)
            self.view.SetUp(*up)
        else:
            self.view.SetProj(VIEWS[name])
        self.fit(redraw)

    # ----------------------------------------------------------------- camera
    def camera(self):
        """A copy of the current camera."""
        from OCP.Graphic3d import Graphic3d_Camera

        cam = Graphic3d_Camera()
        cam.Copy(self.view.Camera())
        return cam

    def show_camera(self, start, end, t: float) -> None:
        """Show the camera a fraction ``t`` of the way from ``start`` to ``end`` and redraw."""
        if t >= 1.0:
            self.view.Camera().Copy(end)
        else:
            blend_cameras(start, end, t, self.view.Camera())
        self.view.ZFitAll()
        self.redraw()

    # -------------------------------------------------------------- highlight
    def highlight(self, refs: list[dict[str, Any]], severity: str = "error") -> int:
        """Draw the referenced bodies, faces and edges; returns how many were shown. A body (a joint's or a
        check's components, a task's parts) tints in the scene's depth, so nearer parts still hide it; a face
        or an edge draws over everything, since a finding's face can sit inside the part or behind another."""
        self.clear_highlight(redraw=False)
        color = _color(HIGHLIGHT.get(severity, HIGHLIGHT["error"]))
        for ref in refs:
            for item in self.items_for(ref.get("component", "")):
                self._highlight_one(item, ref, color)
        self.redraw()
        return len(self.highlights)

    def _highlight_one(self, item: SceneItem, ref: dict[str, Any], color) -> None:
        if item.flat:
            return
        if ref.get("topology") == "body":
            ais = AIS_Shape(item.shape)
            ais.SetLocalTransformation(item.trsf())
            material = Graphic3d_MaterialAspect(Graphic3d_NameOfMaterial.Graphic3d_NameOfMaterial_Plastified)
            material.SetColor(color)
            ais.SetMaterial(material)
            ais.SetColor(color)
            ais.SetTransparency(0.35)
            ais.SetZLayer(Graphic3d_ZLayerId_Top)
            self.context.Display(ais, AIS_DisplayMode.AIS_Shaded.value, -1, False)
            self.highlights.append((f"{item.name}/body", ais))
            return
        if ref.get("topology") not in ("face", "edge"):
            return
        kind = TopAbs_FACE if ref["topology"] == "face" else TopAbs_EDGE
        m = indexed_map(item.shape, kind)
        index = int(ref.get("index") or 0)
        if not 1 <= index <= m.Extent():
            return
        ais = AIS_Shape(m.FindKey(index))
        ais.SetLocalTransformation(item.trsf())
        ais.SetColor(color)
        if kind == TopAbs_EDGE:
            ais.SetWidth(5.0)
            mode = AIS_DisplayMode.AIS_WireFrame.value
        else:
            material = Graphic3d_MaterialAspect(Graphic3d_NameOfMaterial.Graphic3d_NameOfMaterial_Plastified)
            material.SetColor(color)
            ais.SetMaterial(material)
            ais.SetTransparency(0.2)
            ais.Attributes().SetFaceBoundaryDraw(True)
            ais.Attributes().SetFaceBoundaryAspect(Prs3d_LineAspect(color, Aspect_TOL_SOLID, 2.5))
            mode = AIS_DisplayMode.AIS_Shaded.value
        ais.SetZLayer(Graphic3d_ZLayerId_Topmost)
        self.context.Display(ais, mode, -1, False)
        ref_id = ref.get("id", "")
        if item.name != ref.get("component"):  # a part's finding shown on one of its instances
            ref_id = f"{item.name}/{ref['topology']}/{index}"
        self.highlights.append((ref_id, ais))

    def clear_highlight(self, redraw: bool = True) -> None:
        for _ref, ais in self.highlights:
            self.context.Remove(ais, False)
        self.highlights = []
        if redraw:
            self.redraw()

    # ---------------------------------------------------------------- Show me
    def lookup(self, name: str):
        """An instance's (or a part's first instance's) shape and placement as shown (``showme_geometry``)."""
        found = self.items_for(name)
        if not found:
            return None
        item = found[0]
        return item.shape, item.trsf()

    def show_me(self, names: list[str] = (), refs: list[dict[str, Any]] = (), notes: list[dict[str, Any]] = (),
                dimensions: list[dict[str, Any]] = (), point=None, size: float | None = None,
                redraw: bool = True, color: str | None = None) -> dict[str, Any]:
        """Show me: everything but ``names`` (instances, or parts: all their instances) and what ``refs``, ``notes``
        and ``dimensions`` name turns see-through, keeping its own look (a whole part is never tinted); the faces and
        edges in ``refs`` are drawn over everything in the Show me blue; each note ``{text, at}`` is a balloon with a
        leader to its point, and each dimension (``showme_geometry.measure``) is measured on the shown geometry and
        drawn. Returns ``box`` (what to frame: None when none of it is shown), ``measured`` and ``missing`` (what
        could not be found). ``clear_show_me`` puts the look back."""
        from OCP.gp import gp_Pnt

        from ..showme_geometry import MeasureError, measure, point_of

        self.clear_show_me(redraw=False)

        named = list(names) + [r.get("component", "") for r in refs]
        for n in notes:
            if isinstance(n.get("at"), dict):
                named.append(n["at"].get("component", ""))
        for d in dimensions:
            for end in ([d["of"]] if d.get("of") else d.get("between") or []):
                if isinstance(end, dict):
                    named.append(end.get("component", ""))
        keep = {n for n in named if n}
        keep_items = {i.name for n in keep for i in self.items_for(n)}

        def kept(owner: str | None) -> bool:
            if owner is None:
                return True
            item = self.items.get(owner)
            return owner in keep or owner in keep_items or (item is not None and item.source in keep)

        faded = []
        candidates = [(name, ais) for name, ais in self.ais.items()]
        candidates += [(self.diff_owner.get(id(ais)), ais) for ais in self.diff_ais if id(ais) in self.diff_owner]
        for owner, ais in candidates:
            if kept(owner) or not self.context.IsDisplayed(ais):
                continue
            was = float(ais.Transparency())
            faded.append((ais, was))
            self.context.SetTransparency(ais, max(was, SHOW_ME_FADE), False)
        self.diff_callouts.clear()  # a diff's numbered bubbles make way for the Show me's own words
        color = _hex_color(color or CURRENT.show)
        for ref in refs:
            if ref.get("topology") in ("face", "edge"):
                for item in self.items_for(ref.get("component", "")):
                    self._highlight_one(item, ref, color)
        from OCP.Bnd import Bnd_Box

        box = self.focus_box(list(names), [r for r in refs], point, size) or Bnd_Box()
        missing: list[str] = []
        for n in notes:
            try:
                p = point_of(n["at"], self.lookup)
            except MeasureError as exc:
                missing.append(str(exc))
                continue
            self.diff_callouts.add(None, {"label": "", "text": n["text"]}, [gp_Pnt(*p)])
            box.Add(gp_Pnt(*p))
        measured, drawn = [], []
        for k, d in enumerate(dimensions):
            try:
                m = measure(d, self.lookup)
            except MeasureError as exc:
                missing.append(str(exc))
                continue
            measured.append(m)
            drawn.append({"name": m["label"], "text": m["text"], "status": "ok",
                          "kind": "diameter" if m["kind"] == "diameter" else "distance",
                          "anchors": [("", m["a"]), ("", m["b"])], "key": k})
            for p in (m["a"], m["b"]):
                box.Add(gp_Pnt(*p))
        marks = self.show_me_marks
        marks.items = {n: self.items[n] for n in keep_items if n in self.items}
        marks.data = {"dimensions": drawn}
        marks.draw()
        self.show_me_state = {"faded": faded, "keep": sorted(keep), "measured": measured, "missing": missing}
        if redraw:
            self.redraw()
        return {"box": None if box.IsVoid() else box, "measured": measured, "missing": missing}

    def clear_show_me(self, redraw: bool = True) -> bool:
        """Put back what ``show_me`` changed; False when no Show me was on."""
        state = self.show_me_state
        if state is None:
            return False
        self.show_me_state = None
        for ais, was in state["faded"]:
            self.context.SetTransparency(ais, was, False)
        self.clear_highlight(redraw=False)
        self.show_me_marks.clear()
        self.diff_callouts.clear()
        if redraw:
            self.redraw()
        return True

    def fit_to(self, names: list[str], redraw: bool = True) -> None:
        """Fit the view around the named items (or all when none are given)."""
        from OCP.Bnd import Bnd_Box
        from OCP.BRepBndLib import BRepBndLib
        from OCP.TopLoc import TopLoc_Location

        box = Bnd_Box()
        for name in names:
            for item in self.items_for(name):
                BRepBndLib.Add_s(item.shape.Moved(TopLoc_Location(item.trsf())), box)
        if box.IsVoid():
            self.fit(redraw)
            return
        self.view.FitAll(box, 0.15, False)
        self.view.ZFitAll()
        if redraw:
            self.redraw()

    def focus_box(self, names: list[str] = (), refs: list[dict[str, Any]] = (), point=None,
                  size: float | None = None):
        """The box around a point of interest: the named instances (or every instance of a part), the referenced
        faces, edges or bodies where they are placed, and a point with ``size`` mm around it. None when none of it
        is in the scene."""
        from OCP.Bnd import Bnd_Box
        from OCP.BRepBndLib import BRepBndLib
        from OCP.TopLoc import TopLoc_Location

        box = Bnd_Box()
        for name in names:
            for item in self.items_for(name):
                BRepBndLib.Add_s(item.shape.Moved(TopLoc_Location(item.trsf())), box)
        for ref in refs:
            for item in self.items_for(ref.get("component", "")):
                shape = item.shape
                if ref.get("topology") in ("face", "edge"):
                    m = indexed_map(item.shape, TopAbs_FACE if ref["topology"] == "face" else TopAbs_EDGE)
                    index = int(ref.get("index") or 0)
                    if not 1 <= index <= m.Extent():
                        continue
                    shape = m.FindKey(index)
                BRepBndLib.Add_s(shape.Moved(TopLoc_Location(item.trsf())), box)
        if point is not None:
            half = float(size or 20.0) / 2.0
            x, y, z = (float(v) for v in point)
            box.Update(x - half, y - half, z - half, x + half, y + half, z + half)
        return None if box.IsVoid() else box

    def focus(self, box, direction: str | list[float] | None = None, redraw: bool = True) -> None:
        """Look at ``box`` (``focus_box``) from ``direction`` (a named view or a vector from the target toward the
        eye; None keeps the current one), filling most of the view."""
        if direction is not None:
            if isinstance(direction, str):
                self.view.SetProj(VIEWS[direction])
            else:
                dx, dy, dz = (float(v) for v in direction)
                self.view.SetProj(dx, dy, dz)
        self.view.FitAll(box, 0.2, False)
        self.view.ZFitAll()
        if redraw:
            self.redraw()

    # -------------------------------------------------------------- selection
    def _name_of(self, interactive) -> str | None:
        for name, ais in self.ais.items():
            if ais == interactive or ais.This() == interactive.This():
                return name
        return None

    def selection(self) -> list[dict[str, Any]]:
        # reading what is selected does not make the bodies' selection (``ensure_selection``): the window reads it after every scene
        refs: list[dict[str, Any]] = []
        self.context.InitSelected()
        while self.context.MoreSelected():
            interactive = self.context.SelectedInteractive()
            name = self._name_of(interactive) if interactive is not None else None
            if name is not None:
                item = self.items[name]
                owner = self.context.SelectedOwner()
                mode = owner.SelectionMode() if hasattr(owner, "SelectionMode") else None
                sub = self.context.SelectedShape() if self.context.HasSelectedShape() else None
                if item.flat:
                    ref = topology.reference(name, item.kind, "body", item.shape)
                    ref["view"] = "flat pattern"
                    refs.append(ref)
                elif mode == MODE_FACE or (sub is not None and sub.ShapeType() == TopAbs_FACE and mode != MODE_BODY):
                    refs.append(topology.reference(name, item.kind, "face", item.shape, sub, item.trsf()))
                elif mode == MODE_EDGE or (sub is not None and sub.ShapeType() == TopAbs_EDGE and mode != MODE_BODY):
                    refs.append(topology.reference(name, item.kind, "edge", item.shape, sub, item.trsf()))
                elif mode == MODE_VERTEX or (sub is not None and sub.ShapeType() == TopAbs_VERTEX and mode != MODE_BODY):
                    refs.append(topology.reference(name, item.kind, "vertex", item.shape, sub, item.trsf()))
                else:
                    refs.append(topology.reference(name, item.kind, "body", item.shape))
                if item.source != name:
                    refs[-1]["source"] = item.source
                if item.instance:
                    refs[-1]["instance"] = True
            self.context.NextSelected()
        marks = [(key, self.mark_ref(key)) for key in self.marks]
        if any(ref is None for _key, ref in marks):  # gone with a rebuild: no longer selected
            self.set_marks([key for key, ref in marks if ref is not None])
        return refs + [ref for _key, ref in marks if ref is not None]

    def clear_selection(self) -> None:
        self.context.ClearSelected(False)
        self.set_marks([])
        self.redraw()

    def select_body(self, name: str, add: bool = False) -> None:
        self.ensure_selection()
        items = self.items_for(name)
        if not items:
            return
        if not add:
            self.context.ClearSelected(False)
            self.set_marks([])
        for item in items:
            self.context.AddOrRemoveSelected(self.ais[item.name], False)
        self.context.UpdateCurrentViewer()

    def hover(self, x: int, y: int) -> None:
        self.ensure_selection()
        if self.reftool.kind:
            self.reftool.move(x, y)
            self.redraw()
            return
        if self.dimension_mode:
            draft = self.snapper.draft
            if draft is not None:  # the dimension follows the cursor until a click places it; then it stays
                if draft.phase == "place" and self.snapper.place_draft(x, y):
                    self.redraw()
                return
            self.snapper.set_hover(self.snapper.snap(x, y), (x, y))
            self.redraw()
            return
        key = self.mark_at(x, y)
        if self.mirror_pick:  # Symmetric…: only what the two can mirror about lights up, never a part
            key = key if key and key not in self.marks and self.can_mirror(key) else None
            if self.set_mark_hover(key):
                self.redraw()
            return
        changed = self.set_mark_hover(key)
        if key is not None:  # over a datum, dimension or joint glyph: the part behind it does not light up
            if changed:
                self.context.MoveTo(-10000, -10000, self.view, False)
                self.redraw()
            return
        if changed:
            self.context.MoveTo(x, y, self.view, False)
            self.redraw()
            return
        self.context.MoveTo(x, y, self.view, True)

    def set_hint(self, text: str | None) -> None:
        """A tool's hint, a line in the viewport's bottom-left corner (the Dimension tool's: what to pick, how to place
        and add); None or "" hides it. Drawn by OCCT, never pickable, left out of Gusset's renders."""
        from OCP.AIS import AIS_TextLabel
        from OCP.Aspect import Aspect_TODT_SUBTITLE, Aspect_TOTP_LEFT_LOWER
        from OCP.collections import Vec2_int
        from OCP.Graphic3d import Graphic3d_TMF_2d, Graphic3d_TransformPers, Graphic3d_ZLayerId_TopOSD
        from OCP.TCollection import TCollection_ExtendedString

        from .annotations import COLORS, _color, label_font
        from .theme import CURRENT

        self.hint = text or ""
        if not text:
            if self.hint_label is not None:
                self.context.Remove(self.hint_label, False)
                self.hint_label = None
            return
        if self.hint_label is None:
            label = AIS_TextLabel()
            label.SetHeight(max(11.0, 12.5 * self.scale))
            label.SetFont(label_font())
            label.SetColor(_color(CURRENT.mute))
            label.SetDisplayType(Aspect_TODT_SUBTITLE)
            label.SetColorSubTitle(_color(COLORS["dimension_fill"]))
            label.SetZLayer(Graphic3d_ZLayerId_TopOSD)
            label.SetTransformPersistence(Graphic3d_TransformPers(
                Graphic3d_TMF_2d, Aspect_TOTP_LEFT_LOWER, Vec2_int(round(14 * self.scale), round(16 * self.scale))))
            self.hint_label = label
        self.hint_label.SetText(TCollection_ExtendedString(f" {text} ", True))
        if self.context.IsDisplayed(self.hint_label):
            self.context.Redisplay(self.hint_label, False)
        else:
            self.context.Display(self.hint_label, 0, -1, False)
            self.context.Deactivate(self.hint_label)

    def dimension_geometry(self, name: str) -> dict[str, Any] | None:
        """A saved dimension's geometry in world coordinates, as the Dimension tool's draft has it
        (``dimension_tool.cursor_place``): its anchors, a round one's centre and axis, an angle's vertex and
        directions; None when it is not drawn."""
        ann = self.annotations
        d = next((x for x in ann.data.get("dimensions") or [] if x.get("name") == name), None)
        if d is None:
            return None
        anchors = [ann._anchor(a) for a in d.get("anchors") or []]
        if len(anchors) != 2 or any(p is None for p in anchors):
            return None
        geo: dict[str, Any] = {"kind": d.get("kind"), "anchors": anchors, "instance": d["anchors"][0][0]}
        if d.get("center") and d.get("axis"):
            geo.update(center=ann._anchor(d["center"]), axis=ann._local_dir(d["center"][0], d["axis"]))
            if geo["kind"] == "radius":
                geo["center"] = anchors[0]
            else:
                geo["center"] = [(anchors[0][i] + anchors[1][i]) / 2 for i in range(3)]
        if geo["kind"] == "angle":
            if not (d.get("vertex") and d.get("dirs")):
                return None
            geo.update(vertex=ann._anchor(d["vertex"]), da=ann._local_dir(d["vertex"][0], d["dirs"][0]),
                       db=ann._local_dir(d["vertex"][0], d["dirs"][1]))
        return geo

    def to_local(self, instance: str, world) -> list[float]:
        """A world point in ``instance``'s own coordinates ("" or an instance not shown: the world's)."""
        item = self.items.get(instance) if instance else None
        if item is None:
            return [float(v) for v in world]
        from OCP.gp import gp_Pnt

        q = gp_Pnt(*[float(v) for v in world]).Transformed(item.trsf().Inverted())
        return [q.X(), q.Y(), q.Z()]

    def set_dimension_mode(self, on: bool) -> None:
        """The Dimension tool on or off: on, faces and edges are pickable and the cursor snaps."""
        self.dimension_mode = bool(on)
        self.context.ClearSelected(False)
        self.set_mark_hover(None)
        self.set_marks([])
        self.snapper.clear()
        self.apply_filters()
        if self.diff_spec is not None:
            self._draw_annotations()
        self.redraw()

    def set_reference_mode(self, kind: str | None, keep_plane: bool = False) -> None:
        """The Point, Axis, Plane or Line tool on (``kind``) or off: hover lights a primary plane, a click picks it.
        ``keep_plane``: switching between Point, Axis and Line keeps the locked plane."""
        self.context.ClearSelected(False)
        self.context.MoveTo(-10000, -10000, self.view, False)
        self.set_mark_hover(None)
        self.set_marks([])
        self.reftool.set_kind(kind, keep_plane=keep_plane)
        self.show_sketch_plane()
        self.apply_filters()  # Point, Axis and Line snap on the parts' faces and edges
        self.redraw()

    def show_sketch_plane(self) -> None:
        """The primary planes as the tool's locked plane says: only it (the others' traces on it), or all three."""
        on = self.reftool.basis
        if self.annotations.primary_only != on:
            self.annotations.primary_only = on
            self._draw_annotations()

    def set_markup_mode(self, on: bool) -> None:
        """Mark up on or off: on, nothing under the cursor lights up; off, the marks go."""
        self.markup_mode = bool(on)
        self.context.MoveTo(-10000, -10000, self.view, False)
        self.set_mark_hover(None)
        if not on:
            self.markup.clear()
        self.redraw()

    def click(self, x: int, y: int, toggle: bool) -> bool:
        """Select what is under (x, y); returns True if the view cube was clicked (the camera then
        holds the cube's view, not yet redrawn: the widget glides to it)."""
        self.ensure_selection()
        self.context.MoveTo(x, y, self.view, False)
        if self.context.HasDetected():
            detected = self.context.DetectedInteractive()
            if detected is not None and detected.This() == self.cube.This():
                return self._cube_click()
        key = self.mark_at(x, y)
        if key is not None:  # a datum, dimension or joint glyph, over whatever part is behind it
            self.context.MoveTo(-10000, -10000, self.view, False)
            self.select_mark(key, toggle or self.pairs_with(key))
            return False
        pair = not toggle and self.pairs_with_detected()
        scheme = (AIS_SelectionScheme.AIS_SelectionScheme_XOR if toggle else
                  AIS_SelectionScheme.AIS_SelectionScheme_Add if pair else
                  AIS_SelectionScheme.AIS_SelectionScheme_Replace)
        self.context.SelectDetected(scheme)
        if not (toggle or pair):
            self.set_marks([])
        self.context.UpdateCurrentViewer()
        return False

    def _cube_click(self) -> bool:
        from OCP.AIS import AIS_ViewCubeOwner

        owner = self.context.DetectedOwner()
        if isinstance(owner, AIS_ViewCubeOwner):
            self.view.SetProj(owner.MainOrientation())
            self.fit(redraw=False)
        return True

    def pick_refs(self, points: list[tuple[int, int]], limit: int = 8) -> list[dict[str, Any]]:
        """What lies under each pixel (physical pixels in the current view): the faces of the
        bodies there (a body where it shows no faces), each once, with the 3D point of the first pick
        in world coordinates. The view does not change; the selection filters come back as they were."""
        self.ensure_selection()
        refs: list[dict[str, Any]] = []
        seen: set[str] = set()
        in_diff = self.diff_spec is not None
        if in_diff:  # a diff: only the diffed parts' own builds are under a mark (faces of the shown side)
            for ais, *_rest in self.diff_bodies:
                self.context.Activate(ais, MODE_FACE, False)
        else:
            for name, ais in self.ais.items():
                if not self.items[name].flat:
                    self.context.Activate(ais, MODE_FACE, False)
        try:
            for x, y in points:
                self.context.MoveTo(int(x), int(y), self.view, False)
                if not self.context.HasDetected():
                    continue
                interactive = self.context.DetectedInteractive()
                sub = self.context.DetectedShape() if self.context.HasDetectedShape() else None
                body = next((b for b in self.diff_bodies if interactive is not None
                             and (b[0] == interactive or b[0].This() == interactive.This())), None) if in_diff else None
                if body is not None:
                    _ais, shape, where, side, part, item_kind = body
                    kind = "face" if sub is not None and sub.ShapeType() == TopAbs_FACE else "body"
                    ref = topology.reference(part, item_kind, kind, shape, sub if kind == "face" else None,
                                             where if kind == "face" else None)
                    ref["build"] = side  # faces of the build before or after the change
                    name, item = part, None
                else:
                    name = self._name_of(interactive) if interactive is not None and not in_diff else None
                    if name is None:
                        continue
                    item = self.items[name]
                    if sub is not None and sub.ShapeType() == TopAbs_FACE and not item.flat:
                        ref = topology.reference(name, item.kind, "face", item.shape, sub, item.trsf())
                    else:
                        ref = topology.reference(name, item.kind, "body", item.shape)
                if ref["id"] in seen:
                    continue
                seen.add(ref["id"])
                if item is not None and item.source != name:
                    ref["source"] = item.source
                selector = self.context.MainSelector()
                if selector.NbPicked() > 0:
                    p = selector.PickedPoint(1)
                    ref["point"] = [round(p.X(), 3), round(p.Y(), 3), round(p.Z(), 3)]
                refs.append(ref)
                if len(refs) >= limit:
                    break
        finally:
            self.context.MoveTo(-10000, -10000, self.view, False)
            for ais, *_rest in self.diff_bodies:
                self.context.Deactivate(ais)
            self.apply_filters()
        return refs

    def _project_callouts(self, width: int, height: int, cube_scale: float) -> None:
        if not self.diff_callouts.pins or width < 1 or height < 1:
            return
        camera = self.view.Camera()
        aspect = width / height
        if abs(camera.Aspect() - aspect) > 1e-6:
            # ToPixMap uses the output's aspect ratio, which may differ from the native window.
            camera = self.camera()
            camera.SetAspect(aspect)
        cube_size = 140 * cube_scale if self.context.IsDisplayed(self.cube) else 0
        self.diff_callouts.update(camera, width, height, self.scale, cube_size)

    def redraw(self) -> None:
        if self.diff_callouts.pins:
            self._project_callouts(*self.window.Size(), self.scale)
        if self.ground is not None:
            self.ground.update(self.view)
        self.view.Redraw()

    def move_camera(self, change, *args) -> None:
        """Drag or zoom the model (``view.Rotation``, ``Pan``, ``ZoomAtPoint``) and draw the frame,
        with screen-space labels kept attached."""
        change(*args)
        self.redraw()

    # ----------------------------------------------------------------- output
    @contextmanager
    def held(self) -> Iterator[None]:
        """Draw nothing on screen inside, until an explicit ``redraw``: with the view's immediate update on, OCCT
        draws a frame inside its camera calls (``SetProj``, ``FitAll``). An agent's render poses and frames the
        scene for ``render_png`` only; the user's viewport keeps showing what it showed."""
        old = self.view.SetImmediateUpdate(False)
        try:
            yield
        finally:
            self.view.SetImmediateUpdate(old)

    def render_png(self, path: str | Path, width: int, height: int, redraw: bool = True, hint: bool = False) -> Path:
        """Render the current view offscreen at the given size and save it as PNG. ``redraw=False``: the caller
        draws the window again itself (after putting back a camera or scene it changed for this render), so the
        screen never shows the render's view. ``hint``: keep a tool's hint in the corner (a capture of the window, as
        the user sees it); Gusset's other renders leave it out."""
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        image = Image_AlienPixMap()
        win_w, win_h = self.window.Size()
        factor = width / win_w if win_w else 1.0
        rescale = abs(factor - 1.0) > 0.05
        if rescale:  # keep the view cube the same share of the image as on screen
            self._scale_cube(self.scale * factor)
            self.context.Redisplay(self.cube, False)
        try:
            self._project_callouts(width, height, self.scale * (factor if rescale else 1.0))
            if self.ground is not None:
                self.ground.update(self.view)
            hint = not hint and self.hint_label is not None and self.context.IsDisplayed(self.hint_label)
            if hint:  # a tool's hint is the app's, as the gears are
                self.context.Erase(self.hint_label, False)
            try:
                with self.gear.hidden() if self.gear is not None else nullcontext():  # the busy gears are the app's
                    ok = self.view.ToPixMap(image, width, height, Graphic3d_BufferType.Graphic3d_BT_RGB)
            finally:
                if hint:
                    self.context.Display(self.hint_label, 0, -1, False)
                    self.context.Deactivate(self.hint_label)
        finally:
            if rescale:
                self._scale_cube(self.scale)
                self.context.Redisplay(self.cube, False)
            if redraw and (rescale or (width, height) != (win_w, win_h)):
                self.redraw()
        if not ok:
            raise RuntimeError("offscreen render failed (V3d_View::ToPixMap)")
        if not image.Save(TCollection_AsciiString(str(path))):
            raise RuntimeError(f"could not save {path}")
        return path

    def close(self) -> None:
        """Release the view before its native window goes away, and free every OCCT object of this core now.

        All views share one OpenGL driver, so an OCCT object freed later, by whatever still holds this core (a slot,
        a closure), would be freed with another window's context current, and on Windows that window's next redraw
        crashes (an access violation). Freed here, in the order Python frees a core nobody holds, a stray reference
        keeps only an empty, closed core."""
        if self.closed:
            return
        self.diff_callouts.clear()
        self.markup.close()
        self.context.RemoveAll(False)
        self.view.Remove()
        self.__dict__.clear()
        self.closed = True

    def project(self, name: str, xyz) -> tuple[int, int]:
        """Pixel position (physical pixels) of a point given in a component's own coordinates (``name`` empty: in
        world coordinates)."""
        from OCP.gp import gp_Pnt

        p = gp_Pnt(*xyz)
        if name:
            p = p.Transformed(self.items_for(name)[0].trsf())
        return self.view.Convert(p.X(), p.Y(), p.Z())

    def gl_info(self) -> dict[str, str]:
        from OCP.collections import IndexedDataMap_TCollection_AsciiString_TCollection_AsciiString as Info
        from OCP.Graphic3d import Graphic3d_DiagnosticInfo

        info = Info()
        self.view.DiagnosticInformation(info, Graphic3d_DiagnosticInfo.Graphic3d_DiagnosticInfo_Basic)
        out = {}
        for i in range(1, info.Extent() + 1):
            out[info.FindKey(i).ToCString()] = info.FindFromIndex(i).ToCString()
        from ..qtenv import loaded_opengl_module

        if module := loaded_opengl_module():
            out["opengl32"] = module
        return out


# ms a paint event's frame waits, so the paint events that come together draw one frame between them
REDRAW_AFTER = 10
# ms at most a resize's frame waits for the window system's expose of the resized window (10 ms later on X11, at times
# over 100 ms while the app is busy): the resize, Qt's paint event and the expose draw one frame between them, not three
EXPOSE_WAIT = 150
START_AFTER = 500  # ms after the viewport shows that its view starts if no paint started it first


class OCCViewerWidget(QWidget):
    """Qt widget hosting a ``ViewerCore``. Emits ``selectionChanged`` with references."""

    selectionChanged = Signal(list)
    sceneClicked = Signal()  # the user clicked the scene (not the view cube), after selectionChanged
    markupChanged = Signal()  # Mark up: a mark was drawn, undone or cleared
    ready = Signal()
    dimensionPicked = Signal(dict)  # the Dimension tool's pick (app/dimension_tool.py)
    dimensionCancelled = Signal()  # Esc with the Dimension tool on
    draftChanged = Signal()  # the Dimension tool's draft dimension was placed, or its value typed
    draftEntered = Signal()  # Enter on the draft dimension: add it
    draftMenuRequested = Signal(object)  # right-click with a draft dimension: its menu at this global position
    dimensionMoved = Signal(str, list)  # a saved dimension's tag dragged: its name and the world point it was left at
    dimensionEditRequested = Signal(str)  # a double-click on a saved dimension's tag: type its value there
    dimensionValueEntered = Signal(str, float)  # Enter on a saved dimension's value typed in the viewport
    referencePicked = Signal(dict)  # a primary plane picked and locked (Plane: its values)
    referencePlaced = Signal(dict)  # Point or Axis: a click on the locked plane adds one
    referenceCancelled = Signal()  # Esc with Point, Axis or Plane on
    referenceHovered = Signal()  # Line: what the cursor snaps to changed
    lineFinished = Signal(dict)  # Line: the chain ended (a double-click, or its first point clicked again)
    annotationMenuRequested = Signal(str, object)  # right-click on a datum, reference, dimension or constraint: key, pos
    sceneMenuRequested = Signal(str, object)  # right-click on a part ("part:<name>"), a joint glyph or nothing (""): pos
    # a click on a datum, reference, dimension, constraint or joint glyph (its key), or elsewhere after one (None)
    annotationClicked = Signal(object)
    annotationDeleteRequested = Signal(str)  # Delete with a dimension, constraint or reference selected: its key
    # Ctrl-drag of a component (decided with Faraz on 2026-12-08, "Component DOF and Ctrl-drag"): the press grabs a
    # point of it, each move is the cursor's line of sight (a point on it, its direction), release keeps, Esc cancels
    componentDragStarted = Signal(str, list)  # the component and the grabbed point (world)
    componentDragged = Signal(list, list)
    componentDropped = Signal()
    componentDragCancelled = Signal()

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        # OCCT draws into a native window of its own. Only its ancestors need one too: by default Qt also gave every
        # sibling of the viewport and of each ancestor its own (the docks, toolbar, menu and status bars, the bars over
        # the viewport), and as the window opened each one's resize and expose took 10-25 ms, a third of a second in
        # all. Nothing overlaps the viewport, so they paint as ordinary widgets.
        QCoreApplication.setAttribute(Qt.ApplicationAttribute.AA_DontCreateNativeWidgetSiblings)
        self.setAttribute(Qt.WidgetAttribute.WA_NativeWindow)
        self.setAttribute(Qt.WidgetAttribute.WA_PaintOnScreen)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setMinimumSize(320, 240)
        self.core: ViewerCore | None = None
        self._started = False  # the core showed its pending scene and the widget emitted ready
        self._start_queued = False  # a step of starting the view waits for its turn (_start_core)
        # a resize's or a paint event's frame waits for its turn (_queue_redraw); a resize's, for the window's expose
        self._redraw_timer = QTimer(self, singleShot=True)
        self._redraw_timer.timeout.connect(self._queued_redraw)
        self._expose_wait = False
        self._resized = False  # the view sizes itself to the window again at the resize's frame (_queued_redraw)
        self._pending: dict[str, Any] | None = None  # the scene to show once the view exists (set_scene's arguments)
        self._marking = False  # a pen line is being drawn (Mark up)
        self._press: QPoint | None = None
        self._button = Qt.MouseButton.NoButton
        self._dragging = False
        self._moving: tuple[str, str] | None = None  # a dimension being dragged: ("draft" or "dimension", its name)
        self._part: tuple[str, list[float]] | None = None  # a Ctrl-press on a component: it and the point grabbed
        self.part_drag = True  # whether a Ctrl-drag moves a component (the window turns it off while it cannot)
        self._glide: QVariantAnimation | None = None
        # the last datum, reference, dimension or constraint selected (Delete deletes it), or None
        self.selected_annotation: str | None = None

    # --------------------------------------------------------------- lifecycle
    def paintEngine(self):  # noqa: N802 - Qt API; OCCT paints this window itself
        return None

    @property
    def view_started(self) -> bool:
        """The view exists and drew its first frame."""
        return self.core is not None and self._started

    def redraw_overlay(self) -> None:
        """Draw the immediate layers again (the busy gears, app/busy_gear.py) over the last frame of the model. Not while
        a resize's frame waits (``_queue_redraw``): the view has no frame at its new size yet to draw them over (its
        blit failed, GL_INVALID_OPERATION), and that frame draws them."""
        if self.view_started and not self.core.closed and not self._resized:
            self.core.view.RedrawImmediate()

    def ensure_core(self) -> ViewerCore:
        """The view, made now if it is not there yet, with the scene it was given meanwhile shown."""
        if self.core is None:
            self._make_core()
        if not self._started:
            self._started = True
            if self._pending is not None:
                pending, self._pending = self._pending, None
                self.core.set_scene(**pending)
            self.ready.emit()
        return self.core

    def _make_core(self) -> None:
        self.core = ViewerCore(int(self.winId()), self.devicePixelRatioF(),
                               show=not self.testAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen))
        self.core.defer_selection = next_turn  # a scene's bodies show first, their selection a turn later
        self._started = False
        self.windowHandle().installEventFilter(self)  # its expose after a resize (_queue_redraw)

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        if self.core is None:
            # The window goes on screen and paints first (the view starts at its first paint, or after START_AFTER
            # without one). The OpenGL driver, the view (its OpenGL context) and its first frame (which bakes the
            # studio's lighting) then each take a turn of the event loop of their own: all at once, with the panels,
            # the window did not answer for most of a second as it opened. A call that needs the view makes it at once
            # (``ensure_core``).
            QTimer.singleShot(START_AFTER, self._queue_start)

    def _queue_start(self) -> None:
        if self.core is None and not self._start_queued:
            self._start_queued = True
            next_turn(self._start_core)

    def _start_core(self) -> None:
        """One step of starting the view per turn: the shared OpenGL driver, then the view, then its first frame."""
        self._start_queued = False
        if self.core is not None or not self.isVisible():
            return
        if ViewerCore._driver is None:
            ViewerCore.make_driver()
            self._queue_start()
            return
        self._make_core()
        next_turn(self._first_frame)

    def _first_frame(self) -> None:
        if self.core is not None and not self._started:
            self.core.redraw()
            self.ensure_core()

    def closeEvent(self, event) -> None:  # noqa: N802
        self.release()
        super().closeEvent(event)

    def release(self) -> None:
        self.stop_glide()
        if self.core is not None:
            self.core.close()
            self.core = None
            self._started = False

    def paintEvent(self, event) -> None:  # noqa: N802
        if self.core is None:
            self._queue_start()  # the window is on screen: start the view
        elif self._started:  # (the first frame draws in a turn of its own: _first_frame)
            self._queue_redraw()

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        if self.core is not None:
            self.core.view.MustBeResized()
            if self._started:
                self._expose_wait = self._resized = True
                self._redraw_timer.start(EXPOSE_WAIT)

    def eventFilter(self, obj, event) -> bool:  # noqa: N802 - the native window's expose
        if self._expose_wait and event.type() == QEvent.Type.Expose and obj is self.windowHandle():
            self._expose_wait = False
            self._redraw_timer.start(0)  # its paint event comes at once, and draws nothing more
        return False

    def _queue_redraw(self) -> None:
        """Draw the model once, ``REDRAW_AFTER`` from now (a resize's frame: at the window's expose, ``EXPOSE_WAIT`` at
        most). A resize brought its own redraw and two paint events (Qt's, and the window system's expose a few ms
        later), each a full frame (about 250 ms at 1600 x 1000 on llvmpipe), so a bar shown above the viewport drew the
        model three times."""
        if not self._redraw_timer.isActive():
            self._redraw_timer.start(REDRAW_AFTER)

    def _queued_redraw(self) -> None:
        self._expose_wait = False
        # not after its window closed or hid (its next paint event draws, sized as it is then)
        if self.view_started and not self.core.closed and self.isVisible():
            resized, self._resized = self._resized, False
            if resized:
                # OCCT reads the window's size from the X server on a connection of its own: at the resize, before Qt
                # flushed its request, it could read the old size; its multisampled frame then did not fit the
                # resized window ("FBO blitting has failed", GL_INVALID_OPERATION). By the expose, it has the new one.
                self.core.view.MustBeResized()
            self.core.redraw()

    # ----------------------------------------------------------------- camera
    def glide(self, change) -> None:
        """Apply a camera change as an eased glide: ``change(core)`` moves the camera without
        redrawing (``core.set_view(name, redraw=False)``, ``core.fit_to(names, redraw=False)``)."""
        core = self.ensure_core()
        if self.markup_held():
            return  # the marks mark this view
        self.stop_glide()
        start = core.camera()
        change(core)
        self._glide_from(start)

    def fit(self) -> None:
        self.glide(lambda c: c.fit(redraw=False))

    def set_view(self, name: str) -> None:
        self.glide(lambda c: c.set_view(name, redraw=False))

    def fit_to(self, names: list[str]) -> None:
        self.glide(lambda c: c.fit_to(names, redraw=False))

    def stop_glide(self) -> None:
        if self._glide is not None:
            self._glide.stop()
            self._glide = None

    @property
    def gliding(self) -> bool:
        return self._glide is not None

    def _glide_from(self, start) -> None:
        """Glide from ``start`` to where the camera is now (set but not drawn yet)."""
        core = self.core
        end = core.camera()
        if not motion.enabled() or not self.isVisible():
            core.show_camera(start, end, 1.0)
            return
        core.view.Camera().Copy(start)
        anim = QVariantAnimation(self)
        anim.setStartValue(0.0)
        anim.setEndValue(1.0)
        anim.setDuration(motion.CAMERA_MS)
        anim.setEasingCurve(QEasingCurve.Type.InOutCubic)
        anim.valueChanged.connect(lambda v: self.core is not None and self.core.show_camera(start, end, float(v)))

        def done() -> None:
            if self.core is not None:
                self.core.show_camera(start, end, 1.0)
            if self._glide is anim:
                self._glide = None

        anim.finished.connect(done)
        self._glide = anim
        anim.start()

    # ------------------------------------------------------------------ scene
    def set_scene(self, items: list[SceneItem], joints: list[dict[str, Any]] | None = None,
                  cosmetics: list[dict[str, Any]] | None = None, annotations: dict[str, Any] | None = None,
                  fit: bool | list[str] = False) -> None:
        """Show a build in one pass with one redraw (``ViewerCore.set_scene``)."""
        scene = {"items": items, "joints": joints, "cosmetics": cosmetics, "annotations": annotations, "fit": fit}
        if self.core is None:
            self._pending = scene
            return
        self.core.set_scene(**scene)
        self.selectionChanged.emit(self.core.selection())

    def set_items(self, items: list[SceneItem], fit: bool | list[str] = False) -> None:
        if self.core is None:
            pending = self._pending or {}
            self._pending = dict(pending, items=items, fit=fit)
            return
        self.core.set_items(items, fit=fit)
        self.selectionChanged.emit(self.core.selection())

    def highlight(self, refs: list[dict[str, Any]], severity: str = "error") -> int:
        return self.ensure_core().highlight(refs, severity)

    def set_placements(self, placements: dict[str, Any]) -> None:
        if self.core is not None:
            self.core.set_placements(placements)

    def clear_highlight(self) -> None:
        if self.core:
            self.core.clear_highlight()

    def set_ghost(self, spec: dict[str, Any] | None) -> None:
        if self.core is not None:
            self.core.set_ghost(spec)

    def set_filter(self, kind: str, on: bool) -> None:
        core = self.ensure_core()
        core.filters[kind] = on
        core.apply_filters()

    def selection(self) -> list[dict[str, Any]]:
        return self.core.selection() if self.core else []

    def clear_selection(self) -> None:
        if self.core:
            self.core.clear_selection()
            self.selected_annotation = None
            self.selectionChanged.emit([])

    def select_body(self, name: str, add: bool = False) -> None:
        if self.core:
            self.core.select_body(name, add=add)
            self._sync_marks()
            self.selectionChanged.emit(self.core.selection())

    def set_part_related(self, keys: list[str]) -> None:
        if self.core is not None:
            self.core.set_part_related(keys)

    def select_mark(self, key: str, toggle: bool = False) -> None:
        """Select a datum, reference, dimension, constraint or joint (its key), as a click on it does: drawn in the
        pick colour and in the selection the agent gets."""
        core = self.ensure_core()
        core.select_mark(key, toggle)
        self._sync_marks()
        self.selectionChanged.emit(core.selection())

    def _sync_marks(self) -> None:
        marks = self.core.marks if self.core else []
        self.selected_annotation = next((k for k in reversed(marks) if not k.startswith("joint:")), None)

    def point_to_widget(self, name: str, xyz) -> QPoint:
        """Logical widget position of a point given in a component's own coordinates (``name`` empty: world)."""
        x, y = self.ensure_core().project(name, xyz)
        r = self.devicePixelRatioF()
        return QPoint(round(x / r), round(y / r))

    def frame_png(self) -> tuple[bytes, float]:
        """The view as it is now, at the window's physical size, as PNG bytes, and the device pixel
        ratio (marks drawn on the frame are picked with ``pick_refs`` in the frame's pixels)."""
        import tempfile

        core = self.ensure_core()
        w, h = core.window.Size()
        with tempfile.TemporaryDirectory() as tmp:
            data = core.render_png(Path(tmp) / "frame.png", int(w), int(h)).read_bytes()
        return data, self.devicePixelRatioF()

    # ----------------------------------------------------------------- markup
    def set_markup_mode(self, on: bool) -> None:
        self._marking = False
        self.ensure_core().set_markup_mode(on)
        self.setCursor(Qt.CursorShape.CrossCursor if on else Qt.CursorShape.ArrowCursor)
        self.markupChanged.emit()

    def markup_held(self) -> bool:
        """Mark up has marks: the camera holds still, so they stay over what they mark."""
        return self.core is not None and self.core.markup_mode and bool(self.core.markup.marks)

    def markup_undo(self) -> None:
        if self.core is not None:
            self.core.markup.undo()
            self.core.redraw()
            self.markupChanged.emit()

    def markup_clear(self) -> None:
        if self.core is not None:
            self.core.markup.clear()
            self.core.redraw()
            self.markupChanged.emit()

    def _stroke(self, step: str, x: int, y: int) -> None:
        """A pen line's ``begin``, ``extend`` or ``end`` at (x, y) in physical pixels."""
        markup = self.core.markup
        if step == "begin":
            self.stop_glide()
            markup.begin(x, y)
        elif step == "extend":
            markup.extend(x, y)
        else:
            markup.extend(x, y)
            markup.end()
        self.core.redraw()
        if step == "end":
            self.markupChanged.emit()

    def stroke_at(self, points: list[tuple[float, float]]) -> None:
        """Draw a pen line through logical pixels, as a drag would (tests and scripted evidence)."""
        r = self.devicePixelRatioF()
        px = [(int(x * r), int(y * r)) for x, y in points]
        self._stroke("begin", *px[0])
        for p in px[1:-1]:
            self._stroke("extend", *p)
        self._stroke("end", *px[-1])

    def set_dimension_mode(self, on: bool) -> None:
        self.ensure_core().set_dimension_mode(on)
        self._sync_marks()
        self.selectionChanged.emit([])

    def set_reference_mode(self, kind: str | None, keep_plane: bool = False) -> None:
        core = self.ensure_core()
        tool = core.reftool
        locked = tool.plane is not None
        was = sketch_view(tool.kind, tool.basis) if locked else None
        core.set_reference_mode(kind, keep_plane=keep_plane)
        if locked and tool.plane is None:
            self.restore_sketch_view()  # the tool ended or changed: the view from before its plane was locked
        elif locked and sketch_view(tool.kind, tool.basis) != was:  # Axis <-> Point or Line on the same plane
            view = sketch_view(tool.kind, tool.basis)
            self.glide(lambda c: c.set_view(view, redraw=False))
        self._sync_marks()
        self.selectionChanged.emit([])

    def _reference_click(self, x: int, y: int) -> None:
        """A click with Point, Axis or Plane on (physical pixels): the view cube turns the view, else pick a primary
        plane or a new position on the picked one."""
        core = self.ensure_core()
        core.ensure_selection()
        core.context.MoveTo(x, y, core.view, False)
        if core.context.HasDetected() and core.context.DetectedInteractive() is not None and (
                core.context.DetectedInteractive().This() == core.cube.This()):
            start = core.camera()
            if core.click(x, y, False):
                self._glide_from(start)
            return
        spec = core.reftool.click(x, y)
        if spec is not None and spec.get("lock"):
            self.lock_plane(spec["kind"] != "plane")
        core.redraw()
        if spec is not None and spec.get("done"):
            (self.lineFinished if spec["kind"] == "line" else self.referencePlaced).emit(spec)
        elif spec is not None:
            self.referencePicked.emit(spec)

    def lock_plane(self, turn: bool = True) -> None:
        """The tool's plane is locked: the other primary planes hide and (``turn``) the view glides to the tool's
        view of it (``sketch_view``), fitting the model; the view before is kept for ``leave_plane``."""
        core = self.ensure_core()
        core.show_sketch_plane()
        if turn and core.reftool.plane is not None:
            self._sketch_camera = core.camera()
            view = sketch_view(core.reftool.kind, core.reftool.basis)
            self.glide(lambda c: c.set_view(view, redraw=False))

    def leave_plane(self) -> bool:
        """Leave the locked plane (Esc, the bar's chip): the planes come back and the view glides back to where it
        was. Whether one was locked."""
        core = self.core
        if core is None or not core.reftool.leave():
            return False
        core.show_sketch_plane()
        self.restore_sketch_view()
        core.redraw()
        self.referenceHovered.emit()
        return True

    def restore_sketch_view(self) -> None:
        """The view from before the plane was locked, gliding back (once)."""
        saved, self._sketch_camera = getattr(self, "_sketch_camera", None), None
        if saved is not None and self.core is not None:
            self.glide(lambda c: c.view.Camera().Copy(saved))

    def finish_line(self) -> bool:
        """End the Line tool's chain (a double-click, Esc): emits it when it has a line. Whether one was drawing."""
        core = self.core
        if core is None or core.reftool.kind != "line" or core.reftool.spec is None:
            return False
        spec = core.reftool.finish()
        core.redraw()
        if spec is not None:
            self.lineFinished.emit(spec)
        else:
            self.referenceHovered.emit()
        return True

    def double_click_at(self, x: int, y: int) -> None:
        """Programmatic double-click in logical pixels (tests): the click, then the double-click."""
        self.click_at(x, y)
        if self.core is not None and self.core.reftool.kind == "line":
            self.finish_line()

    def _hover(self, x: int, y: int) -> None:
        """Hover at (x, y) (physical pixels); Line tells the window when its snap changed."""
        self.core.hover(x, y)
        if self.core.reftool.kind and self.core.reftool.take_snap_changed():
            self.referenceHovered.emit()

    def _dimension_click(self, x: int, y: int) -> None:
        """A click with the Dimension tool on: pick what the cursor snaps to (physical pixels); with a draft dimension
        following the cursor, place it there and type its value (Enter adds it)."""
        core = self.ensure_core()
        draft = core.snapper.draft
        if draft is not None and not self.measuring_tool():
            if draft.phase == "place":
                core.snapper.place_draft(x, y)
                draft.phase = "edit"
                core.snapper.draw_draft()
                core.redraw()
                self.setFocus()
                self.draftChanged.emit()
            return
        core.ensure_selection()
        core.context.MoveTo(x, y, core.view, False)
        if core.context.HasDetected() and core.context.DetectedInteractive() is not None and (
                core.context.DetectedInteractive().This() == core.cube.This()):
            start = core.camera()
            if core.click(x, y, False):
                self._glide_from(start)
            return
        # what the hover shows is what the click picks (on Windows a second detection at the same pixel could find
        # the face's edge though the face was outlined); else what the cursor snaps to here
        target = core.snapper.hover_near(x, y, CLICK_SLOP * core.scale) or core.snapper.snap(x, y)
        if target is None:
            return
        core.snapper.pick(target)
        core.snapper.hover = None
        core.snapper.draw()
        core.redraw()
        self.dimensionPicked.emit(target)

    def measuring_tool(self) -> bool:
        """Whether the picks are the Measure tool's (no draft dimension: it saves nothing)."""
        return bool(getattr(self.window(), "measuring", False))

    def drag_at(self, start: tuple[int, int], end: tuple[int, int], steps: int = 6) -> None:
        """Programmatic press, drag and release of the left button in logical pixels (tests and evidence)."""
        from PySide6.QtCore import QPointF
        from PySide6.QtGui import QMouseEvent as Ev

        def send(kind, x, y, buttons):
            ev = Ev(kind, QPointF(x, y), self.mapToGlobal(QPointF(x, y)), Qt.MouseButton.LeftButton, buttons,
                    Qt.KeyboardModifier.NoModifier)
            {Ev.Type.MouseButtonPress: self.mousePressEvent, Ev.Type.MouseMove: self.mouseMoveEvent,
             Ev.Type.MouseButtonRelease: self.mouseReleaseEvent}[kind](ev)

        send(Ev.Type.MouseButtonPress, *start, Qt.MouseButton.LeftButton)
        for i in range(1, steps + 1):
            x = start[0] + (end[0] - start[0]) * i / steps
            y = start[1] + (end[1] - start[1]) * i / steps
            send(Ev.Type.MouseMove, x, y, Qt.MouseButton.LeftButton)
        send(Ev.Type.MouseButtonRelease, *end, Qt.MouseButton.NoButton)

    def hover_at(self, x: int, y: int) -> None:
        """Programmatic hover in logical pixels (tests)."""
        r = self.devicePixelRatioF()
        self.ensure_core()
        self._hover(int(x * r), int(y * r))

    def tag_to_widget(self, key: str) -> QPoint | None:
        """Logical widget position of a dimension's or constraint's tag (tests)."""
        core = self.ensure_core()
        tag = next((t for t in core.annotations.tags if t["key"] == key), None)
        if tag is None:
            return None
        x, y = core.view.Convert(*tag["at"])
        r = self.devicePixelRatioF()
        h = tag["height"] * 0.6
        return QPoint(round((x + (0 if tag["centre"] else 2 * h)) / r), round((y - (0 if tag["centre"] else h)) / r))

    def right_click_at(self, x: int, y: int) -> str | None:
        """A right-click in logical pixels: on a datum, reference, dimension or constraint (its tag or its lines),
        ask for its menu; on a joint's glyph, a part or nothing, for the scene's (Hide, Isolate, Show all hidden).
        Returns the key: the mark's, ``part:<name>``, or "" for nothing."""
        core = self.ensure_core()
        r = self.devicePixelRatioF()
        at = self.mapToGlobal(QPoint(x, y))
        if core.dimension_mode and core.snapper.draft is not None:  # the draft's name, tolerance, driving or variable
            self.draftMenuRequested.emit(at)
            return "draft"
        hit = core.mark_at(x * r, y * r)
        if hit and not hit.startswith("joint:"):
            self.annotationMenuRequested.emit(hit, at)
            return hit
        if hit is None:
            name = core.part_at(x * r, y * r)
            hit = f"part:{name}" if name else ""
        self.sceneMenuRequested.emit(hit, at)
        return hit

    def _scene_click(self, x: int, y: int, toggle: bool) -> None:
        """A left click (physical pixels) outside the tools: the view cube turns the view; else select what is
        there, a datum, reference, dimension, constraint or joint glyph before the part behind it."""
        core = self.ensure_core()
        before = list(core.marks)
        start = core.camera()
        if core.click(x, y, toggle):
            self._glide_from(start)  # the view cube
            return
        self._picked()
        clicked = core.marks[-1] if core.marks and core.marks != before else None
        if clicked or before:
            self.annotationClicked.emit(clicked)

    def click_at(self, x: int, y: int, toggle: bool = False) -> None:
        """Programmatic click in logical pixels (used by tests and scripted evidence)."""
        core = self.ensure_core()
        r = self.devicePixelRatioF()
        if core.reftool.kind:
            self._hover(int(x * r), int(y * r))
            self._reference_click(int(x * r), int(y * r))
            return
        if core.dimension_mode:
            core.hover(int(x * r), int(y * r))
            self._dimension_click(int(x * r), int(y * r))
            return
        self._scene_click(int(x * r), int(y * r), toggle)

    def _picked(self) -> None:
        """A click in the scene (a pick or empty space) dismisses the highlight of a joint, check or finding.
        The view cube keeps it: turning the view to look at it is what the cube is for."""
        if self.core.highlights:
            self.core.clear_highlight()
        self._sync_marks()
        self.selectionChanged.emit(self.core.selection())
        self.sceneClicked.emit()

    # ------------------------------------------------------------------ mouse
    def line_of_sight(self, x: int, y: int) -> tuple[list[float], list[float]]:
        """The line of sight through the physical pixel (x, y): a point on it and its direction (into the scene)."""
        px, py, pz, vx, vy, vz = self.core.view.ConvertWithProj(int(x), int(y))
        return [px, py, pz], [vx, vy, vz]

    def _px(self, pos) -> tuple[int, int]:
        r = self.devicePixelRatioF()
        return int(pos.x() * r), int(pos.y() * r)

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if self.core is None:
            return
        if self.core.markup_mode and event.button() == Qt.MouseButton.LeftButton:
            self._marking = True
            self._stroke("begin", *self._px(event.position()))
            return
        if self.markup_held():
            return
        self.stop_glide()  # the user takes the camera
        self._press = event.position().toPoint()
        self._button = event.button()
        self._dragging = False
        self._moving = self._grab(*self._px(self._press)) if event.button() == Qt.MouseButton.LeftButton else None
        self._part = None
        core = self.core
        if (self.part_drag and self._moving is None and event.button() == Qt.MouseButton.LeftButton
                and event.modifiers() & Qt.KeyboardModifier.ControlModifier and not core.dimension_mode
                and not core.reftool.kind):
            self._part = core.component_at(*self._px(self._press))

    def mouseMoveEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if self.core is None:
            return
        if self._marking:
            self._stroke("extend", *self._px(event.position()))
            return
        if self.core.markup_mode and self._press is None:
            return  # nothing lights up under the pen
        pos = event.position().toPoint()
        x, y = self._px(pos)
        if self._press is None:
            self._hover(x, y)
            return
        if not self._dragging and (pos - self._press).manhattanLength() > CLICK_SLOP:
            self._dragging = True
            if self._part is not None:  # a Ctrl-drag pulls the component, not the camera
                self.componentDragStarted.emit(*self._part)
                self.componentDragged.emit(*self.line_of_sight(x, y))
                return
            if self._moving is not None:  # a dimension's tag (or the draft) is dragged, not the camera
                self._move_dimension(x, y)
                return
            px, py = self._px(self._press)
            if self._button == Qt.MouseButton.LeftButton and not (event.modifiers() & Qt.KeyboardModifier.ShiftModifier):
                self.core.view.StartRotation(px, py)
            self._last = (px, py)
        if self._dragging:
            if self._part is not None:
                if self._part[0]:  # not after Esc
                    self.componentDragged.emit(*self.line_of_sight(x, y))
            elif self._moving is not None:
                self._move_dimension(x, y)
            elif self._button == Qt.MouseButton.LeftButton and not (event.modifiers() & Qt.KeyboardModifier.ShiftModifier):
                self.core.move_camera(self.core.view.Rotation, x, y)
            else:
                lx, ly = self._last
                self.core.move_camera(self.core.view.Pan, x - lx, ly - y)
                self._last = (x, y)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if self.core is None:
            return
        if self._marking:
            self._marking = False
            self._stroke("end", *self._px(event.position()))
            return
        if self._dragging and self._part is not None:
            kept, self._part = bool(self._part[0]), None
            self._press, self._dragging, self._button = None, False, Qt.MouseButton.NoButton
            if kept:
                self.componentDropped.emit()
            return
        if self._dragging and self._moving is not None:
            self._drop_dimension()
            self._press, self._dragging, self._button, self._moving = None, False, Qt.MouseButton.NoButton, None
            return
        self._moving = None
        if not self._dragging and self._button == Qt.MouseButton.LeftButton and self._press is not None:
            toggle = bool(event.modifiers() & Qt.KeyboardModifier.ControlModifier)
            x, y = self._px(self._press)
            if self.core.reftool.kind:
                self._reference_click(x, y)
                self._press = None
                self._button = Qt.MouseButton.NoButton
                return
            if self.core.dimension_mode:
                self._dimension_click(x, y)
                self._press = None
                self._button = Qt.MouseButton.NoButton
                return
            self._scene_click(x, y, toggle)
        elif not self._dragging and self._button == Qt.MouseButton.RightButton and self._press is not None:
            self.right_click_at(self._press.x(), self._press.y())
        self._press = None
        self._dragging = False
        self._button = Qt.MouseButton.NoButton

    def type_key(self, key: int, text: str = "") -> bool:
        """A key for a dimension's value being typed in the viewport: the Dimension tool's draft (a digit typed while
        it follows the cursor places it there), or a saved dimension's (a double-click on its tag). Enter adds or sets
        it, Esc cancels. Whether the key was taken."""
        core = self.core
        draft = core.snapper.draft if core.dimension_mode and not self.measuring_tool() else None
        editing = core.annotations.editing
        edit = draft.edit if draft is not None and draft.driving else None
        if draft is not None and edit is None:  # variable: no value to type; Enter adds it, Esc cancels
            if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                self.draftEntered.emit()
                return True
            return False
        if edit is None and editing is not None:
            edit = editing["edit"]
        if edit is None:
            return False
        got = edit.key(key, text)
        if got is None:
            return False
        if got == "cancel":
            if draft is not None:
                return False  # Esc: the tool's own (the picks and the draft go)
            core.annotations.editing = None
            core.annotations.draw()
            core.redraw()
            return True
        if got == "enter":
            if draft is not None:
                self.draftEntered.emit()
            elif edit.value() is not None:
                name = editing["name"]
                core.annotations.editing = None
                core.annotations.draw()
                core.redraw()
                self.dimensionValueEntered.emit(name, edit.value())
            return True
        if draft is not None:
            if draft.phase == "place":
                draft.phase = "edit"
                self.draftChanged.emit()
            core.snapper.draw_draft()
        else:
            core.annotations.draw()
        core.redraw()
        return True

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        # the first click of the two added the point: the double-click ends the Line tool's chain there
        if (self.core is not None and event.button() == Qt.MouseButton.LeftButton and self.core.reftool.kind == "line"
                and self.core.reftool.spec is not None):
            self._press, self._dragging, self._button = None, False, Qt.MouseButton.NoButton
            self.finish_line()
            return
        if self.core is not None and event.button() == Qt.MouseButton.LeftButton and self.double_click_tag(
                *self._px(event.position().toPoint())):
            self._press, self._dragging, self._button = None, False, Qt.MouseButton.NoButton
            return
        super().mouseDoubleClickEvent(event)

    def double_click_tag(self, x: float, y: float) -> bool:
        """A double-click at (x, y), physical pixels, on a saved dimension's tag (outside the tools): type its value
        there (``dimensionEditRequested``)."""
        core = self.core
        if core.dimension_mode or core.reftool.kind or core.markup_mode:
            return False
        key = core.annotations.tag_at(core.view, x, y)
        if not key or not key.startswith("dimension:"):
            return False
        self.dimensionEditRequested.emit(key.split(":", 1)[1])
        return True

    # ------------------------------------------------------------ dragging a dimension
    def _grab(self, x: int, y: int) -> tuple[str, str] | None:
        """What a left press at (x, y), physical pixels, drags instead of the camera: the Dimension tool's draft
        (while it follows the cursor, or on its tag once placed), or outside the tools a saved dimension's tag."""
        core = self.core
        if core is None or core.reftool.kind or core.markup_mode:
            return None
        if core.dimension_mode:
            draft = core.snapper.draft
            if draft is not None and not self.measuring_tool() and (
                    draft.phase == "place" or core.snapper.draft_tag_at(x, y)):
                return ("draft", draft.name)
            return None
        key = core.annotations.tag_at(core.view, x, y)
        if key and key.startswith("dimension:") and core.dimension_geometry(key.split(":", 1)[1]) is not None:
            return ("dimension", key.split(":", 1)[1])
        return None

    def _move_dimension(self, x: int, y: int) -> None:
        from .dimension_tool import cursor_place

        core = self.core
        what, name = self._moving
        if what == "draft":
            if core.snapper.place_draft(x, y):
                core.redraw()
            return
        geo = core.dimension_geometry(name)
        at = cursor_place(core.view, x, y, geo) if geo is not None else None
        if at is not None:
            core.annotations.moving[name] = at
            core.annotations.draw()
            core.redraw()

    def _drop_dimension(self) -> None:
        core = self.core
        what, name = self._moving
        if what == "draft":
            draft = core.snapper.draft
            if draft is not None:
                draft.phase = "edit"
                core.snapper.draw_draft()
                core.redraw()
                self.setFocus()
                self.draftChanged.emit()
            return
        at = core.annotations.moving.get(name)
        if at is not None:
            self.dimensionMoved.emit(name, list(at))

    def wheelEvent(self, event: QWheelEvent) -> None:  # noqa: N802
        if self.core is None or self.markup_held():
            return
        self.stop_glide()
        x, y = self._px(event.position())
        step = int(event.angleDelta().y() / 8)
        self.core.view.StartZoomAtPoint(x, y)
        self.core.move_camera(self.core.view.ZoomAtPoint, x, y, x + step, y + step)

    def keyPressEvent(self, event) -> None:  # noqa: N802
        if self.core is not None and self.type_key(event.key(), event.text()):
            return
        if event.key() == Qt.Key.Key_F and self.core:
            self.fit()
        elif event.key() == Qt.Key.Key_Escape and self.core and self.core.reftool.kind:
            self.referenceCancelled.emit()
        elif event.key() in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace) and self.selected_annotation:
            self.annotationDeleteRequested.emit(self.selected_annotation)
        elif event.key() == Qt.Key.Key_Escape and self._part is not None and self._part[0] and self._dragging:
            self._part = ("", [])  # the rest of the drag moves nothing, and the release is not a click
            self.componentDragCancelled.emit()
        elif event.key() == Qt.Key.Key_Escape and self.core and self.core.dimension_mode:
            self.core.snapper.clear()
            self.core.redraw()
            self.dimensionCancelled.emit()
        elif event.key() == Qt.Key.Key_Escape:
            self.clear_selection()
        else:
            super().keyPressEvent(event)

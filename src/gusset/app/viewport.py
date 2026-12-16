"""The viewport: the Qt widget that hosts the OCCT view (``viewer.ViewerCore``).

Mouse: left-drag orbits, middle- or right-drag pans, the wheel zooms at the
cursor, a left click selects and Ctrl+click adds or removes. The view cube in
the top-right corner snaps to standard views. Selection filters choose which
of bodies, faces and edges are pickable.

This module imports no OCCT: OCCT's bindings (OCP, about 380 MB of native libraries, half a second or more to load)
load when the view starts, a turn after the window is on screen (``_start_core``), so the window, and the app's icon
in the desktop's dock or taskbar, show without waiting for them. ``tests/ui/test_startup_ui.py`` keeps it so.
"""

from __future__ import annotations

import math
import sys
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

from PySide6.QtCore import QCoreApplication, QEasingCurve, QEvent, QPoint, QSize, Qt, QTimer, QVariantAnimation, Signal
from PySide6.QtGui import QMouseEvent, QWheelEvent
from PySide6.QtWidgets import QWidget

from . import motion
from .turns import next_turn

if TYPE_CHECKING:
    from .scene import SceneItem
    from .viewer import ViewerCore

VIEW_NAMES = ("iso", "front", "back", "top", "bottom", "right", "left")  # viewer.VIEWS' keys
CLICK_SLOP = 4
MARKS = ("datum", "reference", "dimension", "constraint", "joint")  # what the viewer selects besides bodies


def occt_loaded() -> bool:
    """Whether OCCT's bindings are loaded (the view's module, ``viewer``, imports them)."""
    return f"{__package__}.viewer" in sys.modules


def _core_class() -> type[ViewerCore]:
    from .viewer import ViewerCore  # OCCT's bindings load here, the first time

    return ViewerCore


def sketch_view(kind: str | None, plane) -> Any:
    """The view a tool takes of its locked plane (a primary plane's name, or a sketch plane, ``references.basis``):
    Point and Line see it square-on, to draw on it; Axis sees it in the iso view, so an axis square to the plane shows
    as a line, not a dot (requested by Faraz on 2026-12-08). Any other plane (a part's face, a datum, a reference
    plane) is seen from its own side, as ``("eye", eye, up)``: square-on against its normal with its ``v`` up; for
    Axis tilted 45° from its normal toward the iso view, world Z up, so a face that looks away from the iso view is
    still seen from the front."""
    if isinstance(plane, dict):
        key = plane.get("key")
        if key in VIEW_NAMES and key in ("top", "front", "right"):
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


# ms a paint event's frame waits, so the paint events that come together draw one frame between them
REDRAW_AFTER = 10
# ms at most a resize's frame waits for the window system's expose of the resized window (10 ms later on X11, at times
# over 100 ms while the app is busy): the resize, Qt's paint event and the expose draw one frame between them, not three
EXPOSE_WAIT = 150
# ms after a resize's frame that a paint event at the same size draws nothing: on Windows a shrunk window's paint event
# comes again some 30 ms after its frame (the frame is still on screen: DWM keeps it). A later one (an expose) draws.
PAINT_SETTLE = 120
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
        self._settled: tuple[QSize, float] | None = None  # a resize's frame: its size and when (PAINT_SETTLE)
        self._pending: dict[str, Any] | None = None  # the scene to show once the view exists (set_scene's arguments)
        self._marking = False  # a pen line is being drawn (Mark up)
        self._press: QPoint | None = None
        self._button = Qt.MouseButton.NoButton
        self._dragging = False
        self._moving: tuple[str, str] | None = None  # a dimension being dragged: ("draft" or "dimension", its name)
        self._part: tuple[str, list[float]] | None = None  # a Ctrl-press on a component: it and the point grabbed
        self.part_drag = True  # whether a Ctrl-drag moves a component (the window turns it off while it cannot)
        self._glide: QVariantAnimation | None = None
        self.took_camera = 0  # how often the user pressed in the view or scrolled it (app/incoming.py reads it)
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
        self.core = _core_class()(int(self.winId()), self.devicePixelRatioF(),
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
        """One step of starting the view per turn: OCCT's bindings, the shared OpenGL driver, the view, its first frame."""
        self._start_queued = False
        if self.core is not None or not self.isVisible():
            return
        if not occt_loaded():  # OCCT's bindings first, in a turn of their own: half a second or more
            _core_class()
            self._queue_start()
            return
        core = _core_class()
        if core._driver is None:
            core.make_driver()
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
            settled, self._settled = self._settled, None
            if (settled is not None and settled[0] == self.size()
                    and time.monotonic() - settled[1] < PAINT_SETTLE / 1000):
                return  # the resize's frame is on screen at this size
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
            if resized:
                self._settled = (self.size(), time.monotonic())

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

    def fly_to(self, camera, step=None) -> None:
        """Glide to ``camera`` (app/flyin.py's ``plan``); ``step(t)`` (0..1, eased) runs at each frame before it is
        drawn (a fly-in's see-through fading in), and at 1 at the end."""
        core = self.ensure_core()
        if self.markup_held():
            return  # the marks mark this view
        self.stop_glide()
        start = core.camera()
        core.view.Camera().Copy(camera)
        self._glide_from(start, step)

    def _glide_from(self, start, step=None) -> None:
        """Glide from ``start`` to where the camera is now (set but not drawn yet); ``step``: as ``fly_to``'s."""
        core = self.core
        end = core.camera()
        if not motion.enabled() or not self.isVisible():
            if step is not None:
                step(1.0)
            core.show_camera(start, end, 1.0)
            return
        core.view.Camera().Copy(start)
        anim = QVariantAnimation(self)
        anim.setStartValue(0.0)
        anim.setEndValue(1.0)
        anim.setDuration(motion.CAMERA_MS)
        anim.setEasingCurve(QEasingCurve.Type.InOutCubic)

        def frame(v) -> None:
            if self.core is None:
                return
            if step is not None:
                step(float(v))
            self.core.show_camera(start, end, float(v))

        anim.valueChanged.connect(frame)

        def done() -> None:
            if self.core is not None:
                if step is not None:
                    step(1.0)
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
        self.took_camera += 1  # a guided assembly's camera moves stop for the part it shows (app/incoming.py)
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

    def leaveEvent(self, event) -> None:  # noqa: N802
        if self.core is not None and not self.core.closed and self.core.diff_callouts.hovered:
            self.core.diff_callouts.hovered = None
            self.core.redraw()
        super().leaveEvent(event)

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

    def cancel_component_drag(self) -> bool:
        """Esc during a Ctrl-drag: the component goes back and nothing is written. Whether a drag was cancelled."""
        if self._part is None or not self._part[0] or not self._dragging:
            return False
        self._part = ("", [])  # the rest of the drag moves nothing, and the release is not a click
        self.componentDragCancelled.emit()
        return True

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
        self.took_camera += 1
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
        elif event.key() == Qt.Key.Key_Escape and self.cancel_component_drag():
            pass
        elif event.key() == Qt.Key.Key_Escape and self.core and self.core.dimension_mode:
            self.core.snapper.clear()
            self.core.redraw()
            self.dimensionCancelled.emit()
        elif event.key() == Qt.Key.Key_Escape:
            self.clear_selection()
        else:
            super().keyPressEvent(event)

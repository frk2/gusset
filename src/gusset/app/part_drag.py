"""Ctrl-drag a component through its degrees of freedom (decided with Faraz on 2026-12-08, Scratchpad mockup
"Component DOF and Ctrl-drag": Q2 A, Q3 B).

A Ctrl-press on a component grabs the point under the cursor; as the mouse moves, the cursor pulls that point and the
component follows at once, only as its freedom allows (the kernel's solver, ``assembly/drag.py``): every driving
dimension and constraint that held keeps holding. The viewport shows where it started (a ghost) and the pull (a band
from the grabbed point to the cursor); the status bar says its DOF and how far it moved. Release writes where it is
into assembly.py as one undoable step, without the agent (``AssemblyToolsMixin.drag_end``); Esc puts it back.

The kernel calls run one at a time on the thread pool, in order: start, then the moves (only the latest cursor while
one runs), then the end. A build that lands meanwhile (the open's interference check, an earlier release's solve)
does not put the dragged parts back: the window calls ``reapply``.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from PySide6.QtCore import QObject, QRunnable, QThreadPool, Signal

HINT = "release keeps it there, Esc puts it back"


class _Job(QRunnable):
    def __init__(self, fn: Callable[[], None]):
        super().__init__()
        self.fn = fn

    def run(self) -> None:
        self.fn()


class PartDrag(QObject):
    """The window's Ctrl-drag: what the viewport's drag signals do."""

    _finished = Signal(str, object, object)  # the op, its result, its error (a message) or None
    changed = Signal()  # a drag started or ended (tests)

    def __init__(self, window: Any):
        super().__init__(window)
        self.w = window
        self.state = "idle"  # starting, active, ending
        self.instance: str | None = None
        self.free: int | None = None
        self.start_place = None  # the component's placement where the drag started (its ghost)
        self.point: list[float] | None = None  # the grabbed point, where it is now (world)
        self.ray: tuple[list[float], list[float]] | None = None  # the cursor's line of sight now
        self.moved: dict[str, float] = {"mm": 0.0, "deg": 0.0}
        self.keep = True
        self.busy = False
        self.pending: tuple[list[float], list[float]] | None = None  # a move waiting for the one in the kernel
        self.last: dict[str, Any] | None = None  # the end's result (tests)
        self.shown: dict[str, Any] = {}  # where the drag has put the parts it moved (placement lists)
        self._finished.connect(self._done)

    # ----------------------------------------------------------------- the viewport's signals
    def start(self, instance: str, grab: list[float]) -> None:
        from ..assembly import pose

        w = self.w
        service = w.controller.service
        core = w.viewer.core
        why = self._blocked()
        if why or service is None or core is None or self.state != "idle":
            if why:
                w.statusBar().showMessage(why, 6000)
            return
        if w.preview:  # a joint slider's pose: the drag starts from the solved one
            w.preview.clear()
            w.viewer.set_placements(pose.repose(w.assembly, {}))
        item = core.items.get(instance)
        self.instance, self.state, self.free, self.keep = instance, "starting", None, True
        self.start_place = item.trsf() if item is not None else None
        self.point, self.ray, self.pending, self.shown = list(grab), None, None, {}
        self.moved = {"mm": 0.0, "deg": 0.0}
        w.statusBar().showMessage(f"Dragging {instance}…")
        self._run("start", service.drag_start, instance, list(grab))
        self.changed.emit()

    def move(self, origin: list[float], direction: list[float]) -> None:
        if self.state not in ("starting", "active"):
            return
        self.ray = (list(origin), list(direction))
        self._draw()
        if self.state == "active" and not self.busy:
            self._run("move", self.w.controller.service.drag_move, *self.ray)
        else:
            self.pending = self.ray

    def drop(self) -> None:
        self._finish(True)

    def cancel(self) -> None:
        self._finish(False)
        self._restore()

    # ----------------------------------------------------------------- the kernel's answers
    def _finish(self, keep: bool) -> None:
        if self.state not in ("starting", "active"):
            return
        self.keep = keep
        self.state = "ending"
        self.pending = None
        if not self.busy:
            self._end()

    def _end(self) -> None:
        service = self.w.controller.service
        keep = self.keep and bool(self.moved["mm"] > 1e-6 or self.moved["deg"] > 1e-6)
        if keep:
            self.w.controller.busyChanged.emit(True, f"Moving {self.instance}…")
        self._run("end", service.drag_end, keep)

    def _run(self, op: str, fn: Callable[..., Any], *args: Any) -> None:
        self.busy = True

        def job() -> None:
            try:
                result, error = fn(*args), None
            except Exception as exc:  # noqa: BLE001 - every failure is said in the status bar
                result, error = None, str(exc) or type(exc).__name__
            if not self.w.controller.closed:
                self._finished.emit(op, result, error)

        QThreadPool.globalInstance().start(_Job(job))

    def _done(self, op: str, result: Any, error: str | None) -> None:
        self.busy = False
        w = self.w
        if op == "start":
            if error:
                w.statusBar().showMessage(f"Ctrl-drag: {error}", 8000)  # "plate has no freedom to move: …"
                self._clear()
                return
            self.free = result.get("free")
            if self.state == "starting":
                self.state = "active"
                self._say()
        elif op == "move" and self.state in ("active", "ending"):
            if error:
                w.statusBar().showMessage(f"Dragging {self.instance}: {error}", 6000)
            else:
                self._apply(result)
        elif op == "end":
            w.controller.busyChanged.emit(False, "")
            self.last = result
            name = self.instance
            if error:
                self._restore()
                w.statusBar().showMessage(f"{name} was not moved: {error}", 10000)
            elif result and result.get("written"):
                way = result.get("moved") or {}
                turned = f", turned {way.get('deg', 0):.3g}°" if way.get("deg", 0) > 1e-3 else ""
                w.statusBar().showMessage(f"Moved {name} {way.get('mm', 0):.3g} mm{turned} (Undo, Ctrl+Z, puts it "
                                          "back)", 8000)
            else:
                self._restore()
                w.statusBar().showMessage(f"{name} is back where it was", 4000)
            self._clear()
            return
        if self.state == "ending":
            self._end()
        elif self.pending is not None and self.state == "active":
            ray, self.pending = self.pending, None
            self._run("move", w.controller.service.drag_move, *ray)

    def _apply(self, result: dict[str, Any]) -> None:
        from ..assembly import pose

        self.shown = dict(result.get("placements") or {})
        self.w.viewer.set_placements({n: pose.from_list(v) for n, v in self.shown.items()})
        self.point = result.get("point") or self.point
        self.moved = result.get("moved") or self.moved
        self._draw()
        self._say()

    def reapply(self) -> None:
        """A build that lands during a drag (the open's interference check, an earlier release's solve) has put
        every part where that solve has it: the parts the drag moved go back where the drag has them."""
        from ..assembly import pose

        if self.state in ("starting", "active") and self.shown:
            self.w.viewer.set_placements({n: pose.from_list(v) for n, v in self.shown.items()})
            self._draw()

    def _say(self) -> None:
        dof = f" · {self.free} DOF" if self.free is not None else ""
        turned = f", turned {self.moved['deg']:.3g}°" if self.moved["deg"] > 1e-3 else ""
        self.w.statusBar().showMessage(f"Dragging {self.instance}{dof} · moved {self.moved['mm']:.3g} mm{turned} — "
                                       f"{HINT}")

    def _draw(self) -> None:
        core = self.w.viewer.core
        if core is None or self.instance is None:
            return
        cursor = None
        if self.ray is not None and self.point is not None:  # the point of the line of sight nearest the grab
            o, d = self.ray
            n = sum(v * v for v in d) ** 0.5 or 1.0
            d = [v / n for v in d]
            t = sum((self.point[i] - o[i]) * d[i] for i in range(3))
            cursor = [o[i] + t * d[i] for i in range(3)]
        core.set_drag(self.instance, self.start_place, self.point, cursor)
        core.redraw()

    def _restore(self) -> None:
        from ..assembly import pose

        w = self.w
        if w.assembly and w.assembly.get("ok"):
            w.viewer.set_placements(pose.repose(w.assembly, w.preview))

    def _clear(self) -> None:
        core = self.w.viewer.core
        if core is not None:
            core.set_drag(None)
            core.redraw()
        self.state, self.instance, self.pending, self.ray, self.shown = "idle", None, None, None, {}
        self.changed.emit()

    def _blocked(self) -> str | None:
        """Why a drag cannot start now, or None."""
        w = self.w
        if not w.assembly or not w.assembly.get("ok"):
            return "Ctrl-drag moves a component of the assembly: the assembly is not solved"
        if w.animator.running:
            return "Stop the joint's animation to drag a component"
        return None

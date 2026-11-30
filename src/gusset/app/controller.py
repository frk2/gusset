"""App controller: owns the kernel, the project service and the agent's control server."""

from __future__ import annotations

import base64
import tempfile
import threading
from collections.abc import Callable
from concurrent.futures import Future
from pathlib import Path
from typing import Any

from PySide6.QtCore import QObject, QRunnable, QThreadPool, Signal, Slot

from ..agent.control import ControlServer
from ..kernel.client import KernelClient
from ..service import ProjectService, ServiceError
from .scene import items_from_results

AGENT_TOOLS = ("list_project", "read_part", "new_part", "edit_part", "regen", "dfm", "export", "materials",
               "define_material", "list_assembly", "joint_frames", "add_component", "add_joint", "edit_joint",
               "set_joint_value", "remove", "fasten", "check_assembly", "export_bom", "bridge_context",
               "propose_bridge", "apply_bridge", "undo", "redo", "history", "catalog_search", "place", "import_step",
               "import_part_step",
               "component_frames", "my_library", "vendor_lookup", "vendor_fetch_cad", "makers", "compare_makers",
               "set_maker", "maker_stock", "maker_quote", "new_mock", "lock_mock", "mocks")
ALIASES = {"history": "history_summary"}


class _Job(QRunnable):
    def __init__(self, fn: Callable[[], None]):
        super().__init__()
        self.fn = fn

    def run(self) -> None:
        self.fn()


class _MainThreadInvoker(QObject):
    call = Signal(object)

    def __init__(self) -> None:
        super().__init__()
        self.call.connect(self._run)

    @Slot(object)
    def _run(self, job) -> None:
        fn, future = job
        try:
            future.set_result(fn())
        except Exception as exc:
            future.set_exception(exc)


class AppController(QObject):
    projectOpened = Signal(object)  # ProjectService
    resultsReady = Signal(object)  # {"items": [...], "scene": [SceneItem], "changed": [...]}
    bridgeProposed = Signal(object)  # the proposal (variants with their ghosts)
    bridgeApplied = Signal(object)  # the apply report
    bridgeState = Signal(object)  # {proposal id: applied letter or None} after undo or redo
    busyChanged = Signal(bool, str)
    errorRaised = Signal(str)
    selectionChanged = Signal(list)
    toolCalled = Signal(str)
    jobDone = Signal(object, object)  # callback, result: run on the main thread

    def __init__(self, parent: QObject | None = None):
        super().__init__(parent)
        self.kernel = KernelClient()
        self.service: ProjectService | None = None
        self.selection: list[dict[str, Any]] = []
        self.viewer = None  # OCCViewerWidget, set by the window
        # opens the in-app vendor browser (set by the window): vendor_browse(vendor, query, part_number)
        self.vendor_browser: Callable[..., dict[str, Any]] | None = None
        # asks the user whether this project may send geometry to a maker's API (set by the window):
        # consent_prompt(maker_name, part) -> bool. The agent's maker_quote waits for the answer.
        self.consent_prompt: Callable[[str, str | None], bool] | None = None
        self._invoker = _MainThreadInvoker()
        self._main_thread = threading.current_thread()
        self.control = ControlServer(self.call_tool).start()
        self.jobDone.connect(lambda fn, result: fn(result))

    # --------------------------------------------------------------- project
    def open_project(self, root: str | Path) -> None:
        service = ProjectService(root, self.kernel)
        service.listeners.append(self._on_results)
        service.bridge_listeners.append(self._on_bridge)
        service.selection_provider = lambda: list(self.selection)
        self.service = service
        self.set_selection([])
        self.projectOpened.emit(service)
        self.regen_async()

    def regen_async(self, parts: list[str] | None = None) -> None:
        service = self.service
        if service is None:
            return
        self.busyChanged.emit(True, "Building…")

        def job() -> None:
            try:
                service.regen(parts)
            except ServiceError as exc:
                self.errorRaised.emit(str(exc))
            finally:
                self.busyChanged.emit(False, "")

        QThreadPool.globalInstance().start(_Job(job))

    def _on_results(self, event: dict[str, Any]) -> None:
        # Runs on whichever thread rebuilt; BREP reading is thread-safe.
        try:
            event = dict(event, scene=items_from_results(event["items"], event.get("assembly")))
        except Exception as exc:
            self.errorRaised.emit(f"could not load shapes: {exc}")
            return
        self.resultsReady.emit(event)

    def _on_bridge(self, kind: str, payload: dict[str, Any]) -> None:
        {"proposed": self.bridgeProposed, "applied": self.bridgeApplied, "state": self.bridgeState}[kind].emit(payload)

    def run_async(self, fn: Callable[..., Any], *args: Any, busy: str = "Solving…",
                  on_done: Callable[[Any], None] | None = None, **kwargs: Any) -> None:
        """Run a service call on the thread pool; errors go to ``errorRaised``; ``on_done`` gets
        the result on the main thread."""
        self.busyChanged.emit(True, busy)

        def job() -> None:
            try:
                result = fn(*args, **kwargs)
                if on_done is not None:
                    self.jobDone.emit(on_done, result)
            except Exception as exc:  # report every failure in the UI
                self.errorRaised.emit(str(exc) or type(exc).__name__)
            finally:
                self.busyChanged.emit(False, "")

        QThreadPool.globalInstance().start(_Job(job))

    # ------------------------------------------------------------- selection
    def set_selection(self, refs: list[dict[str, Any]]) -> None:
        self.selection = list(refs)
        self.selectionChanged.emit(self.selection)

    def remove_from_selection(self, ref_id: str) -> None:
        self.set_selection([r for r in self.selection if r.get("id") != ref_id])

    # ----------------------------------------------------------- agent tools
    def run_on_main(self, fn: Callable[[], Any], timeout: float = 120.0) -> Any:
        if threading.current_thread() is self._main_thread:
            return fn()
        future: Future = Future()
        self._invoker.call.emit((fn, future))
        return future.result(timeout=timeout)

    def call_tool(self, tool: str, args: dict[str, Any]) -> Any:
        """Entry point for the MCP server's calls (runs on the control server's thread)."""
        self.toolCalled.emit(tool)
        service = self.service
        if service is None:
            raise ServiceError("no project is open in Gusset")
        if tool == "get_selection":
            return {"selection": self.run_on_main(lambda: list(self.selection))}
        if tool == "render_view":
            return self.run_on_main(lambda: self.render_view(**args))
        if tool == "vendor_browse":
            clean = {k: v for k, v in args.items() if v is not None}
            if self.vendor_browser is None:
                return service.vendor_browse(**clean)
            return self.run_on_main(lambda: self.vendor_browser(**clean))
        if tool in AGENT_TOOLS:
            clean = {k: v for k, v in args.items() if v is not None or tool == "regen"}
            fn = getattr(service, ALIASES.get(tool, tool))
            if tool == "maker_quote":
                return self._with_consent(service, lambda: fn(**clean))
            return fn(**clean)
        raise ServiceError(f"unknown tool {tool!r}")

    def _with_consent(self, service: ProjectService, fn: Callable[[], Any]) -> Any:
        """Run a live maker call; the first time a project would send geometry to a maker, ask the user (on the
        main thread) and record their answer. The agent never answers for them."""
        from ..makers.live import ConsentNeeded

        try:
            return fn()
        except ConsentNeeded as exc:
            if self.consent_prompt is None:
                raise
            maker_id, name, part = exc.maker_id, exc.maker_name, exc.part
            prompt = self.consent_prompt
            allowed = bool(self.run_on_main(lambda: prompt(name, part), timeout=3600.0))
            service.set_live_consent(maker_id, allowed)
            if not allowed:
                raise ServiceError(f"the user did not allow sending geometry to {name} for this project; "
                                   "use the built-in DFM (dfm, compare_makers) instead") from exc
            return fn()

    def render_view(self, view: str = "current", width: int = 800, height: int = 600,
                    joints: dict[str, Any] | None = None, ghost: str | None = None) -> dict[str, Any]:
        """Render the viewport as it is posed (joint values in assembly.py plus any slider
        preview); ``joints`` poses some joints at other values for this render only; ``ghost``
        shows a bridge variant's ghost for this render."""
        if self.viewer is None or self.viewer.core is None:
            raise ServiceError("the viewport is not ready")
        core = self.viewer.core
        if ghost:
            spec = self.service.ghost(ghost) if self.service else None
            shown = core.ghost_spec
            core.set_ghost(spec)
            try:
                return self.render_view(view, width, height, joints)
            finally:
                core.set_ghost(shown)
        from OCP.Graphic3d import Graphic3d_Camera

        saved = Graphic3d_Camera()
        saved.Copy(core.view.Camera())
        restore = None
        if joints:
            restore = self.pose_for_render(joints)
        try:
            if view != "current":
                core.set_view(view)
            with tempfile.TemporaryDirectory() as tmp:
                path = core.render_png(Path(tmp) / "view.png", int(width), int(height))
                data = path.read_bytes()
        finally:
            if restore is not None:
                core.set_placements(restore, redraw=False)
            core.view.Camera().Copy(saved)
            core.view.Redraw()
        return {"png_base64": base64.b64encode(data).decode(), "view": view, "joints": joints or {}}

    def pose_for_render(self, joints: dict[str, Any]) -> dict[str, Any]:
        """Pose the viewport at some joint values; returns the placements to restore."""
        from ..assembly import pose

        asm = self.service.assembly if self.service else None
        if not asm or not asm.get("ok"):
            raise ServiceError("render_view(joints=...) needs an assembly")
        core = self.viewer.core
        by_name = {j["name"]: j for j in asm["joints"]}
        overrides = dict(getattr(self, "preview_overrides", {}) or {})
        for name, value in joints.items():
            if name not in by_name:
                raise ServiceError(f"no joint named {name!r}")
            overrides[name] = pose.values_for(by_name[name], value)
        saved = {n: i.trsf() for n, i in core.items.items() if i.placement is not None}
        core.set_placements(pose.repose(asm, overrides), redraw=False)
        return saved

    def shutdown(self) -> None:
        self.control.close()
        self.kernel.close()

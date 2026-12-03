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
from ..taskdiff import TASK_ID
from ..tasks import PROJECT_TOOLS, TaskError, TaskManager, is_mutating
from .scene import items_from_results

AGENT_TOOLS = ("list_project", "read_part", "new_part", "edit_part", "regen", "dfm", "export", "materials",
               "define_material", "list_assembly", "joint_frames", "add_component", "add_joint", "edit_joint",
               "set_joint_value", "remove", "fasten", "check_assembly", "export_bom", "bridge_context",
               "propose_bridge", "apply_bridge", "undo", "redo", "history", "catalog_search", "place", "import_step",
               "import_part_step", "inspect_step_parts", "import_step_parts",
               "component_frames", "my_library", "vendor_lookup", "vendor_fetch_cad", "makers", "compare_makers",
               "set_maker", "maker_stock", "maker_quote", "add_maker", "maker_page", "new_mock", "lock_mock", "mocks",
               "versions", "part_diff", "catalogs", "catalog_save", "catalog_remove")
ALIASES = {"history": "history_summary", "versions": "version_timeline"}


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
    taskEvent = Signal(str, object)  # kind (opened, proposed, applied, rejected, changed, discarded), task
    previewChanged = Signal(bool)  # the viewport shows the open task's staged project (True) or the project

    def __init__(self, parent: QObject | None = None):
        super().__init__(parent)
        self.kernel = KernelClient()
        self.project_service: ProjectService | None = None
        self.tasks: TaskManager | None = None
        self.previewing = False  # the viewport and the UI's edits are on the open task's sandbox
        self.auto_apply = False
        self._last_event: dict[str, dict[str, Any]] = {}  # "project" / "task" -> the last results event
        self.report_renderer = None  # task_report.ReportRenderer, made on first use
        self.selection: list[dict[str, Any]] = []
        self.viewer = None  # OCCViewerWidget, set by the window
        # opens the in-app vendor browser (set by the window): vendor_browse(vendor, query, part_number)
        self.vendor_browser: Callable[..., dict[str, Any]] | None = None
        # asks the user whether this project may send geometry to a maker's API (set by the window):
        # consent_prompt(maker_name, part) -> bool. The agent's maker_quote waits for the answer.
        self.consent_prompt: Callable[[str, str | None], bool] | None = None
        # Only the app can collect a repair choice. This callback is never an MCP argument.
        self.import_repair_prompt: Callable[[dict[str, Any], dict[str, bytes | None]], bool] | None = None
        self.closed = False  # shut down: late background jobs stop reporting (the window may be gone)
        self._invoker = _MainThreadInvoker()
        self._main_thread = threading.current_thread()
        self.control = ControlServer(self.call_tool).start()
        self.jobDone.connect(lambda fn, result: fn(result))

    # --------------------------------------------------------------- project
    @property
    def service(self) -> ProjectService | None:
        """The service the UI acts on: the open task's sandbox while previewing it, else the project."""
        if self.previewing and self.tasks is not None and self.tasks.open_id and self.tasks._sandbox is not None:
            return self.tasks._sandbox
        return self.project_service

    @service.setter
    def service(self, value: ProjectService | None) -> None:
        self.project_service = value

    def open_project(self, root: str | Path) -> None:
        service = ProjectService(root, self.kernel)
        service.listeners.append(lambda ev: self._on_results(ev, "project"))
        service.bridge_listeners.append(self._on_bridge)
        service.selection_provider = lambda: list(self.selection)
        self.project_service = service
        self.previewing = False
        self._last_event.clear()
        tasks = TaskManager(service, auto_apply=self.auto_apply)
        tasks.listeners.append(self._on_task)
        tasks.sandbox_listeners.append(self._wire_sandbox)
        tasks.renderer = lambda jobs: self.run_on_main(lambda: self._render_report(jobs), timeout=600.0)
        self.tasks = tasks
        self.set_selection([])
        self.projectOpened.emit(service)
        self.regen_async()

    def _wire_sandbox(self, sandbox: ProjectService) -> None:
        sandbox.listeners.append(lambda ev: self._on_results(ev, "task"))
        sandbox.bridge_listeners.append(self._on_bridge)
        sandbox.selection_provider = lambda: list(self.selection)

    def set_auto_apply(self, on: bool) -> None:
        self.auto_apply = bool(on)
        if self.tasks is not None:
            self.tasks.auto_apply = self.auto_apply

    # ------------------------------------------------------------------ tasks
    def _on_task(self, kind: str, task: dict[str, Any]) -> None:
        if self.closed:
            return
        try:
            if kind == "opened":
                self.set_preview(True)
            elif kind in ("applied", "rejected", "discarded"):
                self.set_preview(False)
            self.taskEvent.emit(kind, task)
        except RuntimeError:  # the window closed while a task's job ran: nobody to tell
            pass

    def set_preview(self, on: bool) -> None:
        """Show the open task's staged project (and act on it from the UI) or the project. The sandbox
        of a task left open by an earlier session is built on first preview."""
        on = bool(on and self.tasks is not None and self.tasks.open_id)
        if on and self.tasks._sandbox is None:
            tasks = self.tasks

            def ready(_sb) -> None:
                self.set_preview(True)

            self.run_async(tasks.sandbox, busy="Building the task's staged project…", on_done=ready)
            return
        changed = on != self.previewing
        self.previewing = on
        if changed:
            self.previewChanged.emit(on)
            event = self._last_event.get("task" if on else "project")
            if event is not None:
                self.resultsReady.emit(event)

    def begin_turn(self, request: str) -> None:
        if self.tasks is not None:
            self.tasks.request = request
            self.tasks.turn_active = True

    def end_turn(self) -> None:
        """The agent's turn ended: Gusset proposes what it staged and did not propose (on the pool)."""
        tasks = self.tasks
        if tasks is None:
            return
        if tasks.open_id is None:
            tasks.turn_active = False
            return
        self.run_async(tasks.end_turn, busy="Preparing the task's report…")

    def _render_report(self, jobs: list[dict[str, Any]]) -> dict[str, dict[str, bytes | None]]:
        if self.report_renderer is None:
            from .task_report import ReportRenderer

            self.report_renderer = ReportRenderer()
        return self.report_renderer.render(jobs)

    def _task_tool(self, tool: str, args: dict[str, Any]) -> Any:
        tasks = self.tasks
        if tasks is None:
            raise ServiceError("no project is open in Gusset")
        try:
            if tool == "propose_task":
                return tasks.propose(args.get("title"), args.get("summary") or "", args.get("changes"))
            if tool == "get_task":
                return tasks.public(tasks.get(args.get("task")))
            if tool == "view_markup":
                import base64

                return {"png_base64": base64.b64encode(tasks.markup_image(args.get("task"))).decode()}
        except TaskError as exc:
            raise ServiceError(str(exc)) from exc
        raise ServiceError(f"unknown tool {tool!r}")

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

    def _on_results(self, event: dict[str, Any], source: str = "project") -> None:
        # Runs on whichever thread rebuilt; BREP reading is thread-safe. A task's sandbox and the project
        # both rebuild; the viewport shows the one being previewed.
        try:
            event = dict(event, scene=items_from_results(event["items"], event.get("assembly")), source=source)
        except Exception as exc:
            self.errorRaised.emit(f"could not load shapes: {exc}")
            return
        self._last_event[source] = event
        if (source == "task") == self.previewing:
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
                    self._report(self.jobDone, on_done, result)
            except Exception as exc:  # report every failure in the UI
                self._report(self.errorRaised, str(exc) or type(exc).__name__)
            finally:
                self._report(self.busyChanged, False, "")

        QThreadPool.globalInstance().start(_Job(job))

    # ------------------------------------------------------------- selection
    def set_selection(self, refs: list[dict[str, Any]]) -> None:
        self.selection = list(refs)
        self.selectionChanged.emit(self.selection)

    def remove_from_selection(self, ref_id: str) -> None:
        self.set_selection([r for r in self.selection if r.get("id") != ref_id])

    # ----------------------------------------------------------- agent tools
    def _report(self, signal, *args: Any) -> None:
        """Emit a background job's result, unless the app closed while it ran (its signals are gone)."""
        if self.closed:
            return
        try:
            signal.emit(*args)
        except RuntimeError:  # deleted with the window between the check and the emit
            pass

    def run_on_main(self, fn: Callable[[], Any], timeout: float = 120.0) -> Any:
        if threading.current_thread() is self._main_thread:
            return fn()
        if self.closed:
            raise ServiceError("Gusset is closing")
        future: Future = Future()
        self._invoker.call.emit((fn, future))
        return future.result(timeout=timeout)

    def call_tool(self, tool: str, args: dict[str, Any]) -> Any:
        """Entry point for the MCP server's calls (runs on the control server's thread)."""
        self.toolCalled.emit(tool)
        service = self.project_service
        if service is None:
            raise ServiceError("no project is open in Gusset")
        if tool in ("propose_task", "get_task", "view_markup"):
            return self._task_tool(tool, args)
        tasks = self.tasks
        if tool == "part_diff" and tasks is not None and tasks.open_id and args.get("from_version") is None \
                and args.get("to_version") is None:
            return tasks.staged_diff(args["part"])  # in a task: what it changed so far
        if tool == "part_diff":
            service = self.project_service  # versions are the project's
        elif tasks is not None and tool not in PROJECT_TOOLS:
            # a change opens a task (or continues the open one); reads see the open task's staged project
            service = tasks.ensure_open() if is_mutating(tool, args) else tasks.current()
        if tool == "get_selection":
            return {"selection": self.run_on_main(lambda: list(self.selection))}
        if tool == "render_view" and isinstance(args.get("diff"), str) and TASK_ID.match(args["diff"]):
            if tasks is None:
                raise ServiceError("render_view(diff=\"T-n\") needs a task")
            try:
                spec = tasks.task_diff_spec(args["diff"])
            except TaskError as exc:
                raise ServiceError(str(exc)) from exc
            return self.run_on_main(lambda: self.render_task_diff(spec, args.get("view") or "iso",
                                                                  args.get("width", 800), args.get("height", 600)))
        if tool == "render_view" and args.get("diff"):
            spec = self.diff_spec_for(args["diff"])
            return self.run_on_main(lambda: self.render_diff(spec, args.get("view") or "iso", args.get("width", 800),
                                                             args.get("height", 600)))
        if tool == "render_view":
            args = {k: v for k, v in args.items() if k != "diff"}
            return self.run_on_main(lambda: self.render_view(**args))
        if tool == "vendor_browse":
            clean = {k: v for k, v in args.items() if v is not None}
            if self.vendor_browser is None:
                return service.vendor_browse(**clean)
            return self.run_on_main(lambda: self.vendor_browser(**clean))
        if tool in AGENT_TOOLS:
            clean = {k: v for k, v in args.items() if not k.startswith("_") and (v is not None or tool == "regen")}
            fn = getattr(service, ALIASES.get(tool, tool))
            if tool == "maker_quote":
                return self._with_consent(service, lambda: fn(**clean))
            if tool in ("import_step_parts", "import_part_step") and self.import_repair_prompt is not None:
                return fn(**clean, _repair_prompt=self._choose_import_repair)
            return fn(**clean)
        raise ServiceError(f"unknown tool {tool!r}")

    def _choose_import_repair(self, candidate: dict[str, Any]) -> bool:
        def choose() -> bool:
            if self.closed or self.import_repair_prompt is None:
                return False
            name = candidate["name"]
            try:
                images = self._render_report([candidate["render"]]).get(name, {})
            except Exception as exc:  # do not offer a geometry change the user cannot see
                self.errorRaised.emit(f"Could not show the repair preview for {name}: {exc}")
                return False
            if not images.get("before") or not images.get("after"):
                self.errorRaised.emit(f"Could not show the repair preview for {name}.")
                return False
            return self.import_repair_prompt(candidate, images)

        return self.run_on_main(choose, timeout=3600.0)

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
            if self.project_service is not None and service is not self.project_service:
                self.project_service.set_live_consent(maker_id, allowed)  # the user's answer is the project's
            if not allowed:
                raise ServiceError(f"the user did not allow sending geometry to {name} for this project; "
                                   "use the built-in DFM (dfm, compare_makers) instead") from exc
            return fn()

    def render_view(self, view: str = "current", width: int = 800, height: int = 600,
                    joints: dict[str, Any] | None = None, ghost: str | None = None) -> dict[str, Any]:
        """Render the viewport as it is posed (joint values in assembly.py plus any slider
        preview); ``joints`` poses some joints at other values for this render only; ``ghost``
        shows a bridge variant's ghost for this render. Offscreen: the user's viewport shows nothing of it
        (no named view, pose or ghost drawn on screen), and its camera and scene come back as they were."""
        if self.viewer is None or self.viewer.core is None:
            raise ServiceError("the viewport is not ready")
        core = self.viewer.core
        from OCP.Graphic3d import Graphic3d_Camera

        ghost_spec = (self.service.ghost(ghost) if self.service else None) if ghost else None
        saved = Graphic3d_Camera()
        saved.Copy(core.view.Camera())
        shown_ghost = core.ghost_spec
        restore = None
        try:
            with core.held():
                try:
                    if ghost:
                        core.set_ghost(ghost_spec, redraw=False)
                    if joints:
                        restore = self.pose_for_render(joints)
                    if view != "current":
                        core.set_view(view, redraw=False)
                    with tempfile.TemporaryDirectory() as tmp:
                        data = core.render_png(Path(tmp) / "view.png", int(width), int(height),
                                               redraw=False).read_bytes()
                finally:
                    if restore is not None:
                        core.set_placements(restore, redraw=False)
                    if ghost:
                        core.set_ghost(shown_ghost, redraw=False)
                    core.view.Camera().Copy(saved)
        finally:
            core.redraw()  # the user's view again, as it was
        return {"png_base64": base64.b64encode(data).decode(), "view": view, "joints": joints or {}}

    def diff_spec_for(self, diff: Any) -> dict[str, Any]:
        """``render_view(diff=...)``: a part name (in a task: the project against the staged build; else its last
        change), or {"part", "from", "to"} for two of its versions."""
        from ..versions import version_spec

        want = diff if isinstance(diff, dict) else {"part": str(diff)}
        part = want.get("part")
        if not part:
            raise ServiceError("render_view(diff=...) needs a part name, or {\"part\", \"from\", \"to\"}")
        tasks = self.tasks
        if tasks is not None and tasks.open_id and want.get("from") is None and want.get("to") is None:
            return tasks.staged_view(part)
        service = self.project_service
        if service is None or service.versions is None:
            raise ServiceError("no project is open")
        raw = service.versions.diff(self.kernel, part, want.get("from"), want.get("to"))
        return version_spec(raw, (service.results.get(part) or {}).get("provenance"))

    def render_diff(self, spec: dict[str, Any], view: str, width: int, height: int) -> dict[str, Any]:
        """A part diff rendered offscreen: the part alone, added material green, removed red, numbered pins."""
        if self.report_renderer is None:
            from .task_report import ReportRenderer

            self.report_renderer = ReportRenderer()
        data = self.report_renderer.render_diff(spec, (int(width), int(height)), "iso" if view == "current" else view)
        changes = [{"n": g.get("pin"), "change": g.get("text")} for g in spec.get("groups", [])]
        return {"png_base64": base64.b64encode(data).decode(), "view": view, "diff": spec.get("part"),
                "changes": changes}

    def render_task_diff(self, spec: dict[str, Any], view: str, width: int, height: int) -> dict[str, Any]:
        """A whole task's diff rendered from the viewport's scene (the rest of the assembly dimmed); the view and
        any diff the user is looking at come back as they were."""
        if self.viewer is None or self.viewer.core is None:
            raise ServiceError("the viewport is not ready")
        from OCP.Graphic3d import Graphic3d_Camera

        core = self.viewer.core
        saved = Graphic3d_Camera()
        saved.Copy(core.view.Camera())
        shown = core.diff_spec
        try:
            with core.held():  # the screen keeps showing the user's view until the redraw below
                try:
                    core.set_diff(dict(spec, mode="overlay", context=0.85), redraw=False)
                    core.set_view("iso" if view == "current" else view, redraw=False)
                    core.fit_diff(redraw=False, margin=0.08)
                    with tempfile.TemporaryDirectory() as tmp:
                        data = core.render_png(Path(tmp) / "task.png", int(width), int(height),
                                               redraw=False).read_bytes()
                finally:
                    core.set_diff(shown, redraw=False)
                    core.view.Camera().Copy(saved)
        finally:
            core.redraw()
        changes = [{"n": g.get("pin"), "part": g.get("part"), "change": g.get("text")} for g in spec["groups"]]
        return {"png_base64": base64.b64encode(data).decode(), "view": view, "diff": spec["task"], "rev": spec["rev"],
                "changes": changes}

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
        self.closed = True
        if self.report_renderer is not None:
            self.report_renderer.close()
        self.control.close()
        self.kernel.close()

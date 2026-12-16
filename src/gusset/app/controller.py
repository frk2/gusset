"""App controller: owns the kernel, the project service and the agent's control server."""

from __future__ import annotations

import base64
import tempfile
import threading
import time
import traceback
from collections.abc import Callable
from concurrent.futures import Future
from contextlib import contextmanager, nullcontext
from contextvars import ContextVar
from pathlib import Path
from typing import Any

from PySide6.QtCore import QObject, QRunnable, QThreadPool, Signal, Slot

from ..activity import LOG
from ..agent.control import ControlServer
from ..history import stage_reason
from ..kernel.client import KernelClient
from ..scratchpad import MAIN, ScratchpadError, Scratchpads, agent_key
from ..service import ProjectService, ServiceError
from ..taskdiff import TASK_ID
from ..tasks import DISPATCH_TOOLS, PROJECT_TOOLS, TASK_TOOLS, TaskError, TaskManager, is_mutating
from .flyin import parse_way
from .incoming import USE_TOOLS, WAY_TOOLS, change_words, group_contents, join_group, named_in, needs_way, way_keys
from .scene import items_from_results, prepare_scene

AGENT_TOOLS = ("list_project", "read_part", "new_part", "edit_part", "regen", "dfm", "export", "materials",
               "define_material", "list_assembly", "joint_frames", "add_component", "add_joint", "edit_joint",
               "set_joint_value", "remove", "fasten", "check_assembly", "add_dimension", "add_constraint",
               "set_dimension", "rename_annotation", "rename_datum", "remove_datum", "add_reference",
               "add_polyline",
               "export_bom", "bridge_context",
               "propose_bridge", "apply_bridge", "undo", "redo", "history", "catalog_search", "place", "import_step",
               "import_part_step", "inspect_step_parts", "import_step_parts",
               "component_frames", "my_library", "vendor_lookup", "vendor_fetch_cad", "makers", "compare_makers",
               "set_maker", "maker_stock", "maker_quote", "maker_step", "maker_upload", "record_quote", "add_maker", "maker_page", "new_mock", "lock_mock", "mocks",
               "modify_bought",
               "versions", "part_diff", "catalogs", "catalog_save", "catalog_remove", "set_material", "repair_options",
               "try_part", "step_faces", "set_part_geometry", "component_rebuild", "fix_position",
               "skills", "skill_save", "skill_remove")
TOOL_TARGETS = ("part", "name", "component", "joint", "instance", "task", "title", "query", "path", "maker")
DISPATCHER = "dispatcher"  # the main agent's id: it answers and hands changes to task agents, never changes files
ALIASES = {"history": "history_summary", "versions": "version_timeline"}


def _instance_ways(names: list[str], directions: Any) -> dict:
    if not isinstance(directions, dict) or set(directions) != set(names):
        raise ServiceError(f"Give comes_from as a map of instance name to direction for exactly {names}")
    ways = {n: parse_way(directions[n]) for n in names}
    if not all(ways.values()):
        raise ServiceError("Every instance needs its own comes_from")
    return ways


def _took(t0: float) -> str:
    dt = time.perf_counter() - t0
    return f"{dt * 1000:.0f} ms" if dt < 1 else f"{dt:.1f} s"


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
    historyChanged = Signal()  # the project's history has a new step (Undo offers it now)
    busyChanged = Signal(bool, str)
    errorRaised = Signal(str)
    selectionChanged = Signal(list)
    toolCalled = Signal(str)
    jobDone = Signal(object, object)  # callback, result: run on the main thread
    taskEvent = Signal(str, object)  # kind (opened, proposed, applied, rejected, changed, discarded, card), task
    previewChanged = Signal(bool)  # the viewport shows an open task's staged project (True) or the project
    stagedModelRequested = Signal()  # leave a diff view when a task agent explicitly previews the model
    # the dispatcher hands a message to a task agent: task id, the message, "start" (a new task) or "message"
    taskMessage = Signal(str, str, str)
    # an agent wrote or released its scratchpad: "main" or a task id, and the record (None: released)
    scratchpadChanged = Signal(str, object)
    # a task agent's change landed in its sandbox: the task id and a line saying what it did (the viewport's ticker)
    agentChanged = Signal(str, str)

    def __init__(self, parent: QObject | None = None):
        super().__init__(parent)
        self.kernel = KernelClient()
        self.project_service: ProjectService | None = None
        self.tasks: TaskManager | None = None
        self.scratchpads: Scratchpads | None = None
        # the model a shown scratchpad puts in the viewport ("project" for the main agent's, "task:T-n"); None: the
        # viewport shows the previewed task or the project, as without a scratchpad
        self.scratch_source: str | None = None
        self.preview_id: str | None = None  # the open task whose sandbox the viewport and the UI's edits are on
        # the task whose sandbox is being built to be shown: the viewport shows its first look (its checks still
        # running) before ``preview_id`` moves the UI's edits to it
        self.opening_preview: str | None = None
        self.dispatch_request = ""  # the user's message of the dispatcher's turn in progress (a task it starts gets it)
        # the selection each task agent's request came with: the viewport's selection is gone by the time a task
        # agent starts (the preview switches to its task), so get_selection falls back to it
        self.turn_selection: dict[str, list[dict[str, Any]]] = {}
        # a spare task agent (started ahead of a new task, its MCP server named "spare-n") -> the task that took it
        self.agent_alias: dict[str, str] = {}
        self.auto_apply = False
        self._last_event: dict[str, dict[str, Any]] = {}  # "project" / "task" -> the last results event
        self._pending_results: ContextVar[list[dict[str, Any]] | None] = ContextVar("pending_results", default=None)
        self.report_renderer = None  # task_report.ReportRenderer, made on first use
        self.selection: list[dict[str, Any]] = []
        self.viewer = None  # OCCViewerWidget, set by the window
        # asks the user whether this project may send geometry to a maker's API (set by the window):
        # consent_prompt(maker_name, part) -> bool. The agent's maker_quote waits for the answer.
        self.consent_prompt: Callable[[str, str | None], bool] | None = None
        # Only the app can collect a repair choice. This callback is never an MCP argument.
        self.closed = False  # shut down: late background jobs stop reporting (the window may be gone)
        self._invoker = _MainThreadInvoker()
        self._main_thread = threading.current_thread()
        self.control = ControlServer(self._agent_call).start()
        self.jobDone.connect(lambda fn, result: fn(result))
        # what the app is busy with, for the Status tab's top line (any thread: the log takes a lock, nothing else)
        self.busyChanged.connect(lambda busy, what: LOG.set_now("app", what.rstrip("…") if busy else None))

    # --------------------------------------------------------------- project
    @property
    def previewing(self) -> bool:
        return self.preview_id is not None

    @property
    def service(self) -> ProjectService | None:
        """The service the UI acts on: the previewed task's sandbox, else the project."""
        tasks = self.tasks
        if self.preview_id and tasks is not None and tasks.is_open(self.preview_id) \
                and tasks.has_sandbox(self.preview_id):
            return tasks.sandbox(self.preview_id)
        return self.project_service

    @service.setter
    def service(self, value: ProjectService | None) -> None:
        self.project_service = value

    def open_project(self, root: str | Path) -> None:
        service = ProjectService(root, self.kernel)
        service.listeners.append(lambda ev: self._on_results(ev, "project"))
        service.bridge_listeners.append(self._on_bridge)
        # a step is recorded after its build's results went out (a change rebuilds, then commits): Undo is offered
        # when the step is there, not when the results show
        service.history.listeners.append(lambda _step: self._report(self.historyChanged))
        service.selection_provider = lambda: list(self.selection)
        self.project_service = service
        self.preview_id = None
        self._last_event.clear()
        tasks = TaskManager(service, auto_apply=self.auto_apply)
        tasks.listeners.append(self._on_task)
        tasks.sandbox_listeners.append(self._wire_sandbox)
        tasks.renderer = lambda jobs: self.run_on_main(lambda: self._render_report(jobs), timeout=600.0)
        self.tasks = tasks
        pads = Scratchpads(service, base=lambda agent: tasks.current(agent) if agent != MAIN else service)
        pads.listeners.append(self._on_scratchpad)
        self.scratchpads = pads
        self.scratch_source = None
        self.set_selection([])
        self.projectOpened.emit(service)
        self.regen_async()

    def _wire_sandbox(self, sandbox: ProjectService) -> None:
        source = f"task:{getattr(sandbox, 'task_id', '')}"
        sandbox.listeners.append(lambda ev: self._on_results(ev, source))
        sandbox.bridge_listeners.append(self._on_bridge)
        # a task's tools (bridge_context, ...) see the viewport's selection, else the one its request came with
        sandbox.selection_provider = lambda: list(self.selection) or list(
            self.turn_selection.get(getattr(sandbox, "task_id", "") or "", []))

    def _on_scratchpad(self, agent: str, record: dict[str, Any] | None) -> None:
        """A scratchpad was written or released: tell the window."""
        self._report(self.scratchpadChanged, agent, record)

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
                self.set_preview(task["id"])
            elif kind in ("applied", "rejected", "discarded") and self.preview_id == task["id"]:
                self.set_preview(None)
            if kind in ("applied", "rejected", "discarded") and self.scratchpads is not None:
                self.scratchpads.release(task["id"])  # a closed task's scratchpad goes with it
            self.taskEvent.emit(kind, task)
        except RuntimeError:  # the window closed while a task's job ran: nobody to tell
            pass

    def set_preview(self, task_id: str | bool | None) -> None:
        """Show an open task's staged project (and act on it from the UI), or the project (None). ``True`` means
        the newest open task. The sandbox of a task left open by an earlier session is built on first preview."""
        tasks = self.tasks
        if task_id is True:
            task_id = tasks.open_id if tasks is not None else None
        task_id = task_id if (task_id and tasks is not None and tasks.is_open(task_id)) else None
        if task_id and not tasks.has_sandbox(task_id):
            def build(tid: str) -> Any:
                self.opening_preview = tid
                try:
                    return tasks.sandbox(tid)
                except Exception:
                    self.opening_preview = None
                    event = self._last_event.get(self.shown_source)
                    if event is not None:  # its first look was shown: back to what the UI is on
                        self._report(self.resultsReady, event)
                    raise
                finally:
                    self.opening_preview = None

            def ready(_sb) -> None:
                self.set_preview(task_id)

            self.run_async(build, task_id, busy="Building the task's staged project…", on_done=ready)
            return
        changed = task_id != self.preview_id
        self.preview_id = task_id
        if changed:
            self.previewChanged.emit(task_id is not None)
            if self.scratch_source is None:
                event = self._last_event.get(self.shown_source)
                if event is not None:
                    self.resultsReady.emit(event)

    @property
    def shown_source(self) -> str:
        """Whose builds the viewport shows: a shown scratchpad's model, else the previewed task's (or the one being
        opened, ``opening_preview``), else the project's."""
        if self.scratch_source:
            return self.scratch_source
        shown = self.preview_id or self.opening_preview
        return f"task:{shown}" if shown else "project"

    def show_source(self, source: str | None) -> bool:
        """Show a scratchpad's model in the viewport (``project`` or ``task:T-n``), or the
        previewed task or project again (None). False when that model has not built yet (it shows when it does)."""
        self.scratch_source = source or None
        event = self._last_event.get(self.shown_source)
        if event is not None:
            self.resultsReady.emit(event)
        return event is not None

    def begin_turn(self, request: str, task_id: str | None = None) -> None:
        """An agent's turn starts: the dispatcher's (``task_id`` None) or a task agent's."""
        if task_id is None:
            self.dispatch_request = request
        if self.tasks is not None and task_id is not None:
            self.tasks.begin_turn(task_id, request)

    def end_turn(self, task_id: str | None = None, on_done=None, session_id: str | None = None) -> None:
        """A task agent's turn ended: Gusset records its Claude session (``session_id``) and proposes what it staged
        and did not propose, on the pool (both wait for the task manager's lock, which another task's work can hold
        for many seconds: never on the UI thread), then ``on_done`` runs on the main thread."""
        tasks = self.tasks
        if tasks is None or task_id is None:
            return

        def record_session() -> None:
            if session_id and tasks.task_dir(task_id).is_dir():
                try:
                    tasks.set_session(task_id, session_id)
                except TaskError:  # the task's record went (a discarded task)
                    pass

        if not tasks.is_open(task_id):
            tasks.active.discard(task_id)
            if session_id:
                QThreadPool.globalInstance().start(_Job(record_session))
            if on_done is not None:
                on_done(None)
            return
        def wrap_up() -> Any:
            try:
                record_session()
                return tasks.end_turn(task_id, keep_empty=True)
            except Exception as exc:  # noqa: BLE001 - said in the UI; on_done still runs (the next turn waits on it)
                self._report(self.errorRaised, str(exc) or type(exc).__name__)
                return None

        self.run_async(wrap_up, busy="Preparing the task's report…", on_done=on_done)

    def _render_report(self, jobs: list[dict[str, Any]]) -> dict[str, dict[str, bytes | None]]:
        if self.report_renderer is None:
            from .task_report import ReportRenderer

            self.report_renderer = ReportRenderer()
        return self.report_renderer.render(jobs)

    def _task_tool(self, tool: str, args: dict[str, Any], agent: str | None) -> Any:
        tasks = self.tasks
        if tasks is None:
            raise ServiceError("no project is open in Gusset")
        mine = agent if agent and agent != DISPATCHER else None
        if agent == DISPATCHER and tool in ("propose_task", "show_part_options", "show_ready_parts", "use_part_option",
                                            "ask_position", "ask_interference", "ask_modify_bought"):
            raise ServiceError(f"{tool} is a task agent's: start_task hands the change to one")
        try:
            if tool == "preview_staged":
                if mine is None:
                    raise ServiceError("preview_staged needs an open task agent")
                tasks.sandbox(mine)  # build once here if the task was restored from a previous session

                def show_model() -> None:
                    if self.tasks is not tasks or not tasks.is_open(mine):
                        raise ServiceError(f"{mine} is no longer open")
                    self.stagedModelRequested.emit()
                    self.set_preview(mine)

                self.run_on_main(show_model)
                return {"task": mine, "note": "The viewport now shows this task's staged model."}
            if tool == "propose_task":
                return tasks.propose(args.get("title"), args.get("summary") or "", args.get("changes"), task_id=mine)
            if tool == "show_part_options":
                return tasks.part_card(mine, args["part"], args.get("problem") or "", args.get("options"))
            if tool == "show_ready_parts":
                return tasks.ready_card(mine, args.get("parts") or [])
            if tool == "ask_position":
                return tasks.position_card(mine, args.get("component") or "", args.get("at"), args.get("rotate"),
                                           args.get("why") or "")
            if tool == "ask_interference":
                return tasks.interference_card(mine, args.get("a") or "", args.get("b") or "", args.get("why") or "")
            if tool == "ask_modify_bought":
                return tasks.modify_card(mine, args.get("component") or "", args.get("changes"), args.get("why") or "",
                                         args.get("tried"), args.get("process"), args.get("maker"))
            if tool == "use_part_option":
                return tasks.use_part_option(mine, args["part"], int(args["option"]))
            if tool == "get_task":
                return tasks.public(tasks.get(args.get("task") or mine))
            if tool == "view_markup":
                return {"png_base64": base64.b64encode(tasks.markup_image(args.get("task") or mine)).decode()}
            if tool == "list_tasks":
                return {"open": [self._task_line(tasks.get(t)) for t in tasks.open_ids],
                        "recent": [self._task_line(t) for t in tasks.tasks()[:8] if not tasks.is_open(t["id"])]}
            if tool in ("start_task", "message_task"):
                if agent != DISPATCHER:
                    raise ServiceError(f"{tool} is the dispatcher's: you are a task agent; make the change here")
                if tool == "start_task":
                    request = self.dispatch_request
                    task = tasks.start(args.get("title") or "", request)
                    brief = str(args.get("brief") or "").strip()
                    self._report(self.taskMessage, task["id"], brief, "start")
                    return {"task": task["id"], "title": task["title"],
                            "note": "Its agent starts on it with the user's message and your brief when your turn "
                                    "ends. Tell the user in one line; do not make the change yourself."}
                tid = str(args.get("task") or "")
                if not tasks.is_open(tid):
                    raise ServiceError(f"{tid or 'that task'} is not open; start_task for a new change")
                self._report(self.taskMessage, tid, str(args.get("message") or "").strip(), "message")
                return {"task": tid, "note": "Its agent gets the user's message and yours when your turn ends."}
        except TaskError as exc:
            raise ServiceError(str(exc)) from exc
        raise ServiceError(f"unknown tool {tool!r}")

    def _scratchpad_tool(self, args: dict[str, Any], agent: str | None) -> dict[str, Any]:
        """An agent writes its conversation's scratchpad: the main agent's, or its task's (a task agent's task must be
        open; without task agents, the newest open task's)."""
        pads, tasks = self.scratchpads, self.tasks
        if pads is None or tasks is None:
            raise ServiceError("no project is open in Gusset")
        owner = agent_key(agent)
        if agent is None and tasks.open_id:
            owner = tasks.open_id
        if owner != MAIN:
            if not tasks.is_open(owner):
                raise ServiceError(f"{owner} is closed: its Diff and Show me's went with it. Tell the user to ask the main "
                                   "agent for a new task.")
            tasks.sandbox(owner)  # built once here if the task was restored from a previous session
        try:
            return pads.write(owner, args.get("title") or "", args.get("views"),
                              groups=tasks.join_groups(owner) if owner != MAIN else [])
        except ScratchpadError as exc:
            raise ServiceError(str(exc)) from exc

    def scratch_spec(self, owner: str) -> dict[str, Any] | None:
        """What a scratchpad shows (on the pool: a live comparison asks the kernel for each part's diff): a task's
        staged changes as a whole-task diff, None for the main agent's (the project) or a task with nothing staged."""
        if owner == MAIN or self.tasks is None or not self.tasks.is_open(owner):
            return None
        try:
            return self.tasks.scratch_spec(owner)
        except TaskError as exc:
            raise ServiceError(str(exc)) from exc

    @staticmethod
    def _task_line(task: dict[str, Any]) -> dict[str, Any]:
        rev = (task.get("revisions") or [{}])[-1]
        return {"task": task["id"], "title": task["title"], "status": task["status"],
                "parts": [e["name"] for e in rev.get("parts") or []]}

    def regen_async(self, parts: list[str] | None = None) -> None:
        service = self.service
        if service is None:
            return
        self.busyChanged.emit(True, "Building…")

        def job() -> None:
            try:
                # the model shows before every interference pair is checked, and while a slow part still builds
                service.regen(parts, early=True, progress=True)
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
        prepare_scene(event["scene"], event.get("assembly"))
        pending = self._pending_results.get()
        if pending is not None:
            pending.append(event)
        else:
            self._publish_results(event)

    def _publish_results(self, event: dict[str, Any]) -> None:
        source = event["source"]
        self._last_event[source] = event
        if source == self.shown_source:
            self.resultsReady.emit(event)

    @contextmanager
    def _defer_results(self, *, last_only: bool = False):
        """A placing tool's solves run before it returns the joint names for comes_from. Keep this call's
        scenes off the preview until directions and group words are saved. For grouped calls a catalog build
        before the new instance exists must not play its own arrival. Other workers publish independently."""
        pending = []
        token = self._pending_results.set(pending)
        try:
            yield
        finally:
            self._pending_results.reset(token)
            for event in (pending[-1:] if last_only else pending):  # include the restored scene when a tool rolls back
                self._publish_results(event)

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

    def run_quiet(self, fn: Callable[..., Any], *args: Any, on_done: Callable[[Any], None] | None = None) -> None:
        """``run_async`` for a check the user did not ask for: no busy status, and no error for a failure (the next
        check runs again)."""

        def job() -> None:
            try:
                result = fn(*args)
            except Exception:  # noqa: BLE001 - the next check tries again
                return
            if on_done is not None:
                self._report(self.jobDone, on_done, result)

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

    def _agent_call(self, tool: str, args: dict[str, Any]) -> Any:
        """Reject older clients before opening or changing a task, even if they bypass the MCP schema."""
        if is_mutating(tool, args) and not args.get("reason"):
            raise ServiceError(f"{tool} needs a reason. Explain why the change is needed.")
        return self.call_tool(tool, args)

    def call_tool(self, tool: str, args: dict[str, Any]) -> Any:
        """Entry point for the MCP server's calls (runs on the control server's thread). ``args["_agent"]`` names
        the caller: the dispatcher, or a task agent by its task's id (none: the newest open task, as before
        there were task agents). Each call is a row in the Status tab's log, with its error if it fails."""
        agent = args.get("_agent") or None
        agent = self.agent_alias.get(agent, agent) if agent else None
        who = "main agent" if agent == DISPATCHER else (agent or "agent")
        target = next((str(args[k]) for k in TOOL_TARGETS if isinstance(args.get(k), (str, int, float))), "")
        what = f"{who}: {tool}" + (f" {target[:48]}" if target else "")
        key = f"agent:{threading.get_ident()}"
        LOG.set_now(key, what)
        t0 = time.perf_counter()
        args = dict(args)
        reason = args.pop("reason", None)
        if reason is None:  # internal guided-assembly calls already name their purpose
            reason = args.get("intent")
        token = stage_reason.set(" ".join(reason.split()) if isinstance(reason, str) else "")
        try:
            if reason is not None and not stage_reason.get() and is_mutating(tool, args):
                raise ServiceError(f"{tool} needs a reason. Explain why the change is needed.")
            out = self._call_tool(tool, args)
        except (ServiceError, TaskError, ScratchpadError) as exc:  # the agent's request refused: it is told why
            LOG.warn("agent", f"{what} refused: {exc}")
            raise
        except Exception as exc:
            LOG.error("agent", f"{what} failed: {type(exc).__name__}: {exc}", traceback.format_exc(limit=8))
            raise
        else:
            LOG.info("agent", f"{what} ({_took(t0)})")
            return out
        finally:
            stage_reason.reset(token)
            LOG.set_now(key, None)

    def _call_tool(self, tool: str, args: dict[str, Any]) -> Any:
        args = dict(args)
        agent = args.pop("_agent", None) or None
        agent = self.agent_alias.get(agent, agent) if agent else None  # a spare task agent: the task that took it
        # a new part's plain-English name and what it does: its bubble in the guided assembly (app/incoming.py)
        use = args.pop("use", None) if tool in USE_TOOLS else None
        title = args.pop("title", None) if tool in USE_TOOLS else None
        # the way the part a joint places comes in, from the agent's understanding of it (app/flyin.py parse_way)
        comes_from = args.pop("comes_from", None) if tool in WAY_TOOLS else None
        intent = args.pop("intent", None) if tool in WAY_TOOLS | USE_TOOLS else None
        together = args.pop("together", None) if tool in WAY_TOOLS | USE_TOOLS else None
        self.toolCalled.emit(tool)
        service = self.project_service
        if service is None:
            raise ServiceError("no project is open in Gusset")
        tasks = self.tasks
        if tool == "show_me":
            return self._scratchpad_tool(args, agent)
        if tool in TASK_TOOLS or tool in DISPATCH_TOOLS or tool == "use_part_option":
            out = self._task_tool(tool, args, agent)
            if tool == "use_part_option" and tasks is not None:
                tasks.note_drawn(agent if agent != DISPATCHER else tasks.open_id)
            return out
        mine = agent if agent and agent != DISPATCHER else None
        if mine and tasks is not None and not tasks.is_open(mine):
            raise ServiceError(f"{mine} is closed ({tasks.get(mine)['status']}): it takes no more changes. Tell the "
                               "user to ask the main agent for a new task.")
        if agent == DISPATCHER and is_mutating(tool, args):
            raise ServiceError(f"{tool} changes the project, and the dispatcher never does: start_task(title, brief) "
                               "hands the request to a task agent (or message_task for an open task it belongs to)")
        if tool == "part_diff" and tasks is not None and (mine or tasks.open_id) and agent != DISPATCHER \
                and args.get("from_version") is None and args.get("to_version") is None:
            return tasks.staged_diff(args["part"], mine)  # in a task: what it changed so far
        if tool == "part_diff":
            service = self.project_service  # versions are the project's
        elif tasks is not None and tool not in PROJECT_TOOLS and agent != DISPATCHER:
            # a change goes to the agent's task (or opens one); reads see the agent's staged project
            try:
                service = tasks.ensure_open(mine) if is_mutating(tool, args) else tasks.current(mine)
            except TaskError as exc:
                raise ServiceError(str(exc)) from exc
            if is_mutating(tool, args):
                tid = mine or tasks.open_id
                if tool in ("collect_group", "place_group"):
                    try:
                        with self._defer_results(last_only=True):
                            out = self._replacement_group(tool, args, service, tid)
                    except ValueError as exc:
                        raise ServiceError(str(exc)) from exc
                    finally:
                        tasks.note_drawn(tid)
                    self._report(self.agentChanged, tid, out["intent"])
                    return out
                missing = [k for k, v in (("title", title), ("use", use)) if not str(v or "").strip()]
                if tool in USE_TOOLS and missing:  # decided with Faraz on 2026-12-09 (guided assembly, Q3 A)
                    raise ServiceError(
                        f"{tool} needs {' and '.join(f'`{k}`' for k in missing)}: `title`, the part's plain-English "
                        "name (\"Lead screw end bearing\"), and `use`, what it does in this design (\"holds the lead "
                        "screw's free end so it spins true\"). The user watches each part join the assembly with them. "
                        "Call it again with both.")
                if comes_from in (None, "", []) and needs_way(tool, args):  # decided with Faraz on 2026-12-10
                    raise ServiceError(
                        f"{tool} needs `comes_from`: the way the part it places or moves comes in as the user watches "
                        "it join, a world direction [x, y, z] from its place toward where it comes from, or \"+x\", "
                        "\"-y\", \"above\", \"below\". Work it out from what the part is and how it is fitted (a "
                        "screw or bolt from its head's side, tip first; a nut from the screw's tip; a part on a face "
                        "from outside the face; a shaft from the end it slides in from). Call it again with it.")
                try:
                    ways = {}
                    per_instance = tool == "lock_mock" and isinstance(comes_from, dict)
                    way = None if per_instance else parse_way(comes_from)
                    group = None
                    if tool == "add_component" and int(args.get("count", 1)) > 1 and together is None:
                        raise ValueError("For repeated instances give `intent` and `together` with every instance name.")
                    if needs_way(tool, args) or together is not None:
                        group = join_group(tool, args, intent, together, service.assembly, tasks.join_groups(tid))
                    if tool == "lock_mock":
                        names = [i["name"] for i in (service.assembly or {}).get("instances", [])
                                 if i["source"] == args["part"]]
                        if len(names) > 1 or per_instance:
                            ways = _instance_ways(names, comes_from)
                            way = None
                except ValueError as exc:
                    raise ServiceError(str(exc)) from exc
                try:
                    with self._defer_results(last_only=bool(together)) if way or group or title else nullcontext():
                        out = self._call_service(tool, args, service, agent=mine)
                        if tid and tool in ("skill_save", "skill_remove", "add_maker"):
                            key = "maker:" + out["maker"]["id"] if tool == "add_maker" else "skill:" + args["name"]
                            tasks.note_reason(tid, key, stage_reason.get() or change_words(tool, args, out))
                        if tid and ways:
                            for n, direction in ways.items():
                                tasks.note_way(tid, [out["placed_by"].get(n, n)], direction)
                        if tid and way is not None:
                            tasks.note_way(tid, way_keys(tool, args, out), way)
                        if tid and (use or title):
                            tasks.note_use(tid, named_in(args, out), str(use or ""), str(title or ""))
                        if tid and group and not group["parts"] and out.get("placed"):
                            placed = out["placed"]
                            group.update(parts=[placed], mates={placed: (out.get("joint") or {}).get("target", "")})
                        if tid and group and group["parts"]:
                            if tool in ("vendor_fetch_cad", "import_step") and out.get("component"):
                                group.setdefault("sources", []).append(out["component"])
                            contents = group_contents(group["parts"], service.assembly or {}, tasks.uses(tid))
                            tasks.note_group(tid, dict(group, contents=contents))
                finally:
                    tasks.note_drawn(tid)
                if tid:
                    self._report(self.agentChanged, tid, change_words(tool, args, out))
                return out
        return self._call_service(tool, args, service, agent=mine)

    def _replacement_group(self, tool: str, args: dict, service: ProjectService, tid: str) -> dict:
        """Collect by source, place by instance. Only publish the scene after saving the whole plan."""
        tasks = self.tasks
        intent = " ".join((args.get("intent") or "").split())
        if not intent:
            raise ServiceError("Give the group's shared intent")
        groups = tasks.join_groups(tid)
        group = next((g for g in groups if g["intent"] == intent and "replacements" in g), None)
        if tool == "collect_group":
            members = args.get("members")
            extras = args.get("extras") or {}
            if not isinstance(members, dict) or members.keys() & extras.keys():
                raise ServiceError("Give members by mock part and extras by new instance name")
            seats = service.replacement_plan(list(members), list(extras))
            if len(seats) < 2:
                raise ServiceError("Use lock_mock or place for one instance")
            items = members | extras
            for part, member in items.items():
                if not isinstance(member, dict) or not all(str(member.get(k) or "").strip() for k in ("title", "use")):
                    raise ServiceError(f"{part} needs title and use")
                if bool(member.get("part_number")) == bool(member.get("component")):
                    raise ServiceError(f"{part} needs a vendor part_number or an existing component")
            if any(g is not group and set(seats).intersection(g["parts"]) for g in groups):
                raise ServiceError("Keep all replacements in their original group with the same intent")
            if group and not set(group["parts"]) <= seats.keys():
                raise ServiceError("Keep all collected parts when retrying a group")
            collected, failed = {}, {}
            for part, member in items.items():
                try:
                    item = service.collect_replacement(part if part in members else None,
                                                       args.get("vendor", "mcmaster"), member)
                except ServiceError as exc:
                    failed[part] = str(exc)
                    continue
                collected[part] = item
                tasks.note_use(tid, [item["component"]], member["use"], member["title"])
            replacements = {part: item["component"] for part, item in collected.items()}
            tasks.note_group(tid, {"intent": intent, "parts": list(seats), "replacements": replacements,
                                   "extras": list(extras), "sources": list(replacements.values()),
                                   "missing": list(failed)})
            return {"intent": intent, "instances": seats, "collected": collected, "failed": failed,
                    "next": "Retry collect_group with the corrected list" if failed else
                            "Call place_group once with comes_from for each instance. Include all joins and offsets "
                            "for these seats only. Adjust existing supports separately with edit_joint without together."}

        if not group or group.get("missing"):
            raise ServiceError("Finish collect_group with every part and the same intent before placing")
        ways = _instance_ways(group["parts"], args.get("comes_from"))
        replacements = group["replacements"]
        extras = args.get("extras") or {}
        if set(group["extras"]) != extras.keys():
            raise ServiceError(f"Give extras with a target, frame and join for each of {group['extras']}")
        seats = service.replacement_plan(list(replacements.keys() - extras.keys()), list(extras))
        if set(seats) != ways.keys():
            raise ServiceError("The group's instances changed. Collect the updated group first.")
        out = service.place_replacements(replacements, args.get("frames") or {}, args.get("frame_map") or {},
                                         args.get("joints") or {}, extras)
        for name, way in ways.items():
            tasks.note_way(tid, [out["placed_by"][name]], way)
        contents = group_contents(group["parts"], service.assembly, tasks.uses(tid))
        tasks.note_group(tid, {"intent": intent, "parts": group["parts"], "contents": contents, "fitted": True,
                               "mates": out["mates"]})
        return {**out, "intent": intent, "contents": contents, "components": replacements,
                "removed_mocks": sorted(replacements.keys() - extras.keys()),
                "review": "Give every removed mock and added component a note and why, plus one assembly note. "
                          "If a joint needs correction, omit together. Gusset retains the fitted group."}

    def _call_service(self, tool: str, args: dict[str, Any], service: ProjectService, agent: str | None = None) -> Any:
        tasks = self.tasks
        if tool == "get_selection":
            live = self.run_on_main(lambda: list(self.selection))
            return {"selection": live or list(self.turn_selection.get(agent or "", []))}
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
            spec = self.diff_spec_for(args["diff"], agent)
            return self.run_on_main(lambda: self.render_diff(spec, args.get("view") or "iso", args.get("width", 800),
                                                             args.get("height", 600)))
        if tool == "render_view":
            args = {k: v for k, v in args.items() if k != "diff"}
            if agent and tasks is not None and tasks.is_open(agent) and self.preview_id != agent:
                # the viewport shows another task or the project: show this agent's task, then render it
                self.run_on_main(lambda: self.set_preview(agent))
                if not tasks.has_sandbox(agent):
                    tasks.sandbox(agent)
                    self.run_on_main(lambda: self.set_preview(agent))
            return self.run_on_main(lambda: self.render_view(**args))
        if tool in AGENT_TOOLS:
            clean = {k: v for k, v in args.items() if not k.startswith("_") and (v is not None or tool == "regen")}
            fn = getattr(service, ALIASES.get(tool, tool))
            if tool == "maker_quote":
                out = self._with_consent(service, lambda: fn(**clean))
            else:
                out = fn(**clean)
            if tool in ("maker_quote", "record_quote") and service is not self.project_service:
                self._keep_live_result(out)
            return out
        raise ServiceError(f"unknown tool {tool!r}")

    def _keep_live_result(self, out: Any) -> None:
        """A maker's check from a task's staged copy, kept for the project too when the part there is the same (its
        hash matches), so the Manufacturers tab and the BOM show it."""
        from ..makers import live, registry

        proj = self.project_service
        if proj is None or not isinstance(out, dict) or not out.get("maker") or not out.get("part"):
            return
        try:
            m = registry.get(out["maker"])
            prov = proj._built_prov(out["part"])
            if m is not None and proj._live_spec(out["part"], m, prov, 1)["hash"] == out.get("hash"):
                live.write_cached(proj.root, m.id, out["part"], out)
        except Exception:  # noqa: BLE001 - only a copy; the task keeps its own
            pass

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

    def diff_spec_for(self, diff: Any, agent: str | None = None) -> dict[str, Any]:
        """``render_view(diff=...)``: a part name (in a task: the project against the staged build; else its last
        change), or {"part", "from", "to"} for two of its versions."""
        from ..versions import version_spec

        want = diff if isinstance(diff, dict) else {"part": str(diff)}
        part = want.get("part")
        if not part:
            raise ServiceError("render_view(diff=...) needs a part name, or {\"part\", \"from\", \"to\"}")
        tasks = self.tasks
        tid = agent if agent and agent != DISPATCHER else (tasks.open_id if tasks is not None and agent is None else None)
        if tasks is not None and tid and tasks.is_open(tid) and want.get("from") is None and want.get("to") is None:
            return tasks.staged_view(part, tid)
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
        core = self.viewer.core if self.viewer is not None else None
        data = self.report_renderer.render_diff(spec, (int(width), int(height)), "iso" if view == "current" else view,
                                                cosmetics=core.show_cosmetics if core is not None else True)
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

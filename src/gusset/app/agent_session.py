"""Runs agent turns through the user's ``claude`` CLI with QProcess, streaming events: one session per agent (the
dispatcher, and each task's agent by its task id), each with its own Claude session and MCP config.

A session's CLI process reads its messages as stream-json lines, so it can start before the first message
(``prestart``: the CLI and Gusset's MCP server are up when the user sends) and, with ``keep_alive``, stay between
turns. A turn ends at the CLI's ``result`` event. A process that does not stay (a task agent's) has its input closed
with the message and exits after the turn; the next turn starts a new one that resumes the Claude session."""

from __future__ import annotations

import json
from pathlib import Path

import shiboken6
from PySide6.QtCore import QEventLoop, QObject, QProcess, QProcessEnvironment, QRunnable, QThreadPool, QTimer, Signal

from ..agent.cli import CliStatus, check_cli, cli_command, cli_env, mcp_config, turn_args, user_message, write_prompt
from ..agent.stream import AgentEvent, parse_line


class _StatusJob(QRunnable):
    def __init__(self, session: AgentSession):
        super().__init__()
        self.session = session

    def run(self) -> None:
        status = check_cli()
        try:
            self.session._status_ready.emit(status)
        except RuntimeError:
            pass  # the window can close while the CLI is being checked


class AgentSession(QObject):
    event = Signal(object)  # AgentEvent
    busyChanged = Signal(bool)
    statusChanged = Signal(object)  # CliStatus

    _status_ready = Signal(object)

    def __init__(self, parent: QObject | None = None, agent: str = "dispatcher", keep_alive: bool = False):
        super().__init__(parent)
        self.agent = agent  # "dispatcher", a task's id, or a spare task agent's id until a task takes it
        self.keep_alive = keep_alive  # the process stays between turns (else it exits after each turn)
        self.session_id: str | None = None
        self.status: CliStatus | None = None
        self.project_root: Path | None = None
        self.control_env: dict[str, str] = {}
        self.model: str | None = None
        self.effort: str | None = None
        self._proc: QProcess | None = None
        self._proc_options: tuple[str | None, str | None] = (None, None)  # model and effort it started with
        self._proc_skills: tuple = ()  # the user's skills it loaded (skills.signature)
        self._input_open = False  # it takes more messages
        self._turn = False
        self._pending: str | None = None  # a message waiting for the previous process to exit
        self._buffer = b""
        self._stderr = b""
        self._got_result = False
        self._status_ready.connect(self._on_status)

    # ----------------------------------------------------------------- status
    def refresh_status(self) -> None:
        QThreadPool.globalInstance().start(_StatusJob(self))

    def _on_status(self, status: CliStatus) -> None:
        self.status = status
        self.statusChanged.emit(status)

    @property
    def busy(self) -> bool:
        """A turn is running (or waiting for the previous process to exit)."""
        return self._turn or self._pending is not None

    @property
    def started(self) -> bool:
        """Its CLI process runs (idle, in a turn, or exiting after one)."""
        return self._proc is not None

    @property
    def ready(self) -> bool:
        """A started process waits for its first or next message, with the session's model and effort and the
        user's skills as they are now."""
        return (self._proc is not None and self._input_open and not self.busy
                and self._proc_options == (self.model, self.effort) and not self.stale_skills)

    @property
    def stale_skills(self) -> bool:
        """Its process loaded the user's skills before they changed (a task approved, Settings → Skills)."""
        from ..skills import signature

        return self._proc is not None and self._proc_skills != signature()

    def reset(self) -> None:
        """A new conversation: the next turn starts a new Claude session (an idle process of the old one ends)."""
        self.session_id = None
        if self._proc is not None and not self.busy:
            self.shutdown()

    # ------------------------------------------------------------------ turns
    def _can_start(self) -> str | None:
        """Why no process can start now (None: it can)."""
        if cli_command() is None:
            return self.status.message if self.status else "Claude Code CLI not found."
        if self.status is not None and not self.status.ok:
            return self.status.message
        if self.project_root is None:
            return "Open a project first."
        return None

    def prestart(self) -> bool:
        """Start the CLI process ahead of the first message (the CLI and Gusset's MCP server come up now). Only when
        the CLI is known to be signed in and no process runs."""
        if self._proc is not None or self.busy or self.status is None or self._can_start() is not None:
            return False
        return self._spawn()

    def send(self, message: str) -> bool:
        """Start one turn. Returns False (and emits an error event) when it cannot start."""
        if self.busy:
            return False
        reason = self._can_start()
        if reason is not None:
            self.event.emit(AgentEvent("error", text=reason))
            return False
        if self._proc is not None and not self.ready:
            # the process ends (its input was closed with its last turn) or runs with other options: the turn starts
            # when it has exited
            if self._input_open:
                self._proc.kill()
            self._pending = message
            self.busyChanged.emit(True)
            return True
        if self._proc is None and not self._spawn():
            self.event.emit(AgentEvent("error", text="Could not start the Claude Code CLI."))
            return False
        self._write(message)
        self.busyChanged.emit(True)
        return True

    def _spawn(self) -> bool:
        assert self.project_root is not None
        cmd = cli_command()
        if cmd is None:
            return False
        cache = self.project_root / ".gusset"
        cache.mkdir(parents=True, exist_ok=True)
        config_path = cache / ("mcp.json" if self.agent == "dispatcher" else f"mcp-{self.agent}.json")
        config_path.write_text(json.dumps(mcp_config(self.project_root, self.control_env, self.agent), indent=1),
                               encoding="utf-8")
        write_prompt(config_path, dispatcher=self.agent == "dispatcher")
        proc = QProcess(self)
        env = QProcessEnvironment()
        for k, v in cli_env().items():
            env.insert(k, v)
        proc.setProcessEnvironment(env)
        proc.setWorkingDirectory(str(self.project_root))
        proc.readyReadStandardOutput.connect(lambda p=proc: self._on_stdout(p))
        proc.readyReadStandardError.connect(lambda p=proc: self._on_stderr(p))
        proc.finished.connect(lambda code, _status, p=proc: self._on_finished(p, code))
        proc.errorOccurred.connect(lambda error, p=proc: self._on_error(p, error))
        from ..skills import signature

        self._proc, self._proc_options, self._input_open = proc, (self.model, self.effort), True
        self._proc_skills = signature()
        self._buffer, self._stderr = b"", b""
        proc.start(cmd[0], [*cmd[1:], *turn_args(config_path, self.session_id, self.model, self.effort,
                                                         dispatcher=self.agent == "dispatcher")])
        return True

    def _write(self, message: str) -> None:
        assert self._proc is not None
        self._turn, self._got_result = True, False
        self._proc.write(user_message(message))
        if not self.keep_alive:
            self._proc.closeWriteChannel()
            self._input_open = False

    def stop(self) -> None:
        """Stop the running turn (its process ends; the next turn resumes the Claude session)."""
        if self._pending is not None and (self._proc is None or not self._turn):
            self._pending = None
            self.busyChanged.emit(False)
            return
        if self._turn and self._proc is not None:
            self._pending = None
            self._proc.kill()

    def shutdown(self) -> None:
        """End the process now, whatever it is doing (project closed, app closing, options changed)."""
        was_busy = self.busy
        proc, self._proc = self._proc, None
        self._pending, self._input_open, self._turn = None, False, False
        if proc is not None:
            proc.kill()
            proc.waitForFinished(2000)
        if was_busy:
            self.busyChanged.emit(False)

    def wait(self, msecs: int = 600000) -> bool:
        """Wait (running the event loop) until the turn ends."""
        if not self.busy:
            return True
        loop = QEventLoop()
        self.busyChanged.connect(lambda busy: None if busy else loop.quit())
        QTimer.singleShot(msecs, loop.quit)
        loop.exec()
        return not self.busy

    # ------------------------------------------------------------- process io
    def _on_stdout(self, proc: QProcess) -> None:
        if proc is not self._proc:
            return
        self._buffer += bytes(proc.readAllStandardOutput())
        *lines, self._buffer = self._buffer.split(b"\n")
        for raw in lines:
            for ev in parse_line(raw.decode("utf-8", "replace")):
                if ev.kind == "init" and ev.data.get("session_id"):
                    self.session_id = ev.data["session_id"]
                if ev.kind == "result":
                    self._got_result = True
                    if ev.data.get("session_id"):
                        self.session_id = ev.data["session_id"]
                if ev.kind == "error":
                    continue  # non-JSON noise on stdout
                self.event.emit(ev)
                if ev.kind == "result" and self._turn:
                    self._turn = False  # the turn ends here, also while the process exits
                    self.busyChanged.emit(False)

    def _on_stderr(self, proc: QProcess) -> None:
        if proc is self._proc:
            self._stderr = (self._stderr + bytes(proc.readAllStandardError()))[-8000:]

    def _on_finished(self, proc: QProcess, code: int) -> None:
        if not shiboken6.isValid(proc):
            return  # Qt destroys it (its parent went while it ran): QProcess's destructor ends it and says so
        if proc is not self._proc:
            proc.deleteLater()
            return
        if self._buffer.strip():
            self._buffer += b"\n"
            self._on_stdout(proc)
        self._proc, self._input_open = None, False
        proc.deleteLater()
        if self._turn:
            self._turn = False
            if not self._got_result:
                tail = self._stderr.decode("utf-8", "replace").strip()[-1500:]
                self.event.emit(AgentEvent("error", text=f"Claude Code exited (code {code}) without a reply.\n{tail}"))
            if self._pending is None:
                self.busyChanged.emit(False)
        if self._pending is not None:
            message, self._pending = self._pending, None
            if self._spawn():
                self._write(message)  # still busy: busyChanged(True) was emitted when it was queued
            else:
                self.event.emit(AgentEvent("error", text="Could not start the Claude Code CLI."))
                self.busyChanged.emit(False)

    def _on_error(self, proc: QProcess, error) -> None:
        if proc is not self._proc or error != QProcess.ProcessError.FailedToStart:
            return
        self._proc, self._input_open = None, False
        if self._turn or self._pending is not None:
            self._turn, self._pending = False, None
            self.event.emit(AgentEvent("error", text="Could not start the Claude Code CLI."))
            self.busyChanged.emit(False)

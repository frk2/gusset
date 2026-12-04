"""Runs agent turns through the user's ``claude`` CLI with QProcess, streaming events: one session per agent (the
dispatcher, and each task's agent by its task id), each with its own Claude session and MCP config."""

from __future__ import annotations

import json
from pathlib import Path

from PySide6.QtCore import QObject, QProcess, QProcessEnvironment, QRunnable, QThreadPool, Signal

from ..agent.cli import CliStatus, check_cli, cli_command, cli_env, mcp_config, turn_args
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

    def __init__(self, parent: QObject | None = None, agent: str = "dispatcher"):
        super().__init__(parent)
        self.agent = agent  # "dispatcher" or a task's id
        self.session_id: str | None = None
        self.status: CliStatus | None = None
        self.project_root: Path | None = None
        self.control_env: dict[str, str] = {}
        self.model: str | None = None
        self.effort: str | None = None
        self._proc: QProcess | None = None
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
        return self._proc is not None and self._proc.state() != QProcess.ProcessState.NotRunning

    def reset(self) -> None:
        self.session_id = None

    # ------------------------------------------------------------------ turns
    def send(self, message: str) -> bool:
        """Start one turn. Returns False (and emits an error event) when it cannot start."""
        if self.busy:
            return False
        cmd = cli_command()
        if cmd is None:
            self.event.emit(AgentEvent("error", text=(self.status.message if self.status else "Claude Code CLI not found.")))
            return False
        if self.status is not None and not self.status.ok:
            self.event.emit(AgentEvent("error", text=self.status.message))
            return False
        if self.project_root is None:
            self.event.emit(AgentEvent("error", text="Open a project first."))
            return False
        cache = self.project_root / ".gusset"
        cache.mkdir(parents=True, exist_ok=True)
        config_path = cache / ("mcp.json" if self.agent == "dispatcher" else f"mcp-{self.agent}.json")
        config_path.write_text(json.dumps(mcp_config(self.project_root, self.control_env, self.agent), indent=1),
                               encoding="utf-8")

        proc = QProcess(self)
        env = QProcessEnvironment()
        for k, v in cli_env().items():
            env.insert(k, v)
        proc.setProcessEnvironment(env)
        proc.setWorkingDirectory(str(self.project_root))
        proc.readyReadStandardOutput.connect(self._on_stdout)
        proc.readyReadStandardError.connect(self._on_stderr)
        proc.finished.connect(self._on_finished)
        proc.errorOccurred.connect(self._on_error)
        self._proc, self._buffer, self._stderr, self._got_result = proc, b"", b"", False
        proc.start(cmd[0], [*cmd[1:], *turn_args(config_path, self.session_id, self.model, self.effort,
                                                         dispatcher=self.agent == "dispatcher")])
        proc.write(message.encode("utf-8"))
        proc.closeWriteChannel()
        self.busyChanged.emit(True)
        return True

    def stop(self) -> None:
        if self.busy and self._proc is not None:
            self._proc.kill()

    def wait(self, msecs: int = 600000) -> bool:
        return self._proc.waitForFinished(msecs) if self._proc is not None else True

    # ------------------------------------------------------------- process io
    def _on_stdout(self) -> None:
        assert self._proc is not None
        self._buffer += bytes(self._proc.readAllStandardOutput())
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

    def _on_stderr(self) -> None:
        assert self._proc is not None
        self._stderr = (self._stderr + bytes(self._proc.readAllStandardError()))[-8000:]

    def _on_finished(self, code: int, _status) -> None:
        if self._buffer.strip():
            self._buffer += b"\n"
            self._on_stdout()
        if not self._got_result:
            tail = self._stderr.decode("utf-8", "replace").strip()[-1500:]
            self.event.emit(AgentEvent("error", text=f"Claude Code exited (code {code}) without a reply.\n{tail}"))
        self._proc = None
        self.busyChanged.emit(False)

    def _on_error(self, error) -> None:
        if error == QProcess.ProcessError.FailedToStart:
            self.event.emit(AgentEvent("error", text="Could not start the Claude Code CLI."))
            self._proc = None
            self.busyChanged.emit(False)

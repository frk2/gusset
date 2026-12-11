"""Antigravity (Google's ``agy`` CLI) as Gusset's agent, signed in with the user's Google account.

Gusset runs ``agy acp`` and is its Agent Client Protocol client (JSON-RPC over stdio): ``initialize``, then
``session/new`` (or ``session/load`` to resume) with Gusset's MCP server and Gusset's system prompt appended to
Antigravity's, then one ``session/prompt`` per message. The process stays between turns. ``agy`` asks its client
before every command, edit or MCP call (``session/request_permission``): Gusset allows only its own MCP server's
tools (``call_mcp_tool`` on "gusset") and, for a task agent, web search; it refuses the rest, and it offers no file
system or terminal of its own. Its working folder is a scratch folder in the project's ``.gusset``, so even a file
Antigravity writes without asking never lands in the project.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse

from .backends import Driver, Launch, Process, join_session, maker_servers, mcp_env, prompt_text, scrubbed_env
from .cli import CliStatus, ModelOption
from .stream import AgentEvent

NAME = "antigravity"
ENV_CLI = "GUSSET_ANTIGRAVITY"  # override the CLI (tests point it at a mock)
STRIPPED_ENV = ("GEMINI_API_KEY", "GOOGLE_API_KEY", "GOOGLE_GEMINI_BASE_URL", "AGY_ADC_AUTH")
INSTALL_URL = "https://antigravity.google/docs/getting-started"
PROTOCOL_VERSION = 1
WEB_TOOLS = frozenset({"search_web", "web_search", "read_url_content", "read_url"})  # a task agent's web research
RESULT_CHARS = 4000  # of a tool's output Antigravity keeps in a file, read for the panel's tool detail


def cli_command() -> list[str] | None:
    override = os.environ.get(ENV_CLI)
    if override:
        if override.endswith(".py"):
            return [sys.executable, override]
        found = shutil.which(override)
        return [found] if found else None
    found = shutil.which("agy")
    if found:
        return [found]
    home = Path.home()
    places = ([home / "AppData/Local/Programs/agy/agy.exe", home / ".local/bin/agy.exe"] if sys.platform == "win32"
              else [home / ".local/bin/agy", Path("/usr/local/bin/agy"), Path("/opt/homebrew/bin/agy")])
    return next(([str(p)] for p in places if p.is_file()), None)


def _run(cmd: list[str], timeout: float) -> subprocess.CompletedProcess | None:
    try:
        return subprocess.run(cmd, capture_output=True, encoding="utf-8", errors="replace", timeout=timeout,
                              env=scrubbed_env(STRIPPED_ENV), stdin=subprocess.DEVNULL,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.TimeoutExpired):
        return None


def parse_models(text: str) -> tuple[ModelOption, ...]:
    """``agy models``: one model per line, its id and name split by a tab (each id has its thinking level in it)."""
    out: dict[str, ModelOption] = {}
    for line in text.splitlines():
        slug, sep, name = line.partition("\t")
        slug, name = slug.strip(), name.strip()
        if sep and slug and " " not in slug:
            out.setdefault(slug, ModelOption(slug, name or slug))
    return tuple(out.values())


def check_cli(timeout: float = 30.0) -> CliStatus:
    cmd = cli_command()
    if cmd is None:
        return CliStatus(False, "Antigravity CLI not found. Install it, then run `agy login`.")
    proc = _run([*cmd, "login", "--status"], timeout)
    if proc is None:
        return CliStatus(False, "Could not run the Antigravity CLI.", cmd)
    if proc.returncode != 0:
        return CliStatus(False, "Antigravity is not signed in. Run `agy login` in a terminal.", cmd,
                         {"status": (proc.stdout + proc.stderr).strip()[-300:]})
    listed = _run([*cmd, "models"], timeout)
    models = parse_models(listed.stdout) if listed is not None and listed.returncode == 0 else ()
    return CliStatus(True, "Antigravity · Google account", cmd, {"status": "signed in"}, models)


def setup_help(status: CliStatus) -> dict[str, Any]:
    terminal = "PowerShell" if sys.platform == "win32" else "a terminal"
    sign_in = {"text": f"Sign in: in {terminal}, run this and sign in with your Google account.",
               "command": "agy login"}
    links = [("Antigravity CLI", INSTALL_URL)]
    note = "Gusset never asks for a Gemini API key: Antigravity runs on your own Google account."
    recheck = {"text": "Then click Check again.", "command": None}
    if status.command is None:
        return {"state": "missing", "title": "Antigravity is not installed",
                "steps": [{"text": "Install the Antigravity CLI (its page says how for your system).", "command": None},
                          sign_in, recheck], "links": links, "note": note}
    if not status.ok:
        return {"state": "signed_out", "title": "Antigravity is not signed in", "steps": [sign_in, recheck],
                "links": links, "note": note}
    return {"state": "ok", "title": status.message, "steps": [], "links": [], "note": ""}


def mcp_servers(launch: Launch) -> list[dict[str, Any]]:
    """Gusset's MCP server for ``session/new``: sent on the process's stdin, so the control token never reaches a
    command line."""
    from ..runtime import module_command

    command, *args = module_command("gusset.agent.mcp_server")
    env = mcp_env(launch, NAME)
    makers = [{"type": "http", "name": m["name"], "url": m["url"], "headers": []} for m in maker_servers(launch, NAME)]
    return [{"name": "gusset", "command": command, "args": args,
             "env": [{"name": k, "value": v} for k, v in env.items()]}, *makers]


def workspace(launch: Launch) -> Path:
    """Antigravity's working folder: a scratch folder per agent, never the project."""
    path = launch.cache / "agents" / NAME / ("dispatcher" if launch.dispatcher else "task")
    path.mkdir(parents=True, exist_ok=True)
    return path


def allowed(tool: dict[str, Any], dispatcher: bool, makers: list[dict[str, Any]] | None = None) -> bool:
    """Whether Gusset lets Antigravity run a tool call it asked about: Gusset's MCP tools, and a task agent's web
    search and makers' MCP servers (``makers``, ``backends.maker_servers``) but the tools each maker denies."""
    raw = tool.get("rawInput") if isinstance(tool.get("rawInput"), dict) else {}
    name = str(tool.get("name") or "")
    if name == "call_mcp_tool":
        server = raw.get("ServerName")
        if server == "gusset":
            return True
        m = next((m for m in makers or [] if m["name"] == server), None)
        return not dispatcher and m is not None and raw.get("ToolName") not in (m.get("deny") or [])
    return not dispatcher and name in WEB_TOOLS


def _tool_name(tool: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    raw = tool.get("rawInput") if isinstance(tool.get("rawInput"), dict) else {}
    if tool.get("name") == "call_mcp_tool":
        args = raw.get("Arguments") if isinstance(raw.get("Arguments"), dict) else {}
        return f"mcp__{raw.get('ServerName') or '?'}__{raw.get('ToolName') or '?'}", args
    return str(tool.get("name") or tool.get("title") or "tool"), raw


def _content_text(content: Any) -> str:
    """A tool call's output: its text, or the file Antigravity keeps it in (its own ``brain`` folder)."""
    parts = []
    for block in content if isinstance(content, list) else []:
        inner = block.get("content") if isinstance(block, dict) else None
        if not isinstance(inner, dict):
            continue
        if inner.get("type") == "text":
            parts.append(str(inner.get("text") or ""))
        elif inner.get("type") == "resource_link":
            parts.append(_read_link(str(inner.get("uri") or "")))
    return "\n".join(p for p in parts if p)


def _read_link(uri: str) -> str:
    url = urlparse(uri)
    if url.scheme != "file":
        return uri
    path = Path(unquote(url.path.lstrip("/") if sys.platform == "win32" else url.path))
    try:
        with path.open("r", encoding="utf-8", errors="replace") as fh:
            return fh.read(RESULT_CHARS)
    except OSError:
        return uri


class AcpDriver(Driver):
    """An ACP client for one ``agy acp`` process: its session, its turns, its permission requests."""

    def __init__(self, launch: Launch, prompt: str):
        super().__init__(multi_turn=True, needs_input=True)
        self.launch = launch
        self.prompt = prompt
        self.dispatcher = launch.dispatcher
        self.session: str | None = None  # the ACP session, once new or load answered
        self.resume = launch.session_id
        self.loading = False  # session/load replays the history: not shown again
        self.pending: str | None = None  # a message sent before the session was ready
        self.turn: int | None = None  # the running session/prompt's request id
        self.started = 0.0
        self._next = 0
        self._calls: dict[int, str] = {}  # request id -> method
        self.text = ""  # this turn's reply so far
        self.message_open = False
        self._message_text = ""
        self.tools: dict[str, bool] = {}  # tool call id -> its result shown

    # ------------------------------------------------------------- requests
    def _request(self, method: str, params: dict[str, Any]) -> bytes:
        self._next += 1
        self._calls[self._next] = method
        return _line({"jsonrpc": "2.0", "id": self._next, "method": method, "params": params})

    def start(self) -> bytes:
        return self._request("initialize", {
            "protocolVersion": PROTOCOL_VERSION,
            "clientCapabilities": {"fs": {"readTextFile": False, "writeTextFile": False}, "terminal": False},
            "clientInfo": {"name": "gusset", "title": "Gusset", "version": _version()},
        })

    def _open_session(self) -> bytes:
        params = {"cwd": str(workspace(self.launch)), "mcpServers": mcp_servers(self.launch),
                  "_meta": {"antigravity": {"systemPrompt": {"append": self.prompt}}}}
        if self.resume:
            self.loading = True
            return self._request("session/load", {**params, "sessionId": self.resume})
        return self._request("session/new", params)

    def _prompt(self, text: str) -> bytes:
        assert self.session is not None
        self.text, self.message_open, self.started = "", False, time.monotonic()
        out = self._request("session/prompt", {"sessionId": self.session, "prompt": [{"type": "text", "text": text}]})
        self.turn = self._next
        return out

    def message(self, text: str) -> bytes:
        if self.session is None:
            self.pending = text  # sent once the session is open
            return b""
        return self._prompt(text)

    # ----------------------------------------------------------------- input
    def feed(self, line: str) -> tuple[list[AgentEvent], bytes]:
        line = line.strip()
        if not line:
            return [], b""
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            return [AgentEvent("error", text=line)], b""
        if not isinstance(msg, dict):
            return [], b""
        if "method" in msg and "id" in msg:
            return [], self._answer(msg)
        if "method" in msg:
            if msg["method"] == "session/update" and not self.loading:
                return self._update((msg.get("params") or {}).get("update") or {}), b""
            return [], b""
        if "id" in msg:
            return self._response(msg)
        return [], b""

    def _answer(self, msg: dict[str, Any]) -> bytes:
        """A request from Antigravity: a permission is Gusset's decision; it gets no file system or terminal."""
        if msg.get("method") == "session/request_permission":
            params = msg.get("params") or {}
            tool = params.get("toolCall") or {}
            want = "allow_once" if allowed(tool, self.dispatcher, maker_servers(self.launch, NAME)) else "reject_once"
            options = [o for o in params.get("options") or [] if isinstance(o, dict)]
            pick = next((o for o in options if o.get("kind") == want), None)
            if pick is None and want == "reject_once":
                pick = next((o for o in options if str(o.get("kind", "")).startswith("reject")), None)
            outcome = ({"outcome": "selected", "optionId": pick["optionId"]} if pick is not None
                       else {"outcome": "cancelled"})
            return _line({"jsonrpc": "2.0", "id": msg["id"], "result": {"outcome": outcome}})
        return _line({"jsonrpc": "2.0", "id": msg["id"],
                      "error": {"code": -32601, "message": f"Gusset does not offer {msg.get('method')}"}})

    def _response(self, msg: dict[str, Any]) -> tuple[list[AgentEvent], bytes]:
        method = self._calls.pop(msg["id"], None) if isinstance(msg.get("id"), int) else None
        error = msg.get("error")
        result = msg.get("result") if isinstance(msg.get("result"), dict) else {}
        if method == "initialize":
            if error:
                return self._fail(f"Antigravity did not start: {_error_text(error)}"), b""
            caps = result.get("agentCapabilities") or {}
            if self.resume and not caps.get("loadSession"):
                self.resume = None
            return [], self._open_session()
        if method in ("session/new", "session/load"):
            self.loading = False
            if error and method == "session/load":
                self.resume = None  # its conversation is gone: a new one
                return [], self._open_session()
            if error:
                return self._fail(f"Antigravity could not open a session: {_error_text(error)}"), b""
            self.session = result.get("sessionId") or self.resume
            models = result.get("models") or {}
            events = [AgentEvent("init", data={"session_id": join_session(NAME, self.session),
                                               "model": self.launch.model or models.get("currentModelId"),
                                               "agent": "Antigravity", "mcp_servers": [], "tools": []})]
            out = b""
            if self.launch.model and self.launch.model != models.get("currentModelId"):
                out += self._request("session/set_model", {"sessionId": self.session, "modelId": self.launch.model})
            if self.pending is not None:
                text, self.pending = self.pending, None
                out += self._prompt(text)
            return events, out
        if method == "session/prompt":
            self.turn = None
            events = self._close_message()
            if error:
                return events + [AgentEvent("result", text=_error_text(error), data={
                    "is_error": True, "subtype": "error", "session_id": join_session(NAME, self.session)})], b""
            stop = result.get("stopReason") or "end_turn"
            failed = stop in ("refusal",)
            text = self.text if not failed else "Antigravity refused this request."
            return events + [AgentEvent("result", text=text, data={
                "is_error": failed, "subtype": stop, "session_id": join_session(NAME, self.session),
                "duration_ms": int((time.monotonic() - self.started) * 1000), "num_turns": 1})], b""
        return [], b""

    def _fail(self, text: str) -> list[AgentEvent]:
        self.failure = text
        if self.pending is None and self.turn is None:
            return []
        self.pending = None
        return [AgentEvent("result", text=text, data={"is_error": True, "subtype": "error", "session_id": None})]

    # --------------------------------------------------------------- updates
    def _close_message(self) -> list[AgentEvent]:
        if not self.message_open:
            return []
        self.message_open = False
        return [AgentEvent("text", text=self._message_text)]

    def _update(self, update: dict[str, Any]) -> list[AgentEvent]:
        kind = update.get("sessionUpdate")
        if kind == "agent_message_chunk":
            content = update.get("content") or {}
            text = str(content.get("text") or "") if content.get("type") == "text" else ""
            if not text:
                return []
            out = []
            if not self.message_open:
                self.message_open, self._message_text = True, ""
                out.append(AgentEvent("message_start"))
            self._message_text += text
            self.text += text
            out.append(AgentEvent("text_delta", text=text))
            return out
        if kind in ("tool_call", "tool_call_update"):
            out = self._close_message()
            tid = str(update.get("toolCallId") or "")
            if tid and tid not in self.tools:
                self.tools[tid] = False
                name, args = _tool_name(update)
                out.append(AgentEvent("tool_use", text=name, data={"id": tid, "input": args}))
            status = update.get("status")
            if tid and status in ("completed", "failed") and not self.tools.get(tid):
                self.tools[tid] = True
                out.append(AgentEvent("tool_result", text=_content_text(update.get("content")),
                                      data={"id": tid, "is_error": status == "failed"}))
            return out
        return []


def _line(obj: dict[str, Any]) -> bytes:
    return (json.dumps(obj, ensure_ascii=False) + "\n").encode("utf-8")


def _error_text(error: Any) -> str:
    if isinstance(error, dict):
        return str(error.get("message") or error)
    return str(error)


def _version() -> str:
    from .. import __version__

    return __version__


class AntigravityBackend:
    name = NAME
    label = "Antigravity"

    def command(self) -> list[str] | None:
        return cli_command()

    def check(self) -> CliStatus:
        return check_cli()

    def setup_help(self, status: CliStatus) -> dict[str, Any]:
        return setup_help(status)

    def launch(self, launch: Launch) -> Process | None:
        cmd = cli_command()
        if cmd is None:
            return None
        driver = AcpDriver(launch, prompt_text(NAME, launch.dispatcher))
        return Process([*cmd, "acp"], workspace(launch), scrubbed_env(STRIPPED_ENV), driver)

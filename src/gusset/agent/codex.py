"""Codex (OpenAI's ``codex`` CLI) as Gusset's agent, signed in with the user's ChatGPT plan.

Each turn is one ``codex exec --json`` process (``exec resume <thread>`` after the first): the message goes to its
stdin, its JSONL events become Gusset's ``AgentEvent``s. Codex gets Gusset's MCP server and nothing else of its own:
no shell (``--disable shell_tool``), a read-only sandbox, no approvals, none of the user's ``config.toml`` (its MCP
servers, profiles); web search only for a task agent. Gusset's system prompt goes in as Codex's developer
instructions on the first turn (in the first message on Windows, whose command line holds at most 32,767 characters),
and the thread keeps it.

The control channel's address and token reach Gusset's MCP server through Codex's ``env_vars`` (names only on the
command line, the values from Codex's own environment).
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

from .backends import Driver, Launch, Process, join_session, maker_servers, mcp_env, prompt_text, scrubbed_env
from .cli import CliStatus, ModelOption
from .stream import AgentEvent

NAME = "codex"
ENV_CLI = "GUSSET_CODEX"  # override the CLI (tests point it at a mock)
STRIPPED_ENV = ("OPENAI_API_KEY", "CODEX_API_KEY", "OPENAI_BASE_URL")
INSTALL_URL = "https://developers.openai.com/codex/cli"
# the control channel: forwarded by name to Gusset's MCP server, never written on the command line
FORWARDED = ("GUSSET_CONTROL", "GUSSET_CONTROL_TOKEN", "GUSSET_SETTINGS", "GUSSET_NO_NETWORK", "XDG_CONFIG_HOME",
             "XDG_CACHE_HOME", "XDG_DATA_HOME", "APPDATA", "LOCALAPPDATA", "USERPROFILE", "SYSTEMROOT", "TEMP", "TMP")
PROMPT_ARG_MAX = 24000  # a longer developer_instructions goes in the first message (Windows' command line)
TOOL_TIMEOUT_S = 3600  # Gusset's tools can build for minutes (Codex's own default is a minute)


def cli_command() -> list[str] | None:
    override = os.environ.get(ENV_CLI)
    if override:
        if override.endswith(".py"):
            return [sys.executable, override]
        found = shutil.which(override)
        return [found] if found else None
    found = shutil.which("codex")
    if found:
        return [found]
    home = Path.home()
    if sys.platform == "win32":
        appdata = Path(os.environ.get("APPDATA") or home / "AppData" / "Roaming")
        places = [appdata / "npm" / "codex.cmd", home / ".local/bin/codex.exe"]
    else:
        places = [home / ".local/bin/codex", home / ".npm-global/bin/codex", Path("/usr/local/bin/codex"),
                  Path("/opt/homebrew/bin/codex")]
    return next(([str(p)] for p in places if p.is_file()), None)


def _run(cmd: list[str], timeout: float) -> subprocess.CompletedProcess | None:
    try:
        return subprocess.run(cmd, capture_output=True, encoding="utf-8", errors="replace", timeout=timeout,
                              env=scrubbed_env(STRIPPED_ENV), stdin=subprocess.DEVNULL,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.TimeoutExpired):
        return None


def discover_models(cmd: list[str], timeout: float = 15.0) -> tuple[ModelOption, ...]:
    """The models Codex lists for the user's plan, with each one's reasoning efforts (``codex debug models``)."""
    proc = _run([*cmd, "debug", "models"], timeout)
    if proc is None or proc.returncode != 0:
        return ()
    try:
        data = json.loads(proc.stdout)
    except json.JSONDecodeError:
        return ()
    return parse_models(data)


def parse_models(data: Any) -> tuple[ModelOption, ...]:
    out: dict[str, ModelOption] = {}
    for m in (data.get("models") if isinstance(data, dict) else None) or []:
        if not isinstance(m, dict) or m.get("visibility", "list") != "list":
            continue
        slug = m.get("slug")
        if not isinstance(slug, str) or not slug:
            continue
        levels = tuple(dict.fromkeys(
            lv.get("effort") for lv in m.get("supported_reasoning_levels") or []
            if isinstance(lv, dict) and isinstance(lv.get("effort"), str) and lv.get("effort")))
        name = m.get("display_name")
        out.setdefault(slug, ModelOption(slug, name if isinstance(name, str) and name else slug, levels))
    return tuple(out.values())


def check_cli(timeout: float = 30.0) -> CliStatus:
    cmd = cli_command()
    if cmd is None:
        return CliStatus(False, "Codex CLI not found. Install Codex, then run `codex login`.")
    proc = _run([*cmd, "login", "status"], timeout)
    if proc is None:
        return CliStatus(False, "Could not run the Codex CLI.", cmd)
    words = (proc.stdout + proc.stderr).strip()
    if proc.returncode != 0 or "not logged in" in words.lower():
        return CliStatus(False, "Codex is not signed in. Run `codex login` in a terminal.", cmd, {"status": words})
    method = "chatgpt" if "chatgpt" in words.lower() else "api key" if "api key" in words.lower() else "other"
    info = {"status": words.splitlines()[-1] if words else "", "authMethod": method}
    models = discover_models(cmd)
    if method != "chatgpt":
        return CliStatus(True, "Codex signed in without ChatGPT; Gusset expects a ChatGPT plan login.", cmd, info,
                         models)
    return CliStatus(True, "Codex · ChatGPT plan", cmd, info, models)


def setup_help(status: CliStatus) -> dict[str, Any]:
    terminal = "PowerShell" if sys.platform == "win32" else "a terminal"
    sign_in = {"text": f"Sign in: in {terminal}, run this and sign in with your ChatGPT account.",
               "command": "codex login"}
    links = [("Codex CLI", INSTALL_URL)]
    note = "Gusset never asks for an OpenAI API key: Codex runs on your own ChatGPT plan."
    recheck = {"text": "Then click Check again.", "command": None}
    if status.command is None:
        return {"state": "missing", "title": "Codex is not installed",
                "steps": [{"text": f"Install Codex: in {terminal}, run", "command": "npm install -g @openai/codex"},
                          sign_in, recheck], "links": links, "note": note}
    if not status.ok:
        return {"state": "signed_out", "title": "Codex is not signed in", "steps": [sign_in, recheck],
                "links": links, "note": note}
    if (status.info or {}).get("authMethod") != "chatgpt":
        return {"state": "other_login", "title": "Codex is signed in without ChatGPT",
                "steps": [{"text": "Gusset is meant for a ChatGPT plan login. To switch, run",
                           "command": "codex login"}], "links": links, "note": note}
    return {"state": "ok", "title": status.message, "steps": [], "links": [], "note": ""}


def toml(value: Any) -> str:
    """A ``-c`` value: TOML (JSON's strings, arrays and numbers are TOML's too; a table is inline)."""
    if isinstance(value, dict):
        return "{" + ", ".join(f"{json.dumps(k)} = {toml(v)}" for k, v in value.items()) + "}"
    return json.dumps(value, ensure_ascii=False)


def exec_args(launch: Launch, prompt: str | None) -> list[str]:
    """``codex exec`` arguments for one turn (``prompt``: the developer instructions of a new thread)."""
    from ..runtime import module_command

    env = mcp_env(launch, NAME)
    command, *args = module_command("gusset.agent.mcp_server")
    table = {k: v for k, v in env.items() if k not in FORWARDED}
    server = {
        "command": command, "args": args, "env": table, "env_vars": [k for k in FORWARDED if k in env or k in os.environ],
        "startup_timeout_sec": 60, "tool_timeout_sec": TOOL_TIMEOUT_S, "default_tools_approval_mode": "approve",
    }
    out = ["exec"]
    if launch.session_id:
        out += ["resume", launch.session_id]
    out += ["--json", "--skip-git-repo-check", "--ignore-user-config", "--disable", "shell_tool",
            "-c", 'sandbox_mode="read-only"', "-c", 'approval_policy="never"',
            "-c", f"web_search={toml('disabled' if launch.dispatcher else 'live')}"]
    for key, value in server.items():
        out += ["-c", f"mcp_servers.gusset.{key}={toml(value)}"]
    # the makers' MCP servers the user set up in Codex and reaches by MCP (a task agent's): Codex signs in as for the user
    for m in maker_servers(launch, NAME):
        out += ["-c", f"mcp_servers.{m['name']}.url={toml(m['url'])}",
                "-c", f'mcp_servers.{m["name"]}.default_tools_approval_mode="approve"']
        if m.get("deny"):
            out += ["-c", f"mcp_servers.{m['name']}.disabled_tools={toml(list(m['deny']))}"]
    if launch.model:
        out += ["-m", launch.model]
    if launch.effort:
        out += ["-c", f"model_reasoning_effort={toml(launch.effort)}"]
    if prompt:
        out += ["-c", f"developer_instructions={toml(prompt)}"]
    return [*out, "-"]


class CodexDriver(Driver):
    """``codex exec --json`` events -> ``AgentEvent``s; one turn per process."""

    def __init__(self, prefix: str = "", model: str | None = None):
        super().__init__(multi_turn=False)
        self.model = model
        self.prefix = prefix  # the system prompt, sent with the first message when it is too long for the command line
        self.thread: str | None = None
        self.started = time.monotonic()
        self.last_text = ""
        self.tools: set[str] = set()

    def message(self, text: str) -> bytes:
        if self.prefix:
            text = f"<gusset-instructions>\n{self.prefix}\n</gusset-instructions>\n\n{text}"
        return text.encode("utf-8")

    def _session(self) -> str | None:
        return join_session(NAME, self.thread)

    def feed(self, line: str) -> tuple[list[AgentEvent], bytes]:
        line = line.strip()
        if not line:
            return [], b""
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            return [AgentEvent("error", text=line)], b""
        return (self.parse(obj) if isinstance(obj, dict) else []), b""

    def parse(self, obj: dict[str, Any]) -> list[AgentEvent]:
        kind = obj.get("type")
        if kind == "thread.started":
            self.thread = obj.get("thread_id") or self.thread
            return [AgentEvent("init", data={"session_id": self._session(), "model": self.model, "agent": "Codex",
                                             "mcp_servers": [], "tools": []})]
        if kind in ("item.started", "item.completed", "item.updated"):
            return self._item(obj.get("item") or {}, kind == "item.completed")
        if kind == "turn.completed":
            return [AgentEvent("result", text=self.last_text, data={
                "is_error": False, "subtype": "success", "session_id": self._session(),
                "duration_ms": int((time.monotonic() - self.started) * 1000), "num_turns": 1})]
        if kind == "turn.failed":
            message = str((obj.get("error") or {}).get("message") or self.failure or "Codex's turn failed.")
            return [AgentEvent("result", text=message, data={"is_error": True, "subtype": "turn_failed",
                                                             "session_id": self._session()})]
        if kind == "error":
            self.failure = str(obj.get("message") or "")
        return []

    def _item(self, item: dict[str, Any], done: bool) -> list[AgentEvent]:
        itype, iid = item.get("type"), str(item.get("id") or "")
        out: list[AgentEvent] = []
        if itype == "agent_message":
            if done and (text := str(item.get("text") or "")):
                self.last_text = text
                out += [AgentEvent("message_start"), AgentEvent("text", text=text)]
            return out
        tool = {"mcp_tool_call": None, "web_search": "WebSearch", "command_execution": "Bash",
                "file_change": "Edit"}
        if itype not in tool:
            return out
        if iid not in self.tools:
            self.tools.add(iid)
            if itype == "mcp_tool_call":
                name = f"mcp__{item.get('server') or 'gusset'}__{item.get('tool') or '?'}"
                args = item.get("arguments") if isinstance(item.get("arguments"), dict) else {}
            elif itype == "web_search":
                name, args = "WebSearch", {"query": item.get("query") or ""}
            elif itype == "command_execution":
                name, args = "Bash", {"command": item.get("command") or ""}
            else:
                name, args = "Edit", {}
            out.append(AgentEvent("tool_use", text=name, data={"id": iid, "input": args}))
        if done:
            text, error = _item_result(item)
            out.append(AgentEvent("tool_result", text=text, data={"id": iid, "is_error": error}))
        return out


def _item_result(item: dict[str, Any]) -> tuple[str, bool]:
    if item.get("type") == "mcp_tool_call":
        err = item.get("error")
        if err:
            return str(err.get("message") if isinstance(err, dict) else err), True
        result = item.get("result") or {}
        parts = [c.get("text", "") if c.get("type") == "text" else f"[{c.get('type')}]"
                 for c in result.get("content") or [] if isinstance(c, dict)]
        return "\n".join(parts), bool(result.get("isError") or result.get("is_error")) or item.get("status") == "failed"
    if item.get("type") == "web_search":
        return str(item.get("query") or ""), False
    if item.get("type") == "command_execution":
        return str(item.get("aggregated_output") or ""), item.get("status") != "completed"
    return "", item.get("status") == "failed"


class CodexBackend:
    name = NAME
    label = "Codex"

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
        prompt = None if launch.session_id else prompt_text(NAME, launch.dispatcher)
        inline = prompt is not None and (sys.platform != "win32" or len(prompt) <= PROMPT_ARG_MAX)
        args = exec_args(launch, prompt if inline else None)
        env = {**scrubbed_env(STRIPPED_ENV), **{k: v for k, v in mcp_env(launch, NAME).items() if k in FORWARDED}}
        return Process([*cmd, *args], launch.project_root, env, CodexDriver("" if inline else (prompt or ""), launch.model))

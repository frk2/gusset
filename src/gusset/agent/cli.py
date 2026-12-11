"""Find and drive the user's ``claude`` CLI (their Claude Code subscription).

Gusset never sets or asks for ``ANTHROPIC_API_KEY``. It removes that variable
from the CLI's environment, so the CLI uses the user's signed-in Claude Code
login rather than API billing.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..skills import BUILTIN_PLUGIN, agent_plugin_dir
from .prompt import DISPATCHER_PROMPT, SYSTEM_PROMPT

# Gusset's built-in skills (gusset:gusset-task), a Claude Code plugin loaded with --plugin-dir for each turn; with the
# user's own skills (skills.py) the one --plugin-dir is a folder of both plugins (agent_plugin_dir)
PLUGIN_DIR = BUILTIN_PLUGIN

ENV_CLI = "GUSSET_CLAUDE"  # override the CLI (tests point it at a mock)
STRIPPED_ENV = ("ANTHROPIC_API_KEY",)
INSTALL_HINT = "Install Claude Code (https://claude.com/claude-code), then run `claude auth login`."
CLAUDE_CODE_URL = "https://claude.com/claude-code"
SETUP_DOCS_URL = "https://docs.claude.com/en/docs/claude-code/setup"
PLANS_URL = "https://claude.com/pricing"


@dataclass(frozen=True)
class ModelOption:
    value: str
    label: str
    effort_levels: tuple[str, ...] = ()


@dataclass
class CliStatus:
    ok: bool
    message: str
    command: list[str] | None = None
    info: dict[str, Any] | None = None
    models: tuple[ModelOption, ...] = ()


def cli_command() -> list[str] | None:
    """The command that runs the CLI, or None when it is not installed."""
    override = os.environ.get(ENV_CLI)
    if override:
        if override.endswith(".py"):
            return [sys.executable, override]
        found = shutil.which(override)
        return [found] if found else None
    found = shutil.which("claude")
    if found:
        return [found]
    for candidate in _install_locations():
        if candidate.is_file():
            return [str(candidate)]
    return None


def _install_locations() -> list[Path]:
    """Where Claude Code's installers put the CLI, for an app started from a launcher whose
    PATH does not have it (or that started before it was installed)."""
    home = Path.home()
    if sys.platform == "win32":
        appdata = Path(os.environ.get("APPDATA") or home / "AppData" / "Roaming")
        return [home / ".local/bin/claude.exe", appdata / "npm" / "claude.cmd", home / ".claude/local/claude.exe"]
    return [home / ".local/bin/claude", home / ".claude/local/claude", home / ".npm-global/bin/claude",
            Path("/usr/local/bin/claude")]


def cli_env(extra: dict[str, str] | None = None) -> dict[str, str]:
    """The CLI's environment: the user's own (an installed build's library paths removed), without
    ``ANTHROPIC_API_KEY``."""
    from ..runtime import external_env

    env = {k: v for k, v in external_env().items() if k not in STRIPPED_ENV}
    env.update(extra or {})
    return env


def discover_models(cmd: list[str], timeout: float = 8.0) -> tuple[ModelOption, ...]:
    """Ask the CLI's stream-json control channel for its model picker data, without sending a prompt."""
    request = {"type": "control_request", "request_id": "gusset-models",
               "request": {"subtype": "initialize"}}
    try:
        proc = subprocess.run(
            [*cmd, "-p", "--input-format", "stream-json", "--output-format", "stream-json", "--verbose",
             "--safe-mode", "--strict-mcp-config", "--mcp-config", '{"mcpServers":{}}',
             "--tools", "", "--no-session-persistence"],
            input=json.dumps(request) + "\n",
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            env=cli_env(),
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.TimeoutExpired):
        return ()
    if proc.returncode != 0:
        return ()
    for line in proc.stdout.splitlines():
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(event, dict) or event.get("type") != "control_response":
            continue
        response = event.get("response")
        if not isinstance(response, dict) or response.get("request_id") != request["request_id"]:
            continue
        data = response.get("response")
        models = data.get("models") if response.get("subtype") == "success" and isinstance(data, dict) else None
        if not isinstance(models, list):
            return ()
        options: dict[str, ModelOption] = {}
        for model in models:
            if not isinstance(model, dict) or not isinstance(value := model.get("value"), str) or not value:
                continue
            label = model.get("displayName")
            levels = model.get("supportedEffortLevels")
            effort = (
                tuple(dict.fromkeys(level for level in levels if isinstance(level, str) and level))
                if isinstance(levels, list) and model.get("supportsEffort") is not False else ()
            )
            options.setdefault(value, ModelOption(value, label if isinstance(label, str) and label else value, effort))
        return tuple(options.values())
    return ()


def check_cli(timeout: float = 30.0) -> CliStatus:
    """Is the CLI installed and signed in? Never raises."""
    cmd = cli_command()
    if cmd is None:
        return CliStatus(False, f"Claude Code CLI not found. {INSTALL_HINT}")
    try:
        proc = subprocess.run(
            [*cmd, "auth", "status", "--json"],
            capture_output=True,
            encoding="utf-8",  # the CLI writes UTF-8; text=True would read the locale's code page (cp1252 on Windows)
            errors="replace",
            timeout=timeout,
            env=cli_env(),
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return CliStatus(False, f"Could not run the Claude Code CLI: {exc}", cmd)
    try:
        info = json.loads(proc.stdout)
    except json.JSONDecodeError:
        return CliStatus(False, f"Claude Code CLI did not report its sign-in status. {INSTALL_HINT}", cmd)
    if not info.get("loggedIn"):
        return CliStatus(False, "Claude Code is not signed in. Run `claude auth login` in a terminal.", cmd, info)
    plan = info.get("subscriptionType") or info.get("authMethod") or "signed in"
    method = info.get("authMethod")
    models = discover_models(cmd)
    if method and method != "claude.ai":
        msg = f"Claude Code signed in with {method}; Gusset expects a Claude subscription login."
        return CliStatus(True, msg, cmd, info, models)
    return CliStatus(True, f"Claude Code · {plan} subscription", cmd, info, models)


def setup_help(status: CliStatus) -> dict[str, Any]:
    """What to show when the agent cannot run: the problem, the steps (each a sentence and maybe a
    command to type) and the links (shown as their URL; the app opens them in the user's browser).
    Gusset never asks for, reads or stores an API key: the agent is the user's own Claude
    subscription through the CLI."""
    if sys.platform == "win32":
        terminal, install = "PowerShell", "irm https://claude.ai/install.ps1 | iex"
    else:
        terminal, install = "a terminal", "curl -fsSL https://claude.ai/install.sh | bash"
    sign_in = {"text": f"Sign in: in {terminal}, run this and sign in with your Claude account "
                       "(a Pro, Max, Team or Enterprise plan).", "command": "claude auth login"}
    links = [("Claude Code", CLAUDE_CODE_URL), ("Install and sign-in guide", SETUP_DOCS_URL),
             ("Claude plans", PLANS_URL)]
    note = ("The rest of Gusset works without it: open, build, check and edit projects, the catalog and "
            "the McMaster browser. Gusset never asks for an API key.")
    recheck = {"text": "Then click Check again.", "command": None}
    if status.command is None:
        return {"state": "missing", "title": "Claude Code is not installed",
                "steps": [{"text": f"Install Claude Code: open {terminal} and run", "command": install}, sign_in,
                          recheck], "links": links, "note": note}
    if not status.ok:
        return {"state": "signed_out", "title": "Claude Code is not signed in", "steps": [sign_in, recheck],
                "links": links, "note": note}
    method = (status.info or {}).get("authMethod")
    if method and method != "claude.ai":
        return {"state": "other_login", "title": f"Claude Code is signed in with {method}",
                "steps": [{"text": "Gusset is meant for a Claude subscription login. To switch, run",
                           "command": "claude auth login"}],
                "links": links, "note": "Gusset never sets or passes ANTHROPIC_API_KEY to Claude Code."}
    return {"state": "ok", "title": status.message, "steps": [], "links": [], "note": ""}


def mcp_config(project_root: Path, control_env: dict[str, str], agent: str | None = None,
               makers: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """The ``--mcp-config`` the CLI loads: Gusset's MCP server, started by this Python or, in an
    installed build, by the build's own console executable (``runtime.module_command``). Its environment
    is a Gusset child's (``runtime.child_env``): from a checkout ``src`` is on ``PYTHONPATH``, so the server
    imports this Gusset even where Gusset is not installed in the environment (the CLI passes only this
    ``env`` and a few basics such as ``PATH`` to the server). ``agent`` ("dispatcher" or a task's id) tells the
    server which tools to offer and the app whose task each call is for. ``makers`` are the makers' MCP servers the
    user set up in Claude Code and reaches by MCP (``backends.maker_servers``), under the user's own names, so Claude
    Code signs in to them as it does for the user."""
    from ..makers.mcp import ENV_CLI
    from ..runtime import child_env, module_command
    from .control import ENV_AGENT

    command, *args = module_command("gusset.agent.mcp_server")
    servers: dict[str, Any] = {
        "gusset": {
            "type": "stdio",
            "command": command,
            "args": args,
            "env": {**child_env({}), "GUSSET_PROJECT": str(project_root), **control_env,
                    **({ENV_AGENT: agent} if agent else {}), ENV_CLI: "claude"},
        }
    }
    for m in makers or []:
        servers[m["name"]] = {"type": "http", "url": m["url"]}
    return {"mcpServers": servers}


def prompt_path(mcp_config_path: Path, dispatcher: bool = False) -> Path:
    """The file an agent's system prompt goes in, beside its ``--mcp-config`` (``write_prompt`` writes it)."""
    return mcp_config_path.with_name("dispatcher-prompt.md" if dispatcher else "agent-prompt.md")


def write_prompt(mcp_config_path: Path, dispatcher: bool = False) -> Path:
    """Write the agent's system prompt where ``turn_args`` points the CLI (``prompt_path``). It goes in a file, not on
    the command line: Windows' CreateProcess takes at most 32,767 characters, and the task agents' prompt alone is
    near that, so on Windows a task agent's CLI never started."""
    path = prompt_path(mcp_config_path, dispatcher)
    text = DISPATCHER_PROMPT if dispatcher else SYSTEM_PROMPT
    if not path.is_file() or path.read_text(encoding="utf-8") != text:
        path.write_text(text, encoding="utf-8", newline="\n")
    return path


def turn_args(
    mcp_config_path: Path, session_id: str | None, model: str | None = None, effort: str | None = None,
    dispatcher: bool = False, makers: list[dict[str, Any]] | None = None,
) -> list[str]:
    """Arguments for an agent's headless CLI process. Its messages go to stdin as stream-json lines
    (``user_message``), so the process can be started before the first one and can take several turns. The dispatcher
    gets its own system prompt and no WebSearch (a task agent researches). A task agent may call the makers' MCP
    servers in ``makers`` (``mcp_config``) but not the tools each maker's ``deny`` lists (accounts, orders). The
    system prompt is read from the file ``write_prompt`` writes beside the MCP config."""
    args = [
        "-p",
        "--input-format",
        "stream-json",
        "--output-format",
        "stream-json",
        "--verbose",
        "--include-partial-messages",
        "--mcp-config",
        str(mcp_config_path),
        "--strict-mcp-config",
        "--plugin-dir",
        str(agent_plugin_dir()),
        "--tools",  # no built-in tool but Skill (Gusset's own skills) and WebSearch (finding a maker's site)
        "Skill",
        *([] if dispatcher else ["WebSearch"]),
        "--allowedTools",
        "mcp__gusset",
        "Skill",
        *([] if dispatcher else ["WebSearch"]),
        *[f"mcp__{m['name']}" for m in makers or []],
        *(["--disallowedTools", *deny] if (deny := [f"mcp__{m['name']}__{t}" for m in makers or []
                                                     for t in m.get("deny") or []]) else []),
        "--permission-mode",
        "dontAsk",
        "--append-system-prompt-file",
        str(prompt_path(mcp_config_path, dispatcher)),
    ]
    if model:
        args += ["--model", model]
    if effort:
        args += ["--effort", effort]
    if session_id:
        args += ["--resume", session_id]
    return args


def user_message(text: str) -> bytes:
    """One user message for a process started with ``turn_args`` (stream-json input)."""
    line = {"type": "user", "message": {"role": "user", "content": text}}
    return (json.dumps(line, ensure_ascii=False) + "\n").encode("utf-8")


QUICK_EFFORT = "low"


def quick_effort(models: tuple[ModelOption, ...], model: str | None) -> str | None:
    """The main agent's effort when it routes quickly: low on the user's model, when the CLI reports that the model
    takes it (None otherwise: the user's own effort then applies). Measured on 2026-12-06: Opus at low effort reached
    start_task in ~3.3 s against ~5.4 s at its default effort; a smaller model was no faster (its brief is as long)."""
    option = next((m for m in models if m.value == (model or "default")), None)
    return QUICK_EFFORT if option is not None and QUICK_EFFORT in option.effort_levels else None

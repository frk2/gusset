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

from .prompt import SYSTEM_PROMPT

ENV_CLI = "GUSSET_CLAUDE"  # override the CLI (tests point it at a mock)
STRIPPED_ENV = ("ANTHROPIC_API_KEY",)
INSTALL_HINT = "Install Claude Code (https://claude.com/claude-code), then run `claude auth login`."


@dataclass
class CliStatus:
    ok: bool
    message: str
    command: list[str] | None = None
    info: dict[str, Any] | None = None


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
    home = Path.home()
    for candidate in (home / ".local/bin/claude", home / ".claude/local/claude"):
        if candidate.is_file():
            return [str(candidate)]
    return None


def cli_env(extra: dict[str, str] | None = None) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if k not in STRIPPED_ENV}
    env.update(extra or {})
    return env


def check_cli(timeout: float = 30.0) -> CliStatus:
    """Is the CLI installed and signed in? Never raises."""
    cmd = cli_command()
    if cmd is None:
        return CliStatus(False, f"Claude Code CLI not found. {INSTALL_HINT}")
    try:
        proc = subprocess.run(
            [*cmd, "auth", "status", "--json"],
            capture_output=True,
            text=True,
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
    if method and method != "claude.ai":
        msg = f"Claude Code signed in with {method}; Gusset expects a Claude subscription login."
        return CliStatus(True, msg, cmd, info)
    return CliStatus(True, f"Claude Code · {plan} subscription", cmd, info)


def mcp_config(project_root: Path, control_env: dict[str, str]) -> dict[str, Any]:
    return {
        "mcpServers": {
            "gusset": {
                "type": "stdio",
                "command": sys.executable,
                "args": ["-m", "gusset.agent.mcp_server"],
                "env": {"GUSSET_PROJECT": str(project_root), "PYTHONIOENCODING": "utf-8", **control_env},
            }
        }
    }


def turn_args(mcp_config_path: Path, session_id: str | None, model: str | None = None) -> list[str]:
    """Arguments for one headless turn; the prompt goes to stdin."""
    args = [
        "-p",
        "--output-format",
        "stream-json",
        "--verbose",
        "--include-partial-messages",
        "--mcp-config",
        str(mcp_config_path),
        "--strict-mcp-config",
        "--tools",
        "",
        "--allowedTools",
        "mcp__gusset",
        "--permission-mode",
        "dontAsk",
        "--append-system-prompt",
        SYSTEM_PROMPT,
    ]
    if model:
        args += ["--model", model]
    if session_id:
        args += ["--resume", session_id]
    return args

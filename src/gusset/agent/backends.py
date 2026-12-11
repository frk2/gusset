"""The agent CLIs Gusset drives: Claude Code (the default), Codex and Antigravity.

Each is the user's own CLI, signed in with their own subscription (Claude, ChatGPT, a Google account); Gusset never
sets, reads or asks for an API key and strips the providers' key variables from each CLI's environment. Every CLI
gets only Gusset's MCP tools (and, for a task agent, its web search and the makers' MCP servers the user set up in
that CLI and chose to reach by MCP: ``maker_servers``), the same system prompt and Gusset's skills.

A backend starts an agent's process (``launch``) and gives it a ``Driver``: what to write to the process's stdin and
how its stdout lines turn into Gusset's ``AgentEvent``s, so ``app.agent_session`` and the agent panel are the same
for every CLI. A session id is stored with its backend (``join_session``): Claude's as it is (as before), the others'
as ``"codex:<thread>"`` and ``"antigravity:<session>"``, so a task's conversation always resumes in the CLI it began in.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .stream import AgentEvent, parse_line

DEFAULT = "claude"
LABELS = {"claude": "Claude Code", "codex": "Codex", "antigravity": "Antigravity"}
NAMES = tuple(LABELS)
# no CLI gets any provider's API key: each runs on the user's own sign-in
PROVIDER_KEYS = ("ANTHROPIC_API_KEY", "OPENAI_API_KEY", "CODEX_API_KEY", "GEMINI_API_KEY", "GOOGLE_API_KEY")


def label(name: str) -> str:
    return LABELS.get(name, name)


def split_session(session_id: str | None) -> tuple[str, str | None]:
    """A stored session id's backend and the CLI's own id (``"codex:abc"`` -> ``("codex", "abc")``; Claude's ids have
    no prefix)."""
    if not session_id:
        return DEFAULT, None
    name, sep, raw = session_id.partition(":")
    if sep and name in LABELS and name != DEFAULT:
        return name, raw or None
    return DEFAULT, session_id


def join_session(name: str, raw: str | None) -> str | None:
    if not raw:
        return None
    return raw if name == DEFAULT else f"{name}:{raw}"


@dataclass
class Launch:
    """What an agent's process is for: the project, Gusset's control channel, which agent (``"dispatcher"`` or a task
    agent's id), the CLI's own session id to resume, and the user's model and effort (None: the CLI's default)."""

    project_root: Path
    control_env: dict[str, str]
    agent: str
    session_id: str | None = None
    model: str | None = None
    effort: str | None = None

    @property
    def dispatcher(self) -> bool:
        return self.agent == "dispatcher"

    @property
    def cache(self) -> Path:
        path = self.project_root / ".gusset"
        path.mkdir(parents=True, exist_ok=True)
        return path


@dataclass
class Process:
    """A process to start: its command, working folder and environment, and its driver."""

    command: list[str]
    cwd: Path
    env: dict[str, str]
    driver: Driver


@dataclass
class Driver:
    """One process's protocol. ``multi_turn``: it takes another message after a turn (else its input closes with the
    message and the next turn starts a new process; with ``needs_input`` it closes when the turn ends). ``start`` is written when the process starts; ``message`` encodes
    a user message; ``feed`` turns one stdout line into events and maybe bytes to write back (a protocol's answer)."""

    multi_turn: bool = True
    needs_input: bool = False  # its protocol writes to the CLI during a turn: its input closes after the turn
    failure: str = ""  # the CLI's own words when a turn failed without a result (shown with the exit code)
    extra: dict[str, Any] = field(default_factory=dict)

    def start(self) -> bytes:
        return b""

    def message(self, text: str) -> bytes:
        raise NotImplementedError

    def feed(self, line: str) -> tuple[list[AgentEvent], bytes]:
        raise NotImplementedError


class ClaudeDriver(Driver):
    """Claude Code's stream-json: one user message per line, events as they are (``stream.parse_line``)."""

    def message(self, text: str) -> bytes:
        from .cli import user_message

        return user_message(text)

    def feed(self, line: str) -> tuple[list[AgentEvent], bytes]:
        return parse_line(line), b""


class ClaudeBackend:
    name = "claude"
    label = LABELS["claude"]

    def command(self) -> list[str] | None:
        from .cli import cli_command

        return cli_command()

    def check(self):
        from .cli import check_cli

        return check_cli()

    def setup_help(self, status) -> dict[str, Any]:
        from .cli import setup_help

        return setup_help(status)

    def launch(self, launch: Launch) -> Process | None:
        from .cli import cli_command, cli_env, mcp_config, turn_args, write_prompt

        cmd = cli_command()
        if cmd is None:
            return None
        config_path = launch.cache / ("mcp.json" if launch.dispatcher else f"mcp-{launch.agent}.json")
        makers = maker_servers(launch, self.name)
        config_path.write_text(json.dumps(mcp_config(launch.project_root, launch.control_env, launch.agent, makers),
                                          indent=1), encoding="utf-8")
        write_prompt(config_path, dispatcher=launch.dispatcher)
        args = turn_args(config_path, launch.session_id, launch.model, launch.effort, dispatcher=launch.dispatcher,
                         makers=makers)
        return Process([*cmd, *args], launch.project_root, cli_env(), ClaudeDriver())


def backend(name: str | None):
    """The backend by name (an unknown or empty name: Claude Code)."""
    if name == "codex":
        from .codex import CodexBackend

        return CodexBackend()
    if name == "antigravity":
        from .antigravity import AntigravityBackend

        return AntigravityBackend()
    return ClaudeBackend()


OTHER_AGENT_NOTE = """

# This harness

You run in {label} for Gusset, not in Claude Code. Gusset's tools are your MCP server "gusset" (its tools are what
this prompt calls by name, e.g. list_project). There is no Skill tool here: where this prompt says to load a skill
(gusset:<name> or user:<name>), call Gusset's skills tool with name="<name>" and follow its body before you go on.
Use no shell, file edits or other tools: every change goes through Gusset's tools.{web}"""


def other_agent_prompt(name: str, prompt: str, dispatcher: bool) -> str:
    """Gusset's system prompt for a CLI that is not Claude Code: the same rules, plus how skills load there."""
    web = "" if dispatcher else " Your web search is for finding a maker's or vendor's page, as WebSearch is above."
    return prompt + OTHER_AGENT_NOTE.format(label=label(name), web=web)


def prompt_text(name: str, dispatcher: bool) -> str:
    from .prompt import DISPATCHER_PROMPT, SYSTEM_PROMPT

    return other_agent_prompt(name, DISPATCHER_PROMPT if dispatcher else SYSTEM_PROMPT, dispatcher)


def mcp_env(launch: Launch, cli: str) -> dict[str, str]:
    """The environment of Gusset's MCP server under another CLI: a Gusset child's, with the project, the control
    channel, which agent it serves and which CLI runs it (``cli.mcp_config`` for Claude Code)."""
    from ..makers.mcp import ENV_CLI
    from ..runtime import child_env
    from .control import ENV_AGENT

    return {**child_env({}), "GUSSET_PROJECT": str(launch.project_root), **launch.control_env,
            ENV_AGENT: launch.agent, ENV_CLI: cli}


def maker_servers(launch: Launch, cli: str) -> list[dict[str, Any]]:
    """The makers' MCP servers a task agent gets in ``cli`` (none for the dispatcher): the makers the user reaches by
    MCP (the Manufacturers tab's choice) whose server the user set up in that CLI (``makers.mcp.agent_servers``)."""
    if launch.dispatcher:
        return []
    from ..makers.mcp import agent_servers

    try:
        return agent_servers(cli)
    except Exception:  # noqa: BLE001 - a broken CLI config never stops the agent: it just has no maker servers
        return []


def scrubbed_env(stripped: tuple[str, ...]) -> dict[str, str]:
    """A CLI's environment: the user's own (``runtime.external_env``) without any provider's API key (and the CLI's
    own ``stripped`` variables)."""
    from ..runtime import external_env
    from .cli import STRIPPED_ENV

    drop = {*STRIPPED_ENV, *PROVIDER_KEYS, *stripped}
    return {k: v for k, v in external_env().items() if k not in drop}

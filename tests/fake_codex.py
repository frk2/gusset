"""A stand-in for OpenAI's ``codex`` CLI, for tests. Point ``GUSSET_CODEX`` at this file.

It answers ``login status`` and ``debug models`` like the real CLI, and runs ``exec --json`` turns (``exec resume
<thread>``) with the same scripted agent as tests/fake_claude.py: it starts Gusset's MCP server from the ``-c
mcp_servers.gusset.*`` options (``env_vars`` read from its own environment, as Codex does), calls the tools, and writes
Codex's JSONL events. It never contacts any service.

Env:
  FAKE_CODEX_LOGGED_OUT=1   report "Not logged in"
  FAKE_CODEX_LOG=<path>     append one JSON record per turn (argv, prompt, env checks, tool calls)
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile
import tomllib
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from tests import fake_claude  # noqa: E402

MODELS = {"models": [
    {"slug": "gpt-fake-6", "display_name": "GPT-Fake-6", "visibility": "list",
     "supported_reasoning_levels": [{"effort": "low"}, {"effort": "medium"}, {"effort": "high"}]},
    {"slug": "gpt-fake-mini", "display_name": "GPT-Fake-Mini", "visibility": "list",
     "supported_reasoning_levels": [{"effort": "low"}]},
    {"slug": "gpt-hidden", "display_name": "Hidden", "visibility": "hide"},
]}


def emit(obj: dict) -> None:
    sys.stdout.write(json.dumps(obj) + "\n")
    sys.stdout.flush()


def config(argv: list[str]) -> dict:
    """The ``-c key=value`` options, parsed as TOML the way Codex does."""
    out: dict = {}
    for i, arg in enumerate(argv):
        if arg == "-c":
            key, _, value = argv[i + 1].partition("=")
            try:
                parsed = tomllib.loads(f"v = {value}")["v"]
            except tomllib.TOMLDecodeError:
                parsed = value
            node = out
            *path, last = key.split(".")
            for part in path:
                node = node.setdefault(part, {})
            node[last] = parsed
    return out


class Translate:
    """fake_claude's stream-json events as Codex's ``exec --json`` events."""

    def __init__(self):
        self.n = 0

    def __call__(self, obj: dict) -> None:
        if obj.get("type") == "assistant":
            for block in obj["message"]["content"]:
                if block.get("type") == "tool_use":
                    name = block["name"].split("__", 2)[-1]
                    emit({"type": "item.started", "item": {"id": block["id"], "type": "mcp_tool_call", "server": "gusset",
                                                           "tool": name, "arguments": block["input"], "result": None,
                                                           "error": None, "status": "in_progress"}})
                elif block.get("type") == "text":
                    self.n += 1
                    emit({"type": "item.completed", "item": {"id": f"item_{self.n}", "type": "agent_message",
                                                             "text": block["text"]}})
        elif obj.get("type") == "user":
            for block in obj["message"]["content"]:
                if block.get("type") == "tool_result":
                    emit({"type": "item.completed", "item": {
                        "id": block["tool_use_id"], "type": "mcp_tool_call", "server": "gusset", "tool": "?",
                        "arguments": {}, "error": None, "status": "failed" if block["is_error"] else "completed",
                        "result": {"content": block["content"], "isError": block["is_error"]}}})


def main() -> int:
    sys.stdin.reconfigure(encoding="utf-8")
    sys.stdout.reconfigure(encoding="utf-8")
    argv = sys.argv[1:]
    if argv[:2] == ["login", "status"]:
        if os.environ.get("FAKE_CODEX_LOGGED_OUT") == "1":
            print("Not logged in")
            return 1
        print("Logged in using ChatGPT")
        return 0
    if argv[:2] == ["debug", "models"]:
        print(json.dumps(MODELS))
        return 0
    if argv[:1] != ["exec"] or "--json" not in argv or argv[-1] != "-":
        print(f"fake codex: unsupported {argv}", file=sys.stderr)
        return 2
    resumed = argv[1] == "resume"
    thread = argv[2] if resumed else str(uuid.uuid4())
    prompt = sys.stdin.read()
    cfg = config(argv)
    server = cfg["mcp_servers"]["gusset"]
    env = {**server.get("env", {}), **{k: os.environ[k] for k in server.get("env_vars", []) if k in os.environ}}
    record = {
        "argv": argv, "prompt": prompt, "resumed": resumed, "session_id": thread, "pid": os.getpid(),
        "openai_api_key_in_env": "OPENAI_API_KEY" in os.environ,
        "anthropic_api_key_in_env": "ANTHROPIC_API_KEY" in os.environ,
        "token_on_command_line": bool(os.environ.get("GUSSET_CONTROL_TOKEN"))
        and any(os.environ["GUSSET_CONTROL_TOKEN"] in a for a in argv),
        "control_token_forwarded": "GUSSET_CONTROL_TOKEN" in env,
        "developer_instructions_chars": len(cfg.get("developer_instructions", "")),
        "web_search": cfg.get("web_search"), "model": argv[argv.index("-m") + 1] if "-m" in argv else None,
        "effort": cfg.get("model_reasoning_effort"),
    }
    emit({"type": "thread.started", "thread_id": thread})
    emit({"type": "turn.started"})
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "mcp.json"
        path.write_text(json.dumps({"mcpServers": {"gusset": {"command": server["command"], "args": server["args"],
                                                              "env": env}}}), encoding="utf-8")
        fake_claude.emit = Translate()
        try:
            reply = asyncio.run(fake_claude.run_turn(["--mcp-config", str(path)], prompt, record))
            fake_claude.emit({"type": "assistant", "message": {"content": [{"type": "text", "text": reply}]}})
            emit({"type": "turn.completed", "usage": {"input_tokens": 1, "output_tokens": 1}})
            code = 0
        except Exception as exc:  # noqa: BLE001 - reported like Codex does
            record["exception"] = repr(exc)
            emit({"type": "turn.failed", "error": {"message": repr(exc)}})
            code = 1
    if log := os.environ.get("FAKE_CODEX_LOG"):
        with open(log, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(record) + "\n")
    return code


if __name__ == "__main__":
    sys.exit(main())

"""A stand-in for Google's ``agy`` (Antigravity) CLI, for tests. Point ``GUSSET_ANTIGRAVITY`` at this file.

It answers ``login --status`` and ``models`` like the real CLI, and ``acp`` is an Agent Client Protocol server over
stdio like ``agy acp``: ``initialize``, ``session/new`` and ``session/load`` (with the client's MCP servers),
``session/set_model`` and ``session/prompt``. A turn runs the same scripted agent as tests/fake_claude.py through
Gusset's MCP server; before each tool call it asks the client ``session/request_permission`` (as ``call_mcp_tool``),
and a turn whose prompt says "try the shell" first asks to run ``ls`` (``run_command``), so a test sees what Gusset
allows. Streamed text, tool calls and their results are ``session/update`` notifications. It never contacts any
service.

Env:
  FAKE_AGY_LOGGED_OUT=1   ``login --status`` fails
  FAKE_AGY_LOG=<path>     append one JSON record per turn (prompt, session, permissions, tool calls)
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from tests import fake_claude  # noqa: E402

MODELS = [("gemini-fake-high", "Gemini Fake (High)"), ("gemini-fake-low", "Gemini Fake (Low)")]
STATE: dict = {"sessions": {}, "next": 1000}


def send(obj: dict) -> None:
    sys.stdout.write(json.dumps(obj) + "\n")
    sys.stdout.flush()


def ask(method: str, params: dict) -> dict:
    """A request to the client, answered on stdin (a turn waits for it)."""
    STATE["next"] += 1
    rid = str(STATE["next"])
    send({"jsonrpc": "2.0", "id": rid, "method": method, "params": params})
    for line in sys.stdin:
        if not line.strip():
            continue
        msg = json.loads(line)
        if msg.get("id") == rid and "method" not in msg:
            return msg
        raise AssertionError(f"fake agy: the client sent {msg} while a permission was asked")
    raise EOFError("the client closed the input during a permission request")


def update(session: str, upd: dict) -> None:
    send({"jsonrpc": "2.0", "method": "session/update", "params": {"sessionId": session, "update": upd}})


class Translate:
    """fake_claude's stream-json events as ACP updates, each tool call after Gusset allowed it."""

    def __init__(self, session: str, record: dict):
        self.session, self.record = session, record

    def __call__(self, obj: dict) -> None:
        if obj.get("type") == "assistant":
            for block in obj["message"]["content"]:
                if block.get("type") == "tool_use":
                    name = block["name"].split("__", 2)[-1]
                    raw = {"ServerName": "gusset", "ToolName": name, "Arguments": block["input"]}
                    call = {"toolCallId": block["id"], "name": "call_mcp_tool", "kind": "execute",
                            "title": f"MCP Tool {name}", "rawInput": raw, "status": "pending"}
                    update(self.session, {"sessionUpdate": "tool_call", **call})
                    if not permitted(self.session, call, self.record):
                        raise PermissionError(f"Gusset refused its own tool {name}")
                elif block.get("type") == "text":
                    for i in range(0, len(block["text"]), 12):
                        update(self.session, {"sessionUpdate": "agent_message_chunk",
                                              "content": {"type": "text", "text": block["text"][i:i + 12]}})
        elif obj.get("type") == "user":
            for block in obj["message"]["content"]:
                if block.get("type") == "tool_result":
                    text = "".join(c.get("text", "") for c in block["content"])
                    update(self.session, {"sessionUpdate": "tool_call_update", "toolCallId": block["tool_use_id"],
                                          "name": "call_mcp_tool", "status": "failed" if block["is_error"] else "completed",
                                          "content": [{"type": "content", "content": {"type": "text", "text": text}}]})


def permitted(session: str, call: dict, record: dict) -> bool:
    answer = ask("session/request_permission", {"sessionId": session, "toolCall": call, "options": [
        {"optionId": "allow", "name": "Allow", "kind": "allow_once"},
        {"optionId": "deny", "name": "Deny", "kind": "reject_once"}]})
    chosen = ((answer.get("result") or {}).get("outcome") or {}).get("optionId")
    record.setdefault("permissions", []).append({"tool": call["name"], "title": call["title"], "answer": chosen})
    return chosen == "allow"


def prompt_turn(rid, params: dict) -> None:
    session = params["sessionId"]
    state = STATE["sessions"][session]
    prompt = "".join(b.get("text", "") for b in params["prompt"] if b.get("type") == "text")
    record = {"prompt": prompt, "session_id": session, "loaded": state["loaded"], "model": state["model"],
              "turn": state["turns"], "system_prompt_chars": len(state["append"]),
              "gemini_api_key_in_env": "GEMINI_API_KEY" in os.environ,
              "anthropic_api_key_in_env": "ANTHROPIC_API_KEY" in os.environ, "cwd": os.getcwd(), "pid": os.getpid()}
    state["turns"] += 1
    if "try the shell" in prompt.lower():
        call = {"toolCallId": f"call_{uuid.uuid4().hex[:8]}", "name": "run_command", "kind": "execute", "title": "ls",
                "rawInput": {"CommandLine": "ls"}, "status": "pending"}
        update(session, {"sessionUpdate": "tool_call", **call})
        ran = permitted(session, call, record)
        update(session, {"sessionUpdate": "tool_call_update", "toolCallId": call["toolCallId"], "name": "run_command",
                         "status": "completed" if ran else "failed", "content": []})
    server = state["server"]
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "mcp.json"
        env = {e["name"]: e["value"] for e in server.get("env", [])}
        path.write_text(json.dumps({"mcpServers": {"gusset": {"command": server["command"], "args": server["args"],
                                                              "env": env}}}), encoding="utf-8")
        fake_claude.emit = Translate(session, record)
        try:
            reply = asyncio.run(fake_claude.run_turn(["--mcp-config", str(path)], prompt, record))
            fake_claude.emit({"type": "assistant", "message": {"content": [{"type": "text", "text": reply}]}})
            send({"jsonrpc": "2.0", "id": rid, "result": {"stopReason": "end_turn"}})
        except Exception as exc:  # noqa: BLE001 - an error answer, as agy gives
            record["exception"] = repr(exc)
            send({"jsonrpc": "2.0", "id": rid, "error": {"code": -32603, "message": repr(exc)}})
    if log := os.environ.get("FAKE_AGY_LOG"):
        with open(log, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(record) + "\n")


def acp() -> int:
    for line in sys.stdin:
        if not line.strip():
            continue
        msg = json.loads(line)
        method, rid, params = msg.get("method"), msg.get("id"), msg.get("params") or {}
        if method == "initialize":
            send({"jsonrpc": "2.0", "id": rid, "result": {"protocolVersion": 1, "agentCapabilities": {
                "loadSession": True, "mcpCapabilities": {"http": True}}, "authMethods": []}})
        elif method in ("session/new", "session/load"):
            session = params.get("sessionId") if method == "session/load" else str(uuid.uuid4())
            STATE["sessions"][session] = {
                "server": next(s for s in params["mcpServers"] if s["name"] == "gusset"), "model": MODELS[0][0],
                "append": ((params.get("_meta") or {}).get("antigravity") or {}).get("systemPrompt", {}).get("append", ""),
                "loaded": method == "session/load", "turns": 0}
            send({"jsonrpc": "2.0", "id": rid, "result": {"sessionId": session, "models": {
                "availableModels": [{"modelId": m, "name": n} for m, n in MODELS], "currentModelId": MODELS[0][0]}}})
        elif method == "session/set_model":
            STATE["sessions"][params["sessionId"]]["model"] = params["modelId"]
            send({"jsonrpc": "2.0", "id": rid, "result": {}})
        elif method == "session/prompt":
            prompt_turn(rid, params)
        elif rid is not None:
            send({"jsonrpc": "2.0", "id": rid, "error": {"code": -32601, "message": f"no {method}"}})
    return 0


def main() -> int:
    sys.stdin.reconfigure(encoding="utf-8")
    sys.stdout.reconfigure(encoding="utf-8")
    argv = sys.argv[1:]
    if argv == ["login", "--status"]:
        return 1 if os.environ.get("FAKE_AGY_LOGGED_OUT") == "1" else 0
    if argv == ["models"]:
        print("Fetching available models...")
        for slug, name in MODELS:
            print(f"{slug}\t{name}")
        return 0
    if argv == ["acp"]:
        return acp()
    print(f"fake agy: unsupported {argv}", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())

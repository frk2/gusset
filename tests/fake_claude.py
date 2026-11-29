"""A stand-in for the ``claude`` CLI, for CI. Point ``GUSSET_CLAUDE`` at this file.

It speaks the same headless protocol Gusset uses (``auth status --json`` and
``-p --output-format stream-json``), loads the MCP config it is given, starts
Gusset's MCP server and calls its tools like the real agent would, following a
script chosen by keywords in the prompt. It never contacts any service.

Env:
  FAKE_CLAUDE_LOGGED_OUT=1   report "not signed in"
  FAKE_CLAUDE_LOG=<path>     append one JSON record per run (argv, prompt, env checks, tool calls)
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
import uuid

PLATE_CODE = '''\
from build123d import *
from gusset import made, Machined

PART = made(process=Machined(material="6061-T6"), description="60x40x5 plate, four M5 clearance holes")

L, W, T, INSET = 60, 40, 5, 6
with BuildPart() as plate:
    Box(L, W, T, align=(Align.CENTER, Align.CENTER, Align.MIN))
    with Locations(*[(x, y) for x in (-L / 2 + INSET, L / 2 - INSET) for y in (-W / 2 + INSET, W / 2 - INSET)]):
        Cylinder(5.5 / 2, T, align=(Align.CENTER, Align.CENTER, Align.MIN), mode=Mode.SUBTRACT)

result = plate.part
'''

BAD_CODE = '''\
from build123d import *
result = Box(10, 10, 10)
'''


def emit(obj: dict) -> None:
    sys.stdout.write(json.dumps(obj) + "\n")
    sys.stdout.flush()


def say(text: str) -> None:
    emit({"type": "stream_event", "event": {"type": "message_start"}})
    for i in range(0, len(text), 12):
        emit({"type": "stream_event", "event": {"type": "content_block_delta", "delta": {"type": "text_delta", "text": text[i : i + 12]}}})
    emit({"type": "assistant", "message": {"content": [{"type": "text", "text": text}]}})


def arg_value(argv: list[str], flag: str) -> str | None:
    return argv[argv.index(flag) + 1] if flag in argv else None


async def run_turn(argv: list[str], prompt: str, record: dict) -> str:
    from mcp.client import Client
    from mcp.client.stdio import StdioServerParameters

    config = json.loads(open(arg_value(argv, "--mcp-config"), encoding="utf-8").read())
    server = config["mcpServers"]["gusset"]
    params = StdioServerParameters(command=server["command"], args=server["args"], env=server.get("env"))
    calls = record.setdefault("tool_calls", [])

    async with Client(params) as client:
        tools = sorted(t.name for t in (await client.list_tools()).tools)
        record["tools"] = tools

        async def call(name: str, args: dict) -> tuple[bool, dict | str]:
            tid = f"toolu_{uuid.uuid4().hex[:12]}"
            emit({"type": "assistant", "message": {"content": [{"type": "tool_use", "id": tid, "name": f"mcp__gusset__{name}", "input": args}]}})
            result = await client.call_tool(name, args)
            text = "\n".join(getattr(c, "text", "[image]") for c in result.content)
            data = result.structured_content if getattr(result, "structured_content", None) else text
            calls.append({"tool": name, "is_error": bool(result.is_error), "result": data if isinstance(data, dict) else text[:2000]})
            emit({"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": tid, "is_error": bool(result.is_error), "content": [{"type": "text", "text": text[:4000]}]}]}})
            return (not result.is_error), (data if isinstance(data, dict) else text)

        low = prompt.lower()
        if "bad part" in low:
            ok, out = await call("new_part", {"name": "bad", "code": BAD_CODE})
            return "The part was rejected: " + (str(out)[:200] if not ok else "unexpectedly accepted")
        if "selection" in low:
            ok, out = await call("get_selection", {})
            sel = out.get("selection", []) if isinstance(out, dict) else []
            return f"You selected {len(sel)} item(s): " + ", ".join(r.get("id", "?") for r in sel)
        if "plate" in low:
            await call("list_project", {})
            ok, out = await call("new_part", {"name": "plate", "code": PLATE_CODE})
            if "render" in low:
                await call("render_view", {"view": "iso", "width": 400, "height": 300})
            part = out.get("part") if isinstance(out, dict) else None
            if ok and part and part.get("ok"):
                vol = part["metrics"]["volume"]
                return f"Made `plate`: 60 × 40 × 5 mm, MACHINED from 6061-T6, four Ø5.5 holes. Volume {vol:.0f} mm³."
            return f"new_part failed: {out}"
        await call("list_project", {})
        return "The project is loaded."


def main() -> int:
    argv = sys.argv[1:]
    if argv[:2] == ["auth", "status"]:
        logged_in = os.environ.get("FAKE_CLAUDE_LOGGED_OUT") != "1"
        print(json.dumps({"loggedIn": logged_in, "authMethod": "claude.ai" if logged_in else "none", "subscriptionType": "max" if logged_in else None}))
        return 0
    if "-p" not in argv:
        print("fake claude: only -p and auth status are supported", file=sys.stderr)
        return 2
    prompt = sys.stdin.read()
    session = arg_value(argv, "--resume") or str(uuid.uuid4())
    record = {
        "argv": argv,
        "prompt": prompt,
        "anthropic_api_key_in_env": "ANTHROPIC_API_KEY" in os.environ,
        "resumed": "--resume" in argv,
        "session_id": session,
    }
    emit({"type": "system", "subtype": "init", "session_id": session, "model": "fake-claude",
          "mcp_servers": [{"name": "gusset", "status": "connected"}],
          "tools": [f"mcp__gusset__{t}" for t in ("list_project", "get_selection", "read_part", "new_part", "edit_part", "regen", "render_view")]})
    try:
        reply = asyncio.run(run_turn(argv, prompt, record))
        say(reply)
        emit({"type": "result", "subtype": "success", "is_error": False, "result": reply, "session_id": session, "duration_ms": 1, "num_turns": 1})
        code = 0
    except Exception as exc:  # report like the CLI does
        record["exception"] = repr(exc)
        emit({"type": "result", "subtype": "error_during_execution", "is_error": True, "result": repr(exc), "session_id": session})
        code = 1
    log = os.environ.get("FAKE_CLAUDE_LOG")
    if log:
        with open(log, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(record) + "\n")
    return code


if __name__ == "__main__":
    sys.exit(main())

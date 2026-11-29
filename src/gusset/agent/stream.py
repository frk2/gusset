"""Parse the ``claude -p --output-format stream-json`` event stream.

Pure functions so the parsing is unit-tested without a CLI or Qt.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any


@dataclass
class AgentEvent:
    kind: str  # init | text_delta | text | tool_use | tool_result | result | error | message_start
    text: str = ""
    data: dict[str, Any] = field(default_factory=dict)


def _tool_result_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for block in content:
            if isinstance(block, dict):
                if block.get("type") == "text":
                    parts.append(block.get("text", ""))
                elif block.get("type") == "image":
                    parts.append("[image]")
        return "\n".join(parts)
    return ""


def parse_event(obj: dict[str, Any]) -> list[AgentEvent]:
    kind = obj.get("type")
    if kind == "system" and obj.get("subtype") == "init":
        servers = obj.get("mcp_servers") or []
        return [
            AgentEvent(
                "init",
                data={
                    "session_id": obj.get("session_id"),
                    "model": obj.get("model"),
                    "mcp_servers": servers,
                    "tools": [t for t in obj.get("tools", []) if str(t).startswith("mcp__gusset")],
                },
            )
        ]
    if kind == "stream_event":
        ev = obj.get("event") or {}
        if ev.get("type") == "message_start":
            return [AgentEvent("message_start")]
        if ev.get("type") == "content_block_delta":
            delta = ev.get("delta") or {}
            if delta.get("type") == "text_delta":
                return [AgentEvent("text_delta", text=delta.get("text", ""))]
        return []
    if kind == "assistant":
        out = []
        for block in (obj.get("message") or {}).get("content", []):
            btype = block.get("type")
            if btype == "text":
                out.append(AgentEvent("text", text=block.get("text", "")))
            elif btype == "tool_use":
                out.append(
                    AgentEvent(
                        "tool_use",
                        text=str(block.get("name", "")),
                        data={"id": block.get("id"), "input": block.get("input") or {}},
                    )
                )
        return out
    if kind == "user":
        out = []
        content = (obj.get("message") or {}).get("content", [])
        if isinstance(content, list):
            for block in content:
                if isinstance(block, dict) and block.get("type") == "tool_result":
                    out.append(
                        AgentEvent(
                            "tool_result",
                            text=_tool_result_text(block.get("content")),
                            data={"id": block.get("tool_use_id"), "is_error": bool(block.get("is_error"))},
                        )
                    )
        return out
    if kind == "result":
        return [
            AgentEvent(
                "result",
                text=str(obj.get("result") or ""),
                data={
                    "is_error": bool(obj.get("is_error")),
                    "subtype": obj.get("subtype"),
                    "session_id": obj.get("session_id"),
                    "duration_ms": obj.get("duration_ms"),
                    "num_turns": obj.get("num_turns"),
                },
            )
        ]
    return []


def parse_line(line: str) -> list[AgentEvent]:
    line = line.strip()
    if not line:
        return []
    try:
        obj = json.loads(line)
    except json.JSONDecodeError:
        return [AgentEvent("error", text=line)]
    if not isinstance(obj, dict):
        return []
    return parse_event(obj)


def short_tool_name(name: str) -> str:
    return name.split("__")[-1] if name.startswith("mcp__") else name

"""Write a bought component's ``component.toml`` (Gusset generates these files: a STEP import, a
catalog drop-in, frames and spec edits). Pure Python."""

from __future__ import annotations

import json
import re
import tomllib
from typing import Any

ORDER = ("source", "library", "spec", "frames", "datums")
SOURCE_KEYS = ("kind", "vendor", "part_number", "url", "description", "cad_origin", "retrieved")


def _value(v: Any) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, int):
        return str(v)
    if isinstance(v, float):
        return repr(round(v, 6) + 0.0)
    if isinstance(v, (list, tuple)):
        return "[" + ", ".join(_value(x) for x in v) + "]"
    if isinstance(v, dict):
        return "{ " + ", ".join(f"{_key(k)} = {_value(x)}" for k, x in v.items()) + " }"
    if hasattr(v, "isoformat"):
        return json.dumps(v.isoformat())
    return json.dumps(str(v), ensure_ascii=False)


def _key(k: str) -> str:
    return k if re.fullmatch(r"[A-Za-z0-9_\-]+", k) else json.dumps(k)


def render(doc: dict[str, Any]) -> str:
    """A component.toml from its tables: [source], [library], [spec], [frames.<name>] and [datums.<name>]."""
    lines: list[str] = []
    src = dict(doc.get("source") or {})
    lines.append("[source]")
    for k in SOURCE_KEYS:
        if src.get(k) is not None:
            lines.append(f"{k} = {_value(src.pop(k))}")
    for k, v in src.items():
        if v is not None:
            lines.append(f"{_key(k)} = {_value(v)}")
    if doc.get("library"):
        lines += ["", "[library]"] + [f"{_key(k)} = {_value(v)}" for k, v in doc["library"].items() if v is not None]
    if doc.get("spec"):
        lines += ["", "[spec]"] + [f"{_key(k)} = {_value(v)}" for k, v in doc["spec"].items() if v is not None]
    for table in ("frames", "datums"):
        for name, fr in (doc.get(table) or {}).items():
            lines += ["", f"[{table}.{_key(name)}]"]
            for k in ("kind", "origin", "z", "x", "source"):
                if fr.get(k) is not None:
                    lines.append(f"{k} = {_value(fr[k])}")
    for k, v in doc.items():
        if k not in ORDER and isinstance(v, dict):
            lines += ["", f"[{_key(k)}]"] + [f"{_key(a)} = {_value(b)}" for a, b in v.items()]
    return "\n".join(lines) + "\n"


def load(text: str) -> dict[str, Any]:
    return tomllib.loads(text)

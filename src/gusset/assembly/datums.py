"""Renaming and removing a datum where it is written: a part file's ``DATUMS = {...}`` entry or a component.toml's
``[datums]`` table (pure text edits, checked by parsing the result), and what in assembly.py uses one.

Only a datum nothing uses can be renamed or removed: a joint, dimension or constraint that names it
(``datum(...)`` or ``frame(...)`` on an instance of its part) would no longer find it.
"""

from __future__ import annotations

import ast
import re
import tomllib
from typing import Any

from . import source as src


class DatumError(ValueError):
    pass


# ------------------------------------------------------------------------------------------------ assembly.py


def instances_of(assembly: str, part: str) -> set[str]:
    """The instances in assembly.py whose source is ``part`` (``ASSEMBLY.add("inst", "part")``, or the instance
    named as the part with no source given)."""
    out = set()
    for s in src.statements(assembly):
        if s.kind != "add":
            continue
        kw = {k.arg: k.value for k in s.call.keywords}
        given = src._const(s.call.args[1]) if len(s.call.args) > 1 else src._const(kw.get("source"))
        if (given if isinstance(given, str) else s.name) == part:
            out.add(s.name)
    return out


def users(assembly: str, part: str, name: str) -> list[str]:
    """The joints, dimensions and constraints of assembly.py that use datum ``name`` of ``part``."""
    insts = instances_of(assembly, part)
    out = []
    for s in src.statements(assembly):
        if s.kind not in ("joint", "annotation"):
            continue
        for node in ast.walk(s.call):
            if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in ("datum", "frame")
                    and len(node.args) > 1 and src._const(node.args[0]) in insts
                    and src._const(node.args[1]) == name):
                out.append(s.name)
                break
    return out


# ------------------------------------------------------------------------------------------------ a part's DATUMS


def _datums_node(tree: ast.Module) -> ast.Dict | None:
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "DATUMS" for t in node.targets):
            value = node.value
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.target.id == "DATUMS":
            value = node.value
        else:
            continue
        return value if isinstance(value, ast.Dict) else None
    return None


def part_datums(code: str) -> list[str] | None:
    """The names in a part file's ``DATUMS = {...}`` (None: none written as a dict of named entries)."""
    try:
        node = _datums_node(ast.parse(code))
    except SyntaxError:
        return None
    if node is None:
        return None
    names = [src._const(k) for k in node.keys]
    return names if all(isinstance(n, str) for n in names) else None


def _entry(code: str, name: str) -> tuple[ast.expr, ast.expr, list[int]]:
    try:
        tree = ast.parse(code)
    except SyntaxError as exc:
        raise DatumError(f"syntax error at line {exc.lineno}: {exc.msg}") from exc
    node = _datums_node(tree)
    if node is None:
        raise DatumError("its DATUMS is not written as a dict, {\"name\": Axis(...), ...}")
    for key, value in zip(node.keys, node.values, strict=True):
        if src._const(key) == name:
            return key, value, src._offsets(code)
    raise DatumError(f"its DATUMS has no {name!r}")


def _span(code: str, starts: list[int], node: ast.AST) -> tuple[int, int]:
    return (src._abs(starts, node.lineno, node.col_offset, code),
            src._abs(starts, node.end_lineno, node.end_col_offset, code))


def rename_in_part(code: str, name: str, new_name: str) -> str:
    key, _value, starts = _entry(code, name)
    a, b = _span(code, starts, key)
    new = code[:a] + src.q(new_name) + code[b:]
    _expect(part_datums(code), part_datums(new), name, new_name)
    return new


def remove_from_part(code: str, name: str) -> str:
    """Remove the entry, with its line (and the comment after it) when it has a line of its own."""
    key, value, starts = _entry(code, name)
    a, _ = _span(code, starts, key)
    _, b = _span(code, starts, value)
    rest = re.match(r"[ \t]*,?[ \t]*", code[b:])
    b += rest.end()
    line_start = code.rfind("\n", 0, a) + 1
    tail = re.match(r"(#[^\n]*)?(\n|$)", code[b:])
    if not code[line_start:a].strip() and tail:
        a, b = line_start, b + tail.end()
    new = code[:a] + code[b:]
    _expect(part_datums(code), part_datums(new), name, None)
    return new


def _expect(before: list[str] | None, after: list[str] | None, name: str, new_name: str | None) -> None:
    want = [new_name if n == name else n for n in before or [] if new_name is not None or n != name]
    if after != want:
        raise DatumError("the edit did not come out as expected; change it in the code")


# ------------------------------------------------------------------------------------------------ a component's [datums]


def _table(text: str) -> dict[str, Any]:
    try:
        return tomllib.loads(text).get("datums") or {}
    except tomllib.TOMLDecodeError as exc:
        raise DatumError(f"component.toml does not parse: {exc}") from exc


_HEADER = re.compile(r"^\s*\[\s*([^\]]+?)\s*\]\s*(#.*)?$")


def _key(raw: str) -> str:
    raw = raw.strip()
    return raw[1:-1] if len(raw) > 1 and raw[0] == raw[-1] and raw[0] in "\"'" else raw


def _edit_toml(text: str, name: str, new_name: str | None) -> str:
    lines = text.splitlines(keepends=True)
    out: list[str] = []
    table: str | None = None
    dropping = False
    for line in lines:
        m = _HEADER.match(line)
        if m and not line.lstrip().startswith("[["):
            table = m.group(1)
            dropping = False
            parts = [_key(p) for p in table.split(".")]
            if parts[:2] == ["datums", name]:
                if new_name is None:
                    dropping = True
                    continue
                line = line.replace(table, ".".join(["datums", new_name] + parts[2:]), 1)
        elif dropping:
            continue
        elif table is not None and _key(table) == "datums":
            k = re.match(r"^(\s*)(\"[^\"]+\"|'[^']+'|[A-Za-z0-9_-]+)(\s*=)", line)
            if k and _key(k.group(2)) == name:
                if new_name is None:
                    continue
                line = k.group(1) + new_name + k.group(3) + line[k.end():]
        out.append(line)
    return "".join(out)


def rename_in_toml(text: str, name: str, new_name: str) -> str:
    before = _table(text)
    if name not in before:
        raise DatumError(f"its [datums] has no {name!r}")
    new = _edit_toml(text, name, new_name)
    if _table(new) != {(new_name if k == name else k): v for k, v in before.items()}:
        raise DatumError("the edit did not come out as expected; change component.toml by hand")
    return new


def remove_from_toml(text: str, name: str) -> str:
    before = _table(text)
    if name not in before:
        raise DatumError(f"its [datums] has no {name!r}")
    new = _edit_toml(text, name, None)
    if _table(new) != {k: v for k, v in before.items() if k != name}:
        raise DatumError("the edit did not come out as expected; change component.toml by hand")
    return new

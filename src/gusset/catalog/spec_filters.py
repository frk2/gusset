"""A vendor catalog's spec filters (the Components panel's value chips): the rows of one product family, as the
vendor sent them, narrowed in memory by the values the user picks, one per spec column (decided 2026-12-09, Scratchpad
mockup "McMaster spec filter chips": value chips per column, filtered in memory, values that would leave no parts
hidden).

``facets(rows, picks)`` lists the columns worth a filter (two or more values among the rows, in the vendor's column
order) with each value's count among the rows that match the *other* picks; ``matching(rows, picks)`` is the rows
that match every pick. A row's columns are its hit's ``columns`` (every spec column of the vendor's grid), else its
``specs``. Values sort by size: numbers, fractions and mixed numbers ("1-1/4\"") compare as numbers, so M2 < M2.5 <
M3 < M10 and 1/4" < 5/16"."""

from __future__ import annotations

import re
from typing import Any

_NUMBER = re.compile(r"(\d+)-(\d+)/(\d+)|(\d+)/(\d+)|(\d*\.\d+|\d+)")


def row_columns(row: dict[str, Any]) -> dict[str, str]:
    cols = row.get("columns") or row.get("specs") or {}
    return {str(k): str(v).strip() for k, v in cols.items() if str(v).strip()}


def value_key(value: str) -> tuple:
    """A sort key that orders sizes as numbers: text and numbers alternate, each compared as its own kind."""
    out: list[tuple[int, Any]] = []
    pos = 0
    text = value.strip().lower()
    for m in _NUMBER.finditer(text):
        before = text[pos:m.start()].strip(" -×x")
        if before:
            out.append((1, before))
        if m.group(1):
            n = int(m.group(1)) + int(m.group(2)) / max(int(m.group(3)), 1)
        elif m.group(4):
            n = int(m.group(4)) / max(int(m.group(5)), 1)
        else:
            n = float(m.group(6))
        out.append((0, n))
        pos = m.end()
    rest = text[pos:].strip()
    if rest:
        out.append((1, rest))
    return tuple(out)


def _matches(cols: dict[str, str], picks: dict[str, str], skip: str | None = None) -> bool:
    return all(cols.get(c) == v for c, v in picks.items() if c != skip)


def matching(rows: list[dict[str, Any]], picks: dict[str, str]) -> list[dict[str, Any]]:
    """The rows whose columns hold every picked value (all of them without picks)."""
    if not picks:
        return list(rows)
    return [r for r in rows if _matches(row_columns(r), picks)]


def facets(rows: list[dict[str, Any]], picks: dict[str, str]) -> list[dict[str, Any]]:
    """The columns to filter by: ``column`` and ``values`` [(value, count)], sizes in order, counted among the rows
    that match the other columns' picks; a value with no such row is left out (a picked one never is). A column
    takes part when the rows hold two or more of its values, or when it is picked."""
    cols = [row_columns(r) for r in rows]
    order: list[str] = []
    seen: dict[str, set[str]] = {}
    for c in cols:
        for k, v in c.items():
            if k not in seen:
                order.append(k)
                seen[k] = set()
            seen[k].add(v)
    out = []
    for name in order:
        if len(seen[name]) < 2 and name not in picks:
            continue
        counts: dict[str, int] = {}
        for c in cols:
            if name in c and _matches(c, picks, skip=name):
                counts[c[name]] = counts.get(c[name], 0) + 1
        if name in picks:
            counts.setdefault(picks[name], 0)
        if len(counts) < 2 and name not in picks:
            continue  # the other picks leave one value: nothing to choose here
        values = sorted(counts.items(), key=lambda kv: value_key(kv[0]))
        out.append({"column": name, "values": values})
    return out

"""robots.txt as RFC 9309 reads it: the groups for our robot's product token (else ``*``), ``Allow`` and
``Disallow`` with ``*`` and ``$``, the longest matching rule wins and ``Allow`` wins a tie. Pure Python.

(Python's ``urllib.robotparser`` has no wildcards and turns ``Disallow: /?`` into ``Disallow: /``, which
would refuse a whole site that only meant to keep robots off its query URLs.)
"""

from __future__ import annotations

import re
import urllib.parse


def _pattern(path: str) -> re.Pattern[str]:
    anchored = path.endswith("$")
    body = path[:-1] if anchored else path
    regex = "".join(".*" if c == "*" else re.escape(c) for c in body)
    return re.compile(regex + ("$" if anchored else ""))


class Robots:
    def __init__(self, text: str, token: str):
        token = token.lower()
        groups: list[tuple[list[str], list[tuple[bool, str]]]] = []
        agents: list[str] = []
        rules: list[tuple[bool, str]] = []
        for raw in text.splitlines():
            line = raw.split("#", 1)[0].strip()
            if ":" not in line:
                continue
            key, _, value = line.partition(":")
            key, value = key.strip().lower(), value.strip()
            if key == "user-agent":
                if rules:  # a user-agent line after rules starts a new group
                    groups.append((agents, rules))
                    agents, rules = [], []
                agents.append(value.lower())
            elif key in ("allow", "disallow") and agents:
                if value:
                    rules.append((key == "allow", value))
        if agents:
            groups.append((agents, rules))
        mine = [r for a, rs in groups if any(x != "*" and x in token for x in a) for r in rs]
        if not any(any(x != "*" and x in token for x in a) for a, _ in groups):
            mine = [r for a, rs in groups if "*" in a for r in rs]
        self.rules = [(allow, path, _pattern(path)) for allow, path in mine]

    def allowed(self, url: str) -> bool:
        parts = urllib.parse.urlsplit(url)
        target = (parts.path or "/") + (f"?{parts.query}" if parts.query else "")
        best: tuple[int, bool] | None = None
        for allow, path, pat in self.rules:
            if pat.match(target):
                length = len(path)
                if best is None or length > best[0] or (length == best[0] and allow):
                    best = (length, allow)
        return True if best is None else best[1]

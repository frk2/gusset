"""How Gusset reaches a live maker (REST or MCP), and the makers' MCP servers in the user's agent CLIs.

OSH Cut, RMFG and Arthan check and price parts themselves. Each one's ``connections`` (makers.toml) are the ways
Gusset can reach it, and the user picks one in the Manufacturers tab (``set_connection``; saved for the user in the
maker data folder's ``connections.json``, every project):

* ``rest``: Gusset calls the maker's API itself (``live.py``), after the user allows it for the project.
* ``mcp``: a task agent calls the maker's MCP server as the user set it up in their agent CLI, signed in as that CLI
  is for the user. Gusset passes the server, under the user's own name for it, to its task agents
  (``agent_servers``); the agent may call every tool of it but the maker's ``deny`` list (accounts, orders). Gusset
  exports the part's STEP for the maker and uploads it to the link the maker's server returns (``maker_step``,
  ``maker_upload``), and keeps what the agent reports (``record_quote``). When the CLI does not have the server,
  Gusset sends the user to the maker's setup page instead.

A server is found by its URL in Claude Code's ``~/.claude.json`` (the user's servers and each project's), Codex's
``~/.codex/config.toml`` (or ``$CODEX_HOME``) and Antigravity's ``~/.gemini/config/mcp_config.json``; only server
names and URLs are read, never a header, token or environment value.

``GUSSET_CLI_HOME`` names the home folder Gusset looks in (tests point it at a scratch folder); ``GUSSET_AGENT_CLI``
(set for Gusset's MCP server) says which CLI the agent runs in.
"""

from __future__ import annotations

import json
import os
import re
import tomllib
import urllib.parse
from pathlib import Path
from typing import Any

LABELS = {"claude": "Claude Code", "codex": "Codex", "antigravity": "Antigravity"}
ENV_CLI = "GUSSET_AGENT_CLI"
CONNECTIONS = ("rest", "mcp")
CONNECTION_LABELS = {"rest": "REST API", "mcp": "MCP server"}
CONNECTIONS_FILE = "connections.json"


# ------------------------------------------------------------------ the user's pick


def connections(maker) -> list[str]:
    """The ways Gusset can reach a live maker, its default first ([] for a maker that quotes no other way)."""
    if getattr(maker, "quote", None) != "live":
        return []
    return [c for c in (maker.table.get("connections") or ["rest"]) if c in CONNECTIONS]


def _connections_path() -> Path:
    from ..processes import data

    return data.maker_data_dir() / CONNECTIONS_FILE


def _saved() -> dict[str, str]:
    try:
        doc = json.loads(_connections_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {str(k): str(v) for k, v in doc.items()} if isinstance(doc, dict) else {}


def connection(maker) -> str | None:
    """How Gusset reaches the maker now: the user's pick, else its default; None for a maker that is not live."""
    ways = connections(maker)
    if not ways:
        return None
    pick = _saved().get(maker.id)
    return pick if pick in ways else ways[0]


def set_connection(maker, way: str) -> str:
    """The user's pick in the Manufacturers tab (never the agent's)."""
    from .base import MakerError

    ways = connections(maker)
    if way not in ways:
        raise MakerError(f"{maker.name} is reached by {', '.join(ways) or 'no API'}, not {way!r}")
    doc = _saved()
    doc[maker.id] = way
    path = _connections_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(doc, indent=1, sort_keys=True), encoding="utf-8")
    return way


# --------------------------------------------------------------- the CLIs' servers


def _home() -> Path:
    env = os.environ.get("GUSSET_CLI_HOME")
    return Path(env).expanduser() if env else Path.home()


def norm(url: str | None) -> str:
    if not url:
        return ""
    u = urllib.parse.urlsplit(str(url).strip())
    return f"{u.scheme.lower()}://{u.netloc.lower()}{u.path.rstrip('/')}"


def _named(servers: Any) -> dict[str, str]:
    """``{name: url}`` of a config's remote servers (a local command server has no URL to match)."""
    if not isinstance(servers, dict):
        return {}
    out = {}
    for name, conf in servers.items():
        if isinstance(conf, dict):
            url = next((str(conf[k]) for k in ("url", "serverUrl", "httpUrl") if conf.get(k)), None)
            if url:
                out[str(name)] = url
    return out


def _json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def configured() -> dict[str, dict[str, str]]:
    """The remote MCP servers each agent CLI has: ``{"claude": {name: url}, "codex": {...}, "antigravity": {...}}``."""
    home = _home()
    claude = _json(home / ".claude.json")
    named: dict[str, str] = {}
    if isinstance(claude, dict):
        for proj in (claude.get("projects") or {}).values():
            if isinstance(proj, dict):
                named.update(_named(proj.get("mcpServers")))
        named.update(_named(claude.get("mcpServers")))  # the user's own servers win over a project's
    codex_home = home / ".codex"
    if os.environ.get("CODEX_HOME") and not os.environ.get("GUSSET_CLI_HOME"):
        codex_home = Path(os.environ["CODEX_HOME"])
    try:
        codex = tomllib.loads((codex_home / "config.toml").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        codex = {}
    agy = _json(home / ".gemini" / "config" / "mcp_config.json")
    return {"claude": named, "codex": _named(codex.get("mcp_servers")),
            "antigravity": _named(agy.get("mcpServers")) if isinstance(agy, dict) else {}}


def status(maker, cli: str | None = None) -> dict[str, Any] | None:
    """For a maker with an MCP server: ``{"url", "setup_url", "configured", "clis", "name", "deny"}``. ``cli`` (default:
    the agent's, ``GUSSET_AGENT_CLI``; "" or unset: any) is the CLI that must have it; ``name`` is the user's name for
    the server there. None for a maker without an MCP server."""
    conf = (getattr(maker, "table", None) or {}).get("mcp") or {}
    if not conf.get("url"):
        return None
    want = norm(conf["url"])
    found = {c: next((n for n, u in servers.items() if norm(u) == want), None) for c, servers in configured().items()}
    have = [c for c, n in found.items() if n]
    cli = cli if cli is not None else os.environ.get(ENV_CLI, "")
    return {"url": conf["url"], "setup_url": conf.get("setup_url") or conf["url"],
            "configured": bool(found.get(cli)) if cli else bool(have), "clis": [LABELS.get(c, c) for c in have],
            "name": found.get(cli) if cli else next((found[c] for c in have), None),
            "deny": list(conf.get("deny") or [])}


def not_set_up(maker, cli: str | None = None) -> str:
    """The text for the user and the agent when the maker's MCP server is not set up."""
    st = status(maker, cli) or {}
    cli = cli if cli is not None else os.environ.get(ENV_CLI, "")
    where = LABELS.get(cli, cli) if cli else "the user's agent CLI (Claude Code, Codex or Antigravity)"
    return (f"{maker.name}'s MCP server ({st.get('url')}) is not set up in {where}, and Gusset reaches {maker.name} "
            f"through it (the Manufacturers tab's choice). Give the user its setup page, {st.get('setup_url')}, to add "
            f"it (then start a new task), or they pick REST API for {maker.name} in the Manufacturers tab. Until then "
            "use the built-in DFM (dfm, compare_makers).")


def agent_servers(cli: str) -> list[dict[str, Any]]:
    """The makers' servers a task agent in ``cli`` gets: each maker the user reaches by MCP whose server the CLI has,
    as ``{"maker", "name" (the user's name for it), "url", "deny"}``."""
    from . import registry

    out = []
    for m in registry.makers().values():
        if connection(m) != "mcp":
            continue
        st = status(m, cli)
        name = (st or {}).get("name")
        if st and st["configured"] and name and re.fullmatch(r"[A-Za-z0-9_-]+", name) and name != "gusset":
            out.append({"maker": m.id, "name": name, "url": st["url"], "deny": st["deny"]})
    return out

"""Live checks, quotes and carts at the makers that have an API (D4, D5).

OSH Cut, RMFG and Arthan publish APIs that check a part's manufacturability and price it. Gusset calls
them itself (the Manufacturers tab's "REST API", ``mcp.connection``) only when the user agrees, per
project and per maker, the first time they are needed: the part's geometry (a STEP file) leaves the
machine only then. With "MCP server" picked instead, a task agent reaches the maker through the user's
own MCP server (``mcp.py``) and nothing here runs for it. Consent is the user's, so it lives in the
project's git-ignored ``.gusset/makers/consent.json``, not in ``gusset.toml``.

Each result is cached in ``.gusset/makers/<maker>/<part>.json`` with the part's hash (its source,
its built provenance and the maker's stock row) and the quantity. When the part changes the cached
result is kept but marked stale, so the UI and the agent see the old price and know it is old.

A cart is prepared only when the user clicks "Prepare cart" (never by the agent). Gusset never
checks out or pays: it opens the maker's cart page and the user carries on there.

``request()`` is the only code that reaches a maker's API. With ``GUSSET_NO_NETWORK`` set (tests,
CI) it refuses every host but the loopback, where the mock servers listen.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import ipaddress
import json
import os
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

from .base import MakerError

LIVE_DIR = Path(".gusset") / "makers"
CONSENT_FILE = "consent.json"
USER_AGENT = "Gusset (CAD; live maker check)"
SEVERITIES = ("error", "warning", "info")


class LiveError(MakerError):
    """A live check, quote or cart failed; the text is for the user or the agent."""


class ConsentNeeded(LiveError):
    """The project has not allowed this maker's live check yet: ask the user (never the agent)."""

    def __init__(self, maker_id: str, maker_name: str, part: str | None = None):
        self.maker_id, self.maker_name, self.part = maker_id, maker_name, part
        what = f"{part}'s geometry" if part else "parts' geometry"
        super().__init__(
            f"sending {what} to {maker_name} needs the user's OK for this project. Ask the user; they allow "
            f"it in Gusset when it asks (or in the maker dialog's \"Check live\"). Until then use the built-in "
            f"DFM (dfm, compare_makers).")


class HttpError(LiveError):
    def __init__(self, status: int, message: str, body: Any = None):
        self.status, self.body = status, body
        super().__init__(message)


# ------------------------------------------------------------------ network


def _loopback(host: str) -> bool:
    if host in ("localhost",):
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def request(url: str, *, method: str = "GET", headers: dict[str, str] | None = None, data: bytes | None = None,
            timeout: float = 60.0) -> tuple[int, dict[str, str], bytes]:
    """One HTTP request to a maker's API: ``(status, headers, body)``. HTTP errors raise
    ``HttpError`` with the maker's message when the body carries one."""
    host = urllib.parse.urlsplit(url).hostname or ""
    if os.environ.get("GUSSET_NO_NETWORK") and not _loopback(host):
        raise LiveError(f"network access is off (GUSSET_NO_NETWORK); not contacting {host}")
    hdrs = {"User-Agent": USER_AGENT, **(headers or {})}
    req = urllib.request.Request(url, data=data, method=method, headers=hdrs)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310 - makers.toml / env URLs
            return resp.status, {k.lower(): v for k, v in resp.headers.items()}, resp.read()
    except urllib.error.HTTPError as exc:
        raw = exc.read()
        try:
            body = json.loads(raw.decode("utf-8"))
        except ValueError:
            body = raw.decode("utf-8", errors="replace")[:500]
        msg = body
        if isinstance(body, dict):
            err = body.get("error")
            msg = (err.get("message") if isinstance(err, dict) else err) or body.get("message") or body
        raise HttpError(exc.code, f"HTTP {exc.code} from {host}: {msg}", body) from exc
    except urllib.error.URLError as exc:
        raise LiveError(f"could not reach {host}: {exc.reason}") from exc


def api_url(maker_id: str, default: str) -> str:
    """The maker's API base: ``GUSSET_<MAKER>_API`` (tests point it at a mock) or makers.toml's."""
    env = os.environ.get(f"GUSSET_{maker_id.upper()}_API")
    if env:
        return env.rstrip("/")
    from ..processes import data

    return str(data.maker_table(maker_id).get("api_url") or default).rstrip("/")


# ------------------------------------------------------------------ consent


def _consent_path(root: Path) -> Path:
    return Path(root) / LIVE_DIR / CONSENT_FILE


def consents(root: Path) -> dict[str, dict[str, Any]]:
    """``{maker: {"allowed": bool, "at": iso}}`` for the project (empty: never asked)."""
    path = _consent_path(root)
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {k: v for k, v in doc.items() if isinstance(v, dict)}


def consent(root: Path, maker_id: str) -> bool | None:
    """True or False when the user answered for this project, None when never asked."""
    entry = consents(root).get(maker_id)
    return None if entry is None else bool(entry.get("allowed"))


def set_consent(root: Path, maker_id: str, allowed: bool | None) -> dict[str, Any]:
    """Record the user's answer (None forgets it, so Gusset asks again)."""
    doc = consents(root)
    if allowed is None:
        doc.pop(maker_id, None)
    else:
        doc[maker_id] = {"allowed": bool(allowed), "at": now()}
    path = _consent_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(doc, indent=1, sort_keys=True), encoding="utf-8")
    return doc


# -------------------------------------------------------------------- cache


def now() -> str:
    return dt.datetime.now(dt.UTC).replace(microsecond=0).isoformat()


def part_hash(source: str, provenance: dict[str, Any], stock_id: Any = None) -> str:
    """What a live result depends on: the part's source, its built provenance (process, material,
    thickness or profile, maker) and the maker's stock row."""
    blob = json.dumps({"source": source, "provenance": provenance, "stock": stock_id}, sort_keys=True,
                      default=str)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def maker_dir(root: Path, maker_id: str) -> Path:
    return Path(root) / LIVE_DIR / maker_id


def read_cached(root: Path, maker_id: str, part: str) -> dict[str, Any] | None:
    try:
        return json.loads((maker_dir(root, maker_id) / f"{part}.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def write_cached(root: Path, maker_id: str, part: str, result: dict[str, Any]) -> None:
    d = maker_dir(root, maker_id)
    d.mkdir(parents=True, exist_ok=True)
    (d / f"{part}.json").write_text(json.dumps(result, indent=1, default=str), encoding="utf-8")


def read_state(root: Path, maker_id: str) -> dict[str, Any]:
    """Per project, per maker state that is not a secret (OSH Cut's cart guids, RMFG's project id)."""
    try:
        return json.loads((maker_dir(root, maker_id) / "state.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def write_state(root: Path, maker_id: str, state: dict[str, Any]) -> None:
    d = maker_dir(root, maker_id)
    d.mkdir(parents=True, exist_ok=True)
    (d / "state.json").write_text(json.dumps(state, indent=1, sort_keys=True), encoding="utf-8")


def finding(severity: str, code: str, message: str, **extra: Any) -> dict[str, Any]:
    sev = severity if severity in SEVERITIES else "warning"
    return {"severity": sev, "code": code, "message": message, **{k: v for k, v in extra.items() if v is not None}}


def summarize(findings: list[dict[str, Any]]) -> dict[str, int]:
    return {s + "s": sum(1 for f in findings if f["severity"] == s) for s in SEVERITIES}


class LiveClient:
    """A maker's API, used by ``ProjectService.maker_quote`` and ``prepare_cart``.

    ``quote(root, item)`` checks and prices one part and returns ``{"findings": [...], "price":
    {...} | None, ...}``; ``cart(root, items)`` puts parts in a cart for the user and returns
    ``{"cart_url": ..., ...}``. An item is ``{"part", "file" (a STEP path), "qty", "provenance",
    "stock" (the maker's stock row), "hash"}``. Neither checks out or pays.
    """

    maker_id = ""

    def quote(self, root: Path, item: dict[str, Any]) -> dict[str, Any]:  # pragma: no cover - interface
        raise NotImplementedError

    def cart(self, root: Path, items: list[dict[str, Any]]) -> dict[str, Any]:  # pragma: no cover
        raise NotImplementedError


def client(maker) -> LiveClient | None:
    """The live client of a maker (``quote = "live"``): built-ins here, an addon's from its
    ``live_client()``."""
    if getattr(maker, "quote", None) != "live":
        return None
    factory = getattr(maker, "live_client", None)
    if callable(factory):
        return factory()
    if maker.id == "oshcut":
        from .oshcut_api import OshCutClient

        return OshCutClient()
    if maker.id == "rmfg":
        from .rmfg_api import RmfgClient

        return RmfgClient()
    if maker.id == "arthan":
        from .arthan_api import ArthanClient

        return ArthanClient()
    return None

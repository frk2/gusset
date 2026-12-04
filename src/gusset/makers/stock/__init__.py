"""Every maker's stock, downloaded on the user's machine and kept recent.

No maker's stock ships with Gusset. Each maker with a public, documented source has one downloader
(``StockSource``: ``oshcut.py``, ``rmfg.py``, ``sendcutsend.py``). The downloader writes
``stock_<maker>.toml`` into Gusset's maker data folder (``data.maker_data_dir()``), on first use, when the
copy is older than the setting (7 days by default) on start, and when the user asks. A maker whose data
cannot be fetched under its terms is curated by Gusset instead (``CURATED``: JLCCNC, whose numeric limits
are ``data/jlccnc.toml``; docs/licenses.md).

Beside each stock file, ``stock_<maker>.meta.json`` records when it was last checked, the validators for
conditional requests (ETag, Last-Modified) and the last failure. A failed or broken download never touches
the last good copy, and nothing retries in a loop: one attempt per refresh (the app's start, the user's
Refresh, the agent's ``maker_stock``).

A new maker plugs in the same way: a ``StockSource`` subclass registered in ``SOURCES`` (or returned by an
addon Maker's ``stock_source()``), and ``stock = "stock_<id>"`` with a ``stock_url`` in its makers.toml table.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import re
import threading
import tomllib
from pathlib import Path
from typing import Any

from .base import StockSource
from .http import Http, Offline, StockError

DEFAULT_MAX_AGE_DAYS = 7
AUTO_ENV = "GUSSET_STOCK_AUTO"  # "0": no refresh on start (tests); the user's setting otherwise
SETTINGS_FILE = "settings.json"
# maker id -> its packaged data file (gusset/data/<file>.toml): data Gusset keeps as its own curated facts
CURATED = {"jlccnc": "jlccnc"}
_LOCKS: dict[str, threading.Lock] = {}
_LOCKS_GUARD = threading.Lock()


def _sources() -> dict[str, type[StockSource]]:
    from .fabworks import Fabworks
    from .oshcut import OshCut
    from .rmfg import Rmfg
    from .sendcutsend import SendCutSend

    return {s.maker: s for s in (OshCut, Rmfg, SendCutSend, Fabworks)}


SOURCES: dict[str, type[StockSource]] = {}


def register(cls: type[StockSource]) -> None:
    """Add a maker's downloader (an addon's, or a test's)."""
    SOURCES[cls.maker] = cls


def source(maker: str) -> StockSource | None:
    """The maker's downloader, or None (no stock, curated data, or Homegrown)."""
    if not SOURCES:
        SOURCES.update(_sources())
    if maker in SOURCES:
        return SOURCES[maker]()
    from .. import registry

    m = registry.get(maker)
    hook = getattr(m, "stock_source", None) if m is not None else None
    return hook() if callable(hook) else None


def makers_with_stock() -> list[str]:
    """Every maker whose stock Gusset downloads or curates, in makers.toml order (addons after)."""
    from .. import registry

    out = []
    for m in registry.makers().values():
        if m.stock and (m.id in CURATED or m.origin == "added" or source(m.id) is not None):
            out.append(m.id)
    return out


# ------------------------------------------------------------------ files


def _dir() -> Path:
    from ...processes import data

    return data.maker_data_dir()


def stock_path(maker: str) -> Path:
    from ...processes import data

    name = data.maker_table(maker).get("stock") or f"stock_{maker}"
    return _dir() / f"{name}.toml"


def _meta_path(maker: str) -> Path:
    return stock_path(maker).with_suffix(".meta.json")


def read_meta(maker: str) -> dict[str, Any]:
    try:
        return json.loads(_meta_path(maker).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _write_atomic(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".part")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def _write_meta(maker: str, meta: dict[str, Any]) -> None:
    _write_atomic(_meta_path(maker), json.dumps(meta, indent=1, sort_keys=True))


def _now() -> dt.datetime:
    return dt.datetime.now(dt.UTC).replace(microsecond=0)


def _parse(ts: str | None) -> dt.datetime | None:
    if not ts:
        return None
    try:
        t = dt.datetime.fromisoformat(ts)
    except ValueError:
        return None
    return t if t.tzinfo else t.replace(tzinfo=dt.UTC)


# --------------------------------------------------------------- settings


def settings() -> dict[str, Any]:
    """``{"max_age_days": 7}``: stock older than this is refreshed on start (0: only missing stock)."""
    try:
        doc = json.loads((_dir() / SETTINGS_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        doc = {}
    age = doc.get("max_age_days", DEFAULT_MAX_AGE_DAYS)
    if not isinstance(age, (int, float)) or isinstance(age, bool) or age < 0:
        age = DEFAULT_MAX_AGE_DAYS
    return {"max_age_days": int(age)}


def set_max_age(days: int) -> dict[str, Any]:
    if not isinstance(days, int) or days < 0 or days > 365:
        raise StockError("the stock age must be 0 to 365 days")
    doc = {**settings(), "max_age_days": days}
    _write_atomic(_dir() / SETTINGS_FILE, json.dumps(doc, indent=1))
    return doc


def auto_refresh_enabled() -> bool:
    return os.environ.get(AUTO_ENV, "1") != "0"


# ------------------------------------------------------------------ state


def _age_text(seconds: float) -> str:
    if seconds < 3600:
        return f"{max(1, int(seconds // 60))} min ago"
    if seconds < 86400 * 2:
        return f"{int(seconds // 3600)} h ago"
    return f"{int(seconds // 86400)} days ago"


def status(maker: str, max_age_days: int | None = None) -> dict[str, Any]:
    """One maker's stock: ``state`` (``up to date``, ``stale``, ``not downloaded``, ``failed``, ``curated``),
    ``url``, ``updated`` (ISO time the copy was last confirmed current), ``age_days``, ``age``, ``error``
    (the last failure's reason), ``path`` and the counts of materials, sheet gauges and tubes."""
    from ...processes import data

    table = data.maker_table(maker)
    out: dict[str, Any] = {"maker": maker, "name": table.get("name", maker), "stock": table.get("stock")}
    if table.get("origin") == "added":
        doc = data.load(table["stock"]) if table.get("stock") else {"material": {}}
        sources = list(table.get("sources", []))
        return {**out, "state": "added", "url": sources[0] if sources else table.get("homepage", ""),
                "updated": table.get("added"), "added": table.get("added"), "error": None,
                "path": str(data.added_path()), "downloadable": False, **_counts(doc)}
    if maker in CURATED:
        doc = data.load(table["stock"])
        src = doc.get("source", {})
        return {**out, "state": "curated", "url": src.get("url", ""), "updated": src.get("curated"),
                "curated": src.get("curated"), "error": None, "path": None, "downloadable": False,
                **_counts(doc)}
    src = source(maker)
    if src is None:
        return {**out, "state": "none", "downloadable": False}
    path = stock_path(maker)
    meta = read_meta(maker)
    max_age = settings()["max_age_days"] if max_age_days is None else max_age_days
    out.update(url=src.url, urls=src.urls(), path=str(path), downloadable=True, error=None, updated=None,
               age_days=None, age=None, conditional=src.conditional)
    have = path.is_file()
    if have and meta.get("cache_version", 1) != src.cache_version:
        out["cache_outdated"] = True
    if have:
        checked = _parse(meta.get("checked"))
        if checked is None:  # a copy from before the metadata (or written by hand): its file time
            checked = dt.datetime.fromtimestamp(path.stat().st_mtime, dt.UTC).replace(microsecond=0)
        age = (_now() - checked).total_seconds()
        out.update(updated=checked.isoformat(), age_days=round(age / 86400, 2), age=_age_text(age),
                   changed=meta.get("changed"))
        doc = data.load(src.name)
        if doc.get("source", {}).get("broken"):  # edited by hand or damaged: Refresh replaces it
            have = False
            out["error"] = f"the downloaded copy cannot be read ({doc['source']['broken']})"
        else:
            out.update(_counts(doc))
    failed_at = _parse(meta.get("error_at"))
    if meta.get("error") and (not have or failed_at is None or _parse(out["updated"]) is None
                              or failed_at >= _parse(out["updated"])):
        out["error"] = meta["error"]
        out["error_at"] = meta.get("error_at")
    if not have:
        out["state"] = "not downloaded"
    elif out["error"]:
        out["state"] = "failed"
    elif max_age and (out.get("cache_outdated") or out["age_days"] > max_age):
        out["state"] = "stale"
    else:
        out["state"] = "up to date"
    return out


def _counts(doc: dict[str, Any]) -> dict[str, int]:
    mats = doc.get("material", {})
    return {"materials": len(mats), "sheet": sum(len(m.get("sheet", [])) for m in mats.values()),
            "tube": sum(len(m.get("tube", [])) for m in mats.values())}


def statuses(max_age_days: int | None = None) -> list[dict[str, Any]]:
    return [status(m, max_age_days) for m in makers_with_stock()]


def due(max_age_days: int | None = None) -> list[str]:
    """Makers whose stock should be fetched on start: not downloaded, or stale by age or converter version.
    A failed refresh is tried again at the next start if it is still due."""
    out = []
    for st in statuses(max_age_days):
        if not st.get("downloadable"):
            continue
        if st["state"] in ("not downloaded", "stale"):
            out.append(st["maker"])
        elif st["state"] == "failed":
            max_age = settings()["max_age_days"] if max_age_days is None else max_age_days
            if max_age and (st.get("cache_outdated") or st["age_days"] > max_age):
                out.append(st["maker"])
    return out


def missing() -> list[str]:
    return [st["maker"] for st in statuses() if st["state"] == "not downloaded"]


# ---------------------------------------------------------------- refresh

_FETCHED = re.compile(r'^(fetched|generated_at) = .*$', re.M)


def _same(a: str, b: str) -> bool:
    """Two stock texts that differ only in the date they were fetched."""
    return _FETCHED.sub("", a) == _FETCHED.sub("", b)


def _lock(maker: str) -> threading.Lock:
    with _LOCKS_GUARD:
        return _LOCKS.setdefault(maker, threading.Lock())


def refresh(maker: str) -> dict[str, Any]:
    """Fetch one maker's stock now (one attempt). Returns ``{"maker", "result": downloaded | not modified |
    unchanged, "first": bool, "changed": bool, ...status}``; raises ``StockError`` and keeps the last good copy
    when the source cannot be reached or its layout changed."""
    from ...processes import data

    src = source(maker)
    if src is None:
        if maker in CURATED:
            raise StockError(f"{data.maker_table(maker).get('name', maker)}'s data is curated by Gusset; "
                             "there is nothing to download")
        raise StockError(f"{maker!r} has no stock to download")
    lock = _lock(maker)
    if not lock.acquire(blocking=False):
        raise StockError(f"{src.title}'s stock is already being refreshed")
    try:
        path = stock_path(maker)
        meta = read_meta(maker)
        had = path.is_file()
        old = path.read_text(encoding="utf-8") if had else None
        use_validators = had and src.conditional and meta.get("cache_version", 1) == src.cache_version
        http = Http(validators=dict(meta.get("validators", {})) if use_validators else {})
        now = _now().isoformat()
        try:
            text = src.fetch(http)
            if text is None and not use_validators:
                raise StockError(f"{src.title} answered 304 Not Modified, but there is no current copy here")
            if text is not None:
                try:
                    doc = tomllib.loads(text)
                except tomllib.TOMLDecodeError as exc:
                    raise StockError(f"{src.title}'s converted stock does not parse ({exc})") from exc
                counts = _counts(doc)
                if not counts["materials"] or not (counts["sheet"] or counts["tube"]):
                    raise StockError(f"{src.title}'s source gave no sheet or tube stock; the last good copy is kept")
        except StockError as exc:
            meta.update(error=str(exc), error_at=now, attempted=now)
            _write_meta(maker, meta)
            raise
        except Exception as exc:  # noqa: BLE001 - a converter bug or an unexpected answer: never a partial file
            meta.update(error=f"{type(exc).__name__}: {exc}", error_at=now, attempted=now)
            _write_meta(maker, meta)
            raise StockError(f"{src.title}'s stock could not be converted ({type(exc).__name__}: {exc})") from exc
        if text is None:
            result, changed = "not modified", False
        elif old is not None and _same(old, text):
            result, changed = "unchanged", False
        else:
            _write_atomic(path, text)
            result, changed = "downloaded", True
        meta.update(checked=now, attempted=now, error=None, error_at=None, url=src.url, requests=http.requests,
                    result=result, cache_version=src.cache_version)
        if changed:
            meta["downloaded"] = now
        if src.conditional:
            meta["validators"] = {**http.validators, **http.seen}
        _write_meta(maker, meta)
        data.clear_caches()
        return {**_safe_status(maker), "result": result, "first": not had, "changed": changed,
                "requests": http.requests}
    finally:
        lock.release()


def refresh_many(makers: list[str] | None = None) -> dict[str, dict[str, Any]]:
    """Refresh each maker once, in turn (all with stock when ``makers`` is None). A failure is recorded and
    the next maker still runs: ``{maker: result or {"error": ...}}``."""
    out: dict[str, dict[str, Any]] = {}
    for m in makers if makers is not None else [s["maker"] for s in statuses() if s.get("downloadable")]:
        try:
            out[m] = refresh(m)
        except StockError as exc:
            out[m] = {"maker": m, "error": str(exc), "offline": isinstance(exc, Offline), **_safe_status(m)}
    return out


def _safe_status(maker: str) -> dict[str, Any]:
    st = status(maker)
    st.pop("error", None)
    return st


__all__ = ["StockSource", "StockError", "Offline", "Http", "SOURCES", "CURATED", "register", "source", "status",
           "statuses", "due", "missing", "refresh", "refresh_many", "settings", "set_max_age", "stock_path",
           "read_meta", "makers_with_stock", "auto_refresh_enabled", "DEFAULT_MAX_AGE_DAYS"]

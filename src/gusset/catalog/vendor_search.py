"""Run a vendor catalog's search (kind "vendor", e.g. McMaster-Carr): the vendor's own search
(``Vendor.search_page``), over the network, so the panel runs it when the user presses Enter, on a thread, like an
agentic catalog (same interface as ``agentic.AgenticSearch``). ``family`` picks one of the product families a broad
search spans.

The result: ``results`` (hits, ``sources.vendor_hit``), ``total``, ``family`` and ``families`` (``title``, ``count``);
for the panel (``rows=True``) also ``rows``: every row of the family the vendor sent (McMaster sends its whole table),
each hit with its ``columns``, which the panel's spec filter chips narrow in memory (``spec_filters``). It is kept in
memory for the catalog's ``cache_minutes`` (default 10), never on disk: a vendor's data stays out of global caches.
"""

from __future__ import annotations

import inspect
import threading
import time
from collections.abc import Callable
from typing import Any

from .sources import Catalog, CatalogSourceError, vendor_hit

_CACHE: dict[tuple[str, str, str], tuple[float, dict[str, Any]]] = {}
_LOCK = threading.Lock()


class VendorSearchError(RuntimeError):
    pass


def clear_cache() -> None:
    with _LOCK:
        _CACHE.clear()


class VendorSearch:
    """One search of one vendor catalog. ``progress(text)`` is called from the run's thread."""

    def __init__(self, cat: Catalog, query: str, progress: Callable[[str], None] | None = None,
                 family: str | None = None, by_agent: bool = False, filters: dict[str, str] | None = None,
                 rows: bool = False):
        if cat.kind != "vendor":
            raise CatalogSourceError(f"{cat.id} is not a vendor catalog")
        self.cat = cat
        self.query = " ".join(query.split())
        self.family = (family or "").strip() or None
        self.filters = {str(k).strip(): str(v).strip() for k, v in (filters or {}).items() if str(k).strip()} or None
        self.progress = progress or (lambda _t: None)
        self.by_agent = by_agent  # the agent's catalog_search: the vendor's policy must allow the agent
        self.rows = rows  # the panel: every row, for its spec filters
        self.cancelled = False

    def cancel(self) -> None:
        """The request in flight finishes, but its result is dropped."""
        self.cancelled = True

    def _key(self) -> tuple[str, str, str, str]:
        return (self.cat.id, self.query.lower(), (self.family or "").lower(),
                repr(sorted((k.lower(), v.lower()) for k, v in (self.filters or {}).items())))

    def run(self, use_cache: bool = True) -> dict[str, Any]:
        from .. import vendors

        if not self.query:
            return {"catalog": self.cat.id, "query": "", "results": []}
        minutes = float(self.cat.definition.get("cache_minutes", 10))
        if use_cache:
            with _LOCK:
                hit = _CACHE.get(self._key())
            if hit and time.time() - hit[0] < minutes * 60:
                return self._shown({**hit[1], "cached": True})
        v = vendors.get(self.cat.vendor or "")
        if v is None:
            raise VendorSearchError(f"{self.cat.name}: vendor {self.cat.vendor!r} is not registered")
        limit = int(self.cat.definition.get("results", 8))
        started = time.monotonic()
        self.progress(f"searching {v.name} for “{self.query}”" + (f" in {self.family}" if self.family else "") + "…")
        try:
            v.require("search", by_agent=self.by_agent)
            every = "every_row" in inspect.signature(v.search_page).parameters  # an addon may predate it
            page = v.search_page(self.query, limit, family=self.family, filters=self.filters,
                                 **({"every_row": True} if every else {}))
        except vendors.VendorError as exc:
            raise VendorSearchError(str(exc)) from exc
        if self.cancelled:
            raise VendorSearchError("cancelled")
        hits = [vendor_hit(self.cat, p, i) for i, p in enumerate(page.get("products") or [])]
        result: dict[str, Any] = {"catalog": self.cat.id, "query": self.query, "results": hits[:limit], "rows": hits,
                                  "total": int(page.get("total") or len(hits)), "families": page.get("families") or [],
                                  "seconds": round(time.monotonic() - started, 1)}
        if page.get("family"):
            result["family"] = page["family"]
        if page.get("note"):
            result["note"] = page["note"]
        if self.family:
            result["picked_family"] = self.family
        if self.filters:
            result["filters"] = self.filters
        if hits or result["families"]:
            with _LOCK:
                _CACHE[self._key()] = (time.time(), result)
        return self._shown(result)

    def _shown(self, result: dict[str, Any]) -> dict[str, Any]:
        """The result for this caller: the panel gets every row; the agent only the rows shown, without columns."""
        if self.rows:
            return result
        out = {k: v for k, v in result.items() if k != "rows"}
        out["results"] = [{k: v for k, v in h.items() if k != "columns"} for h in result["results"]]
        if self.by_agent and len(result["rows"]) > len(out["results"]):
            # A family can switch units midway down the table. Show a sample even
            # for columns that don't appear in the first page of key specs.
            from .spec_filters import row_columns

            examples: dict[str, list[str]] = {}
            for row in result["rows"]:
                for key, value in row_columns(row).items():
                    if key not in examples and len(examples) >= 16:
                        continue
                    values = examples.setdefault(key, [])
                    if len(values) < 3 and value not in values:
                        values.append(value)
            if examples:
                out["filter_examples"] = examples
        return out

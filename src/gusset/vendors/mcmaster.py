"""McMaster-Carr, through ``mcmaster-cli`` (the ``mcmaster`` package), by the rules in docs/design.md
("McMaster-Carr rules").

* Search: McMaster's own catalog search (``search_page``): the product family's rows with their part numbers, specs
  and McMaster's price basis, and the other families a broad search spans. The Components panel runs it on Enter
  (the McMaster-Carr catalog, ``data/catalogs/mcmaster.toml``, kind "vendor"); the agent with ``catalog_search``.
* Lookup, price and CAD by part number (``vendor_lookup``, ``vendor_fetch_cad``, Get STEP and Drop in in the
  panel): the STEP goes straight into the project.
* Session: made once every few hours by Gusset's Qt WebEngine (``mcmaster_session``), cached in Gusset's cache
  folder; mcmaster-cli speaks plain HTTP after that.
* Policy: McMaster's CAD may not be redistributed, so it stays in its project (git-ignored, never in My library,
  never cached outside the project). No product images (a placeholder in the panel).

Tests and CI never reach McMaster: ``GUSSET_MCMASTER_STANDIN`` names a JSON file of searches and items (and the STEP
file of each) that a stand-in client serves instead, and ``GUSSET_NO_NETWORK`` refuses McMaster without it.
"""

from __future__ import annotations

import functools
import json
import os
import re
import shutil
import threading
import tomllib
import urllib.parse
from importlib import resources
from pathlib import Path
from typing import Any

from .base import Product, Vendor, VendorError, VendorPolicy

STANDIN_ENV = "GUSSET_MCMASTER_STANDIN"
NO_NETWORK_ENV = "GUSSET_NO_NETWORK"
# Grid columns that are placeholders for McMaster's stacked attributes (mcmaster-cli names them group_1, pack ...).
_GENERIC_COLUMN = re.compile(r"^(group_\d+|pack|gs \d+.*)$", re.IGNORECASE)


@functools.cache
def _data() -> dict[str, Any]:
    text = resources.files("gusset.data").joinpath("vendors.toml").read_text(encoding="utf-8")
    return tomllib.loads(text)["mcmaster"]


def product_url(part_number: str) -> str:
    """A part's product page, kept as text in component.toml ([source] url)."""
    return _data()["product_url"].format(part_number=urllib.parse.quote(part_number.strip().upper(), safe=""))


def is_part_number(text: str) -> bool:
    return re.fullmatch(_data()["part_number"], (text or "").strip().upper()) is not None


def from_filename(path: str | Path) -> dict[str, str | None]:
    """What a downloaded file's name says: McMaster names its CAD files ``<part number>_<description>``
    (e.g. ``91290A115_Black-Oxide Alloy Steel Socket Head Screw.STEP``)."""
    v = McMasterVendor.__new__(McMasterVendor)  # the text helpers need no settings
    name = Path(path).name
    return {"part_number": v.part_number_from(None, name), "description": v.description_from(name)}


TERMS = ("McMaster's terms allow its CAD only for deciding whether to buy and never to be redistributed or made "
         "available to others")


def key_specs(specs: dict[str, Any], limit: int | None = None) -> dict[str, str]:
    """A row's spec columns worth a result line: McMaster's grid order, placeholders and empty cells left out."""
    limit = int(_data()["client"]["spec_columns"]) if limit is None else limit
    out: dict[str, str] = {}
    for k, v in specs.items():
        if _GENERIC_COLUMN.match(str(k)) or v in (None, "", "—", "-"):
            continue
        out[str(k)] = str(v)
        if len(out) >= limit:
            break
    return out


class McMasterVendor(Vendor):
    id = "mcmaster"
    name = "McMaster-Carr"
    homepage = _data()["homepage"]
    capabilities = frozenset({"search", "lookup", "cad", "price"})
    policy = VendorPolicy(cad_redistributable=False, may_add_to_library=False, may_cache_globally=False,
                          agent_may_fetch=True, product_images=False, terms=TERMS)
    requires_part_number = True
    part_number_pattern = r"^[0-9]{3,5}[A-Z][0-9]{1,4}$"
    web_hosts = ("mcmaster.com",)

    def __init__(self) -> None:
        super().__init__()
        self._client = None
        self._lock = threading.RLock()  # one request at a time: mcmaster-cli's session is not shared across threads

    @staticmethod
    def data() -> dict[str, Any]:
        return _data()

    # -------------------------------------------------------------- the client
    def client(self):
        """mcmaster-cli's client with Gusset's session (or the tests' stand-in). Made on first use: the first
        request may make a session (a few seconds of Qt WebEngine in a child process)."""
        with self._lock:
            if self._client is None:
                standin = os.environ.get(STANDIN_ENV)
                if standin:
                    self._client = StandinClient(Path(standin))
                elif os.environ.get(NO_NETWORK_ENV):
                    raise VendorError(f"network access is off ({NO_NETWORK_ENV}); not contacting McMaster-Carr")
                else:
                    self._client = self._real_client()
            return self._client

    def _real_client(self):
        from mcmaster import McMaster

        from .mcmaster_session import gusset_session_class, session_file

        cfg = _data()["client"]
        try:
            session = gusset_session_class()(session_file=session_file(), timeout=float(cfg["timeout_s"]),
                                             min_interval=float(cfg["min_interval_s"]),
                                             max_age=float(_data()["session"]["max_age_h"]) * 3600)
        except Exception as exc:  # noqa: BLE001 - mcmaster-cli's SessionError, a network error: the user reads it
            raise VendorError(_error_text(exc)) from exc
        client = McMaster.__new__(McMaster)  # McMaster() would make its own session (with Playwright): ours instead
        client.session = session
        client._items = {}
        return client

    def reset(self) -> None:
        """Drop the client (the next request makes or loads a session again)."""
        with self._lock:
            if self._client is not None:
                try:
                    self._client.close()
                except Exception:  # noqa: BLE001 - closing a dead session
                    pass
            self._client = None

    def status(self) -> dict[str, Any]:
        out = super().status()
        out["text"] = "Search, prices and STEP from McMaster-Carr (no account needed)"
        return out

    def _call(self, what: str, fn):
        """Run one mcmaster-cli call; its errors become VendorError with words for the user."""
        with self._lock:
            client = self.client()
            try:
                return fn(client)
            except VendorError:
                raise
            except Exception as exc:  # noqa: BLE001 - mcmaster-cli's errors, httpx's
                raise VendorError(f"McMaster-Carr {what}: {_error_text(exc)}") from exc

    # -------------------------------------------------------------- pages
    def product_url(self, part_number: str) -> str:
        return product_url(part_number)

    # -------------------------------------------------------------- search, lookup, price, CAD
    def search_page(self, query: str, limit: int = 10, family: str | None = None,
                    filters: dict[str, str] | None = None, every_row: bool = False) -> dict[str, Any]:
        from mcmaster.errors import NoResults

        query = (query or "").strip()
        if not query:
            return {"products": [], "total": 0, "families": []}

        def run(c):
            try:
                return c.search(query, limit=None if every_row else (limit or None), family=family or None,
                                filters=filters or None)
            except NoResults as exc:
                text = str(exc)
                # McMaster read the query as a spec rather than a search term
                # ("608" → a bearing trade number): keep the reason so the panel
                # and the agent can tell the user what to type.
                return text if text != f"no results for {query!r}" else None

        res = self._call("search", run)
        if res is None:
            return {"products": [], "total": 0, "families": []}
        if isinstance(res, str):
            return {"products": [], "total": 0, "families": [], "note": res}
        rows = res.listings[:int(_data()["client"]["filter_rows"])] if every_row else res.listings[:limit or None]
        products = [self._product(listing, res.product_family, every_row) for listing in rows]
        families = [{"title": f.title, "count": int(f.product_count or 0)} for f in res.families if f.title]
        out: dict[str, Any] = {"products": products, "total": int(res.total or len(products)), "families": families}
        if res.product_family:
            out["family"] = res.product_family
        return out

    def search(self, query: str, limit: int = 10) -> list[Product]:
        return self.search_page(query, limit)["products"]

    def _product(self, listing, family: str | None, columns: bool = False) -> Product:
        pn = self.normalize(listing.part_number)
        specs = key_specs(listing.specs or {})
        fam = listing.product_family or family or ""
        return Product(part_number=pn, description=fam, product_url=listing.url or self.product_url(pn), specs=specs,
                       price_text=_price_text(listing.price_text, listing.package_quantity), family=fam,
                       columns=key_specs(listing.specs or {}, limit=10**6) if columns else {})

    def lookup(self, part_number: str) -> Product:
        pn = self.normalize(part_number)
        def fetch(c):
            from mcmaster.errors import AuthenticationError

            cached = getattr(c, "_items", {}).get(pn)
            try:  # an item read for a download has no price: read it again with its price
                return c.item(pn, include_stock=False, use_cache=cached is not None and cached.price_text is not None)
            except AuthenticationError:  # McMaster's bot check refuses the price request at times: the part without
                return c.item(pn, include_stock=False, include_price=False)

        item = self._call(f"lookup of {pn}", fetch)
        cad = sorted({_cad_format(f) for f in item.cad_files if _cad_format(f)})
        price = [{"quantity": b.quantity, "price": b.price, "price_text": b.price_text} for b in item.price_breaks]
        crumbs = [c for c in (item.breadcrumbs or []) if c and self.normalize(c) != pn]  # the last is the part itself
        return Product(part_number=pn, description=item.title or item.short_title or "",
                       family=crumbs[-1] if crumbs else "", product_url=item.url or self.product_url(pn),
                       specs=dict(item.specs or {}), price=price or None, price_text=item.price_text or "", cad=cad,
                       status="discontinued" if item.discontinued else "")

    def title(self, part_number: str) -> str:
        """The part's title without a price request (the item a download just read, when there is one)."""
        pn = self.normalize(part_number)
        item = self._call(f"lookup of {pn}", lambda c: c.item(pn, include_stock=False, include_price=False))
        return item.title or item.short_title or ""

    def price(self, part_number: str) -> list[dict[str, Any]]:
        return self.lookup(part_number).price or []

    def fetch_cad(self, part_number: str, dest: Path, fmt: str = "step") -> Path:
        pn = self.normalize(part_number)
        dest.mkdir(parents=True, exist_ok=True)
        paths = self._call(f"STEP of {pn}", lambda c: c.download_cad(pn, dest, fmt=fmt, overwrite=True))
        steps = [Path(p) for p in paths if Path(p).suffix.lower() in (".step", ".stp")]
        if not steps:
            raise VendorError(f"McMaster-Carr has no STEP file for {pn}")
        return steps[0]


def _price_text(text: str | None, package: int | None) -> str:
    text = (text or "").strip()
    if text and package and package > 1 and "per" not in text:
        return f"{text} per pack of {package}"
    return text


def _cad_format(f) -> str | None:
    ext = (getattr(f, "extension", "") or "").upper()
    if ext in ("STEP", "STP"):
        return "step-simplified" if getattr(f, "simplified", False) else "step"
    return ext.lower() or None


def _error_text(exc: Exception) -> str:
    text = str(exc).strip().splitlines()
    name = type(exc).__name__
    if name == "NotFound":
        return "no such part number"
    return (text[0] if text else name)[:300]


# ---------------------------------------------------------------------- tests: the stand-in client
class StandinClient:
    """What tests use instead of mcmaster-cli's client (``GUSSET_MCMASTER_STANDIN``): a JSON file with ``searches``
    (query → ``total``, ``product_family``, ``families`` [{title, product_count}], ``listings`` [{part_number, specs,
    price_text, package_quantity, url}], and ``by_family`` {family word → the same}) and ``items`` (part number →
    ``title``, ``specs``, ``price_text``, ``price_breaks`` [{quantity, price_text, price}], ``step``: a STEP file path,
    relative to the JSON file). It never touches the network; each call is appended to ``calls`` in a sibling file
    ``<name>.calls.jsonl`` so a test (in any process) can see what Gusset asked."""

    def __init__(self, path: Path):
        self.path = path
        self.data = json.loads(path.read_text(encoding="utf-8"))

    def _log(self, **call: Any) -> None:
        with open(self.path.with_suffix(".calls.jsonl"), "a", encoding="utf-8") as f:
            f.write(json.dumps(call) + "\n")

    def search(self, query: str, limit: int | None = None, family: str | None = None,
               filters: dict[str, str] | None = None, **_):
        from mcmaster import models
        from mcmaster.errors import NoResults

        self._log(call="search", query=query, family=family, **({"filters": filters} if filters else {}))
        entry = (self.data.get("searches") or {}).get(query.strip().lower())
        if entry is None:
            raise NoResults(query)
        if family:
            fam = next((v for k, v in (entry.get("by_family") or {}).items() if family.lower() in k.lower()), None)
            entry = fam or entry
        listings = [models.Listing(part_number=r["part_number"], specs=r.get("specs") or {},
                                   price_text=r.get("price_text"), package_quantity=r.get("package_quantity"),
                                   url=r.get("url", ""), product_family=entry.get("product_family"))
                    for r in entry.get("listings") or []]
        if filters:  # as mcmaster-cli's own check: each value within its column's text
            listings = [li for li in listings if all(str(v).lower() in str(li.specs.get(k, "")).lower()
                                                      for k, v in filters.items())]
        families = [models.Family(title=f["title"], product_count=f.get("product_count", 0))
                    for f in entry.get("families") or []]
        return models.SearchResults(query=query, total=entry.get("total", len(listings)), listings=listings[:limit],
                                    product_family=entry.get("product_family"), families=families)

    def _item(self, part_number: str) -> dict[str, Any]:
        from mcmaster.errors import NotFound

        item = (self.data.get("items") or {}).get(part_number)
        if item is None:
            raise NotFound(part_number)
        return item

    def item(self, part_number: str, include_price: bool = True, **_):
        from mcmaster import models
        from mcmaster.errors import AuthenticationError

        self._log(call="item", part_number=part_number, price=include_price)
        if include_price and part_number.upper() in self.data.get("price_refused", []):
            raise AuthenticationError("McMaster's bot check refused this request even after two fresh sessions.")
        d = self._item(part_number)
        cad = [models.CadFile(name="3-D STEP", extension="STEP", dimension="3-D")] if d.get("step") else []
        priced = include_price  # without its price request, a part has no price (as mcmaster-cli's)
        return models.Item(part_number=part_number, title=d.get("title", ""), specs=d.get("specs") or {},
                           price_text=d.get("price_text") if priced else None, cad_files=cad,
                           url=product_url(part_number),
                           price_breaks=[models.PriceBreak(**b) for b in d.get("price_breaks") or []] if priced else [])

    def download_cad(self, part_number: str, dest, fmt: str = "step", **_):
        from mcmaster.errors import DownloadError

        self._log(call="download_cad", part_number=part_number, fmt=fmt)
        d = self._item(part_number)
        if not d.get("step"):
            raise DownloadError(f"{part_number} has no STEP")
        target = Path(dest) / f"{part_number}.step"
        shutil.copyfile(self.path.parent / d["step"], target)
        return [target]

    def close(self) -> None:
        pass

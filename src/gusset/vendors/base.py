"""The vendor addon interface. A vendor is a class like ``McMasterVendor``: what it can do
(``capabilities``), what its terms allow (``policy``), the settings it needs (secrets go to the OS
keyring), its product pages (as text, opened in the user's own browser), and, where the vendor offers
them, search, lookup, price and CAD fetch. Gusset's core (the catalog tools, the Components panel, My library, the import
path, the agent tools) only talks to this interface, so a new vendor is one class registered
through the ``gusset.vendors`` entry point group (see ``registry``).

Capabilities:
  search  ``search(query)`` returns products (``search_page`` also the product families it spans)
  lookup  ``lookup(part_number)`` returns one product's description, specs and CAD links
  cad     ``fetch_cad(part_number, dest)`` saves the product's STEP for the import
  price   ``price(part_number)``
A capability in ``needs_settings`` is only available once the vendor is configured.
"""

from __future__ import annotations

import re
import urllib.parse
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, ClassVar

CAPABILITIES = ("search", "lookup", "cad", "price")
# How a vendor's CAD entered a project ([source] cad_origin; provenance.py also accepts "in_app_download", a STEP
# downloaded in the in-app browser Gusset had until 2026-12-09).
ORIGIN_DROPPED = "user_download"  # a file the user downloaded with their own browser and dropped
ORIGIN_API = "vendor_api"  # fetched through the vendor addon (vendor_fetch_cad; McMaster: mcmaster-cli)


class VendorError(RuntimeError):
    """A vendor operation failed; the text is for the user or the agent."""


class NotConfigured(VendorError):
    pass


class NotSupported(VendorError):
    pass


class NotAllowed(VendorError):
    pass


class RateLimited(VendorError):
    def __init__(self, message: str, retry_at: float | None = None):
        super().__init__(message)
        self.retry_at = retry_at


@dataclass(frozen=True)
class VendorPolicy:
    """What the vendor's terms allow with its CAD and data.

    cad_redistributable  the model may be shared with the project (committed, sent to others); when
                         false Gusset git-ignores ``components/<name>/model.step`` and offers to
                         re-fetch it by part number when it is missing
    may_add_to_library   the component may go into My library (reused across projects)
    may_cache_globally   the CAD or data may be cached outside the project
    agent_may_fetch      the agent may call the vendor's tools (lookup, fetch, search) itself
    product_images       Gusset may fetch the vendor's product images for catalog results (an agentic
                         catalog's background browser, a local catalog's image URL); when false no image is
                         ever fetched from the vendor's hosts and its rows show a placeholder
    """

    cad_redistributable: bool = True
    may_add_to_library: bool = True
    may_cache_globally: bool = True
    agent_may_fetch: bool = True
    product_images: bool = True
    terms: str = ""  # one sentence on the terms, shown with a refusal

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class SettingField:
    """One field of the vendor's page in Settings → Vendors. ``secret`` fields live in the OS keyring
    only; the others in Gusset's per-user settings file."""

    key: str
    label: str
    kind: str = "text"  # text | password | file
    secret: bool = False
    required: bool = True
    help: str = ""
    file_filter: str = ""


@dataclass
class Product:
    """A vendor's product as lookup or search returns it."""

    part_number: str
    description: str = ""
    product_url: str = ""
    specs: dict[str, Any] = field(default_factory=dict)
    price: list[dict[str, Any]] | None = None
    price_text: str = ""  # the vendor's own price and basis, e.g. "$13.23 per pack of 100"
    family: str = ""  # the vendor's product family, e.g. "Ball Bearings"
    cad: list[str] = field(default_factory=list)  # formats offered, e.g. ["step"]
    status: str = ""
    columns: dict[str, str] = field(default_factory=dict)  # a search row's every spec column (the panel's filters)

    def to_dict(self) -> dict[str, Any]:
        return {k: v for k, v in asdict(self).items() if v not in (None, "", [], {})}


class Vendor:
    """Base class of a vendor addon. Subclasses set the class attributes and override what their
    capabilities need; everything else has a safe default (not supported)."""

    id: ClassVar[str] = ""
    name: ClassVar[str] = ""
    homepage: ClassVar[str] = ""
    capabilities: ClassVar[frozenset[str]] = frozenset()
    needs_settings: ClassVar[frozenset[str]] = frozenset()  # capabilities that need the settings
    policy: ClassVar[VendorPolicy] = VendorPolicy()
    requires_part_number: ClassVar[bool] = False  # an import of this vendor's CAD needs its part number
    part_number_pattern: ClassVar[str] = r"^[A-Z0-9][A-Z0-9\-./]{2,40}$"
    web_hosts: ClassVar[tuple[str, ...]] = ()  # the hosts of product_url

    def __init__(self) -> None:
        from .settings import VendorSettings

        self.settings = VendorSettings(self.id, self.settings_schema())

    # -------------------------------------------------------------- settings
    def settings_schema(self) -> list[SettingField]:
        return []

    def configured(self) -> bool:
        try:
            return all(self.settings.get(f.key) for f in self.settings_schema() if f.required)
        except VendorError:  # no OS keyring here: nothing is configured
            return False

    def available(self) -> set[str]:
        """The capabilities usable now."""
        ok = self.configured()
        return {c for c in self.capabilities if c not in self.needs_settings or ok}

    def status(self) -> dict[str, Any]:
        """For the Components panel and the agent: configured or not, and what it can do now."""
        try:
            missing = [f.label for f in self.settings_schema() if f.required and not self.settings.get(f.key)]
        except VendorError as exc:
            missing = [str(exc)]
        out: dict[str, Any] = {"id": self.id, "name": self.name, "capabilities": sorted(self.capabilities),
                               "available": sorted(self.available()), "policy": self.policy.to_dict()}
        if self.needs_settings:
            out["configured"] = not missing
            out["text"] = ("API configured" if not missing else
                           "API not configured (Settings → Vendors → " + self.name + ")")
        return out

    def sign_out(self) -> None:
        """Forget the session (and the settings' tokens); the settings themselves stay."""

    def test_connection(self) -> dict[str, Any]:
        raise NotSupported(f"{self.name} has nothing to test")

    # -------------------------------------------------------------- pages and part numbers
    def product_url(self, part_number: str) -> str:
        return ""

    def normalize(self, part_number: str) -> str:
        return (part_number or "").strip().upper()

    def is_part_number(self, text: str) -> bool:
        return re.fullmatch(self.part_number_pattern, self.normalize(text)) is not None

    def part_number_from(self, url: str | None = None, filename: str | None = None) -> str | None:
        """The part number of a download: from the file name (``<pn>_<description>.STEP``) or the
        page it came from (a path segment that is a part number)."""
        if filename:
            head = Path(filename).stem.partition("_")[0]
            if self.is_part_number(head):
                return self.normalize(head)
        if url:
            parts = urllib.parse.urlsplit(url)
            if not self.web_hosts or _host_ok(parts.hostname, self.web_hosts):
                for seg in reversed([s for s in parts.path.split("/") if s]):
                    seg = urllib.parse.unquote(seg)
                    if self.is_part_number(seg):
                        return self.normalize(seg)
        return None

    def description_from(self, filename: str) -> str | None:
        stem = Path(filename).stem
        head, _, rest = stem.partition("_")
        text = rest if self.is_part_number(head) else stem
        text = re.sub(r"\s+", " ", text.replace("_", " ").replace("-", " ")).strip()
        return text or None

    # -------------------------------------------------------------- API
    def search(self, query: str, limit: int = 10) -> list[Product]:
        raise NotSupported(f"{self.name} has no search" + (" (its API looks parts up by part number only)"
                                                          if "lookup" in self.capabilities else ""))

    def search_page(self, query: str, limit: int = 10, family: str | None = None,
                    filters: dict[str, str] | None = None, every_row: bool = False) -> dict[str, Any]:
        """A search as the Components panel shows it: ``products``, and where the vendor has them ``total`` (how
        many parts matched), ``family`` (the product family shown) and ``families`` (``title``, ``count``: the
        others the query spans; ``family=`` picks one). ``filters``: spec column → value, where the vendor can narrow by
        them (this default ignores them). ``every_row``: a vendor whose answer holds the family's whole table anyway
        (McMaster) returns every row, each with its ``columns``, for the panel's spec filters (this default ignores
        it: ``limit`` rows)."""
        return {"products": self.search(query, limit)}

    def lookup(self, part_number: str) -> Product:
        raise NotSupported(f"{self.name} has no part lookup")

    def title(self, part_number: str) -> str:
        """The part's name for a component's description (by default its lookup's description)."""
        return self.lookup(part_number).description

    def price(self, part_number: str) -> list[dict[str, Any]]:
        raise NotSupported(f"{self.name} has no price lookup")

    def fetch_cad(self, part_number: str, dest: Path, fmt: str = "step") -> Path:
        raise NotSupported(f"{self.name} has no CAD download")

    def forget(self, part_number: str) -> dict[str, Any]:
        """Release what the vendor keeps for a part (an API subscription)."""
        return {"part_number": part_number, "released": False}

    def subscriptions(self) -> list[str]:
        return []

    # -------------------------------------------------------------- policy text
    def library_refusal(self, component: str) -> str:
        return (f"{component} is {self.name} CAD. {self.policy.terms or self.name + ' does not allow it'}: it stays "
                f"in this project's components/ and never goes into My library. Download it again from "
                f"{self.name} for another project.")

    def require(self, capability: str, by_agent: bool = True) -> None:
        """Raise unless the capability is offered, configured and (for the agent) allowed."""
        if capability not in self.capabilities:
            if capability == "search" and "lookup" in self.capabilities:
                raise NotSupported(f"{self.name} has no search; its API looks parts up by part number only")
            raise NotSupported(f"{self.name} does not offer {capability}")
        if capability in self.needs_settings and not self.configured():
            raise NotConfigured(f"{self.name}'s API is not configured: the user adds their credentials in Settings "
                                f"→ Vendors → {self.name}. Until then, give the user the product page to download "
                                "the STEP themselves; they drop it into Gusset")
        if by_agent and not self.policy.agent_may_fetch:
            raise NotAllowed(f"{self.name}'s terms do not allow the agent to fetch from it; give the user the product "
                             "page to download the STEP themselves")


def _host_ok(host: str | None, allowed: tuple[str, ...]) -> bool:
    host = (host or "").lower()
    return any(host == h or host.endswith("." + h) for h in allowed)

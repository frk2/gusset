"""The vendor addon interface. A vendor is a class like ``McMasterVendor``: what it can do
(``capabilities``), what its terms allow (``policy``), the settings it needs (secrets go to the OS
keyring), the pages the in-app browser opens, and, where the vendor offers an API, search, lookup,
price and CAD fetch. Gusset's core (the catalog tools, the Components panel, My library, the import
path, the agent tools) only talks to this interface, so a new vendor is one class registered
through the ``gusset.vendors`` entry point group (see ``registry``).

Capabilities:
  browse  the in-app browser shows the vendor's site; the user downloads a STEP there
  search  ``search(query)`` returns products (an API with search)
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

CAPABILITIES = ("browse", "search", "lookup", "cad", "price")
# How a vendor's CAD entered a project ([source] cad_origin).
ORIGIN_DROPPED = "user_download"  # a file the user downloaded with their own browser and dropped
ORIGIN_IN_APP = "in_app_download"  # a STEP the user downloaded in Gusset's in-app browser
ORIGIN_API = "vendor_api"  # fetched through the vendor's API (vendor_fetch_cad)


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
    agent_may_fetch      the agent may call the vendor's API tools (lookup, fetch, search) itself;
                         never a scraper: browsing is always the user's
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
    cad: list[str] = field(default_factory=list)  # formats offered, e.g. ["step"]
    status: str = ""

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
    web_hosts: ClassVar[tuple[str, ...]] = ()  # the hosts of browse_url/product_url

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

    # -------------------------------------------------------------- browsing
    def browse_url(self, query: str | None = None) -> str:
        return self.homepage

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

    def lookup(self, part_number: str) -> Product:
        raise NotSupported(f"{self.name} has no part lookup")

    def price(self, part_number: str) -> list[dict[str, Any]]:
        raise NotSupported(f"{self.name} has no price lookup")

    def fetch_cad(self, part_number: str, dest: Path, fmt: str = "step") -> Path:
        raise NotSupported(f"{self.name} has no CAD download")

    def forget(self, part_number: str) -> dict[str, Any]:
        """Release what the vendor keeps for a part (McMaster: the API subscription)."""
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
                                f"→ Vendors → {self.name}. Until then, open {self.name} in Gusset's browser for "
                                "the user (vendor_browse) and let them download the STEP there")
        if by_agent and capability != "browse" and not self.policy.agent_may_fetch:
            raise NotAllowed(f"{self.name}'s terms do not allow the agent to fetch from it; open it in Gusset's "
                             "browser for the user (vendor_browse)")


def _host_ok(host: str | None, allowed: tuple[str, ...]) -> bool:
    host = (host or "").lower()
    return any(host == h or host.endswith("." + h) for h in allowed)

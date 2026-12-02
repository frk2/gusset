"""McMaster-Carr, by the rules in docs/design.md ("McMaster-Carr rules").

* Browse: the in-app browser shows mcmaster.com to the user, opened at the search or product page
  they asked for; the STEP they download there is imported into the project. Gusset never scripts
  the page.
* API (customers McMaster has approved; Settings → Vendors → McMaster-Carr): lookup, price and the
  STEP of a known part number through ``McMasterApi``. No search: McMaster's API has none.
* Catalog: the McMaster-Carr catalog (data/catalogs/mcmaster.toml) finds part numbers and product pages with
  a web search of mcmaster.com; it never loads McMaster's pages.
* Policy: McMaster's CAD may not be redistributed, so it stays in its project (git-ignored, never
  in My library, never cached outside the project); the agent may use the API tools when the user
  configured them, and never browses McMaster itself.
"""

from __future__ import annotations

import functools
import re
import tomllib
import urllib.parse
from importlib import resources
from pathlib import Path
from typing import Any

from .base import Product, SettingField, Vendor, VendorPolicy


@functools.cache
def _data() -> dict[str, Any]:
    text = resources.files("gusset.data").joinpath("vendors.toml").read_text(encoding="utf-8")
    return tomllib.loads(text)["mcmaster"]


def search_url(query: str) -> str:
    """McMaster's search page for a query (the in-app browser opens it)."""
    q = re.sub(r"\s+", " ", (query or "").strip())
    return _data()["search_url"].format(query=urllib.parse.quote(q, safe=""))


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


class McMasterVendor(Vendor):
    id = "mcmaster"
    name = "McMaster-Carr"
    homepage = _data()["homepage"]
    capabilities = frozenset({"browse", "lookup", "cad", "price"})
    needs_settings = frozenset({"lookup", "cad", "price"})
    policy = VendorPolicy(cad_redistributable=False, may_add_to_library=False, may_cache_globally=False,
                          agent_may_fetch=True, product_images=False, terms=TERMS)
    requires_part_number = True
    part_number_pattern = r"^[0-9]{3,5}[A-Z][0-9]{1,4}$"
    web_hosts = ("mcmaster.com",)

    @staticmethod
    def data() -> dict[str, Any]:
        return _data()

    def settings_schema(self) -> list[SettingField]:
        return [
            SettingField("certificate", "Client certificate", kind="file", file_filter="Certificates (*.pfx *.p12 *.pem)",
                         help="The .pfx McMaster issued for its Product Information API (approved customers only)"),
            SettingField("certificate_password", "Certificate password", kind="password", secret=True, required=False),
            SettingField("username", "User name", secret=True, help="Your McMaster account (kept in the OS keyring)"),
            SettingField("password", "Password", kind="password", secret=True),
        ]

    def api(self):
        from .mcmaster_api import McMasterApi

        if getattr(self, "_api", None) is None:
            self._api = McMasterApi(self)
        return self._api

    def reset(self) -> None:
        """Drop the client (after the settings changed)."""
        self._api = None

    # browsing
    def browse_url(self, query: str | None = None) -> str:
        return search_url(query) if query else self.homepage

    def product_url(self, part_number: str) -> str:
        return product_url(part_number)

    # API
    def test_connection(self) -> dict[str, Any]:
        self.reset()
        self.api().login()
        return {"ok": True, "text": "Signed in to McMaster's API"}

    def sign_out(self) -> None:
        if self.configured():
            self.api().logout()
        self.reset()

    def lookup(self, part_number: str) -> Product:
        self.require("lookup", by_agent=False)
        pn = self.normalize(part_number)
        info = self.api().product(pn)
        specs = {}
        for row in info.get("Specifications") or []:
            values = row.get("Values") or []
            specs[str(row.get("Attribute"))] = values[0] if len(values) == 1 else values
        links = [str(link.get("Key", "")) for link in info.get("Links") or []]
        cad = [fmt for fmt, keys in self.data()["api"]["cad_links"].items() if any(k in links for k in keys)]
        return Product(part_number=pn, description=str(info.get("DetailDescription") or info.get("FamilyDescription") or ""),
                       product_url=self.product_url(pn), specs=specs, cad=cad, status=str(info.get("ProductStatus") or ""))

    def price(self, part_number: str) -> list[dict[str, Any]]:
        self.require("price", by_agent=False)
        return self.api().price(self.normalize(part_number))

    def fetch_cad(self, part_number: str, dest: Path, fmt: str = "step") -> Path:
        self.require("cad", by_agent=False)
        pn = self.normalize(part_number)
        data, name = self.api().cad(pn, fmt)
        if not name.lower().endswith((".step", ".stp")):
            name = f"{pn}.step"
        dest.mkdir(parents=True, exist_ok=True)
        path = dest / Path(name).name
        path.write_bytes(data)
        return path

    def subscriptions(self) -> list[str]:
        return self.api().subscriptions() if self.configured() else []

    def forget(self, part_number: str) -> dict[str, Any]:
        self.require("lookup", by_agent=False)
        pn = self.normalize(part_number)
        self.api().unsubscribe(pn)
        return {"part_number": pn, "released": True,
                "text": f"Unsubscribed {pn} from your McMaster API account"}

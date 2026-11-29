"""Acme Parts: a test-only Gusset vendor addon, installed through the ``gusset.vendors`` entry
point (``acme_gusset-0.1.dist-info/entry_points.txt``). It proves a new vendor needs no change to
Gusset's core: it subclasses ``gusset.vendors.Vendor`` and talks to its own API (a local HTTP
server the tests start; ``ACME_API`` is its address). Its API has search, lookup and CAD, and its
terms allow everything (the tests flip the policy to check that Gusset follows it)."""

from __future__ import annotations

import json
import os
import urllib.parse
import urllib.request
from pathlib import Path

from gusset.vendors import NotConfigured, Product, SettingField, Vendor, VendorError, VendorPolicy


class AcmeVendor(Vendor):
    id = "acme"
    name = "Acme Parts"
    homepage = "https://parts.acme.invalid/"
    capabilities = frozenset({"browse", "search", "lookup", "cad"})
    needs_settings = frozenset({"search", "lookup", "cad"})
    policy = VendorPolicy(cad_redistributable=True, may_add_to_library=True, may_cache_globally=True,
                          agent_may_fetch=True, terms="Acme's CAD is free to share")
    part_number_pattern = r"^AC-[0-9]{4}$"
    web_hosts = ("parts.acme.invalid",)

    def settings_schema(self):
        return [SettingField("api_key", "API key", kind="password", secret=True)]

    def browse_url(self, query=None):
        return self.homepage + ("search?q=" + urllib.parse.quote(query) if query else "")

    def product_url(self, part_number):
        return f"{self.homepage}p/{part_number}"

    def _get(self, path):
        key = self.settings.get("api_key")
        if not key:
            raise NotConfigured("Acme needs an API key")
        base = os.environ["ACME_API"]
        req = urllib.request.Request(base + path, headers={"X-Api-Key": key})
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                return resp.read()
        except OSError as exc:
            raise VendorError(f"Acme's API failed: {exc}") from exc

    def search(self, query, limit=10):
        rows = json.loads(self._get("/search?q=" + urllib.parse.quote(query)))
        return [Product(part_number=r["pn"], description=r["title"], product_url=self.product_url(r["pn"]),
                        specs=r.get("specs", {}), cad=["step"]) for r in rows[:limit]]

    def lookup(self, part_number):
        r = json.loads(self._get(f"/parts/{part_number}"))
        return Product(part_number=r["pn"], description=r["title"], product_url=self.product_url(r["pn"]),
                       specs=r.get("specs", {}), cad=["step"], price=[{"Amount": r["price"]}])

    def fetch_cad(self, part_number, dest: Path, fmt="step"):
        data = self._get(f"/parts/{part_number}/step")
        dest.mkdir(parents=True, exist_ok=True)
        path = dest / f"{part_number}.step"
        path.write_bytes(data)
        return path

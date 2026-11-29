"""Vendor operations of the project service, shared by the agent tools and the app:
``vendor_status``, ``vendor_lookup``, ``vendor_fetch_cad``, ``vendor_browse`` and, for the app,
``vendor_unsubscribe``, ``vendor_components``, ``missing_vendor_models`` and ``refetch_model``.
Mixed into ``gusset.service.ProjectService``.

Every call checks the vendor's capabilities, configuration and policy first
(``Vendor.require``): the agent gets a refusal with the way forward (Settings → Vendors, or the
in-app browser for the user) instead of a request. API data stays in the project
(``.gusset/vendors/<vendor>/<part number>.json``); fetched CAD is staged under ``.gusset/staging``
and imported through ``import_step`` (one history step), then the staged file is removed.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from . import registry
from .base import ORIGIN_API, Vendor, VendorError


class VendorToolsMixin:
    """Needs the ``ProjectService`` state (root, project, history) and ``import_step``."""

    def _vendor(self, vendor: str, capability: str, by_agent: bool = True) -> Vendor:
        try:
            v = registry.require(vendor)
            v.require(capability, by_agent=by_agent)
        except VendorError as exc:
            raise self._error(str(exc)) from exc
        return v

    def vendor_status(self) -> dict[str, Any]:
        """The registered vendors: what each can do now, whether its API is configured, its policy."""
        out: dict[str, Any] = {"vendors": [v.status() for v in registry.vendors().values()]}
        errors = registry.load_errors()
        if errors:
            out["load_errors"] = errors
        return out

    def _vendor_cache(self, v: Vendor, pn: str) -> Path:
        safe = "".join(c if c.isalnum() or c in "-_." else "_" for c in pn)
        return self.root / ".gusset" / "vendors" / v.id / f"{safe}.json"

    def vendor_lookup(self, vendor: str, part_number: str, price: bool = True, by_agent: bool = True) -> dict[str, Any]:
        """A known part number through the vendor's API: description, specs, the CAD formats offered
        and (when the vendor gives it) the price. Kept in this project only."""
        v = self._vendor(vendor, "lookup", by_agent)
        pn = v.normalize(part_number)
        if not v.is_part_number(pn):
            raise self._error(f"{part_number!r} is not a {v.name} part number")
        try:
            out = v.lookup(pn).to_dict()
            if price and "price" in v.available():
                try:
                    out["price"] = v.price(pn)
                except VendorError as exc:
                    out["price_error"] = str(exc)
        except VendorError as exc:
            raise self._error(str(exc)) from exc
        cache = self._vendor_cache(v, pn)
        cache.parent.mkdir(parents=True, exist_ok=True)
        cache.write_text(json.dumps(out, indent=1), encoding="utf-8")
        out["vendor"] = v.id
        out["in_project"] = [c["component"] for c in self.vendor_components() if c["vendor"] == v.id
                             and c["part_number"] == pn]
        if "step" in out.get("cad", []):
            out["next"] = f"vendor_fetch_cad(vendor={v.id!r}, part_number={pn!r}) imports its STEP into this project"
        return out

    def vendor_fetch_cad(self, vendor: str, part_number: str, name: str | None = None, description: str | None = None,
                         by_agent: bool = True, place: dict[str, Any] | None = None) -> dict[str, Any]:
        """Fetch a part's STEP through the vendor's API and import it into this project (one
        history step), with provenance cad_origin "vendor_api". Into a component whose model is
        missing (same part number) it restores the model only."""
        v = self._vendor(vendor, "cad", by_agent)
        pn = v.normalize(part_number)
        if not v.is_part_number(pn):
            raise self._error(f"{part_number!r} is not a {v.name} part number")
        if name is None:
            missing = [c for c in self.missing_vendor_models() if c["vendor"] == v.id and c["part_number"] == pn]
            if missing:
                name = missing[0]["component"]
        if description is None:
            cache = self._vendor_cache(v, pn)
            if cache.is_file():
                description = json.loads(cache.read_text(encoding="utf-8")).get("description") or None
        staging = self.root / ".gusset" / "staging" / "vendor" / v.id
        try:
            path = v.fetch_cad(pn, staging)
        except VendorError as exc:
            raise self._error(str(exc)) from exc
        try:
            out = self.import_step(str(path), name=name, vendor=v.id, part_number=pn, description=description,
                                   cad_origin=ORIGIN_API, place=place)
        finally:
            path.unlink(missing_ok=True)
        out["fetched"] = {"vendor": v.id, "part_number": pn, "via": "API"}
        return out

    def vendor_browse(self, vendor: str = "mcmaster", query: str | None = None,
                      part_number: str | None = None) -> dict[str, Any]:
        """Without a Gusset window there is no in-app browser: the page as text for the user."""
        v = self._vendor(vendor, "browse", by_agent=False)
        url = v.product_url(v.normalize(part_number)) if part_number else v.browse_url(query)
        return {"vendor": v.id, "url_text": url, "opened": False,
                "note": "no Gusset window is attached: give the user this link for their own browser; they download "
                        "the STEP and import_step(path) imports it. Never open or fetch it yourself."}

    def vendor_unsubscribe(self, vendor: str, part_number: str) -> dict[str, Any]:
        """Release the vendor's hold for a part that left the project (McMaster: the API subscription,
        which counts against the account's cap). The app offers it; it never happens by itself."""
        v = self._vendor(vendor, "lookup", by_agent=False)
        try:
            return v.forget(v.normalize(part_number))
        except VendorError as exc:
            raise self._error(str(exc)) from exc

    def vendor_components(self) -> list[dict[str, Any]]:
        """The project's components from registered vendors, with part number and model state."""
        out = []
        for c in self.project.components:
            src = c.source
            if src is None or src.library is not None:
                continue
            v = registry.get(src.vendor)
            if v is None:
                continue
            out.append({"component": c.name, "vendor": v.id, "vendor_name": v.name, "part_number": src.part_number,
                        "missing_model": not c.model_path.is_file(), "origin": src.cad_origin,
                        "redistributable": v.policy.cad_redistributable})
        return out

    def missing_vendor_models(self) -> list[dict[str, Any]]:
        """Components whose vendor CAD is not in the project (git-ignored and not yet fetched on this
        machine): each with how to get it back."""
        out = []
        for c in self.vendor_components():
            if not c["missing_model"] or not c["part_number"]:
                continue
            v = registry.get(c["vendor"])
            c = dict(c)
            c["can_fetch"] = bool(v and "cad" in v.available())
            c["product_url"] = v.product_url(c["part_number"]) if v else ""
            out.append(c)
        return out

    def refetch_model(self, component: str) -> dict[str, Any]:
        """Get a missing vendor model back: through the vendor's API when configured, else the
        product page for the in-app browser (the user downloads it and it lands in this component)."""
        found = next((c for c in self.missing_vendor_models() if c["component"] == component), None)
        if found is None:
            raise self._error(f"{component} is not a vendor component with a missing model")
        if found["can_fetch"]:
            return self.vendor_fetch_cad(found["vendor"], found["part_number"], name=component, by_agent=False)
        return {"component": component, "browse": found["product_url"], "vendor": found["vendor"],
                "part_number": found["part_number"]}

"""The maker interface: who makes a made part.

A part names its maker in its header (``PART = made(by="oshcut", process=...)``) and the maker's
stock, tooling and limits then define the part. A maker is a ``Maker``: an id, what it makes
(``processes``), where it ships, how a price is had (``quote``: ``live`` through an API, ``upload``
on the maker's site, ``none``) and the limits that are not per stock row (machine envelopes,
the materials it machines or prints, print technologies, import duty). Built-in makers come from
``data/makers.toml``; addons register more through the ``gusset.makers`` entry point group (see
``registry``). ``Homegrown`` (``homegrown.py``) is the user's own shop.

Plain Python (no build123d): the UI, the agent tools and the kernel's DFM all read makers.
"""

from __future__ import annotations

from typing import Any, ClassVar

KINDS = ("vendor", "homegrown")
QUOTES = ("live", "upload", "none")
# Machine kinds a Homegrown shop needs for each process (any one of them).
PROCESS_MACHINES = {"machined": ("mill",), "turned": ("lathe",), "printed": ("printer",),
                    "sheet_metal": ("brake", "cutter"), "tube": ("tube_bender", "saw", "cutter")}


def _curated() -> dict[str, str]:
    from .stock import CURATED

    return CURATED


class MakerError(ValueError):
    """A maker id, a maker's data or a shop is invalid; the text is for the user or the agent."""


class Maker:
    """A manufacturer. Subclasses (or ``from_table``) set the attributes; the defaults make nothing."""

    id: ClassVar[str] = ""
    kind: str = "vendor"

    def __init__(self, maker_id: str | None = None, table: dict[str, Any] | None = None):
        if maker_id:
            self.id = maker_id  # type: ignore[misc]
        t = dict(table or {})
        self.table = t
        self.name: str = t.get("name", self.id)
        self.kind = t.get("kind", type(self).kind)
        if self.kind not in KINDS:
            raise MakerError(f"maker {self.id!r}: kind must be one of {', '.join(KINDS)}")
        self.homepage: str = t.get("homepage", "")
        self.location: str = t.get("location", "")
        self.ships_to: list[str] = list(t.get("ships_to", []))
        self.processes: list[str] = list(t.get("processes", []))
        self.quote: str = t.get("quote", "none")
        self.upload_url: str = t.get("upload_url", "")
        self.lead_time: str = t.get("lead_time", "")
        self.services: list[str] = list(t.get("services", []))
        self.terms: str = t.get("terms", "")
        self.account: str = t.get("account", "")
        self.stock: str | None = t.get("stock")
        # every maker's stock is downloaded on the user's machine, except the data Gusset curates
        self.origin: str = t.get("origin", "builtin")  # builtin, addon (the registry sets it) or added (by the user)
        self.sources: list[str] = list(t.get("sources", []))
        self.added: str = str(t.get("added", ""))
        # Directory facts for a process Gusset cannot build or check. They never qualify a part.
        self.reference: dict[str, Any] = dict(t.get("reference", {}))
        self.runtime: bool = bool(self.stock) and self.id not in _curated() and self.origin != "added"
        self.minimum_order: float | None = t.get("minimum_order")

    # ----------------------------------------------------------------- facts
    @property
    def strict(self) -> bool:
        """A vendor only makes what it stocks: stock it lacks is an error, not a warning."""
        return self.kind == "vendor"

    def offers(self, process: str) -> bool:
        return process in self.processes

    def limits(self, process: str) -> dict[str, Any]:
        """The maker's limits for a process that are not per stock row (makers.toml's
        ``[maker.<id>.<process>]``): envelope, min_size, axes, materials, min_wall, ..."""
        return dict(self.table.get(process, {}))

    def materials(self, process: str) -> list[str] | None:
        """The Gusset materials the maker uses for a process, or None when its stock (sheet, tube)
        or nothing at all says so."""
        mats = self.limits(process).get("materials")
        return list(mats) if mats is not None else None

    def technologies(self) -> dict[str, dict[str, Any]]:
        """Print technologies (FDM, SLA, ...) with their build volume, minimums and materials."""
        printed = self.limits("printed")
        return {k: dict(v) for k, v in printed.items() if isinstance(v, dict)}

    def printer(self, technology: str) -> dict[str, Any] | None:
        """The maker's printer for a technology: ``{"id", "name", "volume", ...}``."""
        tech = self.technologies().get(technology)
        if not tech or not tech.get("volume"):
            return None
        return {"id": f"{self.id}:{technology}", "name": f"{self.name} {technology}",
                "volume": [float(v) for v in tech["volume"]], "technology": technology}

    def printers(self) -> list[dict[str, Any]]:
        return [p for t in self.technologies() if (p := self.printer(t))]

    def duty(self, process: str, family: str | None) -> float | None:
        """US import duty as a fraction of the price (the maker's published table), or None."""
        table = self.table.get("duty", {}).get(process, {})
        return float(table[family]) if family and family in table else None

    def tolerance_tiers(self, process: str, op: str) -> list[dict[str, Any]]:
        """What the maker holds for the operation ``op`` of ``process`` (makers.toml ``[maker.<id>.tolerance]``):
        its standard tolerance first, then the tighter options it offers, each {"name", "tolerance" (± mm, an ISO
        grade "IT7", "ISO2768-m" or [lower, upper] mm), "cost" ("extra" or None), "source"}; [] when it says
        nothing for that operation (gusset.fits then uses the generic process number)."""
        table = self.table.get("tolerance") or {}
        per = table.get(process) or {}
        if op not in per:
            return []
        source = str(table.get("source", ""))
        out = [{"name": "standard", "tolerance": per[op], "cost": None, "source": source}]
        for opt in per.get("options") or []:
            out.append({"name": str(opt.get("name", "tight")), "tolerance": opt["tolerance"],
                        "cost": opt.get("cost"), "source": source})
        return out

    def second_ops(self) -> list[str]:
        """The operations the maker does after a part's own process to hold a tolerance (ream, bore)."""
        return list((self.table.get("tolerance") or {}).get("second_ops") or [])

    def ships(self, country: str | None) -> bool | None:
        """Whether the maker ships to ``country`` (None when that is not known)."""
        if not country or self.kind == "homegrown":
            return None
        return country.upper() in {c.upper() for c in self.ships_to}

    def stock_source(self):
        """An addon maker's downloader (a ``gusset.makers.stock.StockSource``), or None. Built-in makers'
        downloaders are registered in ``gusset.makers.stock.SOURCES``."""
        return None

    def stock_status(self) -> dict[str, Any]:
        """The maker's stock: its state (up to date, stale, not downloaded, failed, curated), source URL,
        when it was last updated and its counts (``gusset.makers.stock.status``)."""
        if not self.stock:
            return {"stock": None}
        from . import stock

        st = stock.status(self.id)
        return {"stock": self.stock, "runtime": self.runtime, "missing": st.get("state") == "not downloaded",
                **{k: st.get(k) for k in ("state", "url", "updated", "age", "age_days", "error", "materials",
                                          "sheet", "tube", "curated")}}

    def to_dict(self) -> dict[str, Any]:
        out = {"id": self.id, "name": self.name, "kind": self.kind, "processes": self.processes,
               "location": self.location, "ships_to": self.ships_to, "quote": self.quote,
               "lead_time": self.lead_time, "services": self.services, "homepage": self.homepage,
               "terms": self.terms}
        if self.origin == "added":
            out.update(origin="added", sources=self.sources, added=self.added)
        if self.reference:
            out["reference"] = self.reference
        for key in ("account", "upload_url", "minimum_order"):
            if getattr(self, key):
                out[key] = getattr(self, key)
        out["data"] = self.stock_status()
        return {k: v for k, v in out.items() if v not in (None, "")}

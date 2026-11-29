"""McMaster-Carr, by the rules in docs/design.md ("McMaster-Carr rules"): Gusset never requests
mcmaster.com. This module only builds text: the search URL the user's own browser opens, the
product page URL stored as text in a component's provenance, and the part number read from the
name of a file the user downloaded."""

from __future__ import annotations

import re
import urllib.parse
from pathlib import Path

from .index import catalog_data


def _cfg() -> dict[str, str]:
    return catalog_data()["mcmaster"]


def search_url(query: str) -> str:
    """The McMaster search page for a query, for the user's browser (QDesktopServices.openUrl)."""
    q = re.sub(r"\s+", " ", (query or "").strip())
    return _cfg()["search_url"].format(query=urllib.parse.quote(q, safe=""))


def product_url(part_number: str) -> str:
    """A part's product page URL, kept as text in component.toml ([source] url)."""
    return _cfg()["product_url"].format(part_number=urllib.parse.quote(part_number.strip().upper(), safe=""))


def is_part_number(text: str) -> bool:
    return re.fullmatch(_cfg()["part_number"], (text or "").strip().upper()) is not None


def from_filename(path: str | Path) -> dict[str, str | None]:
    """What a downloaded file's name says: McMaster names its CAD files ``<part number>_<description>``
    (e.g. ``91290A115_Black-Oxide Alloy Steel Socket Head Screw.STEP``). Returns the part number when
    the name starts with one, and a description from the rest."""
    stem = Path(path).stem
    head, _, rest = stem.partition("_")
    pn = head.strip().upper() if is_part_number(head) else None
    text = (rest if pn else stem).replace("_", " ").replace("-", " ").strip()
    text = re.sub(r"\s+", " ", text)
    return {"part_number": pn, "description": text or None}

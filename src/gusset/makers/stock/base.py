"""The interface every maker's stock downloader implements, and the TOML writing they share.

A ``StockSource`` knows one maker's public, documented source (an agent catalog, a rules file, a public
API) and turns it into ``stock_<maker>.toml``: the sheet gauges and tubes the DFM rules read
(``gusset.processes.data``). ``fetch`` makes the requests through the given ``Http`` and returns the file's
text, or ``None`` when every source answered 304 Not Modified. It raises ``StockError`` when the source
cannot be read or its layout changed. It never returns a partial or empty list: the caller keeps the last
good copy.
"""

from __future__ import annotations

import json
from typing import Any, ClassVar

from .http import Http, StockError


class StockSource:
    """One maker's stock downloader. Subclasses set ``maker`` and implement ``fetch``."""

    maker: ClassVar[str] = ""
    # conditional requests (ETag / Last-Modified) are sent where the source supports them
    conditional: ClassVar[bool] = False
    # Bump when the same upstream bytes must be re-converted into a different local stock file.
    cache_version: ClassVar[int] = 1

    @property
    def name(self) -> str:
        """The stock file's name without ``.toml`` (makers.toml's ``stock``)."""
        from ...processes import data

        return data.maker_table(self.maker).get("stock") or f"stock_{self.maker}"

    @property
    def title(self) -> str:
        from ...processes import data

        return data.maker_table(self.maker).get("name") or self.maker

    @property
    def url(self) -> str:
        """The source URL shown in Settings ▸ Manufacturers (makers.toml's ``stock_url``)."""
        from ...processes import data

        return data.maker_table(self.maker).get("stock_url", "")

    def urls(self) -> list[str]:
        return [self.url]

    def fetch(self, http: Http) -> str | None:  # pragma: no cover - overridden
        raise NotImplementedError


# ------------------------------------------------------------------ TOML text


def q(s: str) -> str:
    return json.dumps(s, ensure_ascii=False)


def num(v: float) -> str:
    v = round(float(v), 4)
    return repr(v) if not v.is_integer() else f"{v:.1f}"


def table(d: dict[str, Any]) -> str:
    """An inline TOML table; ``None`` values are left out."""
    parts = []
    for k, v in d.items():
        if v is None:
            continue
        if isinstance(v, bool):
            parts.append(f"{k} = {'true' if v else 'false'}")
        elif k == "id" and isinstance(v, int):
            parts.append(f"{k} = {v}")  # a maker's own id (OSH Cut's), for its live check and cart
        elif isinstance(v, (int, float)):
            parts.append(f"{k} = {num(v)}")
        elif isinstance(v, str):
            parts.append(f"{k} = {q(v)}")
        elif isinstance(v, list) and v and isinstance(v[0], dict):
            parts.append(f"{k} = [" + ", ".join(table(x) for x in v) + "]")
        elif isinstance(v, list):
            parts.append(f"{k} = [" + ", ".join(num(x) for x in v) + "]")
    return "{ " + ", ".join(parts) + " }"


def need(cond: Any, source: str, what: str) -> None:
    """Fail loudly when a source's layout is not what the converter expects."""
    if not cond:
        raise StockError(f"{source} changed: {what}; the last good copy is kept (update gusset.makers.stock)")


__all__ = ["StockSource", "StockError", "Http", "q", "num", "table", "need"]

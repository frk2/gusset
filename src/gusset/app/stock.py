"""Refresh makers' stock in the background: on start (stock not downloaded, or older than the setting), from
Settings ▸ Refresh all maker stock, and from each maker's Refresh in Settings ▸ Manufacturers. See
``gusset.makers.stock``.

One job at a time, one attempt per maker, never a retry loop: a failure keeps the last good copy and is shown
in Settings ▸ Manufacturers until the next refresh. With a project open, the refresh goes through the project
service, so a maker whose parts are in it rebuilds them (``ProjectService.refresh_stock``).
"""

from __future__ import annotations

import threading
from typing import Any

from PySide6.QtCore import QObject, QRunnable, QThreadPool, Signal

from ..makers import stock


class _Job(QRunnable):
    def __init__(self, owner: StockRefresher, makers: list[str], service: Any):
        super().__init__()
        self.owner, self.makers, self.service = owner, makers, service

    def run(self) -> None:
        try:
            if self.service is not None:
                out = self.service.refresh_stock(self.makers)
            else:
                out = {"stock": stock.refresh_many(self.makers)}
        except Exception as exc:  # noqa: BLE001 - the rebuild after the download; the stock is already written
            out = {"stock": {}, "error": f"{type(exc).__name__}: {exc}"}
        try:
            self.owner._done.emit(out)
        except RuntimeError:
            pass  # the window closed while the download ran; the files (if any) are used next time


class StockRefresher(QObject):
    started = Signal(list)  # the makers being refreshed
    finished = Signal(dict)  # {"stock": {maker: result or {"error"}}, "gauge_changes", "regenerated", ...}
    _done = Signal(dict)
    _due = Signal(list)  # the makers due, found on a thread (start_due)

    def __init__(self, parent: QObject | None = None, service_getter=None):
        super().__init__(parent)
        self.running: list[str] = []
        self.service_getter = service_getter or (lambda: None)
        self.last: dict[str, Any] = {}
        self._done.connect(self._on_done)
        self._due.connect(self.start)

    @staticmethod
    def due() -> list[str]:
        """Makers to refresh on start: not downloaded, or older than the setting."""
        return stock.due() if stock.auto_refresh_enabled() else []

    def start(self, makers: list[str] | None = None) -> bool:
        """Refresh ``makers`` (every maker with downloadable stock when None) in the background."""
        if self.running:
            return False
        if makers is None:
            makers = [s["maker"] for s in stock.statuses() if s.get("downloadable")]
        if not makers:
            return False
        self.running = list(makers)
        self.started.emit(list(makers))
        QThreadPool.globalInstance().start(_Job(self, list(makers), self.service_getter()))
        return True

    def start_due(self) -> None:
        """Refresh the makers whose stock is due (``due``), found on a thread: finding them reads each maker's stock
        file, a twentieth of a second as the window opened."""

        def find() -> None:
            try:
                makers = self.due()
            except Exception:  # noqa: BLE001 - a broken stock file: the Manufacturers tab shows it, start goes on
                return
            if makers:
                try:
                    self._due.emit(makers)
                except RuntimeError:  # the window closed meanwhile
                    pass

        threading.Thread(target=find, name="stock-due", daemon=True).start()

    def _on_done(self, info: dict) -> None:
        self.running = []
        self.last = info
        self.finished.emit(info)


def summary(info: dict[str, Any]) -> str:
    """One status bar line for a refresh."""
    from ..processes import data

    res = info.get("stock", {})
    ok = [m for m, r in res.items() if "error" not in r]
    bad = [m for m, r in res.items() if "error" in r]

    def name(m: str) -> str:
        return data.maker_table(m).get("name", m)

    bits = []
    new = [name(m) for m in ok if res[m].get("changed")]
    same = [name(m) for m in ok if not res[m].get("changed")]
    if new:
        bits.append("updated " + ", ".join(new))
    if same:
        bits.append("unchanged " + ", ".join(same))
    if bad:
        first = res[bad[0]]["error"]
        bits.append("could not refresh " + ", ".join(name(m) for m in bad) + f" ({first}); the last good copy is kept")
    text = "Maker stock: " + "; ".join(bits) if bits else "Maker stock: nothing to refresh"
    changes = info.get("gauge_changes") or []
    if changes:
        text += f". {changes[0]['part']}: {changes[0]['message']}" + (f" (+{len(changes) - 1} more)"
                                                                       if len(changes) > 1 else "")
    if info.get("error"):
        text += f". Rebuild failed: {info['error']}"
    return text

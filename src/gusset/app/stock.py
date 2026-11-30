"""Download OSH Cut's stock list in the background (first use in an installed build, and Settings ▸
Refresh OSH Cut stock). See ``gusset.processes.oshcut``."""

from __future__ import annotations

from PySide6.QtCore import QObject, QRunnable, QThreadPool, Signal

from ..processes import data, oshcut


class _Job(QRunnable):
    def __init__(self, owner: StockRefresher):
        super().__init__()
        self.owner = owner

    def run(self) -> None:
        import time

        for attempt in range(2):  # one retry: a slow TLS handshake to OSH Cut happens
            try:
                ok, out = True, oshcut.refresh()
                break
            except Exception as exc:  # noqa: BLE001 - network, OSH Cut's endpoint or the disk
                ok, out = False, {"error": f"{type(exc).__name__}: {exc}"}
                if attempt == 0:
                    time.sleep(5)
        try:
            self.owner._done.emit(ok, out)
        except RuntimeError:
            pass  # the window closed while the download ran; the file (if any) is used next time


class StockRefresher(QObject):
    started = Signal()
    finished = Signal(bool, dict)  # ok, {"path", "fetched", "materials", "sheet", "tube"} or {"error"}
    _done = Signal(bool, dict)

    def __init__(self, parent: QObject | None = None):
        super().__init__(parent)
        self.running = False
        self._done.connect(self._on_done)

    @staticmethod
    def refreshable() -> bool:
        """A downloaded list is read by an installed build (or with GUSSET_STOCK_DIR); a checkout
        reads the development snapshot, refreshed with scripts/oshcut_stock.py."""
        import os
        import sys

        return bool(getattr(sys, "frozen", False) or os.environ.get(oshcut.ENV_DIR))

    @staticmethod
    def needed() -> bool:
        return data.stock_source()[0] == "missing"

    def start(self) -> bool:
        if self.running:
            return False
        self.running = True
        self.started.emit()
        QThreadPool.globalInstance().start(_Job(self))
        return True

    def _on_done(self, ok: bool, info: dict) -> None:
        self.running = False
        self.finished.emit(ok, info)

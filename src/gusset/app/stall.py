"""An opt-in log of the UI thread's stalls, for a report of Gusset not responding.

With ``GUSSET_STALL_LOG`` naming a file, each time the UI thread's event loop does not run for longer than
``GUSSET_STALL_MS`` (default 500 ms) the file gets one entry: how long, and the UI thread's Python stack while it
stalled (sampled by a background thread). OCCT calls hold the GIL, so a stall inside one shows the Python line that
made the call. It also gets an entry for each full (generation-2) garbage collection longer than ``GUSSET_GC_MS``
(default 20 ms): a collection holds the GIL, so it stalls the UI thread whichever thread ran it. Off by default; it
costs a 20 ms timer, one sleeping thread and a garbage collector callback.
"""

from __future__ import annotations

import gc
import os
import sys
import threading
import time
import traceback
from collections import Counter, deque
from pathlib import Path

from PySide6.QtCore import QObject, QTimer

ENV_LOG = "GUSSET_STALL_LOG"
ENV_MS = "GUSSET_STALL_MS"
ENV_GC_MS = "GUSSET_GC_MS"


class StallLog(QObject):
    def __init__(self, path: str | Path, threshold_ms: float = 500.0, parent: QObject | None = None,
                 gc_ms: float | None = None) -> None:
        super().__init__(parent)
        self.path = Path(path)
        self.threshold = threshold_ms / 1000.0
        self.gc_threshold = None if gc_ms is None else gc_ms / 1000.0  # None: no garbage collection entries
        self._gc_start = 0.0
        self._gc_entries: deque[str] = deque()  # written by _tick: the callback takes no lock and opens no file
        self._last = time.monotonic()
        self._samples: Counter[str] = Counter()
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._main = threading.main_thread().ident
        self._timer = QTimer(self, interval=20)
        self._timer.timeout.connect(self._tick)
        self._thread = threading.Thread(target=self._watch, name="stall-log", daemon=True)

    def start(self) -> StallLog:
        self._timer.start()
        self._thread.start()
        if self.gc_threshold is not None:
            gc.callbacks.append(self._gc)
        return self

    def stop(self) -> None:
        self._stop.set()
        self._timer.stop()
        if self._gc in gc.callbacks:
            gc.callbacks.remove(self._gc)
        self._flush_gc()

    def _gc(self, phase: str, info: dict) -> None:
        if info.get("generation") != 2:
            return
        now = time.perf_counter()
        if phase == "start":
            self._gc_start = now
            return
        took = now - self._gc_start
        if took >= (self.gc_threshold or 0.0):
            self._gc_entries.append(
                f"=== {time.strftime('%Y-%m-%d %H:%M:%S')} a full garbage collection took {took * 1000:.0f} ms "
                f"on the {threading.current_thread().name} thread: freed {info.get('collected', 0)} objects, "
                f"{gc.get_freeze_count()} frozen")

    def _flush_gc(self) -> None:
        lines = []
        while self._gc_entries:
            lines.append(self._gc_entries.popleft())
        if lines:
            self._append(lines)

    def _tick(self) -> None:
        self._flush_gc()
        now = time.monotonic()
        gap, self._last = now - self._last, now
        with self._lock:
            samples, self._samples = self._samples, Counter()
        if gap > self.threshold:
            self._write(gap, samples)

    def _watch(self) -> None:
        while not self._stop.wait(0.05):
            if time.monotonic() - self._last <= self.threshold:
                continue
            frame = sys._current_frames().get(self._main)
            if frame is None:
                continue
            stack = "".join(traceback.format_stack(frame)[-25:])
            with self._lock:
                self._samples[stack] += 1

    def _write(self, gap: float, samples: Counter[str]) -> None:
        lines = [f"=== {time.strftime('%Y-%m-%d %H:%M:%S')} the UI thread stalled {gap * 1000:.0f} ms"]
        for stack, n in samples.most_common(3):
            lines += [f"--- {n} sample(s):", stack.rstrip()]
        self._append(lines)

    def _append(self, lines: list[str]) -> None:
        try:
            with self.path.open("a", encoding="utf-8") as f:
                f.write("\n".join(lines) + "\n")
        except OSError:
            pass


def install(parent: QObject | None = None) -> StallLog | None:
    """Start the log when ``GUSSET_STALL_LOG`` is set (``main`` calls this)."""
    path = os.environ.get(ENV_LOG)
    if not path:
        return None
    return StallLog(path, _ms(ENV_MS, 500.0), parent, gc_ms=_ms(ENV_GC_MS, 20.0)).start()


def _ms(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name) or default)
    except ValueError:
        return default

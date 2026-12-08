"""Gusset's activity log: what the app, the kernel (OCCT, build123d) and the agents are doing, and every error.

The Status tab (``app/status_panel.py``) shows it. Any thread adds an entry: a lock, a counter and a deque append,
nothing else (no Qt, no file, no formatting beyond the message). The tab drains new entries on a timer, so logging
never waits for the UI and the UI never waits for a logger. The log keeps the last ``MAX_ENTRIES`` in memory only.

``now`` is what is running at this moment: each running activity under its own key (the kernel's request and the
step inside it, an app job, an agent's tool call), the kernel's first.
"""

from __future__ import annotations

import logging
import threading
import time
from collections import deque
from dataclasses import dataclass

MAX_ENTRIES = 5000
LEVELS = ("debug", "info", "ok", "warn", "error")
RANK = {name: i for i, name in enumerate(LEVELS)}
KERNEL = "kernel"  # the ``now`` key of the kernel worker's request in progress


@dataclass(frozen=True, slots=True)
class Entry:
    seq: int
    time: float  # time.time()
    level: str  # one of LEVELS
    source: str  # app, kernel, occt, build123d, gmsh, part, agent
    message: str
    detail: str = ""  # a traceback, a part's printed output, the worker's last lines


class ActivityLog:
    def __init__(self, maxlen: int = MAX_ENTRIES) -> None:
        self._lock = threading.Lock()
        self._entries: deque[Entry] = deque(maxlen=maxlen)
        self.seq = 0  # the last entry's number; a reader compares it to see whether anything is new
        # key -> (what, monotonic start, order started: a tie-break, Windows' clock ticks every ~15 ms)
        self._now: dict[str, tuple[str, float, int]] = {}
        self._started = 0

    def add(self, level: str, source: str, message: str, detail: str = "") -> Entry:
        if level not in RANK:
            level = "info"
        with self._lock:
            self.seq += 1
            entry = Entry(self.seq, time.time(), level, source, message, detail)
            self._entries.append(entry)
        return entry

    def debug(self, source: str, message: str, detail: str = "") -> Entry:
        return self.add("debug", source, message, detail)

    def info(self, source: str, message: str, detail: str = "") -> Entry:
        return self.add("info", source, message, detail)

    def ok(self, source: str, message: str, detail: str = "") -> Entry:
        return self.add("ok", source, message, detail)

    def warn(self, source: str, message: str, detail: str = "") -> Entry:
        return self.add("warn", source, message, detail)

    def error(self, source: str, message: str, detail: str = "") -> Entry:
        return self.add("error", source, message, detail)

    def since(self, seq: int) -> list[Entry]:
        """Entries after ``seq``, oldest first (those the log still holds)."""
        if seq >= self.seq:
            return []
        with self._lock:
            if self.seq - seq >= len(self._entries):
                return list(self._entries)
            out = []
            for entry in reversed(self._entries):  # the new ones are at the end
                if entry.seq <= seq:
                    break
                out.append(entry)
        out.reverse()
        return out

    def entries(self) -> list[Entry]:
        with self._lock:
            return list(self._entries)

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()

    # ------------------------------------------------------------- now
    def set_now(self, key: str, what: str | None) -> None:
        """``what`` runs under ``key`` (its start is kept while the key stays busy); None or "" ends it."""
        with self._lock:
            if not what:
                self._now.pop(key, None)
            elif key in self._now:
                self._now[key] = (what, *self._now[key][1:])
            else:
                self._started += 1
                self._now[key] = (what, time.monotonic(), self._started)

    def running(self, key: str) -> str | None:
        """What runs under ``key`` now (the kernel's request: ``KERNEL``), or None."""
        with self._lock:
            entry = self._now.get(key)
        return entry[0] if entry else None

    def now(self) -> tuple[str, float] | None:
        """What runs now and for how many seconds: the kernel's request first, else the latest started."""
        with self._lock:
            if not self._now:
                return None
            what, start, _ = self._now[KERNEL] if KERNEL in self._now else max(self._now.values(), key=lambda v: v[2])
        return what, time.monotonic() - start


LOG = ActivityLog()


class LogHandler(logging.Handler):
    """Python ``logging`` records into ``LOG`` (the app's own loggers)."""

    def __init__(self, log: ActivityLog | None = None, level: int = logging.WARNING) -> None:
        super().__init__(level)
        self.log = log or LOG

    def emit(self, record: logging.LogRecord) -> None:
        try:
            level = level_of(record.levelno)
            detail = self.format_exception(record)
            source = record.name.split(".")[0] if not record.name.startswith("gusset") else "app"
            self.log.add(level, source, record.getMessage(), detail)
        except Exception:  # noqa: BLE001 - a log record never breaks its caller
            self.handleError(record)

    @staticmethod
    def format_exception(record: logging.LogRecord) -> str:
        if not record.exc_info:
            return ""
        return logging.Formatter().formatException(record.exc_info)


def level_of(levelno: int) -> str:
    if levelno >= logging.ERROR:
        return "error"
    if levelno >= logging.WARNING:
        return "warn"
    if levelno >= logging.INFO:
        return "info"
    return "debug"


_installed = False


def install_logging() -> None:
    """Gusset's own loggers' warnings and errors in the app process go to the log (once)."""
    global _installed
    if _installed:
        return
    _installed = True
    logger = logging.getLogger("gusset")
    logger.addHandler(LogHandler())
    if logger.level == logging.NOTSET or logger.level > logging.WARNING:
        logger.setLevel(logging.WARNING)

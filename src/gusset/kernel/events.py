"""The kernel worker's activity events, for the app's Status tab (``gusset.activity``).

Inside the worker, ``log`` and ``step`` write one JSON line each to the protocol stream, beside the responses:
``{"event": "log", ...}`` for a row of the log, ``{"event": "now", "text": ...}`` for what the worker is doing now.
The client reads them on its reader thread and adds them to the app's log; they carry no request id, so a request
never waits on one. Outside the worker (a test that builds in-process, ``gusset.render``) nothing is attached and
every call returns at once.

The worker also sends its Python warnings and log records (build123d's logger; its debug records only when the
app asks for verbose output) and anything Python code prints to stdout outside a part's own build. Output native
code (OCCT, gmsh) writes to the console reaches the app as the worker's stderr.
"""

from __future__ import annotations

import contextlib
import json
import logging
import os
import threading
import time
import warnings
from collections.abc import Iterator
from typing import Any, TextIO

MAX_DETAIL = 8000

_out: TextIO | None = None
_lock = threading.Lock()
_stack: list[str] = []  # the steps in progress, outermost first (the worker runs one request at a time)


def attach(stream: TextIO | None) -> None:
    """Send events to ``stream`` (the protocol stream; None: stop)."""
    global _out
    _out = stream
    _stack.clear()


def attached() -> bool:
    return _out is not None


def _send(event: dict[str, Any]) -> None:
    out = _out
    if out is None:
        return
    line = json.dumps(event, default=str) + "\n"
    with _lock:
        try:
            out.write(line)
        except (OSError, ValueError):  # the app closed the pipe: nobody to tell
            pass


def log(level: str, message: str, detail: str = "", source: str = "kernel") -> None:
    if _out is None:
        return
    _send({"event": "log", "level": level, "source": source, "message": message,
           "detail": (detail or "")[-MAX_DETAIL:]})


def progress(result: dict[str, Any]) -> None:
    """A build's results so far (``runner.build_project``'s ``progress``): the client hands them to the request's
    ``on_progress``, on the thread that made the request."""
    _send({"event": "progress", "result": result})


def _now() -> None:
    _send({"event": "now", "text": " › ".join(_stack)})


@contextlib.contextmanager
def step(what: str) -> Iterator[None]:
    """``what`` is in progress inside the steps around it (the Status tab's top line)."""
    if _out is None:
        yield
        return
    depth = len(_stack)
    _stack.append(what)
    _now()
    try:
        yield
    finally:
        del _stack[depth:]  # this step and any a failure left open inside it (a phase renames the top one)
        _now()


def phase(what: str) -> None:
    """The innermost step moved on to ``what`` (a debug row, and the top line)."""
    if _out is None:
        return
    if _stack:
        _stack[-1] = _stack[-1].split(": ", 1)[0] + ": " + what
    log("debug", what)
    _now()


def seconds(t0: float) -> str:
    dt = time.perf_counter() - t0
    return f"{dt * 1000:.0f} ms" if dt < 1 else f"{dt:.2f} s"


# ------------------------------------------------------------------ worker setup
class _Lines:
    """A text stream that sends each complete line as a log row (the worker's sys.stdout)."""

    def __init__(self, source: str) -> None:
        self.source = source
        self._buf = ""

    def write(self, text: str) -> int:
        self._buf += text
        while "\n" in self._buf:
            line, self._buf = self._buf.split("\n", 1)
            if line.strip():
                log("info", line.rstrip(), source=self.source)
        return len(text)

    def flush(self) -> None:
        pass

    def isatty(self) -> bool:
        return False

    def fileno(self) -> int:  # a library that writes to the file itself: the worker's stderr (the app reads it)
        return 2

    encoding = "utf-8"
    errors = "replace"


def _source_of(path: str) -> str:
    p = path.replace("\\", "/")
    if "/build123d/" in p:
        return "build123d"
    if "/OCP/" in p or "/OCP." in p:
        return "occt"
    if "/parts/" in p or "/components/" in p or p.endswith("assembly.py"):
        return "part"
    return "kernel"


class _Handler(logging.Handler):
    def emit(self, record: logging.LogRecord) -> None:
        try:
            from ..activity import level_of

            detail = logging.Formatter().formatException(record.exc_info) if record.exc_info else ""
            name = record.name.split(".")[0]
            log(level_of(record.levelno), record.getMessage(), detail,
                source="kernel" if name == "gusset" else name)
        except Exception:  # noqa: BLE001 - a log record never breaks a build
            pass


def _showwarning(message, category, filename, lineno, file=None, line=None) -> None:  # noqa: ANN001
    where = f"{os.path.basename(filename)}:{lineno}"
    log("warn", f"{message} ({category.__name__}, {where})", source=_source_of(filename))


def install() -> None:
    """In the worker: Python's stdout, warnings and log records become events (stdout's native writes go to stderr
    already: ``worker._protocol_stream``)."""
    import sys

    sys.stdout = _Lines("kernel")
    warnings.showwarning = _showwarning
    root = logging.getLogger()
    root.addHandler(_Handler())
    set_verbose(False)


_verbose: bool | None = None


def verbose() -> bool:
    """Is the Status tab's Verbose on (build123d's debug records wanted)?"""
    return bool(_verbose)


def set_verbose(on: bool) -> None:
    """Verbose: build123d's debug records and every library's info records; else warnings (and Gusset's info)."""
    global _verbose
    if _verbose is on:
        return
    _verbose = on
    logging.getLogger().setLevel(logging.INFO if on else logging.WARNING)
    logging.getLogger("gusset").setLevel(logging.INFO)
    logging.getLogger("build123d").setLevel(logging.DEBUG if on else logging.WARNING)

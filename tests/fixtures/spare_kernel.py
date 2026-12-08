"""A spare kernel worker for tests: each window's kernel starts without waiting for OCCT's imports.

Every MainWindow starts a kernel worker, and about 1.6 s of that is the worker importing build123d. Tests open
dozens of windows one after another, so ``SpareKernelClient`` keeps one worker (``tests/fixtures/spare_worker.py``)
importing in the background, takes it for the next window's kernel and starts the next spare.

The spare learns its test's environment only when taken: it is sent the environment the test's own worker would get
(``runtime.child_env()``) before it becomes ``gusset.kernel.worker``. A spare is used only when its environment
differs from that one in Gusset's own variables (``GUSSET_*``, the fake CLI's) alone, which nothing reads while
build123d imports; otherwise it is dropped and the worker starts as in the app. ``GUSSET_TEST_SPARE_KERNEL=0``
turns it off.
"""

from __future__ import annotations

import atexit
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

from gusset.kernel.client import KERNEL, KernelClient, KernelError
from gusset.runtime import child_env

SCRIPT = Path(__file__).with_name("spare_worker.py")
# variables a test may change that the spare reads only after it is taken (no import reads them)
LATE_KEYS = ("GUSSET_", "FAKE_CLAUDE_")
LATE_NAMES = {"ANTHROPIC_API_KEY", "PYTEST_CURRENT_TEST"}


def enabled() -> bool:
    return os.environ.get("GUSSET_TEST_SPARE_KERNEL", "1") != "0"


class _Pool:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._spare: tuple[subprocess.Popen, dict[str, str]] | None = None
        self.taken = 0
        self.dropped = 0

    def take(self, env: dict[str, str]) -> subprocess.Popen | None:
        """The spare, when it is alive and was started with an environment that differs from ``env`` only in
        variables read after it is taken; the next spare starts at once."""
        with self._lock:
            spare, self._spare = self._spare, None
            self._spare = self._start()
        if spare is None:
            return None
        proc, started = spare
        changed = {k for k in started.keys() | env.keys() if started.get(k) != env.get(k)}
        if proc.poll() is None and all(k.startswith(LATE_KEYS) or k in LATE_NAMES for k in changed):
            self.taken += 1
            return proc
        self.dropped += 1
        _stop(proc)
        return None

    def _start(self) -> tuple[subprocess.Popen, dict[str, str]]:
        env = child_env()
        proc = subprocess.Popen([sys.executable, str(SCRIPT)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace", bufsize=1,
                                env=env)
        return proc, env

    def close(self) -> None:
        with self._lock:
            spare, self._spare = self._spare, None
        if spare is not None:
            _stop(spare[0])


def _stop(proc: subprocess.Popen) -> None:
    try:
        if proc.stdin:
            proc.stdin.close()  # an untaken spare ends on an empty line
        proc.wait(timeout=10)
    except Exception:  # noqa: BLE001
        proc.kill()


POOL = _Pool()
atexit.register(POOL.close)


class SpareKernelClient(KernelClient):
    """``KernelClient`` whose worker is the spare when there is a fitting one (otherwise it starts its own)."""

    def _spawn(self) -> None:
        env = child_env()
        proc = POOL.take(env) if self.python is None else None
        if proc is None:
            super()._spawn()
            return
        t0 = time.perf_counter()
        self.log.set_now(KERNEL, "starting the kernel worker")
        import queue

        assert proc.stdin is not None
        proc.stdin.write(json.dumps(env) + "\n")
        proc.stdin.flush()
        self._proc = proc
        self._responses = queue.Queue()
        responses = self._responses
        threading.Thread(target=self._read_stdout, args=(proc, responses), daemon=True).start()
        threading.Thread(target=self._read_stderr, args=(proc,), daemon=True).start()
        try:
            ready = self._wait(0, self.startup_timeout)
        finally:
            self.log.set_now(KERNEL, None)
        if not ready.get("ok"):
            self.log.error("kernel", "kernel worker failed to start", str(ready))
            raise KernelError(f"kernel worker failed to start: {ready}")
        pid = (ready.get("result") or {}).get("pid")
        self.log.ok("kernel", f"kernel worker started (pid {pid}) in {time.perf_counter() - t0:.1f} s")

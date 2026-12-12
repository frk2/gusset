"""Interference pairs checked in a few worker processes at once: ``python -m gusset.kernel.pairpool``.

OCP holds Python's lock while OCCT works, so the kernel's threads cannot run two Commons at once; a solve with many
pairs not known yet (the first open of a project, after a cache change) hands them to these workers instead
(``interference.PairResults.prefetch``) and then reads every pair as before. A worker gets both shapes as OCCT binary
BREP files, which keep every bit, and the second shape's placement in the first's coordinates (the pair's key), and
runs the same check (``solve._overlap``) on the same inputs: the same result as in the kernel, with its common shape
in a binary BREP beside them.

The workers start when a solve first needs them, stay while solves keep them busy, and stop after ``IDLE_SECONDS``
without work or with the kernel (their stdin closes). ``GUSSET_PAIR_WORKERS`` sets how many (0: none; the default is
``DEFAULT_WORKERS``, fewer on a machine with fewer cores). A worker that fails or exits leaves its pairs to the kernel,
which checks them itself as before.
"""

from __future__ import annotations

import atexit
import itertools
import json
import os
import queue
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import weakref
from pathlib import Path
from typing import Any

DEFAULT_WORKERS = 3  # each a Python with OCCT (~200 MB): a few, on a PC that may be short on memory
MIN_PAIRS = 4  # fewer pairs to check: the kernel checks them itself (a worker's start costs a second or two)
IDLE_SECONDS = 120.0
FAILED: Any = object()  # a pair the workers did not check: the kernel checks it


def worker_count() -> int:
    raw = os.environ.get("GUSSET_PAIR_WORKERS")
    if raw is not None:
        try:
            return max(0, int(raw))
        except ValueError:
            pass
    return max(0, min(DEFAULT_WORKERS, (os.cpu_count() or 1) - 1))


def _write(shape, path: Path) -> None:
    from OCP.BinTools import BinTools

    tmp = path.with_suffix(".tmp")
    with open(tmp, "wb") as f:
        BinTools.Write_s(shape, f)
    os.replace(tmp, path)


def _read(path: str | Path):
    from OCP.BinTools import BinTools
    from OCP.TopoDS import TopoDS_Shape

    shape = TopoDS_Shape()
    with open(path, "rb") as f:
        BinTools.Read_s(shape, f)
    return shape


class _Worker:
    def __init__(self, proc: subprocess.Popen):
        self.proc = proc
        self.ready = False

    def call(self, request: dict[str, Any]) -> dict[str, Any] | None:
        """One check; None when the worker is gone."""
        try:
            if not self.ready:
                if not (line := self.proc.stdout.readline()):  # its ready line, after its imports
                    return None
                self.ready = True
            self.proc.stdin.write(json.dumps(request) + "\n")
            self.proc.stdin.flush()
            line = self.proc.stdout.readline()
        except (OSError, ValueError):
            return None
        return json.loads(line) if line else None

    def stop(self) -> None:
        try:
            self.proc.stdin.close()
            self.proc.wait(timeout=5)
        except Exception:  # noqa: BLE001
            self.proc.kill()


class PairPool:
    """The kernel's side: the workers, and the shapes it has written for them (one file per built shape)."""

    def __init__(self, size: int):
        self.size = size
        self._workers: list[_Worker] = []
        self._lock = threading.Lock()
        self._folder: Path | None = None
        self._files: weakref.WeakKeyDictionary = weakref.WeakKeyDictionary()  # shape -> its binary BREP
        self._names = itertools.count()
        self._used = time.monotonic()
        self._timer: threading.Timer | None = None

    # ---------------------------------------------------------------- workers
    def start(self) -> None:
        """Start the workers that are not running (they import OCCT meanwhile; ``run`` waits for them)."""
        from ..runtime import child_env, module_command

        with self._lock:
            self._workers = [w for w in self._workers if w.proc.poll() is None]
            flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            while len(self._workers) < self.size:
                proc = subprocess.Popen(module_command("gusset.kernel.pairpool"), stdin=subprocess.PIPE,
                                        stdout=subprocess.PIPE, stderr=None, text=True, encoding="utf-8",
                                        bufsize=1, env=child_env(), creationflags=flags)
                self._workers.append(_Worker(proc))
            self._used = time.monotonic()
            self._arm()

    def _arm(self) -> None:
        if self._timer is not None:
            self._timer.cancel()
        self._timer = threading.Timer(IDLE_SECONDS + 1, self._idle)
        self._timer.daemon = True
        self._timer.start()

    def _idle(self) -> None:
        with self._lock:
            if time.monotonic() - self._used >= IDLE_SECONDS:
                workers, self._workers = self._workers, []
                for w in workers:
                    w.stop()
            else:
                self._arm()

    def close(self) -> None:
        with self._lock:
            if self._timer is not None:
                self._timer.cancel()
            for w in self._workers:
                w.stop()
            self._workers = []
        if self._folder is not None:
            shutil.rmtree(self._folder, ignore_errors=True)
            self._folder = None

    # ---------------------------------------------------------------- shapes
    def _file(self, shape) -> str:
        path = self._files.get(shape)
        if path is None:
            if self._folder is None:
                self._folder = Path(tempfile.mkdtemp(prefix="gusset-pairs-"))
            path = self._folder / f"shape-{next(self._names)}.bin"
            _write(shape, path)
            self._files[shape] = path
            weakref.finalize(shape, _unlink, path)
        return str(path)

    # ---------------------------------------------------------------- checks
    def run(self, tasks: list[tuple[Any, Any, tuple[tuple[float, ...], ...]]]) -> list[Any]:
        """Each task's ``solve._overlap(a, b placed at key)``: None, an overlap dict, or FAILED. ``a`` and ``b`` are
        unlocated built shapes; ``key`` is b's placement in a's coordinates (``interference._relative``)."""
        self.start()
        requests = [{"a": self._file(a), "b": self._file(b), "key": [list(row) for row in key],
                     "out": str(self._folder / f"common-{next(self._names)}.bin")} for a, b, key in tasks]
        results: list[Any] = [FAILED] * len(tasks)
        todo: queue.Queue[int] = queue.Queue()
        for i in sorted(range(len(tasks)), key=lambda i: -_cost(tasks[i])):  # the slow ones first
            todo.put(i)

        def serve(worker: _Worker) -> None:
            while True:
                try:
                    i = todo.get_nowait()
                except queue.Empty:
                    return
                answer = worker.call(requests[i])
                if answer is None:
                    return  # the worker is gone: what is left goes to the others, the rest to the kernel
                if answer.get("ok"):
                    results[i] = answer.get("value")

        with self._lock:
            workers = list(self._workers)
        threads = [threading.Thread(target=serve, args=(w,), daemon=True) for w in workers]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        out = []
        for value in results:
            if isinstance(value, dict):
                try:
                    shape = _read(value["shape"])
                    _unlink(Path(value["shape"]))
                    value = {"volume": float(value["volume"]), "faces_a": list(value["faces_a"]),
                             "faces_b": list(value["faces_b"]), "shape": shape}
                except Exception:  # noqa: BLE001 - the kernel checks it itself
                    value = FAILED
            out.append(value)
        with self._lock:
            self._used = time.monotonic()
        return out


def _cost(task) -> int:
    from OCP.TopAbs import TopAbs_FACE

    from ..geometry import indexed_map

    a, b, _key = task
    return indexed_map(a, TopAbs_FACE).Extent() * indexed_map(b, TopAbs_FACE).Extent()


def _unlink(path: Path) -> None:
    try:
        path.unlink(missing_ok=True)
    except OSError:
        pass


_POOL: PairPool | None = None


def pool() -> PairPool | None:
    """The kernel's pool, or None when it has no workers (``GUSSET_PAIR_WORKERS=0``, or one core)."""
    global _POOL
    size = worker_count()
    if size < 1:
        return None
    if _POOL is None or _POOL.size != size:
        if _POOL is not None:
            _POOL.close()
        _POOL = PairPool(size)
        atexit.register(_POOL.close)
    return _POOL


# -------------------------------------------------------------------- the worker
def _check(request: dict[str, Any], shapes: dict[str, Any]) -> dict[str, Any] | None:
    from OCP.gp import gp_Trsf
    from OCP.TopLoc import TopLoc_Location

    from ..assembly.solve import _overlap

    def shape(path: str):
        if path not in shapes:
            if len(shapes) >= 64:
                shapes.pop(next(iter(shapes)))
            shapes[path] = _read(path)
        return shapes[path]

    placed = gp_Trsf()
    placed.SetValues(*request["key"][0], *request["key"][1], *request["key"][2])
    value = _overlap(shape(request["a"]), shape(request["b"]).Located(TopLoc_Location(placed)))
    if value is None:
        return None
    _write(value["shape"], Path(request["out"]))
    return {"volume": value["volume"], "faces_a": value["faces_a"], "faces_b": value["faces_b"],
            "shape": request["out"]}


def main() -> None:
    proto_fd = os.dup(1)
    os.dup2(2, 1)  # OCCT's console writes to fd 1 land on stderr, never on the protocol
    sys.stdout = sys.stderr
    out = os.fdopen(proto_fd, "w", encoding="utf-8", buffering=1, newline="\n")
    from ..assembly import solve  # noqa: F401 - imported once, before the ready line

    out.write(json.dumps({"ready": True, "pid": os.getpid()}) + "\n")
    shapes: dict[str, Any] = {}
    for line in sys.stdin:
        if not line.strip():
            continue
        try:
            answer = {"ok": True, "value": _check(json.loads(line), shapes)}
        except Exception as exc:  # noqa: BLE001 - the kernel checks this pair itself
            answer = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
        out.write(json.dumps(answer) + "\n")


if __name__ == "__main__":
    main()

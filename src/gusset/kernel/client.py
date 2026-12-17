"""Client side of the kernel worker: spawns it and makes blocking requests.

Thread-safe: requests are serialized with a lock, so the UI thread pool and the
agent's tool server can share one worker. A crashed or hung worker is killed
and started again on the next request; the failed request raises
``KernelError`` instead of taking the app down.

The worker's activity events and its console output go to the app's activity log (``gusset.activity``, the Status
tab) from the reader threads; they never wait on the app.
"""

from __future__ import annotations

import collections
import json
import queue
import re
import subprocess
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from ..activity import KERNEL, LOG, ActivityLog

# The worker's console lines: gmsh prefixes its own ("Info    : ..."); OCCT's warnings and failures start with a word
_GMSH = re.compile(r"^(Info|Warning|Error|Debug)\s+: (.*)$")  # gmsh pads the word, then " : "
_LEVEL_WORDS = (("error", "error"), ("*** err", "error"), ("fail", "error"), ("exception", "error"),
                ("warning", "warn"), ("*** warn", "warn"))


def console_entry(line: str) -> tuple[str, str, str]:
    """The level, source and text of a line the worker's native code wrote to the console."""
    m = _GMSH.match(line)
    if m:
        level = {"Info": "info", "Warning": "warn", "Error": "error", "Debug": "debug"}[m.group(1)]
        return level, "gmsh", m.group(2)
    low = line.lstrip().lower()
    for word, level in _LEVEL_WORDS:
        if low.startswith(word):
            return level, "occt", line
    if line.startswith("Traceback ") or line.startswith("  File "):
        return "error", "kernel", line
    return "info", "occt", line


class KernelError(RuntimeError):
    pass


class KernelClient:
    def __init__(self, python: str | None = None, startup_timeout: float = 120.0, timeout: float = 180.0):
        self.python = python  # None: this Python, or the frozen build's own executable
        self.startup_timeout = startup_timeout
        self.timeout = timeout
        self._proc: subprocess.Popen | None = None
        self._responses: queue.Queue = queue.Queue()
        self._stderr_tail: collections.deque[str] = collections.deque(maxlen=60)
        self._lock = threading.RLock()
        self._next_id = 1
        self.restarts = 0
        self.closed = False  # after close(): no new worker for a late request
        self.verbose = False  # the worker sends build123d's debug records (the Status tab's Verbose)
        self.log: ActivityLog = LOG

    # ------------------------------------------------------------------ process
    def _spawn(self) -> None:
        from ..runtime import child_env, module_command

        t0 = time.perf_counter()
        self.log.set_now(KERNEL, "starting the kernel worker")
        env = child_env()
        cmd = [self.python, "-m", "gusset.kernel.worker"] if self.python else module_command("gusset.kernel.worker")
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        self._proc = subprocess.Popen(
            cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
            env=env,
            creationflags=flags,
        )
        self._responses = queue.Queue()
        proc, responses = self._proc, self._responses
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

    def _read_stdout(self, proc: subprocess.Popen, responses: queue.Queue) -> None:
        assert proc.stdout is not None
        for line in proc.stdout:
            try:
                msg = json.loads(line)
            except json.JSONDecodeError:
                self._stderr_tail.append(f"[bad protocol line] {line.rstrip()}")
                continue
            if isinstance(msg, dict) and msg.get("event") == "progress":
                responses.put(msg)  # for the request's own thread (_wait)
            elif isinstance(msg, dict) and "event" in msg:
                self._on_event(msg)
            else:
                responses.put(msg)
        self.log.set_now(KERNEL, None)
        responses.put(None)  # EOF: the worker exited

    def _on_event(self, msg: dict) -> None:
        """An activity event from the worker (``kernel/events``), on the reader thread."""
        try:
            if msg["event"] == "now":
                self.log.set_now(KERNEL, msg.get("text") or None)
            elif msg["event"] == "log":
                self.log.add(str(msg.get("level", "info")), str(msg.get("source") or "kernel"),
                             str(msg.get("message", "")), str(msg.get("detail") or ""))
        except Exception:  # noqa: BLE001 - a malformed event is dropped, never the reader
            pass

    def _read_stderr(self, proc: subprocess.Popen) -> None:
        assert proc.stderr is not None
        for line in proc.stderr:
            line = line.rstrip()
            self._stderr_tail.append(line)
            if line.strip():
                self.log.add(*console_entry(line))

    def _wait(self, rid: int, timeout: float, on_progress: Callable[[dict], None] | None = None) -> dict:
        deadline = time.monotonic() + timeout
        while True:
            try:
                msg = self._responses.get(timeout=max(0.0, deadline - time.monotonic()))
            except queue.Empty:
                self._kill()
                self.log.error("kernel", f"kernel worker timed out after {timeout:.0f} s; it was stopped and starts "
                               "again on the next request", self.stderr_tail()[-4000:])
                raise KernelError(f"kernel worker timed out after {timeout:.0f}s; it was restarted") from None
            if msg is None:
                code = self._proc.wait() if self._proc else None
                tail = "\n".join(list(self._stderr_tail)[-15:])
                self._proc = None
                self.restarts += 1
                self.log.error("kernel", f"kernel worker exited unexpectedly (code {code}); it starts again on the "
                               "next request", tail)
                raise KernelError(f"kernel worker exited unexpectedly (code {code}); it will restart.\n{tail}")
            if msg.get("event") == "progress":
                if on_progress is not None:
                    try:
                        on_progress(msg.get("result") or {})
                    except Exception as exc:  # noqa: BLE001 - a snapshot for the viewport never fails the build
                        self.log.warn("kernel", f"could not show the build so far: {type(exc).__name__}: {exc}")
                continue
            if msg.get("id") == rid:
                return msg

    def _kill(self) -> None:
        if self._proc is not None:
            try:
                self._proc.kill()
                self._proc.wait(timeout=10)
            except Exception:
                pass
        self._proc = None
        self.restarts += 1

    @property
    def alive(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def stderr_tail(self) -> str:
        return "\n".join(self._stderr_tail)

    # ------------------------------------------------------------------ requests
    def request(self, op: str, timeout: float | None = None, *, on_progress: Callable[[dict], None] | None = None,
                **params: Any) -> Any:
        """One request to the worker; its result. ``on_progress`` gets each ``progress`` event the request sends (a
        build's results so far), on this thread, before the result."""
        with self._lock:
            if self.closed:
                raise KernelError("the kernel worker was shut down")
            if not self.alive:
                self._spawn()
            rid = self._next_id
            self._next_id += 1
            assert self._proc is not None and self._proc.stdin is not None
            try:
                request = {"id": rid, "op": op, "log": "debug" if self.verbose else "info", **params}
                self._proc.stdin.write(json.dumps(request) + "\n")
                self._proc.stdin.flush()
            except OSError:
                self._kill()
                self.log.error("kernel", "kernel worker pipe closed; it starts again on the next request")
                raise KernelError("kernel worker pipe closed; it will restart") from None
            msg = self._wait(rid, timeout or self.timeout, on_progress)
            if not msg.get("ok"):
                raise KernelError(msg.get("error", "kernel request failed"))
            return msg.get("result")

    def build(self, project_root: str | Path, parts: list[str] | None = None, components: bool | list[str] = True,
              assembly: bool = True, motion: bool = True, overrides: dict | None = None,
              overlay: str | Path | None = None, *, unmodified_import: bool = False,
              known_only: bool = False, on_progress: Callable[[dict], None] | None = None) -> dict:
        """Build and solve (``runner.build_project``). ``on_progress`` gets the results so far while a slow source
        still builds (``runner._send_progress``)."""
        extra = {"progress": True} if on_progress is not None else {}
        return self.request("build", project=str(project_root), parts=parts, components=components,
                            assembly=assembly, motion=motion, overrides=overrides,
                            overlay=str(overlay) if overlay else None, unmodified_import=unmodified_import,
                            known_only=known_only, on_progress=on_progress, **extra)

    def stiffness(self, **params: Any) -> dict:
        """Linear-elastic FE deflection of a part under a load (``gusset.bridge.stiffness``)."""
        return self.request("stiffness", timeout=max(self.timeout, 300.0), **params)

    def inspect_step(self, path: str | Path, cache_dir: str | Path | None = None) -> dict:
        """Read a STEP file (units, solids, healing; cached) and propose frames and a spec card
        (``gusset.catalog.stepfile``). Runs in the worker so a large file never blocks the UI."""
        return self.request("inspect_step", timeout=max(self.timeout, 600.0), path=str(path),
                            cache_dir=str(cache_dir) if cache_dir else None)

    def inspect_part_step(self, path: str | Path, source_pose: bool = False) -> dict:
        """Read a STEP file meant to be a made part (one solid): its size, its sheet thickness and its
        turned size (``gusset.processes.imported.inspect``). A batch also asks for the pose before turning."""
        return self.request("inspect_part_step", timeout=max(self.timeout, 600.0), path=str(path),
                            source_pose=source_pose)

    def inspect_step_parts(self, path: str | Path, split_dir: str | Path | None = None) -> dict:
        """Read every solid of a STEP as a possible made part, optionally extracting them."""
        return self.request("inspect_step_parts", timeout=max(self.timeout, 600.0), path=str(path),
                            split_dir=str(split_dir) if split_dir is not None else None)

    def step_faces(self, path: str | Path, solids: bool = False) -> dict:
        """Every face of a STEP with its exact surface (``processes/rebuild.describe_faces``); ``solids`` for a
        component's model.step with any number of solids."""
        return self.request("step_faces", timeout=max(self.timeout, 300.0), path=str(path), solids=solids)

    def catalog_thumbnail(self, entry: str, choices: dict | None, out: str | Path) -> dict:
        """Render a built-in catalog entry's image for the Components panel (``catalog/thumbnail.py``)."""
        return self.request("catalog_thumbnail", entry=entry, choices=choices or {}, out=str(out), timeout=120)

    def part_thumbnail(self, brep: str | Path, finish: dict, out: str | Path) -> dict:
        """Render a part's or component's image for the model tree from its BREP (``part_thumbnails.py``)."""
        return self.request("part_thumbnail", brep=str(brep), finish=finish, out=str(out), timeout=120)

    def drop_overlay(self, overlay: str | Path) -> dict:
        return self.request("drop_overlay", overlay=str(overlay))

    def export(self, project_root: str | Path, part: str, kind: str = "all", out: str | Path | None = None) -> dict:
        return self.request("export", project=str(project_root), part=part, kind=kind,
                            out=str(out) if out else None)

    def diff(self, before: str | Path | None, after: str | Path | None, out: str | Path | None = None,
             prefix: str = "", faces: list[int] | None = None) -> dict:
        """Where two builds of one part differ: added and removed regions, changed round features and the
        groups a reviewer sees (``gusset.partdiff``); the regions' solids go to ``out`` as BREPs."""
        return self.request("diff", timeout=max(self.timeout, 300.0), before=str(before) if before else None,
                            after=str(after) if after else None, out=str(out) if out else None, prefix=prefix,
                            faces=list(faces or []))

    def measure(self, project_root: str | Path, queries: list[dict]) -> dict:
        return self.request("measure", root=str(project_root), queries=queries)

    def drag_start(self, project_root: str | Path, instance: str, grab: list[float]) -> dict:
        return self.request("drag_start", root=str(project_root), instance=instance, grab=list(grab))

    def drag_move(self, origin: list[float], direction: list[float]) -> dict:
        return self.request("drag_move", origin=list(origin), direction=list(direction))

    def drag_end(self) -> dict:
        return self.request("drag_end")

    def close(self) -> None:
        with self._lock:
            if self.alive:
                try:
                    self.request("shutdown", timeout=10)
                    self._proc.wait(timeout=10)  # type: ignore[union-attr]
                except Exception:
                    self._kill()
            self._proc = None
            self.closed = True

    def __enter__(self) -> KernelClient:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

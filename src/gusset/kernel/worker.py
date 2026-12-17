"""Kernel worker process: ``python -m gusset.kernel.worker``.

Speaks JSON lines: one request per line on stdin, one response per line on
the original stdout. Anything else written to stdout (by part scripts or by
OCCT) goes to stderr so it cannot corrupt the protocol.
"""

from __future__ import annotations

import contextlib
import json
import os
import sys
import time
import traceback
from pathlib import Path

from . import events

QUIET_OPS = {"ping", "drop_overlay", "catalog_thumbnail", "part_thumbnail", "seed", "drag_move"}  # a debug row: frequent and quick
# drawn in the background for the model tree, between the user's requests: not shown as what the kernel runs now (no
# busy gear, no Status top line), since nothing waits for it
BACKGROUND_OPS = {"part_thumbnail"}


def _protocol_stream():
    proto_fd = os.dup(1)
    os.dup2(2, 1)  # C-level writes to fd 1 now land on stderr
    sys.stdout = sys.stderr
    return os.fdopen(proto_fd, "w", encoding="utf-8", buffering=1, newline="\n")


def handle(request: dict) -> dict:
    op = request.get("op")
    if op == "ping":
        return {"pid": os.getpid(), "python": sys.version.split()[0]}
    if op == "build":
        from .runner import build_project

        return build_project(
            request["project"],
            parts=request.get("parts"),
            components=request.get("components", True),
            assembly=request.get("assembly", True),
            motion=request.get("motion", True),
            overrides=request.get("overrides"),
            overlay=request.get("overlay"),
            unmodified_import=request.get("unmodified_import", False),
            known_only=request.get("known_only", False),
            progress=request.get("progress", False),
        )
    if op == "stiffness":
        from ..bridge.stiffness import solve_request

        return solve_request(request)
    if op == "inspect_step":
        from ..catalog.stepfile import inspect

        return inspect(request["path"], request.get("cache_dir"))
    if op == "inspect_part_step":
        from ..processes.imported import inspect

        return inspect(request["path"], source_pose=request.get("source_pose", False))
    if op == "inspect_step_parts":
        from ..processes.imported import inspect_parts

        return inspect_parts(request["path"], request.get("split_dir"))

    if op == "step_faces":
        from ..processes.rebuild import describe_faces

        return describe_faces(request["path"], solids=request.get("solids", False))
    if op == "preview_import_repair":
        from ..processes.import_repairs import preview

        return preview(**{k: v for k, v in request.items() if k not in {"op", "id", "log"}})
    if op == "catalog_thumbnail":
        from ..catalog.thumbnail import render_entry

        return render_entry(request["entry"], request.get("choices"), request["out"])
    if op == "part_thumbnail":
        from ..part_thumbnails import render

        return render(request["brep"], request["finish"], request["out"])
    if op == "drop_overlay":
        from .runner import drop_overlay

        return drop_overlay(request["overlay"])
    if op in ("measure", "drag_start", "drag_move", "drag_end"):
        from . import runner

        args = {k: v for k, v in request.items() if k not in {"op", "id", "log"}}
        return getattr(runner, op)(**args)
    if op == "seed":
        from .runner import seed_project

        return seed_project(request["src"], request["dst"])
    if op == "export":
        from .runner import export_part

        return export_part(request["project"], request["part"], request.get("kind", "all"), request.get("out"))
    if op == "diff":
        from ..partdiff import diff_breps, face_points

        out = diff_breps(request.get("before"), request.get("after"), request.get("out"), request.get("prefix", ""))
        if request.get("faces") and request.get("after"):
            out["faces"] = face_points(request["after"], request["faces"])
        return out
    if op == "step_roundtrip":
        from ..geometry import read_brep, step_roundtrip

        return step_roundtrip(read_brep(request["brep"]), request["step"])
    if op == "crash":  # used by tests to check crash recovery
        os._exit(3)
    raise ValueError(f"unknown op {op!r}")


def describe(request: dict) -> str:
    """A request in a few words, for the Status tab: the op and what it works on."""
    op = str(request.get("op"))
    if op == "build":
        what = Path(str(request.get("overlay") or request.get("project") or "")).name
        parts = request.get("parts")
        if parts is not None:
            what += f" ({', '.join(parts[:4])}{'…' if len(parts) > 4 else ''})" if parts else " (no parts)"
        return f"build {what}"
    for key in ("part", "path", "entry", "brep", "after", "project", "overlay"):
        if request.get(key):
            return f"{op} {Path(str(request[key])).name}"
    return op


def _run(request: dict) -> dict:
    """``handle`` inside a step, with a row for its outcome (the app's Status tab)."""
    op = request.get("op")
    what = describe(request)
    if "log" in request:
        events.set_verbose(request["log"] == "debug")
    quiet = op in QUIET_OPS
    events.log("debug" if quiet else "info", f"{what}: started")
    t0 = time.perf_counter()
    with contextlib.nullcontext() if op in BACKGROUND_OPS else events.step(what):
        try:
            result = handle(request)
        except Exception as exc:
            events.log("error", f"{what} failed after {events.seconds(t0)}: {type(exc).__name__}: {exc}",
                       traceback.format_exc(limit=8))
            raise
    events.log("debug" if quiet else "ok", f"{what} done in {events.seconds(t0)}")
    return result


def main() -> None:
    out = _protocol_stream()
    events.attach(out)
    events.install()
    # Import build123d once, up front, so the first build is not slower than the rest.
    import build123d  # noqa: F401

    out.write(json.dumps({"id": 0, "ok": True, "result": {"ready": True, "pid": os.getpid()}}) + "\n")
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        rid = None
        try:
            request = json.loads(line)
            rid = request.get("id")
            if request.get("op") == "shutdown":
                out.write(json.dumps({"id": rid, "ok": True, "result": {}}) + "\n")
                break
            response = {"id": rid, "ok": True, "result": _run(request)}
        except Exception as exc:
            response = {
                "id": rid,
                "ok": False,
                "error": f"{type(exc).__name__}: {exc}",
                "traceback": traceback.format_exc(limit=6),
            }
        with events._lock:  # an event line from another thread never splits a response
            out.write(json.dumps(response) + "\n")


if __name__ == "__main__":
    main()

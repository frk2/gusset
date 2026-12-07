"""Kernel worker process: ``python -m gusset.kernel.worker``.

Speaks JSON lines: one request per line on stdin, one response per line on
the original stdout. Anything else written to stdout (by part scripts or by
OCCT) goes to stderr so it cannot corrupt the protocol.
"""

from __future__ import annotations

import json
import os
import sys
import traceback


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

        return preview(**{k: v for k, v in request.items() if k not in {"op", "id"}})
    if op == "catalog_thumbnail":
        from ..catalog.thumbnail import render_entry

        return render_entry(request["entry"], request.get("choices"), request["out"])
    if op == "drop_overlay":
        from .runner import drop_overlay

        return drop_overlay(request["overlay"])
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


def main() -> None:
    out = _protocol_stream()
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
            response = {"id": rid, "ok": True, "result": handle(request)}
        except Exception as exc:
            response = {
                "id": rid,
                "ok": False,
                "error": f"{type(exc).__name__}: {exc}",
                "traceback": traceback.format_exc(limit=6),
            }
        out.write(json.dumps(response) + "\n")


if __name__ == "__main__":
    main()

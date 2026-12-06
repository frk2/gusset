"""Offscreen render of a project: ``python -m gusset.render PROJECT --out view.png``.

Builds the project with the kernel worker, loads it into a hidden OCCT viewer
and writes a PNG. Needs an OpenGL context (a display on Linux, or Xvfb).
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .qtenv import prepare_qt_platform


def render_project(root: str | Path, out: str | Path, view: str = "iso", width: int = 800, height: int = 600,
                   select: list[str] | None = None, joints: dict | None = None, glyphs: bool = True,
                   ghost: dict | None = None, loose: bool = False, task: str | None = None,
                   mode: str = "overlay", cosmetics: bool = True, annotations: bool = True) -> dict:
    """Render ``root`` to ``out`` with the assembly posed at its joint values (``joints`` poses
    some at other values: {name: value}), optionally with a bridge variant's ``ghost``, or a whole
    ``task``'s diff ("T-3": its last revision, ``taskdiff.load_spec``) in ``mode`` (overlay, before
    or after) with the rest dimmed. Parts that are not in the assembly are left out unless ``loose``; weld beads
    and threads (cosmetics) are drawn unless ``cosmetics`` is False, and datums, dimensions and constraints unless
    ``annotations`` is False.
    Must run where a QApplication exists or can be created."""
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication

    from .app.scene import items_from_results
    from .app.viewer import OCCViewerWidget
    from .kernel.client import KernelClient

    app = QApplication.instance() or QApplication(sys.argv[:1])
    with KernelClient() as kernel:
        result = kernel.build(root, motion=False)
    asm = result.get("assembly")
    if joints and asm and asm.get("ok"):
        from .assembly import pose

        by_name = {j["name"]: j for j in asm["joints"]}
        overrides = {n: pose.values_for(by_name[n], v) for n, v in joints.items() if n in by_name}
        placed = pose.repose(asm, overrides)
        for inst in asm["instances"]:
            if inst["name"] in placed:
                inst["placement"] = pose.to_list(placed[inst["name"]])
    widget = OCCViewerWidget()
    widget.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    widget.resize(width, height)
    widget.show()
    app.processEvents()
    core = widget.ensure_core()
    core.annotations.visible = annotations
    core.annotations.references_visible = annotations  # datums and reference geometry; never the primary planes
    if asm and asm.get("ok"):
        core.annotations.data = asm.get("annotations") or {}
    core.show_cosmetics = cosmetics  # before the items: their threads are drawn with them
    widget.set_items(items_from_results(result["items"], asm, loose=loose or None))
    if asm and asm.get("ok") and glyphs:
        core.set_joints(asm["joints"])
    if asm and asm.get("ok"):
        core.set_cosmetics(asm.get("cosmetics"), redraw=False)
    if ghost:
        core.set_ghost(ghost)
    core.set_view(view)
    if task:
        from .taskdiff import load_spec

        spec = load_spec(root, task)
        core.set_diff(dict(spec, mode=mode, context=0.85), redraw=False)
        core.fit_diff(redraw=False, margin=0.08)
    for name in select or []:
        widget.select_body(name, add=True)
    path = core.render_png(out, width, height)
    info = {"out": str(path), "items": [i["name"] for i in result["items"] if i.get("ok")],
            "errors": {i["name"]: i.get("error") for i in result["items"] if not i.get("ok")},
            "gl": core.gl_info()}
    widget.close()
    widget.deleteLater()
    app.processEvents()
    return info


def render_diff(spec: dict, out: str | Path, view: str = "iso", width: int = 800, height: int = 600, *,
                cosmetics: bool = True) -> dict:
    """Render one part's diff (``ViewerCore.set_diff``: the part alone, added material green, removed red,
    numbered pins) to ``out``."""
    from PySide6.QtWidgets import QApplication

    from .app.task_report import ReportRenderer

    app = QApplication.instance() or QApplication(sys.argv[:1])
    renderer = ReportRenderer()
    try:
        Path(out).write_bytes(renderer.render_diff(spec, (width, height), view, cosmetics=cosmetics))
    finally:
        renderer.close()
        app.processEvents()
    return {"out": str(out), "diff": spec.get("part")}


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("project")
    p.add_argument("--out", required=True)
    p.add_argument("--view", default="iso")
    p.add_argument("--width", type=int, default=800)
    p.add_argument("--height", type=int, default=600)
    p.add_argument("--select", action="append", help="select a body by name (repeatable)")
    p.add_argument("--joint", action="append", default=[], help="pose a joint: NAME=VALUE (VALUE: number, or "
                   "comma-separated for cylindrical/ball)")
    p.add_argument("--joints", help="JSON object of joint name -> value")
    p.add_argument("--no-glyphs", action="store_true", help="do not draw joint axes")
    p.add_argument("--no-cosmetics", action="store_true", help="do not draw weld beads or threads")
    p.add_argument("--no-annotations", action="store_true", help="do not draw datums, reference geometry, dimensions and constraints")
    p.add_argument("--ghost", help="JSON file with a bridge variant's ghost (propose_bridge)")
    p.add_argument("--loose", action="store_true", help="also show parts that are not in the assembly")
    p.add_argument("--diff", help="JSON file with a part diff to render instead of the project (versions.version_spec)")
    p.add_argument("--task", help="a task id (T-3): its whole diff over the project, the rest dimmed")
    p.add_argument("--mode", default="overlay", choices=("overlay", "before", "after"), help="with --task")
    args = p.parse_args(argv)
    if args.diff:
        prepare_qt_platform()
        spec = json.loads(Path(args.diff).read_text(encoding="utf-8"))
        print(json.dumps(render_diff(spec, args.out, args.view, args.width, args.height, cosmetics=not args.no_cosmetics)))
        return 0
    joints = json.loads(args.joints) if args.joints else {}
    for spec in args.joint:
        name, _, value = spec.partition("=")
        nums = [float(v) for v in value.split(",")]
        joints[name] = nums[0] if len(nums) == 1 else nums
    prepare_qt_platform()
    ghost = json.loads(Path(args.ghost).read_text(encoding="utf-8")) if args.ghost else None
    info = render_project(args.project, args.out, args.view, args.width, args.height, args.select, joints or None,
                          not args.no_glyphs, ghost, args.loose, args.task, args.mode, not args.no_cosmetics,
                          not args.no_annotations)
    print(json.dumps({k: v for k, v in info.items() if k != "gl"} | {"renderer": info["gl"].get("GLdevice")}))
    return 0


if __name__ == "__main__":
    sys.exit(main())

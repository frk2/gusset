"""The agent's ``render_view`` renders offscreen: the user's viewport shows nothing of it.

``render_view`` poses the scene for its picture (a named view, joint values, a bridge ghost, a task's diff),
renders it with ``V3d_View::ToPixMap`` and puts everything back. OCCT drew the named view on screen (``set_view``
with a redraw, ``SetProj`` with the view's immediate update on), and ``render_png`` drew the posed scene again
after its render, so the user's viewport flashed the agent's view while the agent looked."""

from __future__ import annotations

import base64
import hashlib

import pytest
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
from OCP.gp import gp_Pnt
from PySide6.QtGui import QGuiApplication

from gusset.geometry import write_brep
from tests.ui.helpers import open_window

pytestmark = pytest.mark.gl

PNG = b"\x89PNG"
IDENTITY = [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0]
# what the core does while the agent renders; the screen is grabbed after each
STEPS = ("set_view", "set_ghost", "set_placements", "set_diff", "fit_diff", "redraw")
GRABS: dict[str, object] = {}  # screen grabs by digest, saved as evidence


def _on_screen(viewer) -> str:
    """What the native window shows now (OCCT draws it, so ``QWidget.grab`` cannot read it)."""
    image = QGuiApplication.primaryScreen().grabWindow(int(viewer.winId())).toImage()
    digest = hashlib.sha1(bytes(image.constBits())).hexdigest()
    GRABS.setdefault(digest, image)
    return digest


def _camera(core) -> tuple:
    cam = core.view.Camera()
    return tuple(round(v, 6) for p in (cam.Eye(), cam.Center(), cam.Up()) for v in (p.X(), p.Y(), p.Z())) \
        + (round(cam.Scale(), 6),)


def _placements(core) -> dict[str, tuple]:
    return {n: tuple(round(i.trsf().Value(r, c), 6) for r in (1, 2, 3) for c in (1, 2, 3, 4))
            for n, i in core.items.items() if i.placement is not None}


def _watch(viewer) -> list[tuple[str, str]]:
    """The screen after each step of a render, and on entering and leaving ``render_png``. The wrappers stay on the
    core until its window closes, which frees all the core holds (``ViewerCore.close``)."""
    seen: list[tuple[str, str]] = []
    core = viewer.core

    def wrap(name):
        real = getattr(core, name)

        def wrapper(*args, **kwargs):
            if name == "render_png":
                seen.append(("render_png start", _on_screen(viewer)))
            out = real(*args, **kwargs)
            seen.append((name, _on_screen(viewer)))
            return out

        setattr(core, name, wrapper)

    for name in (*STEPS, "render_png"):
        wrap(name)
    return seen


@pytest.fixture
def demo_window(qtbot, demo_project, fake_cli):
    window = open_window(qtbot, demo_project)
    window.resize(1280, 800)
    qtbot.wait(400)  # the bars' fades and the first frames settle
    core = window.viewer.core
    before = _on_screen(window.viewer)
    core.set_view("top")
    turned = _on_screen(window.viewer)
    core.set_view("iso")
    qtbot.wait(100)
    if turned == before:
        window.close()
        pytest.skip("this display's screen grab does not show the OpenGL window")
    yield window
    window.close()


def _box_brep(path, corner, size) -> str:
    return str(write_brep(BRepPrimAPI_MakeBox(gp_Pnt(*corner), *size).Shape(), path))


@pytest.mark.parametrize("case", ["view", "joints", "view+joints", "ghost", "task diff"])
@pytest.mark.pr_ui
def test_render_view_leaves_the_viewport_unchanged(qtbot, demo_window, monkeypatch, tmp_path, evidence_dir, case):
    window = demo_window
    controller, viewer, core = window.controller, window.viewer, window.viewer.core
    camera = _camera(core)
    ghost_spec = core.ghost_spec
    placements = _placements(core)
    shown = _on_screen(viewer)
    assert _on_screen(viewer) == shown, "the viewport is still changing before the render"

    if case == "ghost":
        spec = {"part": {"brep": _box_brep(tmp_path / "ghost.brep", (-60, -40, 5), (40, 30, 20)),
                         "tag": "SHEET", "placement": IDENTITY}}
        monkeypatch.setattr(controller.project_service, "ghost", lambda variant: spec)
    seen = _watch(viewer)
    if case == "task diff":
        after = _box_brep(tmp_path / "after.brep", (-20, -20, 0), (40, 40, 30))
        added = _box_brep(tmp_path / "added.brep", (-20, -20, 20), (40, 40, 10))
        spec = {"task": "T-1", "rev": 1, "hide": ["knob"], "pins": [],
                "bodies": [{"instance": "knob", "part": "knob", "after": after, "added": added, "label": "knob v1 → v2"}],
                "groups": [{"pin": 1, "part": "knob", "text": "taller"}]}
        out = controller.render_task_diff(spec, "top", 800, 560)
    else:
        args = {"view": "current" if case == "joints" else "front", "width": 800, "height": 560}
        if "joints" in case:
            args["joints"] = {"shaft_spin": 90}
        if case == "ghost":
            args["ghost"] = "A"
        out = controller.call_tool("render_view", args)
    png = base64.b64decode(out["png_base64"])
    assert png.startswith(PNG)
    qtbot.wait(50)

    slug = case.replace(" ", "-").replace("+", "-")
    (evidence_dir / f"render-view-{slug}-agent.png").write_bytes(png)
    GRABS[shown].save(str(evidence_dir / f"render-view-{slug}-screen-before.png"))
    GRABS[_on_screen(viewer)].save(str(evidence_dir / f"render-view-{slug}-screen-after.png"))
    assert seen and any(step == "render_png start" for step, _ in seen), "the render did not run"
    flashed = [step for step, screen in seen if screen != shown]
    for i, (step, screen) in enumerate(s for s in seen if s[1] != shown):
        GRABS[screen].save(str(evidence_dir / f"render-view-{slug}-flash-{i}-{step.replace(' ', '-')}.png"))
    assert not flashed, f"the viewport changed during the agent's render, after: {flashed}"
    assert _on_screen(viewer) == shown, "the viewport did not come back as it was"
    assert _camera(core) == camera
    assert core.ghost_spec == ghost_spec and core.diff_spec is None
    assert _placements(core) == placements

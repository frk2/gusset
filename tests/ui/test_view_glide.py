"""A view change glides from the old view to the new one without first flashing the new view.

A glide sets the end camera, notes it, puts the start camera back and eases between them. OCCT draws
a frame inside its camera calls (``V3d_View::SetProj``, ``FitAll``) unless the view's immediate update
is off, so a click on a view cube face showed the end view for a frame before the glide began from the
old one: a flicker."""

from __future__ import annotations

import hashlib

import pytest
from OCP.AIS import AIS_ViewCubeOwner
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
from OCP.gp import gp_Pnt, gp_Trsf
from PySide6.QtGui import QGuiApplication

from gusset.app.scene import SceneItem
from gusset.app.viewer import VIEWS, OCCViewerWidget

pytestmark = pytest.mark.gl


def _on_screen(viewer) -> str:
    """What the native window shows now (OCCT draws it, so ``QWidget.grab`` cannot read it)."""
    image = QGuiApplication.primaryScreen().grabWindow(int(viewer.winId())).toImage()
    return hashlib.sha1(bytes(image.constBits())).hexdigest()


def _cube_face(core, orientation) -> tuple[int, int]:
    """A physical pixel on the view cube's face that turns the view to ``orientation``."""
    w, _h = core.window.Size()
    cx, cy = w - int(85 * core.scale), int(85 * core.scale)
    try:
        for dy in range(-40, 41, 4):
            for dx in range(-40, 41, 4):
                x, y = cx + int(dx * core.scale), cy + int(dy * core.scale)
                core.context.MoveTo(x, y, core.view, False)
                owner = core.context.DetectedOwner() if core.context.HasDetected() else None
                if isinstance(owner, AIS_ViewCubeOwner) and owner.MainOrientation() == orientation:
                    return x, y
    finally:
        core.context.MoveTo(-10000, -10000, core.view, False)
    raise AssertionError("no view cube face for that view")


@pytest.fixture
def glide_viewer(qtbot, monkeypatch):
    monkeypatch.setenv("GUSSET_REDUCED_MOTION", "0")
    viewer = OCCViewerWidget()
    qtbot.addWidget(viewer)
    viewer.resize(720, 480)
    with qtbot.waitExposed(viewer):
        viewer.show()
    core = viewer.ensure_core()
    plate = BRepPrimAPI_MakeBox(gp_Pnt(-50, -30, 0), 100, 60, 4).Shape()
    post = BRepPrimAPI_MakeBox(gp_Pnt(20, -10, 4), 20, 20, 40).Shape()
    core.set_items([SceneItem("plate", "part", "MACHINED", plate, placement=gp_Trsf()),
                    SceneItem("post", "part", "MACHINED", post, placement=gp_Trsf())])
    core.set_view("iso")
    qtbot.wait(50)
    yield viewer
    viewer.release()


@pytest.mark.parametrize("how", ["cube", "button", "fit"])
@pytest.mark.pr_ui
def test_glide_starts_from_the_shown_view(qtbot, glide_viewer, how):
    viewer = glide_viewer
    core = viewer.core
    if how == "fit":
        core.view.SetScale(core.view.Scale() * 3)  # zoomed in: F fits the model again
        core.redraw()
        qtbot.wait(50)
    shown = _on_screen(viewer)
    seen: list[str] = []  # the screen once the glide's end camera is set, before the glide starts

    def watch(name):
        real = getattr(core, name)

        def wrapper(*args, **kwargs):
            out = real(*args, **kwargs)
            seen.append(_on_screen(viewer))
            return out

        setattr(core, name, wrapper)

    if how == "cube":
        watch("fit")  # a cube face: SetProj, then fit
        x, y = _cube_face(core, VIEWS["top"])
        r = viewer.devicePixelRatioF()
        viewer.click_at(round(x / r), round(y / r))
    elif how == "button":
        watch("set_view")
        viewer.set_view("top")
    else:
        watch("fit")
        viewer.fit()
    assert seen, "the view change did not run"
    assert viewer.gliding
    qtbot.waitUntil(lambda: not viewer.gliding, timeout=5000)
    qtbot.wait(50)
    if _on_screen(viewer) == shown:
        pytest.skip("this display's screen grab does not show the OpenGL window")
    assert seen[0] == shown, "the new view flashed on screen before the glide began"


@pytest.mark.pr_ui
def test_drag_and_wheel_still_draw(qtbot, glide_viewer):
    """With immediate update off, a drag or a wheel turn draws through ``move_camera``."""
    from PySide6.QtCore import QPoint, QPointF, Qt
    from PySide6.QtGui import QWheelEvent
    from PySide6.QtWidgets import QApplication

    viewer = glide_viewer
    shown = _on_screen(viewer)
    start = QPoint(300, 260)
    qtbot.mousePress(viewer, Qt.MouseButton.LeftButton, pos=start)
    for i in range(1, 6):
        qtbot.mouseMove(viewer, start + QPoint(12 * i, 4 * i))
    turned = _on_screen(viewer)
    qtbot.mouseRelease(viewer, Qt.MouseButton.LeftButton, pos=start + QPoint(60, 20))
    if turned == shown and _same_after_redraw(viewer):
        pytest.skip("this display's screen grab does not show the OpenGL window")
    assert turned != shown, "a drag did not draw"
    pos = QPointF(300, 240)
    QApplication.sendEvent(viewer, QWheelEvent(pos, viewer.mapToGlobal(pos), QPoint(), QPoint(0, 240),
                                               Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier,
                                               Qt.ScrollPhase.NoScrollPhase, False))
    assert _on_screen(viewer) != turned, "a wheel turn did not draw"


def _same_after_redraw(viewer) -> bool:
    """True when the screen grab cannot see OCCT's frames (a new view drawn looks the same)."""
    before = _on_screen(viewer)
    viewer.core.set_view("top")
    return _on_screen(viewer) == before

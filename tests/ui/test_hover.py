"""Pointer and body highlights respect the depth of the assembly's visible geometry; a click dismisses a highlight."""

import pytest
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
from OCP.gp import gp_Pnt, gp_Trsf
from PIL import Image, ImageChops
from PySide6.QtCore import QPoint

from gusset.app.scene import SceneItem
from gusset.app.viewer import OCCViewerWidget

pytestmark = pytest.mark.gl


@pytest.fixture(autouse=True)
def _cursor_back():
    """The real cursor goes back where it was if a test moved it (``_hover_to``)."""
    from PySide6.QtGui import QCursor

    was = QCursor.pos()
    yield
    if QCursor.pos() != was:
        QCursor.setPos(was)


def _hover_to(qtbot, viewer, core, pt) -> None:
    """Move the pointer to ``pt`` until OCCT detects what is there. Windows drops a synthetic move to the native
    viewport now and then: the real cursor goes there instead, as a hand would move it."""
    from PySide6.QtGui import QCursor

    qtbot.mouseMove(viewer, pt)
    try:
        qtbot.waitUntil(lambda: core.context.HasDetected(), timeout=2500)
    except Exception:  # noqa: BLE001 - pytest-qt's TimeoutError
        QCursor.setPos(viewer.mapToGlobal(pt))
        qtbot.waitUntil(lambda: core.context.HasDetected())


def _two_boxes(qtbot):
    """A wide plate under a narrower plank that crosses it, seen from the top."""
    viewer = OCCViewerWidget()
    qtbot.addWidget(viewer)
    viewer.resize(720, 480)
    with qtbot.waitExposed(viewer):
        viewer.show()
    core = viewer.ensure_core()
    rear = BRepPrimAPI_MakeBox(gp_Pnt(-50, -30, 0), 100, 60, 4).Shape()
    front = BRepPrimAPI_MakeBox(gp_Pnt(-14, -42, 12), 28, 84, 4).Shape()
    core.set_items([SceneItem("rear", "part", "MACHINED", rear, placement=gp_Trsf()),
                    SceneItem("front", "part", "MACHINED", front, placement=gp_Trsf())])
    core.set_view("top")
    return viewer, core


@pytest.mark.parametrize("mode", ["body", "face", "edge"])
@pytest.mark.pr_ui
def test_hover_highlight_stays_behind_nearer_part(qtbot, evidence_dir, mode):
    viewer, core = _two_boxes(qtbot)
    core.filters = {kind: kind == mode for kind in core.filters}
    core.apply_filters()

    def capture(label):
        path = evidence_dir / f"ui-hover-{mode}-{label}.png"
        core.render_png(path, *core.window.Size())
        with Image.open(path) as img:
            return img.convert("RGB")

    qtbot.mouseMove(viewer, QPoint(5, 5))
    before = capture("idle")
    hover = (-30, 30 if mode == "edge" else 0, 4)
    _hover_to(qtbot, viewer, core, viewer.point_to_widget("rear", hover))
    assert core.context.DetectedInteractive() == core.ais["rear"]
    after = capture("active")

    def delta(point):
        x, y = core.project("rear", point)
        patch = (x - 3, y - 3, x + 4, y + 4)
        return max(channel[1] for channel in ImageChops.difference(before.crop(patch), after.crop(patch)).getextrema())

    # Whole-body hover uses the outline. The near box crosses both the rear face and its edge.
    y = 0 if mode == "face" else 30
    assert delta((-30, y, 4)) > 15, "the visible rear geometry should still highlight"
    assert delta((0, y, 4)) <= 2, "the opaque part in front should not change colour"


@pytest.mark.pr_ui
def test_body_highlight_stays_behind_nearer_part(qtbot, evidence_dir):
    """A joint's (or a check's) body highlight tints the body in the scene's depth: the plank in front keeps
    its colour where it covers the highlighted plate."""
    viewer, core = _two_boxes(qtbot)

    def capture(label):
        path = evidence_dir / f"ui-body-highlight-{label}.png"
        core.render_png(path, *core.window.Size())
        with Image.open(path) as img:
            return img.convert("RGB")

    before = capture("idle")
    assert core.highlight([{"component": "rear", "topology": "body", "id": "rear/body"}], "info") == 1
    after = capture("active")

    def delta(point):
        x, y = core.project("rear", point)
        patch = (x - 3, y - 3, x + 4, y + 4)
        return max(channel[1] for channel in ImageChops.difference(before.crop(patch), after.crop(patch)).getextrema())

    assert delta((-30, 0, 4)) > 8, "the visible plate should tint"
    assert delta((0, 0, 16)) <= 2, "the plank in front of the plate should not change colour"


@pytest.mark.pr_ui
def test_click_in_the_scene_clears_the_highlight(qtbot):
    viewer, core = _two_boxes(qtbot)
    body = [{"component": "rear", "topology": "body", "id": "rear/body"}]
    core.highlight(body, "info")
    viewer.click_at(*_widget(viewer, core, "rear", (-30, 0, 4)))  # a pick
    assert core.highlights == [] and [r["component"] for r in viewer.selection()] == ["rear"]
    core.highlight(body, "info")
    viewer.click_at(8, viewer.height() - 8)  # empty space
    assert core.highlights == [] and viewer.selection() == []


def _widget(viewer, core, name, xyz):
    pt = viewer.point_to_widget(name, xyz)
    return pt.x(), pt.y()

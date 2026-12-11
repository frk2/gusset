"""Pointer and body highlights respect the depth of the assembly's visible geometry; a click dismisses a highlight."""

import pytest
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
from OCP.gp import gp_Pnt, gp_Trsf
from PIL import Image, ImageChops
from PySide6.QtCore import QPoint

from gusset.app.scene import SceneItem
from gusset.app.viewer import OCCViewerWidget

pytestmark = pytest.mark.gl


def _hover_to(qtbot, viewer, core, pt) -> None:
    """Move the pointer to ``pt`` until OCCT detects what is there. Qt drops a synthetic move to where it thinks the
    cursor already is (a case before hovered the same point in a window at the same place): one pixel off and back.
    In Windows' test VM a synthetic move, or the real cursor's, often never reaches the native viewport at all; then
    the viewport gets the move as Qt hands one over, so its own ``mouseMoveEvent`` hovers there."""
    from PySide6.QtCore import QEvent, QPointF, Qt
    from PySide6.QtGui import QMouseEvent
    from PySide6.QtWidgets import QApplication

    for p in (pt + QPoint(1, 0), pt):
        qtbot.mouseMove(viewer, p)
    try:
        qtbot.waitUntil(lambda: core.context.HasDetected(), timeout=1000)
        return
    except Exception:  # noqa: BLE001 - pytest-qt's TimeoutError
        pass
    QApplication.sendEvent(viewer, QMouseEvent(QEvent.Type.MouseMove, QPointF(pt), QPointF(viewer.mapToGlobal(pt)),
                                               Qt.MouseButton.NoButton, Qt.MouseButton.NoButton,
                                               Qt.KeyboardModifier.NoModifier))
    qtbot.waitUntil(lambda: core.context.HasDetected(), timeout=2500)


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

    # Whole-body hover uses the outline. The near box crosses both the rear face and its edge. A face lights only a
    # little (its own finish a little brighter: about 18 of 255 on this steel on the dark theme, less on the light).
    y = 0 if mode == "face" else 30
    assert delta((-30, y, 4)) > 6, "the visible rear geometry should still highlight"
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


@pytest.mark.pr_ui
def test_part_highlights_are_its_own_colour_a_little_brighter(qtbot, evidence_dir):
    """A face under the cursor and a selected body keep their finish's colour, a little brighter: never a colour of
    their own (the old peach hover and accent selection), never so bright they wash the part out."""
    viewer, core = _two_boxes(qtbot)
    at = (-30, 0, 4)

    def pixel(label):
        path = evidence_dir / f"ui-part-{label}.png"
        core.render_png(path, *core.window.Size())
        x, y = core.project("rear", at)
        with Image.open(path) as img:
            return img.convert("RGB").getpixel((x, y))

    qtbot.mouseMove(viewer, QPoint(5, 5))
    idle = pixel("idle")
    core.filters = {kind: kind == "face" for kind in core.filters}
    core.apply_filters()
    _hover_to(qtbot, viewer, core, viewer.point_to_widget("rear", at))
    hover = pixel("face-hover")
    core.filters = {kind: kind == "body" for kind in core.filters}
    core.apply_filters()
    viewer.click_at(*_widget(viewer, core, "rear", at))
    qtbot.mouseMove(viewer, QPoint(5, 5))
    core.context.MoveTo(-10000, -10000, core.view, True)
    picked = pixel("selected")

    def lift(c):
        return sum(c) / 3 - sum(idle) / 3

    def tint(c):  # how far the colour is from the idle one's hue: its channels' spread against the idle spread
        return max(abs((c[i] - c[j]) - (idle[i] - idle[j])) for i, j in ((0, 1), (1, 2), (0, 2)))

    assert 6 < lift(hover) < 40, (idle, hover)
    assert lift(hover) < lift(picked) < 60, (idle, hover, picked)
    assert tint(hover) <= 6 and tint(picked) <= 6, (idle, hover, picked)

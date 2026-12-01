"""Pointer highlights respect the depth of the assembly's visible geometry."""

import pytest
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
from OCP.gp import gp_Pnt, gp_Trsf
from PIL import Image, ImageChops
from PySide6.QtCore import QPoint

from gusset.app.scene import SceneItem
from gusset.app.viewer import OCCViewerWidget

pytestmark = pytest.mark.gl


@pytest.mark.parametrize("mode", ["body", "face", "edge"])
@pytest.mark.pr_ui
def test_hover_highlight_stays_behind_nearer_part(qtbot, evidence_dir, mode):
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
    qtbot.mouseMove(viewer, viewer.point_to_widget("rear", hover))
    qtbot.waitUntil(lambda: core.context.HasDetected())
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

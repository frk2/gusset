"""The ground's grid on the GPU tier (forced here, so software GL on a virtual display runs it too): drawn over the
ground disc by its own shader program, without an OpenGL error, with a spacing that follows the zoom."""

from __future__ import annotations

import pytest
from PySide6.QtGui import QImage

pytestmark = pytest.mark.gl

SIZE = 480


def _row_lines(on: QImage, off: QImage) -> list[float]:
    """The rows where the grid draws a line (``on`` against ``off``, the grid hidden), down a column near the middle
    that runs between its lines across (the one with the fewest changed pixels)."""
    def marks(x):
        return [sum(abs(a - b) for a, b in zip(on.pixelColor(x, y).getRgb()[:3], off.pixelColor(x, y).getRgb()[:3],
                                                strict=True)) > 3 for y in range(SIZE)]

    marked = min((marks(x) for x in range(SIZE // 2 - 30, SIZE // 2 + 30, 3)), key=sum)
    lines, start = [], None
    for y, hit in enumerate([*marked, False]):
        if hit and start is None:
            start = y
        elif not hit and start is not None:
            lines.append((start + y - 1) / 2)
            start = None
    return lines


@pytest.mark.pr_ui
def test_ground_grid_follows_the_zoom(monkeypatch, qtbot, evidence_dir, capfd):
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
    from OCP.gp import gp_Pnt, gp_Trsf, gp_Vec
    from PySide6.QtCore import Qt

    from gusset.app import look
    from gusset.app.scene import SceneItem
    from gusset.app.viewer import OCCViewerWidget

    monkeypatch.setenv("GUSSET_VIEW_QUALITY", "high")
    w = OCCViewerWidget()
    w.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    w.resize(SIZE, SIZE)
    qtbot.addWidget(w)
    w.show()
    core = w.ensure_core()

    def placed(x):
        trsf = gp_Trsf()
        trsf.SetTranslation(gp_Vec(x, 0, 0))
        return trsf

    # two small blocks far apart on x (placed, so not laid out side by side): the floor between them, under the
    # view's centre, is open
    items = [SceneItem(name=name, kind="part", tag="MACHINED", provenance={"kind": "made", "material": "6061-T6"},
                       shape=BRepPrimAPI_MakeBox(gp_Pnt(-10, -10, 0), 20, 20, 20).Shape(), placement=placed(x))
             for name, x in (("left", -150), ("right", 150))]
    w.set_items(items)
    core.set_view("top")
    ground = core.ground
    core.redraw()
    assert ground.shown and ground.grid is not None and core.context.IsDisplayed(ground.grid)
    program = ground.grid.Attributes().ShadingAspect().Aspect().ShaderProgram()
    assert program is not None and program.GetId().ToCString().startswith("gusset_grid_")

    camera = core.view.Camera()
    scale = camera.Scale()
    spacing = {}
    for zoom in (2, 20):
        camera.SetScale(scale / zoom)
        on = QImage(str(core.render_png(evidence_dir / f"ground-grid-top-x{zoom}.png", SIZE, SIZE)))
        core.context.Erase(ground.grid, False)
        off = QImage(str(core.render_png(evidence_dir / f"ground-grid-top-x{zoom}-bare.png", SIZE, SIZE)))
        core.context.Display(ground.grid, False)
        rows = [y for y in _row_lines(on, off) if abs(y - SIZE / 2) < SIZE / 4]  # where the grid is full
        assert len(rows) >= 2, f"no grid lines at {zoom}x: {rows}"
        px = min(b - a for a, b in zip(rows, rows[1:], strict=False))
        assert px >= look.GRID_CELL - 1, f"lines {px:.1f} px apart at {zoom}x"  # never denser than the finest cell
        spacing[zoom] = px * core.view.Convert(1000) / 1000  # mm
    # ten times closer, the next finer level shows: lines a tenth as far apart in the world
    assert spacing[20] == pytest.approx(spacing[2] / 10, rel=0.15), spacing
    out = capfd.readouterr()
    errors = [line for line in (out.out + out.err).splitlines() if "TKOpenGl" in line and "Error" in line]
    assert not errors, errors[:6]

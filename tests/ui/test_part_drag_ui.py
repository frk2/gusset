"""Ctrl-drag a component through its degrees of freedom (decided with Faraz on 2026-12-08, Scratchpad mockup "Component
DOF and Ctrl-drag": Q1 the tree's labels as they were, the DOF wrapped to the second line when the panel is too
narrow; Q2 A, the part follows the cursor as far as its freedom lets it, a ghost where it started and a band for the
pull; Q3 B, release writes it into assembly.py as one undoable step). Real mouse events on the viewport: a floating
block laid flat on Top (3 DOF) slides but stays on Top; a hinged arm swings about its hinge; Esc puts a drag back;
a Ctrl-click without a drag still toggles the selection."""

import re
import shutil

import pytest
from OCP.Bnd import Bnd_Box
from OCP.BRepBndLib import BRepBndLib
from OCP.TopLoc import TopLoc_Location
from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import QApplication

from gusset.app.capture import capture_window
from gusset.app.settings import app_settings
from tests.assembly.cases import HEAD
from tests.conftest import REPO
from tests.ui.helpers import activate

pytestmark = pytest.mark.gl

BODY = ('ASSEMBLY.add("block", "stop_block", at=(-10, 70, 25), rotate=(0, 0, 30))\n'
        'ASSEMBLY.add("arm")\n'
        'ASSEMBLY.revolute("hinge", frame("plate", "hinge"), face("arm", 10, type="cylinder", radius=3, '
        'center=(-20, 0, 2.5)), angle=0, limits=(0, 120))\n'
        'ASSEMBLY.constrain("flat", "coincident", face("block", 1, type="plane"), reference("top"))\n')


def _inst(w, name):
    return next(i for i in w.assembly["instances"] if i["name"] == name)


def _centre(w, name) -> QPoint:
    """The middle of a component on screen (logical pixels)."""
    core = w.viewer.core
    item = core.items[name]
    box = Bnd_Box()
    BRepBndLib.Add_s(item.shape.Moved(TopLoc_Location(item.trsf())), box)
    lo, hi = box.CornerMin(), box.CornerMax()
    x, y = core.view.Convert((lo.X() + hi.X()) / 2, (lo.Y() + hi.Y()) / 2, (lo.Z() + hi.Z()) / 2)
    r = w.viewer.devicePixelRatioF()
    return QPoint(round(x / r), round(y / r))


def _mouse(w, kind, pos: QPoint, ctrl=True, buttons=True):
    button = Qt.MouseButton.LeftButton if kind != QEvent.Type.MouseMove else Qt.MouseButton.NoButton
    held = Qt.MouseButton.LeftButton if buttons and kind != QEvent.Type.MouseButtonRelease else Qt.MouseButton.NoButton
    mods = Qt.KeyboardModifier.ControlModifier if ctrl else Qt.KeyboardModifier.NoModifier
    p = QPointF(pos)
    ev = QMouseEvent(kind, p, QPointF(w.viewer.mapToGlobal(pos)), button, held, mods)
    QApplication.sendEvent(w.viewer, ev)


def _drag(w, qtbot, name, by: tuple[int, int], *, release=True, shot=None):
    """Ctrl-press on ``name``'s middle, move by ``by`` (logical pixels) in steps, and release."""
    start = _centre(w, name)
    _mouse(w, QEvent.Type.MouseButtonPress, start)
    for k in range(1, 9):
        _mouse(w, QEvent.Type.MouseMove, start + QPoint(by[0] * k // 8, by[1] * k // 8))
        qtbot.wait(40)
    qtbot.waitUntil(lambda: w.part_drag.state == "active" and not w.part_drag.busy and w.part_drag.pending is None,
                    timeout=20000)
    if shot is not None:
        w.viewer.core.redraw()
        qtbot.wait(100)
        capture_window(w, w.viewer, shot)
    if release:
        _mouse(w, QEvent.Type.MouseButtonRelease, start + QPoint(*by))
    return start


@pytest.mark.pr_ui
def test_ctrl_drag_moves_a_component_through_its_freedom(qtbot, tmp_path, evidence_dir, kernel):
    from gusset.app.window import MainWindow

    root = tmp_path / "drag"
    shutil.copytree(REPO / "examples" / "assembly_problems", root, ignore=shutil.ignore_patterns(".gusset", "exports"))
    (root / "assembly.py").write_text(HEAD + BODY, encoding="utf-8")
    settings = app_settings()
    settings.setValue("view/annotations", True)
    w = MainWindow()
    qtbot.addWidget(w)
    w.show()
    qtbot.waitExposed(w)
    activate(qtbot, w)  # as a desktop's window: its shortcuts take keys (Windows ran the Esc below through one)
    w.open_project(root)
    qtbot.waitUntil(lambda: bool(w.assembly and w.assembly.get("ok")) and not w._first_load, timeout=90000)
    w.resize(1500, 950)
    out = evidence_dir / "part-drag"
    core = w.viewer.core
    core.set_view("iso")
    core.fit_to(["plate", "block", "arm"])
    core.redraw()
    qtbot.wait(300)
    block0 = _inst(w, "block")
    assert block0["free"] == 3 and block0["pose"]["position"][2] == pytest.approx(-10, abs=1e-6)

    # Q1: the mark (constrained · 3 DOF) after the name in a wide panel, at the start of the second line in a narrow one
    w.resizeDocks([w.tree_dock], [420 + w.tree.thumb_room], Qt.Orientation.Horizontal)
    qtbot.waitUntil(lambda: "3 DOF" in w.tree.instance_text("block").split("<br>")[0], timeout=10000)
    _grab(w.tree_dock, out / "1-tree-wide.png")
    w.resizeDocks([w.tree_dock], [200 + w.tree.thumb_room], Qt.Orientation.Horizontal)  # the narrowest the dock went before
    qtbot.waitUntil(lambda: "3 DOF" in w.tree.instance_text("block").split("<br>")[1], timeout=10000)
    assert "constrained" in w.tree.instance_text("block").split("<br>")[1]
    _grab(w.tree_dock, out / "2-tree-narrow-dof-wrapped.png")
    w.resizeDocks([w.tree_dock], [300 + w.tree.thumb_room], Qt.Orientation.Horizontal)
    qtbot.wait(200)

    # Q2 and Q3: Ctrl-drag the block to the right; it slides but stays on Top (its constraint holds)
    _drag(w, qtbot, "block", (140, 0), shot=out / "3-dragging-block.png")
    assert core.drag_ghost is not None  # where it started; it reached the cursor, so no band is left to draw
    qtbot.waitUntil(lambda: w.part_drag.state == "idle" and "Moved block" in w.statusBar().currentMessage(),
                    timeout=60000)
    text = (root / "assembly.py").read_text()
    assert "at=(-10, 70, 25)" not in text and 'ASSEMBLY.add("block", "stop_block", at=(' in text
    qtbot.waitUntil(lambda: _inst(w, "block")["pose"]["position"] != block0["pose"]["position"], timeout=60000)
    block = _inst(w, "block")
    assert block["pose"]["position"][2] == pytest.approx(-10, abs=1e-3)  # still flat on Top
    assert block["pose"]["rotation"] == pytest.approx(block0["pose"]["rotation"], abs=1e-3)  # slid, not turned
    moved = [a - b for a, b in zip(block["pose"]["position"], block0["pose"]["position"], strict=True)]
    assert (moved[0] ** 2 + moved[1] ** 2) ** 0.5 > 10
    assert next(c for c in w.assembly["annotations"]["constraints"] if c["name"] == "flat")["status"] == "ok"
    assert not core.drag_marks
    w.viewer.core.redraw()
    qtbot.wait(150)
    capture_window(w, w.viewer, out / "4-block-dropped.png")

    # the hinged arm swings about its hinge (1 DOF)
    _drag(w, qtbot, "arm", (0, -240), shot=out / "5-dragging-arm.png")
    assert len(core.drag_marks) == 2  # the ghost and the band: the cursor is past where the hinge lets it reach
    assert "1 DOF" in w.statusBar().currentMessage() or w.part_drag.free == 1
    qtbot.waitUntil(lambda: w.part_drag.state == "idle" and "Moved arm" in w.statusBar().currentMessage(),
                    timeout=60000)
    m = re.search(r'revolute\("hinge".*angle=([-\d.]+)', (root / "assembly.py").read_text())
    assert m and 0 < float(m.group(1)) <= 120
    qtbot.waitUntil(lambda: next(j for j in w.assembly["joints"] if j["name"] == "hinge")["values"]["angle"] > 0,
                    timeout=60000)
    qtbot.wait(150)
    capture_window(w, w.viewer, out / "6-arm-dropped.png")

    # Esc during a drag puts it back and writes nothing
    before = (root / "assembly.py").read_text()
    place = core.items["block"].trsf()
    _drag(w, qtbot, "block", (-120, 40), release=False)
    # the real key, with the viewport focused as a real Ctrl-click leaves it: the window's Esc shortcut there takes the
    # key before the viewport sees it (it did not cancel the drag, and the release wrote it, on Windows)
    w.viewer.setFocus()
    qtbot.waitUntil(w.viewer.hasFocus, timeout=5000)
    qtbot.keyClick(w.viewer, Qt.Key.Key_Escape)
    _mouse(w, QEvent.Type.MouseButtonRelease, _centre(w, "block"))
    qtbot.waitUntil(lambda: w.part_drag.state == "idle", timeout=20000)
    assert (root / "assembly.py").read_text() == before
    assert _same(core.items["block"].trsf(), place)

    # Undo puts the arm back (one step), then the block
    w.controller.run_async(w.controller.service.undo)
    qtbot.waitUntil(lambda: "angle=0" in (root / "assembly.py").read_text(), timeout=60000)
    w.controller.run_async(w.controller.service.undo)
    qtbot.waitUntil(lambda: "at=(-10, 70, 25)" in (root / "assembly.py").read_text(), timeout=60000)

    # a Ctrl-click without a drag still selects (toggles) the component
    qtbot.waitUntil(lambda: not w.controller.busy if hasattr(w.controller, "busy") else True, timeout=60000)
    w.viewer.clear_selection()
    p = _centre(w, "block")
    _mouse(w, QEvent.Type.MouseButtonPress, p)
    _mouse(w, QEvent.Type.MouseButtonRelease, p)
    qtbot.waitUntil(lambda: any(r.get("component") == "block" for r in w.controller.selection), timeout=10000)
    assert w.part_drag.state == "idle"
    w.close()


def _grab(widget, path):
    path.parent.mkdir(parents=True, exist_ok=True)
    widget.grab().save(str(path))


def _same(a, b) -> bool:
    from gusset.assembly import pose

    return pose.to_list(a) == pytest.approx(pose.to_list(b), abs=1e-6)

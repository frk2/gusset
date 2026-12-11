"""Ctrl-drag keeps what holds (the swing arm's report, 2026-12-11: a Ctrl-drag of the swing arm swung an arm its
dimension and a coaxial constraint through reference geometry held, the solve after the release put it back and
intersected every pair again, and a build that landed mid-drag put the dragged parts back). Real mouse events on the
viewport: a hinged arm held parallel to a reference plane dimensioned 40° from Front is not dragged, and the status
bar names what holds it; a block dragged while a build lands stays where the drag has it."""

import shutil

import pytest
from PySide6.QtCore import QEvent, QPoint

from gusset.app.capture import capture_window
from gusset.assembly import pose
from tests.assembly.cases import HEAD
from tests.conftest import REPO
from tests.ui.test_part_drag_ui import _centre, _drag, _inst, _mouse, _same

pytestmark = pytest.mark.gl

BODY = ('ASSEMBLY.add("block", "stop_block", at=(-10, 70, 25), rotate=(0, 0, 30))\n'
        'ASSEMBLY.add("arm")\n'
        'ASSEMBLY.revolute("hinge", frame("plate", "hinge"), face("arm", 10, type="cylinder", radius=3, '
        'center=(-20, 0, 2.5)), angle=0, limits=(0, 120))\n'
        'ASSEMBLY.plane("pl", "front", near=(0, 0), about="z")\n'
        'ASSEMBLY.dimension("tilt", reference("pl"), reference("front"), kind="angle", value=40)\n'
        'ASSEMBLY.constrain("arm_along", "parallel", face("arm", 3, type="plane"), reference("pl"))\n')


@pytest.mark.pr_ui
def test_ctrl_drag_keeps_what_holds(qtbot, tmp_path, evidence_dir, kernel):
    from gusset.app.window import MainWindow

    root = tmp_path / "held"
    shutil.copytree(REPO / "examples" / "assembly_problems", root, ignore=shutil.ignore_patterns(".gusset", "exports"))
    (root / "assembly.py").write_text(HEAD + BODY, encoding="utf-8")
    w = MainWindow()
    qtbot.addWidget(w)
    w.show()
    qtbot.waitExposed(w)
    w.open_project(root)
    qtbot.waitUntil(lambda: bool(w.assembly and w.assembly.get("ok")) and not w._first_load, timeout=90000)
    w.resize(1500, 950)
    out = evidence_dir / "part-drag-held"
    core = w.viewer.core
    core.set_view("iso")
    core.fit_to(["plate", "block", "arm"])
    core.redraw()
    qtbot.wait(300)
    assert _inst(w, "arm")["free"] == 0  # the plane is 40° from Front and the arm parallel to it: fully held

    # the held arm is not dragged: nothing moves, nothing is written, and the status bar says what holds it
    before = (root / "assembly.py").read_text()
    place = core.items["arm"].trsf()
    start = _centre(w, "arm")
    _mouse(w, QEvent.Type.MouseButtonPress, start)
    for k in range(1, 7):
        _mouse(w, QEvent.Type.MouseMove, start + QPoint(0, -30 * k))
        qtbot.wait(40)
    qtbot.waitUntil(lambda: "fully constrained (arm_along)" in w.statusBar().currentMessage(), timeout=20000)
    assert "arm has no freedom to move" in w.statusBar().currentMessage()
    capture_window(w, w.viewer, out / "1-held-arm-not-dragged.png")
    _mouse(w, QEvent.Type.MouseButtonRelease, start + QPoint(0, -180))
    qtbot.waitUntil(lambda: w.part_drag.state == "idle", timeout=20000)
    assert _same(core.items["arm"].trsf(), place)
    assert (root / "assembly.py").read_text() == before

    # a build that lands mid-drag leaves the dragged block where the drag has it
    _drag(w, qtbot, "block", (140, 0), release=False)
    moved = core.items["block"].trsf()
    assert not _same(moved, pose.from_list(_inst(w, "block")["placement"]))  # the drag moved it off the solve's
    seen = w.assembly
    w.controller.regen_async([])
    qtbot.waitUntil(lambda: w.assembly is not seen, timeout=60000)
    qtbot.wait(100)
    assert _same(core.items["block"].trsf(), moved)
    capture_window(w, w.viewer, out / "2-block-kept-through-a-build.png")
    _mouse(w, QEvent.Type.MouseButtonRelease, _centre(w, "block"))
    qtbot.waitUntil(lambda: w.part_drag.state == "idle" and "Moved block" in w.statusBar().currentMessage(),
                    timeout=60000)
    w.close()

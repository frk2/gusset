"""A double-click on a row of the model tree glides the camera to what it is and turns the rest of the model a little
see-through (``MainWindow.focus_row``); the next click in the viewport or the tree, or Esc, puts the parts' own look
back, and the camera stays where it flew."""

import shutil

import pytest
from PySide6.QtCore import QPoint, Qt

from gusset.app.capture import capture_window
from gusset.app.settings import app_settings
from gusset.app.viewer import TREE_FOCUS_FADE
from gusset.app.window import ROW_FOCUS
from tests.conftest import REPO
from tests.ui.helpers import open_window

pytestmark = pytest.mark.gl


def _row_point(tree, row) -> QPoint:
    """A point on a row's name (not its eye), in the tree's viewport."""
    tree.scrollToItem(row)
    rect = tree.visualItemRect(row)
    return QPoint(rect.left() + 40, rect.center().y())


def _double_click(qtbot, tree, row) -> None:
    """A double-click as a mouse makes it: a click (which selects the row), then the second press."""
    at = _row_point(tree, row)
    qtbot.mouseClick(tree.viewport(), Qt.MouseButton.LeftButton, pos=at)
    qtbot.mouseDClick(tree.viewport(), Qt.MouseButton.LeftButton, pos=at)


def _faded(core) -> dict[str, float]:
    return {name: round(float(ais.Transparency()), 3) for name, ais in core.ais.items()}


def _centre(core, names) -> list[float]:
    box = core.focus_box(names)
    lo, hi = box.CornerMin(), box.CornerMax()
    return [(lo.X() + hi.X()) / 2, (lo.Y() + hi.Y()) / 2, (lo.Z() + hi.Z()) / 2]


def _near_middle(w, names) -> bool:
    """The named instances' centre is near the middle of the viewport: the camera flew there."""
    p = w.viewer.point_to_widget("", _centre(w.viewer.core, names))
    return (abs(p.x() - w.viewer.width() / 2) < w.viewer.width() * 0.1
            and abs(p.y() - w.viewer.height() / 2) < w.viewer.height() * 0.1)


@pytest.mark.pr_ui
def test_double_click_a_part_row_flies_to_it(qtbot, tmp_path, evidence_dir, monkeypatch):
    monkeypatch.setenv("GUSSET_REDUCED_MOTION", "0")  # the real glide
    root = tmp_path / "demo_bracket"
    shutil.copytree(REPO / "examples" / "demo_bracket", root, ignore=shutil.ignore_patterns(".gusset", "exports"))
    w = open_window(qtbot, root, count=8)
    qtbot.waitUntil(lambda: bool(w.assembly and w.assembly.get("ok")), timeout=60000)
    core, tree = w.viewer.core, w.tree
    w.viewer.fit()
    qtbot.waitUntil(lambda: not w.viewer.gliding, timeout=5000)
    before = _faded(core)
    assert not _near_middle(w, ["knob_set_screw"])  # the whole model is in view: the set screw is off to a side
    capture_window(w, w.viewer, evidence_dir / "tree_focus_0_before.png")

    # a double-click on the knob's set screw: the camera glides to it, the other parts a little see-through
    _double_click(qtbot, tree, tree.instance_rows["knob_set_screw"])
    assert (w.showing_me or {}).get("key") == ROW_FOCUS + "knob_set_screw"
    assert w.viewer.gliding  # flies, not a jump
    qtbot.waitUntil(lambda: not w.viewer.gliding, timeout=5000)
    assert _near_middle(w, ["knob_set_screw"])
    faded = _faded(core)
    assert faded["knob_set_screw"] == before["knob_set_screw"]
    for name in ("base_plate", "bracket", "knob", "shaft"):
        assert faded[name] == pytest.approx(TREE_FOCUS_FADE), name
    assert [r["component"] for r in w.viewer.selection()] == ["knob_set_screw"]  # the row's selection stays
    assert tree.selectedItems() == [tree.instance_rows["knob_set_screw"]]
    camera = core.camera()
    capture_window(w, w.viewer, evidence_dir / "tree_focus_1_set_screw.png")

    # a click in the viewport: every part's own look again; the camera stays
    qtbot.mouseClick(w.viewer, Qt.MouseButton.LeftButton, pos=QPoint(12, w.viewer.height() - 12))
    assert w.showing_me is None
    assert _faded(core) == before
    assert core.camera().Eye().Distance(camera.Eye()) < 1e-6
    capture_window(w, w.viewer, evidence_dir / "tree_focus_2_cleared.png")

    # a joint's row: its two components stay, the rest see-through
    _double_click(qtbot, tree, tree.joint_rows["bracket_on_plate"])
    assert (w.showing_me or {}).get("key") == ROW_FOCUS + "bracket_on_plate"
    qtbot.waitUntil(lambda: not w.viewer.gliding, timeout=5000)
    faded = _faded(core)
    assert faded["bracket"] == before["bracket"] and faded["base_plate"] == before["base_plate"]
    assert faded["knob"] == pytest.approx(TREE_FOCUS_FADE)

    # a click in the tree, on the very row already selected, ends it too
    qtbot.mouseClick(tree.viewport(), Qt.MouseButton.LeftButton, pos=_row_point(tree, tree.joint_rows["bracket_on_plate"]))
    assert w.showing_me is None or not str(w.showing_me.get("key")).startswith(ROW_FOCUS)
    assert _faded(core).get("knob") != pytest.approx(TREE_FOCUS_FADE)

    # and a part's row in the tree, then Esc in the viewport
    _double_click(qtbot, tree, tree.instance_rows["shaft"])
    assert (w.showing_me or {}).get("key") == ROW_FOCUS + "shaft"
    qtbot.waitUntil(lambda: not w.viewer.gliding, timeout=5000)
    w.viewer.setFocus()
    qtbot.keyClick(w.viewer, Qt.Key.Key_Escape)
    assert w.showing_me is None
    assert _faded(core) == before
    w.close()


@pytest.mark.pr_ui
def test_double_click_a_dimension_row_flies_to_it(qtbot, tmp_path, evidence_dir):
    root = tmp_path / "swingarm"
    shutil.copytree(REPO / "examples" / "swingarm", root, ignore=shutil.ignore_patterns(".gusset", "exports"))
    app_settings().setValue("view/annotations", True)
    app_settings().setValue("view/references", True)
    w = open_window(qtbot, root, count=2)
    qtbot.waitUntil(lambda: bool(w.assembly and w.assembly.get("ok")), timeout=60000)
    core, tree = w.viewer.core, w.tree
    qtbot.waitUntil(lambda: bool(core.annotations.drawn["dimensions"]), timeout=10000)
    before = _faded(core)

    # the 420 mm dimension between two datums of the swing arm: it is in view, the arm as it is, the axle see-through
    key = "dimension:pivot_to_axle"
    _double_click(qtbot, tree, tree.eye_rows()[key])
    assert (w.showing_me or {}).get("key") == ROW_FOCUS + key
    qtbot.waitUntil(lambda: not w.viewer.gliding, timeout=5000)
    faded = _faded(core)
    assert faded["swingarm"] == before["swingarm"]
    assert faded["axle"] == pytest.approx(TREE_FOCUS_FADE)
    box = core.mark_box(key)
    assert box is not None
    lo, hi = box.CornerMin(), box.CornerMax()
    for corner in ((lo.X(), lo.Y(), lo.Z()), (hi.X(), hi.Y(), hi.Z())):  # the whole dimension is on screen
        p = w.viewer.point_to_widget("", corner)
        assert 0 <= p.x() <= w.viewer.width() and 0 <= p.y() <= w.viewer.height(), corner
    capture_window(w, w.viewer, evidence_dir / "tree_focus_3_dimension.png")

    # a datum's row: a point on the arm, framed with some of the arm around it
    _double_click(qtbot, tree, tree.eye_rows()["datum:swingarm/axle"])
    assert (w.showing_me or {}).get("key") == ROW_FOCUS + "datum:swingarm/axle"
    qtbot.waitUntil(lambda: not w.viewer.gliding, timeout=5000)
    assert _faded(core)["axle"] == pytest.approx(TREE_FOCUS_FADE)
    qtbot.mouseClick(w.viewer, Qt.MouseButton.LeftButton, pos=QPoint(12, w.viewer.height() - 12))
    assert w.showing_me is None
    assert _faded(core) == before
    w.close()

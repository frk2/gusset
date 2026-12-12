"""A double-click on a row of the model tree flies in to what it is as a part joining in the guided assembly does
(``MainWindow.focus_row``, app/flyin.py): as close, iso to its face (a joint's, else its largest flat face), and what is
in its way see-through; the next click in the viewport or the tree, or Esc, puts the parts' own look back, and the
camera stays where it flew."""

import math
import shutil

import pytest
from PySide6.QtCore import QPoint, Qt

from gusset.app.capture import capture_window
from gusset.app.flyin import SEE_THROUGH
from gusset.app.settings import app_settings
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


def _iso(core, fly) -> float:
    """The angle (degrees) between the camera's line of sight and the face the fly-in is iso to."""
    d = core.view.Camera().Direction()
    cos = -(d.X() * fly.normal[0] + d.Y() * fly.normal[1] + d.Z() * fly.normal[2])
    return math.degrees(math.acos(max(-1.0, min(1.0, cos))))


ISO = math.degrees(math.acos(1 / math.sqrt(3)))  # 54.7°: a cube's face in an iso view


def _fill(w, names) -> float:
    """How much of the viewport's height or width the named instances' box spans (the larger)."""
    box = w.viewer.core.focus_box(names)
    lo, hi = box.CornerMin(), box.CornerMax()
    pts = [w.viewer.point_to_widget("", (x, y, z)) for x in (lo.X(), hi.X()) for y in (lo.Y(), hi.Y())
           for z in (lo.Z(), hi.Z())]
    xs, ys = [p.x() for p in pts], [p.y() for p in pts]
    return max((max(xs) - min(xs)) / w.viewer.width(), (max(ys) - min(ys)) / w.viewer.height())


def _way(w, core, before) -> list[str]:
    """What the fly-in found in its way: see-through grey; every other body as it was."""
    fly = w.showing_me["fly"]
    faded = _faded(core)
    for name in core.ais:
        if name in fly.in_the_way:
            assert faded[name] == pytest.approx(SEE_THROUGH, abs=0.01), name
        else:
            assert faded[name] == before[name], name
    return list(fly.in_the_way)


def _near_middle(w, names, within: float = 0.1) -> bool:
    """The named instances' centre is near the middle of the viewport (``within`` of its size): the camera flew
    there."""
    p = w.viewer.point_to_widget("", _centre(w.viewer.core, names))
    return (abs(p.x() - w.viewer.width() / 2) < w.viewer.width() * within
            and abs(p.y() - w.viewer.height() / 2) < w.viewer.height() * within)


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

    # a double-click on the knob's set screw: the camera flies in as a joining part's does, iso to the face of the
    # joint that places it, what is in its way see-through
    _double_click(qtbot, tree, tree.instance_rows["knob_set_screw"])
    assert (w.showing_me or {}).get("key") == ROW_FOCUS + "knob_set_screw"
    assert w.viewer.gliding  # flies, not a jump
    qtbot.waitUntil(lambda: not w.viewer.gliding, timeout=5000)
    fly = w.showing_me["fly"]
    assert fly.face == "joint"
    assert _iso(core, fly) == pytest.approx(ISO, abs=1.0)
    assert _near_middle(w, ["knob_set_screw"], 0.3)  # (framed with the knob's bore it sits in, as a join frames)
    assert _fill(w, ["knob_set_screw"]) > 0.25  # zoomed in as close as a join: a small screw fills the view
    way = _way(w, core, before)
    assert "knob" in way and "knob_set_screw" not in way  # it sits in the knob's hub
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

    # a joint's row: iso to the face it joins, its two components never in their own way
    _double_click(qtbot, tree, tree.joint_rows["bracket_on_plate"])
    assert (w.showing_me or {}).get("key") == ROW_FOCUS + "bracket_on_plate"
    qtbot.waitUntil(lambda: not w.viewer.gliding, timeout=5000)
    fly = w.showing_me["fly"]
    assert fly.face == "joint"
    assert _iso(core, fly) == pytest.approx(ISO, abs=1.0)
    way = _way(w, core, before)
    assert "bracket" not in way and "base_plate" not in way
    capture_window(w, w.viewer, evidence_dir / "tree_focus_1b_joint.png")

    # a click in the tree, on the very row already selected, ends it too
    qtbot.mouseClick(tree.viewport(), Qt.MouseButton.LeftButton, pos=_row_point(tree, tree.joint_rows["bracket_on_plate"]))
    assert w.showing_me is None or not str(w.showing_me.get("key")).startswith(ROW_FOCUS)
    assert _faded(core) == before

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

    # the 420 mm dimension between two datums of the swing arm: it is in view, iso to the arm's largest flat face
    # (the swing arm is grounded: no joint places it), the arm as it is
    key = "dimension:pivot_to_axle"
    _double_click(qtbot, tree, tree.eye_rows()[key])
    assert (w.showing_me or {}).get("key") == ROW_FOCUS + key
    qtbot.waitUntil(lambda: not w.viewer.gliding, timeout=5000)
    fly = w.showing_me["fly"]
    assert fly.face == "largest flat face"
    assert _iso(core, fly) == pytest.approx(ISO, abs=1.0)
    assert "swingarm" not in _way(w, core, before)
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
    _way(w, core, before)

    # the axle's row: a revolute joint places it in the arm's axle bore: iso to that joint's face, close in
    _double_click(qtbot, tree, tree.instance_rows["axle"])
    qtbot.waitUntil(lambda: not w.viewer.gliding, timeout=5000)
    fly = w.showing_me["fly"]
    assert fly.face == "joint"
    assert _iso(core, fly) == pytest.approx(ISO, abs=1.0)
    _way(w, core, before)
    drawn = core.annotations.drawn
    assert drawn["constraints"] == ["axle_on_axis"]  # a relation across the two parts
    assert drawn["datums"] == ["swingarm/axle"]  # its other end
    assert not drawn["dimensions"] and not drawn["primary"]
    assert not w.hidden
    capture_window(w, w.viewer, evidence_dir / "tree_focus_4_axle.png")
    qtbot.mouseClick(w.viewer, Qt.MouseButton.LeftButton, pos=QPoint(12, w.viewer.height() - 12))
    assert w.showing_me is None
    assert _faded(core) == before
    assert core.annotations.drawn["dimensions"] == ["pivot_to_axle"]
    assert "top" in core.annotations.drawn["primary"]
    w.close()


@pytest.mark.pr_ui
def test_part_focus_and_isolate_keep_only_direct_relations(qtbot, tmp_path):
    root = tmp_path / "swingarm"
    shutil.copytree(REPO / "examples" / "swingarm", root, ignore=shutil.ignore_patterns(".gusset", "exports"))
    with (root / "assembly.py").open("a") as f:
        f.write('ASSEMBLY.dimension("gap", datum("swingarm", "pivot"), frame("axle", "axis"))\n'
                'ASSEMBLY.line("line_1", "top", near=((-150, -60), (-150, 60)))\n'
                'ASSEMBLY.constrain("parallel_1", "parallel", reference("line_1"), frame("axle", "axis"))\n'
                'ASSEMBLY.plane("plane_1", "front", near=60)\n')
    app_settings().setValue("view/annotations", True)
    app_settings().setValue("view/references", True)
    w = open_window(qtbot, root, count=2)
    ann = w.viewer.core.annotations
    w.hide(["reference:front", "constraint:axle_on_axis"])

    def check(filtered):
        assert set(ann.drawn["references"]) == ({"line_1"} if filtered else {"line_1", "plane_1"})
        assert set(ann.drawn["dimensions"]) == ({"gap"} if filtered else {"gap", "pivot_to_axle"})
        assert set(ann.drawn["constraints"]) == ({"parallel_1"} if filtered else {"parallel_1", "axle_parallel"})
        assert "front" not in ann.drawn["primary"]
        assert ("top" in ann.drawn["primary"]) is not filtered

    check(False)
    _double_click(qtbot, w.tree, w.tree.instance_rows["axle"])
    check(True)
    w.viewer.setFocus()
    qtbot.keyClick(w.viewer, Qt.Key.Key_Escape)
    check(False)
    w.isolate("axle")
    check(True)
    _double_click(qtbot, w.tree, w.tree.instance_rows["axle"])
    qtbot.mouseClick(w.viewer, Qt.MouseButton.LeftButton, pos=QPoint(12, w.viewer.height() - 12))
    check(True)  # the click clears the fly-in, isolation still applies
    w.unisolate()
    check(False)
    w.close()

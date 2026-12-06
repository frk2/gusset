"""The Dimension tool in the window: hover snaps to vertices, midpoints, centres and axes; two picks show the Dimension
bar with the live value and the constraints that hold; Add writes the dimension (variable or driving) or the
constraint straight into assembly.py as one undoable step; the model tree's menu makes a dimension driving or variable,
renames or removes it, and Edit value is a shortcut to the agent."""

import shutil

import pytest
from PySide6.QtCore import QSettings, Qt
from PySide6.QtWidgets import QApplication, QMenu

from gusset.app.capture import capture_window
from tests.conftest import REPO
from tests.ui.helpers import open_window

pytestmark = pytest.mark.gl


def _hover(w, name, xyz):
    pt = w.viewer.point_to_widget(name, xyz)
    w.viewer.hover_at(pt.x(), pt.y())
    return w.viewer.core.snapper.hover


def _pick(w, name, xyz):
    pt = w.viewer.point_to_widget(name, xyz)
    w.viewer.click_at(pt.x(), pt.y())
    return list(w.viewer.core.snapper.picks)


def _assembly_text(root):
    return (root / "assembly.py").read_text(encoding="utf-8")


def _dims(w):
    return {d["name"]: d for d in (w.assembly or {}).get("annotations", {}).get("dimensions", [])}


@pytest.mark.pr_ui
def test_dimension_tool(qtbot, tmp_path, evidence_dir):
    root = tmp_path / "swingarm"
    shutil.copytree(REPO / "examples" / "swingarm", root, ignore=shutil.ignore_patterns(".gusset", "exports"))
    QSettings("Gusset", "Gusset").setValue("view/annotations", True)
    w = open_window(qtbot, root, count=2)
    qtbot.waitUntil(lambda: bool(w.assembly and w.assembly.get("ok")), timeout=60000)
    core = w.viewer.core
    w.resize(1500, 950)
    core.fit_to(["axle"])
    qtbot.wait(200)

    # the tool on: faces and edges pickable, the cursor snaps
    w.dimension_button.click()
    assert w.dimension_button.isChecked() and core.dimension_mode

    # an axle end: its circle's centre (a point), then the other end's
    hover = _hover(w, "axle", (0, 0, 0))
    assert hover and hover["marker"] == "center", hover
    assert "hover:center" in core.snapper.layer.drawn
    capture_window(w, w.viewer, evidence_dir / "dimension-hover-centre.png")
    picks = _pick(w, "axle", (0, 0, 0))
    assert len(picks) == 1 and picks[0]["point"] == "center"
    assert w.dimension_bar.isVisible() and "pick a second" in w.dimension_bar.label.text()
    picks = _pick(w, "axle", (0, 0, 400))
    assert len(picks) == 2 and picks[1]["point"] == "center"
    assert "Distance" in w.dimension_bar.label.text() and "400 mm" in w.dimension_bar.label.text()
    assert "preview" in core.snapper.layer.drawn
    assert w.dimension_bar.name.text() == "distance_1"
    capture_window(w, w.viewer, evidence_dir / "dimension-two-picks.png")

    # Add as a variable: written at once (no agent), measured, drawn in brackets
    w.dimension_bar.variable.click()
    assert not w.dimension_bar.value.isEnabled()
    w.dimension_bar.add.click()
    qtbot.waitUntil(lambda: "distance_1" in _dims(w), timeout=60000)
    assert _dims(w)["distance_1"]["status"] == "reference"
    text = _assembly_text(root)
    assert 'ASSEMBLY.dimension("distance_1", point(edge("axle", ' in text and "value=" not in text.split("distance_1")[1]
    assert "variable" in w.tree.dimension_text("dimension:distance_1")
    qtbot.waitUntil(lambda: not w.dimension_bar.isVisible() and not core.snapper.picks, timeout=10000)  # Add's done
    qtbot.waitUntil(lambda: "distance_1" in core.annotations.drawn["dimensions"], timeout=10000)

    # the tree's menu: make it driving (holds what it measures), rename it
    menu = w.annotation_menu("dimension:distance_1", None)
    action = next(a for a in menu.actions() if a.text().startswith("Make driving"))
    assert "400" in action.text()
    action.trigger()
    qtbot.waitUntil(lambda: _dims(w).get("distance_1", {}).get("status") == "ok", timeout=60000)
    assert _dims(w)["distance_1"]["target"] == pytest.approx(400)
    w.rename_annotation("distance_1", "axle_length")
    qtbot.waitUntil(lambda: "axle_length" in _dims(w), timeout=60000)
    assert "distance_1" not in _assembly_text(root)

    # a right-click on its tag in the viewport opens the same menu
    qtbot.waitUntil(lambda: w.viewer.tag_to_widget("dimension:axle_length") is not None, timeout=10000)
    asked = []
    w.viewer.annotationMenuRequested.connect(lambda key, pos: asked.append(key))
    qtbot.mouseClick(w.viewer, Qt.MouseButton.RightButton, pos=w.viewer.tag_to_widget("dimension:axle_length"))
    assert asked == ["dimension:axle_length"]
    qtbot.waitUntil(lambda: isinstance(QApplication.activePopupWidget(), QMenu), timeout=5000)
    popup = QApplication.activePopupWidget()
    assert popup.objectName() == "annotationMenu" and popup.actions()[0].text().startswith("Edit value")
    capture_window(w, w.viewer, evidence_dir / "dimension-tag-menu.png")
    popup.grab().save(str(evidence_dir / "dimension-tag-menu-popup.png"))
    popup.close()
    asked.clear()
    qtbot.mouseClick(w.viewer, Qt.MouseButton.RightButton, pos=w.viewer.point_to_widget("axle", (0, 0, 200)))
    assert not asked  # not on a tag: no menu

    # Edit value of a driving dimension is a shortcut: the agent changes the model so it holds
    sent = []
    w.send_shortcut = lambda title, tool, args, kind, refs=None, task_id=None: sent.append((title, tool, args)) or True
    assert w.edit_dimension_value("axle_length", 410.0)
    assert sent == [("Set axle_length to 410 mm: change the model so it holds", "set_dimension",
                     {"name": "axle_length", "value": 410.0})]
    menu = w.annotation_menu("dimension:axle_length", None)
    assert [a.text() for a in menu.actions()] == ["Edit value…", "Make variable (display only)", "Rename…", "Remove"]

    # one round face: its axis on hover, its diameter in the bar (driving by default)
    hover = _hover(w, "axle", (0, -6, 150))
    assert hover and hover["marker"] == "axis" and hover["topology"] == "face", hover
    assert "hover:axis" in core.snapper.layer.drawn
    capture_window(w, w.viewer, evidence_dir / "dimension-hover-axis.png")
    _pick(w, "axle", (0, -6, 150))
    assert "Diameter" in w.dimension_bar.label.text() and "⌀12 mm" in w.dimension_bar.label.text()
    assert w.dimension_bar.driving.isChecked() and w.dimension_bar.value.text() == "12"
    w.dimension_bar.add.click()
    qtbot.waitUntil(lambda: "diameter_1" in _dims(w), timeout=60000)
    assert _dims(w)["diameter_1"]["status"] == "ok" and "value=12" in _assembly_text(root)

    # a datum from the tree and the axle's axis: the constraints that hold are offered
    w.tree.setCurrentItem(next(w.tree.dims_root.child(i) for i in range(w.tree.dims_root.childCount())
                               if w.tree.dims_root.child(i).data(0, 0x0100) == "datum:swingarm/pivot"))
    assert core.snapper.picks and core.snapper.picks[0]["topology"] == "datum"
    _pick(w, "axle", (0, -6, 150))
    assert set(w.dimension_bar.chip_buttons) == {"parallel"}, w.dimension_bar.chip_buttons
    assert "Distance" in w.dimension_bar.label.text() and "420 mm" in w.dimension_bar.label.text()
    capture_window(w, w.viewer, evidence_dir / "dimension-datum-and-axis.png")
    w.dimension_bar.chip_buttons["parallel"].click()
    qtbot.waitUntil(lambda: any(c["name"] == "parallel_1" for c in w.assembly["annotations"]["constraints"]),
                    timeout=60000)
    assert 'ASSEMBLY.constrain("parallel_1", "parallel", datum("swingarm", "pivot"), face("axle", ' in \
        _assembly_text(root)

    # a vertex and a midpoint snap on a straight edge
    hover = _hover(w, "axle", (6, 0, 400))
    assert hover and hover["marker"] == "vertex", hover
    hover = _hover(w, "axle", (6, 0, 201))
    assert hover and hover["marker"] == "mid" and hover["point"] == "mid", hover

    # each addition is one undoable step
    w.undo()
    qtbot.waitUntil(lambda: not any(c["name"] == "parallel_1" for c in w.assembly["annotations"]["constraints"]),
                    timeout=60000)

    # Esc clears the picks; the tool off restores the selection filters
    _pick(w, "axle", (0, 0, 0))
    qtbot.keyClick(w.viewer, Qt.Key.Key_Escape)  # the viewer's key handler, or the viewport's Esc shortcut when active
    assert not core.snapper.picks and not w.dimension_bar.isVisible()
    _pick(w, "axle", (0, 0, 0))
    w._escape()  # the viewport's Esc shortcut (it takes the key when the window is active, as on a desktop)
    assert not core.snapper.picks and not w.dimension_bar.isVisible() and core.dimension_mode
    w.dimension_button.click()
    assert not core.dimension_mode
    capture_window(w, w.viewer, evidence_dir / "dimension-added.png")
    w.close()

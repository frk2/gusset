"""Point, Axis and Plane in the window: each starts by picking a primary plane (drawn at the origin, small and dimmed),
the Reference bar takes the values while the viewport previews the result, and Add writes it into assembly.py as one
undoable step. The Dimension tool measures to the new references; a reference's menu renames and removes it; the view
bar's Reference toggle hides all reference geometry."""

import shutil

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QToolBar

from gusset.app.capture import capture_window
from gusset.app.settings import app_settings
from tests.conftest import REPO
from tests.ui.helpers import open_window

pytestmark = pytest.mark.gl


def _world_click(w, xyz):
    pt = w.viewer.point_to_widget("", xyz)
    w.viewer.hover_at(pt.x(), pt.y())
    w.viewer.click_at(pt.x(), pt.y())


def _refs(w):
    return {r["name"]: r for r in (w.assembly or {}).get("annotations", {}).get("references", [])}


def _text(root):
    return (root / "assembly.py").read_text(encoding="utf-8")


def _set(qtbot, edit, text):
    edit.selectAll()
    qtbot.keyClicks(edit, text)


@pytest.mark.pr_ui
def test_reference_tools(qtbot, tmp_path, evidence_dir):
    root = tmp_path / "swingarm"
    shutil.copytree(REPO / "examples" / "swingarm", root, ignore=shutil.ignore_patterns(".gusset", "exports"))
    settings = app_settings()
    settings.setValue("view/annotations", True)
    settings.setValue("view/references", True)
    w = open_window(qtbot, root, count=2)
    qtbot.waitUntil(lambda: bool(w.assembly and w.assembly.get("ok")), timeout=60000)
    w.resize(1500, 950)
    core = w.viewer.core
    core.fit()
    qtbot.wait(200)
    ann, tool = core.annotations, core.reftool

    # the primary planes are drawn at the origin, small beside the model
    assert sorted(ann.drawn["primary"]) == ["front", "right", "top"]
    h = ann.primary_half
    assert 10 <= h < ann._scene_size() / 4
    # Point, Axis and Plane on the main toolbar, after Undo and Redo
    toolbar = w.findChild(QToolBar, "mainToolbar")
    order = [a.objectName() or a.text() for a in toolbar.actions()]
    assert order.index("reference_point") < order.index("reference_axis") < order.index("reference_plane")
    assert order.index("Redo") < order.index("reference_point") < order.index("markup")
    assert all(toolbar.widgetForAction(a).isVisible() for a in w.reference_actions.values())

    # Plane: the bar says to pick a primary plane; hover lights it, a click picks it
    w.reference_actions["plane"].trigger()
    assert tool.kind == "plane" and w.reference_bar.isVisible()
    assert "pick a primary plane" in w.reference_bar.label.text()
    pt = w.viewer.point_to_widget("", (0.6 * h, 0, 0.6 * h))
    w.viewer.hover_at(pt.x(), pt.y())
    assert tool.hover == "front" and "hover:front" in tool.drawn
    capture_window(w, w.viewer, evidence_dir / "reference-plane-hover.png")
    w.viewer.click_at(pt.x(), pt.y())
    assert tool.spec["on"] == "front" and "pick:front" in tool.drawn and "preview:plane" in tool.drawn
    assert "Plane on Front" in w.reference_bar.label.text()
    assert w.reference_bar.name.text() == "plane_1" and w.reference_bar.tilt.isVisible()
    _set(qtbot, w.reference_bar.offset, "45")
    assert tool.spec["offset"] == 45.0
    capture_window(w, w.viewer, evidence_dir / "reference-plane-preview.png")
    w.reference_bar.add.click()
    qtbot.waitUntil(lambda: "plane_1" in _refs(w), timeout=60000)
    assert 'ASSEMBLY.plane("plane_1", "front", offset=45)' in _text(root)
    assert _refs(w)["plane_1"]["origin"] == [0, -45, 0]
    qtbot.waitUntil(lambda: "plane_1" in ann.drawn["references"], timeout=10000)
    assert "REFERENCE" in w.tree.dimension_text("reference:plane_1")
    # the tool stays on for the next one; Add's callback clears the pick on the main thread, and the reload that
    # shows plane_1 can come before it
    qtbot.waitUntil(lambda: tool.spec is None and "pick a primary plane" in w.reference_bar.label.text(),
                    timeout=10000)
    assert tool.kind == "plane"

    # Axis: Plane turns off; the click's position on Top is where it passes, along the normal
    w.reference_actions["axis"].trigger()
    assert tool.kind == "axis" and not w.reference_actions["plane"].isChecked()
    _world_click(w, (0.3 * h, 0.8 * h, 0))  # where nothing nearer (Front) covers Top in the iso view
    assert tool.spec["on"] == "top"
    at = tool.spec["at"]
    # the click lands on a whole pixel (one is up to 1.5 mm on Top in this iso view) and rounds to whole millimetres
    assert abs(at[0] - 0.3 * h) <= 2.5 and abs(at[1] - 0.8 * h) <= 2.5 and w.reference_bar.u.text() == f"{at[0]:g}"
    assert w.reference_bar.direction["normal"].isChecked() and w.reference_bar.direction["y"].isVisible()
    assert not w.reference_bar.direction["z"].isVisible()
    _set(qtbot, w.reference_bar.u, "20")
    _set(qtbot, w.reference_bar.v, "0")
    capture_window(w, w.viewer, evidence_dir / "reference-axis-preview.png")
    qtbot.keyClick(w.reference_bar.name, Qt.Key.Key_Return)
    qtbot.waitUntil(lambda: "axis_1" in _refs(w), timeout=60000)
    assert 'ASSEMBLY.axis("axis_1", "top", at=(20, 0))' in _text(root)

    # Esc while typing in the bar ends the tool too. The tool stays on after the Add (a second Axis press would turn
    # it off): wait for Add's callback to clear the pick, then pick on Top again
    qtbot.waitUntil(lambda: tool.spec is None and "pick a primary plane" in w.reference_bar.label.text(),
                    timeout=10000)
    assert tool.kind == "axis" and w.reference_actions["axis"].isChecked()
    _world_click(w, (0.3 * h, 0.8 * h, 0))
    assert tool.spec["on"] == "top" and w.reference_bar.offset.isVisible()
    qtbot.keyClick(w.reference_bar.offset, Qt.Key.Key_Escape)
    assert tool.kind is None and not w.reference_bar.isVisible() and not w.reference_actions["axis"].isChecked()

    # Point on Right, off it by 10
    w.reference_actions["point"].trigger()
    _world_click(w, (0, 0.8 * h, 0.4 * h))
    assert tool.spec["on"] == "right" and not w.reference_bar.tilt.isVisible()
    _set(qtbot, w.reference_bar.offset, "10")
    w.reference_bar.add.click()
    qtbot.waitUntil(lambda: "point_1" in _refs(w), timeout=60000)
    assert _refs(w)["point_1"]["origin"][0] == 10.0
    capture_window(w, w.viewer, evidence_dir / "reference-all-three.png")

    # Esc ends the tool
    w.viewer.setFocus()
    qtbot.keyClick(w.viewer, Qt.Key.Key_Escape)
    assert tool.kind is None and not w.reference_bar.isVisible() and not any(
        a.isChecked() for a in w.reference_actions.values())

    # the Dimension tool measures to them: a primary plane and a reference picked from the tree
    w.dimension_button.click()
    assert tool.kind is None
    w._on_annotation_activated("reference:plane_1")
    w._on_annotation_activated("reference:axis_1")
    assert "Distance" in w.dimension_bar.label.text() and "45 mm" in w.dimension_bar.label.text()
    w.dimension_bar.variable.click()
    w.dimension_bar.add.click()
    qtbot.waitUntil(lambda: "distance_1" in {d["name"] for d in w.assembly["annotations"]["dimensions"]},
                    timeout=60000)
    assert 'ASSEMBLY.dimension("distance_1", reference("plane_1"), reference("axis_1"))' in _text(root)
    w.dimension_button.click()

    # a reference's tag opens its menu: Rename (its dimension follows) and Remove
    menu = w.annotation_menu("reference:point_1", None)
    assert [a.text() for a in menu.actions()] == ["Rename…", "Delete"]
    w.rename_annotation("plane_1", "front_offset")
    qtbot.waitUntil(lambda: "front_offset" in _refs(w), timeout=60000)
    assert 'reference("front_offset")' in _text(root)

    # its tree row (or tag) selects it, drawn in the pick colour; Delete deletes it, one undoable step
    w._on_annotation_activated("reference:point_1")
    assert w.viewer.selected_annotation == "reference:point_1" and ann.selected == "reference:point_1"
    w.viewer.setFocus()
    qtbot.keyClick(w.viewer, Qt.Key.Key_Delete)
    qtbot.waitUntil(lambda: "point_1" not in _refs(w), timeout=60000)
    assert "point_1" not in _text(root)
    w.act_undo.trigger()
    qtbot.waitUntil(lambda: "point_1" in _refs(w), timeout=60000)

    # Reference hides all reference geometry and is remembered
    w.references_button.click()
    assert not ann.drawn["references"] and not ann.drawn["primary"] and not ann.drawn["datums"]
    assert settings.value("view/references", type=bool) is False
    capture_window(w, w.viewer, evidence_dir / "reference-hidden.png")
    w.references_button.click()
    assert ann.drawn["references"] and ann.drawn["primary"]
    # turning a tool on shows them again
    w.references_button.click()
    w.reference_actions["plane"].trigger()
    assert w.references_button.isChecked() and ann.drawn["primary"]
    w.set_reference_tool(None)
    settings.setValue("view/references", True)
    w.close()

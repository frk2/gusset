"""A new, empty project (no part, no assembly.py): the viewport shows the primary planes and the origin, and Point,
Axis, Plane, Line and Dimension work at once. The first reference creates assembly.py; a dimension measures to the
origin (``ref:origin``) and places a point."""

import pytest

from gusset.app.capture import capture_window
from gusset.app.settings import app_settings
from tests.ui.test_reference_tool_ui import _added, _dimension, _dims, _lock, _refs, _text, _world_click, _zoom

pytestmark = pytest.mark.gl


def _empty_project(root):
    """What File ▸ New project… writes."""
    root.mkdir()
    (root / "gusset.toml").write_text('[project]\nname = "empty"\nunits = "mm"\n', encoding="utf-8")
    (root / "parts").mkdir()
    (root / "components").mkdir()
    return root


@pytest.mark.pr_ui
def test_references_in_an_empty_project(qtbot, tmp_path, evidence_dir):
    from gusset.app.window import MainWindow

    root = _empty_project(tmp_path / "empty")
    settings = app_settings()
    settings.setValue("view/annotations", True)
    settings.setValue("view/references", True)
    w = MainWindow()
    qtbot.addWidget(w)
    w.show()
    qtbot.waitExposed(w)
    w.open_project(root)
    qtbot.waitUntil(lambda: w.controller.service is not None and w.viewer.core is not None, timeout=60000)
    core = w.viewer.core
    ann, tool = core.annotations, core.reftool
    qtbot.waitUntil(lambda: "origin" in ann.drawn["primary"] and not w._first_load, timeout=60000)
    w.resize(1500, 950)
    core.fit()
    qtbot.wait(300)
    assert not (root / "assembly.py").exists()

    # the primary planes and the origin, at a size to work at although there is no part
    assert sorted(ann.drawn["primary"]) == ["front", "origin", "right", "top"]
    h = ann.primary_half
    assert h == pytest.approx(25)
    capture_window(w, w.viewer, evidence_dir / "empty-1-origin.png")

    # Point on Top: the tool starts (no "add a part first"); Add creates assembly.py
    w.reference_actions["point"].trigger()
    assert tool.kind == "point" and w.reference_bar.isVisible(), w.statusBar().currentMessage()
    _lock(w, (0.6 * h, 0.8 * h, 0), "top")
    _world_click(w, (0.6 * h, 0.8 * h, 0))
    qtbot.waitUntil(lambda: "point_1" in _refs(w), timeout=60000)
    assert (root / "assembly.py").is_file() and 'ASSEMBLY.point("point_1", "top"' in _text(root)
    assert w.assembly["ok"] and not w.assembly["instances"]

    # Axis on Top (still locked: the sketch tools share it), square to it
    w.reference_actions["axis"].trigger()
    assert tool.plane == "top"
    _world_click(w, (0.2 * h, 0.85 * h, 0))
    qtbot.waitUntil(lambda: "axis_1" in _refs(w), timeout=60000)

    # Plane parallel to Right: Top is left, the view turns back
    w.reference_actions["plane"].trigger()
    assert tool.plane is None
    _world_click(w, (0, 0.6 * h, 0.6 * h))
    assert tool.spec["on"] == "right"
    w.reference_bar.add.click()
    qtbot.waitUntil(lambda: "plane_1" in _refs(w), timeout=60000)
    _added(qtbot, w, tool)

    # Line on Front: a click at each end, a double-click on the last ends it
    w.reference_actions["line"].trigger()
    _lock(w, (0.9 * h, 0, 0.3 * h), "front")  # beyond plane_1 (x = 20), which would pick first
    _world_click(w, (0.2 * h, 0, 0.3 * h))
    assert tool.spec["on"] == "front" and len(tool.spec["points"]) == 1
    end = w.viewer.point_to_widget("", (0.8 * h, 0, 0.7 * h))
    w.viewer.hover_at(end.x(), end.y())
    w.viewer.double_click_at(end.x(), end.y())
    qtbot.waitUntil(lambda: "line_1" in _refs(w), timeout=60000)
    w.set_reference_tool(None)
    refs = _refs(w)
    assert {n: r["free"] for n, r in refs.items()} == {"point_1": 2, "axis_1": 2, "plane_1": 1, "line_1": 4}
    qtbot.waitUntil(lambda: len(ann.drawn["references"]) == 4, timeout=10000)
    every = ("point_1", "axis_1", "plane_1", "line_1")
    _zoom(w, qtbot, every)
    capture_window(w, w.viewer, evidence_dir / "empty-2-references.png")

    # Dimension: the origin is a pick; driving dimensions from it place the point, and from the point the axis
    w.dimension_button.click()
    assert core.dimension_mode, w.statusBar().currentMessage()
    d = _dimension(qtbot, w, ["reference:point_1", "reference:origin"], 60, "point_from_origin")
    assert d["status"] == "ok" and d["value"] == pytest.approx(60) and d["drives"] == ["point_1"]
    assert 'reference("origin")' in _text(root)
    d = _dimension(qtbot, w, ["reference:axis_1", "reference:point_1"], 45, "axis_from_point")
    assert d["status"] == "ok" and d["value"] == pytest.approx(45)
    d = _dimension(qtbot, w, ["reference:line_1"], 50, "line_len")
    assert d["status"] == "ok" and _refs(w)["line_1"]["length"] == pytest.approx(50)
    p = _refs(w)["point_1"]["origin"]
    assert (p[0] ** 2 + p[1] ** 2) ** 0.5 == pytest.approx(60) and p[2] == pytest.approx(0)
    w.dimension_button.click()
    qtbot.waitUntil(lambda: len(ann.drawn["dimensions"]) == 3, timeout=10000)
    _zoom(w, qtbot, every, margin=15.0)
    capture_window(w, w.viewer, evidence_dir / "empty-3-dimensions.png")

    # one undo takes the last dimension away; the project is still part-free
    w.act_undo.trigger()
    qtbot.waitUntil(lambda: "line_len" not in _dims(w), timeout=60000)
    assert not w.assembly["instances"] and not w.items
    w.close()

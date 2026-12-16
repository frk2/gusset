"""Point, Axis, Plane and Line in the window: each starts by picking a primary plane (drawn at the origin, small and
dimmed); the new reference starts where it was clicked and floats, held only by its plane, and Add writes it into
assembly.py as one undoable step. Driving dimensions from the Dimension tool then place it (the kernel solves them),
a value edited on one moves it directly, one too many is refused, and it follows the model when a part changes. A
reference's menu renames and removes it; the view bar's Reference toggle hides all reference geometry."""

import math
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


def _lock(w, xyz, on):
    """The first click with a tool picks the primary plane at ``xyz`` and locks it."""
    _world_click(w, xyz)
    assert w.viewer.core.reftool.plane == on, w.reference_bar.label.text()


def _looks_along(w):
    """The view's direction (from the eye into the scene), rounded."""
    d = w.viewer.core.view.Camera().Direction()
    return [round(d.X(), 6) + 0.0, round(d.Y(), 6) + 0.0, round(d.Z(), 6) + 0.0]


ISO = [pytest.approx(-1 / 3 ** 0.5, abs=1e-5), pytest.approx(1 / 3 ** 0.5, abs=1e-5),
       pytest.approx(-1 / 3 ** 0.5, abs=1e-5)]  # the iso view's direction, the Axis tool's view of its plane


def _refs(w):
    return {r["name"]: r for r in (w.assembly or {}).get("annotations", {}).get("references", [])}


def _dims(w):
    return {d["name"]: d for d in (w.assembly or {}).get("annotations", {}).get("dimensions", [])}


def _zoom(w, qtbot, names, margin=25.0):
    """Frame the named references (their origins and a line's ends) for a picture: the camera's centre on them and
    its height across them."""
    from OCP.gp import gp_Pnt, gp_Vec

    pts = [p for name, r in _refs(w).items() if name in names for p in [r["origin"], *(r.get("ends") or [])]]
    lo = [min(p[i] for p in pts) - margin for i in range(3)]
    hi = [max(p[i] for p in pts) + margin for i in range(3)]
    core = w.viewer.core
    cam = core.view.Camera()
    centre = gp_Pnt(*[(a + b) / 2 for a, b in zip(lo, hi, strict=True)])
    shift = gp_Vec(cam.Center(), centre)
    cam.SetEyeAndCenter(cam.Eye().Translated(shift), cam.Center().Translated(shift))
    cam.SetScale(max(hi[i] - lo[i] for i in range(3)) * 2.2)
    core.view.ZFitAll()
    core.redraw()
    qtbot.wait(200)


def _text(root):
    return (root / "assembly.py").read_text(encoding="utf-8")


def _set(qtbot, edit, text):
    edit.selectAll()
    qtbot.keyClicks(edit, text)


def _added(qtbot, w, tool):
    """Add's callback clears the pick on the main thread; the reload that shows the new one can come before it."""
    qtbot.waitUntil(lambda: tool.spec is None and "pick a plane, Top, Front or Right" in w.reference_bar.label.text(),
                    timeout=10000)


def _type_draft(qtbot, w, value, name):
    """The Dimension tool's draft after the picks: name it (its right-click menu's Name…), type ``value`` on its tag
    and press Enter."""
    draft = w.viewer.core.snapper.draft
    assert draft is not None and draft.driving, w.viewer.core.hint
    assert w._name_draft(name)
    w.viewer.setFocus()
    for ch in f"{value:g}":
        qtbot.keyClick(w.viewer, ch)
    assert draft.edit.text == f"{value:g}"
    qtbot.keyClick(w.viewer, Qt.Key.Key_Return)


def _dimension(qtbot, w, picks, value, name):
    """The Dimension tool: pick ``picks`` (tree keys, or a target), type ``value`` as the driving value, Enter."""
    from gusset.app.reference_tool import reference_target, shown_references

    core = w.viewer.core
    for p in picks:
        if isinstance(p, tuple):  # a line's end: (line, "start")
            fr = dict(shown_references(core))[p[0]]
            target = reference_target(p[0], fr, p[1])
            core.snapper.pick(target)
            w._on_dimension_pick(target)
        else:
            w._on_annotation_activated(p)
    _type_draft(qtbot, w, value, name)
    qtbot.waitUntil(lambda: name in _dims(w) and _dims(w)[name].get("value") is not None, timeout=60000)
    w.clear_dimension_picks()
    return _dims(w)[name]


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

    # the primary planes are drawn at the origin, small beside the model, and the origin where they meet
    assert sorted(ann.drawn["primary"]) == ["front", "origin", "right", "top"]
    h = ann.primary_half
    assert 10 <= h < ann._scene_size() / 4
    # Point, Axis, Plane and Line on the main toolbar, after Undo and Redo
    toolbar = w.findChild(QToolBar, "mainToolbar")
    order = [a.objectName() or a.text() for a in toolbar.actions()]
    assert (order.index("Redo") < order.index("reference_point") < order.index("reference_axis")
            < order.index("reference_plane") < order.index("reference_line") < order.index("markup"))
    assert all(toolbar.widgetForAction(a).isVisible() for a in w.reference_actions.values())

    # Plane: the bar says to pick a primary plane; hover lights it, a click picks it. No offset to type: it starts a
    # round distance off, parallel, and floats along its normal
    w.reference_actions["plane"].trigger()
    assert tool.kind == "plane" and w.reference_bar.isVisible()
    assert "pick a plane, Top, Front or Right" in w.reference_bar.label.text()
    pt = w.viewer.point_to_widget("", (0, 0.6 * h, 0.6 * h))
    w.viewer.hover_at(pt.x(), pt.y())
    assert tool.hover == "right" and "hover:right" in tool.drawn
    iso = _looks_along(w)
    w.viewer.click_at(pt.x(), pt.y())
    assert tool.spec["on"] == "right" and "pick:right" in tool.drawn and "preview:plane" in tool.drawn
    # Right is locked: Top and Front hide (their traces on it stay); the view stays 3D for Plane
    assert sorted(ann.drawn["primary"]) == ["origin", "right", "trace:front", "trace:top"]
    assert _looks_along(w) == iso
    bar = w.reference_bar
    assert bar.plane_chip.isVisible() and bar.plane_chip.text().startswith("Right (YZ)")
    assert "Plane on Right" in bar.label.text() and "parallel to Right" in bar.label.text()
    assert bar.direction["normal"].isChecked() and bar.direction["normal"].text() == "Parallel to Right"
    assert "1 DOF free" in bar.dof.text() and bar.name.text() == ""  # unnamed unless a name is typed
    start = tool.spec["near"]
    capture_window(w, w.viewer, evidence_dir / "reference-plane-preview.png")
    bar.add.click()
    qtbot.waitUntil(lambda: "plane_1" in _refs(w), timeout=60000)
    assert f'ASSEMBLY.plane("plane_1", "right", near={start:g})' in _text(root)
    assert _refs(w)["plane_1"]["status"] == "free" and _refs(w)["plane_1"]["free"] == 1
    qtbot.waitUntil(lambda: "plane_1" in ann.drawn["references"], timeout=10000)
    assert "1 DOF free" in w.tree.dimension_text("reference:plane_1")
    _added(qtbot, w, tool)
    assert tool.kind == "plane" and tool.plane is None and sorted(ann.drawn["primary"]) == [
        "front", "origin", "right", "top"]

    # Axis: Plane turns off; the first click picks Top, the view turns to iso (an axis square to Top is a line, not a
    # dot), and each click after adds an axis square to it, at once (no Add)
    w.reference_actions["axis"].trigger()
    assert tool.kind == "axis" and not w.reference_actions["plane"].isChecked()
    # where nothing nearer (Front, plane_1: any plane drawn in front picks first) covers Top in the iso view
    _lock(w, (0.3 * h, -0.8 * h, 0), "top")
    assert _looks_along(w) == ISO and sorted(ann.drawn["primary"]) == ["origin", "top", "trace:front",
                                                                                "trace:right"]
    assert bar.direction["normal"].isChecked() and bar.direction["y"].isVisible() and not bar.direction["z"].isVisible()
    assert bar.direction["x"].text() == "Along X" and not bar.add.isVisible() and not bar.name.isVisible()
    assert "click to add one" in bar.label.text() and bar.plane_chip.text().startswith("Top (XY)")
    pt = w.viewer.point_to_widget("", (40, 30, 0))
    w.viewer.hover_at(pt.x(), pt.y())
    assert tool.snap["join"] is None and "preview:axis" in tool.drawn, tool.snap  # nothing here to join
    w.viewer.click_at(pt.x(), pt.y())
    qtbot.waitUntil(lambda: "axis_1" in _refs(w), timeout=60000)
    # where the click was, in whole millimetres: off by at most that rounding and a pixel, whose size in millimetres
    # depends on the view's size (the fonts and the screen set it)
    steps = [w.viewer.point_to_widget("", at) for at in ((140, 30, 0), (40, 130, 0))]
    pixel = max(100 / math.hypot(at.x() - pt.x(), at.y() - pt.y()) for at in steps)
    assert _refs(w)["axis_1"]["origin"][:2] == pytest.approx([40, 30], abs=0.5 + 1.5 * pixel)
    assert "coincident" not in _text(root)

    # Esc leaves the plane (the planes come back, the view turns back); Esc again ends the tool
    w.viewer.setFocus()
    qtbot.keyClick(w.viewer, Qt.Key.Key_Escape)
    assert tool.kind == "axis" and tool.plane is None and _looks_along(w) == iso
    assert sorted(ann.drawn["primary"]) == ["front", "origin", "right", "top"] and not bar.plane_chip.isVisible()
    qtbot.keyClick(w.viewer, Qt.Key.Key_Escape)
    assert tool.kind is None and not bar.isVisible() and not w.reference_actions["axis"].isChecked()

    # Point on Front: picked, then a click adds it
    w.reference_actions["point"].trigger()
    _lock(w, (0.5 * h, 0, 0.5 * h), "front")
    assert _looks_along(w) == [0, 1, 0] and not any(b.isVisible() for b in bar.direction.values())
    pt = w.viewer.point_to_widget("", (0.5 * h, 0, 0.5 * h))
    w.viewer.hover_at(pt.x(), pt.y())
    assert tool.snap["join"] is None and "preview:point" in tool.drawn, tool.snap  # nothing here to join
    u, v = tool.snap["uv"]
    w.viewer.click_at(pt.x(), pt.y())
    qtbot.waitUntil(lambda: "point_1" in _refs(w), timeout=60000)
    assert _refs(w)["point_1"]["free"] == 2 and f'ASSEMBLY.point("point_1", "front", near=({u:g}, {v:g}))' in _text(root)

    # Line shares the locked plane (Front); its chip leaves it, and the next click picks Top: a click at each end,
    # a double-click on the last ends it (app/line_chain.py; test_line_chain_ui)
    w.reference_actions["line"].trigger()
    assert tool.kind == "line" and tool.plane == "front" and bar.plane_chip.isVisible()
    bar.plane_chip.click()
    assert tool.plane is None and _looks_along(w) == iso
    _lock(w, (0.3 * h, -0.8 * h, 0), "top")
    _world_click(w, (0.6 * h, 0.78 * h, 0))
    assert tool.spec["on"] == "top" and len(tool.spec["points"]) == 1
    assert "Line on Top (XY)</b>: first point" in bar.label.text() and not bar.add.isVisible()
    end = w.viewer.point_to_widget("", (0.8 * h, 0.95 * h, 0))  # clear of plane_1's trace (x = 80): it would snap
    w.viewer.hover_at(end.x(), end.y())
    w.viewer.double_click_at(end.x(), end.y())
    assert tool.spec is None
    qtbot.waitUntil(lambda: "line_1" in _refs(w), timeout=60000)
    assert 'ASSEMBLY.line("line_1", "top", near=((' in _text(root) and "coincident" not in _text(root)
    qtbot.waitUntil(lambda: "line_1" in ann.drawn["references"], timeout=10000)
    w.viewer.setFocus()
    qtbot.keyClick(w.viewer, Qt.Key.Key_Escape)  # Esc leaves Top, a second ends the tool
    qtbot.keyClick(w.viewer, Qt.Key.Key_Escape)
    assert tool.kind is None and not bar.isVisible() and not any(a.isChecked() for a in w.reference_actions.values())
    every = ("plane_1", "axis_1", "point_1", "line_1")
    _zoom(w, qtbot, every)
    capture_window(w, w.viewer, evidence_dir / "reference-1-floating.png")

    # Dimensions place them: each driving dimension moves its reference, the least it can
    w.dimension_button.click()
    d = _dimension(qtbot, w, ["reference:plane_1", "datum:swingarm/axle"], 25, "rear_gap")
    assert d["status"] == "ok" and d["value"] == pytest.approx(25) and d["drives"] == ["plane_1"]
    assert _refs(w)["plane_1"]["status"] == "fixed"
    shots = {"axis_y": "reference-3-axis-placed.png", "point_z": "reference-4-point-placed.png"}
    w.dimension_button.click()
    _zoom(w, qtbot, every)
    capture_window(w, w.viewer, evidence_dir / "reference-2-plane-placed.png")
    w.dimension_button.click()
    for name, picks, value in (("axis_x", ["reference:axis_1", "reference:right"], 40),
                               ("axis_y", ["reference:axis_1", "reference:front"], 30),
                               ("point_x", ["reference:point_1", "reference:right"], 60),
                               ("point_z", ["reference:point_1", "reference:top"], 50),
                               ("line_len", ["reference:line_1"], 80),
                               ("line_x", [("line_1", "start"), "reference:right"], 20),
                               ("line_y", [("line_1", "start"), "reference:front"], 60)):
        d = _dimension(qtbot, w, picks, value, name)
        assert d["status"] == "ok" and d["value"] == pytest.approx(value), d
        if name in shots:
            w.dimension_button.click()
            _zoom(w, qtbot, every)
            capture_window(w, w.viewer, evidence_dir / shots[name])
            w.dimension_button.click()
    assert _dims(w)["line_len"]["kind"] == "length"
    refs = _refs(w)
    assert refs["axis_1"]["origin"][:2] == pytest.approx([40, 30]) and refs["axis_1"]["status"] == "fixed"
    assert refs["point_1"]["origin"] == pytest.approx([60, 0, 50]) and refs["point_1"]["status"] == "fixed"
    assert refs["line_1"]["length"] == pytest.approx(80) and refs["line_1"]["free"] == 1
    # the line's last freedom, its angle: square to Front
    d = _dimension(qtbot, w, ["reference:line_1", "reference:front"], 90, "line_angle")
    assert _refs(w)["line_1"]["status"] == "fixed" and _refs(w)["line_1"]["ends"][1][0] == pytest.approx(20)
    assert "fixed by" in w.tree.dimension_text("reference:line_1")
    w.dimension_button.click()
    _zoom(w, qtbot, every)
    capture_window(w, w.viewer, evidence_dir / "reference-5-line-placed.png")

    # one more on a fixed reference over-defines it: refused, and nothing is written
    w.dimension_button.click()
    w._on_annotation_activated("reference:point_1")
    w._on_annotation_activated("reference:right")
    _type_draft(qtbot, w, 10, "point_again")
    qtbot.waitUntil(lambda: "over-defines point_1" in w.statusBar().currentMessage(), timeout=60000)
    assert "point_again" not in _text(root)
    w.clear_dimension_picks()
    w.dimension_button.click()

    # Edit value on a dimension that places a reference acts directly (no agent): the axis moves
    menu = w.annotation_menu("dimension:axis_x", None)
    assert "Edit value…" in [a.text() for a in menu.actions()]
    assert w.edit_dimension_value("axis_x", 70.0)
    qtbot.waitUntil(lambda: _refs(w)["axis_1"]["origin"][0] == pytest.approx(70), timeout=60000)
    assert 'ASSEMBLY.dimension("axis_x", reference("axis_1"), reference("right"), value=70' in _text(root)

    # the model changes (the axle hole 30 mm nearer the pivot): the plane follows, the dimension still holds
    x0 = _refs(w)["plane_1"]["origin"][0]
    _zoom(w, qtbot, ["plane_1"], margin=90.0)
    capture_window(w, w.viewer, evidence_dir / "reference-6-before-model-change.png")
    service = w.controller.service
    w.controller.run_async(service.edit_part, "swingarm", find="373.8, 200, 30", replace="373.8, 200, 60",
                           busy="Editing the part…")
    qtbot.waitUntil(lambda: abs(_refs(w)["plane_1"]["origin"][0] - x0) > 1, timeout=120000)
    assert abs(_refs(w)["plane_1"]["origin"][0] - x0) == pytest.approx(30)
    assert _dims(w)["rear_gap"]["status"] == "ok" and _dims(w)["rear_gap"]["value"] == pytest.approx(25)
    qtbot.wait(300)
    capture_window(w, w.viewer, evidence_dir / "reference-7-after-model-change.png")

    # a reference's tag opens its menu: Rename (its dimensions follow) and Remove
    menu = w.annotation_menu("reference:point_1", None)
    assert [a.text() for a in menu.actions()] == ["Hide point_1", "", "Name…", "Delete"]  # point_1: unnamed
    w.rename_annotation("plane_1", "rear_plane")
    qtbot.waitUntil(lambda: "rear_plane" in _refs(w), timeout=60000)
    assert 'reference("rear_plane")' in _text(root)

    # its tree row (or tag) selects it, drawn in the pick colour; Delete deletes it with what measures to it
    w._on_annotation_activated("reference:point_1")
    assert w.viewer.selected_annotation == "reference:point_1" and ann.selected == "reference:point_1"
    w.viewer.setFocus()
    qtbot.keyClick(w.viewer, Qt.Key.Key_Delete)
    qtbot.waitUntil(lambda: "point_1" not in _refs(w), timeout=60000)
    assert "point_1" not in _text(root) and "point_x" not in _text(root)
    w.act_undo.trigger()
    qtbot.waitUntil(lambda: "point_1" in _refs(w), timeout=60000)

    # Reference hides all reference geometry and is remembered
    w.references_button.click()
    assert not ann.drawn["references"] and not ann.drawn["primary"] and not ann.drawn["datums"]
    assert settings.value("view/references", type=bool) is False
    w.references_button.click()
    assert ann.drawn["references"] and ann.drawn["primary"]
    # turning a tool on shows them again
    w.references_button.click()
    w.reference_actions["plane"].trigger()
    assert w.references_button.isChecked() and ann.drawn["primary"]
    w.set_reference_tool(None)
    settings.setValue("view/references", True)
    w.close()


@pytest.mark.pr_ui
def test_reference_display(qtbot, tmp_path, evidence_dir):
    """Points and line ends are dots; a reference left unnamed has no tag in the viewport, a named one does; the Line
    tool snaps to the chain's own points; a chain is one line (one row in the tree's REFERENCES section, one click
    lights and selects it whole, Delete deletes it whole). Decided with Faraz on 2026-12-08, Scratchpad mockup
    "References: dots, one-line chains, no auto names"."""
    from tests.ui.test_empty_project_references import _empty_project

    root = _empty_project(tmp_path / "empty")
    settings = app_settings()
    settings.setValue("view/annotations", True)
    settings.setValue("view/references", True)
    from gusset.app.window import MainWindow

    w = MainWindow()
    qtbot.addWidget(w)
    w.show()
    qtbot.waitExposed(w)
    w.open_project(root)
    qtbot.waitUntil(lambda: w.controller.service is not None and w.viewer.core is not None, timeout=60000)
    core = w.viewer.core
    ann, tool, bar = core.annotations, core.reftool, w.reference_bar
    qtbot.waitUntil(lambda: "origin" in ann.drawn["primary"] and not w._first_load, timeout=60000)
    w.resize(1500, 950)
    core.fit()
    qtbot.wait(300)
    h = ann.primary_half
    from gusset.activity import LOG

    seq0 = LOG.seq

    # points added by a click are unnamed: an id and no tag
    w.reference_actions["point"].trigger()
    _lock(w, (0.6 * h, -0.6 * h, 0), "top")
    _world_click(w, (0.6 * h, -0.6 * h, 0))
    qtbot.waitUntil(lambda: "point_1" in _refs(w), timeout=60000)
    _world_click(w, (-0.6 * h, -0.6 * h, 0))
    qtbot.waitUntil(lambda: "point_2" in _refs(w), timeout=60000)
    w.set_reference_tool(None)
    # a named one: its tag shows
    w.rename_annotation("point_2", "pivot")
    qtbot.waitUntil(lambda: "pivot" in _refs(w), timeout=60000)

    # Line on Top, seen from above: A, B, C, D, then B again (the chain's own point snaps, and joins), then E with a
    # double-click
    core.set_view("top")
    core.fit()
    qtbot.wait(200)
    w.reference_actions["line"].trigger()
    _lock(w, (-0.6 * h, 0.2 * h, 0), "top")
    pts = {"a": (-0.6 * h, 0.2 * h, 0), "b": (-0.2 * h, 0.8 * h, 0), "c": (0.2 * h, 0.2 * h, 0),
           "d": (0.6 * h, 0.8 * h, 0), "e": (0.15 * h, 0.95 * h, 0)}  # e: off Right's trace (x = 0)
    for k in "abcd":
        _world_click(w, pts[k])
    assert len(tool.spec["points"]) == 4 and "chain:3" in tool.drawn
    pt = w.viewer.point_to_widget("", pts["b"])
    w.viewer.hover_at(pt.x() + 3, pt.y() - 2)
    snap = tool.snap
    assert snap["marker"] == "own" and snap["join"] == {"vertex": 1} and snap["label"] == "the chain's point 2", snap
    assert "coincident with <b>the chain's point 2" in bar.label.text() and "snap:own" in tool.drawn
    capture_window(w, w.viewer, evidence_dir / "display-1-snap-own-vertex.png")
    w.viewer.click_at(pt.x() + 3, pt.y() - 2)
    assert tool.spec["points"][-1] == tool.spec["points"][1] and len(tool.spec["points"]) == 5
    end = w.viewer.point_to_widget("", pts["e"])
    w.viewer.hover_at(end.x(), end.y())
    w.viewer.double_click_at(end.x(), end.y())
    qtbot.waitUntil(lambda: "line_5" in _refs(w), timeout=60000)
    text = _text(root)
    assert 'reference("line_4", "end"), reference("line_1", "end"))' in text
    lines = [f"line_{i}" for i in range(1, 6)]
    refs = _refs(w)
    assert all(refs[n]["chain"] == lines for n in lines), refs["line_1"]
    w._escape()
    w._escape()
    assert tool.kind is None
    qtbot.waitUntil(lambda: all(n in ann.drawn["references"] for n in lines), timeout=10000)

    # dots, one line, tags only for the named
    tags = {t["key"] for t in ann.tags}
    assert "reference:pivot" in tags and "reference:point_1" not in tags
    assert not any(k.startswith("reference:line") for k in tags)
    assert "reference:line_1" in ann.segments and "reference:line_3" not in ann.segments
    # the tree: the REFERENCES section, one row for the chain, the unnamed by kind
    assert w.tree.dims_root.text(0).startswith("REFERENCES  (3 references")
    keys = [w.tree.dims_root.child(i).data(0, Qt.ItemDataRole.UserRole) for i in range(w.tree.dims_root.childCount())]
    assert keys == ["reference:origin", "reference:top", "reference:front", "reference:right",  # built in, first
                    "reference:point_1", "reference:pivot", "reference:line_1"], keys  # its joints: in the row
    assert not any(n.startswith("coincident") for n in ann.drawn["constraints"])
    assert ">Point</b>" in w.tree.dimension_text("reference:point_1")
    assert "5 SEGMENTS" in w.tree.dimension_text("reference:line_1")
    _zoom(w, qtbot, ["pivot", "point_1", *lines], margin=6.0)
    capture_window(w, w.viewer, evidence_dir / "display-2-dots-chain-unnamed.png")

    # a click on one segment (line_3, its middle) selects and lights the whole chain, and its tree row
    a, b = refs["line_3"]["ends"]
    mid = w.viewer.point_to_widget("", [(a[i] + b[i]) / 2 for i in range(3)])
    w.viewer.hover_at(mid.x(), mid.y())
    assert core.mark_hover == "reference:line_1"
    w.viewer.click_at(mid.x(), mid.y())
    assert w.viewer.selected_annotation == "reference:line_1" and ann.picked == ["reference:line_1"]
    assert w.tree.currentItem() is w.tree.dims_row("reference:line_1")
    assert core.mark_ref("reference:line_1")["lines"] == lines
    w.viewer.hover_at(5, 5)
    capture_window(w, w.viewer, evidence_dir / "display-3-chain-selected.png")
    # its vertex is still a point of its own
    v = w.viewer.point_to_widget("", refs["line_3"]["ends"][1])
    w.viewer.hover_at(v.x(), v.y())
    assert core.mark_hover in ("reference:line_3/end", "reference:line_4/start")

    # named, the chain gets one tag
    menu = w.annotation_menu("reference:line_1", None)
    assert [x.text() for x in menu.actions()] == ["Hide line_1", "", "Name…", "Delete"]
    w.rename_annotation("line_1", "rail")
    qtbot.waitUntil(lambda: "rail" in _refs(w), timeout=60000)
    qtbot.waitUntil(lambda: any(t["key"] == "reference:rail" for t in ann.tags), timeout=10000)
    assert [t["key"] for t in ann.tags].count("reference:rail") == 1
    rail = next(t for t in ann.tags if t["key"] == "reference:rail")
    assert "rail · 10 DOF" in rail["text"]  # 5 vertices on Top, 2 free each: the chain's, not 4 per line
    assert "<b>rail</b>" in w.tree.dimension_text("reference:rail")
    capture_window(w, w.viewer, evidence_dir / "display-4-chain-named.png")

    # Delete deletes the whole chain, in one step; Undo brings it all back
    w._on_annotation_activated("reference:rail")
    w.viewer.setFocus()
    qtbot.keyClick(w.viewer, Qt.Key.Key_Delete)
    qtbot.waitUntil(lambda: not any(n in _refs(w) for n in ["rail", *lines[1:]]), timeout=60000)
    assert "coincident" not in _text(root) and "pivot" in _refs(w)
    w.act_undo.trigger()
    qtbot.waitUntil(lambda: all(n in _refs(w) for n in ["rail", *lines[1:]]), timeout=60000)
    from gusset.activity import LOG

    errors = [f"{e.message}\n{e.detail}" for e in LOG.entries() if e.level == "error" and e.seq > seq0]
    assert not errors, errors
    w.close()

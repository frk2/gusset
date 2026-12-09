"""The Dimension tool in the window: hover snaps to vertices, midpoints, centres and axes; two picks show the Dimension
bar with the live value and the constraints that hold; Add writes the dimension (variable or driving) or the
constraint straight into assembly.py as one undoable step; the model tree's menu makes a dimension driving or variable,
renames or removes it, and Edit value is a shortcut to the agent."""

import shutil

import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtWidgets import QApplication, QMenu

from gusset.app.capture import capture_window
from gusset.app.settings import app_settings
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


def _cons(w):
    return {c["name"]: c for c in (w.assembly or {}).get("annotations", {}).get("constraints", [])}


def _gone(w, root, name, kind="dimensions"):
    """The name is out of assembly.py and out of a built assembly's annotations. ``w.assembly`` is None between results
    events (one without an assembly), so an empty ``_dims`` alone does not say the delete was saved and rebuilt."""
    annotations = (w.assembly or {}).get("annotations")
    return (name not in _assembly_text(root) and annotations is not None
            and name not in {a["name"] for a in annotations.get(kind, [])})


def _hint(w):
    """The Dimension bar is up and says what to pick (the tool is on, nothing picked)."""
    bar = w.dimension_bar
    return bar.isVisible() and not bar.picks and "pick two" in bar.label.text() and not bar.add.isVisibleTo(bar)


def _tag(core, key):
    return next((t["text"] for t in core.annotations.tags if t["key"] == key), None)


@pytest.mark.pr_ui
def test_dimension_tool(qtbot, tmp_path, evidence_dir):
    root = tmp_path / "swingarm"
    shutil.copytree(REPO / "examples" / "swingarm", root, ignore=shutil.ignore_patterns(".gusset", "exports"))
    app_settings().setValue("view/annotations", True)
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
    qtbot.waitUntil(lambda: _hint(w) and not core.snapper.picks, timeout=10000)  # Add's done: the bar says what to pick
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
    assert popup.objectName() == "annotationMenu" and popup.actions()[2].text().startswith("Edit value")
    capture_window(w, w.viewer, evidence_dir / "dimension-tag-menu.png")
    popup.grab().save(str(evidence_dir / "dimension-tag-menu-popup.png"))
    popup.close()
    asked.clear()
    empty = QPoint(12, w.viewer.height() - 12)  # a corner of the view, away from every datum, dimension and constraint
    assert w.viewer.core.mark_at(*w.viewer._px(empty)) is None
    qtbot.mouseClick(w.viewer, Qt.MouseButton.RightButton, pos=empty)
    assert not asked  # on none of them: no menu

    # Edit value of a driving dimension is a shortcut: the agent changes the model so it holds
    sent = []
    w.send_shortcut = lambda title, tool, args, kind, refs=None, task_id=None: sent.append((title, tool, args)) or True
    assert w.edit_dimension_value("axle_length", 410.0)
    assert sent == [("Set axle_length to 410 mm: change the model so it holds", "set_dimension",
                     {"name": "axle_length", "value": 410.0})]
    menu = w.annotation_menu("dimension:axle_length", None)
    assert [a.text() for a in menu.actions()] == ["Hide axle_length", "", "Edit value…", "Make variable (display only)",
                                                 "Rename…", "Delete"]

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
    qtbot.waitUntil(lambda: "diameter_1" in core.annotations.drawn["dimensions"], timeout=10000)
    assert _tag(core, "dimension:diameter_1") == " ⌀12.0 ±0.01\ndiameter_1 "  # a diameter's tag names it too

    # a datum from the tree and the axle's axis: the constraints that hold are offered
    w.tree.setCurrentItem(next(w.tree.dims_root.child(i) for i in range(w.tree.dims_root.childCount())
                               if w.tree.dims_root.child(i).data(0, 0x0100) == "datum:swingarm/pivot"))
    assert core.snapper.picks and core.snapper.picks[0]["topology"] == "datum"
    _pick(w, "axle", (0, -6, 150))
    # and Symmetric…: two of one kind (two axes) can mirror about a third pick
    # the axle still spins on its revolute joint (1 DOF left), so every constraint of the pair is offered, as for a
    # reference ("Constraints move components"); one its spin cannot reach is refused when added
    assert set(w.dimension_bar.chip_buttons) == {"parallel", "perpendicular", "coaxial", "symmetric"}, \
        w.dimension_bar.chip_buttons
    assert "Distance" in w.dimension_bar.label.text() and "420 mm" in w.dimension_bar.label.text()
    capture_window(w, w.viewer, evidence_dir / "dimension-datum-and-axis.png")
    w.dimension_bar.chip_buttons["parallel"].click()
    qtbot.waitUntil(lambda: "parallel_1" in _cons(w), timeout=60000)
    assert 'ASSEMBLY.constrain("parallel_1", "parallel", datum("swingarm", "pivot"), face("axle", ' in \
        _assembly_text(root)

    # a vertex and a midpoint snap on a straight edge
    hover = _hover(w, "axle", (6, 0, 400))
    assert hover and hover["marker"] == "vertex", hover
    hover = _hover(w, "axle", (6, 0, 201))
    assert hover and hover["marker"] == "mid" and hover["point"] == "mid", hover

    # each addition is one undoable step
    w.undo()
    qtbot.waitUntil(lambda: _gone(w, root, "parallel_1", "constraints"), timeout=60000)

    # Esc clears the picks; the tool off restores the selection filters
    _pick(w, "axle", (0, 0, 0))
    qtbot.keyClick(w.viewer, Qt.Key.Key_Escape)  # the viewer's key handler, or the viewport's Esc shortcut when active
    assert not core.snapper.picks and _hint(w)
    _pick(w, "axle", (0, 0, 0))
    w._escape()  # the viewport's Esc shortcut (it takes the key when the window is active, as on a desktop)
    assert not core.snapper.picks and _hint(w) and core.dimension_mode
    w.dimension_button.click()
    assert not core.dimension_mode
    capture_window(w, w.viewer, evidence_dir / "dimension-added.png")
    w.close()


# ------------------------------------------------------------------------------- as the user does it
def _face_points(w, name, index):
    """Widget points on face ``index`` of instance ``name`` (inside the face, not in a hole), centre first."""
    from OCP.BRep import BRep_Tool
    from OCP.BRepClass import BRepClass_FaceClassifier
    from OCP.BRepTools import BRepTools
    from OCP.gp import gp_Pnt2d
    from OCP.TopAbs import TopAbs_IN
    from OCP.TopoDS import TopoDS

    core = w.viewer.core
    face = TopoDS.Face(core.snapper.maps(core.items[name].shape)["face"].FindKey(index))
    u0, u1, v0, v1 = BRepTools.UVBounds_s(face)
    surf = BRep_Tool.Surface_s(face)
    out = []
    for fu in (0.5, 0.3, 0.7, 0.2, 0.8, 0.4, 0.6):
        for fv in (0.5, 0.3, 0.7, 0.2, 0.8, 0.4, 0.6):
            u, v = u0 + fu * (u1 - u0), v0 + fv * (v1 - v0)
            if BRepClass_FaceClassifier(face, gp_Pnt2d(u, v), 1e-6).State() == TopAbs_IN:
                p = surf.Value(u, v)
                out.append(w.viewer.point_to_widget(name, (p.X(), p.Y(), p.Z())))
    return out


def _mouse_to(qtbot, w, name, faces):
    """Move the mouse (real Qt events) onto the first of ``faces`` of ``name`` the tool snaps to (the face itself, in
    view); returns the point and the face."""
    for index in faces:
        for pt in _face_points(w, name, index):
            _move(qtbot, w, pt)
            h = w.viewer.core.snapper.hover
            if h and h["component"] == name and h["topology"] == "face" and h["index"] == index:
                return pt, index
    raise AssertionError(f"no point of {name} faces {faces} snaps to them")


def _move(qtbot, w, pt):
    """The mouse onto ``pt``. With the Dimension tool on, the move is checked: the hover was found at ``pt``. On
    Windows QTest's synthetic moves can stop reaching the native OCCT viewport once the window's layout changes; the
    real cursor then moves there, as the user's does."""
    qtbot.mouseMove(w.viewer, pt)
    core = w.viewer.core
    if not core.dimension_mode:
        return
    want = w.viewer._px(pt)
    if core.snapper.hover_at == want:
        return
    # Qt drops a move to where the cursor already is: one pixel off and back
    qtbot.mouseMove(w.viewer, pt + QPoint(1, 0))
    qtbot.mouseMove(w.viewer, pt)
    if core.snapper.hover_at == want:
        return
    from PySide6.QtGui import QCursor

    off = w.viewer._px(pt + QPoint(1, 0))
    QCursor.setPos(w.viewer.mapToGlobal(pt + QPoint(1, 0)))  # a move of its own first: Windows merges quick moves
    qtbot.waitUntil(lambda: core.snapper.hover_at in (off, want), timeout=3000)
    QCursor.setPos(w.viewer.mapToGlobal(pt))
    qtbot.waitUntil(lambda: core.snapper.hover_at == want, timeout=3000)


def _click(qtbot, w, pt):
    _move(qtbot, w, pt)
    qtbot.mouseClick(w.viewer, Qt.MouseButton.LeftButton, pos=pt)


def _plane_faces(w, name, normal):
    """The large planar faces of ``name`` square to ``normal`` (in the component's own frame), furthest along it first
    (the plate's top before its bottom)."""
    from OCP.BRepGProp import BRepGProp
    from OCP.GProp import GProp_GProps
    from OCP.TopoDS import TopoDS

    from gusset import topology

    core = w.viewer.core
    fmap = core.snapper.maps(core.items[name].shape)["face"]
    out = []
    for i in range(1, fmap.Extent() + 1):
        sig = topology.face_signature(fmap.FindKey(i))
        n = sig.get("normal")
        if sig.get("type") == "plane" and n and abs(sum(a * b for a, b in zip(n, normal, strict=True))) > 0.999:
            props = GProp_GProps()
            BRepGProp.SurfaceProperties_s(TopoDS.Face(fmap.FindKey(i)), props)
            c = props.CentreOfMass()
            out.append((props.Mass(), c.X() * normal[0] + c.Y() * normal[1] + c.Z() * normal[2], i))
    big = max(m for m, _h, _i in out)
    return [i for _m, _h, i in sorted((x for x in out if x[0] >= 0.3 * big), key=lambda x: -x[1])]


@pytest.mark.pr_ui
def test_dimension_flows_as_the_user_does_them(qtbot, tmp_path, evidence_dir):
    """The demo bracket, with the Dimensions display off as a test once left it in the user's settings: the toolbar's
    Dimension turns it on; hover outlines the face under the cursor; two real clicks give a distance, Add draws it with
    its name; an angle and a perpendicular constraint the same way; a click on a tag selects it and Delete (the
    viewport's, the tree's, the menu's) deletes it, each undoable; the bar's ✕ ends the tool."""
    root = tmp_path / "demo"
    shutil.copytree(REPO / "examples" / "demo_bracket", root, ignore=shutil.ignore_patterns(".gusset", "exports"))
    app_settings().setValue("view/annotations", False)
    w = open_window(qtbot, root)
    qtbot.waitUntil(lambda: bool(w.assembly and w.assembly.get("ok")), timeout=60000)
    core = w.viewer.core
    w.resize(1500, 950)
    core.fit()
    qtbot.wait(200)
    assert not w.annotations_button.isChecked()

    # the tool is on the main toolbar, not in the view bar
    from PySide6.QtWidgets import QToolButton

    assert w.dimension_button.parent() is w.findChild(type(w.dimension_button.parent()), "mainToolbar")
    assert not [b for b in w.view_bar.findChildren(QToolButton) if b.text().endswith("Dimension")]
    assert w.act_dimension.shortcut().toString() == "D"

    # on: the Dimensions display comes on with it (else a new dimension is saved but never drawn), the bar says
    # what to pick and keeps one height, so the model does not jump between picks
    qtbot.mouseClick(w.dimension_button, Qt.MouseButton.LeftButton)
    assert w.act_dimension.isChecked() and core.dimension_mode
    assert w.annotations_button.isChecked() and core.annotations.visible
    assert _hint(w)
    # the bar took room: wait until the viewport has its new size (on Windows its native window resizes a beat later;
    # a hover before that is measured against the old view)
    qtbot.waitUntil(lambda: tuple(core.window.Size()) == w.viewer._px(QPoint(w.viewer.width(), w.viewer.height())),
                    timeout=5000)
    qtbot.wait(200)
    height = w.viewer.height()
    capture_window(w, w.viewer, evidence_dir / "flow-1-tool-on.png")

    # hover on the plate's top: the face is outlined; a click picks it
    pt, top = _mouse_to(qtbot, w, "base_plate", _plane_faces(w, "base_plate", (0, 0, 1)))
    assert core.snapper.layer.drawn[:2] == ["hover-outline", "hover:face"]
    capture_window(w, w.viewer, evidence_dir / "flow-2-hover-face.png")
    hover = core.snapper.hover
    _move(qtbot, w, pt)
    assert core.snapper.hover == hover  # the same pixel snaps to the same thing
    _click(qtbot, w, pt)
    assert [p["topology"] for p in core.snapper.picks] == ["face"] and "pick a second" in w.dimension_bar.label.text()
    assert core.snapper.picks[0]["index"] == hover["index"]

    # a click picks what the hover outlines, even where a second detection at that pixel finds another thing (on
    # Windows it found the face's edge)
    w._escape()
    x, y = w.viewer._px(pt)
    core.snapper.set_hover(hover, (x, y))
    edge = {**hover, "topology": "edge", "marker": "edge", "index": 1}
    real_snap = core.snapper.snap
    core.snapper.snap = lambda *_: edge
    try:
        w.viewer._dimension_click(x + 1, y)
        assert core.snapper.picks == [hover]
        w._escape()
        core.snapper.set_hover(hover, (x, y))
        w.viewer._dimension_click(x + 40, y)  # far from where the hover was found: what is under the cursor there
        assert core.snapper.picks == [edge]
    finally:
        core.snapper.snap = real_snap
    w._escape()
    _click(qtbot, w, _mouse_to(qtbot, w, "base_plate", [top])[0])
    assert w.viewer.height() == height

    # the knob's top circle: its centre; the distance to the plate's top is 46 mm
    centre = w.viewer.point_to_widget("knob", (0, 0, 12))
    _move(qtbot, w, centre)
    assert core.snapper.hover and core.snapper.hover["marker"] == "center"
    _click(qtbot, w, centre)
    assert "Distance" in w.dimension_bar.label.text() and "46 mm" in w.dimension_bar.label.text()
    assert w.dimension_bar.name.text() == "distance_1" and w.viewer.height() == height
    capture_window(w, w.viewer, evidence_dir / "flow-3-distance-bar.png")
    qtbot.mouseClick(w.dimension_bar.add, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: "distance_1" in core.annotations.drawn["dimensions"], timeout=60000)
    assert _dims(w)["distance_1"]["status"] == "ok" and _dims(w)["distance_1"]["target"] == pytest.approx(46)
    assert _tag(core, "dimension:distance_1") == " 46.0 ±0.01\ndistance_1 "  # its value over its name
    qtbot.waitUntil(lambda: _hint(w), timeout=10000)
    assert w.viewer.height() == height

    # an angle between the plate's top and the bracket's upright, and the perpendicular constraint that holds
    _click(qtbot, w, _mouse_to(qtbot, w, "base_plate", [top])[0])
    pt, upright = _mouse_to(qtbot, w, "bracket", _plane_faces(w, "bracket", (1, 0, 0)))
    _click(qtbot, w, pt)
    assert "Angle" in w.dimension_bar.label.text() and "90°" in w.dimension_bar.label.text()
    assert set(w.dimension_bar.chip_buttons) == {"perpendicular", "symmetric"}
    w.dimension_bar.variable.click()
    qtbot.mouseClick(w.dimension_bar.add, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: "angle_1" in core.annotations.drawn["dimensions"], timeout=60000)
    assert _tag(core, "dimension:angle_1") == " (90.0°)\nangle_1 "
    for name, index in (("base_plate", top), ("bracket", upright)):
        _click(qtbot, w, _mouse_to(qtbot, w, name, [index])[0])
    qtbot.mouseClick(w.dimension_bar.chip_buttons["perpendicular"], Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: "perpendicular_1" in core.annotations.drawn["constraints"], timeout=60000)
    capture_window(w, w.viewer, evidence_dir / "flow-4-added.png")

    # ✕ ends the tool; a click on a tag selects it (the pick colour, its tree row) and Delete deletes it
    w.dimension_bar.findChild(QToolButton, "dimensionClose").click()
    assert not w.act_dimension.isChecked() and not core.dimension_mode and not w.dimension_bar.isVisible()
    _click(qtbot, w, w.viewer.tag_to_widget("dimension:distance_1"))
    assert core.annotations.selected == "dimension:distance_1" == w.viewer.selected_annotation
    assert w.tree.currentItem().data(0, Qt.ItemDataRole.UserRole) == "dimension:distance_1"
    capture_window(w, w.viewer, evidence_dir / "flow-5-selected.png")
    qtbot.keyClick(w.viewer, Qt.Key.Key_Delete)
    qtbot.waitUntil(lambda: _gone(w, root, "distance_1"), timeout=60000)
    # the delete's own callback drops the selection and says so; the rebuilt assembly can arrive before it
    qtbot.waitUntil(lambda: "Deleted dimension distance_1" in w.statusBar().currentMessage(), timeout=10000)
    assert core.annotations.selected is None
    capture_window(w, w.viewer, evidence_dir / "flow-6-deleted.png")
    w.undo()
    qtbot.waitUntil(lambda: "distance_1" in _dims(w), timeout=60000)

    # a click elsewhere drops the selection
    _click(qtbot, w, w.viewer.tag_to_widget("dimension:angle_1"))
    assert core.annotations.selected == "dimension:angle_1"
    _click(qtbot, w, w.viewer.point_to_widget("knob", (0, 0, 12)))
    assert core.annotations.selected is None and w.viewer.selected_annotation is None

    # the tree's Delete key, and the menu's Delete
    w.select_annotation("dimension:angle_1")
    qtbot.keyClick(w.tree, Qt.Key.Key_Delete)
    qtbot.waitUntil(lambda: _gone(w, root, "angle_1"), timeout=60000)
    menu = w.annotation_menu("constraint:perpendicular_1", None)
    assert [a.text() for a in menu.actions()] == ["Hide perpendicular_1", "", "Rename…", "Delete"]
    next(a for a in menu.actions() if a.text() == "Delete").trigger()
    qtbot.waitUntil(lambda: _gone(w, root, "perpendicular_1", "constraints"), timeout=60000)
    assert "perpendicular_1" not in _assembly_text(root)
    w.close()


@pytest.mark.pr_ui
def test_delete_the_agents_dimensions(qtbot, tmp_path, evidence_dir):
    """The swingarm's dimension and constraint, written by the agent: a click on the tag and Backspace, and the
    menu's Delete, delete them like the user's own; Undo brings them back; a datum is its part's code, not deleted."""
    root = tmp_path / "swingarm"
    shutil.copytree(REPO / "examples" / "swingarm", root, ignore=shutil.ignore_patterns(".gusset", "exports"))
    app_settings().setValue("view/annotations", True)
    w = open_window(qtbot, root, count=2)
    qtbot.waitUntil(lambda: bool(w.assembly and w.assembly.get("ok")), timeout=60000)
    core = w.viewer.core
    qtbot.waitUntil(lambda: "pivot_to_axle" in core.annotations.drawn["dimensions"], timeout=10000)
    assert _tag(core, "dimension:pivot_to_axle") == " 420.0 ±0.5\npivot_to_axle "
    _click(qtbot, w, w.viewer.tag_to_widget("dimension:pivot_to_axle"))
    assert core.annotations.selected == "dimension:pivot_to_axle"
    capture_window(w, w.viewer, evidence_dir / "agent-dimension-selected.png")
    qtbot.keyClick(w.viewer, Qt.Key.Key_Backspace)
    qtbot.waitUntil(lambda: _gone(w, root, "pivot_to_axle"), timeout=60000)
    assert "pivot_to_axle" not in _assembly_text(root)
    menu = w.annotation_menu("constraint:axle_parallel", None)
    next(a for a in menu.actions() if a.text() == "Delete").trigger()
    qtbot.waitUntil(lambda: _gone(w, root, "axle_parallel", "constraints"), timeout=60000)
    capture_window(w, w.viewer, evidence_dir / "agent-dimension-deleted.png")
    w.undo()
    qtbot.waitUntil(lambda: "axle_parallel" in _cons(w), timeout=60000)
    w.undo()
    qtbot.waitUntil(lambda: "pivot_to_axle" in _dims(w), timeout=60000)
    assert 'ASSEMBLY.dimension("pivot_to_axle", datum("swingarm", "pivot")' in _assembly_text(root)
    text = _assembly_text(root)
    w.delete_annotation("datum:swingarm/pivot")  # a datum in use: refused, with what uses it (an unused one: the agent)
    assert "used by pivot_to_axle" in w.statusBar().currentMessage() and _assembly_text(root) == text
    w.close()


def _round_faces(w, name):
    """The cylindrical faces of ``name``, largest first."""
    from OCP.BRepGProp import BRepGProp
    from OCP.GProp import GProp_GProps
    from OCP.TopoDS import TopoDS

    from gusset import topology

    core = w.viewer.core
    fmap = core.snapper.maps(core.items[name].shape)["face"]
    out = []
    for i in range(1, fmap.Extent() + 1):
        if topology.face_signature(fmap.FindKey(i)).get("type") == "cylinder":
            props = GProp_GProps()
            BRepGProp.SurfaceProperties_s(TopoDS.Face(fmap.FindKey(i)), props)
            out.append((props.Mass(), i))
    return [i for _m, i in sorted(out, reverse=True)]


def _project_files(root):
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in sorted(root.rglob("*"))
            if p.is_file() and ".gusset" not in p.relative_to(root).parts}


@pytest.mark.pr_ui
def test_measure_as_the_user_does_it(qtbot, tmp_path, evidence_dir):
    """The toolbar's Measure, as a user: the same picks as Dimension; the Measure bar and a dashed line show the
    distance (with its X, Y and Z parts), an angle or a diameter; Copy copies the number; Esc clears; Dimension and
    Measure (and Mark up) take turns; nothing is saved."""
    root = tmp_path / "demo"
    shutil.copytree(REPO / "examples" / "demo_bracket", root, ignore=shutil.ignore_patterns(".gusset", "exports"))
    app_settings().setValue("view/annotations", False)
    w = open_window(qtbot, root)
    qtbot.waitUntil(lambda: bool(w.assembly and w.assembly.get("ok")), timeout=60000)
    core = w.viewer.core
    w.resize(1500, 950)
    core.fit()
    qtbot.wait(200)
    before = _project_files(root)
    undo_before = (w.act_undo.isEnabled(), w.act_undo.text())

    # on the main toolbar, after Dimension, with R (M is Mark up's)
    from PySide6.QtWidgets import QToolBar

    bar = w.findChild(QToolBar, "mainToolbar")
    actions = [a for a in bar.actions() if not a.isSeparator()]
    assert actions.index(w.act_measure) == actions.index(w.act_dimension) + 1
    assert w.measure_button.parent() is bar
    assert w.act_measure.shortcut().toString() == "R"

    qtbot.mouseClick(w.measure_button, Qt.MouseButton.LeftButton)
    assert w.act_measure.isChecked() and core.dimension_mode and w.measuring
    assert w.measure_bar.isVisible() and not w.dimension_bar.isVisible()
    assert "Measure:" in w.measure_bar.label.text() and "nothing is saved" in w.measure_bar.label.text()
    assert not w.measure_bar.copy.isVisible()
    assert not w.annotations_button.isChecked()  # it saves nothing, so the Dimensions display stays as it was
    assert w.measure_bar.height() == w.dimension_bar.height()
    qtbot.waitUntil(lambda: tuple(core.window.Size()) == w.viewer._px(QPoint(w.viewer.width(), w.viewer.height())),
                    timeout=5000)
    qtbot.wait(200)
    capture_window(w, w.viewer, evidence_dir / "measure-1-on.png")

    # the plate's top, then the knob's top centre: 46 mm, all of it along Z
    pt, _top = _mouse_to(qtbot, w, "base_plate", _plane_faces(w, "base_plate", (0, 0, 1)))
    _click(qtbot, w, pt)
    assert [p["topology"] for p in core.snapper.picks] == ["face"]
    assert "pick a second" in w.measure_bar.label.text()
    centre = w.viewer.point_to_widget("knob", (0, 0, 12))
    _move(qtbot, w, centre)
    assert core.snapper.hover and core.snapper.hover["marker"] == "center"
    _click(qtbot, w, centre)
    assert len(core.snapper.picks) == 2
    assert w.measure_bar.text.startswith("Distance = 46 mm"), w.measure_bar.text
    assert "ΔX 0 · ΔY 0 · ΔZ 46" in w.measure_bar.text, w.measure_bar.text
    assert "preview" in core.snapper.layer.drawn  # the dashed line and its value in the viewport
    assert w.measure_bar.copy.isVisible()
    QApplication.clipboard().clear()
    qtbot.mouseClick(w.measure_bar.copy, Qt.MouseButton.LeftButton)
    assert QApplication.clipboard().text() == "46"
    capture_window(w, w.viewer, evidence_dir / "measure-2-distance.png")

    # a third pick starts over: one round face gives its diameter
    pt, face = _mouse_to(qtbot, w, "shaft", _round_faces(w, "shaft"))
    radius = core.snapper.hover["radius"]
    _click(qtbot, w, pt)
    assert [(p["component"], p["index"]) for p in core.snapper.picks] == [("shaft", face)]
    d = f"{2 * radius:.3f}".rstrip("0").rstrip(".")
    assert w.measure_bar.text.startswith(f"Diameter = ⌀{d} mm"), w.measure_bar.text
    assert "radius" in w.measure_bar.text
    capture_window(w, w.viewer, evidence_dir / "measure-3-diameter.png")

    # Esc clears the picks; the bar says what to pick again
    w._escape()
    assert not core.snapper.picks and "Measure:" in w.measure_bar.label.text() and core.dimension_mode

    # Dimension and Measure take turns: one on turns the other off
    qtbot.mouseClick(w.dimension_button, Qt.MouseButton.LeftButton)
    assert w.act_dimension.isChecked() and not w.act_measure.isChecked() and not w.measuring
    assert w.dimension_bar.isVisible() and not w.measure_bar.isVisible() and core.dimension_mode
    qtbot.mouseClick(w.measure_button, Qt.MouseButton.LeftButton)
    assert w.act_measure.isChecked() and not w.act_dimension.isChecked() and w.measuring
    assert w.measure_bar.isVisible() and not w.dimension_bar.isVisible() and core.dimension_mode

    # Mark up takes turns with it too: Mark up on ends Measure (and does not start Dimension); Measure on ends Mark up
    qtbot.mouseClick(w.markup_button, Qt.MouseButton.LeftButton)
    assert w.act_markup.isChecked() and core.markup_mode
    assert not w.act_measure.isChecked() and not w.act_dimension.isChecked() and not core.dimension_mode
    assert not w.measure_bar.isVisible() and not w.dimension_bar.isVisible()
    qtbot.mouseClick(w.measure_button, Qt.MouseButton.LeftButton)
    assert w.act_measure.isChecked() and core.dimension_mode and not core.markup_mode and not w.act_markup.isChecked()

    # ✕ ends it
    from PySide6.QtWidgets import QToolButton

    qtbot.mouseClick(w.measure_bar.findChild(QToolButton, "measureClose"), Qt.MouseButton.LeftButton)
    assert not w.act_measure.isChecked() and not core.dimension_mode and not w.measure_bar.isVisible()

    # nothing was saved: the project's files and Undo are as they were
    assert _project_files(root) == before
    assert (w.act_undo.isEnabled(), w.act_undo.text()) == undo_before
    w.close()

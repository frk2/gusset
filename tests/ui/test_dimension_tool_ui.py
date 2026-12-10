"""The Dimension tool in the window: hover snaps to vertices, midpoints, centres and axes; after two picks the
dimension follows the cursor with its value, a click (or a drag) places it, its value is typed on its tag and Enter
writes it (variable or driving, where it was placed) straight into assembly.py as one undoable step; a right-click
names it, sets its tolerance (the default or ISO 2768) and makes it variable; a saved one's tag is dragged to move it
and double-clicked to type its value; the model tree's menu renames or removes it, and a new value is the agent's."""

import shutil

import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtWidgets import QApplication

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
    """The Dimension tool is on with nothing picked: the viewport's corner says what to pick."""
    core = w.viewer.core
    return core.dimension_mode and not core.snapper.picks and core.hint.startswith("Dimension: pick two")


def _tag(core, key):
    return next((t["text"] for t in core.annotations.tags if t["key"] == key), None)


def _draft_tag(core):
    return next((t for t in core.snapper.draft_marks.tags), None)


def _screen(core, at):
    x, y = core.view.Convert(*at)
    return x, y


def _menu_action(menu, text):
    """The action whose text starts with ``text``: the menu's own first, then its submenus'."""
    for act in menu.actions():
        if act.text().startswith(text):
            return act
    for act in menu.actions():
        if act.menu() is not None:
            try:
                return _menu_action(act.menu(), text)
            except AssertionError:
                pass
    raise AssertionError(f"no {text!r} in {[a.text() for a in menu.actions()]}")


@pytest.mark.pr_ui
def test_dimension_tool(qtbot, tmp_path, evidence_dir):
    """Two picks: the dimension follows the cursor with its value, a click places it there and its value is typed on
    its tag, Enter adds it where it was placed (``at=``); a right-click names it, sets an ISO 2768 tolerance and makes
    it variable; a value typed that differs is the agent's change; a saved one's tag is dragged to move it and
    double-clicked to type its value."""
    root = tmp_path / "swingarm"
    shutil.copytree(REPO / "examples" / "swingarm", root, ignore=shutil.ignore_patterns(".gusset", "exports"))
    app_settings().setValue("view/annotations", True)
    w = open_window(qtbot, root, count=2)
    qtbot.waitUntil(lambda: bool(w.assembly and w.assembly.get("ok")), timeout=60000)
    core = w.viewer.core
    w.resize(1500, 950)
    core.fit_to(["axle"])
    qtbot.wait(200)
    sent = []
    w.send_shortcut = lambda title, tool, args, kind, refs=None, task_id=None: sent.append((title, tool, args)) or True

    # the tool on: no bar over the viewport; its corner says what to pick
    height = w.viewer.height()
    w.dimension_button.click()
    assert w.dimension_button.isChecked() and core.dimension_mode and _hint(w)
    assert not hasattr(w, "dimension_bar") and w.viewer.height() == height

    # an axle end: its circle's centre (a point), then the other end's
    hover = _hover(w, "axle", (0, 0, 0))
    assert hover and hover["marker"] == "center", hover
    assert "hover:center" in core.snapper.layer.drawn
    capture_window(w, w.viewer, evidence_dir / "dimension-hover-centre.png")
    picks = _pick(w, "axle", (0, 0, 0))
    assert len(picks) == 1 and picks[0]["point"] == "center" and "pick a second" in core.hint
    picks = _pick(w, "axle", (0, 0, 400))
    assert len(picks) == 2 and picks[1]["point"] == "center"
    draft = core.snapper.draft
    assert draft is not None and draft.kind == "distance" and draft.phase == "place" and draft.name == "distance_1"
    assert "move to place it" in core.hint

    # live: it follows the cursor, its value (and name) on the tag where the cursor is
    for i, z in enumerate((150, 250)):
        pt = w.viewer.point_to_widget("axle", (70, 0, z))
        w.viewer.hover_at(pt.x(), pt.y())
        tag = _draft_tag(core)
        assert tag is not None and tag["text"] == " 400 mm\ndistance_1 ", tag
        x, y = _screen(core, tag["at"])
        px, py = w.viewer._px(pt)
        assert abs(x - px) <= 3 and abs(y - py) <= 3, ((x, y), (px, py))  # the value sits under the cursor
        capture_window(w, w.viewer, evidence_dir / f"dimension-live-{i + 1}.png")
    assert core.snapper.draft_marks.drawn["dimensions"] == ["distance_1"]

    # a click sets it there; the measured value is selected on its tag, ready to type over
    w.viewer.click_at(pt.x(), pt.y())
    assert draft.phase == "edit" and draft.edit.selected and "type the value" in core.hint
    placed = list(draft.place)
    w.viewer.hover_at(pt.x() + 80, pt.y())  # placed: it no longer follows the cursor
    assert draft.place == placed
    assert core.snapper.draft_marks.data["dimensions"][0]["editing"] == "selected"
    capture_window(w, w.viewer, evidence_dir / "dimension-placed.png")

    # right-click: Name…, Tolerance ▸ the default and ISO 2768 f, m, c, v at 400 mm, Driving / Variable
    asked = []
    w.viewer.draftMenuRequested.connect(asked.append)
    assert w.viewer.right_click_at(pt.x(), pt.y()) == "draft" and len(asked) == 1
    menu = w.draft_menu(None)
    assert [a.text() for a in menu.actions()] == ["Name… (distance_1)", "Tolerance", "", "Driving",
                                                 "Variable (display only)", "", "Cancel (Esc)"]
    tol = [a.text() for a in _menu_action(menu, "Tolerance").menu().actions()]
    assert tol == ["±0.01 mm (default)", "ISO 2768-f (fine): ±0.2 mm", "ISO 2768-m (medium): ±0.5 mm",
                   "ISO 2768-c (coarse): ±1.2 mm", "ISO 2768-v (very coarse): ±2.5 mm"], tol
    _menu_action(menu, "Variable").trigger()
    assert not draft.driving and "(400 mm)" in _draft_tag(core)["text"]

    # Enter adds it as placed: one undoable step, no agent
    qtbot.keyClick(w.viewer, Qt.Key.Key_Return)
    qtbot.waitUntil(lambda: "distance_1" in _dims(w), timeout=60000)
    d = _dims(w)["distance_1"]
    assert d["status"] == "reference" and d.get("place") and d["place"][0] == "axle"
    text = _assembly_text(root)
    line = next(x for x in text.splitlines() if "distance_1" in x)
    assert "value=" not in line and ", at=(" in line, line
    # the tool's hint is back once the add is done (on Windows the model's refresh can come first)
    qtbot.waitUntil(lambda: core.snapper.draft is None and _hint(w), timeout=10000)
    qtbot.waitUntil(lambda: "distance_1" in core.annotations.drawn["dimensions"], timeout=10000)
    tag = next(t for t in core.annotations.tags if t["key"] == "dimension:distance_1")
    x, y = _screen(core, tag["at"])
    px, py = w.viewer._px(pt)
    assert abs(x - px) <= 4 and abs(y - py) <= 4  # drawn where it was placed
    assert not sent

    # one round face: its diameter; the name and the ISO 2768-m tolerance from the menu; 14 typed over the 12 measured
    hover = _hover(w, "axle", (0, -6, 150))
    assert hover and hover["marker"] == "axis" and hover["topology"] == "face", hover
    _pick(w, "axle", (0, -6, 150))
    draft = core.snapper.draft
    assert draft.kind == "diameter" and draft.dim["value"] == pytest.approx(12)
    pt = w.viewer.point_to_widget("axle", (40, -30, 120))
    w.viewer.hover_at(pt.x(), pt.y())
    w.viewer.click_at(pt.x(), pt.y())
    assert w._name_draft("axle_bore")
    menu = w.draft_menu(None)
    tol = [a.text() for a in _menu_action(menu, "Tolerance").menu().actions()]
    assert tol[2] == "ISO 2768-m (medium): ±0.2 mm", tol  # 12 mm: the 6 to 30 mm row
    _menu_action(menu, "ISO 2768-m").trigger()
    assert draft.tol == pytest.approx(0.2)
    for key in "14":
        qtbot.keyClick(w.viewer, key)
    assert draft.edit.text == "14" and not draft.edit.selected
    assert _draft_tag(core)["text"] == " ⌀14▏mm ±0.2\naxle_bore ", _draft_tag(core)
    capture_window(w, w.viewer, evidence_dir / "dimension-typed.png")
    qtbot.keyClick(w.viewer, Qt.Key.Key_Return)
    qtbot.waitUntil(lambda: "axle_bore" in _dims(w), timeout=60000)
    d = _dims(w)["axle_bore"]
    assert d["status"] == "ok" and d["target"] == pytest.approx(12) and d["tol"] == pytest.approx(0.2)
    # the new value is the agent's to make: the model changes in a task the user reviews
    qtbot.waitUntil(lambda: bool(sent), timeout=10000)
    assert sent == [("Set axle_bore to 14 mm: change the model so it holds", "set_dimension",
                     {"name": "axle_bore", "value": 14.0})]
    sent.clear()
    qtbot.waitUntil(lambda: "axle_bore" in core.annotations.drawn["dimensions"], timeout=10000)
    assert _tag(core, "dimension:axle_bore") == " ⌀12.0 ±0.2\naxle_bore "

    # Esc cancels a draft: nothing added
    _pick(w, "axle", (0, 0, 0))
    _pick(w, "axle", (0, 0, 400))
    assert core.snapper.draft is not None
    qtbot.keyClick(w.viewer, Qt.Key.Key_Escape)
    assert core.snapper.draft is None and _hint(w)

    # the tool off: a saved dimension's tag dragged moves it (one undoable step), double-clicked types its value
    w.dimension_button.click()
    assert not core.dimension_mode and not core.hint
    start = w.viewer.tag_to_widget("dimension:distance_1")
    end = w.viewer.point_to_widget("axle", (-70, 0, 300))
    before = _assembly_text(root)
    w.viewer.drag_at((start.x(), start.y()), (end.x(), end.y()))
    qtbot.waitUntil(lambda: _assembly_text(root) != before, timeout=60000)
    qtbot.waitUntil(lambda: "distance_1" in core.annotations.drawn["dimensions"] and not core.annotations.moving,
                    timeout=60000)
    tag = next(t for t in core.annotations.tags if t["key"] == "dimension:distance_1")
    x, y = _screen(core, tag["at"])
    px, py = w.viewer._px(end)
    assert abs(x - px) <= 4 and abs(y - py) <= 4, ((x, y), (px, py))
    capture_window(w, w.viewer, evidence_dir / "dimension-dragged.png")
    w.undo()
    qtbot.waitUntil(lambda: _assembly_text(root) == before, timeout=60000)

    qtbot.waitUntil(lambda: w.viewer.tag_to_widget("dimension:axle_bore") is not None, timeout=10000)
    at = w.viewer.tag_to_widget("dimension:axle_bore")
    assert w.viewer.double_click_tag(*w.viewer._px(at))
    assert core.annotations.editing and core.annotations.editing["name"] == "axle_bore"
    for key in "13":
        qtbot.keyClick(w.viewer, key)
    capture_window(w, w.viewer, evidence_dir / "dimension-saved-edit.png")
    qtbot.keyClick(w.viewer, Qt.Key.Key_Return)
    assert core.annotations.editing is None
    assert sent == [("Set axle_bore to 13 mm: change the model so it holds", "set_dimension",
                     {"name": "axle_bore", "value": 13.0})]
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
    Dimension turns it on; hover outlines the face under the cursor; two real clicks give a distance that follows the
    mouse, a click places it and Enter adds it with its name; an angle placed with a press, drag and release, made
    variable from its right-click menu; a click on a tag selects it and Delete (the viewport's, the tree's, the menu's)
    deletes it, each undoable; D ends the tool."""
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

    # on: the Dimensions display comes on with it (else a new dimension is saved but never drawn), the viewport's
    # corner says what to pick; no bar takes room, so the model does not move
    height = w.viewer.height()
    qtbot.mouseClick(w.dimension_button, Qt.MouseButton.LeftButton)
    assert w.act_dimension.isChecked() and core.dimension_mode
    assert w.annotations_button.isChecked() and core.annotations.visible
    assert _hint(w) and w.viewer.height() == height
    qtbot.wait(200)
    capture_window(w, w.viewer, evidence_dir / "flow-1-tool-on.png")

    # hover on the plate's top: the face is outlined; a click picks it
    pt, top = _mouse_to(qtbot, w, "base_plate", _plane_faces(w, "base_plate", (0, 0, 1)))
    assert core.snapper.layer.drawn[:2] == ["hover-outline", "hover:face"]
    capture_window(w, w.viewer, evidence_dir / "flow-2-hover-face.png")
    hover = core.snapper.hover
    _move(qtbot, w, pt)
    assert core.snapper.hover == hover  # the same pixel snaps to the same thing
    _click(qtbot, w, pt)
    assert [p["topology"] for p in core.snapper.picks] == ["face"] and "pick a second" in core.hint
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
    draft = core.snapper.draft
    assert draft is not None and draft.kind == "distance" and draft.name == "distance_1" and draft.phase == "place"
    assert draft.dim["value"] == pytest.approx(46)
    # the mouse moves: the dimension follows with its value; a click sets it there
    beside = w.viewer.point_to_widget("knob", (60, 0, 6))
    qtbot.mouseMove(w.viewer, beside)
    qtbot.waitUntil(lambda: draft.place is not None and _draft_tag(core) is not None, timeout=5000)
    assert _draft_tag(core)["text"] == " 46 mm\ndistance_1 "
    capture_window(w, w.viewer, evidence_dir / "flow-3-distance-follows.png")
    qtbot.mouseClick(w.viewer, Qt.MouseButton.LeftButton, pos=beside)
    assert draft.phase == "edit" and draft.edit.selected
    capture_window(w, w.viewer, evidence_dir / "flow-3b-distance-placed.png")
    qtbot.keyClick(w.viewer, Qt.Key.Key_Return)
    qtbot.waitUntil(lambda: "distance_1" in core.annotations.drawn["dimensions"], timeout=60000)
    assert _dims(w)["distance_1"]["status"] == "ok" and _dims(w)["distance_1"]["target"] == pytest.approx(46)
    assert _tag(core, "dimension:distance_1") == " 46.0 ±0.01\ndistance_1 "  # its value over its name
    assert ", at=(" in next(x for x in _assembly_text(root).splitlines() if "distance_1" in x)
    qtbot.waitUntil(lambda: _hint(w), timeout=10000)
    assert w.viewer.height() == height

    # an angle between the plate's top and the bracket's upright, and the perpendicular constraint that holds
    _click(qtbot, w, _mouse_to(qtbot, w, "base_plate", [top])[0])
    pt, upright = _mouse_to(qtbot, w, "bracket", _plane_faces(w, "bracket", (1, 0, 0)))
    _click(qtbot, w, pt)
    draft = core.snapper.draft
    assert draft is not None and draft.kind == "angle" and draft.dim["value"] == pytest.approx(90)
    # placed with a press, drag and release (the camera does not turn); its menu makes it variable
    def eye():
        cam = core.view.Camera()
        return [round(v, 6) for v in (cam.Eye().X(), cam.Eye().Y(), cam.Eye().Z(), cam.Up().X(), cam.Up().Y())]

    camera = eye()
    start = w.viewer.point_to_widget("base_plate", (20, 20, 3))
    end = start + QPoint(40, -30)
    qtbot.mousePress(w.viewer, Qt.MouseButton.LeftButton, pos=start)
    for i in range(1, 6):
        qtbot.mouseMove(w.viewer, start + (end - start) * i / 5)
    qtbot.mouseRelease(w.viewer, Qt.MouseButton.LeftButton, pos=end)
    assert draft.phase == "edit" and eye() == camera
    menu = w.draft_menu(None)
    _menu_action(menu, "Variable").trigger()
    qtbot.keyClick(w.viewer, Qt.Key.Key_Return)
    qtbot.waitUntil(lambda: "angle_1" in core.annotations.drawn["dimensions"], timeout=60000)
    assert _tag(core, "dimension:angle_1") == " (90.0°)\nangle_1 "
    # constraints are the selection's (the bar under the pills), not the Dimension tool's
    assert "constraints" not in core.hint
    capture_window(w, w.viewer, evidence_dir / "flow-4-added.png")

    # D ends the tool; a click on a tag selects it (the pick colour, its tree row) and Delete deletes it
    w.act_dimension.trigger()
    assert not w.act_dimension.isChecked() and not core.dimension_mode and not core.hint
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
    _click(qtbot, w, QPoint(12, w.viewer.height() - 40))  # the view's corner, clear of everything drawn
    assert core.annotations.selected is None and w.viewer.selected_annotation is None

    # the tree's Delete key, and the menu's Delete
    w.select_annotation("dimension:angle_1")
    qtbot.keyClick(w.tree, Qt.Key.Key_Delete)
    qtbot.waitUntil(lambda: _gone(w, root, "angle_1"), timeout=60000)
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
    assert w.measure_bar.isVisible() and not core.hint  # its bar says what to pick, not the viewport's corner
    assert "Measure:" in w.measure_bar.label.text() and "nothing is saved" in w.measure_bar.label.text()
    assert not w.measure_bar.copy.isVisible()
    assert not w.annotations_button.isChecked()  # it saves nothing, so the Dimensions display stays as it was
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
    assert len(core.snapper.picks) == 2 and core.snapper.draft is None  # nothing to place: it saves nothing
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
    assert _hint(w) and not w.measure_bar.isVisible() and core.dimension_mode
    qtbot.mouseClick(w.measure_button, Qt.MouseButton.LeftButton)
    assert w.act_measure.isChecked() and not w.act_dimension.isChecked() and w.measuring
    assert w.measure_bar.isVisible() and not core.hint and core.dimension_mode

    # Mark up takes turns with it too: Mark up on ends Measure (and does not start Dimension); Measure on ends Mark up
    qtbot.mouseClick(w.markup_button, Qt.MouseButton.LeftButton)
    assert w.act_markup.isChecked() and core.markup_mode
    assert not w.act_measure.isChecked() and not w.act_dimension.isChecked() and not core.dimension_mode
    assert not w.measure_bar.isVisible() and not core.hint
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

"""Datums, dimensions and constraints in the window: drawn in the viewport on open, listed in the model tree's
REFERENCES, DIMENSIONS and CONSTRAINTS sections, carried along when a component moves, hidden by the view bar's toggle
(remembered) and in a diff."""

import shutil

import pytest

from gusset.app.capture import capture_window
from gusset.app.settings import app_settings
from tests.conftest import REPO
from tests.ui.helpers import open_window

pytestmark = pytest.mark.gl


@pytest.mark.pr_ui
def test_annotations_in_the_window(qtbot, tmp_path, evidence_dir):
    root = tmp_path / "swingarm"
    shutil.copytree(REPO / "examples" / "swingarm", root, ignore=shutil.ignore_patterns(".gusset", "exports"))
    app_settings().setValue("view/annotations", True)
    app_settings().setValue("view/references", True)
    w = open_window(qtbot, root, count=2)
    qtbot.waitUntil(lambda: bool(w.assembly and w.assembly.get("ok")), timeout=60000)
    core = w.viewer.core
    qtbot.waitUntil(lambda: bool(core.annotations.drawn["dimensions"]), timeout=10000)
    assert sorted(core.annotations.drawn["datums"]) == ["swingarm/axle", "swingarm/centre_plane", "swingarm/pivot"]
    assert core.annotations.drawn["dimensions"] == ["pivot_to_axle"]
    assert sorted(core.annotations.drawn["constraints"]) == ["axle_on_axis", "axle_parallel"]
    assert "420.0" in w.tree.dimension_text("dimension:pivot_to_axle")
    assert "holds" in w.tree.dimension_text("constraint:axle_parallel")
    assert "DATUM" in w.tree.dimension_text("datum:swingarm/pivot")
    assert w.tree.dims_root.text(0) == "REFERENCES  (3 datums)"
    assert w.tree.measures_root.text(0) == "DIMENSIONS  (1)" and w.tree.constraints_root.text(0) == "CONSTRAINTS  (2)"
    capture_window(w, w.viewer, evidence_dir / "annotations-window.png")

    # a component moved (a slider preview): everything is drawn again where it is now
    from OCP.gp import gp_Trsf, gp_Vec

    shown = len(core.annotations.ais)
    shift = gp_Trsf()
    shift.SetTranslation(gp_Vec(0, 0, 40))
    core.set_placements({"axle": shift.Multiplied(core.items["axle"].placement)})
    assert len(core.annotations.ais) == shown and core.annotations.drawn["dimensions"] == ["pivot_to_axle"]

    # Dimensions hides the dimensions and constraints (the datums stay: they are Reference's), remembered
    w.annotations_button.click()
    assert not w.annotations_button.isChecked() and core.annotations.datum_ais
    assert not core.annotations.drawn["dimensions"] and not core.annotations.drawn["constraints"]
    assert app_settings().value("view/annotations", type=bool) is False
    w.annotations_button.click()
    assert core.annotations.drawn["datums"] and core.annotations.drawn["dimensions"]
    # Reference hides the datums and the primary planes, remembered
    assert sorted(core.annotations.drawn["primary"]) == ["front", "origin", "right", "top"]
    w.references_button.click()
    assert not core.annotations.datum_ais and not core.annotations.drawn["primary"]
    assert core.annotations.drawn["dimensions"]
    assert app_settings().value("view/references", type=bool) is False
    w.references_button.click()
    assert core.annotations.drawn["datums"] and core.annotations.drawn["primary"]

    # a diff shows the change, not the dimensions
    core.diff_spec = {"mode": "overlay"}
    core._draw_annotations()
    assert not core.annotations.ais and not core.annotations.datum_ais
    core.diff_spec = None
    core._draw_annotations()
    assert core.annotations.drawn["constraints"]
    w.close()


def _tree_click(qtbot, w, row) -> None:
    """A real click on a model tree row."""
    from PySide6.QtCore import Qt

    w.tree.scrollToItem(row)
    # the rows settle a beat after a build (labels, heights): click where the row is now
    qtbot.waitUntil(lambda: w.tree.itemAt(w.tree.visualItemRect(row).center()) is row, timeout=5000)
    for _ in range(2):  # a synthetic click Windows drops now and then is clicked again, as a hand would
        pos = w.tree.visualItemRect(row).center()
        qtbot.mouseMove(w.tree.viewport(), pos)
        qtbot.mouseClick(w.tree.viewport(), Qt.MouseButton.LeftButton, pos=pos)
        try:
            qtbot.waitUntil(lambda: w.tree.currentItem() is row, timeout=1500)
            return
        except Exception:  # noqa: BLE001 - pytest-qt's TimeoutError: the click did not arrive
            continue


def _over_part(w, key):
    """A point (logical pixels) on one of ``key``'s lines where a part lies behind it (OCCT finds the part there), in
    the iso view or else the first standard view that has one."""
    core = w.viewer.core
    for view in ("iso", "front", "top", "right", "back", "left"):
        core.set_view(view)
        core.fit()
        pt, behind = _over_part_here(w, key)
        if pt is not None:
            return pt, behind
    return None, None


def _over_part_here(w, key):
    from PySide6.QtCore import QPoint

    core = w.viewer.core
    segments = core.annotations.segments.get(key) or []
    if key.startswith("joint:"):
        from OCP.gp import gp_Pnt

        from gusset.assembly.pose import joint_parts, mul

        j = next(j for j in core.glyph_joints if j["name"] == key.split(":", 1)[1])
        trsf = mul(core.items[j["a"]["instance"]].trsf(), joint_parts(j)[0])
        segments = [tuple(tuple(getattr(gp_Pnt(*p).Transformed(trsf), c)() for c in "XYZ") for p in seg)
                    for seg in core.glyph_segments[j["name"]]]
    r = w.viewer.devicePixelRatioF()
    for a, b in segments:
        for t in sorted((i / 40 for i in range(1, 40)), key=lambda t: abs(t - 0.5)):
            p = [a[i] + (b[i] - a[i]) * t for i in range(3)]
            x, y = core.view.Convert(*p)
            if not (20 < x < core.view.Window().Size()[0] - 160 and 20 < y < core.view.Window().Size()[1] - 20):
                continue
            core.context.MoveTo(x, y, core.view, False)
            behind = core.context.HasDetected() and core._name_of(core.context.DetectedInteractive())
            core.context.MoveTo(-10000, -10000, core.view, False)
            stable = all(core.mark_at(x + dx, y + dy) == key for dx in (-1, 0, 1) for dy in (-1, 0, 1))
            if behind and stable:
                return QPoint(round(x / r), round(y / r)), behind
    return None, None


def _hover(qtbot, w, pt, want) -> None:
    """The mouse onto ``pt`` (logical pixels), until the viewer's hover is ``want`` (a key, or None: no mark). On
    Windows QTest's synthetic moves can stop reaching the native OCCT viewport once the window's layout changes; the
    real cursor then moves there, as the user's does."""
    from PySide6.QtCore import QPoint
    from PySide6.QtGui import QCursor

    core = w.viewer.core
    qtbot.mouseMove(w.viewer, pt)
    if core.mark_hover == want:
        return
    qtbot.mouseMove(w.viewer, pt + QPoint(1, 0))  # Qt drops a move to where the cursor already is
    qtbot.mouseMove(w.viewer, pt)
    if core.mark_hover == want:
        return
    QCursor.setPos(w.viewer.mapToGlobal(pt + QPoint(1, 0)))  # a move of its own first: Windows merges quick moves
    qtbot.wait(50)
    QCursor.setPos(w.viewer.mapToGlobal(pt))
    try:
        qtbot.waitUntil(lambda: core.mark_hover == want, timeout=5000)
    except Exception as exc:  # noqa: BLE001 - say what the cursor found instead
        at = w.viewer._px(w.viewer.mapFromGlobal(QCursor.pos()))
        raise AssertionError(f"hover {core.mark_hover!r}, want {want!r}: the cursor at {at} (wanted "
                             f"{w.viewer._px(pt)}) finds {core.mark_at(*at)!r}") from exc


def _click(qtbot, w, pt, ctrl: bool = False) -> None:
    """A left click at ``pt`` (logical pixels) with the OS's own mouse where there is one (as a hand makes it), else
    Qt's."""
    from PySide6.QtCore import Qt

    from tests.ui.helpers import os_drag

    if ctrl or os_drag(qtbot, w.viewer, [(pt.x(), pt.y())]) is None:
        modifiers = Qt.KeyboardModifier.ControlModifier if ctrl else Qt.KeyboardModifier.NoModifier
        qtbot.mouseClick(w.viewer, Qt.MouseButton.LeftButton, modifiers, pos=pt)


def _bare_part(w):
    """A point (logical pixels) on a part with no datum, dimension or glyph over it."""
    from PySide6.QtCore import QPoint

    core = w.viewer.core
    r = w.viewer.devicePixelRatioF()
    width, height = core.view.Window().Size()
    for y in range(40, height - 40, 15):
        for x in range(40, width - 200, 15):
            if core.mark_at(x, y) is not None:
                continue
            core.context.MoveTo(x, y, core.view, False)
            found = core.context.HasDetected() and core._name_of(core.context.DetectedInteractive())
            core.context.MoveTo(-10000, -10000, core.view, False)
            if found and core.mark_at(x - 12, y) is None and core.mark_at(x + 12, y) is None:
                return QPoint(round(x / r), round(y / r))
    raise AssertionError("no part without a mark over it")


@pytest.mark.pr_ui
def test_select_and_hover_datums_dimensions_and_joints(qtbot, tmp_path, evidence_dir):
    """A click on a datum's, dimension's or joint's row in the model tree selects it as a click on a part's row does:
    drawn in the pick colour and in the agent's selection (its chip). In the viewport the one under the cursor lights
    up as a part does, and wins the hover and the click over the part behind it."""

    root = tmp_path / "swingarm"
    shutil.copytree(REPO / "examples" / "swingarm", root, ignore=shutil.ignore_patterns(".gusset", "exports"))
    app_settings().setValue("view/annotations", True)
    app_settings().setValue("view/references", True)
    w = open_window(qtbot, root, count=2)
    qtbot.waitUntil(lambda: bool(w.assembly and w.assembly.get("ok")), timeout=60000)
    core = w.viewer.core
    qtbot.waitUntil(lambda: bool(core.annotations.drawn["dimensions"]), timeout=10000)
    if not w.glyph_button.isChecked():
        w.glyph_button.click()
    assert "axle_spin" in core.glyphs
    core.set_view("iso")
    core.fit()

    from PySide6.QtWidgets import QToolButton

    def chips():
        return [c.text() for c in w.agent.chips.findChildren(QToolButton, "chip") if c.isVisible()]

    def chip_shown():  # laid out whole in the agent's message box, as the screenshots show it
        chip = w.agent.chips.findChild(QToolButton, "chip")
        return (chip is not None and chip.width() > 100
                and chip.visibleRegion().boundingRect().height() >= chip.sizeHint().height())

    def selected():
        return [r["id"] for r in w.controller.selection]

    # the model tree: a dimension, a joint and a datum, each selected (pick colour) and in the agent's selection
    for key, row, label in (
            ("dimension:pivot_to_axle", w.tree.dims_row("dimension:pivot_to_axle"), "dimension pivot_to_axle (420.0)"),
            ("joint:axle_spin", w.tree.joint_rows["axle_spin"], "joint axle_spin (revolute)"),
            ("datum:swingarm/pivot", w.tree.dims_row("datum:swingarm/pivot"), "swingarm · pivot")):
        _tree_click(qtbot, w, row)
        qtbot.waitUntil(lambda key=key: selected() == [key], timeout=5000)
        assert core.marks == [key] and w.tree.currentItem() is row
        assert [r["topology"] for r in w.controller.selection] == [key.split(":")[0]]
        assert w.agent.chip_refs == w.controller.selection
        qtbot.waitUntil(lambda: bool(chips()), timeout=5000)
        assert label in chips()[0]
        qtbot.waitUntil(chip_shown, timeout=5000)
        if key.startswith("joint:"):  # Show me its two components; the joint stays selected
            assert core.annotations.picked == [] and w.showing_me is not None
            assert core.show_me_state["keep"] == ["axle", "swingarm"]
        else:
            assert core.annotations.picked == [key] and w.showing_me is None  # the joint's Show me went
        qtbot.wait(500)  # the message box grows to take the chip with a short transition: the picture shows it done
        capture_window(w, w.viewer, evidence_dir / f"select-tree-{key.split(':')[0]}.png")
    ref = w.controller.selection[0]
    assert ref == {"id": "datum:swingarm/pivot", "component": "swingarm", "topology": "datum", "name": "pivot",
                   "kind": "axis", "ref": "swingarm/datum/pivot", "instance": True}
    w.viewer.clear_selection()
    assert selected() == [] and core.marks == [] and core.annotations.picked == []

    # the viewport: each one hovered and clicked where a part lies behind it
    for key in ("datum:swingarm/pivot", "dimension:pivot_to_axle", "joint:axle_spin"):
        pt, behind = _over_part(w, key)
        assert pt is not None, f"no point on {key} in front of a part"
        _hover(qtbot, w, pt, key)
        assert not core.context.HasDetected(), f"{behind} lit up behind {key}"
        if not key.startswith("joint:"):
            assert core.annotations.hovered == key
        capture_window(w, w.viewer, evidence_dir / f"hover-{key.split(':')[0]}-over-{behind}.png")
        _click(qtbot, w, pt)
        qtbot.waitUntil(lambda key=key: selected() == [key], timeout=5000)
        qtbot.waitUntil(chip_shown, timeout=5000)
        assert selected() == [key], f"the click on {key} picked {selected()} (the part behind: {behind})"
        assert w.tree.currentItem() is (w.tree.joint_rows["axle_spin"] if key.startswith("joint:")
                                        else w.tree.dims_row(key))
        capture_window(w, w.viewer, evidence_dir / f"click-{key.split(':')[0]}-over-{behind}.png")

    # a dimension's tag lights up too; off it, the part under the cursor lights up again
    tag = w.viewer.tag_to_widget("dimension:pivot_to_axle")
    _hover(qtbot, w, tag, "dimension:pivot_to_axle")
    capture_window(w, w.viewer, evidence_dir / "hover-dimension-tag.png")
    part = _bare_part(w)
    _hover(qtbot, w, part, None)
    assert core.annotations.hovered is None and core.context.HasDetected()

    # Ctrl adds a dimension to a part's selection; a plain click on the part leaves the part alone
    _click(qtbot, w, part)
    qtbot.waitUntil(lambda: bool(selected()) and ":" not in selected()[0], timeout=5000)
    assert selected() and all("/" in s and ":" not in s for s in selected())
    _click(qtbot, w, tag, ctrl=True)
    assert selected()[-1] == "dimension:pivot_to_axle" and len(selected()) == 2
    w.close()


def _menu_picture(w, menu, path) -> None:
    """The window with the open menu drawn where it pops up (a menu is a window of its own)."""
    from PIL import Image

    capture_window(w, w.viewer, path)
    shot = menu.grab()
    tmp = path.with_suffix(".menu.png")
    shot.save(str(tmp))
    r = w.devicePixelRatioF()
    at = menu.pos() - w.mapToGlobal(w.rect().topLeft())
    with Image.open(path) as base, Image.open(tmp) as top:
        scale = base.width / (w.width() * r)
        top = top.resize((round(top.width * scale), round(top.height * scale)))
        base = base.convert("RGB")
        base.paste(top, (round(at.x() * r * scale), round(at.y() * r * scale)))
        base.save(path)
    tmp.unlink()


@pytest.mark.pr_ui
def test_right_click_renames_or_deletes_a_datum_nothing_uses(qtbot, tmp_path, evidence_dir):
    """Right-click on a datum (its row, or on it in the viewport): Rename and Delete, each a shortcut to the agent
    (rename_datum, remove_datum), when no joint, dimension or constraint uses it; a datum in use says what uses it
    and offers neither."""
    from PySide6.QtWidgets import QMenu

    root = tmp_path / "swingarm"
    shutil.copytree(REPO / "examples" / "swingarm", root, ignore=shutil.ignore_patterns(".gusset", "exports"))
    app_settings().setValue("view/annotations", True)
    w = open_window(qtbot, root, count=2)
    qtbot.waitUntil(lambda: bool(w.assembly and w.assembly.get("ok")), timeout=60000)
    core = w.viewer.core
    qtbot.waitUntil(lambda: bool(core.annotations.drawn["dimensions"]), timeout=10000)
    sent = []
    w.send_shortcut = lambda title, tool, args, kind, *a, **k: sent.append((tool, args, kind)) or True

    def open_menu(row_key):
        row = w.tree.dims_row(row_key)
        w.tree.scrollToItem(row)
        pos = w.tree.visualItemRect(row).center()
        from PySide6.QtGui import QContextMenuEvent
        from PySide6.QtWidgets import QApplication

        QApplication.sendEvent(w.tree.viewport(), QContextMenuEvent(QContextMenuEvent.Reason.Mouse, pos,
                                                                    w.tree.viewport().mapToGlobal(pos)))
        return shown_menu()

    def shown_menu():
        qtbot.waitUntil(lambda: any(m.isVisible() for m in w.findChildren(QMenu, "annotationMenu")), timeout=3000)
        return next(m for m in w.findChildren(QMenu, "annotationMenu") if m.isVisible())

    def items(menu):
        return {a.text(): a.isEnabled() for a in menu.actions() if a.text()}

    # in use: what uses it, and no Rename or Delete
    menu = open_menu("datum:swingarm/pivot")
    assert items(menu) == {"Hide pivot": True, "Used by pivot_to_axle, axle_parallel": False, "Rename…": False,
                           "Delete": False}
    _menu_picture(w, menu, evidence_dir / "datum-menu-in-use.png")
    menu.close()
    w.delete_annotation("datum:swingarm/pivot")  # the Delete key: refused, says why
    assert sent == [] and "used by" in w.statusBar().currentMessage()

    # nothing uses it: Rename and Delete, each sent to the agent as its exact tool call
    menu = open_menu("datum:swingarm/centre_plane")
    assert items(menu) == {"Hide centre_plane": True, "Rename…": True, "Delete": True}
    _menu_picture(w, menu, evidence_dir / "datum-menu-unused.png")
    next(a for a in menu.actions() if a.text() == "Delete").trigger()
    menu.close()
    assert sent[-1] == ("remove_datum", {"part": "swingarm", "name": "centre_plane"}, "datum")
    assert w.rename_datum("datum:swingarm/centre_plane", "mid_plane")
    assert sent[-1] == ("rename_datum", {"part": "swingarm", "name": "centre_plane", "new_name": "mid_plane"},
                        "datum")

    # in the viewport: a right-click on its lines opens the same menu
    r = w.viewer.devicePixelRatioF()
    p, q = core.annotations.segments["datum:swingarm/centre_plane"][0]
    pts = [core.view.Convert(*(p[i] + (q[i] - p[i]) * t for i in range(3))) for t in (0.3, 0.5, 0.7)]
    x, y = next((round(px / r), round(py / r)) for px, py in pts
                if core.mark_at(px, py) == "datum:swingarm/centre_plane")
    assert w.viewer.right_click_at(x, y) == "datum:swingarm/centre_plane"
    menu = shown_menu()
    assert items(menu) == {"Hide centre_plane": True, "Rename…": True, "Delete": True}
    _menu_picture(w, menu, evidence_dir / "datum-menu-viewport.png")
    menu.close()
    w.close()


@pytest.fixture(autouse=True)
def _cursor_back():
    """The real cursor goes back where it was before a test moved it: the next tests find the desktop as it was."""
    from PySide6.QtGui import QCursor

    was = QCursor.pos()
    yield
    if QCursor.pos() != was:
        QCursor.setPos(was)


def _capture_with_menu(w, path) -> None:
    """The window, with the Reference ▾ menu drawn where it is open (a popup is its own window: grab it too)."""
    from PySide6.QtCore import QPoint
    from PySide6.QtGui import QPainter, QPixmap

    capture_window(w, w.viewer, path)
    menu = w.references_menu
    if menu.isVisible():
        shot = QPixmap(str(path))
        painter = QPainter(shot)
        painter.drawPixmap(w.mapFromGlobal(menu.mapToGlobal(QPoint(0, 0))), menu.grab())
        painter.end()
        shot.save(str(path))


@pytest.mark.pr_ui
def test_reference_menu_shows_each_kind(qtbot, tmp_path, evidence_dir):
    """The view bar's Reference ▾ menu shows or hides each kind of reference geometry on its own: the primary
    planes (and the origin), the user's planes, axes, points and lines, and the parts' datums; remembered. Its check
    boxes grey out while Reference is off, keeping their own state; a reference tool turns on the primary planes and the
    kind it adds."""
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtTest import QTest

    root = tmp_path / "swingarm"
    shutil.copytree(REPO / "examples" / "swingarm", root, ignore=shutil.ignore_patterns(".gusset", "exports"))
    with (root / "assembly.py").open("a", encoding="utf-8") as f:
        f.write('\n# reference geometry\nASSEMBLY.plane("plane_1", "front", near=60)\n'
                'ASSEMBLY.axis("axis_1", "top", near=(-120, 60))\n'
                'ASSEMBLY.point("point_1", "top", near=(-300, -60))\n'
                'ASSEMBLY.line("line_1", "top", near=((-60, -80), (-260, -80)))\n')
    app_settings().setValue("view/annotations", True)
    app_settings().setValue("view/references", True)
    for kind in ("primary", "planes", "axes", "points", "datums"):
        app_settings().setValue(f"view/references/{kind}", True)
    w = open_window(qtbot, root, count=2)
    try:
        qtbot.waitUntil(lambda: bool(w.assembly and w.assembly.get("ok")), timeout=60000)
        core = w.viewer.core
        ann = core.annotations
        qtbot.waitUntil(lambda: len(ann.drawn["references"]) == 4, timeout=10000)
        core.set_view("iso")
        core.fit()
        acts = w.reference_kind_actions
        assert list(acts) == ["primary", "planes", "axes", "points", "datums"]
        assert [a.defaultWidget().text() for a in w.references_menu.actions()] == [
            "Primary planes", "Planes", "Axes", "Points and lines", "Part datums"]
        assert all(a.isChecked() and a.isEnabled() for a in acts.values())
        assert not w.references_button.icon().isNull() and not w.annotations_button.icon().isNull()

        def drawn():
            return {"primary": sorted(ann.drawn["primary"]), "references": sorted(ann.drawn["references"]),
                    "datums": sorted(ann.drawn["datums"])}

        everything = drawn()
        assert everything == {"primary": ["front", "origin", "right", "top"],
                              "references": ["axis_1", "line_1", "plane_1", "point_1"],
                              "datums": ["swingarm/axle", "swingarm/centre_plane", "swingarm/pivot"]}
        menu = w.references_menu
        menu.popup(w.references_button.mapToGlobal(w.references_button.rect().bottomLeft()))
        qtbot.waitExposed(menu)
        _capture_with_menu(w, evidence_dir / "reference-kinds-all-on.png")

        # a real click on an item's row (past its name) turns it off, and the menu stays open for the next
        row = acts["primary"]
        pos = row.rect().center() + QPoint(row.width() // 3, 0)
        QTest.mouseMove(row, pos)
        QTest.mouseClick(row, Qt.MouseButton.LeftButton, pos=pos)
        assert not acts["primary"].isChecked() and menu.isVisible()
        assert drawn() == {**everything, "primary": []}
        assert app_settings().value("view/references/primary", type=bool) is False
        _capture_with_menu(w, evidence_dir / "reference-kinds-primary-off.png")
        acts["primary"].click()
        assert drawn() == everything

        hides = {"planes": ["plane_1"], "axes": ["axis_1"], "points": ["line_1", "point_1"]}
        for kind, names in hides.items():
            acts[kind].click()
            assert drawn() == {**everything, "references": [n for n in everything["references"] if n not in names]}
            # a hidden kind is not picked either (the tools pick what shows)
            from gusset.app.reference_tool import shown_references

            assert not {n for n, _ in shown_references(core)} & set(names)
            _capture_with_menu(w, evidence_dir / f"reference-kinds-{kind}-off.png")
            acts[kind].click()
        acts["datums"].click()
        assert drawn() == {**everything, "datums": []} and not ann.datum_ais
        _capture_with_menu(w, evidence_dir / "reference-kinds-datums-off.png")
        acts["datums"].click()
        assert drawn() == everything

        # Reference off: nothing drawn, every item greyed out and keeping its own state
        acts["planes"].click()
        w.references_button.click()
        assert drawn() == {"primary": [], "references": [], "datums": []}
        assert not any(a.isEnabled() for a in acts.values())
        assert [a.isChecked() for a in acts.values()] == [True, False, True, True, True]
        _capture_with_menu(w, evidence_dir / "reference-kinds-reference-off.png")
        menu.hide()
        w.references_button.click()
        assert all(a.isEnabled() for a in acts.values())
        assert drawn() == {**everything, "references": ["axis_1", "line_1", "point_1"]}

        # the Plane tool turns on what it needs: the primary planes (its first pick) and the planes it adds
        acts["primary"].click()
        w.set_reference_tool("plane")
        assert acts["primary"].isChecked() and acts["planes"].isChecked()
        assert drawn()["primary"] and "plane_1" in drawn()["references"]
        w.set_reference_tool(None)

        # a narrow window: pills drop their names (kept in their tooltips), the least used first, and the bar never
        # holds the window wider than asked
        bar = w.view_bar
        assert all(b.text() in b.toolTip() for b in bar.pills)
        named = Qt.ToolButtonStyle.ToolButtonTextBesideIcon
        for width in (1900, 1300, 1150):
            w.resize(width, w.height())
            qtbot.waitUntil(lambda width=width: w.width() == width, timeout=5000)
            qtbot.wait(50)
            dropped = [b.toolButtonStyle() != named for b in bar.order()]
            assert dropped == sorted(dropped, reverse=True)  # a prefix of the drop order
            assert bar.layout().sizeHint().width() <= bar.width() or all(dropped)
            if width == 1900:
                assert not any(dropped)
            if width == 1300:
                assert any(dropped) and w.references_button.toolButtonStyle() == named
                capture_window(w, w.viewer, evidence_dir / "view-bar-narrow.png")
    finally:
        for kind in ("primary", "planes", "axes", "points", "datums"):
            app_settings().setValue(f"view/references/{kind}", True)
        w.close()


@pytest.mark.pr_ui
def test_constraints_apart_symbols_and_what_they_relate(qtbot, tmp_path, evidence_dir):
    """The model tree lists REFERENCES, DIMENSIONS and CONSTRAINTS as three sections. In the viewport a constraint is a
    badge with no leader, an unnamed one (``parallel_1``) its symbol alone; a click on one (its badge or its row) lights
    what it relates. Reference lines are never dotted, a floating one included."""
    from OCP.AIS import AIS_Shape
    from OCP.Aspect import Aspect_TOL_DOT

    root = tmp_path / "swingarm"
    shutil.copytree(REPO / "examples" / "swingarm", root, ignore=shutil.ignore_patterns(".gusset", "exports"))
    with (root / "assembly.py").open("a") as f:
        f.write('ASSEMBLY.line("line_1", "top", near=((-150, -60), (-150, 60)))\n'
                'ASSEMBLY.constrain("parallel_1", "parallel", reference("line_1"), datum("swingarm", "pivot"))\n'
                'ASSEMBLY.constrain("coaxial_1", "coaxial", face("axle", 1), datum("swingarm", "axle"))\n')
    app_settings().setValue("view/annotations", True)
    app_settings().setValue("view/references", True)
    w = open_window(qtbot, root, count=2)
    qtbot.waitUntil(lambda: bool(w.assembly and w.assembly.get("ok")), timeout=60000)
    core = w.viewer.core
    ann = core.annotations
    qtbot.waitUntil(lambda: "parallel_1" in ann.drawn["constraints"], timeout=10000)
    line = next(r for r in w.assembly["annotations"]["references"] if r["name"] == "line_1")
    assert line["status"] == "free", line  # it floats: drawn solid all the same

    # three sections, each row in its own
    tree = w.tree
    assert tree.dims_root.text(0) == "REFERENCES  (1 reference · 3 datums)"
    assert tree.measures_root.text(0) == "DIMENSIONS  (1)"
    assert tree.constraints_root.text(0) == "CONSTRAINTS  (4)"

    def keys(section):
        return [section.child(i).data(0, 0x0100) for i in range(section.childCount())]

    assert keys(tree.measures_root) == ["dimension:pivot_to_axle"]
    assert sorted(keys(tree.constraints_root)) == ["constraint:axle_on_axis", "constraint:axle_parallel",
                                                   "constraint:coaxial_1", "constraint:parallel_1"]
    assert not any(k.startswith(("dimension:", "constraint:")) for k in keys(tree.dims_root))
    assert tree.dims_row("constraint:parallel_1").parent() is tree.constraints_root
    assert ">Parallel</b>" in tree.dimension_text("constraint:parallel_1")

    # the unnamed one's badge is its symbol alone, the named one's its symbol and name; no leaders
    tags = {t["key"]: t["text"].strip() for t in ann.tags}
    assert tags["constraint:parallel_1"] == "∥"
    assert tags["constraint:axle_parallel"] == "∥ axle_parallel"
    assert not any(k.startswith("constraint:") for k in ann.segments)
    # nothing is dotted: the floating line is solid
    dotted = [a for a in ann.ais + [a for _i, a in ann.datum_ais] if isinstance(a, AIS_Shape)
              and a.Attributes().WireAspect().Aspect().Type() == Aspect_TOL_DOT]
    assert not dotted
    core.set_view("iso")
    core.fit()
    capture_window(w, w.viewer, evidence_dir / "constraints-1-sections-and-symbols.png")

    # a click on the unnamed badge selects it and lights the line and the datum it relates
    pt = w.viewer.tag_to_widget("constraint:parallel_1")
    assert pt is not None
    _click(qtbot, w, pt)
    qtbot.waitUntil(lambda: core.marks == ["constraint:parallel_1"], timeout=5000)
    assert ann.related() == {"reference:line_1", "datum:swingarm/pivot"}
    assert tree.currentItem() is tree.dims_row("constraint:parallel_1")
    capture_window(w, w.viewer, evidence_dir / "constraints-2-click-lights-line-and-datum.png")

    # its row does the same for a constraint on a part's frame: the datum lit, the frame's point a dot
    _tree_click(qtbot, w, tree.dims_row("constraint:axle_on_axis"))
    qtbot.waitUntil(lambda: core.marks == ["constraint:axle_on_axis"], timeout=5000)
    assert ann.related() == {"datum:swingarm/axle"}
    assert ann.drawn["targets"] == ["axle/frame/axis"]
    capture_window(w, w.viewer, evidence_dir / "constraints-3-row-lights-datum-and-frame.png")
    # and on a part's face: the face tinted over its part
    _tree_click(qtbot, w, tree.dims_row("constraint:coaxial_1"))
    qtbot.waitUntil(lambda: core.marks == ["constraint:coaxial_1"], timeout=5000)
    assert ann.related() == {"datum:swingarm/axle"} and ann.drawn["targets"] == ["axle/face/1"]
    capture_window(w, w.viewer, evidence_dir / "constraints-4-row-lights-a-face.png")
    w.viewer.clear_selection()
    assert not ann.related() and not ann.drawn["targets"]
    w.close()

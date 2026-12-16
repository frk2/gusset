"""pytest-qt smoke tests of the main window (needs OpenGL for the viewport)."""

import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QAction, QColor, QKeySequence, QShortcut
from PySide6.QtWidgets import QDockWidget, QLabel, QToolBar, QToolButton

from gusset.app import look, theme
from gusset.app.capture import capture_window
from gusset.app.viewer import ViewerCore
from gusset.history import History
from tests.ui.helpers import Resizes, click_point, open_window

pytestmark = pytest.mark.gl


@pytest.mark.pr_ui
def test_single_part_project_connects_tree_selection_to_viewer(qtbot, plate_project, fake_cli):
    w = open_window(qtbot, plate_project, count=1)
    qtbot.waitUntil(lambda: "plate" in w.tree.instance_rows)
    w.tree.setCurrentItem(w.tree.instance_rows["plate"])
    assert [ref["id"] for ref in w.controller.selection] == ["plate/body"]
    assert "plate" in w.viewer.core.items
    assert "MACHINED" in w.process_panel.header.text()


@pytest.mark.pr_ui
def test_a_cli_status_after_close_starts_no_agent(qtbot, plate_project, fake_cli):
    """The CLI's status is checked in the background and can arrive after the window closed. It starts no agent then:
    a process started in a closed window outlived it, and Qt ended it in a later test ("QProcess already deleted")."""
    w = open_window(qtbot, plate_project, count=1)
    qtbot.waitUntil(lambda: w.session.status is not None and w.session.status.ok, timeout=20000)
    status = w.session.status
    w.close()
    assert not w.session.started and w._spare is None
    w.session._status_ready.emit((w.session.backend, status))  # the check started at open answers now
    qtbot.wait(200)  # the prewarm it schedules runs
    assert not w.session.started and w._spare is None


@pytest.mark.pr_ui
def test_window_shortcuts_run_from_real_key_presses(qtbot, plate_project, fake_cli):
    """Keys pressed in the active window run its shortcuts, as on a desktop: Qt matches a shortcut only in the active
    window, and open_window activates it (Xvfb has no window manager to). Each check counts the shortcut's own
    signal, so a widget's key handler that does the same thing (the viewport's Esc clears the selection too) cannot
    pass it."""
    w = open_window(qtbot, plate_project, count=1)
    assert w.isActiveWindow()
    ctrl_shift = Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier

    # Ctrl+Shift+K, a window action with no menu: the Components panel
    with qtbot.waitSignal(w.act_components.triggered, timeout=2000):
        qtbot.keyClick(w, Qt.Key.Key_K, ctrl_shift)
    qtbot.waitUntil(lambda: not w.components_dock.visibleRegion().isEmpty())

    # Ctrl+Shift+W, a view bar button's: Cosmetics off and on (a button's shortcut clicks it as a click looks, so
    # it toggles a moment later)
    w.viewer.setFocus()
    on = w.cosmetics_button.isChecked()
    with qtbot.waitSignal(w.cosmetics_button.toggled, timeout=2000):
        qtbot.keyClick(w.viewer, Qt.Key.Key_W, ctrl_shift)
    assert w.cosmetics_button.isChecked() is not on
    with qtbot.waitSignal(w.cosmetics_button.toggled, timeout=2000):
        qtbot.keyClick(w.viewer, Qt.Key.Key_W, ctrl_shift)
    assert w.cosmetics_button.isChecked() is on

    # D, a toolbar action's single key, in the viewport: the Dimension tool on and off
    with qtbot.waitSignal(w.act_dimension.triggered, timeout=2000):
        qtbot.keyClick(w.viewer, Qt.Key.Key_D)
    assert w.act_dimension.isChecked() and w.viewer.core.dimension_mode
    qtbot.keyClick(w.viewer, Qt.Key.Key_D)
    assert not w.act_dimension.isChecked() and not w.viewer.core.dimension_mode

    # Esc, the viewport's shortcut (window._escape): it clears the selection
    escape = [s for s in w.findChildren(QShortcut) if s.key() == QKeySequence(Qt.Key.Key_Escape)]
    assert len(escape) == 1
    w.viewer.select_body("plate")
    qtbot.waitUntil(lambda: bool(w.controller.selection), timeout=5000)
    with qtbot.waitSignal(escape[0].activated, timeout=2000):
        qtbot.keyClick(w.viewer, Qt.Key.Key_Escape)
    qtbot.waitUntil(lambda: not w.controller.selection, timeout=5000)


@pytest.mark.pr_ui
def test_a_click_on_empty_space_clears_a_pick_without_resizing_the_viewport(qtbot, plate_project, fake_cli,
                                                                            monkeypatch):
    """The selection row keeps its height with nothing selected (a hint in the bar's place): showing and hiding it
    resized the OCCT viewport under it, so a click on empty space after a pick moved the model 20 px and drew it
    three times as the GL window resized (218 ms on llvmpipe). The Dimension tool keeps the row too, blank. The first
    pick of a session no longer resizes it either: the Manufacturers tab started with both its tables, 68 px taller
    than after it first showed a part, and the bottom tabs took that height from the viewport."""
    w = open_window(qtbot, plate_project, count=1)
    redraws = []
    draw = ViewerCore.redraw
    monkeypatch.setattr(ViewerCore, "redraw", lambda core: (redraws.append(1), draw(core))[1])
    assert w.selection_row.isVisible() and w.selection_hint.isVisible() and not w.selection_bar.isVisible()
    qtbot.wait(300)  # the open's own layout settles
    size = w.viewer.size()
    makers = w.makers_panel.minimumSizeHint().height()
    resizes = Resizes()
    w.viewer.installEventFilter(resizes)
    w.viewer.setFocus()  # as the click that picks does (the window is active: a focus change repaints the viewport)
    w.viewer.select_body("plate")  # the session's first pick
    assert w.selection_bar.isVisible() and not w.selection_hint.isVisible()
    qtbot.wait(300)  # the pick's panels settle
    assert w.makers_panel.minimumSizeHint().height() == makers
    assert resizes.count == 0 and w.viewer.size() == size
    core, scale = w.viewer.core, w.viewer.devicePixelRatioF()
    empty = next(QPoint(int(w.viewer.width() * fx), int(w.viewer.height() * fy))
                 for fx, fy in ((0.5, 0.08), (0.08, 0.5), (0.5, 0.92), (0.3, 0.1))
                 if not core.part_at(w.viewer.width() * fx * scale, w.viewer.height() * fy * scale))
    redraws.clear()
    qtbot.mouseClick(w.viewer, Qt.MouseButton.LeftButton, pos=empty)
    qtbot.wait(300)  # the layout's posted requests run
    assert w.viewer.selection() == [] and w.controller.selection == []
    assert w.selection_row.isVisible() and w.selection_hint.isVisible() and not w.selection_bar.isVisible()
    assert resizes.count == 0 and w.viewer.size() == size
    assert redraws == []  # only the click's own frame (OCCT's), none from a resize or a repaint
    w.act_dimension.setChecked(True)  # the tool's hint is in the viewport's corner: the row stays, blank
    qtbot.wait(300)
    assert w.selection_row.isVisible() and not w.selection_hint.isVisible() and not w.selection_bar.isVisible()
    w.act_dimension.setChecked(False)
    qtbot.wait(300)
    assert w.selection_row.isVisible() and w.selection_hint.isVisible()
    assert resizes.count == 0 and w.viewer.size() == size
    w.viewer.removeEventFilter(resizes)


@pytest.mark.pr_ui
def test_a_viewport_resize_draws_the_model_once(qtbot, plate_project, fake_cli, monkeypatch):
    """A resize of the viewport, Qt's paint event after it and the window system's expose of the resized GL window
    (10 ms later on X11, at times over 100 ms) draw one frame between them, at the expose (``viewport.EXPOSE_WAIT`` at
    most), not three (about 250 ms each at 1600×1000 on llvmpipe)."""
    w = open_window(qtbot, plate_project, count=1)
    qtbot.wait(300)
    redraws = []
    draw = ViewerCore.redraw
    monkeypatch.setattr(ViewerCore, "redraw", lambda core: (redraws.append(1), draw(core))[1])
    for dw, dh in ((-80, -60), (80, 60)):
        size = w.viewer.size()
        redraws.clear()
        w.resize(w.width() + dw, w.height() + dh)
        qtbot.waitUntil(lambda s=size: w.viewer.size() != s, timeout=5000)
        qtbot.wait(300)  # the paint event and the expose come and go
        assert len(redraws) == 1, redraws


def test_layout_a_regions(qtbot, demo_project, evidence_dir, fake_cli):
    w = open_window(qtbot, demo_project)
    tree_area = w.dockWidgetArea(w.tree_dock)
    agent_area = w.dockWidgetArea(w.agent_dock)
    assert tree_area == Qt.DockWidgetArea.LeftDockWidgetArea
    assert agent_area == Qt.DockWidgetArea.RightDockWidgetArea
    # viewport above the process panel in the centre splitter; manufacturers, assembly checks and joints share its area
    assert w.center.widget(0).isAncestorOf(w.viewer)
    assert w.center.widget(1) is w.bottom_tabs
    assert w.bottom_tabs.indexOf(w.process_panel) == 0
    assert [w.bottom_tabs.tabText(i).split(" ✓")[0] for i in range(4)] == [
        "Process / DFM", "Manufacturers", "Assembly checks", "Joints"]
    assert w.viewer.geometry().width() > 300 and w.process_panel.height() > 60
    assert {d.windowTitle() for d in w.findChildren(QDockWidget)} == {"Model", "Agent", "Tasks", "Components", "BOM"}
    assert not w.agent_dock.visibleRegion().isEmpty()  # the agent panel shows; Tasks, Components, BOM are tabs beside it
    assert set(w.tabifiedDockWidgets(w.agent_dock)) == {w.tasks_dock, w.components_dock, w.bom_dock}
    capture_window(w, w.viewer, evidence_dir / "ui-layout.png")


def test_main_toolbar_and_menus(qtbot, demo_project, fake_cli):
    # A direct edit is undoable even though it is not an agent task.
    part = demo_project / "parts" / "bracket.py"
    before = part.read_bytes()
    after = before + b"\n# Clarify bracket setup\n"
    with History(demo_project).transaction("edit bracket & setup notes") as tx:
        tx.write(part, after)
    w = open_window(qtbot, demo_project)
    bar = w.findChild(QToolBar, "mainToolbar")
    labels = bar.findChildren(QLabel)
    assert [label.text() for label in labels if label.text()] == ["GUSSET"]
    assert any(label.pixmap() and not label.pixmap().isNull() for label in labels)
    assert [a.iconText() for a in bar.actions() if not a.isSeparator() and a.text()] == [
        "Open", "New project", "Regenerate", "Import STEP", "Undo", "Redo", "Dimension", "Measure", "Point", "Axis", "Plane", "Line", "Mark up", "Versions",
    ]
    assert w.act_dimension.isCheckable()
    # no Insert menu: everything it held is on the toolbar or in the Components panel
    assert [a.text() for a in w.menuBar().actions()] == ["&File", "&Edit", "&Settings", "&Help"]
    assert not any(w.tree.topLevelItem(i).text(0).startswith("HISTORY") for i in range(w.tree.topLevelItemCount()))
    assert not w.controller.tasks.tasks()

    def check_menu_icons(menu):
        for action in menu.actions():
            # an on/off item shows its check mark instead: Fusion draws a menu item's icon in place of its check box
            if not action.isSeparator() and not action.isCheckable():
                assert not action.icon().isNull(), action.text()
            if action.menu() is not None:
                check_menu_icons(action.menu())

    menus = {a.text(): a.menu() for a in w.menuBar().actions()}
    for menu in menus.values():
        check_menu_icons(menu)
    for setting in (w.act_dark, w.act_quick_dispatch, w.act_agents_ready):  # the on/off settings: check marks
        assert setting.isCheckable() and setting.icon().isNull(), setting.text()
    assert w.act_components in w.actions()  # Ctrl+Shift+K without a menu
    w.activateWindow()
    qtbot.waitUntil(w.isActiveWindow)
    qtbot.keyClick(w, Qt.Key.Key_K, Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier)
    qtbot.waitUntil(lambda: not w.components_dock.visibleRegion().isEmpty())

    undo = bar.widgetForAction(w.act_undo)
    redo = bar.widgetForAction(w.act_redo)
    assert (undo.text(), redo.text()) == ("Undo", "Redo")
    assert w.act_undo.text() == "Undo edit bracket && setup notes"
    assert undo.isEnabled() and not redo.isEnabled()
    qtbot.keyClick(w, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
    qtbot.waitUntil(redo.isEnabled, timeout=30000)
    assert part.read_bytes() == before and not undo.isEnabled()
    assert (undo.text(), redo.text()) == ("Undo", "Redo")
    assert w.act_redo.text() == "Redo edit bracket && setup notes"
    redo.click()
    qtbot.waitUntil(undo.isEnabled, timeout=30000)
    assert part.read_bytes() == after and not redo.isEnabled()

    # D turns the Dimension tool on and off (the window active, the viewport focused, as on a desktop)
    qtbot.waitUntil(lambda: bool(w.assembly and w.assembly.get("ok")), timeout=60000)
    w.viewer.setFocus()
    qtbot.keyClick(w.viewer, Qt.Key.Key_D)
    assert w.act_dimension.isChecked() and w.viewer.core.dimension_mode and w.viewer.core.hint
    qtbot.keyClick(w.viewer, Qt.Key.Key_D)
    assert not w.act_dimension.isChecked() and not w.viewer.core.dimension_mode and not w.viewer.core.hint
    # R the Measure tool (M is Mark up's): no two actions share a shortcut (Qt would run neither)
    keys = [a.shortcut().toString() for a in w.findChildren(QAction) if not a.shortcut().isEmpty()]
    assert len(keys) == len(set(keys)), sorted(keys)
    qtbot.keyClick(w.viewer, Qt.Key.Key_R)
    assert w.act_measure.isChecked() and w.viewer.core.dimension_mode and w.measure_bar.isVisible()
    qtbot.keyClick(w.viewer, Qt.Key.Key_R)
    assert not w.act_measure.isChecked() and not w.viewer.core.dimension_mode and not w.measure_bar.isVisible()


def test_tree_shows_provenance_tags(qtbot, demo_project, fake_cli, evidence_dir):
    w = open_window(qtbot, demo_project)
    expect = {"base_plate": "MACHINED", "bracket": "SHEET", "clevis": "CAST", "handle": "TUBE", "knob": "PRINTED",
              "shaft": "TURNED", "bearing": "BOUGHT", "screw_1": "BOUGHT"}
    for name, tag in expect.items():
        assert tag in w.tree.tag_of(name), name
    assert "catalog · 6000-2RS · order: McMaster &quot;6000-2RS&quot;" in w.tree.instance_text("bearing")
    # Unplaced parts share the Parts list without being added to the viewport.
    assert w.tree.rows["handle"].parent() is w.tree.parts_root
    assert "Not in assembly" in w.tree.tag_of("handle")
    assert "handle" not in w.viewer.core.items
    # opening the cast clevis shows it with its matte cast finish and its process
    w.tree.setCurrentItem(w.tree.rows["clevis"])
    assert "clevis" in w.viewer.core.items and w.process_panel.property("item") == "clevis"
    assert look.finish_name(w.items["clevis"]["provenance"]) == "cast_aluminum"
    assert "A356 · investment cast" in w.process_panel.toPlainText()
    w.viewer.clear_selection()  # the selection colour would hide its finish
    assert "clevis" in w.viewer.core.items
    w.viewer.core.fit_to(["clevis"])
    capture_window(w, w.viewer, evidence_dir / "ui-cast-clevis.png")


def test_face_selection_becomes_chips(qtbot, demo_project, evidence_dir, fake_cli):
    w = open_window(qtbot, demo_project)
    click_point(w, "base_plate", (25, 0, 8))
    assert [r["id"] for r in w.controller.selection] == ["base_plate/face/" + str(w.controller.selection[0]["index"])]
    assert w.tree.instance_rows["base_plate"].isSelected()
    ref = w.controller.selection[0]
    assert ref["topology"] == "face" and ref["geometry"]["type"] == "plane"
    assert ref["geometry"]["normal"] == [0.0, 0.0, 1.0] and ref["geometry"]["center"][2] == 8.0
    # Ctrl+click adds a second face on another part
    click_point(w, "shaft", (0, 0, 20), toggle=True)
    ids = [r["id"] for r in w.controller.selection]
    assert len(ids) == 2 and ids[1].startswith("shaft/face/")
    assert w.controller.selection[1]["geometry"]["type"] == "cylinder"
    assert w.agent.chips.isVisible() and w.agent.chip_layout.count() == 2
    assert "2 selected" in w.selection_label.text()
    # chips wrap into rows and stay fully visible even in a narrow agent panel
    w.agent.setFixedWidth(260)
    qtbot.wait(100)
    chips = [w.agent.chip_layout.itemAt(i).widget() for i in range(w.agent.chip_layout.count())]
    assert all(c.geometry().bottom() < w.agent.chips.height() for c in chips)
    assert len({c.geometry().top() for c in chips}) == 2  # two rows
    w.agent.setMinimumWidth(0)
    w.agent.setMaximumWidth(16777215)
    capture_window(w, w.viewer, evidence_dir / "ui-face-selection.png")
    # Ctrl+click again removes it
    click_point(w, "shaft", (0, 0, 20), toggle=True)
    assert len(w.controller.selection) == 1
    # a chip's ✕ removes it from what is sent
    w.agent.chipRemoved.emit(w.controller.selection[0]["id"])
    assert w.controller.selection == [] and w.agent.chip_layout.count() == 0


def test_body_and_edge_filters(qtbot, demo_project, fake_cli):
    w = open_window(qtbot, demo_project)
    w.filter_buttons["face"].setChecked(False)
    click_point(w, "base_plate", (25, 0, 8))
    assert [r["id"] for r in w.controller.selection] == ["base_plate/body"]
    assert w.controller.selection[0]["bbox"]["size"] == [80.0, 60.0, 8.0]
    w.filter_buttons["body"].setChecked(False)
    w.filter_buttons["edge"].setChecked(True)
    w.viewer.clear_selection()
    click_point(w, "base_plate", (0, -29.5, 8))  # middle of the top front edge (top of the 0.5 mm chamfer)
    sel = w.controller.selection
    assert len(sel) == 1 and sel[0]["topology"] == "edge" and sel[0]["geometry"]["type"] == "line"


def test_tree_click_selects_body(qtbot, demo_project, fake_cli):
    w = open_window(qtbot, demo_project)
    w.tree.setCurrentItem(w.tree.instance_rows["knob"])
    assert [r["id"] for r in w.controller.selection] == ["knob/body"]
    assert "knob" in w.process_panel.toPlainText() and "PRINTED" in w.process_panel.toPlainText()


@pytest.mark.pr_ui
def test_model_tree_section_and_full_row_selection(qtbot, demo_project, fake_cli):
    w = open_window(qtbot, demo_project)
    tree = w.tree
    viewport = tree.viewport()
    root = tree.joints_root
    row = tree.instance_rows["bracket"]

    position = tree.visualItemRect(row).center()
    qtbot.mouseMove(viewport, position)
    qtbot.mouseClick(viewport, Qt.MouseButton.LeftButton, pos=position)
    assert tree.currentItem() is row and row.isSelected()
    assert [r["id"] for r in w.controller.selection] == ["bracket/body"]

    # QWidget.grab includes the actual rich-text label, which used to obscure the highlight.
    snapshot = viewport.grab()
    image = snapshot.toImage()
    scale = snapshot.devicePixelRatio()

    def pixel(x, y):
        return image.pixelColor(round(x * scale), round(y * scale))

    rect = tree.visualItemRect(row)
    assert pixel(1, rect.center().y()) == QColor(theme.ACCENT)
    # Sample the transparent gap between thumbnail and text, clear of image edges at fractional scale.
    y = rect.center().y()
    assert pixel(rect.left() + tree.thumb_room - 3, y) == QColor(theme.ACCENT_SOFT)
    assert pixel(viewport.width() - 2, y) == QColor(theme.ACCENT_SOFT)

    heading = tree.visualItemRect(root)
    assert root.font(0).bold()
    assert tree.iconSize().height() < heading.height() <= 34
    assert all(not tree.topLevelItem(i).icon(0).isNull() for i in range(tree.topLevelItemCount()))
    assert pixel(viewport.width() - 2, heading.top() + 1) == QColor(theme.SURFACE_ALT)
    assert pixel(viewport.width() - 2, heading.center().y()) == QColor(theme.ACCENT_TINT)
    assert QColor(theme.ACCENT_SOFT) in [pixel(x, heading.center().y())
                                         for x in range(heading.left(), heading.left() + tree.iconSize().width())]
    # Both the arrow and the section icon toggle the branch without moving the selection.
    qtbot.mouseClick(viewport, Qt.MouseButton.LeftButton, pos=QPoint(9, heading.center().y()))
    assert not root.isExpanded() and tree.currentItem() is row
    qtbot.mouseClick(viewport, Qt.MouseButton.LeftButton, pos=QPoint(28, heading.center().y()))
    assert root.isExpanded()


def test_part_error_is_shown_not_crashing(qtbot, demo_project, fake_cli):
    (demo_project / "parts" / "zz_broken.py").write_text(
        "from build123d import *\nfrom gusset import made, Printed\n"
        "PART = made(by='homegrown', process=Printed(material='PLA'))\nresult = Box(1, 1, 1).nope()\n"
    )
    w = MainWindowWithBroken = open_window(qtbot, demo_project)  # noqa: F841
    qtbot.waitUntil(lambda: "zz_broken" in w.items, timeout=30000)
    assert not w.items["zz_broken"]["ok"]
    assert "AttributeError" in w.tree.tag_of("zz_broken") and "PRINTED" in w.tree.tag_of("zz_broken")
    assert "zz_broken" not in w.viewer.core.ais


def test_agent_panel_reports_missing_cli(qtbot, demo_project, monkeypatch):
    monkeypatch.setenv("GUSSET_CLAUDE", "no-such-claude-binary")
    w = open_window(qtbot, demo_project)
    qtbot.waitUntil(lambda: w.session.status is not None, timeout=20000)
    assert "not found" in w.agent.status.text()
    w.agent.input.setPlainText("hello")
    w.agent._on_send()
    qtbot.waitUntil(lambda: "not found" in w.agent.transcript_text("*"), timeout=5000)


def test_agent_panel_reports_signed_out(qtbot, demo_project, fake_cli, monkeypatch):
    monkeypatch.setenv("FAKE_CLAUDE_LOGGED_OUT", "1")
    w = open_window(qtbot, demo_project)
    qtbot.waitUntil(lambda: w.session.status is not None, timeout=20000)
    assert "not signed in" in w.agent.status.text()


@pytest.mark.pr_ui
def test_view_changes_glide_and_bars_fade_in(qtbot, demo_project, fake_cli, evidence_dir, monkeypatch):
    """With motion on, the view cube eases the camera to the same view the instant change gives,
    the selection bar and a bottom tab fade in, and no fade effect stays on a widget afterwards."""
    monkeypatch.setenv("GUSSET_REDUCED_MOTION", "0")
    w = open_window(qtbot, demo_project)
    view_buttons = {b.text() for b in w.view_bar.findChildren(QToolButton)}
    assert view_buttons.isdisjoint({"Fit", "ISO", "Front", "Top", "Right"})
    core = w.viewer.core
    start = core.camera()
    core.set_view("top", redraw=False)  # where Top lands, computed instantly
    want = core.camera()
    core.view.Camera().Copy(start)
    core.view.Redraw()

    def eye(c):
        e = c.Eye()
        return [round(e.X(), 3), round(e.Y(), 3), round(e.Z(), 3), round(c.Scale(), 3)]

    # In the initial isometric view, the middle of the Top face is above the cube's anchor.
    offset = core.cube.TransformPersistence().Offset2d()
    scale = w.viewer.devicePixelRatioF()
    top_face = QPoint(w.viewer.width() - round(offset.x() / scale),
                      round((offset.y() - 0.55 * core.cube.Size()) / scale))
    qtbot.mouseClick(w.viewer, Qt.MouseButton.LeftButton, pos=top_face)
    assert w.viewer.gliding and eye(core.view.Camera()) == eye(start)  # not there yet: it glides
    seen = []
    qtbot.waitUntil(lambda: seen.append(eye(core.view.Camera())) or not w.viewer.gliding, timeout=5000)
    assert eye(core.view.Camera()) == eye(want)
    assert len({tuple(s) for s in seen}) > 2  # passed through views in between
    # F still fits the viewport, and a press on the viewport stops that glide where it is.
    core.view.Camera().SetScale(want.Scale() / 2)
    qtbot.keyClick(w.viewer, Qt.Key.Key_F)
    assert w.viewer.gliding
    qtbot.mousePress(w.viewer, Qt.MouseButton.MiddleButton, pos=w.viewer.rect().center())
    assert not w.viewer.gliding
    qtbot.mouseRelease(w.viewer, Qt.MouseButton.MiddleButton, pos=w.viewer.rect().center())
    qtbot.keyClick(w.viewer, Qt.Key.Key_F)
    qtbot.waitUntil(lambda: not w.viewer.gliding, timeout=5000)
    assert core.camera().Scale() == pytest.approx(want.Scale())

    w.viewer.select_body("bracket")
    qtbot.waitUntil(w.selection_bar.isVisible, timeout=5000)
    assert w.selection_bar.graphicsEffect() is not None  # fading in
    qtbot.waitUntil(lambda: w.selection_bar.graphicsEffect() is None, timeout=3000)
    w.bottom_tabs.setCurrentWidget(w.joints_panel)
    assert w.joints_panel.graphicsEffect() is not None
    qtbot.waitUntil(lambda: w.joints_panel.graphicsEffect() is None, timeout=3000)
    capture_window(w, w.viewer, evidence_dir / "ui-theme-after-glide.png")


@pytest.mark.pr_ui
def test_a_history_refresh_after_a_tasks_sandbox_went_reads_the_project(qtbot, plate_project, fake_cli):
    """A history refresh queued while a task was previewed can run after its sandbox's files went (approve or reject
    on another thread): Undo then shows the project's step, and the refresh does not raise."""
    part = plate_project / "parts" / "plate.py"
    with History(plate_project).transaction("edit plate") as tx:
        tx.write(part, part.read_bytes() + b"\n# note\n")
    w = open_window(qtbot, plate_project, count=1)
    tasks = w.controller.tasks
    tid = tasks.start("look")["id"]
    sandbox = tasks.sandbox(tid)
    w.controller.set_preview(tid)
    assert w.controller.service is sandbox
    log = sandbox.history.log_path
    log.parent.mkdir(parents=True, exist_ok=True)
    log.write_text("{ the sandbox's files are going", encoding="utf-8")
    w._refresh_history()
    assert w.act_undo.isEnabled() and w.act_undo.text() == "Undo edit plate"


@pytest.mark.pr_ui
def test_interface_zoom_keys_resize_text_and_keep_camera(qtbot, plate_project, fake_cli, tmp_path, monkeypatch):
    from gusset.app.settings import app_settings
    from gusset.app.window import SETTING_ZOOM, MainWindow

    monkeypatch.setenv("GUSSET_SETTINGS", str(tmp_path / "zoom.ini"))
    w = open_window(qtbot, plate_project, count=1)
    ctrl = Qt.KeyboardModifier.ControlModifier
    camera = w.viewer.core.view.Camera().Scale()
    window_size = w.size()
    label = w.tree.instance_labels["plate"]
    size = label.font().pixelSize()
    assert size == theme.desktop_text_size()
    w.viewer.setFocus()
    qtbot.keyClick(w.viewer, Qt.Key.Key_Plus, ctrl | Qt.KeyboardModifier.ShiftModifier)
    assert w.interface_zoom == 110
    w.agent.input.setFocus()
    w.agent.input.setPlainText("Unsent")
    qtbot.keyClick(w.agent.input, Qt.Key.Key_Equal, ctrl)
    assert w.interface_zoom == 120
    assert w.agent.input.font().pixelSize() == label.font().pixelSize() > size
    qtbot.keyClick(w.agent.input, Qt.Key.Key_Minus, ctrl)
    assert w.interface_zoom == 110
    assert w.agent.input.toPlainText() == "Unsent"
    assert app_settings().value(SETTING_ZOOM, type=int) == 110
    other = MainWindow()
    qtbot.addWidget(other)
    assert other.interface_zoom == 110
    other.close()
    w.viewer.setFocus()
    for _ in range(10):
        qtbot.keyClick(w.viewer, Qt.Key.Key_Plus, ctrl)
    assert w.interface_zoom == 200
    qtbot.waitUntil(lambda: label.height() >= label.sizeHint().height())
    assert label.font().pixelSize() == 2 * size
    assert w.size() == window_size
    assert w.viewer.core.view.Camera().Scale() == pytest.approx(camera)
    qtbot.keyClick(w.viewer, Qt.Key.Key_0, ctrl)
    assert label.font().pixelSize() == size
    assert not app_settings().contains(SETTING_ZOOM)
    for _ in range(3):
        qtbot.keyClick(w.viewer, Qt.Key.Key_Minus, ctrl)
    assert w.interface_zoom == 80
    qtbot.keyClick(w.viewer, Qt.Key.Key_0, ctrl)
    assert w.interface_zoom == 100

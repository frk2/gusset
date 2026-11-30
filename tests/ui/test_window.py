"""pytest-qt smoke tests of the main window (needs OpenGL for the viewport)."""

import sys

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QApplication, QDockWidget, QToolButton

from gusset.app.capture import capture_window
from tests.ui.helpers import click_point, open_window

pytestmark = pytest.mark.gl


def test_layout_a_regions(qtbot, demo_project, evidence_dir, fake_cli):
    w = open_window(qtbot, demo_project)
    tree_area = w.dockWidgetArea(w.tree_dock)
    agent_area = w.dockWidgetArea(w.agent_dock)
    assert tree_area == Qt.DockWidgetArea.LeftDockWidgetArea
    assert agent_area == Qt.DockWidgetArea.RightDockWidgetArea
    # viewport above the process panel in the centre splitter; assembly checks and joints share its area
    assert w.center.widget(0).isAncestorOf(w.viewer)
    assert w.center.widget(1) is w.bottom_tabs
    assert w.bottom_tabs.indexOf(w.process_panel) == 0
    assert [w.bottom_tabs.tabText(i).split(" ✓")[0] for i in range(3)] == ["Process / DFM", "Assembly checks", "Joints"]
    assert w.viewer.geometry().width() > 300 and w.process_panel.height() > 60
    assert {d.windowTitle() for d in w.findChildren(QDockWidget)} == {"Model", "Agent", "Components"}
    assert not w.agent_dock.visibleRegion().isEmpty()  # the agent panel shows; Components is the tab beside it
    capture_window(w, w.viewer, evidence_dir / "ui-layout.png")


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="reads the X11 window's pixels")
def test_viewport_fills_the_viewer_after_resize(qtbot, demo_project, evidence_dir, fake_cli):
    """OCCT draws over the whole viewer, not at the native window's first size with black beside it.

    Reads the on-screen pixels of the viewer's own window (capture_window renders offscreen, which
    hides this), at the first layout and after the window grows.
    """
    w = open_window(qtbot, demo_project)

    def dark_share() -> float:
        w.viewer.core.view.Redraw()
        QApplication.processEvents()
        image = w.viewer.screen().grabWindow(w.viewer.winId()).toImage()
        step = max(1, min(image.width(), image.height()) // 40)
        dark = total = 0
        for y in range(0, image.height(), step):
            for x in range(0, image.width(), step):
                total += 1
                dark += QColor(image.pixel(x, y)).lightness() < 40
        return dark / total

    assert dark_share() < 0.02
    w.resize(w.width() + 400, w.height() + 300)
    qtbot.wait(300)
    share = dark_share()
    w.viewer.screen().grabWindow(w.winId()).save(str(evidence_dir / "ui-viewport-fills.png"))
    assert share < 0.02, f"{share:.0%} of the viewport is black"


def test_tree_shows_provenance_tags(qtbot, demo_project, fake_cli):
    w = open_window(qtbot, demo_project)
    expect = {"base_plate": "MACHINED", "bracket": "SHEET", "handle": "TUBE", "knob": "PRINTED", "shaft": "TURNED",
              "bearing_6000": "BOUGHT", "screw_m5x12": "BOUGHT"}
    for name, tag in expect.items():
        assert tag in w.tree.tag_of(name), name
    assert "catalog · 6000-2RS · order: McMaster &quot;6000-2RS&quot;" in w.tree.tag_of("bearing_6000")
    # parts that are not instanced (handle) sit in their own group and stay out of the assembly view
    assert w.tree.parts_root.childCount() == 4 and w.tree.components_root.childCount() == 2
    assert w.tree.loose_root.childCount() == 1 and "handle" in w.tree.loose and not w.tree.loose_root.isHidden()
    assert "handle" not in w.viewer.core.items


def test_face_selection_becomes_chips(qtbot, demo_project, evidence_dir, fake_cli):
    w = open_window(qtbot, demo_project)
    click_point(w, "base_plate", (25, 0, 8))
    assert [r["id"] for r in w.controller.selection] == ["base_plate/face/" + str(w.controller.selection[0]["index"])]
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
    w.tree.setCurrentItem(w.tree.rows["knob"])
    assert [r["id"] for r in w.controller.selection] == ["knob/body"]
    assert "knob" in w.process_panel.toPlainText() and "PRINTED" in w.process_panel.toPlainText()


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
    qtbot.waitUntil(lambda: "not found" in w.agent.transcript_text(), timeout=5000)


def test_agent_panel_reports_signed_out(qtbot, demo_project, fake_cli, monkeypatch):
    monkeypatch.setenv("FAKE_CLAUDE_LOGGED_OUT", "1")
    w = open_window(qtbot, demo_project)
    qtbot.waitUntil(lambda: w.session.status is not None, timeout=20000)
    assert "not signed in" in w.agent.status.text()


def test_view_changes_glide_and_bars_fade_in(qtbot, demo_project, fake_cli, evidence_dir, monkeypatch):
    """With motion on, a view button eases the camera to the same view the instant change gives,
    the selection bar and a bottom tab fade in, and no fade effect stays on a widget afterwards."""
    monkeypatch.setenv("GUSSET_REDUCED_MOTION", "0")
    w = open_window(qtbot, demo_project)
    core = w.viewer.core
    start = core.camera()
    core.set_view("top", redraw=False)  # where Top lands, computed instantly
    want = core.camera()
    core.view.Camera().Copy(start)
    core.view.Redraw()

    def eye(c):
        e = c.Eye()
        return [round(e.X(), 3), round(e.Y(), 3), round(e.Z(), 3), round(c.Scale(), 3)]

    w.findChild(QToolButton, "view_top").click()
    assert w.viewer.gliding and eye(core.view.Camera()) == eye(start)  # not there yet: it glides
    seen = []
    qtbot.waitUntil(lambda: seen.append(eye(core.view.Camera())) or not w.viewer.gliding, timeout=5000)
    assert eye(core.view.Camera()) == eye(want)
    assert len({tuple(s) for s in seen}) > 2  # passed through views in between
    # a press on the viewport stops a glide where it is
    w.findChild(QToolButton, "view_iso").click()
    qtbot.mouseMove(w.viewer, w.viewer.rect().center())
    qtbot.mousePress(w.viewer, Qt.MouseButton.MiddleButton, pos=w.viewer.rect().center())
    assert not w.viewer.gliding
    qtbot.mouseRelease(w.viewer, Qt.MouseButton.MiddleButton, pos=w.viewer.rect().center())

    w.viewer.select_body("bracket")
    qtbot.waitUntil(w.selection_row.isVisible, timeout=5000)
    assert w.selection_row.graphicsEffect() is not None  # fading in
    qtbot.waitUntil(lambda: w.selection_row.graphicsEffect() is None, timeout=3000)
    w.bottom_tabs.setCurrentWidget(w.joints_panel)
    assert w.joints_panel.graphicsEffect() is not None
    qtbot.waitUntil(lambda: w.joints_panel.graphicsEffect() is None, timeout=3000)
    capture_window(w, w.viewer, evidence_dir / "ui-theme-after-glide.png")

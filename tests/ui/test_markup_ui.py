"""Mark up in the window: the toolbar's pen draws freehand lines and loops in the live viewport (no dialog, no frozen
copy of the view, and no bar or panel beside it), numbered 1, 2, … in drawing order; the view holds still while there
are regions; a pill in the agent chat names them; Esc undoes the last region and, with none left, leaves Mark up; the
pill's ✕ and the Dimension tool leave it too; and the chat's Send picks what lies under each line and inside each loop
and sends the message, the regions and the picture to the agent."""

import math

import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication, QDialog, QFrame, QLineEdit, QToolBar, QToolButton

from gusset.app.capture import capture_window
from tests.conftest import read_log
from tests.ui.helpers import open_window, os_click, os_drag, os_key, wait_agents

pytestmark = pytest.mark.gl


def _eye(core):
    e = core.view.Camera().Eye()
    return round(e.X(), 6), round(e.Y(), 6), round(e.Z(), 6)


def _screen(w, path):
    """What the X server shows of the window: the viewport as OCCT drew it on screen, not a render of it."""
    QApplication.processEvents()
    geo = w.frameGeometry()
    w.screen().grabWindow(0, geo.x(), geo.y(), geo.width(), geo.height()).save(str(path))


def _pill(w):
    """The text of the agent chat's Mark up pill (None: no pill)."""
    pill = w.agent.markup_pill
    return pill.text().removeprefix("✎ ").removesuffix("  ✕") if pill is not None and pill.isVisibleTo(w.agent) else None


def _drag(qtbot, viewer, points):
    """A real left drag across the viewport (logical pixels)."""
    qtbot.mousePress(viewer, Qt.MouseButton.LeftButton, pos=QPoint(*points[0]))
    for p in points[1:]:
        qtbot.mouseMove(viewer, QPoint(*p))
    qtbot.mouseRelease(viewer, Qt.MouseButton.LeftButton, pos=QPoint(*points[-1]))


@pytest.mark.pr_ui
def test_markup_draws_with_a_pen_in_the_viewport(qtbot, demo_project, fake_cli, evidence_dir):
    w = open_window(qtbot, demo_project)
    qtbot.waitUntil(lambda: bool(w.assembly and w.assembly.get("ok")), timeout=60000)
    core = w.viewer.core
    bar = w.findChild(QToolBar, "mainToolbar")

    # Mark up and Versions are on the main toolbar, after Undo and Redo; the view bar no longer has them
    labels = [a.iconText() for a in bar.actions() if not a.isSeparator() and a.text()]
    after = labels[labels.index("Redo") + 1:]
    assert after[-2:] == ["Mark up", "Versions"]  # the Dimension tool's actions, when on the toolbar, come first
    assert not w.act_markup.icon().isNull() and not w.act_versions.icon().isNull()
    assert w.act_markup.isCheckable() and not w.act_versions.isEnabled()
    assert w.markup_button.parent() is bar and w.versions_button.parent() is bar
    assert w.markup_button not in w.view_bar.findChildren(type(w.markup_button))
    w.viewer.select_body("bracket")
    qtbot.waitUntil(w.act_versions.isEnabled, timeout=5000)
    w.resize(1480, 900)
    capture_window(w, w.viewer, evidence_dir / "markup-1-toolbar.png")

    # M turns the pen on in the viewport itself: no dialog opens, and no bar or panel takes room beside the view
    w.activateWindow()
    qtbot.waitUntil(w.isActiveWindow)
    w.viewer.setFocus()
    QApplication.processEvents()
    viewport = (w.viewer.mapTo(w, QPoint(0, 0)), w.viewer.size())
    qtbot.keyClick(w.viewer, Qt.Key.Key_M)
    QApplication.processEvents()
    assert w.act_markup.isChecked() and core.markup_mode
    assert w.viewer.cursor().shape() == Qt.CursorShape.CrossCursor
    assert not [d for d in QApplication.topLevelWidgets() if isinstance(d, QDialog) and d.isVisible()]
    assert (w.viewer.mapTo(w, QPoint(0, 0)), w.viewer.size()) == viewport, "something opened beside the viewport"
    assert not hasattr(w, "markup_bar") and not w.findChildren(QFrame, "markupBar")
    assert not w.findChildren(QLineEdit, "markupNote")  # no note field anywhere: the chat says what to change
    assert "Drag on the model to draw" in w.statusBar().currentMessage()
    assert not w.agent.markup_regions and _pill(w) is None  # no pill before a region
    capture_window(w, w.viewer, evidence_dir / "markup-2-on.png")

    # a real drag draws a pen line, numbered 1, in the 2D overlay over the model; the chat's pill names it
    eye = _eye(core)
    x, y = w.viewer.point_to_widget("bracket", (0, 0, 18)).toTuple()
    _drag(qtbot, w.viewer, [(x - 40 + 8 * i, y + (i % 3)) for i in range(11)])
    assert [m["label"] for m in core.markup.marks] == ["1"] and core.markup.marks[0]["kind"] == "pen"
    assert core.markup.structure is not None and core.markup.structure.IsDisplayed()
    assert _eye(core) == eye, "the drag drew instead of turning the view"
    assert "1 region" in w.statusBar().currentMessage() and "Esc undoes" in w.statusBar().currentMessage()
    assert _pill(w) == "Markup region 1"
    # a click is a slip of the hand, not a mark
    qtbot.mouseClick(w.viewer, Qt.MouseButton.LeftButton, pos=QPoint(x, y + 60))
    assert len(core.markup.marks) == 1

    # loop 2, drawn around a spot with the OS's own mouse where there is one (SendInput, XTest): the drag reaches the
    # viewport as a hand's does, through the window system; else Qt's events
    w.raise_()
    w.activateWindow()
    qtbot.waitUntil(w.isActiveWindow)
    arc = [(x + 10 + round(28 * math.cos(math.pi * (1.1 - i / 15))), y - 60 - round(20 * math.sin(math.pi * (1.1 - i / 15))))
           for i in range(34)]  # a little past where it started, as a hand closes a loop
    used = os_drag(qtbot, w.viewer, arc)
    if used is None:
        w.viewer.stroke_at(arc)
    (evidence_dir / "markup-input.txt").write_text(f"loop 2 and Send: {used or 'Qt synthetic events'}\n")
    assert [m["label"] for m in core.markup.marks] == ["1", "2"], used
    assert _pill(w) == "Markup regions 1, 2"
    assert core.markup.marks[1]["kind"] == "loop", core.markup.marks[1]
    r = w.viewer.devicePixelRatioF()
    bx, by = core.markup.marks[1]["points"][0]
    assert abs(bx - arc[0][0] * r) <= 3 * r and abs(by - arc[0][1] * r) <= 3 * r, (used, bx, by)
    assert _eye(core) == eye, "the drag drew instead of turning the view"

    # the view holds still while there are strokes: wheel, Fit and a pan do nothing
    w.viewer.fit()
    qtbot.mousePress(w.viewer, Qt.MouseButton.RightButton, pos=QPoint(x, y))
    qtbot.mouseMove(w.viewer, QPoint(x + 80, y + 40))
    qtbot.mouseRelease(w.viewer, Qt.MouseButton.RightButton, pos=QPoint(x + 80, y + 40))
    assert _eye(core) == eye
    w.agent.input.setPlainText("1: make this hole bigger; 2: round off this corner")
    capture_window(w, w.viewer, evidence_dir / "markup-in-viewport.png")
    _screen(w, evidence_dir / "markup-in-viewport-screen.png")
    # the marks are in the picture the agent gets, in the pen's solid ink: the line is drawn smoothed and 3 px wide, so
    # its full ink lies within a couple of pixels of a point the hand passed through (the edges are antialiased)
    png, _ratio = w.viewer.frame_png()
    frame = QImage.fromData(png, "PNG")

    def inked(px):
        return px.red() > 200 and px.red() > px.green() + 120 and px.blue() > px.green() + 60

    for mark in core.markup.marks:
        px_x, px_y = mark["points"][len(mark["points"]) // 2]
        near = [frame.pixelColor(round(px_x) + dx, round(px_y) + dy) for dx in range(-2, 3) for dy in range(-2, 3)]
        assert any(inked(px) for px in near), [px.name() for px in near]

    # a real Esc in the viewport undoes the last region, and the next one the one before: Mark up stays on, and with
    # no region left the view can move again
    w.raise_()
    w.activateWindow()
    qtbot.waitUntil(w.isActiveWindow)
    w.viewer.setFocus()
    keys = [os_key(qtbot, w.viewer, Qt.Key.Key_Escape)]
    assert [m["label"] for m in core.markup.marks] == ["1"] and _pill(w) == "Markup region 1"
    assert core.markup_mode and w.act_markup.isChecked() and "1 region" in w.statusBar().currentMessage()
    capture_window(w, w.viewer, evidence_dir / "markup-5-esc-undid-2.png")
    keys.append(os_key(qtbot, w.viewer, Qt.Key.Key_Escape))
    assert not core.markup.marks and _pill(w) is None
    assert core.markup_mode and w.act_markup.isChecked() and "Drag on the model to draw" in w.statusBar().currentMessage()
    w.viewer.set_view("top")
    qtbot.waitUntil(lambda: not w.viewer.gliding, timeout=5000)
    assert _eye(core) != eye

    # with nothing left to undo, Esc leaves Mark up
    keys.append(os_key(qtbot, w.viewer, Qt.Key.Key_Escape))
    assert not core.markup_mode and not w.act_markup.isChecked() and not core.markup.marks
    assert "Mark up" not in w.statusBar().currentMessage()
    assert w.viewer.cursor().shape() != Qt.CursorShape.CrossCursor
    capture_window(w, w.viewer, evidence_dir / "markup-6-esc-left.png")

    # Esc in the agent's message box (where Mark up puts the focus, to say what to change) does the same
    w.markup_button.click()
    assert core.markup_mode and w.agent.input.hasFocus()
    w.viewer.stroke_at([(x - 30, y), (x + 30, y)])
    w.viewer.stroke_at([(x - 30, y + 20), (x + 30, y + 20)])
    w.agent.input.setFocus()
    keys.append(os_key(qtbot, w.agent.input, Qt.Key.Key_Escape))
    assert [m["label"] for m in core.markup.marks] == ["1"] and core.markup_mode
    keys.append(os_key(qtbot, w.agent.input, Qt.Key.Key_Escape))
    assert not core.markup.marks and core.markup_mode
    keys.append(os_key(qtbot, w.agent.input, Qt.Key.Key_Escape))
    assert not core.markup_mode and not w.act_markup.isChecked() and not core.markup.structure.IsDisplayed()
    with open(evidence_dir / "markup-input.txt", "a") as f:
        f.write(f"Esc presses: {', '.join(keys)}\n")

    # M typed in the agent's message box is a letter, not Mark up
    w.agent.input.setFocus()
    qtbot.keyClicks(w.agent.input, "mm")
    assert not core.markup_mode
    w.agent.input.clear()

    # the Dimension tool and Mark up take turns with the viewport's clicks
    w.markup_button.click()
    assert core.markup_mode
    w.dimension_button.click()
    assert core.dimension_mode and not core.markup_mode and not w.act_markup.isChecked()
    w.markup_button.click()
    assert core.markup_mode and not core.dimension_mode

    # the pill's ✕ leaves Mark up and takes the regions with it
    w.viewer.stroke_at([(x - 30, y + 30), (x + 30, y + 30)])
    assert _pill(w) == "Markup region 1"
    w.agent.markup_pill.click()
    assert not core.markup_mode and not core.markup.marks and not w.act_markup.isChecked() and _pill(w) is None
    assert w.agent.input.toPlainText() == ""

    # a line, a loop and a message in the main agent chat go to the agent as a new request
    w.markup_button.click()
    assert core.markup_mode and w.agent.current == ""
    w.viewer.set_view("iso")
    qtbot.waitUntil(lambda: not w.viewer.gliding, timeout=5000)
    x, y = w.viewer.point_to_widget("bracket", (0, 0, 18)).toTuple()
    w.viewer.stroke_at([(x - 30 + 5 * i, y + (i % 2)) for i in range(13)])
    w.viewer.stroke_at([(x + 22 * math.cos(2.1 * math.pi * i / 30), y + 16 * math.sin(2.1 * math.pi * i / 30))
                        for i in range(31)])
    assert [m["kind"] for m in core.markup.marks] == ["pen", "loop"] and _pill(w) == "Markup regions 1, 2"
    # the pill sits before the selection's chips without covering them, its whole text shown; a chip taken away
    # (Esc cleared the selection) no longer paints
    assert not [c for c in w.agent.chips.findChildren(QToolButton, "chip") if c.isVisibleTo(w.agent)]
    w.viewer.select_body("bracket")
    QApplication.processEvents()
    pill = w.agent.markup_pill
    chips = [c for c in w.agent.chips.findChildren(QToolButton, "chip") if c.isVisibleTo(w.agent)]
    assert len(chips) == 1 and _pill(w) == "Markup regions 1, 2"
    assert all(pill.geometry().right() < c.geometry().left() or pill.geometry().top() > c.geometry().bottom()
               or c.geometry().top() > pill.geometry().bottom() for c in chips), (pill.geometry(), [c.geometry() for c in chips])
    assert pill.width() >= pill.sizeHint().width()
    w.agent.input.setPlainText("Make 2 bigger, and keep 1 where it is")
    capture_window(w, w.viewer, evidence_dir / "markup-3-before-send.png")
    if os_click(qtbot, w.agent.send_button) is None:
        qtbot.mouseClick(w.agent.send_button, Qt.MouseButton.LeftButton)
    assert not core.markup_mode and not w.act_markup.isChecked() and _pill(w) is None
    assert w.agent.input.toPlainText() == ""
    wait_agents(qtbot, w, 120000)
    prompt = read_log(fake_cli)[-1]["prompt"]
    assert prompt.startswith("Look at what I marked on the view. Make 2 bigger, and keep 1 where it is")
    assert "<gusset-markup>" in prompt
    assert "Region 1 (pen) -> [" in prompt and "bracket" in prompt.split("Region 1 (pen)")[1].split("Region 2")[0]
    assert "Region 2 (loop) -> [" in prompt and "bracket" in prompt.split("Region 2 (loop)")[1]
    # the transcript shows the message with the regions' pill
    qtbot.waitUntil(lambda: "[Markup regions 1, 2] Make 2 bigger" in w.agent.transcript.toPlainText(), timeout=5000)
    capture_window(w, w.viewer, evidence_dir / "markup-4-sent.png")
    w.close()

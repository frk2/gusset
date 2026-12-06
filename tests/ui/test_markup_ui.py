"""Mark up in the window: the toolbar's pen draws freehand lines and loops in the live viewport (no dialog, no frozen
copy of the view), the view holds still while there are marks, Esc, Cancel and the Dimension tool leave it, and Send
picks what lies under each line and inside each loop and sends the note, the marks and the picture to the agent."""

import math

import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication, QDialog, QToolBar

from gusset.app.capture import capture_window
from tests.conftest import read_log
from tests.ui.helpers import open_window, os_click, os_drag, wait_agents

pytestmark = pytest.mark.gl


def _eye(core):
    e = core.view.Camera().Eye()
    return round(e.X(), 6), round(e.Y(), 6), round(e.Z(), 6)


def _screen(w, path):
    """What the X server shows of the window: the viewport as OCCT drew it on screen, not a render of it."""
    QApplication.processEvents()
    geo = w.frameGeometry()
    w.screen().grabWindow(0, geo.x(), geo.y(), geo.width(), geo.height()).save(str(path))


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

    # M turns the pen on in the viewport itself: no dialog opens
    w.activateWindow()
    qtbot.waitUntil(w.isActiveWindow)
    w.viewer.setFocus()
    qtbot.keyClick(w.viewer, Qt.Key.Key_M)
    assert w.act_markup.isChecked() and core.markup_mode and w.markup_bar.isVisible()
    assert w.viewer.cursor().shape() == Qt.CursorShape.CrossCursor
    assert not [d for d in QApplication.topLevelWidgets() if isinstance(d, QDialog) and d.isVisible()]
    assert "Drag on the model to draw" in w.markup_bar.hint.text() and not w.markup_bar.undo.isEnabled()
    capture_window(w, w.viewer, evidence_dir / "markup-2-on.png")

    # a real drag draws a pen line, lettered A, in the 2D overlay over the model
    eye = _eye(core)
    x, y = w.viewer.point_to_widget("bracket", (0, 0, 18)).toTuple()
    _drag(qtbot, w.viewer, [(x - 40 + 8 * i, y + (i % 3)) for i in range(11)])
    assert [m["label"] for m in core.markup.marks] == ["A"] and core.markup.marks[0]["kind"] == "pen"
    assert core.markup.structure is not None and core.markup.structure.IsDisplayed()
    assert _eye(core) == eye, "the drag drew instead of turning the view"
    assert "1 mark" in w.markup_bar.hint.text() and w.markup_bar.undo.isEnabled()
    # a click is a slip of the hand, not a mark
    qtbot.mouseClick(w.viewer, Qt.MouseButton.LeftButton, pos=QPoint(x, y + 60))
    assert len(core.markup.marks) == 1

    # loop B, drawn around a spot with the OS's own mouse where there is one (SendInput, XTest): the drag reaches the
    # viewport as a hand's does, through the window system; else Qt's events
    w.raise_()
    w.activateWindow()
    qtbot.waitUntil(w.isActiveWindow)
    arc = [(x + 10 + round(28 * math.cos(math.pi * (1.1 - i / 15))), y - 60 - round(20 * math.sin(math.pi * (1.1 - i / 15))))
           for i in range(34)]  # a little past where it started, as a hand closes a loop
    used = os_drag(qtbot, w.viewer, arc)
    if used is None:
        w.viewer.stroke_at(arc)
    (evidence_dir / "markup-input.txt").write_text(f"loop B and Send: {used or 'Qt synthetic events'}\n")
    assert [m["label"] for m in core.markup.marks] == ["A", "B"], used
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
    w.markup_bar.note.setText("A: make this hole bigger; B: round off this corner")
    capture_window(w, w.viewer, evidence_dir / "markup-in-viewport.png")
    _screen(w, evidence_dir / "markup-in-viewport-screen.png")
    # the marks are in the picture the agent gets, in the pen's solid ink
    png, _ratio = w.viewer.frame_png()
    frame = QImage.fromData(png, "PNG")
    for mark in core.markup.marks:
        px_x, px_y = mark["points"][len(mark["points"]) // 2]
        px = frame.pixelColor(round(px_x), round(px_y))
        assert px.red() > 200 and px.red() > px.green() + 120 and px.blue() > px.green() + 60, px.name()

    # Undo stroke, then Clear: the view can move again
    w.markup_bar.undo.click()
    assert [m["label"] for m in core.markup.marks] == ["A"]
    w.markup_bar.clear.click()
    assert not core.markup.marks and not w.markup_bar.clear.isEnabled()
    w.viewer.set_view("top")
    qtbot.waitUntil(lambda: not w.viewer.gliding, timeout=5000)
    assert _eye(core) != eye

    # Esc leaves Mark up and takes the marks with it
    w.viewer.stroke_at([(x - 30, y), (x + 30, y)])
    qtbot.keyClick(w.viewer, Qt.Key.Key_Escape)
    assert not core.markup_mode and not core.markup.marks and not w.markup_bar.isVisible()
    assert not w.act_markup.isChecked() and not core.markup.structure.IsDisplayed()

    # M typed in the agent's message box is a letter, not Mark up
    w.agent.input.setFocus()
    qtbot.keyClicks(w.agent.input, "mm")
    assert not core.markup_mode
    w.agent.input.clear()

    # the Dimension tool and Mark up take turns with the viewport's clicks
    w.markup_button.click()
    assert core.markup_mode
    w.dimension_button.click()
    assert core.dimension_mode and not core.markup_mode and not w.markup_bar.isVisible()
    w.markup_button.click()
    assert core.markup_mode and not core.dimension_mode

    # Send with nothing marked and no note says so; a line, a loop and a note go to the agent as a new request
    w.markup_bar.send.click()
    assert core.markup_mode and "Draw on the model or write" in w.markup_bar.hint.text()
    w.viewer.set_view("iso")
    qtbot.waitUntil(lambda: not w.viewer.gliding, timeout=5000)
    x, y = w.viewer.point_to_widget("bracket", (0, 0, 18)).toTuple()
    w.viewer.stroke_at([(x - 30 + 5 * i, y + (i % 2)) for i in range(13)])
    w.viewer.stroke_at([(x + 22 * math.cos(2.1 * math.pi * i / 30), y + 16 * math.sin(2.1 * math.pi * i / 30))
                        for i in range(31)])
    assert [m["kind"] for m in core.markup.marks] == ["pen", "loop"]
    w.markup_bar.note.setText("Make this hole bigger")
    capture_window(w, w.viewer, evidence_dir / "markup-3-before-send.png")
    if os_click(qtbot, w.markup_bar.send) is None:
        qtbot.keyClick(w.markup_bar.note, Qt.Key.Key_Return)
    assert not core.markup_mode and not w.markup_bar.isVisible() and not w.act_markup.isChecked()
    wait_agents(qtbot, w, 120000)
    prompt = read_log(fake_cli)[-1]["prompt"]
    assert prompt.startswith("Look at what I marked on the view. Make this hole bigger") and "<gusset-markup>" in prompt
    assert 'A (pen): "" -> [' in prompt and "bracket" in prompt.split("A (pen)")[1].split("B (loop)")[0]
    assert 'B (loop): "" -> [' in prompt and "bracket" in prompt.split("B (loop)")[1]
    capture_window(w, w.viewer, evidence_dir / "markup-4-sent.png")
    w.close()

"""The Tasks tab's rows (widgets, no viewer): titles wrap to the panel, Diff and Revert to, a revert's own row."""

from pathlib import Path

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QPushButton


@pytest.fixture
def panel(qtbot):
    from gusset.app.task_panel import TasksPanel

    p = TasksPanel()
    qtbot.addWidget(p)
    p.resize(380, 700)
    p.show()
    qtbot.waitExposed(p)
    return p


def _task(n, status, step=None, created="2026-11-30T10:00:00-08:00", title="t"):
    return {"id": f"T-{n}", "n": n, "title": title, "status": status, "created": created, "step": step,
            "revisions": [{"rev": 1, "when": created, "parts": [{"name": "bracket", "status": "modified",
                                                                  "changes": []}],
                           "assembly": {}, "checks": {}, "images": {}}]}


def _click_row(qtbot, row, *, double=False):
    viewport = row.parentWidget()
    pos = row.title.mapTo(viewport, row.title.rect().center())
    qtbot.mouseClick(viewport, Qt.MouseButton.LeftButton, pos=pos)
    if double:
        # QTest's double-click sends only the second press, not the preceding click.
        qtbot.mouseDClick(viewport, Qt.MouseButton.LeftButton, pos=pos)


def _record_buttons(row):
    return {button.property("action"): button for button in row.findChildren(QPushButton, "taskReviewButton")
            if button.isVisibleTo(row)}


@pytest.mark.pr_ui
def test_records_expand_within_the_list(qtbot, panel, tmp_path: Path):
    tasks = [_task(2, "proposed", title="Widen cable hole"), _task(1, "applied", title="Add bracket")]
    tasks[0]["request"] = "Give the cable gland more room. " * 150
    panel.set_tasks(tasks, tmp_path)
    top, next_row = panel.row(0), panel.row(1)
    before = next_row.y()
    assert panel.detail is None

    _click_row(qtbot, top)
    qtbot.waitUntil(lambda: next_row.y() > before)
    detail = panel.detail
    assert detail is top.detail and "Give the cable gland more room." in detail.toPlainText()
    assert "Widen cable hole" not in detail.toPlainText()
    # A long record extends the list's scrollbar, rather than adding an inner scrollbar or clipping.
    assert detail.height() >= detail.document().size().height()
    qtbot.waitUntil(lambda: detail.verticalScrollBar().maximum() == 0 and panel.list.verticalScrollBar().maximum() > 0)
    old_height = detail.height()
    panel.resize(330, 700)
    qtbot.waitUntil(lambda: detail.height() > old_height)
    assert detail.horizontalScrollBar().maximum() == 0

    panel.set_tasks(tasks, tmp_path)
    assert panel.detail is panel.row(0).detail and panel.detail is not None
    _click_row(qtbot, panel.row(0))
    qtbot.waitUntil(lambda: panel.row(1).y() == before)
    assert panel.detail is None
    panel.set_tasks(tasks, tmp_path)
    assert panel.detail is None  # data refresh does not reopen a collapsed task

    panel.list.setCurrentRow(0)
    qtbot.keyClick(panel.list, Qt.Key.Key_Space)
    assert panel.detail is panel.row(0).detail and panel.detail is not None
    panel.select("T-1")
    assert panel.row(0).detail is None and "One undoable step" in panel.detail_text()
    panel.set_tasks(tasks, tmp_path / "other-project")
    assert panel.detail is None  # task IDs are only unique within a project


@pytest.mark.pr_ui
def test_rows_wrap_and_actions_only_appear_in_expanded_record(panel, tmp_path: Path):
    long = "Fillet every outside corner of the bracket, the bracket tab and the standoff at 2 mm " * 2
    tasks = [_task(3, "applied", 3, "2026-11-30T12:00:00-08:00", long), _task(2, "applied", 2), _task(1, "rejected")]
    history = [{"id": 2, "kind": "task", "applied": True, "files": []},
               {"id": 3, "kind": "task", "applied": True, "files": []}]
    panel.set_tasks(tasks, tmp_path, history=history)
    texts = [panel.row_text(i) for i in range(panel.list.count())]
    assert texts[0].startswith("T-3 · Fillet") and "Applied" in texts[0] and "bracket" in texts[0]
    top = panel.row(0)
    assert all(not _record_buttons(panel.row(i)) for i in range(panel.list.count()))
    # the long title wraps: its row is taller than one line and its label fits inside the row
    item = panel.list.item(0)
    assert top.title.height() >= top.title.heightForWidth(top.title.width()) - 1
    assert top.height() >= top.heightForWidth(top.width()) - 1 and top.height() > 2 * top.meta.height()
    assert panel.list.visualItemRect(item).size() == top.size()
    assert top.title.width() <= panel.list.viewport().width()
    panel.select("T-3")
    assert set(_record_buttons(top)) == {"taskdiff", "chat"}  # the newest step: nothing to revert to
    assert "Fillet" not in panel.detail_text()
    panel.select("T-1")
    assert set(_record_buttons(panel.row(2))) == {"taskdiff", "chat"}  # rejected
    panel.select("T-2")
    assert not _record_buttons(top)
    buttons = _record_buttons(panel.row(1))
    assert set(buttons) == {"taskdiff", "chat", "revert"} and buttons["revert"].isEnabled()
    # busy or a task waiting for review disables Revert to
    panel.set_busy(True)
    assert not buttons["revert"].isEnabled() and "agent is working" in buttons["revert"].toolTip()
    panel.set_busy(False)
    assert buttons["revert"].isEnabled()
    panel.set_tasks(tasks + [_task(4, "proposed", created="2026-11-30T14:00:00-08:00")], tmp_path)
    assert not _record_buttons(panel.row(2))["revert"].isEnabled()
    # clicks: the buttons ask for their action; the row says which parts to highlight
    got = []
    panel.actionRequested.connect(lambda a, t: got.append((a, t)))
    panel.partsClicked.connect(lambda i, names: got.append((i, names)))
    panel.set_tasks(tasks, tmp_path)
    buttons = _record_buttons(panel.row(1))
    buttons["revert"].click()
    buttons["taskdiff"].click()
    buttons["chat"].click()
    panel._picked(panel.list.item(1))
    assert got == [("revert", "T-2"), ("taskdiff", "T-2"), ("chat", "T-2"), ("T-2", ["bracket"])]


@pytest.mark.pr_ui
def test_a_revert_gets_its_own_row(qtbot, panel, tmp_path: Path):
    tasks = [_task(2, "reverted", 2, "2026-11-30T11:00:00-08:00"), _task(1, "applied", 1)]
    history = [{"id": 1, "kind": "task", "applied": True, "files": []},
               {"id": 2, "kind": "task", "applied": True, "files": []},
               {"id": 3, "kind": "revert", "applied": True, "when": "2026-11-30T12:00:00-08:00",
                "info": {"revert_to": "T-1", "step": 1}, "files": [{"path": "parts/bracket.py"}]}]
    panel.set_tasks(tasks, tmp_path, history=history)
    assert panel.row_text(0).startswith("↺ · Reverted to T-1") and "Reverted" in panel.row_text(1)
    _click_row(qtbot, panel.row(0))
    qtbot.waitUntil(lambda: "Files written back" in panel.detail_text())
    assert "parts/bracket.py" in panel.detail_text() and "Reverted to T-1" not in panel.detail_text()
    assert not _record_buttons(panel.row(0))
    with qtbot.assertNotEmitted(panel.actionRequested):
        _click_row(qtbot, panel.row(0), double=True)
    panel.select("T-2")
    assert "revert" in _record_buttons(panel.row(1))
    panel.select("T-1")
    assert "revert" not in _record_buttons(panel.row(2))  # T-1 is now the project


@pytest.mark.gl
def test_revert_to_in_the_app(qtbot, demo_project, evidence_dir):
    """Two applied tasks: clicking a row highlights its part; Revert to T-1 takes T-2 back as one undoable step,
    with a row of its own; Ctrl+Z brings T-2 back."""
    from PySide6.QtWidgets import QApplication

    from gusset.app.capture import capture_window
    from tests.ui.helpers import open_window

    w = open_window(qtbot, demo_project)
    w.resize(1600, 1000)
    tasks = w.controller.tasks
    bracket = demo_project / "parts" / "bracket.py"

    def task(title: str, request: str, find: str, replace: str) -> str:
        tasks.request = request
        sb = tasks.ensure_open()
        sb.edit_part("bracket", find=find, replace=replace)
        tasks.propose(title=title, changes=[{"part": "bracket", "what": "Increased the cable hole diameter",
                                            "why": "Gives the gland hardware clearance"}])
        tid = tasks.open_id
        tasks.apply(tid)
        return tid

    t1 = task("Bigger cable hole for an M8 gland", "Make the bracket's cable hole fit an M8 gland.",
              "sm.hole(8.5, at=(0, 18)", "sm.hole(10.5, at=(0, 18)")
    after_t1 = bracket.read_bytes()
    t2 = task("Even bigger cable hole for the gland's nut", "Widen the opening to give the nut more clearance.",
              "sm.hole(10.5, at=(0, 18)", "sm.hole(12.5, at=(0, 18)")
    qtbot.waitUntil(lambda: w.tasks_panel.list.count() == 2 and "Applied" in w.tasks_panel.row_text(1), timeout=10000)
    w.tasks_dock.show()
    w.tasks_dock.raise_()
    panel = w.tasks_panel
    assert not _record_buttons(panel.row(0)) and not _record_buttons(panel.row(1))

    # A click expands the row in place and highlights the bracket. A second click collapses it.
    assert panel.detail is None
    _click_row(qtbot, panel.row(0))
    assert w.viewer.core.show_me_state["keep"] == ["bracket"]  # its Show me: the rest see-through
    assert w.statusBar().currentMessage().startswith("T-2 · bracket")
    qtbot.waitUntil(lambda: panel.detail is not None and "Versions: bracket v2 → v3" in panel.detail_text())
    assert set(_record_buttons(panel.row(0))) == {"taskdiff", "chat"}
    assert "Even bigger cable hole" not in panel.detail_text()
    QApplication.processEvents()
    capture_window(w, w.viewer, evidence_dir / "tasks-list-expanded.png")
    _click_row(qtbot, panel.row(0))
    qtbot.waitUntil(lambda: panel.detail is None)
    QApplication.processEvents()
    capture_window(w, w.viewer, evidence_dir / "tasks-list-collapsed.png")

    # A double-click on T-1 opens that task even if another row's expanded record is above it.
    _click_row(qtbot, panel.row(0))
    qtbot.waitUntil(lambda: panel.row(0).detail is not None)
    QApplication.processEvents()
    _click_row(qtbot, panel.row(1), double=True)
    qtbot.waitUntil(lambda: w.agent.current == t1 and not w.agent_dock.visibleRegion().isEmpty())
    assert "Bigger cable hole for an M8 gland" in w.agent.transcript.toPlainText()
    capture_window(w, w.viewer, evidence_dir / "tasks-list-conversation.png")
    w.tasks_dock.raise_()

    # Revert to T-1 (the dialog says what it takes back)
    plan = tasks.revert_plan(t1)
    assert plan["tasks"] == [t2] and plan["files"] == ["parts/bracket.py"]
    w.revert_to_task(t1, confirm=False)
    qtbot.waitUntil(lambda: tasks.get(t2)["status"] == "reverted", timeout=60000)
    assert bracket.read_bytes() == after_t1
    # the revert's row shows once its step is recorded (Undo offers it), T-2's status once the revert returns
    qtbot.waitUntil(lambda: panel.list.count() == 3 and panel.row_text(0).startswith("↺ · Reverted to T-1")
                    and "Reverted" in panel.row_text(1) and "Applied" in panel.row_text(2), timeout=10000)
    panel.select(t2)
    assert "revert" in _record_buttons(panel.row(1))
    panel.select(t1)
    assert "revert" not in _record_buttons(panel.row(2))  # T-1 is the project now
    steps = w.controller.service.history.steps()
    assert steps[-1]["kind"] == "revert" and steps[-1]["title"] == f"Revert to {t1}: {tasks.get(t1)['title']}"
    QApplication.processEvents()
    capture_window(w, w.viewer, evidence_dir / "tasks-list-reverted.png")

    # the confirmation names what it takes back
    from PySide6.QtCore import QTimer

    def answer() -> None:
        box = w.revert_box
        assert "T-2" in box.informativeText() or "parts/bracket.py" in box.informativeText()
        box.grab().save(str(evidence_dir / "tasks-revert-dialog.png"))
        box.reject()

    w.undo()
    qtbot.waitUntil(lambda: tasks.get(t2)["status"] == "applied" and panel.list.count() == 2, timeout=60000)
    assert b"sm.hole(12.5" in bracket.read_bytes()
    panel.select(t1)
    QTimer.singleShot(300, answer)
    _record_buttons(panel.row(1))["revert"].click()
    assert tasks.get(t2)["status"] == "applied"  # cancelled: nothing changed


@pytest.mark.pr_ui
def test_rows_wait_until_the_tab_shows(qtbot, panel, tmp_path: Path):
    """Behind the Agent tab the rows are not built (a project's took a twentieth of a second as it opened); they are
    when the tab shows, or at once when something reads them."""
    panel.set_on_screen(False)  # what the window's dock says while another tab is in front
    panel.set_tasks([_task(2, "proposed", title="Widen cable hole"), _task(1, "applied")], tmp_path, select="T-1")
    assert panel._list.count() == 0 and panel.current_id() == "T-1"
    panel.set_on_screen(True)
    assert panel._list.count() == 2 and panel.current_id() == "T-1" and "Widen cable hole" in panel.row_text(0)
    panel.set_on_screen(False)
    panel.set_tasks([_task(3, "proposed", title="Thicker web"), *panel.tasks], tmp_path)
    assert panel._list.count() == 2
    assert "Thicker web" in panel.row_text(0) and panel.list.count() == 3  # read: built now

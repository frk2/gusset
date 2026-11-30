"""Agent tasks in the app: a request becomes a staged task with a report card in the chat and a row in the
Tasks tab; the user marks up the view to request changes, the agent revises the task, and Approve applies it
as one undoable step. Runs against the mock CLI (tests/fake_claude.py)."""

import pytest
from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QApplication

from gusset.app.capture import capture_window
from tests.conftest import read_log
from tests.ui.helpers import open_window, review_buttons

pytestmark = pytest.mark.gl


def run_turn(qtbot, w, text: str, timeout: int = 120000) -> None:
    w.agent.input.setPlainText(text)
    with qtbot.waitSignal(w.session.busyChanged, timeout=5000, check_params_cb=lambda b: b):
        w.agent._on_send()
    qtbot.waitUntil(lambda: not w.session.busy, timeout=timeout)


def task(w, tid="T-1"):
    return w.controller.tasks.get(tid)


def test_request_becomes_a_task_reviewed_marked_up_and_applied(qtbot, demo_project, fake_cli, evidence_dir):
    w = open_window(qtbot, demo_project)
    w.resize(1600, 1000)
    qtbot.waitUntil(lambda: w.session.status is not None and w.session.status.ok, timeout=20000)
    source = (demo_project / "parts" / "bracket.py").read_text()
    vol = w.items["bracket"]["metrics"]["volume"]

    # 1. the request: the edit is staged in T-1, proposed with a note, and nothing in the project changes
    run_turn(qtbot, w, "make the bracket's cable hole bigger for an M8 gland")
    qtbot.waitUntil(lambda: task(w)["status"] == "proposed" and bool(task(w)["revisions"][-1].get("images")), timeout=60000)
    log = read_log(fake_cli)[-1]
    assert [c["tool"] for c in log["tool_calls"]] == ["read_part", "edit_part", "dfm", "part_diff", "propose_task"]
    assert not any(c["is_error"] for c in log["tool_calls"])
    assert {"propose_task", "get_task", "view_markup", "part_diff", "versions"} <= set(log["tools"])
    assert "--plugin-dir" in log["argv"] and log["argv"][log["argv"].index("--tools") + 1] == "Skill"
    assert (demo_project / "parts" / "bracket.py").read_text() == source
    t = task(w)
    rev = t["revisions"][-1]
    assert t["title"] == "Bigger cable hole in the bracket" and rev["parts"][0]["name"] == "bracket"
    assert set(rev["images"]["bracket"]) == {"before", "after"}
    assert rev["checks"] == {"unmatched": [], "undescribed": [], "marks_open": [], "unexplained": [], "no_change": []}
    # the viewport previews the staged project; the banner says so
    assert w.controller.previewing and w.task_banner.isVisible()
    assert "Previewing T-1" in w.task_banner_label.text()
    assert w.items["bracket"]["metrics"]["volume"] < vol
    # the card in the chat and the row in the Tasks tab
    qtbot.waitUntil(lambda: "approve" in review_buttons(w.agent.transcript), timeout=5000)
    buttons = review_buttons(w.agent.transcript)
    assert [b.text() for b in sorted(buttons.values(), key=lambda b: (b.y(), b.x()))] == [
        "Approve", "Change", "Reject", "Diff", "Preview"]
    chat = w.agent.transcript.toPlainText()
    assert "T-1 · Bigger cable hole in the bracket" in chat and "Cable hole Ø8.5 → Ø10.5" in chat
    assert "before" in chat and "after" in chat and "nothing in the project has changed yet" in chat
    assert w.agent.transcript.document().toHtml().count("<img") >= 2
    assert w.tasks_panel.list.count() == 1 and "Proposed" in w.tasks_panel.list.item(0).text()
    capture_window(w, w.viewer, evidence_dir / "task-proposed.png")
    w.controller.set_preview(False)
    qtbot.mouseClick(buttons["preview"], Qt.MouseButton.LeftButton)
    assert w.controller.previewing
    w.tasks_dock.raise_()
    QApplication.processEvents()
    capture_window(w, w.viewer, evidence_dir / "task-tab.png")
    w.agent_dock.raise_()

    # 2. request changes: circle the cable hole on the frozen view and say what to change
    core = w.viewer.core
    x, y = core.project("bracket", (0, 0, 18))  # the hole's centre on the wall (wall-local y = 18)
    r = w.viewer.devicePixelRatioF()

    def draw() -> None:
        dlg = w.markup_dialog
        dlg.canvas.add_mark("circle", [(x - 30 * r, y - 30 * r), (x + 30 * r, y + 30 * r)], "bigger still, for the nut")
        dlg.note.setPlainText("The gland's nut needs more room.")
        dlg.grab().save(str(evidence_dir / "task-markup-dialog.png"))
        dlg.send.click()

    def open_markup() -> None:
        QTimer.singleShot(400, draw)
        qtbot.mouseClick(review_buttons(w.agent.transcript)["changes"], Qt.MouseButton.LeftButton)

    w.agent.input.clear()
    with qtbot.waitSignal(w.session.busyChanged, timeout=30000, check_params_cb=lambda b: b):
        open_markup()
    qtbot.waitUntil(lambda: not w.session.busy, timeout=120000)
    qtbot.waitUntil(lambda: task(w)["status"] == "proposed" and len(task(w)["revisions"]) == 2, timeout=60000)
    t = task(w)
    fb = t["revisions"][0]["feedback"]
    assert fb["note"] == "The gland's nut needs more room." and fb["image"] == "r1-markup.png"
    (mark,) = fb["marks"]
    assert mark["label"] == "A" and mark["note"] == "bigger still, for the nut"
    assert any(ref["component"] == "bracket" for ref in mark["refs"]), mark["refs"]
    log = read_log(fake_cli)[-1]
    assert log["prompt"].startswith("Changes requested on task T-1 (rev 1).") and "<gusset-markup" in log["prompt"]
    assert [c["tool"] for c in log["tool_calls"]] == ["get_task", "view_markup", "edit_part", "propose_task"]
    rev2 = t["revisions"][1]
    assert rev2["parts"][0]["changes"][0]["mark"] == "A" and rev2["checks"]["marks_open"] == []
    qtbot.waitUntil(lambda: "revised as rev 2 below" in w.agent.transcript.toPlainText(), timeout=5000)
    text = lambda: w.agent.transcript.toPlainText()  # noqa: E731
    # after the turn the card sits below the agent's reply, with its review buttons
    qtbot.waitUntil(lambda: "approve" in review_buttons(w.agent.transcript)
                    and text().index("Revised T-1 as rev 2") < text().rindex("T-1 · Bigger cable hole"), timeout=10000)
    capture_window(w, w.viewer, evidence_dir / "task-rev2.png")

    # 3. approve: one history step in the project, the preview ends, the Tasks tab says Applied
    qtbot.mouseClick(review_buttons(w.agent.transcript)["approve"], Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: task(w)["status"] == "applied", timeout=60000)
    qtbot.waitUntil(lambda: not w.controller.previewing and not w.task_banner.isVisible(), timeout=10000)
    assert "sm.hole(12.5, at=(0, 18)" in (demo_project / "parts" / "bracket.py").read_text()
    steps = w.controller.service.history.steps()
    assert steps[-1]["title"] == "T-1: Bigger cable hole in the bracket" and steps[-1]["kind"] == "task"
    qtbot.waitUntil(lambda: w.items["bracket"]["metrics"]["volume"] < vol, timeout=30000)
    qtbot.waitUntil(lambda: "Applied" in w.tasks_panel.list.item(0).text(), timeout=5000)
    capture_window(w, w.viewer, evidence_dir / "task-applied.png")

    # 4. undo takes the whole task back; the Tasks tab follows
    w.undo()
    qtbot.waitUntil(lambda: task(w)["status"] == "undone", timeout=60000)
    assert (demo_project / "parts" / "bracket.py").read_text() == source
    qtbot.waitUntil(lambda: "Undone" in w.tasks_panel.list.item(0).text(), timeout=5000)


def test_reject_leaves_the_project_alone(qtbot, demo_project, fake_cli):
    w = open_window(qtbot, demo_project)
    qtbot.waitUntil(lambda: w.session.status is not None and w.session.status.ok, timeout=20000)
    source = (demo_project / "parts" / "bracket.py").read_text()
    run_turn(qtbot, w, "make the bracket's cable hole bigger")
    qtbot.waitUntil(lambda: task(w)["status"] == "proposed", timeout=60000)
    qtbot.waitUntil(lambda: "reject" in review_buttons(w.agent.transcript), timeout=5000)
    qtbot.mouseClick(review_buttons(w.agent.transcript)["reject"], Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: task(w)["status"] == "rejected", timeout=30000)
    qtbot.waitUntil(lambda: not w.controller.previewing, timeout=10000)
    assert (demo_project / "parts" / "bracket.py").read_text() == source
    assert not (demo_project / ".gusset" / "staging" / "tasks" / "T-1").exists()
    assert w.controller.service is w.controller.project_service
    qtbot.waitUntil(lambda: "Rejected" in w.agent.transcript.toPlainText(), timeout=5000)

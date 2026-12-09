"""Agent tasks in the app: a request becomes a staged task with a report card in the chat and a row in the
Tasks tab; the user marks up the view to request changes, the agent revises the task, and Approve applies it
as one undoable step. Runs against the mock CLI (tests/fake_claude.py)."""

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from gusset.app.capture import capture_window
from tests.conftest import read_log
from tests.ui.helpers import chat_text, open_window, os_click, os_drag, review_buttons, wait_agents

pytestmark = pytest.mark.gl


def run_turn(qtbot, w, text: str, timeout: int = 120000) -> None:
    w.agent.input.setPlainText(text)
    w.agent._on_send()
    qtbot.waitUntil(lambda: w.agents_idle(), timeout=timeout)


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
    dispatcher, log = read_log(fake_cli)[-2:]
    # the main agent handed the request to T-1's agent, which got the user's message and the brief
    assert dispatcher["agent"] == "dispatcher" and [c["tool"] for c in dispatcher["tool_calls"]] == ["start_task"]
    assert "edit_part" not in dispatcher["tools"] and "start_task" in dispatcher["tools"]
    # a task agent started ahead of the task (Keep agents ready) took it: Gusset routes its calls to T-1
    assert w.controller.agent_alias.get(log["agent"], log["agent"]) == "T-1"
    assert log["prompt"].startswith("make the bracket's cable hole bigger")
    assert "<gusset-brief>" in log["prompt"] and "start_task" not in log["tools"]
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
    # the card in the chat and the row in Tasks
    qtbot.waitUntil(lambda: "approve" in review_buttons(w.agent), timeout=5000)
    # Approve, Reject and Diff are on the review bar pinned over the conversation; the card has no buttons and there
    # is no Preview (the banner has no toggle either)
    assert [b.text() for b in review_buttons(w.agent.review_bar).values()] == ["Approve", "Reject", "Diff"]
    assert not review_buttons(w.agent.transcript)
    assert not hasattr(w, "task_preview_button")
    assert "Proposed · rev 1" in w.agent.review_status.text()
    # previewing T-1 shows its conversation, the brief task card at the top
    assert w.agent.current == "T-1" and "Started T-1" in w.agent.transcript_text("")
    chat = chat_text(w)
    assert "T-1 · Bigger cable hole in the bracket" in chat and "Sheet metal · 5052-H32 · OSH Cut" in chat
    assert "Nothing in the project has changed yet" in chat and "before" not in w.agent.transcript.toPlainText()
    assert rev["images"]["bracket"]["after"] in w.agent.transcript.document().toHtml()
    assert w.tasks_panel.list.count() == 1 and "Proposed" in w.tasks_panel.row_text(0)
    capture_window(w, w.viewer, evidence_dir / "task-proposed.png")
    # ‹ Main agent shows the project again; opening T-1's conversation previews it again
    qtbot.mouseClick(w.agent.back, Qt.MouseButton.LeftButton)
    assert w.agent.current == "" and not w.controller.previewing and "T-1</b> is open" in w.task_banner_label.text()
    w.open_conversation("T-1")
    assert w.controller.previewing and w.controller.preview_id == "T-1"
    w.tasks_dock.raise_()
    QApplication.processEvents()
    capture_window(w, w.viewer, evidence_dir / "task-tab.png")
    w.agent_dock.raise_()

    # 2. request changes: with T-1's conversation shown, the toolbar's Mark up draws on the cable hole right in the
    # viewport, and the chat (where a pill names the region) says what to change
    core = w.viewer.core
    w.open_conversation("T-1")
    w.markup_button.click()
    qtbot.waitUntil(lambda: w.markup_bar.isVisible() and core.markup_mode, timeout=10000)
    assert "T-1" in w.markup_bar.title.text() and w.act_markup.isChecked() and w.agent.current == "T-1"
    x, y = w.viewer.point_to_widget("bracket", (0, 0, 18)).toTuple()  # the hole's centre on the wall (wall-local y = 18)
    w.raise_()
    w.activateWindow()
    qtbot.waitUntil(w.isActiveWindow)
    stroke = [(x - 30 + 4 * i, y + 8 - (i % 5)) for i in range(16)]
    if os_drag(qtbot, w.viewer, stroke) is None:  # the OS's mouse where there is one (SendInput, XTest)
        w.viewer.stroke_at(stroke)
    assert [m["label"] for m in core.markup.marks] == ["1"] and "1 region" in w.markup_bar.hint.text()
    assert w.agent.markup_pill is not None and "Markup region 1" in w.agent.markup_pill.text()
    w.agent.input.setPlainText("The gland's nut needs more room at 1.")
    capture_window(w, w.viewer, evidence_dir / "task-markup.png")
    if os_click(qtbot, w.agent.send_button) is None:
        qtbot.mouseClick(w.agent.send_button, Qt.MouseButton.LeftButton)
    assert not w.markup_bar.isVisible() and not core.markup_mode and not core.markup.marks
    assert not w.act_markup.isChecked() and w.agent.markup_pill is None
    wait_agents(qtbot, w, 120000)
    qtbot.waitUntil(lambda: task(w)["status"] == "proposed" and len(task(w)["revisions"]) == 2, timeout=60000)
    t = task(w)
    fb = t["revisions"][0]["feedback"]
    assert fb["note"] == "The gland's nut needs more room at 1." and fb["image"] == "r1-markup.png"
    (mark,) = fb["marks"]
    assert mark["label"] == "1" and mark["kind"] == "pen"
    assert any(ref["component"] == "bracket" for ref in mark["refs"]), mark["refs"]
    log = read_log(fake_cli)[-1]
    assert log["prompt"].startswith("Changes requested on task T-1 (rev 1).") and "<gusset-markup" in log["prompt"]
    assert [c["tool"] for c in log["tool_calls"]] == ["get_task", "view_markup", "edit_part", "propose_task"]
    rev2 = t["revisions"][1]
    assert rev2["parts"][0]["changes"][0]["mark"] == "1" and rev2["checks"]["marks_open"] == []
    # after the turn the task card shows rev 2, with its review buttons
    qtbot.waitUntil(lambda: "approve" in review_buttons(w.agent)
                    and "Proposed · rev 2" in w.agent.transcript.toPlainText(), timeout=10000)
    assert w.agent.current == "T-1" and not w.agent_dock.visibleRegion().isEmpty()
    capture_window(w, w.viewer, evidence_dir / "task-rev2.png")

    # 3. approve: one history step, the preview and task conversation close, the Agent tab shows the main agent
    qtbot.mouseClick(review_buttons(w.agent)["approve"], Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: task(w)["status"] == "applied", timeout=60000)
    qtbot.waitUntil(lambda: not w.controller.previewing and not w.task_banner.isVisible(), timeout=10000)
    qtbot.waitUntil(lambda: w.agent.current == "" and not w.agent_dock.visibleRegion().isEmpty(), timeout=5000)
    assert w.tasks_dock.visibleRegion().isEmpty() and not w.agent.review_bar.isVisible()
    assert "sm.hole(12.5, at=(0, 18)" in (demo_project / "parts" / "bracket.py").read_text()
    steps = w.controller.service.history.steps()
    assert steps[-1]["title"] == "T-1: Bigger cable hole in the bracket" and steps[-1]["kind"] == "task"
    qtbot.waitUntil(lambda: w.items["bracket"]["metrics"]["volume"] < vol, timeout=30000)
    qtbot.waitUntil(lambda: "Applied" in w.tasks_panel.row_text(0), timeout=5000)
    capture_window(w, w.viewer, evidence_dir / "task-applied.png")

    # 4. undo takes the whole task back; Tasks follows
    w.undo()
    qtbot.waitUntil(lambda: task(w)["status"] == "undone", timeout=60000)
    assert (demo_project / "parts" / "bracket.py").read_text() == source
    qtbot.waitUntil(lambda: "Undone" in w.tasks_panel.row_text(0), timeout=5000)


def test_reject_leaves_the_project_alone(qtbot, demo_project, fake_cli):
    w = open_window(qtbot, demo_project)
    qtbot.waitUntil(lambda: w.session.status is not None and w.session.status.ok, timeout=20000)
    bracket = demo_project / "parts" / "bracket.py"
    source = bracket.read_text()
    run_turn(qtbot, w, "make the bracket's cable hole bigger")
    qtbot.waitUntil(lambda: task(w)["status"] == "proposed", timeout=60000)
    qtbot.waitUntil(lambda: "approve" in review_buttons(w.agent), timeout=5000)
    # A conflicting project edit refuses approval and leaves the task open for review.
    changed_source = source + "\n# Edit in the project after staging\n"
    bracket.write_text(changed_source)
    with qtbot.waitSignal(w.controller.errorRaised, timeout=10000) as error:
        qtbot.mouseClick(review_buttons(w.agent)["approve"], Qt.MouseButton.LeftButton)
    assert "changed in the project" in error.args[0]
    assert task(w)["status"] == "proposed" and w.controller.previewing
    assert w.agent.current == "T-1" and not w.agent_dock.visibleRegion().isEmpty()
    qtbot.waitUntil(lambda: "reject" in review_buttons(w.agent), timeout=5000)
    qtbot.mouseClick(review_buttons(w.agent)["reject"], Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: task(w)["status"] == "rejected", timeout=30000)
    qtbot.waitUntil(lambda: not w.controller.previewing, timeout=10000)
    assert bracket.read_text() == changed_source
    assert not (demo_project / ".gusset" / "staging" / "tasks" / "T-1").exists()
    assert w.controller.service is w.controller.project_service
    qtbot.waitUntil(lambda: "Rejected" in chat_text(w), timeout=5000)


@pytest.mark.pr_ui
def test_the_app_refuses_the_dispatchers_changes(qtbot, kernel, demo_project):
    from gusset.app.controller import DISPATCHER, AppController
    from gusset.service import ProjectService, ServiceError
    from gusset.tasks import TaskManager

    service = ProjectService(demo_project, kernel)
    service.regen()
    tasks = TaskManager(service)
    controller = AppController()
    controller.project_service, controller.tasks = service, tasks
    for tool, args in [("edit_part", {"name": "bracket", "find": "a", "replace": "b"}),
                       ("propose_task", {"summary": "x"}), ("use_part_option", {"part": "bracket", "option": 1})]:
        with pytest.raises(ServiceError, match="dispatcher never does|task agent's"):
            controller.call_tool(tool, {**args, "_agent": DISPATCHER})
    assert tasks.open_ids == []  # nothing opened a task
    assert "PART = made(" in controller.call_tool("read_part", {"name": "bracket", "_agent": DISPATCHER})["source"]
    controller.kernel.close()

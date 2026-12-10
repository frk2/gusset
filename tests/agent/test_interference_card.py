"""An interference the design means (a press fit) gets past the task's check only with the user's Allow on its card
(decided with Faraz on 2026-12-09, Scratchpad mockup "Allowing an interference", option A)."""

import pytest

from gusset.app.capture import capture_window
from tests.conftest import read_log
from tests.ui.helpers import approve_task, open_window, run_agent

pytestmark = [pytest.mark.gl, pytest.mark.pr_ui]


def _button(w, tid: str, pair: str, action: str):
    return w.agent.transcript._buttons.get(f"task-button:{tid}/{pair}/{action}")


def _bar(w) -> list[str]:
    """The review bar's actions the user sees (Approve, Reject, Diff)."""
    return [a for a, b in w.agent.review_bar_buttons.items() if not b.isHidden()]


def _shown(w, tid: str, pair: str, action: str) -> bool:
    b = _button(w, tid, pair, action)
    return b is not None and b.isVisible()


def test_the_agent_asks_and_only_the_users_allow_lets_an_interference_through(qtbot, demo_project, fake_cli,
                                                                              evidence_dir):
    """The agent's press fit is blocked by two overlaps; it asks on a card per pair and ends its turn. Fix the
    overlap and Allow are the user's; once both overlaps are allowed the task is proposed, its card says so, and the
    user's Approve applies it."""
    w = open_window(qtbot, demo_project)
    qtbot.waitUntil(lambda: w.session.status is not None and w.session.status.ok, timeout=20000)
    w.agent.input.setPlainText("press the knob 10 mm further onto the shaft")
    run_agent(qtbot, w, w.agent._on_send)
    log = read_log(fake_cli)[-1]
    assert [c["tool"] for c in log["tool_calls"]] == ["edit_joint", "check_assembly", "propose_task",
                                                      "ask_interference", "ask_interference"], log["tool_calls"]
    assert not any(c["is_error"] for c in log["tool_calls"]), log["tool_calls"]
    tasks = w.controller.tasks
    tid = tasks.open_id
    task = tasks.get(tid)
    assert task["status"] == "blocked" and set(task["cards"]["interferences"]) == {"knob/shaft", "knob_set_screw/shaft"}

    w.open_conversation(tid)
    qtbot.waitUntil(lambda: _shown(w, tid, "knob/shaft", "overlap_allow")
                    and _shown(w, tid, "knob_set_screw/shaft", "overlap_allow"), timeout=20000)
    text = w.agent.transcript.toPlainText()
    assert "Allow knob and shaft to overlap?" in text and "pressed 10 mm onto the shaft" in text
    assert _bar(w) == ["reject", "taskdiff"]  # blocked: no Approve
    w.agent.transcript.verticalScrollBar().setValue(w.agent.transcript.verticalScrollBar().maximum())
    qtbot.wait(300)
    capture_window(w, w.viewer, evidence_dir / "interference-card-asked.png")

    # Allow the knob's overlap: the agent proposes again, still blocked by the set screw's, which is still asked
    run_agent(qtbot, w, _button(w, tid, "knob/shaft", "overlap_allow").click)
    assert tasks.get(tid)["cards"]["interferences"]["knob/shaft"]["answer"] == "allow"
    assert "Allow: knob and shaft may overlap" in read_log(fake_cli)[-1]["prompt"]
    assert tasks.get(tid)["status"] == "blocked"

    run_agent(qtbot, w, _button(w, tid, "knob_set_screw/shaft", "overlap_allow").click)
    log = read_log(fake_cli)[-1]
    assert [c["tool"] for c in log["tool_calls"]] == ["check_assembly", "propose_task"], log["tool_calls"]
    assert log["tool_calls"][1]["result"]["status"] == "proposed", log["tool_calls"][1]
    qtbot.waitUntil(lambda: "approve" in _bar(w), timeout=20000)
    qtbot.waitUntil(lambda: "allowed by you" in w.agent.transcript.toPlainText(), timeout=20000)
    text = w.agent.transcript.toPlainText()
    assert "Overlap of knob and shaft allowed by you" in text and "You allowed this overlap" in text
    w.agent.transcript.verticalScrollBar().setValue(0)
    qtbot.wait(300)
    capture_window(w, w.viewer, evidence_dir / "interference-allowed-approvable.png")

    approve_task(qtbot, w)
    assert "offset=-10" in (demo_project / "assembly.py").read_text(encoding="utf-8")
    w.close()


def test_fix_the_overlap_sends_the_agent_back_to_fix_it(qtbot, demo_project, fake_cli):
    """Fix the overlap allows nothing: the agent is told to fix the geometry, and the task stays blocked until it
    does."""
    w = open_window(qtbot, demo_project)
    qtbot.waitUntil(lambda: w.session.status is not None and w.session.status.ok, timeout=20000)
    w.agent.input.setPlainText("press the knob 10 mm further onto the shaft")
    run_agent(qtbot, w, w.agent._on_send)
    tasks = w.controller.tasks
    tid = tasks.open_id
    w.open_conversation(tid)
    qtbot.waitUntil(lambda: _shown(w, tid, "knob/shaft", "overlap_fix"), timeout=20000)
    run_agent(qtbot, w, _button(w, tid, "knob/shaft", "overlap_fix").click)
    assert tasks.get(tid)["cards"]["interferences"]["knob/shaft"]["answer"] == "fix"
    assert tasks.interference_grants(tid) == {}
    assert read_log(fake_cli)[-1]["prompt"].startswith("Fix the overlap of knob and shaft")
    w.close()

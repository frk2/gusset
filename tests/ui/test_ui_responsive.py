"""The UI thread never waits for a task's long work. Building a task's sandbox and proposing a task hold the task
manager's lock for seconds on a big project (the user's swing arm: 4.75 s from the main agent's hand-off to the task
agent's start, with the window not answering). Here both hold it 4 s longer than they need, and a request still
starts its task agent, which proposes, takes a follow-up in its own conversation and answers, while the window keeps
answering throughout. Runs against the mock CLI (tests/fake_claude.py)."""

import time

import pytest

from gusset.app.stall import StallLog
from gusset.tasks import TaskManager
from tests.ui.helpers import open_window

pytestmark = pytest.mark.gl

HOLD = 4.0  # the extra seconds a task's work holds the lock
LIMIT = 2.0  # the longest the UI thread may go without its event loop running (the slowest real step is ~0.6 s)


def holds_lock(method):
    """``method`` first holds the task manager's lock ``HOLD`` seconds (as a big project's rebuild and diff do), then
    runs as it does (the lock is released before a report's pictures, which render on the UI thread)."""
    def slow(self, *args, **kwargs):
        with self._lock:
            time.sleep(HOLD)
        return method(self, *args, **kwargs)
    return slow


def test_a_task_agent_starts_and_answers_while_a_tasks_work_holds_the_lock(qtbot, demo_project, fake_cli,
                                                                            monkeypatch, tmp_path):
    monkeypatch.setattr(TaskManager, "_make_sandbox", holds_lock(TaskManager._make_sandbox))
    monkeypatch.setattr(TaskManager, "propose", holds_lock(TaskManager.propose))
    w = open_window(qtbot, demo_project)
    qtbot.waitUntil(lambda: w.session.status is not None and w.session.status.ok, timeout=20000)
    log = tmp_path / "stalls.log"
    stalls = StallLog(log, LIMIT * 1000).start()
    try:
        # the main agent hands the request to T-1's agent while T-1's sandbox is being built
        w.agent.input.setPlainText("make the bracket's cable hole bigger for an M8 gland")
        w.agent._on_send()
        qtbot.waitUntil(lambda: w.controller.tasks.open_ids == ["T-1"] and "T-1" in w.task_sessions, timeout=60000)
        qtbot.waitUntil(lambda: w.agents_idle(), timeout=120000)
        task = w.controller.tasks.get("T-1")
        assert task["status"] == "proposed" and task.get("session_id"), task
        # a follow-up in T-1's own conversation: its turn ends while T-1's report is proposed again
        w.open_conversation("T-1")
        w.agent.input.setPlainText("what is the selection")
        w.agent._on_send()
        qtbot.waitUntil(lambda: w.agents_idle(), timeout=120000)
        assert "You selected" in "\n".join(e["text"] for e in w.agent.conversation("T-1").entries)
    finally:
        stalls.stop()
    assert not log.exists(), log.read_text()  # GUSSET_STALL_LOG's entries: each stall and the UI thread's stack
    w.close()

"""The UI thread never waits for a task's long work. Building a task's sandbox and proposing a task hold the task
manager's lock for seconds on a big project (the user's swing arm: 4.75 s from the main agent's hand-off to the task
agent's start, with the window not answering). Here both hold it 4 s longer than they need, and a request still
starts its task agent, which proposes, takes a follow-up in its own conversation and answers, while the window keeps
answering throughout. Runs against the mock CLI (tests/fake_claude.py).

Showing a build draws it in one pass: one call each for its bodies, glyphs, cosmetics and annotations redrew the
view four times (the user's swing arm: 0.8 s with the window not answering, 1.5 s for the first view), and its weld
beads were meshed on the UI thread."""

import shutil
import threading
import time
from collections import Counter, OrderedDict

import pytest

from gusset.app import cosmetics
from gusset.app.stall import StallLog
from gusset.app.viewer import ViewerCore
from gusset.tasks import TaskManager
from tests.conftest import REPO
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


def test_a_build_shows_in_one_pass_with_its_welds_meshed_off_the_ui_thread(qtbot, tmp_path, monkeypatch):
    zoo = tmp_path / "zoo"
    shutil.copytree(REPO / "examples" / "joints_zoo", zoo, ignore=shutil.ignore_patterns(".gusset", "exports"))
    calls: Counter[str] = Counter()
    meshed: list[str] = []  # the thread that built each weld mesh

    def counted(name):
        method = getattr(ViewerCore, name)

        def run(self, *args, **kwargs):
            calls[name] += 1
            return method(self, *args, **kwargs)
        monkeypatch.setattr(ViewerCore, name, run)
    for name in ("redraw", "_draw_glyphs", "_draw_cosmetics", "_draw_annotations"):
        counted(name)
    triangulation = cosmetics.triangulation

    def counted_triangulation(*args, **kwargs):
        meshed.append(threading.current_thread().name)
        return triangulation(*args, **kwargs)
    monkeypatch.setattr(cosmetics, "triangulation", counted_triangulation)
    monkeypatch.setattr(cosmetics, "_built", OrderedDict(), raising=False)  # none kept from another test
    w = open_window(qtbot, zoo, count=6)
    core = w.viewer.core
    qtbot.waitUntil(lambda: bool(core.cosmetic_ais), timeout=30000)
    assert meshed and threading.main_thread().name not in meshed, meshed  # built ahead, on the thread that read the shapes
    # the build again (a task's sandbox or the project rebuilt): one pass, one redraw
    core.set_glyphs_visible(True)
    bodies = dict(core.ais)
    calls.clear()
    w.controller.resultsReady.emit(w.controller._last_event[w.controller.shown_source])
    assert calls == {"redraw": 1, "_draw_glyphs": 1, "_draw_cosmetics": 1, "_draw_annotations": 1}, calls
    assert len(core.cosmetic_ais) == 3 and core.glyphs
    assert all(core.ais[n] is a for n, a in bodies.items()), "a body that did not change keeps its presentation"
    # a fresh build with nothing kept: its weld beads are meshed off the UI thread before the view shows them
    meshed.clear()
    cosmetics._built.clear()
    core._cosmetic_cache.clear()
    shown = []

    def count_welds(_event):
        shown.append(len(core.cosmetic_ais))
    w.controller.resultsReady.connect(count_welds)
    w.controller.regen_async()
    qtbot.waitUntil(lambda: bool(shown), timeout=60000)
    # disconnected: a slot left on the closed window's controller would keep the view's core until Qt deletes that
    # window, and freeing it then, with another window's OpenGL context current (the driver is shared), crashed that
    # window's next redraw on Windows
    w.controller.resultsReady.disconnect(count_welds)
    assert shown[0] == 3 and meshed and threading.main_thread().name not in meshed, (shown, meshed)
    # the rebuild left every part as it was (the same BREP bytes): the same shapes, so the same presentations
    assert all(core.ais[n] is a for n, a in bodies.items())
    w.close()

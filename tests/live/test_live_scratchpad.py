"""Opt-in (``--live``): the real agent fills its scratchpad over the user's Claude Code subscription.

A task agent compares options in its scratchpad (proposals built on a scratch copy) and explains them in its reply with
links that move the camera; the user shows it, follows a link from the reply, and Approve releases it; a second
task's scratchpad goes with Reject.
"""

import json
import re

import pytest
from PySide6.QtCore import QUrl
from PySide6.QtWidgets import QApplication

from gusset.app.capture import capture_window
from tests.ui.helpers import open_window

pytestmark = [pytest.mark.live, pytest.mark.gl]

STIFFEN = ("compare two ways to stiffen the bracket's upright: a welded or bolted gusset rib, or a return flange "
           "along its free edge. Show both as proposals in your scratchpad, with links to where each goes, then stage "
           "the one you recommend and propose it.")
HOLE = ("compare a Ø10.5 and a Ø12.5 cable hole in the bracket for M8 and M10 glands in your scratchpad, then stage "
        "the one you would pick and propose it.")


def turn(qtbot, w, text: str) -> None:
    w.agent.show_conversation("")
    w.agent.input.setPlainText(text)
    w.agent._on_send()
    qtbot.waitUntil(lambda: not w.agents_idle(), timeout=20000)
    qtbot.waitUntil(lambda: w.agents_idle(), timeout=1500000)


def shown(qtbot, w, owner: str, evidence_dir, name: str) -> dict:
    """Show ``owner``'s scratchpad with its button, wait for its model, click the first view link in the agent's
    reply."""
    pads = w.controller.scratchpads
    record = pads.get(owner)
    assert record is not None, w.agent.transcript_text("*")
    (evidence_dir / f"{name}-scratchpad.json").write_text(json.dumps(record, indent=1), encoding="utf-8")
    w.agent.show_conversation(owner)
    assert w.agent.scratch_button.isVisible()
    w.agent.scratch_button.click()
    qtbot.waitUntil(lambda: w.scratch is not None and bool(w.controller.scratch_source or w.scratch.get("diff")),
                    timeout=600000)
    qtbot.wait(2000)  # the proposal's build
    QApplication.processEvents()
    capture_window(w, w.viewer, evidence_dir / f"{name}-shown.png")
    words = "\n".join(e["text"] for e in w.agent.conversation(owner).entries if e["role"] == "assistant")
    links = re.findall(r"\]\((gusset:view/[^)\s]+)\)", words)
    assert links, f"no view link in the agent's reply:\n{words}"  # the agent explains its scratchpad in its reply
    eye = w.viewer.core.view.Camera().Eye()
    before = (eye.X(), eye.Y(), eye.Z())
    assert f'href="{links[0]}"' in w.agent.transcript.toHtml()
    w.agent.transcript.anchorClicked.emit(QUrl(links[0]))
    qtbot.waitUntil(lambda: not w.viewer.gliding and w.statusBar().currentMessage().startswith("Scratchpad"),
                    timeout=120000)
    qtbot.wait(1500)
    eye = w.viewer.core.view.Camera().Eye()
    assert (eye.X(), eye.Y(), eye.Z()) != before
    QApplication.processEvents()
    capture_window(w, w.viewer, evidence_dir / f"{name}-link.png")
    return record


def test_live_scratchpad_released_on_approve_and_reject(qtbot, demo_project, evidence_dir, monkeypatch):
    monkeypatch.delenv("GUSSET_CLAUDE", raising=False)
    w = open_window(qtbot, demo_project)
    w.resize(1800, 1050)
    qtbot.waitUntil(lambda: w.session.status is not None, timeout=60000)
    assert w.session.status.ok, w.session.status.message
    tasks, pads = w.controller.tasks, w.controller.scratchpads

    turn(qtbot, w, STIFFEN)
    (evidence_dir / "live-stiffen-transcript.txt").write_text(w.agent.transcript_text("*"), encoding="utf-8")
    assert "T-1" in pads.agents(), w.agent.transcript_text("*")
    record = shown(qtbot, w, "T-1", evidence_dir, "live-stiffen")
    assert record["model"] and record["views"]
    qtbot.waitUntil(lambda: tasks.get("T-1")["status"] == "proposed", timeout=60000)
    w.task_action("approve", "T-1")
    qtbot.waitUntil(lambda: tasks.get("T-1")["status"] == "applied", timeout=300000)
    qtbot.waitUntil(lambda: w.scratch is None and pads.get("T-1") is None, timeout=20000)
    QApplication.processEvents()
    capture_window(w, w.viewer, evidence_dir / "live-stiffen-approved.png")

    turn(qtbot, w, HOLE)
    (evidence_dir / "live-hole-transcript.txt").write_text(w.agent.transcript_text("*"), encoding="utf-8")
    tid = next(t for t in pads.agents() if t != "main")
    shown(qtbot, w, tid, evidence_dir, "live-hole")
    qtbot.waitUntil(lambda: not tasks.in_turn(tid), timeout=60000)
    w.task_action("reject", tid)
    qtbot.waitUntil(lambda: tasks.get(tid)["status"] == "rejected", timeout=120000)
    qtbot.waitUntil(lambda: w.scratch is None and pads.get(tid) is None, timeout=20000)
    QApplication.processEvents()
    capture_window(w, w.viewer, evidence_dir / "live-hole-rejected.png")
    w.close()

"""Opt-in (``--live``): the real agent fills its scratchpad over the user's Claude Code subscription.

A task agent stages the option it recommends (its scratchpad shows the staged change as a diff) and explains it with
Show me's: pills in its reply that glide the camera, fade the other parts and draw its notes and Gusset's measured
dimensions; the user shows it, follows a pill from the reply, and Approve releases it; a second task's goes with
Reject.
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
           "along its free edge. Stage the one you recommend, explain both in your scratchpad with Show me's (a note "
           "and a dimension where each goes), then propose it.")
HOLE = ("compare a Ø10.5 and a Ø12.5 cable hole in the bracket for M8 and M10 glands: stage the one you would "
        "pick, show the hole and its measured diameter in your scratchpad, and propose it.")


def turn(qtbot, w, text: str) -> None:
    w.agent.show_conversation("")
    w.agent.input.setPlainText(text)
    w.agent._on_send()
    qtbot.waitUntil(lambda: not w.agents_idle(), timeout=20000)
    qtbot.waitUntil(lambda: w.agents_idle(), timeout=1500000)


def shown(qtbot, w, owner: str, evidence_dir, name: str) -> dict:
    """Show ``owner``'s scratchpad (a task's with its review bar's Diff, the main agent's with its card's Show ›),
    wait for it, click the first Show me pill in the agent's reply."""
    pads = w.controller.scratchpads
    record = pads.get(owner)
    assert record is not None, w.agent.transcript_text("*")
    (evidence_dir / f"{name}-scratchpad.json").write_text(json.dumps(record, indent=1), encoding="utf-8")
    conv = "" if owner == "main" else owner  # the main agent's conversation is ""
    w.agent.show_conversation(conv)
    if owner == "main":
        assert 'href="gusset-scratchpad:"' in w.agent.transcript.toHtml()
        w.agent.transcript.anchorClicked.emit(QUrl("gusset-scratchpad:"))
    else:
        assert w.agent.review_bar_buttons["taskdiff"].isVisible()
        w.agent.review_bar_buttons["taskdiff"].click()
    qtbot.waitUntil(lambda: w.scratch is not None and (owner == "main" or w.diff is not None), timeout=600000)
    qtbot.wait(2000)
    QApplication.processEvents()
    capture_window(w, w.viewer, evidence_dir / f"{name}-shown.png")
    words = "\n".join(e["text"] for e in w.agent.conversation(conv).entries if e["role"] == "assistant")
    links = re.findall(r"\]\((gusset:view/[^)\s]+)\)", words)
    assert links, f"no view link in the agent's reply:\n{words}"  # the agent explains its scratchpad in its reply
    eye = w.viewer.core.view.Camera().Eye()
    before = (eye.X(), eye.Y(), eye.Z())
    assert f'href="{links[0]}"' in w.agent.transcript.toHtml()
    w.agent.transcript.anchorClicked.emit(QUrl(links[0]))
    qtbot.waitUntil(lambda: not w.viewer.gliding and w.showing_me is not None
                    and w.viewer.core.show_me_state is not None, timeout=120000)
    assert w.viewer.core.show_me_state["faded"]  # the other parts see-through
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

    for prompt, name, action in ((STIFFEN, "live-stiffen", "approve"), (HOLE, "live-hole", "reject")):
        turn(qtbot, w, prompt)
        (evidence_dir / f"{name}-transcript.txt").write_text(w.agent.transcript_text("*"), encoding="utf-8")
        # the task agent's scratchpad, or the main agent's when it compared the options before starting the task
        owners = [a for a in pads.agents() if a != "main"] or [a for a in pads.agents() if a == "main"]
        assert owners, w.agent.transcript_text("*")
        owner = owners[-1]
        record = shown(qtbot, w, owner, evidence_dir, name)
        assert record["views"]
        tid = tasks.open_ids()[0] if owner == "main" else owner
        qtbot.waitUntil(lambda tid=tid: tasks.get(tid)["status"] == "proposed" and not tasks.in_turn(tid),
                        timeout=300000)
        w.task_action(action, tid)
        done = "applied" if action == "approve" else "rejected"
        qtbot.waitUntil(lambda tid=tid, done=done: tasks.get(tid)["status"] == done, timeout=300000)
        if owner == "main":  # Approve and Reject release a task's scratchpad; the main agent's goes with New chat
            assert pads.get("main") is not None
            w.agent.show_conversation("")
            w.agent._on_new_chat()
        qtbot.waitUntil(lambda owner=owner: w.scratch is None and pads.get(owner) is None, timeout=20000)
        QApplication.processEvents()
        capture_window(w, w.viewer, evidence_dir / f"{name}-{done}.png")
    w.close()

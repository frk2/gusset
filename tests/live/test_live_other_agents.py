"""Opt-in (``--live``): a real turn in Codex and in Antigravity, picked in the Agent panel.

Uses the installed, signed-in ``codex`` and ``agy`` CLIs (the user's ChatGPT plan and Google account); never an API
key. The main agent hands the request to a task agent, which makes the part in its task; the test approves it as the
user would. Takes a few minutes and counts against the plans' usage.
"""

import json

import pytest

from gusset.app.capture import capture_window
from tests.ui.helpers import approve_if_open, open_window, wait_agents

pytestmark = [pytest.mark.live, pytest.mark.gl]

PROMPT = "make a 60×40×5 machined aluminium plate with four M5 holes"
DEMO = {"base_plate", "bracket", "clevis", "handle", "knob", "shaft", "bearing_6000", "screw_m5x12", "set_screw_m3x4"}


@pytest.mark.parametrize("name", ["codex", "antigravity"])
def test_live_plate_in_another_agent(qtbot, demo_project, evidence_dir, monkeypatch, tmp_path, name):
    monkeypatch.delenv("GUSSET_CODEX", raising=False)
    monkeypatch.delenv("GUSSET_ANTIGRAVITY", raising=False)
    monkeypatch.setenv("GUSSET_SETTINGS", str(tmp_path / "settings.ini"))
    w = open_window(qtbot, demo_project)
    qtbot.waitUntil(lambda: w.session.status is not None, timeout=60000)
    combo = w.agent.agent_choice
    combo.setCurrentIndex(combo.findData(name))
    qtbot.waitUntil(lambda: w.session.backend == name and w.session.status is not None, timeout=120000)
    assert w.session.status.ok, w.session.status.message
    w.agent.input.setPlainText(PROMPT)
    w.agent._on_send()
    wait_agents(qtbot, w, 900000)
    w.agent.show_conversation(next(iter(w.task_sessions), ""))
    capture_window(w, w.viewer, evidence_dir / f"agent-live-{name}-task.png")
    approve_if_open(qtbot, w)
    qtbot.wait(1500)
    new = [n for n in w.items if n not in DEMO]
    transcript = w.agent.transcript_text("*")
    (evidence_dir / f"agent-live-{name}-transcript.txt").write_text(transcript, encoding="utf-8")
    capture_window(w, w.viewer, evidence_dir / f"agent-live-{name}-plate.png")
    assert len(new) == 1, f"expected one new part, got {new}\n{transcript}"
    part = w.items[new[0]]
    (evidence_dir / f"agent-live-{name}-part.json").write_text(json.dumps(part, indent=1, default=str),
                                                               encoding="utf-8")
    assert part["ok"] and part["provenance"]["tag"] == "MACHINED"
    assert sorted(part["metrics"]["bbox"]["size"]) == [5.0, 40.0, 60.0]
    assert "new_part" in transcript

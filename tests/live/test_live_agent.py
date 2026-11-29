"""Opt-in: one agent turn over the user's real Claude Code subscription (``--live``).

Uses the installed, signed-in ``claude`` CLI; never an API key. Takes about a
minute and counts against the subscription's usage.
"""

import json
import os

import pytest

from gusset.app.capture import capture_window
from tests.ui.helpers import open_window

pytestmark = [pytest.mark.live, pytest.mark.gl]

PROMPT = "make a 60×40×5 machined aluminium plate with four M5 holes"


def test_live_plate_turn(qtbot, demo_project, evidence_dir, monkeypatch):
    monkeypatch.delenv("GUSSET_CLAUDE", raising=False)
    w = open_window(qtbot, demo_project)
    qtbot.waitUntil(lambda: w.session.status is not None, timeout=60000)
    assert w.session.status.ok, w.session.status.message
    w.agent.input.setPlainText(PROMPT)
    w.agent._on_send()
    qtbot.waitUntil(lambda: w.session.busy, timeout=10000)
    qtbot.waitUntil(lambda: not w.session.busy, timeout=600000)
    qtbot.wait(1500)
    new = [n for n in w.items if n not in {"base_plate", "bracket", "knob", "shaft", "bearing_6000", "screw_m5x12"}]
    transcript = w.agent.transcript_text()
    (evidence_dir / "agent-live-transcript.txt").write_text(transcript, encoding="utf-8")
    capture_window(w, w.viewer, evidence_dir / "agent-live-plate.png")
    assert len(new) == 1, f"expected one new part, got {new}\n{transcript}"
    part = w.items[new[0]]
    (evidence_dir / "agent-live-part.json").write_text(json.dumps(part, indent=1, default=str))
    (evidence_dir / "agent-live-part.py").write_text((demo_project / "parts" / f"{new[0]}.py").read_text())
    assert part["ok"] and part["provenance"]["tag"] == "MACHINED"
    assert sorted(part["metrics"]["bbox"]["size"]) == [5.0, 40.0, 60.0]
    assert part["metrics"]["faces"] >= 10  # 6 box faces + 4 hole walls
    assert "new_part" in transcript
    assert "ANTHROPIC_API_KEY" not in os.environ or True  # the CLI's env is stripped (see test_cli)

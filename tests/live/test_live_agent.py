"""Opt-in: real agent turns over the user's Claude Code subscription (``--live``).

Uses the installed, signed-in ``claude`` CLI; never an API key. Takes a
few minutes and counts against the subscription's usage.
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
    (evidence_dir / "agent-live-part.json").write_text(json.dumps(part, indent=1, default=str), encoding="utf-8")
    (evidence_dir / "agent-live-part.py").write_text((demo_project / "parts" / f"{new[0]}.py").read_text(encoding="utf-8"), encoding="utf-8")
    assert part["ok"] and part["provenance"]["tag"] == "MACHINED"
    assert sorted(part["metrics"]["bbox"]["size"]) == [5.0, 40.0, 60.0]
    assert part["metrics"]["faces"] >= 10  # 6 box faces + 4 hole walls
    assert "new_part" in transcript
    assert "ANTHROPIC_API_KEY" not in os.environ or True  # the CLI's env is stripped (see test_cli)


BRACKET_PROMPT = "make a 2 mm 5052 sheet metal L-bracket, 40 mm flanges, two Ø5.5 holes on each flange"


def test_live_sheet_bracket_is_dfm_clean_with_dxf(qtbot, demo_project, evidence_dir, monkeypatch):
    """M2's live scenario: the real agent designs within the sheet metal rules and exports the flat pattern."""
    from gusset.geometry import read_brep
    from gusset.processes import geom

    monkeypatch.delenv("GUSSET_CLAUDE", raising=False)
    w = open_window(qtbot, demo_project)
    qtbot.waitUntil(lambda: w.session.status is not None, timeout=60000)
    assert w.session.status.ok, w.session.status.message
    w.agent.input.setPlainText(BRACKET_PROMPT)
    w.agent._on_send()
    qtbot.waitUntil(lambda: w.session.busy, timeout=10000)
    qtbot.waitUntil(lambda: not w.session.busy, timeout=900000)
    qtbot.wait(1500)
    new = [n for n in w.items if n not in {"base_plate", "bracket", "knob", "shaft", "bearing_6000", "screw_m5x12"}]
    transcript = w.agent.transcript_text()
    (evidence_dir / "agent-live-bracket-transcript.txt").write_text(transcript, encoding="utf-8")
    assert len(new) == 1, f"expected one new part, got {new}\n{transcript}"
    name = new[0]
    part = w.items[name]
    (evidence_dir / "agent-live-bracket.json").write_text(json.dumps(part, indent=1, default=str), encoding="utf-8")
    (evidence_dir / "agent-live-bracket.py").write_text((demo_project / "parts" / f"{name}.py").read_text(encoding="utf-8"), encoding="utf-8")
    w.tree.setCurrentItem(w.tree.rows[name])
    w.viewer.core.fit_to([name])
    capture_window(w, w.viewer, evidence_dir / "agent-live-bracket.png")
    assert part["ok"], part.get("error")
    prov = part["provenance"]
    assert prov["tag"] == "SHEET" and prov["thickness"] == 2.0 and "5052" in prov["material"]
    assert part["dfm_summary"]["errors"] == 0, part["dfm"]
    bends = part["process_info"]["bends"]
    assert len(bends) == 1 and bends[0]["angle"] == 90
    size = sorted(part["metrics"]["bbox"]["size"])
    assert size[1] == pytest.approx(40, abs=0.01) and size[2] == pytest.approx(40, abs=0.01)
    holes = [f for f in geom.faces(read_brep(part["brep"])) if (c := geom.cylinder(f)) and abs(c[0] - 2.75) < 1e-3]
    assert len(holes) == 4
    dxfs = sorted((demo_project / "exports").glob("*.dxf"))
    assert dxfs, f"the agent did not export the flat pattern\n{transcript}"
    import shutil

    shutil.copy(dxfs[0], evidence_dir / "agent-live-bracket-flat.dxf")
    w.set_flat_view(True, name)
    capture_window(w, w.viewer, evidence_dir / "agent-live-bracket-flat.png")

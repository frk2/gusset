"""Scripted agent scenarios against the mock CLI (tests/fake_claude.py).

The mock speaks the CLI's stream-json protocol and calls Gusset's real MCP
server, which talks to the running window through the control channel, so
everything but the language model is exercised.
"""

import pytest

from gusset.app.capture import capture_window
from tests.conftest import read_log
from tests.ui.helpers import click_point, open_window

pytestmark = pytest.mark.gl


def run_turn(qtbot, w, text: str, timeout: int = 120000) -> None:
    w.agent.input.setPlainText(text)
    with qtbot.waitSignal(w.session.busyChanged, timeout=5000, check_params_cb=lambda b: b):
        w.agent._on_send()
    qtbot.waitUntil(lambda: not w.session.busy, timeout=timeout)
    qtbot.wait(300)


def test_make_plate_appears_with_machined_tag(qtbot, demo_project, fake_cli, evidence_dir):
    w = open_window(qtbot, demo_project)
    qtbot.waitUntil(lambda: w.session.status is not None and w.session.status.ok, timeout=20000)
    run_turn(qtbot, w, "make a 60×40×5 machined aluminium plate with four M5 holes, then render it")
    qtbot.waitUntil(lambda: "plate" in w.items, timeout=30000)
    plate = w.items["plate"]
    assert plate["ok"] and plate["provenance"]["tag"] == "MACHINED"
    assert plate["metrics"]["bbox"]["size"] == [60.0, 40.0, 5.0]
    assert "MACHINED" in w.tree.tag_of("plate")
    assert "plate" in w.viewer.core.ais
    text = w.agent.transcript_text()
    assert "new_part" in text and "Made `plate`" in text and "done in" in text
    log = read_log(fake_cli)[-1]
    assert log["anthropic_api_key_in_env"] is False
    assert [c["tool"] for c in log["tool_calls"]] == ["list_project", "new_part", "render_view"]
    assert not any(c["is_error"] for c in log["tool_calls"])
    assert {"list_project", "get_selection", "new_part", "edit_part", "regen", "render_view"} <= set(log["tools"])
    capture_window(w, w.viewer, evidence_dir / "agent-mock-plate.png")


def test_selection_is_sent_with_message_and_via_tool(qtbot, demo_project, fake_cli):
    w = open_window(qtbot, demo_project)
    qtbot.waitUntil(lambda: w.session.status is not None, timeout=20000)
    click_point(w, "base_plate", (25, 0, 8))
    click_point(w, "bracket", (0, 10, 20), toggle=True)  # outer face of the wall
    ids = [r["id"] for r in w.controller.selection]
    assert len(ids) == 2
    run_turn(qtbot, w, "what is my selection?")
    log = read_log(fake_cli)[-1]
    assert "<gusset-selection>" in log["prompt"] and all(i in log["prompt"] for i in ids)
    got = log["tool_calls"][0]["result"]["selection"]
    assert [r["id"] for r in got] == ids
    assert "You selected 2 item(s)" in w.agent.transcript_text()


def test_second_turn_resumes_session(qtbot, demo_project, fake_cli):
    w = open_window(qtbot, demo_project)
    qtbot.waitUntil(lambda: w.session.status is not None, timeout=20000)
    run_turn(qtbot, w, "hello")
    first = w.session.session_id
    run_turn(qtbot, w, "hello again")
    log = read_log(fake_cli)
    assert first and log[-1]["resumed"] and log[-1]["session_id"] == first


def test_part_without_provenance_is_rejected(qtbot, demo_project, fake_cli):
    w = open_window(qtbot, demo_project)
    qtbot.waitUntil(lambda: w.session.status is not None, timeout=20000)
    run_turn(qtbot, w, "make a bad part")
    log = read_log(fake_cli)[-1]
    assert log["tool_calls"][0]["is_error"]
    assert "missing provenance header" in log["tool_calls"][0]["result"]
    assert "bad" not in w.items
    assert "rejected" in w.agent.transcript_text()


def test_sheet_bracket_fixes_dfm_and_exports_dxf(qtbot, demo_project, fake_cli, evidence_dir):
    """The agent loop sees DFM errors in new_part's result, reads dfm(), fixes the part, exports the DXF."""
    w = open_window(qtbot, demo_project)
    qtbot.waitUntil(lambda: w.session.status is not None and w.session.status.ok, timeout=20000)
    run_turn(qtbot, w, "make a 2 mm 5052 sheet metal L-bracket, 40 mm flanges, two Ø5.5 holes on each flange")
    qtbot.waitUntil(lambda: "l_bracket" in w.items, timeout=30000)
    log = read_log(fake_cli)[-1]
    calls = [c["tool"] for c in log["tool_calls"]]
    assert calls == ["list_project", "new_part", "dfm", "edit_part", "export"], calls
    assert not any(c["is_error"] for c in log["tool_calls"])
    first = log["tool_calls"][1]["result"]["part"]["dfm"]
    assert first["errors"] == 2 and {f["rule"] for f in first["findings"]} >= {"sheet.hole_to_bend"}
    dfm = log["tool_calls"][2]["result"]
    assert {r["rule"] for r in dfm["rules"]} >= {"sheet.bend_radius", "sheet.hole_to_bend", "sheet.flat_pattern"}
    assert any(f["refs"] and f["refs"][0]["geometry"]["type"] == "cylinder" for f in dfm["findings"])
    fixed = log["tool_calls"][3]["result"]["part"]
    assert fixed["dfm"]["errors"] == 0 and fixed["provenance"]["tag"] == "SHEET"
    export = log["tool_calls"][4]["result"]
    assert [f["path"] for f in export["files"]] == ["exports/l_bracket-flat.dxf"]
    assert (demo_project / "exports" / "l_bracket-flat.dxf").is_file()
    item = w.items["l_bracket"]
    assert item["dfm_summary"]["errors"] == 0 and "✓ DFM" in w.tree.tag_of("l_bracket")
    assert "DFM clean" in w.agent.transcript_text()
    w.tree.setCurrentItem(w.tree.rows["l_bracket"])
    capture_window(w, w.viewer, evidence_dir / "agent-mock-bracket.png")


def test_mount_bearing_and_shaft(qtbot, demo_project, fake_cli, evidence_dir):
    """M3: the agent builds the assembly with the assembly tools: rigid bearing, revolute shaft, 1 DOF."""
    (demo_project / "assembly.py").unlink()
    w = open_window(qtbot, demo_project)
    qtbot.waitUntil(lambda: w.session.status is not None and w.session.status.ok, timeout=20000)
    assert w.assembly is None
    run_turn(qtbot, w, "mount the bearing in the base plate's bore and put the shaft through it so it can spin")
    log = read_log(fake_cli)[-1]
    calls = [c["tool"] for c in log["tool_calls"]]
    assert calls == ["list_assembly", "add_component", "add_component", "joint_frames", "add_joint", "add_component",
                     "joint_frames", "add_joint", "check_assembly", "render_view"], calls
    assert not any(c["is_error"] for c in log["tool_calls"]), log["tool_calls"]
    assert {"add_joint", "check_assembly", "export_bom", "fasten"} <= set(log["tools"])
    check = log["tool_calls"][8]["result"]
    assert check["dof"] == 1 and check["interference"] == [] and check["motion_interference"] == []
    assert check["dof_per_joint"]["shaft_spin"] == {"type": "revolute", "dof": 1, "status": "ok"}
    qtbot.waitUntil(lambda: bool(w.assembly) and "shaft_spin" in w.tree.joint_rows, timeout=30000)
    assert set(w.tree.instance_rows) == {"base_plate", "bearing", "shaft"}
    assert "REVOLUTE" in w.tree.joint_text("shaft_spin")
    text = (demo_project / "assembly.py").read_text(encoding="utf-8")
    assert 'ASSEMBLY.revolute("shaft_spin", frame("bearing", "bore"), face("shaft", 8' in text
    assert "1 DOF; 0 interference" in w.agent.transcript_text()
    w.viewer.core.fit_to(["base_plate", "bearing", "shaft"])
    capture_window(w, w.viewer, evidence_dir / "agent-mock-assembly.png")

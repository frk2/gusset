"""Scripted agent scenarios against the mock CLI (tests/fake_claude.py).

The mock speaks the CLI's stream-json protocol and calls Gusset's real MCP
server, which talks to the running window through the control channel, so
everything but the language model is exercised.
"""

import pytest
from PySide6.QtCore import Qt

from gusset.app.capture import capture_window
from gusset.app.panels import ANCHOR_HTML
from gusset.app.settings import app_settings
from tests.conftest import read_log
from tests.ui.helpers import approve_task, click_point, open_window, run_agent

pytestmark = pytest.mark.gl


def run_turn(qtbot, w, text: str, timeout: int = 120000) -> None:
    w.agent.input.setPlainText(text)
    run_agent(qtbot, w, w.agent._on_send, timeout)  # the turn starts, then every agent it reaches ends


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
    text = w.agent.transcript_text("*")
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
    assert "You selected 2 item(s)" in w.agent.transcript_text("*")


def test_second_turn_resumes_session(qtbot, demo_project, fake_cli):
    w = open_window(qtbot, demo_project)
    qtbot.waitUntil(lambda: w.session.status is not None, timeout=20000)
    run_turn(qtbot, w, "hello")
    first = w.session.session_id
    run_turn(qtbot, w, "hello again")
    log = read_log(fake_cli)
    assert first and log[-1]["resumed"] and log[-1]["session_id"] == first


def test_model_and_effort_apply_to_resumed_turns(qtbot, demo_project, fake_cli, evidence_dir, tmp_path, monkeypatch):
    monkeypatch.setenv("GUSSET_SETTINGS", str(tmp_path / "settings.ini"))
    app_settings().setValue("agent/quick_dispatch", False)  # the main agent takes the user's effort too
    w = open_window(qtbot, demo_project)
    qtbot.waitUntil(lambda: w.agent.model_choice.isEnabled(), timeout=20000)
    model, effort = w.agent.model_choice, w.agent.effort_choice
    assert w.agent.turn_options() == ("", "")
    assert [effort.itemData(i) for i in range(effort.count())] == ["", "low", "high"]
    model.setCurrentIndex(model.findData("sonnet"))
    effort.setCurrentIndex(effort.findData("xhigh"))
    assert (app_settings().value("agent/model"), app_settings().value("agent/effort")) == ("sonnet", "xhigh")
    with qtbot.waitSignal(w.session.statusChanged, timeout=20000):
        w.session.refresh_status()
    assert w.agent.turn_options() == ("sonnet", "xhigh")

    busy_choices = []
    w.session.busyChanged.connect(lambda busy: busy_choices.append((model.isEnabled(), effort.isEnabled())) if busy else None)
    run_turn(qtbot, w, "hello")
    first = w.session.session_id
    assert first and busy_choices == [(False, False)]
    assert model.isEnabled() and effort.isEnabled()
    assert read_log(fake_cli)[-1]["argv"][-4:] == ["--model", "sonnet", "--effort", "xhigh"]

    model.setCurrentIndex(model.findData("opus"))
    assert w.agent.turn_options() == ("opus", "")  # Opus and Sonnet report different effort lists
    assert [effort.itemData(i) for i in range(effort.count())] == ["", "low", "high", "max"]
    effort.setCurrentIndex(effort.findData("max"))
    run_turn(qtbot, w, "hello again")
    record = read_log(fake_cli)[-1]
    assert record["argv"][-6:] == ["--model", "opus", "--effort", "max", "--resume", first]
    assert record["anthropic_api_key_in_env"] is False
    assert "hello again" in w.agent.transcript_text("*")
    capture_window(w, w.viewer, evidence_dir / "agent-model-effort.png")

    model.setCurrentIndex(model.findData("haiku"))
    assert w.agent.turn_options() == ("haiku", "") and not effort.isEnabled()
    model.setCurrentIndex(0)
    run_turn(qtbot, w, "hello with the defaults")
    record = read_log(fake_cli)[-1]
    assert record["resumed"] and record["session_id"] == first
    assert not {"--model", "--effort"} & set(record["argv"])

    model.setCurrentIndex(model.findData("opus"))
    qtbot.mouseClick(w.agent.new_chat, Qt.MouseButton.LeftButton)
    run_turn(qtbot, w, "hello in a new chat")
    record = read_log(fake_cli)[-1]
    assert record["argv"][-2:] == ["--model", "opus"]
    assert not {"--effort", "--resume"} & set(record["argv"])


def test_part_without_provenance_is_rejected(qtbot, demo_project, fake_cli):
    w = open_window(qtbot, demo_project)
    qtbot.waitUntil(lambda: w.session.status is not None, timeout=20000)
    run_turn(qtbot, w, "make a bad part")
    log = read_log(fake_cli)[-1]
    assert log["tool_calls"][0]["is_error"]
    assert "missing provenance header" in log["tool_calls"][0]["result"]
    assert "bad" not in w.items
    assert "rejected" in w.agent.transcript_text("*")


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
    # staged as a task: the part and its flat pattern reach the project when the user approves
    assert not (demo_project / "parts" / "l_bracket.py").exists()
    approve_task(qtbot, w)
    assert (demo_project / "parts" / "l_bracket.py").is_file()
    assert (demo_project / "exports" / "l_bracket-flat.dxf").is_file()
    item = w.items["l_bracket"]
    assert item["dfm_summary"]["errors"] == 0 and "✓ DFM" in w.tree.tag_of("l_bracket")
    assert "DFM clean" in w.agent.transcript_text("*")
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
    approve_task(qtbot, w)
    text = (demo_project / "assembly.py").read_text(encoding="utf-8")
    assert 'ASSEMBLY.revolute("shaft_spin", frame("bearing", "bore"), face("shaft", 11' in text
    assert "1 DOF; 0 interference" in w.agent.transcript_text("*")
    w.viewer.core.fit_to(["base_plate", "bearing", "shaft"])
    capture_window(w, w.viewer, evidence_dir / "agent-mock-assembly.png")


# --------------------------------------------------------------------------- catalog (M5)

from tests.ui.test_catalog_ui import face_ref  # noqa: E402


def test_bearing_into_selected_bore_from_the_catalog(qtbot, plate_project, my_library, fake_cli, evidence_dir):
    w = open_window(qtbot, plate_project, count=1)
    qtbot.waitUntil(lambda: bool(w.assembly) and w.session.status is not None and w.session.status.ok, timeout=60000)
    w.controller.set_selection([face_ref(w, "plate", "cylinder", radius=13)])
    run_turn(qtbot, w, "put a 6000 bearing in this bore")
    qtbot.waitUntil(lambda: "bearing" in w.tree.instance_rows, timeout=30000)
    log = read_log(fake_cli)[-1]
    assert [c["tool"] for c in log["tool_calls"]] == ["get_selection", "catalog_search", "place", "check_assembly"]
    assert not any(c["is_error"] for c in log["tool_calls"]), log["tool_calls"]
    place = log["tool_calls"][2]["result"]
    assert place["joint"]["type"] == "rigid" and 'frame("bearing", "outer")' in place["joint"]["b"]
    assert w.assembly["floating"] == [] and "6000-2RS" in w.agent.transcript_text("*")
    w.viewer.core.fit_to(["plate", "bearing"])
    capture_window(w, w.viewer, evidence_dir / "agent-mock-catalog-bearing.png")


def test_stepper_and_coupler_from_the_catalog(qtbot, plate_project, my_library, fake_cli, evidence_dir):
    w = open_window(qtbot, plate_project, count=1)
    qtbot.waitUntil(lambda: bool(w.assembly) and w.session.status is not None and w.session.status.ok, timeout=60000)
    w.controller.set_selection([face_ref(w, "plate", "plane", normal=[0.0, 0.0, -1.0])])
    run_turn(qtbot, w, "add a NEMA 17 to this plate face and a 5 mm shaft coupler on its shaft")
    qtbot.waitUntil(lambda: "coupler" in w.tree.instance_rows, timeout=30000)
    log = read_log(fake_cli)[-1]
    tools = [c["tool"] for c in log["tool_calls"]]
    assert tools.count("place") == 2 and "check_assembly" in tools
    assert not any(c["is_error"] for c in log["tool_calls"]), log["tool_calls"]
    assert w.assembly["floating"] == [] and w.assembly["dof"]["total"] == 1
    assert "REVOLUTE" in w.tree.joint_text("coupler_on_stepper")
    w.viewer.core.set_view("iso")
    w.viewer.core.fit_to(["plate", "stepper", "coupler"])
    capture_window(w, w.viewer, evidence_dir / "agent-mock-catalog-stepper.png")


def test_part_not_in_the_catalog_goes_to_the_user(qtbot, plate_project, my_library, fake_cli, mcmaster_standin):
    from tests.fixtures import mcmaster_standin as standin

    w = open_window(qtbot, plate_project, count=1)
    qtbot.waitUntil(lambda: w.session.status is not None and w.session.status.ok, timeout=60000)
    run_turn(qtbot, w, "I need a 6215-2RS bearing here")
    log = read_log(fake_cli)[-1]
    assert [c["tool"] for c in log["tool_calls"]] == ["catalog_search"]
    result = log["tool_calls"][0]["result"]
    assert result["exact"] is False and "Never browse or fetch a vendor's website yourself" in result["note"]
    assert "search McMaster-Carr" in w.agent.transcript_text("*")
    assert standin.calls(mcmaster_standin) == []  # offered, not searched
    run_turn(qtbot, w, "yes, search McMaster")
    log = read_log(fake_cli)[-1]
    assert [c["tool"] for c in log["tool_calls"]][:3] == ["catalog_search", "vendor_fetch_cad", "place"], log
    assert log["tool_calls"][0]["result"]["results"][0]["part_number"] == "54321K215"
    asked = [c["call"] for c in standin.calls(mcmaster_standin)]
    assert asked[0] == "search" and "download_cad" in asked, asked
    assert "Brought in McMaster-Carr 54321K215" in w.agent.transcript_text("*")


def test_main_agent_and_a_spare_task_agent_start_before_the_request(qtbot, demo_project, fake_cli, tmp_path,
                                                                   monkeypatch):
    """Keep agents ready (on by default): the main agent's CLI runs before the first message and stays between
    turns; a new task takes the task agent started ahead of it, whose calls Gusset routes to that task; another
    spare starts. The main agent routes at low effort (Quick main agent); the task agent keeps the user's effort."""
    monkeypatch.setenv("GUSSET_SETTINGS", str(tmp_path / "settings.ini"))
    app_settings().setValue("agent/effort", "high")
    w = open_window(qtbot, demo_project)
    qtbot.waitUntil(lambda: w.session.ready and w._spare is not None and w._spare.ready, timeout=20000)
    assert w.act_agents_ready.isChecked() and w.act_quick_dispatch.isChecked()
    spare, name = w._spare, w._spare.agent
    assert (w.session.model, w.session.effort) == ("", "low") and (spare.model, spare.effort) == ("", "high")

    run_turn(qtbot, w, "make the bracket's cable hole bigger for an M8 gland")
    qtbot.waitUntil(lambda: w.controller.tasks.get("T-1")["status"] == "proposed", timeout=60000)
    log = read_log(fake_cli)
    dispatcher = next(r for r in log if r["agent"] == "dispatcher")
    task = next(r for r in log if r["agent"] != "dispatcher")
    assert dispatcher["argv"][-2:] == ["--effort", "low"] and "--input-format" in dispatcher["argv"]
    assert task["agent"] == name and w.controller.agent_alias[name] == "T-1"
    assert task["argv"][-2:] == ["--effort", "high"] and not task["resumed"]
    # each agent's system prompt comes from a file (Windows' command line is too short for the task agent's)
    from gusset.agent.prompt import DISPATCHER_PROMPT, SYSTEM_PROMPT

    assert (dispatcher["system_prompt_chars"], task["system_prompt_chars"]) == (len(DISPATCHER_PROMPT), len(SYSTEM_PROMPT))
    assert [c["tool"] for c in task["tool_calls"]][-1] == "propose_task" and not any(
        c["is_error"] for c in task["tool_calls"])
    assert w.task_sessions["T-1"] is spare and spare.agent == "T-1"
    assert w.controller.tasks.get("T-1")["session_id"] == task["session_id"]
    qtbot.waitUntil(lambda: w._spare is not None and w._spare is not spare and w._spare.ready, timeout=20000)

    w.agent.show_conversation("")  # ‹ Main agent
    run_turn(qtbot, w, "what is in this project?")
    again = read_log(fake_cli)[-1]
    assert again["agent"] == "dispatcher" and again["prompt"].startswith("what is in this project?")
    assert again["pid"] == dispatcher["pid"] and again["resumed"]
    assert again["session_id"] == dispatcher["session_id"]
    w.close()


def test_without_keep_agents_ready_each_turn_starts_the_cli(qtbot, demo_project, fake_cli, tmp_path, monkeypatch):
    monkeypatch.setenv("GUSSET_SETTINGS", str(tmp_path / "settings.ini"))
    app_settings().setValue("agent/ready", False)
    app_settings().setValue("agent/quick_dispatch", False)
    app_settings().setValue("agent/effort", "high")
    w = open_window(qtbot, demo_project)
    qtbot.waitUntil(lambda: w.session.status is not None and w.session.status.ok, timeout=20000)
    qtbot.wait(300)
    assert not w.act_agents_ready.isChecked() and w._spare is None and not w.session.started
    run_turn(qtbot, w, "hello")
    run_turn(qtbot, w, "hello again")
    first, second = read_log(fake_cli)[-2:]
    assert first["pid"] != second["pid"] and second["resumed"] and second["session_id"] == first["session_id"]
    assert second["argv"][-4:] == ["--effort", "high", "--resume", first["session_id"]]  # the user's effort
    w.close()


# ------------------------------------------------------- positions: ask first, anchor what is fixed

def _position_button(w, tid: str, action: str):
    return w.agent.transcript._buttons.get(f"task-button:{tid}/spare/{action}")


def test_agent_asks_before_a_position_and_allow_fixes_it(qtbot, demo_project, fake_cli, evidence_dir):
    """Nothing holds the spare bracket: Gusset refuses a position, the agent asks on a card and ends its turn; only
    the user's Allow sends fix_position, and the fixed bracket shows its anchor in the viewport and the tree."""
    w = open_window(qtbot, demo_project)
    qtbot.waitUntil(lambda: w.session.status is not None and w.session.status.ok, timeout=20000)
    run_turn(qtbot, w, "hold a spare bracket 120 mm above the plate, nothing holds it yet")
    log = read_log(fake_cli)[-1]
    calls = [(c["tool"], c["is_error"]) for c in log["tool_calls"]]
    assert calls == [("list_assembly", False), ("add_component", True), ("add_component", False),
                     ("ask_position", False)], calls
    assert "places only the grounded component" in str(log["tool_calls"][1]["result"])
    tasks = w.controller.tasks
    tid = tasks.open_id
    card = tasks.get(tid)["cards"]["positions"]["spare"]
    assert card["answer"] is None and card["at"] == [0.0, 0.0, 120.0]
    assert tasks.get(tid)["status"] == "open"  # not proposed while the question is open
    assert "fixed=True" not in (tasks.sandbox_root(tid) / "assembly.py").read_text(encoding="utf-8")
    w.open_conversation(tid)
    qtbot.waitUntil(lambda: _position_button(w, tid, "position_allow") is not None
                    and _position_button(w, tid, "position_allow").isVisible(), timeout=20000)
    text = w.agent.transcript.toPlainText()
    assert "Place spare by position?" in text and "the frame it mounts to is not modelled" in text
    capture_window(w, w.viewer, evidence_dir / "position-card-asked.png")

    run_agent(qtbot, w, _position_button(w, tid, "position_allow").click)  # the user's Allow: a shortcut
    log = read_log(fake_cli)[-1]
    assert [c["tool"] for c in log["tool_calls"]][:2] == ["fix_position", "check_assembly"], log["tool_calls"]
    assert not log["tool_calls"][0]["is_error"], log["tool_calls"][0]
    assert tasks.get(tid)["cards"]["positions"]["spare"]["answer"] == "allow"
    qtbot.waitUntil(lambda: "spare" in w.tree.instance_rows and w.assembly
                    and "spare" in (w.assembly.get("fixed") or []), timeout=30000)
    assert f"{ANCHOR_HTML} fixed by position" in w.tree.instance_text("spare")
    qtbot.waitUntil(lambda: "spare" in w.viewer.core.annotations.drawn["anchors"], timeout=20000)
    assert w.viewer.core.annotations.drawn["anchors"] == ["base_plate", "spare"]
    w.viewer.core.set_view("iso")
    w.viewer.core.fit_to(["base_plate", "spare", "bracket"])
    capture_window(w, w.viewer, evidence_dir / "position-allowed-anchor.png")
    approve_task(qtbot, w)
    text = (demo_project / "assembly.py").read_text(encoding="utf-8")
    assert 'ASSEMBLY.add("spare", "bracket", at=(0, 0, 120), fixed=True)' in text


def test_use_a_joint_instead_and_a_joint_without_asking(qtbot, demo_project, fake_cli, evidence_dir):
    """Use a joint instead: the agent joins the bracket and nothing is fixed. Asked to put it where a joint can hold
    it, the agent joins it at once and asks nothing."""
    w = open_window(qtbot, demo_project)
    qtbot.waitUntil(lambda: w.session.status is not None and w.session.status.ok, timeout=20000)
    run_turn(qtbot, w, "hold a spare bracket 120 mm above the plate, nothing holds it yet")
    tasks = w.controller.tasks
    tid = tasks.open_id
    w.open_conversation(tid)
    qtbot.waitUntil(lambda: _position_button(w, tid, "position_joint") is not None
                    and _position_button(w, tid, "position_joint").isVisible(), timeout=20000)
    run_agent(qtbot, w, _position_button(w, tid, "position_joint").click)
    log = read_log(fake_cli)[-1]
    assert [c["tool"] for c in log["tool_calls"]] == ["joint_frames", "add_joint", "check_assembly"], log["tool_calls"]
    assert not any(c["is_error"] for c in log["tool_calls"]), log["tool_calls"]
    assert "Use a joint for spare" in log["prompt"]
    assert tasks.get(tid)["cards"]["positions"]["spare"]["answer"] == "joint"
    assert tasks.position_grants(tid) == {}
    qtbot.waitUntil(lambda: bool(w.assembly) and w.assembly.get("fixed") == [] and "spare" in w.tree.instance_rows
                    and "spare_on_plate" in w.tree.joint_rows, timeout=30000)
    assert "You asked for a joint instead" in w.agent.transcript.toPlainText()
    assert w.viewer.core.annotations.drawn["anchors"] == ["base_plate"]
    w.viewer.core.set_view("iso")
    w.viewer.core.fit_to(["base_plate", "spare"])
    capture_window(w, w.viewer, evidence_dir / "position-use-a-joint.png")


def test_agent_joins_without_asking_when_a_joint_can_hold_it(qtbot, demo_project, fake_cli):
    w = open_window(qtbot, demo_project)
    qtbot.waitUntil(lambda: w.session.status is not None and w.session.status.ok, timeout=20000)
    run_turn(qtbot, w, "put a spare bracket against the base plate's side")
    log = read_log(fake_cli)[-1]
    assert [c["tool"] for c in log["tool_calls"]] == ["list_assembly", "add_component", "joint_frames", "add_joint",
                                                      "check_assembly"], log["tool_calls"]
    assert not any(c["is_error"] for c in log["tool_calls"]), log["tool_calls"]
    tasks = w.controller.tasks
    assert not (tasks.get(tasks.open_id).get("cards") or {}).get("positions")
    assert log["tool_calls"][-1]["result"]["floating"] == []

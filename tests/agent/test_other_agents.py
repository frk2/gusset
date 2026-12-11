"""Codex and Antigravity as the agent, picked in the Agent panel, against their stand-ins (tests/fake_codex.py,
tests/fake_agy.py). The stand-ins run the same scripted agent as the Claude mock through Gusset's real MCP server, so
the picker, the main agent handing a task to a task agent, resuming, and the task keeping its CLI are all exercised."""

import pytest

from gusset.app.capture import capture_window
from gusset.app.settings import app_settings
from tests.conftest import read_log
from tests.ui.helpers import open_window, send_text

pytestmark = pytest.mark.gl


@pytest.mark.parametrize("name, log_fixture", [("codex", "fake_codex"), ("antigravity", "fake_agy")])
def test_picked_agent_runs_the_main_agent_and_its_tasks(qtbot, demo_project, fake_cli, name, log_fixture, request,
                                                         tmp_path, monkeypatch, evidence_dir):
    monkeypatch.setenv("GUSSET_SETTINGS", str(tmp_path / "settings.ini"))
    log = request.getfixturevalue(log_fixture)
    w = open_window(qtbot, demo_project)
    qtbot.waitUntil(lambda: w.session.status is not None and w.session.status.ok, timeout=20000)
    assert w.session.backend == "claude" and w.agent.agent_name() == "claude"  # Claude Code stays the default

    w.agent.model_button.click()  # the options row: the other CLIs are checked for the picker
    combo = w.agent.agent_choice
    qtbot.waitUntil(lambda: {"codex", "antigravity"} <= set(w.cli_status), timeout=30000)
    assert [combo.itemText(i) for i in range(combo.count())] == ["Claude Code", "Codex", "Antigravity"]
    combo.setCurrentIndex(combo.findData(name))
    qtbot.waitUntil(lambda: w.session.backend == name and w.session.status is not None and w.session.status.ok
                    and w.agent.model_choice.count() > 1, timeout=30000)
    assert app_settings().value("agent/cli") == name
    label = combo.currentText()
    assert w.agent.model_button.text() == f"{label} · Default model ▾"
    assert w.act_claude_setup.text() == f"Set up {label}…"

    send_text(qtbot, w, "make a 60×40×5 machined aluminium plate with four M5 holes")
    qtbot.waitUntil(lambda: "plate" in w.items, timeout=60000)
    records = read_log(log)
    main, task = records[0], records[-1]
    assert main["agent"] == "dispatcher" and [c["tool"] for c in main["tool_calls"]] == ["start_task"]
    assert [c["tool"] for c in task["tool_calls"]] == ["list_project", "new_part"]
    assert not any(c["is_error"] for r in records for c in r["tool_calls"])
    assert all(r["anthropic_api_key_in_env"] is False for r in records)
    assert read_log(fake_cli) == []  # Claude Code ran no turn
    tid = next(iter(w.task_sessions))
    assert task["agent"] == tid or task["agent"].startswith("spare-")  # (or the task agent started ahead of it)
    qtbot.waitUntil(lambda: (w.controller.tasks.get(tid).get("session_id") or "").startswith(f"{name}:"),
                    timeout=20000)  # the task resumes in the CLI it began in
    text = w.agent.transcript_text("*")
    assert "Made `plate`" in text and label in text
    if name == "codex":
        assert all(not r["token_on_command_line"] and r["control_token_forwarded"] for r in records)
        assert not any(r["openai_api_key_in_env"] for r in records)
        assert main["web_search"] == "disabled" and task["web_search"] == "live"
        assert main["developer_instructions_chars"] > 1000 and task["developer_instructions_chars"] > 1000
    else:
        assert not any(r["gemini_api_key_in_env"] for r in records)
        assert all(p["answer"] == "allow" for r in records for p in r["permissions"])
        assert main["system_prompt_chars"] > 1000 and "/.gusset/agents/antigravity/" in main["cwd"]
    capture_window(w, w.viewer, evidence_dir / f"agent-{name}-plate.png")

    # a follow-up in the task's conversation (shown now) resumes the task agent's own session
    assert w.agent.current == tid
    send_text(qtbot, w, "now the bearing too")
    follow = read_log(log)[-1]
    assert follow["agent"] == tid and follow["session_id"] == task["session_id"]
    assert follow["resumed"] if name == "codex" else follow["loaded"]  # a new process, in the same conversation

    # the next message to the main agent resumes its conversation; a shell command is refused
    w.agent.show_conversation("")
    send_text(qtbot, w, "hello, try the shell?")
    again = read_log(log)[-1]
    assert again["agent"] == "dispatcher" and again["session_id"] == main["session_id"]
    if name == "codex":
        assert again["resumed"] and again["developer_instructions_chars"] == 0
    else:
        assert again["turn"] == 1 and [p["answer"] for p in again["permissions"]] == ["deny", "allow"]

    # back to Claude Code: the main agent starts again there; the task keeps its CLI
    combo.setCurrentIndex(combo.findData("claude"))
    qtbot.waitUntil(lambda: w.session.backend == "claude" and w.session.status is not None, timeout=20000)
    assert w.session.session_id is None and w.agent.model_button.text().endswith("▾")
    assert not w.agent.model_button.text().startswith(label)
    assert w.task_session(tid).backend == name


def test_the_saved_agent_is_the_main_agent_at_start(qtbot, demo_project, fake_cli, fake_codex, tmp_path, monkeypatch):
    monkeypatch.setenv("GUSSET_SETTINGS", str(tmp_path / "settings.ini"))
    app_settings().setValue("agent/cli", "codex")
    app_settings().setValue("agent/codex/model", "gpt-fake-mini")
    app_settings().setValue("agent/model", "opus")  # Claude Code's own choice stays Claude Code's
    w = open_window(qtbot, demo_project)
    assert w.session.backend == "codex" and w.agent.agent_name() == "codex"
    qtbot.waitUntil(lambda: w.session.status is not None and w.session.status.ok, timeout=30000)
    assert w.agent.status.text().endswith("Codex · ChatGPT plan")
    assert w.agent.turn_options() == ("gpt-fake-mini", "") and w.session.model == "gpt-fake-mini"
    assert w.agent.model_button.text() == "GPT-Fake-Mini ▾" and w.agent.model_button.toolTip().startswith("Codex · ")
    assert "claude" not in w.cli_status  # Claude Code is checked only when the picker opens

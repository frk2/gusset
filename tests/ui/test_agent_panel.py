"""The agent panel renders Markdown tables so they stay readable: a table whose cells do not wrap
when it fits, a list when the panel is narrow (the M4 live run's variant table wrapped one word
per line). The prompt tells the agent the cards show the variants."""

import pytest
from PySide6.QtCore import Qt, QTimer, QUrl
from PySide6.QtWidgets import QApplication, QLabel, QWidget

from gusset.agent.prompt import SYSTEM_PROMPT
from gusset.agent.stream import AgentEvent
from gusset.app.agent_panel import AgentPanel, split_tables, table_html
from gusset.app.task_buttons import TaskReviewBrowser
from tests.ui.helpers import open_window, review_buttons

pytestmark = pytest.mark.gl

REPLY = """Three variants are ready:

| Variant | Process | Material | Mass | Flex | DFM |
|---|---|---|---|---|---|
| **A** | Sheet Z-bracket | 5052-H32 2 mm | 31 g | 0.19 mm sideways | ✓ clean |
| **B** | Machined block | 6061-T6 | 118 g | 0.07 µm | ✓ clean |
| **C** | Printed tower | PETG | 26 g | 4.7 µm | ✓ clean |

I recommend **B**: it is the stiffest."""


@pytest.mark.pr_ui
def test_activity_moves_during_a_real_turn_and_clears_on_finish_or_stop(
    qtbot, demo_project, fake_cli, evidence_dir, tmp_path, monkeypatch,
):
    from gusset.app.capture import capture_window

    monkeypatch.setenv("GUSSET_REDUCED_MOTION", "0")
    monkeypatch.setenv("GUSSET_ANIMATIONS", "1")
    gate = tmp_path / "allow-turn"
    monkeypatch.setenv("FAKE_CLAUDE_TURN_GATE", str(gate))
    w = open_window(qtbot, demo_project)
    panel = w.agent
    qtbot.waitUntil(lambda: w.session.status is not None and w.session.status.ok, timeout=20000)
    dots = panel.working.findChild(QWidget, "agentActivityDots")
    assert panel.status.isVisible() and not panel.working.isVisible()

    def send(prompt):
        panel.input.setPlainText(prompt)
        qtbot.mouseClick(panel.send_button, Qt.MouseButton.LeftButton)
        qtbot.waitUntil(lambda: w.session.busy and panel.working.isVisible())
        assert panel.send_button.text() == "Stop"

    send("What is in this project?")
    qtbot.waitUntil(lambda: "fake-claude" in panel.transcript.toPlainText())
    assert panel.working.findChild(QLabel, "agentWorking").text() == "Working…"
    frame = dots.grab().toImage()
    capture_window(panel, None, evidence_dir / "ui-agent-working-1.png")
    qtbot.waitUntil(lambda: dots.grab().toImage() != frame)
    assert w.session.busy and not gate.exists()
    capture_window(panel, None, evidence_dir / "ui-agent-working-2.png")

    gate.touch()
    qtbot.waitUntil(w.agents_idle, timeout=20000)
    qtbot.waitUntil(lambda: "The project is loaded." in panel.transcript.toPlainText())
    assert panel.status.isVisible() and not panel.working.isVisible()
    assert panel.send_button.text() == "Send" and not dots.findChild(QTimer).isActive()
    capture_window(panel, None, evidence_dir / "ui-agent-working-finished.png")

    gate.unlink()
    send("Check the project again.")
    qtbot.mouseClick(panel.send_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(w.agents_idle)
    assert panel.status.isVisible() and not panel.working.isVisible()
    assert panel.send_button.text() == "Send" and not dots.findChild(QTimer).isActive()


@pytest.mark.pr_ui
def test_activity_tracks_only_the_current_conversation_and_pauses_when_hidden(qtbot, monkeypatch):
    monkeypatch.setenv("GUSSET_REDUCED_MOTION", "0")
    monkeypatch.setenv("GUSSET_ANIMATIONS", "1")
    panel = AgentPanel()
    qtbot.addWidget(panel)
    panel.show()
    timer = panel.working.findChild(QTimer)
    panel.set_busy(True, "T-1")
    assert panel.status.isVisible() and not timer.isActive()

    panel.show_conversation("T-1")
    assert panel.working.isVisible() and timer.isActive()
    panel.hide()
    assert not timer.isActive() and panel.is_busy()
    panel.show()
    assert timer.isActive()
    panel.show_conversation("")
    assert panel.status.isVisible() and not timer.isActive() and panel.is_busy("T-1")
    panel.show_conversation("T-1")

    panel.set_busy(True)
    panel.set_status(True, "Claude Code ready")
    assert panel.working.isVisible() and not panel.status.isVisible()
    panel.show_conversation("")
    panel.set_busy(False, "T-1")
    assert panel.working.isVisible() and timer.isActive()
    panel.set_busy(False)
    assert panel.status.isVisible() and "Claude Code ready" in panel.status.text()
    assert not timer.isActive()


@pytest.mark.pr_ui
@pytest.mark.parametrize(("reduced", "animations"), [("1", "1"), ("0", "0")])
def test_activity_is_still_with_motion_disabled(qtbot, monkeypatch, reduced, animations):
    monkeypatch.setenv("GUSSET_REDUCED_MOTION", reduced)
    monkeypatch.setenv("GUSSET_ANIMATIONS", animations)
    panel = AgentPanel()
    qtbot.addWidget(panel)
    panel.show()
    panel.set_busy(True)
    assert panel.working.isVisible() and not panel.working.findChild(QTimer).isActive()
    assert panel.working.findChild(QLabel, "agentWorking").text() == "Working…"


@pytest.mark.pr_ui
def test_split_tables_finds_the_table():
    pieces = split_tables(REPLY)
    assert [k for k, _ in pieces] == ["md", "table", "md"]
    header, rows = pieces[1][1]
    assert header == ["Variant", "Process", "Material", "Mass", "Flex", "DFM"]
    assert len(rows) == 3 and rows[1][:2] == ["**B**", "Machined block"]
    assert split_tables("a | b without a separator") == [("md", "a | b without a separator")]


@pytest.mark.pr_ui
def test_table_or_list_by_width():
    header, rows = split_tables(REPLY)[1][1]
    wide, kind = table_html(header, rows, width=2000)
    assert kind == "table" and "white-space:nowrap" in wide and wide.count("<tr>") == 4
    narrow, kind = table_html(header, rows, width=300)
    assert kind == "list" and narrow.count("<li>") == 3
    assert "<b><b>B</b></b>" in narrow and "Flex:</span> 0.19 mm sideways" in narrow


@pytest.mark.pr_ui
def test_narrow_panel_shows_a_list_wide_panel_a_table(qtbot, evidence_dir):
    from gusset.app.capture import capture_window

    panel = AgentPanel()
    qtbot.addWidget(panel)
    panel.resize(380, 700)
    panel.show()
    qtbot.waitExposed(panel)
    panel.on_event(AgentEvent("message_start", "", {}))
    panel.on_event(AgentEvent("text", REPLY, {}))
    panel._render()
    html = panel.transcript.toHtml()
    assert "Machined block" in html and "<table" not in html.split("Three variants")[1].split("I recommend")[0]
    text = panel.transcript.toPlainText()
    assert "Sheet Z-bracket" in text and "Flex: 0.19 mm sideways" in text
    capture_window(panel, None, evidence_dir / "ui-agent-table-narrow.png")
    panel.resize(1100, 700)
    qtbot.waitUntil(lambda: "Flex: 0.19" not in panel.transcript.toPlainText(), timeout=5000)
    capture_window(panel, None, evidence_dir / "ui-agent-table-wide.png")


@pytest.mark.pr_ui
def test_tool_calls_share_a_live_count_and_one_disclosure(qtbot, tmp_path, evidence_dir):
    from gusset.app.capture import capture_window
    from gusset.app.window import STYLE

    panel = AgentPanel()
    qtbot.addWidget(panel)
    panel.setStyleSheet(STYLE)
    panel.resize(430, 550)
    panel.task_root = tmp_path
    panel.set_status(True, "Claude Code ready")
    panel.show()
    qtbot.waitExposed(panel)

    def transcript():
        return panel.transcript.toPlainText()

    def toggle(name):
        cursor = panel.transcript.document().find(name)
        assert not cursor.isNull()
        cursor.setPosition(cursor.selectionStart() + 1)
        point = panel.transcript.cursorRect(cursor).center()
        assert panel.transcript.anchorAt(point).startswith("gusset-tool:")
        qtbot.mouseClick(panel.transcript.viewport(), Qt.MouseButton.LeftButton, pos=point)

    task = {"id": "T-1", "title": "Check mounting clearance", "status": "proposed",
            "revisions": [{"rev": 1, "parts": [], "files": ["assembly.py"]}]}
    panel.show_task(task)
    panel.show_conversation("T-1")  # a task agent's conversation: its card at the top
    assert not panel.new_chat.isVisible() and panel.back.isVisible() and "T-1" in panel.crumb.text()
    panel.add_entry("user", "Check the mounting clearance.")
    panel.set_busy(True, "T-1")
    panel.on_event(AgentEvent("tool_use", "mcp__gusset__dfm", {"id": "a", "input": {"part": "bracket"}}), "T-1")
    qtbot.waitUntil(lambda: "▸ 1 tool call" in transcript())
    assert "dfm" not in transcript()
    toggle("1 tool call")
    assert "… dfm(part='bracket')" in transcript()

    panel.on_event(AgentEvent("text_delta", "I’ll check the mounting frames next."), "T-1")
    panel.on_event(AgentEvent("tool_use", "mcp__gusset__joint_frames", {
        "id": "b", "input": {"component": "<unknown>"},
    }), "T-1")
    panel.on_event(AgentEvent("tool_result", "No instance named <unknown>.", {"id": "b", "is_error": True}), "T-1")
    qtbot.waitUntil(lambda: "▾ 2 tool calls · 1 failed" in transcript())
    assert "… dfm(part='bracket')" in transcript()
    assert "✗ joint_frames(component='<unknown>')" in transcript()
    assert "No instance named <unknown>." in transcript()
    assert "I’ll check the mounting frames next." in transcript()
    assert set(review_buttons(panel)) == {"taskdiff"}  # its Diff, while the agent works (no Approve or Reject)
    assert transcript().lstrip().startswith("T-1 · Check mounting clearance")  # the card opens the conversation

    panel.on_event(AgentEvent("tool_result", "No DFM findings.", {"id": "a"}), "T-1")
    panel.on_event(AgentEvent("text_delta", "The bracket is ready."), "T-1")
    panel.set_busy(False, "T-1")
    qtbot.waitUntil(lambda: "The bracket is ready." in transcript() and "approve" in review_buttons(panel))
    assert "✓ dfm(part='bracket')" in transcript()
    assert "No DFM findings." in transcript()

    toggle("2 tool calls")
    assert "▸ 2 tool calls · 1 failed" in transcript()
    assert "dfm" not in transcript() and "joint_frames" not in transcript()
    assert "No DFM findings." not in transcript() and "<unknown>" not in transcript()
    assert transcript().count("tool calls") == 1
    capture_window(panel, None, evidence_dir / "ui-agent-tool-calls-with-review-buttons.png")
    # ‹ Main agent: the dispatcher's conversation lists the open tasks; a click opens one
    panel.set_open_tasks([task])
    panel.back.click()
    assert panel.current == "" and "T-1 Check mounting clearance" in panel.transcript.toPlainText()
    with qtbot.waitSignal(panel.conversationChanged, check_params_cb=lambda conv: conv == "T-1"):
        panel.taskAction.connect(lambda action, tid: panel.show_conversation(tid) if action == "chat" else None)
        panel._on_link(QUrl("task:chat:T-1"))
    with qtbot.waitSignal(panel.taskAction, check_params_cb=lambda action, tid: (action, tid) == ("approve", "T-1")):
        qtbot.mouseClick(review_buttons(panel)["approve"], Qt.MouseButton.LeftButton)


@pytest.mark.pr_ui
@pytest.mark.parametrize("legacy", [False, True])
def test_tool_groups_are_independent_across_turns_and_survive_reopening(qtbot, legacy):
    panel = AgentPanel()
    qtbot.addWidget(panel)
    tid = "T-1"
    panel.show_conversation(tid)

    def call(name):
        panel.on_event(AgentEvent("tool_use", name, {"id": name}), tid)

    panel.add_entry("user", "Check this assembly.")
    panel.set_busy(True, tid)
    call("bom")
    panel.add_entry("assistant", "Here is the parts list.")
    if not legacy:
        # A message queued by the dispatcher while this agent is busy does not end the active turn.
        panel.add_entry("user", "What about the joints?")
    call("check_assembly")
    panel.set_busy(False, tid)
    if legacy:
        panel.add_entry("user", "What about the joints?")
    panel.set_busy(True, tid)
    call("list_joints")
    panel.set_busy(False, tid)
    entries = panel.saved_entries(tid)
    if legacy:
        for entry in entries:
            entry.pop("group_start", None)

    restored = AgentPanel()
    qtbot.addWidget(restored)
    restored.load_entries(tid, entries)
    restored.show_conversation(tid)
    visible = restored.transcript.toPlainText
    assert "▸ 2 tool calls" in visible() and "▸ 1 tool call" in visible()
    assert "bom()" not in visible() and "list_joints()" not in visible()

    tools = [e for e in restored.entries if e["role"] == "tool"]
    restored._on_link(QUrl(tools[0]["tool_link"]))
    assert "bom()" in visible() and "check_assembly()" in visible() and "list_joints()" not in visible()
    restored._on_link(QUrl(tools[-1]["tool_link"]))
    assert "bom()" in visible() and "list_joints()" in visible()
    assert [line for line in restored.transcript_text().splitlines() if line.startswith("tool: ")] == [
        "tool: bom()", "tool: check_assembly()", "tool: list_joints()",
    ]


@pytest.mark.pr_ui
def test_the_message_box_is_one_line_and_the_model_button_shows_the_choices(qtbot):
    from gusset.agent.cli import ModelOption
    from gusset.app.window import STYLE

    panel = AgentPanel()
    qtbot.addWidget(panel)
    panel.setStyleSheet(STYLE)
    panel.resize(430, 550)
    panel.show()
    qtbot.waitExposed(panel)
    one = panel.input.height()
    assert one < 2.2 * panel.input.fontMetrics().lineSpacing() and not panel.options.isVisible()
    assert panel.model_button.text() == "Default model ▾" and panel.send_button.isVisible()
    assert panel.input.geometry().center().y() == pytest.approx(panel.send_button.geometry().center().y(), abs=6)
    panel.input.setPlainText("first line\nsecond line\nthird line")
    assert panel.input.height() > one
    panel.input.setPlainText("\n".join(map(str, range(20))))
    assert panel.input.height() < panel.input.fontMetrics().lineSpacing() * (panel.input.MAX_LINES + 1) + 20
    panel.set_turn_options((ModelOption("claude-fable-5-2", "Fable 5.2", ("low", "medium", "high")),))
    panel.model_button.click()
    assert panel.options.isVisible()
    panel.model_choice.setCurrentIndex(panel.model_choice.findData("claude-fable-5-2"))
    panel.effort_choice.setCurrentIndex(panel.effort_choice.findData("high"))
    assert panel.model_button.text() == "Fable 5.2 · High ▾" and panel.turn_options() == ("claude-fable-5-2", "high")
    panel.model_button.click()
    assert not panel.options.isVisible()


@pytest.mark.pr_ui
def test_model_picker_dismisses_on_outside_click_or_escape(qtbot, demo_project, fake_cli, tmp_path, monkeypatch):
    monkeypatch.setenv("GUSSET_SETTINGS", str(tmp_path / "picker.ini"))
    w = open_window(qtbot, demo_project)
    panel = w.agent
    combo = panel.model_choice
    qtbot.waitUntil(lambda: combo.findData("sonnet") > 0)
    left = Qt.MouseButton.LeftButton

    qtbot.mouseClick(panel.model_button, left)
    qtbot.mouseClick(panel.options.findChild(QLabel), left)
    qtbot.mouseClick(combo, left)
    view = combo.view()
    qtbot.waitUntil(view.isVisible)
    qtbot.wait(QApplication.doubleClickInterval())  # Qt guards against releasing the opening click on an item
    index = combo.model().index(combo.findData("sonnet"), 0)
    qtbot.mouseClick(view.viewport(), left, pos=view.visualRect(index).center())
    assert combo.currentData() == "sonnet" and panel.options.isVisible()
    qtbot.mouseClick(panel.model_button, left)
    assert not panel.options.isVisible()

    for target in (panel.transcript.viewport(), w.tree.viewport(), w.viewer, panel.input.viewport()):
        qtbot.mouseClick(panel.model_button, left)
        assert panel.options.isVisible()
        qtbot.mouseClick(target, left)
        assert not panel.options.isVisible() and not panel.model_button.isChecked()
    assert panel.input.hasFocus()  # the outside click still reaches its target

    for target in (combo, w.viewer):
        qtbot.mouseClick(panel.model_button, left)
        target.setFocus()
        qtbot.keyClick(target, Qt.Key.Key_Escape)
        assert not panel.options.isVisible() and not panel.model_button.isChecked()
    assert combo.currentData() == "sonnet"


@pytest.mark.pr_ui
def test_the_agent_picker_names_each_cli_and_its_state(qtbot, evidence_dir):
    from gusset.agent.cli import ModelOption
    from gusset.app.window import STYLE

    panel = AgentPanel()
    qtbot.addWidget(panel)
    panel.setStyleSheet(STYLE)
    panel.resize(520, 360)
    panel.show()
    qtbot.waitExposed(panel)
    picked = []
    panel.agentChanged.connect(picked.append)
    shown = []
    panel.agentOptionsShown.connect(lambda: shown.append(True))
    panel.model_button.click()
    assert shown == [True] and panel.agent_choice.isVisible()
    combo = panel.agent_choice
    assert [combo.itemData(i) for i in range(combo.count())] == ["claude", "codex", "antigravity"]
    assert panel.agent_name() == "claude" and panel.model_button.text() == "Default model ▾"
    panel.set_agent_state("antigravity", "not installed")
    assert combo.itemText(2) == "Antigravity — not installed"
    combo.setCurrentIndex(1)
    assert picked == ["codex"] and panel.model_button.text() == "Codex · Default model ▾"
    panel.set_turn_options((ModelOption("gpt-fake-6", "GPT-Fake-6", ("low", "high")),), "gpt-fake-6", "high")
    assert panel.model_button.text() == "GPT-Fake-6 · High ▾"  # short: the model's name says whose it is
    assert panel.model_button.toolTip().startswith("Codex · GPT-Fake-6 · High")
    assert panel.model_choice.accessibleName() == "Codex model" and "Codex's settings" in panel.model_choice.toolTip()
    panel.grab().save(str(evidence_dir / "agent-picker.png"))
    panel.set_agent_state("antigravity", None)
    assert combo.itemText(2) == "Antigravity"
    panel.set_agent("claude")  # the window restoring the saved choice: no signal
    assert picked == ["codex"] and panel.model_choice.accessibleName() == "Claude model"
    panel.set_busy(True)
    assert not combo.isEnabled()  # the main agent's turn runs in its CLI until it ends
    panel.set_busy(False)
    assert combo.isEnabled()


def test_expanding_an_earlier_tool_call_keeps_the_reading_position(qtbot):
    panel = AgentPanel()
    qtbot.addWidget(panel)
    panel.resize(420, 320)
    panel.show()
    qtbot.waitExposed(panel)

    panel.add_entry("assistant", "Earlier reply\n\n" * 20)
    panel.on_event(AgentEvent("tool_use", "mcp__gusset__dfm", {"id": "a", "input": {"part": "bracket"}}))
    panel.add_entry("assistant", "Later reply\n\n" * 20)
    qtbot.waitUntil(lambda: "Later reply" in panel.transcript.toPlainText())

    cursor = panel.transcript.document().find("1 tool call")
    cursor.setPosition(cursor.selectionStart() + 1)
    panel.transcript.setTextCursor(cursor)
    bar = panel.transcript.verticalScrollBar()
    scroll = bar.value()
    assert 0 < scroll < bar.maximum()
    point = panel.transcript.cursorRect(cursor).center()
    qtbot.mouseClick(panel.transcript.viewport(), Qt.MouseButton.LeftButton, pos=point)
    assert "dfm(part='bracket')" in panel.transcript.toPlainText()
    assert bar.value() == scroll

    panel.on_event(AgentEvent("text_delta", "Still working."))
    qtbot.waitUntil(lambda: "Still working." in panel.transcript.toPlainText())
    assert bar.value() == scroll


@pytest.mark.pr_ui
def test_stream_follows_the_laid_out_tail_until_the_reader_scrolls_up(qtbot):
    from random import Random

    from gusset.app.window import STYLE

    panel = AgentPanel()
    qtbot.addWidget(panel)
    panel.setStyleSheet(STYLE)
    panel.resize(450, 410)
    panel.show()
    qtbot.waitExposed(panel)

    sentence = "The bracket is clear and there is room for the screw head. "
    sizes = Random(23)
    for n in range(20):
        panel.add_entry("assistant", f"Earlier check {n + 1}. " + sentence * sizes.randint(1, 20))
    bar = panel.transcript.verticalScrollBar()
    qtbot.waitUntil(lambda: "Earlier check 20" in panel.transcript.toPlainText())
    assert bar.value() == bar.maximum() > 0

    def stream(n, size):
        panel.on_event(AgentEvent("text_delta", f"\n\n**Live check {n}.** " + sentence * size))
        qtbot.waitUntil(lambda: f"Live check {n}." in panel.transcript.toPlainText())
        # Painting or processing pending layout must not invalidate the just-restored position.
        scroll, maximum = bar.value(), bar.maximum()
        panel.transcript.viewport().repaint()
        QApplication.processEvents()
        assert (bar.value(), bar.maximum()) == (scroll, maximum)

    panel.on_event(AgentEvent("message_start"))
    for n in range(1, 9):
        previous = bar.maximum()
        stream(n, 12 if n % 4 == 1 else 1)
        assert bar.value() == bar.maximum() > previous

    bar.setValue(bar.maximum() // 2)
    reading = bar.value()
    stream(9, 12)
    assert bar.value() == reading < bar.maximum()

    bar.setValue(bar.maximum())
    stream(10, 1)
    assert bar.value() == bar.maximum()


@pytest.mark.pr_ui
def test_prompt_says_the_cards_show_the_variants():
    assert "The cards ARE the comparison: do not repeat the variants as a table" in SYSTEM_PROMPT
    assert "no Markdown tables" in SYSTEM_PROMPT
    assert "Report\n     them in a short table" not in SYSTEM_PROMPT


@pytest.mark.pr_ui
def test_review_buttons_wrap_scroll_and_work_from_the_keyboard(qtbot):
    browser = TaskReviewBrowser()
    qtbot.addWidget(browser)
    browser.resize(240, 180)
    browser.show()
    qtbot.waitExposed(browser)
    actions = [("approve", "Approve"), ("reject", "Reject"),
               ("taskdiff", "Diff"), ("chat", "Conversation")]  # the Tasks tab's card
    browser.set_report_html("<p>Earlier chat</p>" * 20 + "<p>" + browser.review_buttons("T-1", actions) + "</p>")
    bar = browser.verticalScrollBar()
    bar.setValue(bar.maximum())
    QApplication.processEvents()
    buttons = review_buttons(browser)
    assert len({b.y() for b in buttons.values()}) > 1
    assert all(browser.viewport().rect().contains(b.geometry()) for b in buttons.values())
    bar.setValue(0)
    assert buttons["chat"].y() >= browser.viewport().height()

    browser.activateWindow()
    qtbot.waitUntil(browser.isActiveWindow)
    with qtbot.waitSignal(browser.reviewAction, check_params_cb=lambda a, t: (a, t) == ("taskdiff", "T-1")):
        buttons["taskdiff"].setFocus()
        qtbot.keyClick(buttons["taskdiff"], Qt.Key.Key_Space)
    assert browser.viewport().rect().contains(buttons["taskdiff"].geometry())
    browser.set_report_html(browser.review_buttons("T-1", actions[2:]))
    assert list(review_buttons(browser)) == ["taskdiff", "chat"]

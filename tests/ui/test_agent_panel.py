"""The agent panel renders Markdown tables so they stay readable: a table whose cells do not wrap
when it fits, a list when the panel is narrow (the M4 live run's variant table wrapped one word
per line). The prompt tells the agent the cards show the variants."""

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from gusset.agent.prompt import SYSTEM_PROMPT
from gusset.agent.stream import AgentEvent
from gusset.app.agent_panel import AgentPanel, split_tables, table_html
from gusset.app.task_buttons import TaskReviewBrowser
from tests.ui.helpers import review_buttons

pytestmark = pytest.mark.gl

REPLY = """Three variants are ready:

| Variant | Process | Material | Mass | Flex | DFM |
|---|---|---|---|---|---|
| **A** | Sheet Z-bracket | 5052-H32 2 mm | 31 g | 0.19 mm sideways | ✓ clean |
| **B** | Machined block | 6061-T6 | 118 g | 0.07 µm | ✓ clean |
| **C** | Printed tower | PETG | 26 g | 4.7 µm | ✓ clean |

I recommend **B**: it is the stiffest."""


def test_split_tables_finds_the_table():
    pieces = split_tables(REPLY)
    assert [k for k, _ in pieces] == ["md", "table", "md"]
    header, rows = pieces[1][1]
    assert header == ["Variant", "Process", "Material", "Mass", "Flex", "DFM"]
    assert len(rows) == 3 and rows[1][:2] == ["**B**", "Machined block"]
    assert split_tables("a | b without a separator") == [("md", "a | b without a separator")]


def test_table_or_list_by_width():
    header, rows = split_tables(REPLY)[1][1]
    wide, kind = table_html(header, rows, width=2000)
    assert kind == "table" and "white-space:nowrap" in wide and wide.count("<tr>") == 4
    narrow, kind = table_html(header, rows, width=300)
    assert kind == "list" and narrow.count("<li>") == 3
    assert "<b><b>B</b></b>" in narrow and "Flex:</span> 0.19 mm sideways" in narrow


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


def test_prompt_says_the_cards_show_the_variants():
    assert "The cards ARE the comparison: do not repeat the variants as a table" in SYSTEM_PROMPT
    assert "no Markdown tables" in SYSTEM_PROMPT
    assert "Report\n     them in a short table" not in SYSTEM_PROMPT


def test_review_buttons_wrap_scroll_and_work_from_the_keyboard(qtbot):
    browser = TaskReviewBrowser()
    qtbot.addWidget(browser)
    browser.resize(240, 180)
    browser.show()
    qtbot.waitExposed(browser)
    actions = [("approve", "Approve"), ("changes", "Change"), ("reject", "Reject"),
               ("taskdiff", "Diff"), ("preview", "Preview")]
    browser.set_report_html("<p>Earlier chat</p>" * 20 + "<p>" + browser.review_buttons("T-1", actions) + "</p>")
    bar = browser.verticalScrollBar()
    bar.setValue(bar.maximum())
    QApplication.processEvents()
    buttons = review_buttons(browser)
    assert len({b.y() for b in buttons.values()}) > 1
    assert all(browser.viewport().rect().contains(b.geometry()) for b in buttons.values())
    bar.setValue(0)
    assert buttons["preview"].y() >= browser.viewport().height()

    browser.activateWindow()
    qtbot.waitUntil(browser.isActiveWindow)
    with qtbot.waitSignal(browser.reviewAction, check_params_cb=lambda a, t: (a, t) == ("taskdiff", "T-1")):
        buttons["taskdiff"].setFocus()
        qtbot.keyClick(buttons["taskdiff"], Qt.Key.Key_Space)
    assert browser.viewport().rect().contains(buttons["taskdiff"].geometry())
    browser.set_report_html(browser.review_buttons("T-1", actions[3:]))
    assert list(review_buttons(browser)) == ["taskdiff", "preview"]

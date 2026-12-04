"""Scratchpads in the app: an agent's turn fills its conversation's scratchpad (a card in the chat with its views,
and the header's Show scratchpad), which puts its model in the viewport under the scratchpad's bar; links in the
agent's reply glide the camera to a point of interest or switch the model (a proposal built on a scratch copy), and
open the scratchpad when it is hidden; the task's Approve or Reject releases it. Runs against the mock CLI
(tests/fake_claude.py)."""

import pytest
from PySide6.QtCore import Qt, QUrl
from PySide6.QtWidgets import QApplication

from gusset.app.capture import capture_window
from tests.ui.helpers import open_window

pytestmark = pytest.mark.gl


def run_turn(qtbot, w, text: str, timeout: int = 120000) -> None:
    w.agent.input.setPlainText(text)
    w.agent._on_send()
    qtbot.waitUntil(lambda: w.agents_idle(), timeout=timeout)


def click(w, href: str) -> None:
    """Click a link in the shown conversation: it must be in the transcript (the agent's reply or the card)."""
    assert f'href="{href}"' in w.agent.transcript.toHtml(), href
    w.agent.transcript.anchorClicked.emit(QUrl(href))


def camera_eye(w):
    eye = w.viewer.core.view.Camera().Eye()
    return eye.X(), eye.Y(), eye.Z()


def shown_ready(w, model: str):
    return lambda: (w.scratch is not None and w.scratch["model"] == model
                    and w.controller.shown_source.endswith(model if model != "project" else "project"))


@pytest.fixture
def scratch_task(qtbot, demo_project, fake_cli):
    w = open_window(qtbot, demo_project)
    w.resize(1600, 1000)
    qtbot.waitUntil(lambda: w.session.status is not None and w.session.status.ok, timeout=20000)
    run_turn(qtbot, w, "compare two cable hole sizes in a scratchpad")
    tasks = w.controller.tasks
    qtbot.waitUntil(lambda: tasks.get("T-1")["status"] == "proposed", timeout=60000)
    return w, tasks


@pytest.mark.pr_ui
def test_a_task_agents_scratchpad_shows_links_and_is_released_on_approve(qtbot, scratch_task, demo_project,
                                                                          evidence_dir):
    w, tasks = scratch_task
    pads = w.controller.scratchpads
    assert pads.get("T-1")["title"] == "Two cable hole sizes" and [p["id"] for p in pads.get("T-1")["proposals"]] == [
        "A", "B"]
    assert "sm.hole(8.5, at=(0, 18)" in (demo_project / "parts" / "bracket.py").read_text(encoding="utf-8")  # nothing applied
    # the card in T-1's conversation and the header's button; nothing opens by itself
    w.agent.show_conversation("T-1")
    assert w.scratch is None and not w.scratch_bar.isVisible()
    assert w.agent.scratch_button.isVisible() and w.agent.scratch_button.text() == "▣ Show scratchpad"
    assert "Scratchpad: Two cable hole sizes" in w.agent.transcript_text("T-1")
    assert "Show scratchpad" in w.agent.transcript.toPlainText()
    assert "Views: Cable hole · M5 screws" in w.agent.transcript.toPlainText()  # the card lists the views

    # Show scratchpad: proposal A in the viewport, the scratchpad's bar above it
    qtbot.mouseClick(w.agent.scratch_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(shown_ready(w, "A"), timeout=60000)
    assert w.scratch_bar.isVisible() and w.agent.scratch_button.text().startswith(
        "▣ Hide")
    assert w.viewer.width() >= 0.9 * w.center.width()  # the model has the whole centre: the words are in the chat
    qtbot.waitUntil(lambda: "sm.hole(10.5" in pads.proposal_service("T-1", "A").read_part("bracket")["source"])
    bar = [b.text() for b in w.scratch_bar.models.findChildren(type(w.scratch_bar.hide_button))]
    assert bar == ["Staged", "Project", "A · Ø10.5 for M8", "B · Ø12.5 for M10"]
    QApplication.processEvents()
    capture_window(w, w.viewer, evidence_dir / "scratchpad-shown.png")

    # a link in the agent's reply glides to the cable hole and highlights the bracket
    before = camera_eye(w)
    click(w, "gusset:view/hole")
    qtbot.waitUntil(lambda: bool(w.viewer.core.highlights) and not w.viewer.gliding, timeout=10000)
    assert camera_eye(w) != before and {r.split("/")[0] for r, _ in w.viewer.core.highlights} == {"bracket"}
    QApplication.processEvents()
    capture_window(w, w.viewer, evidence_dir / "scratchpad-link.png")
    # a link to proposal B switches the model; a view in the project model switches back to it first
    click(w, "gusset:model/B")
    qtbot.waitUntil(shown_ready(w, "B"), timeout=60000)
    click(w, "gusset:view/screws")
    qtbot.waitUntil(lambda: shown_ready(w, "project")() and bool(w.viewer.core.highlights), timeout=60000)
    assert {r.split("/")[0] for r, _ in w.viewer.core.highlights} == {"screw_1", "screw_2"}
    # a link opens a hidden scratchpad first
    qtbot.mouseClick(w.agent.scratch_button, Qt.MouseButton.LeftButton)
    assert w.scratch is None and not w.scratch_bar.isVisible()
    click(w, "gusset:view/hole")
    qtbot.waitUntil(lambda: shown_ready(w, "A")() and bool(w.viewer.core.highlights) and not w.viewer.gliding,
                    timeout=60000)
    assert w.scratch_bar.isVisible() and {r.split("/")[0] for r, _ in w.viewer.core.highlights} == {"bracket"}

    # Approve releases it: the bar closes, the button goes, the file and the proposals' copies are gone
    qtbot.waitUntil(lambda: not tasks.in_turn("T-1"), timeout=10000)
    w.task_action("approve", "T-1")
    qtbot.waitUntil(lambda: tasks.get("T-1")["status"] == "applied", timeout=60000)
    qtbot.waitUntil(lambda: w.scratch is None and "T-1" not in w.agent.scratchpads, timeout=10000)
    assert not w.scratch_bar.isVisible()
    assert pads.get("T-1") is None and not pads.staging("T-1").exists()
    assert "T-1" not in w.agent.scratchpads and w.controller.shown_source == "project"
    assert "sm.hole(10.5, at=(0, 18)" in (demo_project / "parts" / "bracket.py").read_text(encoding="utf-8")  # what was staged
    QApplication.processEvents()
    capture_window(w, w.viewer, evidence_dir / "scratchpad-released-approve.png")
    w.close()


def test_reject_releases_the_scratchpad_and_the_main_agent_has_its_own(qtbot, scratch_task, demo_project,
                                                                       evidence_dir):
    w, tasks = scratch_task
    pads = w.controller.scratchpads
    w.show_scratchpad("T-1")
    qtbot.waitUntil(shown_ready(w, "A"), timeout=60000)
    qtbot.waitUntil(lambda: not tasks.in_turn("T-1"), timeout=10000)
    w.task_action("reject", "T-1")
    qtbot.waitUntil(lambda: tasks.get("T-1")["status"] == "rejected", timeout=60000)
    qtbot.waitUntil(lambda: w.scratch is None and "T-1" not in w.agent.scratchpads, timeout=10000)
    assert pads.get("T-1") is None and "T-1" not in w.agent.scratchpads
    assert "sm.hole(8.5, at=(0, 18)" in (demo_project / "parts" / "bracket.py").read_text(encoding="utf-8")
    QApplication.processEvents()
    capture_window(w, w.viewer, evidence_dir / "scratchpad-released-reject.png")

    # the main agent's scratchpad: the project, kept until New chat
    w.agent.show_conversation("")
    run_turn(qtbot, w, "can you show how the bracket is held in the scratchpad?")
    qtbot.waitUntil(lambda: pads.get("main") is not None, timeout=10000)
    assert w.agent.scratch_button.isVisible()
    click(w, "gusset:view/screws")  # the link in the main agent's reply opens its scratchpad there
    qtbot.waitUntil(lambda: shown_ready(w, "project")() and bool(w.viewer.core.highlights), timeout=30000)
    assert {r.split("/")[0] for r, _ in w.viewer.core.highlights} == {"screw_1", "screw_2"}
    assert w.scratch_bar.label.text().count("the main agent") == 1
    w.agent._on_new_chat()
    qtbot.waitUntil(lambda: w.scratch is None and pads.get("main") is None, timeout=10000)
    assert not w.agent.scratch_button.isVisible()
    w.close()

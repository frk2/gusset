"""Scratchpads in the app: a task agent's scratchpad is its Diff, what it staged, shown as a diff (green added, red removed,
orange changed) beside the list of its changes and its Show me's; a Show me (a blue pill in the chat or the list)
glides the camera there, turns the other parts see-through and draws its notes and Gusset's measured dimensions;
the task's Approve or Reject releases it, and the main agent's shows the project. Runs against the mock CLI
(tests/fake_claude.py)."""

import pytest
from PySide6.QtCore import Qt, QUrl
from PySide6.QtWidgets import QApplication

from gusset.app.capture import capture_window
from gusset.app.flyin import SEE_THROUGH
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


def shown_me(w, key: str):
    core = w.viewer.core
    return lambda: ((w.showing_me or {}).get("key") == key and core.show_me_state is not None
                    and not w.viewer.gliding)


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
def test_a_task_scratchpad_is_its_staged_diff_with_show_mes(qtbot, scratch_task, demo_project, evidence_dir):
    w, tasks = scratch_task
    pads = w.controller.scratchpads
    assert pads.get("T-1")["title"] == "Cable hole for an M8 gland"
    assert "sm.hole(8.5, at=(0, 18)" in (demo_project / "parts" / "bracket.py").read_text(encoding="utf-8")
    # the card in T-1's conversation, the review bar's Diff and the reply's Show me pills; nothing opens by itself
    w.agent.show_conversation("T-1")
    assert w.scratch is None
    assert not hasattr(w.agent, "scratch_button")  # no ▣ Show scratchpad in the header: the review bar's Diff is it
    html = w.agent.transcript.toHtml()
    assert "Diff updated" in w.agent.transcript.toPlainText() and "Show diff ›" in w.agent.transcript.toPlainText()
    assert "Scratchpad" not in w.agent.transcript.toPlainText()
    assert html.count('href="gusset:view/hole"') >= 2 and "data:image/png;base64," in html  # pills, card and reply
    assert "Ø10.5 mm" in w.agent.transcript.toPlainText()  # the agent quotes Gusset's measurement
    bar = w.agent.review_bar_buttons
    qtbot.waitUntil(lambda: bar["reject"].isVisible(), timeout=10000)
    assert [b.text() for b in bar.values() if b.isVisible()] == ["Approve", "Reject", "Diff"]
    assert not bar["taskdiff"].isChecked()

    # Diff: the staged change as a diff, its numbered change and the agent's Show me's in the list; the button reads
    # Hide diff and a second click hides it, as Esc does
    qtbot.mouseClick(bar["taskdiff"], Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: w.scratch is not None and w.diff is not None and w.diff_list.isVisible(), timeout=60000)
    assert w.diff.get("scratch") and w.diff_bar.tag.isVisible() and w.diff_bar.tag.text() == "Diff"
    assert w.diff_bar.exit.text() == "Hide diff ✕"
    assert bar["taskdiff"].text() == "Hide diff" and bar["taskdiff"].isChecked()
    QApplication.processEvents()
    capture_window(w, w.viewer, evidence_dir / "diff-shown.png")
    qtbot.mouseClick(bar["taskdiff"], Qt.MouseButton.LeftButton)
    assert w.scratch is None and w.diff is None and not w.diff_bar.isVisible()
    assert bar["taskdiff"].text() == "Diff" and not bar["taskdiff"].isChecked()
    qtbot.mouseClick(bar["taskdiff"], Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: w.scratch is not None and w.diff is not None and w.diff_list.isVisible(), timeout=60000)
    assert bar["taskdiff"].text() == "Hide diff"
    keys = w.diff_list.keys()
    assert "view:hole" in keys and "view:screws" in keys
    changes = [it for it in w.diff_list.items if not it["key"].startswith("view:")]
    assert changes and all(it["kind"] in ("added", "removed", "changed") for it in changes)
    assert any("Ø10.5" in it["text"] for it in changes)
    QApplication.processEvents()
    capture_window(w, w.viewer, evidence_dir / "scratchpad-staged.png")

    # a Show me pill in the reply: the camera flies in as to a diff's change (app/flyin.py), what is in its way turns
    # see-through, the note and the measured Ø are drawn
    before = camera_eye(w)
    click(w, "gusset:view/hole")
    qtbot.waitUntil(shown_me(w, "view:hole"), timeout=15000)
    state = w.viewer.core.show_me_state
    assert camera_eye(w) != before and state["keep"] == ["bracket"] and not state["missing"]
    assert w.showing_me["fly"] is not None  # the fly-in as a diff's change: only what is in its way see-through
    assert [m["text"] for m in state["measured"]] == ["Ø10.5 mm"]
    assert w.diff_list.focus == "view:hole"
    QApplication.processEvents()
    capture_window(w, w.viewer, evidence_dir / "scratchpad-show-me.png")
    # the next one from the list's own pill; Esc puts the look back and keeps the camera
    w.diff_list.picked.emit("view:screws")
    qtbot.waitUntil(shown_me(w, "view:screws"), timeout=15000)
    assert set(w.viewer.core.show_me_state["keep"]) == {"screw_1", "screw_2"}
    eye = camera_eye(w)
    w.viewer.setFocus()
    qtbot.keyClick(w.viewer, Qt.Key.Key_Escape)  # the viewport's Esc shortcut (window._escape), not its key handler
    assert w.showing_me is None and w.viewer.core.show_me_state is None and camera_eye(w) == eye
    assert not w.viewer.core.guide_faded  # the fly-in's way has its finish again

    # Approve releases it: the list and bar close, the button goes, the file is gone
    qtbot.waitUntil(lambda: not tasks.in_turn("T-1"), timeout=10000)
    w.task_action("approve", "T-1")
    qtbot.waitUntil(lambda: tasks.get("T-1")["status"] == "applied", timeout=60000)
    qtbot.waitUntil(lambda: w.scratch is None and "T-1" not in w.agent.scratchpads, timeout=10000)
    assert not w.diff_list.isVisible() and pads.get("T-1") is None
    assert not w.agent.has_scratchpad("T-1")
    assert "sm.hole(10.5, at=(0, 18)" in (demo_project / "parts" / "bracket.py").read_text(encoding="utf-8")
    w.close()


@pytest.mark.pr_ui
def test_older_show_me_links_refresh_or_turn_gray(qtbot, scratch_task, evidence_dir):
    """After a change the older reply's links still work: a Show me the new scratchpad dropped shows on the model as
    it is now; one whose face is gone (the hole moved) is a gray pill and says why; after Approve the task's links
    show on the project."""
    from gusset.app.showme import _pill_data
    from gusset.app.theme import CURRENT

    w, tasks = scratch_task
    pads = w.controller.scratchpads
    w.agent.show_conversation("T-1")
    qtbot.waitUntil(lambda: not tasks.in_turn("T-1"), timeout=10000)
    run_turn(qtbot, w, "raise the cable hole 4 mm")
    qtbot.waitUntil(lambda: [v["id"] for v in (pads.get("T-1") or {}).get("views") or []] == ["raised"],
                    timeout=60000)
    qtbot.waitUntil(lambda: set(w.agent.gone_links.get("T-1") or {}) == {"hole"}, timeout=30000)
    assert "gone" in w.agent.gone_links["T-1"]["hole"]
    gray, blue = (_pill_data("cable hole", CURRENT.name, 2.0, gone)[0] for gone in (True, False))
    qtbot.waitUntil(lambda: gray in w.agent.transcript.toHtml(), timeout=5000)
    html = w.agent.transcript.toHtml()
    assert blue not in html and _pill_data("two M5 screws", CURRENT.name, 2.0, False)[0] in html

    # the older reply's screws: dropped by the new scratchpad, still on the model: it shows (refreshed)
    click(w, "gusset:view/screws")
    qtbot.waitUntil(shown_me(w, "view:screws"), timeout=60000)
    state = w.viewer.core.show_me_state
    assert set(state["keep"]) == {"screw_1", "screw_2"} and not state["missing"]
    assert [m["label"] for m in state["measured"]] == ["apart"]
    QApplication.processEvents()
    capture_window(w, w.viewer, evidence_dir / "older-link-refreshed.png")

    # the older reply's hole: its Ø10.5 wall at 18 mm is gone: nothing shows, the status bar says why
    w.end_show_me()
    click(w, "gusset:view/hole")
    assert w.showing_me is None and "no longer applies" in w.statusBar().currentMessage()
    QApplication.processEvents()
    capture_window(w, w.viewer, evidence_dir / "older-link-gray.png")

    # Approve releases the scratchpad: the task's links show on the project; the gone one stays gray
    qtbot.waitUntil(lambda: not tasks.in_turn("T-1"), timeout=10000)
    w.task_action("approve", "T-1")
    qtbot.waitUntil(lambda: tasks.get("T-1")["status"] == "applied", timeout=60000)
    qtbot.waitUntil(lambda: w.scratch is None and pads.get("T-1") is None, timeout=10000)
    w.agent.show_conversation("T-1")
    click(w, "gusset:view/raised")
    qtbot.waitUntil(shown_me(w, "view:raised"), timeout=30000)
    assert w.diff is None and [m["text"] for m in w.viewer.core.show_me_state["measured"]] == ["Ø10.5 mm"]
    qtbot.waitUntil(lambda: set(w.agent.gone_links.get("T-1") or {}) == {"hole"}, timeout=30000)
    w.close()


def test_reject_releases_the_scratchpad_and_the_main_agent_has_its_own(qtbot, scratch_task, demo_project,
                                                                       evidence_dir):
    w, tasks = scratch_task
    pads = w.controller.scratchpads
    w.show_scratchpad("T-1")
    qtbot.waitUntil(lambda: w.scratch is not None and w.diff is not None, timeout=60000)
    qtbot.waitUntil(lambda: not tasks.in_turn("T-1"), timeout=10000)
    w.task_action("reject", "T-1")
    qtbot.waitUntil(lambda: tasks.get("T-1")["status"] == "rejected", timeout=60000)
    qtbot.waitUntil(lambda: w.scratch is None and "T-1" not in w.agent.scratchpads, timeout=10000)
    assert pads.get("T-1") is None and w.diff is None
    assert "sm.hole(8.5, at=(0, 18)" in (demo_project / "parts" / "bracket.py").read_text(encoding="utf-8")

    # the main agent's scratchpad: the project, no diff colours, its Show me's; kept until New chat
    w.agent.show_conversation("")
    run_turn(qtbot, w, "can you show how the bracket is held in the scratchpad?")
    qtbot.waitUntil(lambda: pads.get("main") is not None, timeout=10000)
    assert not w.agent.review_bar.isVisible() and "Show me's updated" in w.agent.transcript.toPlainText()
    click(w, "gusset:view/screws")  # the pill in the main agent's reply opens its scratchpad there
    qtbot.waitUntil(lambda: w.scratch is not None and shown_me(w, "view:screws")(), timeout=30000)
    assert w.diff is None and w.controller.shown_source == "project"
    assert set(w.viewer.core.show_me_state["keep"]) == {"screw_1", "screw_2"}
    core = w.viewer.core
    assert w.showing_me["fly"] is not None  # the fly-in, as a diff's change
    assert not {"screw_1", "screw_2"} & set(w.showing_me["fly"].in_the_way)  # never in its own way
    assert all(core.ais[n].Transparency() < SEE_THROUGH - 1e-6 for n in ("screw_1", "screw_2"))
    # no diff bar above the viewport: the list beside it has the title and Hide
    assert not w.diff_bar.isVisible() and w.diff_list.isVisible()
    assert "Where the bracket is held" in w.diff_list.title.text() and w.diff_list.hide_button.isVisible()
    QApplication.processEvents()
    capture_window(w, w.viewer, evidence_dir / "scratchpad-main.png")
    w.agent._on_new_chat()
    qtbot.waitUntil(lambda: w.scratch is None and pads.get("main") is None, timeout=10000)
    w.close()


@pytest.mark.pr_ui
def test_the_main_agents_show_me_flies_in_and_its_list_hides_it(qtbot, demo_project, evidence_dir):
    """The main agent's Show me's: no bar above the viewport, the list beside it with the title and Hide ✕; a Show me
    on a face flies in as a diff's change does (app/flyin.py), only what is in its way see-through."""
    from gusset.scratchpad import MAIN

    w = open_window(qtbot, demo_project)
    w.resize(1600, 1000)
    top = {"component": "bracket", "topology": "face", "near": [12, 0, 1.6]}  # the base's top face
    w.controller.scratchpads.write(MAIN, "Base plate", views=[
        {"id": "base", "label": "Base top", "parts": ["bracket"], "refs": [top],
         "notes": [{"text": "Flat base", "at": top}]}])
    qtbot.waitUntil(lambda: "" in w.agent.scratchpads, timeout=10000)
    w.agent.show_conversation("")
    click(w, "gusset:view/base")
    qtbot.waitUntil(lambda: w.scratch is not None and shown_me(w, "view:base")(), timeout=30000)
    assert (w.showing_me or {}).get("fly") is not None  # the fly-in every zoom uses
    assert not w.diff_bar.isVisible() and w.diff_list.isVisible()
    assert w.diff_list.title.text() == "<b>Base plate</b>" and w.diff_list.hide_button.isVisible()
    assert w.viewer.core.show_me_state["missing"] == []
    QApplication.processEvents()
    capture_window(w, w.viewer, evidence_dir / "scratchpad-main-flyin.png")
    qtbot.mouseClick(w.diff_list.hide_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: w.scratch is None and not w.diff_list.isVisible(), timeout=10000)
    assert w.showing_me is None and not w.diff_list.hide_button.isVisible()
    w.close()


"""Bridge in the UI: the selection bar, variant cards, ghosts, Use (a shortcut: the agent applies the
variant in a task the user approves), undo and redo, and parts that are not in the assembly kept out of
the assembly view (mock CLI drives the agent turns)."""

import hashlib
import shutil

import pytest

from gusset.app.capture import capture_window
from tests.conftest import read_log
from tests.ui.helpers import approve_task, click_point, open_window

pytestmark = pytest.mark.gl


@pytest.mark.pr_ui
def test_variant_cards_offer_only_built_variants_and_forward_apply(qtbot):
    from gusset.app.bridge_panels import VariantCards

    cards = VariantCards()
    qtbot.addWidget(cards)
    cards.set_proposal({"id": "bridge-1", "variants": [
        {"letter": "A", "tag": "SHEET", "files": ["parts/bridge.py"]},
        {"letter": "B", "tag": "PRINTED", "error": "does not fit"},
    ]})
    assert cards.cards["A"].apply.isEnabled()
    assert not cards.cards["B"].apply.isEnabled()
    with qtbot.waitSignal(cards.previewChanged) as preview:
        cards.cards["A"].clicked.emit("A")
    assert preview.args == ["A"] and cards.cards["A"].property("selected")
    with qtbot.waitSignal(cards.applyRequested) as request:
        cards.cards["A"].apply.click()
    assert request.args == ["bridge-1", "A"]

PROMPT = "hold this bearing 58 mm above the plate; it has to be stiff"


def snapshot(root):
    return {p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest() for p in root.rglob("*")
            if p.is_file() and ".gusset" not in p.parts and "exports" not in p.parts}


def select_bearing_and_plate_top(w):
    """The bearing as a body (Bodies filter), then Ctrl+click the plate's top face."""
    w.filter_buttons["face"].setChecked(False)
    click_point(w, "bearing", (11.8, 0, 8))  # the outer ring's top
    w.filter_buttons["face"].setChecked(True)
    click_point(w, "base_plate", (60, 45, 2.032), toggle=True)
    return [r["id"] for r in w.controller.selection]


def frame_bridge(w):
    w.viewer.core.set_view("iso")
    w.viewer.core.fit_to(["bearing", "lever"])


@pytest.fixture
def project(bridge_project):
    # a part that is not in the assembly
    shutil.copy(bridge_project / "parts" / "lever.py", bridge_project / "parts" / "spare_lever.py")
    return bridge_project


def test_parts_not_in_the_assembly_stay_out_of_the_view(qtbot, project, fake_cli, evidence_dir):
    w = open_window(qtbot, project, count=4)
    qtbot.waitUntil(lambda: bool(w.assembly) and "spare_lever" in w.items, timeout=30000)
    assert set(w.tree.rows) == {"spare_lever"}
    assert "Not in assembly" in w.tree.tag_of("spare_lever")
    assert "spare_lever" not in w.viewer.core.items  # hidden from the assembly view
    assert set(w.viewer.core.items) == {"base_plate", "lever", "bearing"}
    capture_window(w, w.viewer, evidence_dir / "ui-not-in-assembly.png")
    # opening it from the tree shows it beside the assembly, and its DFM
    w.tree.setCurrentItem(w.tree.rows["spare_lever"])
    assert "spare_lever" in w.viewer.core.items and w.process_panel.property("item") == "spare_lever"
    # a part that is not in the assembly cannot be bridged
    click_point(w, "bearing", (11.8, 0, 8))
    w.viewer.select_body("spare_lever", add=True)
    assert w.selection_bar.isVisible() and not w.selection_bar.bridge.isEnabled()
    assert "not in the assembly" in w.selection_bar.why.text()


def test_bridge_cards_ghosts_apply_undo_redo(qtbot, project, fake_cli, evidence_dir):
    w = open_window(qtbot, project, count=4)
    qtbot.waitUntil(lambda: bool(w.assembly) and w.session.status is not None and w.session.status.ok,
                    timeout=30000)
    before = snapshot(project)
    ids = select_bearing_and_plate_top(w)
    assert ids[0] == "bearing/body" and ids[1].startswith("base_plate/face/")
    # the selection bar: "2 selected · Bridge · Mate · Ask…"
    assert w.selection_bar.isVisible() and w.selection_bar.bridge.isEnabled()
    assert "2 selected" in w.selection_bar.count.text()
    frame_bridge(w)
    capture_window(w, w.viewer, evidence_dir / "ui-bridge-selection.png")

    # Bridge sends the request with the chips; the agent proposes three variants
    w.agent.input.setPlainText(PROMPT)
    with qtbot.waitSignal(w.session.busyChanged, timeout=5000, check_params_cb=lambda b: b):
        w.selection_bar.bridge.click()
    qtbot.waitUntil(lambda: not w.session.busy, timeout=300000)
    qtbot.waitUntil(lambda: len(w.agent.variants.cards) == 3, timeout=30000)
    log = read_log(fake_cli)[-1]
    assert log["prompt"].startswith("Bridge: " + PROMPT) and "<gusset-selection>" in log["prompt"]
    assert [c["tool"] for c in log["tool_calls"]] == ["bridge_context", "propose_bridge", "render_view"]
    assert not any(c["is_error"] for c in log["tool_calls"]), log["tool_calls"]
    cards = w.agent.variants.cards
    text = w.agent.variants.text()
    assert "Sheet metal Z-bracket" in text and "Machined" in text and "Printed" in text and "flexes" in text
    for card in cards.values():
        assert card.apply.isEnabled() and " g" in card.mass.text()
    assert all(c.desc.textFormat() == c.desc.textFormat().RichText for c in cards.values())  # escaped, so rich text
    capture_window(w, w.viewer, evidence_dir / "ui-bridge-cards.png")

    # hovering a card shows its ghost: the part, its screws and the plate's new PEM holes
    w.viewer.clear_selection()  # the selection colour would hide the ghost
    for letter in "ABC":
        cards[letter].hovered.emit(letter)
        assert w.viewer.core.ghost_spec and len(w.viewer.core.ghosts) == 1 + 2 + 2  # part, 2 screws, 2 holes
        frame_bridge(w)
        capture_window(w, w.viewer, evidence_dir / f"ui-bridge-ghost-{letter}.png")
        cards[letter].left.emit(letter)
    assert w.viewer.core.ghosts == []
    cards["B"].clicked.emit("B")  # pinned: stays while the pointer is elsewhere
    assert w.agent.variants.pinned == "B" and w.viewer.core.ghost_spec["part"]["name"] == "bearing_block"
    assert snapshot(project) == before  # proposals never touch the project's files

    # Use B (a shortcut): the agent applies it in a new task; the part, its joints, screws and the plate's
    # PEM holes are staged, and the project changes only when the task is approved
    assert cards["B"].apply.text() == "Use"
    with qtbot.waitSignal(w.session.busyChanged, timeout=5000, check_params_cb=lambda b: b):
        cards["B"].apply.click()
    assert not any(c.apply.isEnabled() for c in cards.values())  # the agent is working
    qtbot.waitUntil(lambda: not w.session.busy, timeout=300000)
    log = read_log(fake_cli)[-1]
    assert log["prompt"].startswith("Use bridge variant B") and '"tool": "apply_bridge"' in log["prompt"]
    # one note on the new part is not enough: Gusset asks for the plate's holes and the screws too, and the agent
    # explains each and proposes again
    calls = log["tool_calls"]
    assert [(c["tool"], c["is_error"]) for c in calls] == [("apply_bridge", False), ("propose_task", True),
                                                           ("propose_task", False)], calls
    assert "no note explains it" in str(calls[1]["result"])
    qtbot.waitUntil(lambda: "bearing_block" in w.items and cards["B"].apply.text() == "Applied", timeout=120000)
    assert snapshot(project) == before and w.controller.previewing  # staged in T-1, previewed
    assert "Staged B in T-1" in w.agent.transcript_text()
    capture_window(w, w.viewer, evidence_dir / "ui-bridge-use-task.png")
    task = approve_task(qtbot, w)
    assert task["title"].startswith("Use bridge variant B")
    qtbot.waitUntil(lambda: "bearing_block" in w.items, timeout=120000)
    assert cards["B"].apply.text() == "Applied"
    assert w.viewer.core.ghosts == []
    w.tree.setCurrentItem(w.tree.instance_rows["bearing_block"])
    assert w.process_panel.property("item") == "bearing_block" and "MACHINED" in w.process_panel.toPlainText()
    assert w.bottom_tabs.tabText(w.bottom_tabs.indexOf(w.assembly_panel)) == "Assembly checks ✓"
    assert w.assembly["floating"] == [] and w.assembly["dof"]["total"] == 1
    assert {"bearing_block", "screw_m4x16_1", "screw_m4x16_2"} <= set(w.tree.instance_rows)
    assert "RIGID" in w.tree.joint_text("bearing_block_on_base_plate")
    # the Undo label follows once the queued "preview off" reaches the window (it can lag the approve)
    qtbot.waitUntil(lambda: "T-1: Use bridge variant B" in w.act_undo.text(), timeout=10000)
    assert w.act_undo.isEnabled() and w.act_undo.shortcut().toString() == "Ctrl+Z"
    frame_bridge(w)
    capture_window(w, w.viewer, evidence_dir / "ui-bridge-applied.png")
    applied = snapshot(project)

    # Ctrl+Z: one step back, every file byte-for-byte; Ctrl+Shift+Z: again
    w.act_undo.trigger()
    qtbot.waitUntil(lambda: "bearing_block" not in w.items, timeout=120000)
    assert snapshot(project) == before
    assert w.assembly["floating"] == ["bearing"] and "T-1: Use bridge variant B" in w.act_redo.text()
    # every panel follows the undo: the DFM panel no longer shows the removed part, the checks are
    # the floating bearing's, and the cards can be applied again (the proposal is still valid)
    qtbot.waitUntil(lambda: cards["B"].apply.text() == "Use", timeout=30000)
    assert w.process_panel.property("item") != "bearing_block"
    assert "bearing_block" not in w.process_panel.toPlainText()
    assert w.bottom_tabs.tabText(w.bottom_tabs.indexOf(w.assembly_panel)) != "Assembly checks ✓"
    assert all(c.apply.isEnabled() for c in cards.values()) and "applied" not in w.agent.variants.text()
    frame_bridge(w)
    capture_window(w, w.viewer, evidence_dir / "ui-bridge-undo.png")
    assert w.act_redo.isEnabled() and w.act_redo.shortcut().toString() == "Ctrl+Shift+Z"
    w.act_redo.trigger()
    qtbot.waitUntil(lambda: "bearing_block" in w.items, timeout=120000)
    assert snapshot(project) == applied and w.assembly["floating"] == []
    qtbot.waitUntil(lambda: cards["B"].apply.text() == "Applied", timeout=30000)
    assert not any(c.apply.isEnabled() for c in cards.values())
    # undo again and use A from its card: the undone proposal applies, in a second task
    w.act_undo.trigger()
    qtbot.waitUntil(lambda: "bearing_block" not in w.items and cards["A"].apply.isEnabled(), timeout=120000)
    cards["A"].apply.click()
    approve_task(qtbot, w, timeout=300000)
    qtbot.waitUntil(lambda: "bearing_bracket" in w.items and cards["A"].apply.text() == "Applied", timeout=120000)
    assert w.controller.tasks.get("T-2")["title"].startswith("Use bridge variant A")
    assert w.assembly["floating"] == []
    capture_window(w, w.viewer, evidence_dir / "ui-bridge-undo-reapply.png")

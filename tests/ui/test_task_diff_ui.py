"""The whole-task diff in the app: a task that changes two parts and the assembly (a joint's value, a fastener
removed) shows its assembly changes on the report with the note numbers; Diff in the Tasks tab shows every
part the task touched in place, the list of changes beside the viewport and the rest of the assembly dimmed.
A group replays its parts, removals first. A change clicked in the list is shown
alone and framed; the diff's view is an ordinary viewport (selection, Measure, Dimension, the reference tools);
there is no part navigation in the diff; marks pick the diffed parts' faces; the agent's render_view(diff="T-1")
draws the captions and outlines. Runs against the mock CLI (tests/fake_claude.py)."""

import base64
import json

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QWidget

from gusset.app.capture import capture_window
from tests.conftest import read_log
from tests.ui.helpers import chat_text, open_window, review_buttons
from tests.ui.test_diff_ui import run_turn, share, task

pytestmark = pytest.mark.gl


@pytest.mark.pr_ui
def test_task_diff_lists_full_notes_without_covering_holes(qtbot, demo_project, fake_cli, evidence_dir):
    w = open_window(qtbot, demo_project)
    w.resize(1600, 1000)
    call = w.controller.call_tool
    call("edit_part", {"name": "bracket", "reason": "Vent the enclosure.", "find": "result = sm.part()",
                       "replace": "sm.hole(3.5, at=[(16, -10), (16, 10)], on=base)\nresult = sm.part()"})
    call("edit_part", {"name": "bracket", "reason": "Clear the cable gland.",
                       "find": "sm.hole(8.5,", "replace": "sm.hole(10.5,"})
    long_note = "Two vent holes Ø3.5 in the base, 20 mm apart, open above the mounting surface"
    call("propose_task", {"title": "Bracket ventilation and cable opening", "changes": [
        {"part": "bracket", "what": long_note},
        {"part": "bracket", "what": "Cable hole Ø8.5 → Ø10.5"},
    ]})
    w.agent_dock.raise_()
    qtbot.waitUntil(lambda: "taskdiff" in review_buttons(w.agent), timeout=5000)
    assert all(w.agent.transcript.viewport().rect().contains(b.geometry())
               for b in review_buttons(w.agent).values())
    capture_window(w, w.viewer, evidence_dir / "numbered-notes-card.png")
    qtbot.waitUntil(lambda: w.diff is not None and w.diff["spec"].get("proposed") is True, timeout=60000)
    capture_window(w, w.viewer, evidence_dir / "numbered-notes-diff.png")
    body = w.viewer.core.diff_spec["bodies"][0]
    assert sorted((p["label"], p["text"]) for p in body["pins"]) == [
        ("1", long_note), ("2", "Cable hole Ø8.5 → Ø10.5")]
    core = w.viewer.core
    assert [(it["label"], it["text"]) for it in w.diff_list.items] == [
        ("1", long_note), ("2", "Cable hole Ø8.5 → Ø10.5")]
    assert [it["reason"] for it in w.diff_list.items] == ["Vent the enclosure.", "Clear the cable gland."]
    assert w.diff_list.isVisible() and w.diff_list.count.text() == "2 changes"
    assert not core.diff_callouts.pins
    assert len(core._item_anchors(core.diff_items[0])) == 2
    tip = w.diff_list.list.item(0).toolTip()
    assert long_note in tip
    assert w.findChild(QWidget, "diffSide") is None


def test_whole_task_diff(qtbot, demo_project, fake_cli, evidence_dir):
    w = open_window(qtbot, demo_project)
    w.resize(1600, 1000)
    qtbot.waitUntil(lambda: w.session.status is not None and w.session.status.ok, timeout=20000)

    # 1. one task: the bracket's hole, the knob's fillet, shaft_spin turned 90°, screw_2 removed
    run_turn(qtbot, w, "gland, grip and knob: make room for the gland and turn the knob")
    qtbot.waitUntil(lambda: task(w)["status"] == "proposed" and bool(task(w)["revisions"][-1].get("images")),
                    timeout=60000)
    log = read_log(fake_cli)[-1]
    assert not any(c["is_error"] for c in log["tool_calls"]), [c for c in log["tool_calls"] if c["is_error"]]
    render = next(c for c in log["tool_calls"] if c["tool"] == "render_view")  # the agent saw the whole task
    assert "exception" not in log, log.get("exception")
    rev = task(w)["revisions"][-1]
    assert [(c["pin"], c["text"]) for c in rev["assembly"]["changes"]] == [
        (3, "shaft_spin: angle 0 → 90° (moves shaft, knob, knob_set_screw)"), (4, "− fastener screw_2 from bracket")]
    qtbot.waitUntil(lambda: "taskdiff" in review_buttons(w.agent), timeout=5000)
    # a turn ends at the CLI's result event, read with the agent's reply: the panel draws that reply on its next
    # (deferred) render, just after the agents are idle
    qtbot.waitUntil(lambda: "Staged T-1" in chat_text(w), timeout=5000)
    assert "3 shaft_spin: angle 0 → 90°" in chat_text(w)
    capture_window(w, w.viewer, evidence_dir / "task-diff-report-card.png")

    # 2. the Tasks tab's Diff button: every touched part in place, the rest dimmed, the assembly's pins
    w.task_action("show", "T-1")
    qtbot.waitUntil(lambda: "taskdiff" in review_buttons(w.tasks_panel.detail), timeout=5000)
    qtbot.mouseClick(review_buttons(w.tasks_panel.detail)["taskdiff"], Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: w.diff is not None and w.viewer.core.diff_spec is not None, timeout=60000)
    core = w.viewer.core
    assert w.diff is not None and w.diff["scope"] == "task" and w.diff["task"] == "T-1"
    assert w.controller.previewing  # an open task: the rest is its staged project
    spec = core.diff_spec
    assert spec["mode"] == "overlay" and set(spec["hide"]) == {"bracket", "knob", "shaft", "knob_set_screw", "screw_2"}
    assert [(p["label"], p["text"]) for p in spec["pins"]] == [
        ("3", "Knob turned to 90° on shaft_spin"), ("4", "Dropped screw_2")]
    assert [b["label"] for b in spec["bodies"] if b.get("label")] == ["bracket · changed", "knob · changed"]
    for name in core.items:
        shown = core.context.IsDisplayed(core.ais[name])
        if name in core._diff_swapped:  # the diff's build of it, in its place: an ordinary body
            assert name in spec["hide"] and shown and core.ais[name] is not core._diff_swapped[name][1], name
        elif name in spec["hide"]:
            assert not shown, name
        else:
            assert shown and core.ais[name].Transparency() == pytest.approx(0.85, abs=0.01), name
    assert {"bracket", "knob"} <= set(core._diff_swapped)
    rows = [(it["label"], it["kind"]) for it in w.diff_list.items]
    assert rows[:4] == [("1", "changed"), ("2", "added"), ("3", "changed"), ("4", "removed")], rows
    assert not core.diff_callouts.pins
    assert not w.diff_bar.mode_buttons["side"].isVisible()  # side by side is for one part
    assert w.findChild(QWidget, "diffSide") is None
    assert w.findChild(QWidget, "diffScope_part") is None
    assert w.diff.get("scratch") and "T-1 · proposed" in w.diff_bar.title.text()  # an open task: its scratchpad
    overlay = evidence_dir / "task-diff-viewer-overlay.png"
    capture_window(w, w.viewer, overlay)
    w.flip_diff()
    assert core.diff_spec["mode"] == "before"
    capture_window(w, w.viewer, evidence_dir / "task-diff-viewer-before.png")
    w.flip_diff()
    assert core.diff_spec["mode"] == "after"
    w.set_diff_mode("overlay")

    # 2b. one change alone: the camera glides to frame it, no bubbles, the list says which
    whole = core.camera()
    w.diff_list.list.setCurrentRow(2)  # 3: the knob turned on shaft_spin
    assert w.diff_list.parents[w.diff["focus"]] == "3" and core.diff_spec["focus"] == w.diff["focus"]
    assert not core.diff_callouts.bubbles and core.diff_focus_box is not None
    assert w.diff_list.count.text() == "3 of 4" and w.diff_list.all.isVisible()
    assert core.camera().Scale() < whole.Scale()  # closer in
    capture_window(w, w.viewer, evidence_dir / "task-diff-one-change.png")
    w.diff_list.step(1)
    assert w.diff_list.parents[w.diff["focus"]] == "4"
    qtbot.keyClick(w.viewer, Qt.Key.Key_Escape)  # back to every change
    assert w.diff["focus"] is None and not core.diff_callouts.pins and not w.diff_list.all.isVisible()

    # 2c. the diff's view is an ordinary viewport: a click selects the knob's shown build as the knob; Measure picks it
    x, y = w.viewer.point_to_widget("knob", (0, 0, 12)).toTuple()
    w.viewer.click_at(x, y)
    assert [r["component"] for r in core.selection()] == ["knob"]
    w.viewer.clear_selection()
    w.act_measure.setChecked(True)
    w.viewer.hover_at(x, y)
    assert core.snapper.hover is not None and core.snapper.hover["component"] == "knob"
    w.viewer.click_at(x, y)
    assert [p["component"] for p in core.snapper.picks] == ["knob"]
    w.act_measure.setChecked(False)
    w.set_reference_tool("plane")  # the primary planes show while a reference tool is on
    assert core.annotations.drawn["primary"]
    w.set_reference_tool(None)
    assert not core.annotations.drawn["primary"]

    # 3. marks on the whole task pick the diffed parts' faces (the knob's staged build here)
    x, y = core.project("knob", (0, 0, 12))
    refs = core.pick_refs([(x, y)])
    assert refs and refs[0]["component"] == "knob" and refs[0]["build"] == "after", refs

    # 4. Clicking geometry in a whole-task diff keeps that scope. A report link can still open a specific part.
    w.viewer.click_at(x, y)
    assert w.diff["scope"] == "task" and "bodies" in core.diff_spec
    w.task_action("diff", "T-1/knob")
    assert w.diff["scope"] == "part" and core.diff_spec["part"] == "knob"
    assert w.diff_bar.mode_buttons["side"].isVisible()
    w.exit_diff()
    assert core.diff_spec is None and all(core.context.IsDisplayed(a) for a in core.ais.values())

    # 5. approve: the outlines name the versions; the agent's render_view(diff="T-1") draws the task
    w.task_action("approve", "T-1")
    qtbot.waitUntil(lambda: task(w)["status"] == "applied", timeout=60000)
    qtbot.waitUntil(lambda: not w.controller.previewing, timeout=10000)
    w.task_action("taskdiff", "T-1")
    assert [b["label"] for b in core.diff_spec["bodies"] if b.get("label")] == ["bracket v1 → v2", "knob v1 → v2"]
    capture_window(w, w.viewer, evidence_dir / "task-diff-viewer-applied.png")
    w.exit_diff()
    out = w.controller.call_tool("render_view", {"view": "iso", "width": 800, "height": 560, "diff": "T-1"})
    assert [(c["n"], c["part"]) for c in out["changes"]] == [(1, "bracket"), (2, "knob"), (3, "assembly"),
                                                            (4, "assembly")]
    pic = evidence_dir / "task-diff-render-view.png"
    pic.write_bytes(base64.b64decode(out["png_base64"]))
    assert share(pic, "added") > 0.002 and share(pic, "removed") > 0.0003
    assert core.diff_spec is None  # the render left the viewer as it was
    (evidence_dir / "task-diff-spec.json").write_text(json.dumps(
        {"groups": spec["groups"], "pins": spec["pins"], "hide": spec["hide"], "agent_render": render["result"]
         if isinstance(render["result"], str) else "image"}, indent=1, ensure_ascii=False), encoding="utf-8")


@pytest.mark.pr_ui
def test_reason_groups_and_member_flights(qtbot, demo_project, fake_cli, evidence_dir, monkeypatch):
    """One purpose spanning a part, a removal and a purchase. Another moves a joint."""
    from gusset.agent.control import ControlClient, ControlError
    from gusset.service import ServiceError
    from tests.ui.test_staged_ui import _call

    w = open_window(qtbot, demo_project)
    w.resize(1540, 980)
    tasks = w.controller.tasks
    tasks.start("Make room for a cable")
    qtbot.waitUntil(lambda: w.controller.preview_id == "T-1", timeout=60000)
    why = ("Give the cable gland room to pass through the bracket and clear the mounting hardware. "
           "Use a shorter screw so the cable jacket cannot rub against its tip.")
    server = w.controller.control
    client = ControlClient(server.address, server.token)
    try:
        with pytest.raises(ControlError, match="reason"):
            client.call("remove", name="screw_2", _agent="T-1")
        for what in ("", "changed", why):
            with pytest.raises(ControlError, match="what"):
                client.call("remove", name="screw_2", _agent="T-1", reason=why, what=what)
    finally:
        client.close()
    with pytest.raises(ServiceError, match="reason"):
        _call(qtbot, w, "remove", name="screw_2", reason="   ")
    assert not tasks.changed_files()
    _call(qtbot, w, "edit_part", name="bracket", find="sm.hole(8.5,", replace="sm.hole(10.5,", reason=why)
    _call(qtbot, w, "remove", name="screw_2", reason=why)
    _call(qtbot, w, "place", component="shcs/M5-0.8", choices={"length": 10}, name="short_screw",
          title="Socket screw", use="holds the bracket down", target="bracket/face/11", comes_from="above",
          intent="Secure the bracket", reason=why)
    _call(qtbot, w, "edit_joint", name="shaft_spin", offset=-3, comes_from="above",
          intent="Seat the shaft", reason="Align the shaft with the bearing.")
    panel = w.diff_list
    qtbot.waitUntil(lambda: w.diff is not None and panel.isVisible() and len(panel.items) == 2, timeout=30000)
    assert len(panel.items) == 2, [(it["reason"], it["text"]) for it in panel.items]
    mixed = next(it for it in panel.items if it["reason"] == why)
    assert {m["kind"] for m in mixed["children"]} == {"added", "removed", "changed"}
    assert any("offset Z -2 → -3 mm" in m["text"] for it in panel.items for m in it["children"])
    row = next(r for key, _, r in panel.rows if key == mixed["key"])
    assert "Ø8.5 → Ø10.5 mm" in row.members[0].text.text()
    pictures = [b for b in row.members if b.image_key]
    assert len(pictures) == len(row.members) == 3
    for name in ("screw_2", "short_screw"):
        label = next(b.text.text() for b in pictures if name in b.text.text())
        assert label.startswith(f"<b>{name}</b>") and "McMaster-Carr" not in label
    qtbot.waitUntil(lambda: all(not b.picture.pixmap().isNull() for b in pictures), timeout=10000)
    assert row.height() >= sum(button.height() for button in row.members) + row.text.height()
    for width in (218, 300):
        panel.setFixedWidth(width)
        qtbot.wait(120)
        panel.grab().save(str(evidence_dir / f"reasons-{width}.png"))
        assert row.text.height() >= row.text.heightForWidth(row.text.width())
    core = w.viewer.core
    assert not core.diff_callouts.pins and "screw_2" not in core.diff_owner.values()
    monkeypatch.setenv("GUSSET_REDUCED_MOTION", "0")
    qtbot.mouseClick(row.text, Qt.MouseButton.LeftButton)
    play = w.stage_motion
    assert play.current.kind == "removed"
    assert [play.current.item.name, *(t.item.name for t in play.queue)] == ["screw_2", "bracket", "short_screw"]
    assert w.diff_bubble.isVisible() and why in w.diff_bubble.toPlainText()
    for name in ("bracket", "screw_2", "short_screw", "short_screw"):
        child = next(m for m in mixed["children"] if m["subjects"] == [name])
        button = next(b for b in row.members if b.key == child["key"])
        previous = play.current
        qtbot.mouseClick(button, Qt.MouseButton.LeftButton)
        assert play.current is not previous and play.current.item.name == name and not play.queue
        assert not core.diff_callouts.pins
        assert ("screw_2" in core.diff_owner.values()) == (name == "screw_2")
        assert core.diff_focus_about == [name] and core.diff_focus_box is not None
        text = w.diff_bubble.toPlainText()
        assert text.startswith(name) and why in text and "Joints" in text
        if name != "bracket":
            assert "McMaster-Carr" in text and f"M5 × {12 if name == 'screw_2' else 10}" in text
    qtbot.mouseClick(w.viewer, Qt.MouseButton.MiddleButton)
    qtbot.waitUntil(lambda: not play.playing, timeout=1000)
    assert not play.hidden and not play.copies and w.diff_bubble.isVisible()
    qtbot.mouseClick(panel.all, Qt.MouseButton.LeftButton)
    assert not w.diff_bubble.isVisible()
    w.close()


@pytest.mark.pr_ui
def test_hand_edit_and_earlier_review(qtbot, demo_project, fake_cli):
    """The Dimension tool's direct path through the sandbox, with no agent or proposal note."""
    from gusset.history import History
    from gusset.taskdiff import change_items

    w = open_window(qtbot, demo_project)
    tasks = w.controller.tasks
    tasks.start("Measure the mounting hole")
    qtbot.waitUntil(lambda: w.controller.preview_id == "T-1", timeout=60000)
    service = tasks.sandbox("T-1")
    service.add_dimension("mounting_hole", "bracket/face/10", kind="diameter", direct=True)
    reason = "Record the requested dimension mounting_hole."
    assert History(service.root).reasons()["assembly:mounting_hole"] == reason
    service.undo()
    assert not service.history.reasons()
    service.redo()
    spec = tasks.scratch_spec("T-1")
    row, = change_items(spec)
    assert row["reason"] == reason
    assert "5.5" in row["children"][0]["text"]
    # A saved pin predating staging reasons still opens and uses its original note.
    pin, = spec["pins"]
    pin.pop("reason")
    pin.pop("members")
    pin["why"] = "Check the mounting clearance."
    w.diff_list.set_items(change_items(spec))
    assert w.diff_list.items[0]["reason"] == pin["why"]
    w.close()

"""The whole-task diff in the app: a task that changes two parts and the assembly (a joint's value, a fastener
removed) shows its assembly changes on the report with the note numbers; Diff in the Tasks tab shows every
part the task touched in place, outlined and named, the instances it moved or removed, short notes on the model and
the rest of the assembly dimmed; Part and Whole task switch between one part and the task; marks pick the diffed parts'
faces; the agent's render_view(diff="T-1") draws the same. Runs against the mock CLI (tests/fake_claude.py)."""

import base64
import json

import pytest
from OCP.AIS import AIS_TextLabel
from PySide6.QtCore import Qt

from gusset.app.capture import capture_window
from tests.conftest import read_log
from tests.ui.helpers import open_window, review_buttons
from tests.ui.test_diff_ui import run_turn, share, task

pytestmark = pytest.mark.gl


def test_task_diff_calls_out_each_note_once(qtbot, demo_project, fake_cli, evidence_dir):
    w = open_window(qtbot, demo_project)
    w.resize(1600, 1000)
    call = w.controller.call_tool
    call("edit_part", {"name": "bracket", "find": "result = sm.part()",
                       "replace": "sm.hole(3.5, at=[(16, -10), (16, 10)], on=base)\nresult = sm.part()"})
    call("edit_part", {"name": "bracket", "find": "sm.hole(8.5,", "replace": "sm.hole(10.5,"})
    call("propose_task", {"title": "Bracket ventilation and cable opening", "changes": [
        {"part": "bracket", "what": "Two vent holes Ø3.5"},
        {"part": "bracket", "what": "Cable hole Ø8.5 → Ø10.5"},
    ]})
    w.agent_dock.raise_()
    qtbot.waitUntil(lambda: "taskdiff" in review_buttons(w.agent.transcript), timeout=5000)
    assert all(w.agent.transcript.viewport().rect().contains(b.geometry())
               for b in review_buttons(w.agent.transcript).values())
    capture_window(w, w.viewer, evidence_dir / "numbered-notes-card.png")
    qtbot.mouseClick(review_buttons(w.agent.transcript)["taskdiff"], Qt.MouseButton.LeftButton)
    capture_window(w, w.viewer, evidence_dir / "numbered-notes-diff.png")
    body = w.viewer.core.diff_spec["bodies"][0]
    assert sorted((p["label"], p["text"]) for p in body["pins"]) == [
        ("1", "Two vent holes Ø3.5"), ("2", "Cable hole Ø8.5 → Ø10.5")]
    labels = {a.Text().ToExtString().strip() for a in w.viewer.core.diff_ais if isinstance(a, AIS_TextLabel)}
    assert {"1 · Two vent holes Ø3.5", "2 · Cable hole Ø8.5 → Ø10.5"} <= labels
    assert w.diff_side.changes.isHidden() and w.diff_side.changes_label.isHidden()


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
    qtbot.waitUntil(lambda: "taskdiff" in review_buttons(w.agent.transcript), timeout=5000)
    chat = w.agent.transcript.toPlainText()
    assert "Staged T-1" in chat and "3 shaft_spin: angle 0 → 90°" in chat
    assert "found: shaft_spin: angle 0 → 90° (moves shaft, knob, knob_set_screw)" in chat
    assert "found: − fastener screw_2 from bracket" in chat
    capture_window(w, w.viewer, evidence_dir / "task-diff-report-card.png")

    # 2. the Tasks tab's Diff button: every touched part in place, the rest dimmed, the assembly's pins
    w.task_action("show", "T-1")
    qtbot.waitUntil(lambda: "taskdiff" in review_buttons(w.tasks_panel.detail), timeout=5000)
    qtbot.mouseClick(review_buttons(w.tasks_panel.detail)["taskdiff"], Qt.MouseButton.LeftButton)
    core = w.viewer.core
    assert w.diff is not None and w.diff["scope"] == "task" and w.diff["task"] == "T-1"
    assert w.controller.previewing  # an open task: the rest is its staged project
    spec = core.diff_spec
    assert spec["mode"] == "overlay" and set(spec["hide"]) == {"bracket", "knob", "shaft", "knob_set_screw", "screw_2"}
    assert [(p["label"], p["text"]) for p in spec["pins"]] == [
        ("3", "Knob turned to 90° on shaft_spin"), ("4", "Dropped screw_2: one screw holds the bracket")]
    assert [b["label"] for b in spec["bodies"] if b.get("label")] == ["bracket · changed", "knob · changed"]
    for name in core.items:
        shown = core.context.IsDisplayed(core.ais[name])
        if name in spec["hide"]:
            assert not shown, name
        else:
            assert shown and core.ais[name].Transparency() == pytest.approx(0.85, abs=0.01), name
    assert w.diff_bar.scope_buttons["task"].isChecked() and w.diff_bar.scope_buttons["part"].isVisible()
    assert not w.diff_bar.mode_buttons["side"].isVisible()  # side by side is for one part
    assert [w.diff_side.versions.item(i).text() for i in range(w.diff_side.versions.count())] == [
        "bracket · changed", "knob · changed"]
    assert w.diff_side.changes.isHidden() and w.diff_side.changes_label.isHidden()
    assert "Diff T-1</b> rev 1 · 2 parts, 2 in assembly" in w.diff_bar.title.text()
    overlay = evidence_dir / "task-diff-viewer-overlay.png"
    capture_window(w, w.viewer, overlay)
    w.flip_diff()
    assert core.diff_spec["mode"] == "before"
    capture_window(w, w.viewer, evidence_dir / "task-diff-viewer-before.png")
    w.flip_diff()
    assert core.diff_spec["mode"] == "after"
    w.set_diff_mode("overlay")

    # 3. marks on the whole task pick the diffed parts' faces (the knob's staged build here)
    x, y = core.project("knob", (0, 0, 12))
    refs = core.pick_refs([(x, y)])
    assert refs and refs[0]["component"] == "knob" and refs[0]["build"] == "after", refs

    # 4. a part in the side list: its own diff; Whole task: back to the task
    w.diff_side.versions.itemClicked.emit(w.diff_side.versions.item(1))
    assert w.diff["scope"] == "part" and w.diff["part"] == "knob" and core.diff_spec["part"] == "knob"
    assert w.diff_bar.mode_buttons["side"].isVisible() and w.diff_bar.scope_buttons["part"].isChecked()
    w.diff_bar.scope_buttons["task"].click()
    assert w.diff["scope"] == "task" and "bodies" in core.diff_spec
    w.diff_bar.scope_buttons["part"].click()
    assert w.diff["scope"] == "part" and w.diff["part"] == "knob"  # the part last shown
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

"""The one STEP import action asks Bought/Made, then sends Made to task review."""

from __future__ import annotations

import json
import math

import pytest
from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QDialogButtonBox, QFileDialog, QPushButton

from gusset.app.capture import capture_window
from gusset.app.components_panel import ImportDialog
from tests.conftest import read_log
from tests.ui.helpers import approve_task, open_window, review_buttons

pytestmark = pytest.mark.gl


@pytest.mark.pr_ui
def test_step_import_choices_and_agent_availability(qtbot):
    dialog = ImportDialog("cover.step", agent_reason="The agent is working.")
    qtbot.addWidget(dialog)
    done = dialog.buttons.button(QDialogButtonBox.StandardButton.Ok)
    assert not dialog.kind_bought.isChecked() and not dialog.made and not done.isEnabled()
    dialog.kind_made.click()
    assert dialog.made and done.text() == "Send to agent" and not done.isEnabled()
    assert dialog.error.text() == "The agent is working."
    dialog.kind_bought.click()
    assert done.isEnabled() and dialog.bought_box.isVisibleTo(dialog)
    assert not dialog.made_box.isVisibleTo(dialog)
    assert dialog.values()["path"] == "cover.step"

    vendor = ImportDialog("12345A678_Flanged Bushing.STEP", agent_available=True)
    qtbot.addWidget(vendor)
    assert vendor.kind_bought.isChecked() and not vendor.kind_made.isEnabled()
    assert vendor.values()["vendor"] == "mcmaster"


@pytest.mark.pr_ui
def test_import_made_step_routes_into_review(qtbot, plate_project, my_library, step_files, fake_cli, evidence_dir,
                                            monkeypatch):
    w = open_window(qtbot, plate_project, count=1)
    w.resize(1600, 1030)
    w.resizeDocks([w.agent_dock], [560], Qt.Orientation.Horizontal)
    qtbot.waitUntil(lambda: w.shortcut_ready()[0] and bool(w.assembly) and w.assembly.get("ok"), timeout=60000)
    insert = next(act.menu() for act in w.menuBar().actions() if act.text() == "&Insert")
    assert [a.text() for a in insert.actions() if "STEP" in a.text()] == ["Import STEP…"]
    source = step_files["made_assembly"]
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *a: (str(source), ""))
    original_assembly = (plate_project / "assembly.py").read_bytes()

    def choose_made():
        dialog = w.import_dialog
        try:
            assert not dialog.made and not dialog.kind_bought.isChecked()
            capture_window(dialog, None, evidence_dir / "ui-step-import-choice.png")
            dialog.kind_made.click()
            assert dialog.made_box.isVisible() and not dialog.bought_box.isVisible()
            assert dialog.values() == {"kind": "made", "path": str(source)}
            capture_window(dialog, None, evidence_dir / "ui-step-import-made.png")
            dialog.buttons.button(QDialogButtonBox.StandardButton.Ok).click()
        finally:
            if dialog.isVisible():
                dialog.reject()

    QTimer.singleShot(0, choose_made)
    w.act_import_step.trigger()

    tasks = w.controller.tasks
    qtbot.waitUntil(lambda: not tasks.turn_active and not w.session.busy, timeout=60000)
    assert tasks.open_id is not None, w.agent.transcript_text()
    task = tasks.get(tasks.open_id)
    assert task["status"] == "proposed"
    assert task["title"] == "Import plate_and_pin.step as made parts"
    assert (plate_project / "assembly.py").read_bytes() == original_assembly
    assert not (plate_project / "parts" / "cut_plate.step").exists()
    assert (tasks.sandbox_root(task["id"]) / "parts" / "cut_plate.step").is_file()
    assert (tasks.sandbox_root(task["id"]) / "parts" / "pivot_pin.step").is_file()
    names = {"cut_plate", "pivot_pin"}
    qtbot.waitUntil(lambda: names <= w.tree.instance_rows.keys() and "Suggested 6061-T6" in w.agent.transcript_text()
                    and "approve" in review_buttons(w.agent.transcript), timeout=30000)
    rev = task["revisions"][-1]
    assert rev["images"].keys() == names
    assert all(set(images) == {"after"} for images in rev["images"].values())
    text = w.agent.transcript.toPlainText()
    assert "View part" in text
    assert "before" not in text.lower() and "?" not in text and "Unexplained" not in text
    assert {p["after"]["dfm"]["errors"] for p in rev["parts"]} == {0}
    w.viewer.fit()
    capture_window(w, w.viewer, evidence_dir / "ui-step-import-task.png")
    calls = [c for run in read_log(fake_cli) for c in run.get("tool_calls", [])]
    assert [c["tool"] for c in calls] == ["inspect_step_parts", "import_step_parts", "check_assembly", "propose_task"]
    assert not any(c["is_error"] for c in calls)
    assert all(p["changes"][0]["why"] for p in calls[-1]["result"]["parts"])

    additions = review_buttons(w.agent.transcript)["taskdiff"]
    assert additions.text() == "View additions"
    additions.click()
    assert w.diff["scope"] == "task" and w.diff["mode"] == "after"
    assert "Additions" in w.diff_bar.title.text()
    assert all(btn.isHidden() for btn in w.diff_bar.mode_buttons.values())
    assert {b["part"] for b in w.diff["spec"]["bodies"]} == names
    assert all(not b["before"] and not b["added"] for b in w.diff["spec"]["bodies"])
    assert {p["label"] for b in w.diff["spec"]["bodies"] for p in b["pins"]} == {"1", "2"}
    core = w.viewer.core
    assert len(core.diff_ais) == len(core.diff_bodies) == 2  # only the shapes, no box or box label
    balloons = core.diff_callouts.balloons
    assert {" ".join(b.lines) for b in balloons} == {"cut plate", "pivot pin"}
    assert all(b.addition and len(b.anchors) == 1 for b in balloons)
    assert not balloons[0].rect.intersects(balloons[1].rect)
    capture_window(w, w.viewer, evidence_dir / "ui-step-import-additions.png")
    w.show_part_diff("cut_plate", task["id"])
    assert "New part" in w.diff_bar.title.text() and "before" not in w.diff_bar.title.text().lower()
    assert w.diff_bar.markup.isVisible() and all(btn.isHidden() for btn in w.diff_bar.mode_buttons.values())
    qtbot.keyClick(w.viewer, Qt.Key.Key_Space)
    assert w.diff["mode"] == "after"
    capture_window(w, w.viewer, evidence_dir / "ui-step-import-new-part.png")
    w.diff_bar.exit.click()
    assert w.diff is None

    approve_task(qtbot, w)
    assert (plate_project / "parts" / "cut_plate.step").is_file()
    assert (plate_project / "parts" / "pivot_pin.step").is_file()
    qtbot.waitUntil(lambda: "cut_plate v1" in w.agent.transcript.toPlainText(), timeout=10000)
    assert "v– →" not in w.agent.transcript.toPlainText()
    w.close()


@pytest.mark.pr_ui
@pytest.mark.parametrize("selection", ["Use verified corner repair", "Confirm 6061-T6", "Use 7075-T6 · JLCCNC", "Leave as is"])
def test_import_made_step_choices_revise_the_same_task(qtbot, plate_project, my_library, step_files,
                                                       fake_cli, evidence_dir, monkeypatch, selection):
    w = open_window(qtbot, plate_project, count=1)
    w.resize(1600, 1030)
    w.resizeDocks([w.agent_dock], [560], Qt.Orientation.Horizontal)
    qtbot.waitUntil(lambda: w.shortcut_ready()[0] and bool(w.assembly), timeout=60000)
    source = step_files["sharp_side_pocket"]
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *a: (str(source), ""))

    def choose_made():
        w.import_dialog.kind_made.click()
        w.import_dialog.buttons.button(QDialogButtonBox.StandardButton.Ok).click()

    QTimer.singleShot(0, choose_made)
    w.act_import_step.trigger()
    tasks = w.controller.tasks
    qtbot.waitUntil(lambda: tasks.open_id is not None and not tasks.turn_active and not w.session.busy, timeout=60000)
    tid = tasks.open_id
    task = tasks.get(tid)
    assert task["status"] == "blocked"
    (rev,) = task["revisions"]
    (part,) = rev["parts"]
    assert part["changes"][0]["what"] == "Import the machined block"
    assert part["import_review"]["material_status"] == "suggested"
    assert part["import_review"]["measurements"]["stock"]
    assert part["import_review"]["not_checked"] == ["machined.depth_ratio", "machined.tap"]
    assert len(rev["errors"]) == 2
    repair = next(o for o in rev["review_options"] if o["kind"] == "repair")
    assert "+X setup" in repair["what"] and set(repair["preview"]) == {"before", "after"}
    staged = tasks.sandbox_root(tid) / "parts"
    code = staged / "machined_block.py"
    assert "round_corners" not in code.read_text()
    assert not (plate_project / "parts/machined_block.step").exists()
    qtbot.waitUntil(lambda: "reject" in review_buttons(w.agent.transcript), timeout=10000)
    assert "approve" not in review_buttons(w.agent.transcript)

    button = next(b for b in w.agent.transcript.findChildren(QPushButton, "taskReviewButton")
                  if b.text() == selection and not b.isHidden())
    index = next(i for i, o in enumerate(rev["review_options"]) if selection.startswith(o["label"]))
    if selection == "Use verified corner repair":
        browser = w.agent.transcript
        browser.verticalScrollBar().setValue(browser.verticalScrollBar().value() + button.y() - 320)
        capture_window(w, w.viewer, evidence_dir / "ui-step-repair-choice.png")
    button.click()
    qtbot.waitUntil(lambda: not tasks.turn_active and not w.session.busy
                    and len(tasks.get(tid)["revisions"]) == 2, timeout=60000)
    assert tasks.open_id == tid
    log = read_log(fake_cli)[-1]
    sc = json.loads(log["prompt"].split("<gusset-shortcut>")[1].split("</gusset-shortcut>")[0])
    assert sc == {"shortcut": "task_review", "tool": "task_review_choice",
                  "args": {"task": tid, "rev": 1, "option": index}}
    assert [c["tool"] for c in log["tool_calls"]] == ["task_review_choice", "check_assembly", "propose_task"]
    assert not any(c["is_error"] for c in log["tool_calls"])
    assert (staged / "machined_block.step").read_bytes() == source.read_bytes()
    task = tasks.get(tid)
    updated, = task["revisions"][-1]["parts"]
    assert len(updated["changes"]) == 2
    confirmed = selection.startswith(("Confirm", "Use 7075"))
    assert updated["import_review"]["material_status"] == ("confirmed" if confirmed else "suggested")
    if selection.startswith("Use 7075"):
        assert updated["after"]["material"] == "7075-T6"
        assert 'material="7075-T6"' in code.read_text()
    repaired = selection == "Use verified corner repair"
    assert ("round_corners" in code.read_text()) is repaired
    assert task["status"] == ("proposed" if repaired else "blocked")
    if repaired:
        capture_window(w, w.viewer, evidence_dir / "ui-step-repair-task.png")
        approve_task(qtbot, w)
    w.close()


@pytest.mark.pr_ui
def test_import_bought_tube_directly(qtbot, plate_project, my_library, step_files, fake_cli, evidence_dir,
                                    monkeypatch):
    w = open_window(qtbot, plate_project, count=1)
    w.resize(1450, 950)
    qtbot.waitUntil(lambda: bool(w.assembly) and w.assembly.get("ok"), timeout=60000)
    source = step_files["coped_tube"]
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *a: (str(source), ""))

    def choose_bought():
        dialog = w.import_dialog
        try:
            dialog.kind_bought.click()
            assert dialog.values()["vendor"] == "own"
            dialog.buttons.button(QDialogButtonBox.StandardButton.Ok).click()
        finally:
            if dialog.isVisible():
                dialog.reject()

    QTimer.singleShot(0, choose_bought)
    w.act_import_step.trigger()
    qtbot.waitUntil(lambda: "coped_tube" in w.tree.instance_rows and getattr(w, "last_import", None) is not None,
                    timeout=30000)
    assert w.last_import["provenance"]["vendor"] == "own"
    assert w.last_import["spec"]["od"] == pytest.approx(25.4)
    assert w.last_import["spec"]["bore"] == pytest.approx(22.098)
    assert (plate_project / "components" / "coped_tube" / "model.step").read_bytes() == source.read_bytes()
    assert w.controller.tasks.open_id is None
    assert not any(run.get("tool_calls") for run in read_log(fake_cli))
    w.viewer.fit()
    capture_window(w, w.viewer, evidence_dir / "ui-step-tube-bought.png")
    w.close()


@pytest.mark.pr_ui
@pytest.mark.parametrize(("key", "operation"), [
    ("round_tube", "Cut tube"), ("coped_tube", "Coped tube"), ("bent_tube", "Bent tube"),
])
def test_import_made_tube_measures_then_stages(qtbot, plate_project, my_library, step_files, fake_cli, evidence_dir,
                                              monkeypatch, key, operation):
    w = open_window(qtbot, plate_project, count=1)
    w.resize(1600, 1030)
    w.resizeDocks([w.agent_dock], [560], Qt.Orientation.Horizontal)
    qtbot.waitUntil(lambda: w.shortcut_ready()[0] and bool(w.assembly) and w.assembly.get("ok"), timeout=60000)
    source = step_files[key]
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *a: (str(source), ""))

    def choose_made():
        dialog = w.import_dialog
        try:
            dialog.kind_made.click()
            dialog.buttons.button(QDialogButtonBox.StandardButton.Ok).click()
        finally:
            if dialog.isVisible():
                dialog.reject()

    QTimer.singleShot(0, choose_made)
    w.act_import_step.trigger()
    tasks = w.controller.tasks
    qtbot.waitUntil(lambda: not tasks.turn_active and not w.session.busy, timeout=60000)
    assert tasks.open_id is not None, w.agent.transcript_text()
    assert tasks.get(tasks.open_id)["status"] == "proposed", w.agent.transcript_text()
    assert not (plate_project / "parts" / "imported_tube.step").exists()
    qtbot.waitUntil(lambda: "imported_tube" in w.tree.instance_rows
                    and "approve" in review_buttons(w.agent.transcript), timeout=30000)
    calls = [c for run in read_log(fake_cli) for c in run.get("tool_calls", [])]
    assert [c["tool"] for c in calls] == ["inspect_step_parts", "import_step_parts", "check_assembly", "propose_task"]
    assert not any(c["is_error"] for c in calls)
    measured = calls[0]["result"]["parts"][0]["tube"]
    assert (measured["size"], measured["inside_diameter"], measured["wall"]) == (25.4, 22.098, 1.651)
    if key == "bent_tube":
        assert all(b["radius"] == 76.2 for b in measured["bends"])
        assert measured["centerline_length"] == pytest.approx(300 + 76.2 * math.radians(135), abs=0.0001)
        assert "cut_length" not in measured
    else:
        assert measured["cut_length"] == pytest.approx(100 if key == "round_tube" else 90.2681)
    why = calls[-1]["result"]["parts"][0]["changes"][0]["why"]
    assert operation in why and "Suggested 4130" in why
    w.viewer.fit()
    capture_window(w, w.viewer, evidence_dir / f"ui-step-made-{key}.png")
    approve_task(qtbot, w)
    assert (plate_project / "parts" / "imported_tube.step").read_bytes() == source.read_bytes()
    w.close()

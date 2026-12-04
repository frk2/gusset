"""The one STEP import action asks Bought/Made, then sends Made to task review."""

from __future__ import annotations

import math

import pytest
from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QApplication, QDialogButtonBox, QFileDialog

from gusset.app.capture import capture_window
from gusset.app.components_panel import ImportDialog
from gusset.app.import_repair import ImportRepairDialog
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
@pytest.mark.parametrize("selected", [False, True])
def test_import_made_step_previews_and_stages_only_selected_repair(qtbot, plate_project, my_library, step_files,
                                                                  fake_cli, evidence_dir, monkeypatch, selected):
    w = open_window(qtbot, plate_project, count=1)
    w.resize(1440, 950)
    qtbot.waitUntil(lambda: w.shortcut_ready()[0] and bool(w.assembly), timeout=60000)
    source = step_files["sharp_side_pocket"]
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *a: (str(source), ""))

    def choose_made():
        w.import_dialog.kind_made.click()
        w.import_dialog.buttons.button(QDialogButtonBox.StandardButton.Ok).click()

    timer = QTimer(w)
    saw_preview = []

    def choose_repair():
        dialog = QApplication.activeModalWidget()
        if isinstance(dialog, ImportRepairDialog):
            timer.stop()
            saw_preview.append(True)
            if selected:
                capture_window(dialog, None, evidence_dir / "ui-step-repair-choice.png")
                dialog.stage.click()
            else:
                dialog.skip.click()

    timer.timeout.connect(choose_repair)
    timer.start(100)
    QTimer.singleShot(0, choose_made)
    w.act_import_step.trigger()

    tasks = w.controller.tasks
    qtbot.waitUntil(lambda: not tasks.turn_active and not w.session.busy, timeout=60000)
    assert len(saw_preview) == 1, w.agent.transcript_text()
    assert not (plate_project / "parts/machined_block.step").exists()
    qtbot.waitUntil(lambda: tasks.open_id is not None and tasks.get(tasks.open_id)["status"] == "proposed", timeout=30000)
    task = tasks.get(tasks.open_id)
    staged = tasks.sandbox_root(task["id"]) / "parts"
    assert ("round_corners" in (staged / "machined_block.py").read_text()) is selected
    assert (staged / "machined_block.step").read_bytes() == source.read_bytes()
    calls = [c for run in read_log(fake_cli) for c in run.get("tool_calls", [])]
    assert [c["tool"] for c in calls] == ["inspect_step_parts", "import_step_parts", "check_assembly", "propose_task"]
    repaired, = calls[1]["result"]["parts"]
    assert repaired["repair"]["selected"] is selected
    assert "+X setup" in repaired["repair"]["what"]
    if selected:
        assert repaired["dfm_summary"]["errors"] == 0
        assert "round end mill" in calls[-1]["result"]["parts"][0]["changes"][0]["why"]
    else:
        assert repaired["dfm_summary"]["errors"] == 2
        assert calls[-1]["is_error"]

    qtbot.waitUntil(lambda: "machined_block" in w.tree.instance_rows
                    and "reject" in review_buttons(w.agent.transcript), timeout=30000)
    assert ("approve" in review_buttons(w.agent.transcript)) is selected
    if selected:
        w.viewer.fit()
        capture_window(w, w.viewer, evidence_dir / "ui-step-repair-task.png")
        approve_task(qtbot, w)
        assert (plate_project / "parts/machined_block.step").read_bytes() == source.read_bytes()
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

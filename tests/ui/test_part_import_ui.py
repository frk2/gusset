"""The one STEP import action asks Bought/Made, then sends Made to task review."""

from __future__ import annotations

import pytest
from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QDialogButtonBox, QFileDialog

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
    w.viewer.fit()
    capture_window(w, w.viewer, evidence_dir / "ui-step-import-task.png")
    calls = [c for run in read_log(fake_cli) for c in run.get("tool_calls", [])]
    assert [c["tool"] for c in calls] == ["inspect_step_parts", "import_step_parts", "check_assembly", "propose_task"]
    assert not any(c["is_error"] for c in calls)
    assert all(p["changes"][0]["why"] for p in calls[-1]["result"]["parts"])

    approve_task(qtbot, w)
    assert (plate_project / "parts" / "cut_plate.step").is_file()
    assert (plate_project / "parts" / "pivot_pin.step").is_file()
    w.close()

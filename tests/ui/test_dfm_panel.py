"""The DFM panel, the tree's DFM counts, highlighting from a finding and the flat-pattern view."""

import pytest
from PySide6.QtCore import Qt

from gusset.app.capture import capture_window
from tests.ui.helpers import open_window

pytestmark = pytest.mark.gl


@pytest.mark.pr_ui
def test_dfm_panel_forwards_the_selected_finding(qtbot):
    from gusset.app.panels import DfmPanel

    panel = DfmPanel()
    qtbot.addWidget(panel)
    finding = {"rule": "sheet.hole", "severity": "warning", "message": "Hole too close to edge",
               "refs": [{"id": "plate/face/1"}]}
    panel.show_item({"name": "plate", "ok": True, "dfm": [finding]})
    assert "Hole too close to edge" in panel.findings.topLevelItem(0).text(1)
    with qtbot.waitSignal(panel.findingActivated) as selected:
        panel.findings.itemClicked.emit(panel.findings.topLevelItem(0), 1)
    assert selected.args == [finding]
    panel.show_item(None)
    assert panel.findings.topLevelItemCount() == 0 and panel.findings.isHidden()


def _row_index(w, rule):
    return next(i for i, f in enumerate(w.process_panel.rows) if f["rule"] == rule and f["refs"])


def test_tree_shows_dfm_counts(qtbot, violations_project, fake_cli):
    w = open_window(qtbot, violations_project, count=11)
    for name, item in w.items.items():
        s = item["dfm_summary"]
        text = w.tree.tag_of(name)
        assert f"✗ {s['errors']}" in text, (name, text)
        if s["warnings"]:
            assert f"⚠ {s['warnings']}" in text


def test_panel_lists_results_by_severity(qtbot, violations_project, fake_cli):
    w = open_window(qtbot, violations_project, count=11)
    w.tree.setCurrentItem(w.tree.rows["sheet_bends"])
    panel = w.process_panel
    severities = [f["severity"] for f in panel.rows]
    assert severities == sorted(severities, key=["error", "warning", "info"].index)
    assert severities[0] == "error" and "warning" in severities and "info" in severities
    text = panel.toPlainText()
    # 1.85 mm is not an OSH Cut gauge: at a vendor that is an error (sheet.gauge), so 10 errors
    assert "DFM: 10 error(s)" in text and "sheet.hole_to_bend" in text and "1.9 / 4.625 mm" in text
    assert any(f["rule"] == "sheet.gauge" and f["severity"] == "error" for f in panel.rows)
    assert panel.findings.topLevelItem(0).text(0).startswith("✗")


def test_clicking_a_result_highlights_its_faces(qtbot, violations_project, fake_cli, evidence_dir):
    w = open_window(qtbot, violations_project, count=11)
    w.tree.setCurrentItem(w.tree.rows["sheet_bends"])
    panel = w.process_panel
    i = _row_index(w, "sheet.hole_to_bend")
    finding = panel.rows[i]
    row = panel.findings.topLevelItem(i)
    panel.findings.scrollToItem(row)  # small screens (CI) show only a few rows
    qtbot.wait(50)
    rect = panel.findings.visualItemRect(row)
    assert rect.isValid() and panel.findings.viewport().rect().contains(rect.center())
    qtbot.mouseClick(panel.findings.viewport(), Qt.MouseButton.LeftButton, pos=rect.center())
    core = w.viewer.core
    assert [ref for ref, _ in core.highlights] == [r["id"] for r in finding["refs"]]
    assert len(core.highlights) == 3  # the hole and the bend's two cylinders
    assert w.controller.selection == []  # the selection colour would hide the highlight
    assert w.statusBar().currentMessage().startswith("sheet.hole_to_bend")  # its Show me: rule and message
    assert core.show_me_state["keep"] == ["sheet_bends"] and core.show_me_state["faded"]
    core.fit_to(["sheet_bends"])
    capture_window(w, w.viewer, evidence_dir / "ui-dfm-highlight.png")
    # a machined finding with edges
    w.tree.setCurrentItem(w.tree.rows["machined_block"])
    i = next(k for k, f in enumerate(w.process_panel.rows) if f["refs"] and f["refs"][0]["topology"] == "edge")
    w.process_panel.activate(i)
    assert core.highlights and all("/edge/" in ref for ref, _ in core.highlights)
    core.fit_to(["machined_block"])
    capture_window(w, w.viewer, evidence_dir / "ui-dfm-highlight-edges.png")
    # a tube finding: the bend that crowds a laser-cut hole
    w.tree.setCurrentItem(w.tree.rows["tube_rail"])
    assert "4130 steel · round tube Ø25.4 × 1.651 wall" in w.process_panel.toPlainText()
    i = _row_index(w, "tube.hole_to_bend")
    w.process_panel.activate(i)
    refs = w.process_panel.rows[i]["refs"]
    assert [ref for ref, _ in core.highlights] == [r["id"] for r in refs] and len(refs) >= 2
    core.fit_to(["tube_rail"])
    capture_window(w, w.viewer, evidence_dir / "ui-dfm-highlight-tube.png")
    # a cast finding: the lever's sharp internal corners are edges
    w.tree.setCurrentItem(w.tree.rows["cast_lever"])
    text = w.process_panel.toPlainText()
    assert "A356 · investment cast" in text and "cast.fillet" in text and "cast.enclosed_void" in text
    i = next(k for k, f in enumerate(w.process_panel.rows)
             if f["rule"] == "cast.fillet" and f["refs"] and f["refs"][0]["topology"] == "edge")
    w.process_panel.activate(i)
    assert core.highlights and all("/edge/" in ref for ref, _ in core.highlights)
    core.fit_to(["cast_lever"])
    capture_window(w, w.viewer, evidence_dir / "ui-dfm-highlight-cast.png")
    # a regeneration clears stale highlights
    w.viewer.set_items(w.scene_items)
    assert core.highlights == [] and core.show_me_state is None


def test_flat_pattern_toggle(qtbot, demo_project, fake_cli, evidence_dir):
    w = open_window(qtbot, demo_project)
    w.tree.setCurrentItem(w.tree.instance_rows["knob"])
    assert not w.flat_button.isEnabled()
    w.tree.setCurrentItem(w.tree.instance_rows["bracket"])
    assert w.flat_button.isEnabled() and not w.flat_button.isChecked()
    folded = w.viewer.core.items["bracket"]
    assert not folded.flat
    w.flat_button.click()
    flat = w.viewer.core.items["bracket"]
    assert flat.flat and flat.overlay is not None and len(w.viewer.core.overlays) == 1
    from gusset.geometry import bbox

    size = bbox(flat.shape)["size"]
    want = w.items["bracket"]["flat"]["size"]
    assert size[0] == pytest.approx(want[0], abs=1e-3) and size[1] == pytest.approx(want[1], abs=1e-3)
    assert size[2] == pytest.approx(1.6, abs=1e-6)
    assert "flat pattern" in w.statusBar().currentMessage()
    capture_window(w, w.viewer, evidence_dir / "ui-flat-pattern.png")
    # selecting the flat part picks the body only, marked as the flat view
    w.viewer.select_body("bracket")
    assert w.controller.selection[0]["topology"] == "body"
    w.flat_button.click()
    assert not w.viewer.core.items["bracket"].flat and w.viewer.core.overlays == []

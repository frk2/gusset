"""Import a part from STEP in the app: the import dialog's Bought / Made switch asks how a made part is
made (no default), its maker, material and process options; the part lands in the tree as a made part
from the file, with its DFM."""

from __future__ import annotations

import pytest

from gusset.app.capture import capture_window
from gusset.app.components_panel import ImportDialog
from tests.ui.helpers import open_window

pytestmark = pytest.mark.gl


@pytest.mark.pr_ui
def test_made_step_import_dialog_collects_sheet_parameters(qtbot):
    dialog = ImportDialog("cover.step", prefill={"made": True})
    qtbot.addWidget(dialog)
    dialog.process.setCurrentIndex(dialog.process.findData("sheet_metal"))
    dialog.thickness.setText("2")
    assert dialog.made and not dialog.thickness.isHidden()
    values = dialog.values()
    assert values["kind"] == "made" and values["path"] == "cover.step"
    assert values["process"] == "sheet_metal" and values["thickness"] == 2.0


def test_import_dialog_made_part(qtbot, plate_project, my_library, step_files, fake_cli, evidence_dir):
    w = open_window(qtbot, plate_project, count=1)
    qtbot.waitUntil(lambda: bool(w.assembly) and w.assembly.get("ok"), timeout=60000)
    assert w.act_import_part.text() == "Import part from STEP…"
    service = w.controller.service
    # a dropped file starts as Bought (as before); Insert ▸ Import part from STEP… starts as Made
    bought = ImportDialog(str(step_files["sheet_bracket"]), taken={"plate"}, parent=w)
    assert not bought.made and bought.bought_box.isVisibleTo(bought) and not bought.made_box.isVisibleTo(bought)
    bought.close()
    dialog = ImportDialog(str(step_files["sheet_bracket"]), taken={"plate"}, parent=w, prefill={"made": True},
                          defaults=service.project.defaults, makers=service.maker_settings())
    assert dialog.made and dialog.made_box.isVisibleTo(dialog) and not dialog.bought_box.isVisibleTo(dialog)
    assert dialog.process.currentData() is None and not dialog.maker.isEnabled()
    dialog._accept()
    assert "Choose how the part is made" in dialog.error.text()
    dialog.process.setCurrentIndex(dialog.process.findData("sheet_metal"))
    makers = [dialog.maker.itemData(i) for i in range(dialog.maker.count())]
    assert {"oshcut", "sendcutsend", "rmfg"} <= set(makers) and "jlc3dp" not in makers
    assert dialog.thickness.isVisibleTo(dialog) and not dialog.bar.isVisibleTo(dialog)
    assert dialog.thickness.placeholderText() == "measured from the file"
    dialog.maker.setCurrentIndex(dialog.maker.findData("oshcut"))
    dialog.material.setCurrentText("5052-H32")
    assert dialog.part_name.text() == "sheet_bracket"
    dialog.show()
    qtbot.waitExposed(dialog)
    capture_window(dialog, None, evidence_dir / "ui-import-part-dialog.png")
    values = dialog.values()
    assert values == {"kind": "made", "path": str(step_files["sheet_bracket"]), "process": "sheet_metal",
                      "maker": "oshcut", "material": "5052-H32", "name": "sheet_bracket",
                      "description": "sheet bracket"}
    # the turned and machined options
    dialog.process.setCurrentIndex(dialog.process.findData("turned"))
    assert dialog.bar.isVisibleTo(dialog) and not dialog.thickness.isVisibleTo(dialog)
    dialog.process.setCurrentIndex(dialog.process.findData("machined"))
    dialog.setups.setText("+Z, +Q")
    dialog._accept()
    assert "Setups are sides" in dialog.error.text()
    dialog.close()
    # the window imports it as a made part and drops it in: the tree's Parts lists the placed instance (no
    # separate source row), with its maker and the file it came from
    w.import_step_file(str(step_files["sheet_bracket"]), values)
    qtbot.waitUntil(lambda: (getattr(w, "last_import", None) or {}).get("part") == "sheet_bracket", timeout=60000)
    assert w.last_import["placed"]["placed"] == "sheet_bracket"
    qtbot.waitUntil(lambda: "sheet_bracket" in w.tree.instance_rows, timeout=30000)
    assert "sheet_bracket" not in w.tree.rows
    assert "from sheet_bracket.step" in w.tree.instance_text("sheet_bracket")
    assert "Imported sheet_bracket.step as part sheet_bracket (sheet metal, made by OSH Cut)" in w.agent.transcript_text()
    w.select_component("sheet_bracket") if hasattr(w, "select_component") else None
    capture_window(w, w.viewer, evidence_dir / "ui-import-part-tree.png")

"""The maker in the UI: the tree and process panel show each part's maker, the maker chip opens the
maker dialog (every maker ranked with its DFM there) and "Use <maker>" switches it as one undoable
step; Settings → Manufacturers lists the makers and edits the Homegrown shop."""

import shutil

import pytest

from gusset.app.capture import capture_window
from tests.conftest import MAKER_FIXTURES
from tests.ui.helpers import open_window

pytestmark = pytest.mark.gl


def test_tree_and_panel_show_the_maker(qtbot, demo_project, fake_cli):
    w = open_window(qtbot, demo_project)
    assert "OSH Cut · 5052-H32" in w.tree.tag_of("bracket")
    assert "JLCCNC · 6061-T6" in w.tree.tag_of("base_plate")
    assert "Homegrown · PETG" in w.tree.tag_of("knob")
    w.tree.setCurrentItem(w.tree.rows["bracket"])
    assert 'href="maker:change"' in w.process_panel.header.text() and "OSH Cut ▾" in w.process_panel.header.text()


def test_maker_dialog_ranks_and_switches(qtbot, demo_project, fake_cli, evidence_dir):
    w = open_window(qtbot, demo_project)
    w.tree.setCurrentItem(w.tree.rows["bracket"])
    with qtbot.waitSignal(w.process_panel.makerChangeRequested, timeout=2000):
        w.process_panel._on_link("maker:change")
    dlg = w.maker_dialog
    qtbot.waitUntil(lambda: dlg.table.rowCount() == 6, timeout=120000)
    names = [dlg.table.item(i, 0).text() for i in range(6)]
    assert names[0] == "OSH Cut  (current)"
    verdicts = {dlg.table.item(i, 0).text().split("  ")[0]: dlg.table.item(i, 1).text() for i in range(6)}
    assert verdicts["OSH Cut"] == "makes it" and verdicts["JLCCNC"] == "cannot" and verdicts["JLC3DP"] == "cannot"
    dfm = {dlg.table.item(i, 0).text().split("  ")[0]: dlg.table.item(i, 2).text() for i in range(6)}
    assert names[-1] == "JLC3DP"  # cannot make sheet metal at all: last
    assert dfm["OSH Cut"] == "clean" and "error" in dfm["JLCCNC"]
    assert not dlg.use.isEnabled()  # the current maker is selected
    dlg.resize(1280, 460)
    qtbot.wait(100)
    dlg.grab().save(str(evidence_dir / "ui-maker-dialog.png"))
    row = names.index("RMFG")
    dlg.table.selectRow(row)
    assert dlg.use.isEnabled() and dlg.use.text() == "Use RMFG"
    dlg.use.click()
    qtbot.waitUntil(lambda: (w.items["bracket"].get("provenance") or {}).get("maker") == "rmfg", timeout=60000)
    assert 'by="rmfg"' in (demo_project / "parts" / "bracket.py").read_text(encoding="utf-8")
    w.tree.setCurrentItem(w.tree.rows["bracket"])
    assert "RMFG ▾" in w.process_panel.header.text()
    capture_window(w, w.viewer, evidence_dir / "ui-maker-rmfg.png")
    w.controller.run_async(w.controller.service.undo)
    qtbot.waitUntil(lambda: (w.items["bracket"].get("provenance") or {}).get("maker") == "oshcut", timeout=60000)


def test_manufacturer_settings(qtbot, demo_project, fake_cli, evidence_dir, tmp_path, monkeypatch):
    from gusset.app.maker_dialog import ManufacturerSettingsDialog

    shop = tmp_path / "homegrown.toml"
    shutil.copy(MAKER_FIXTURES / "homegrown.toml", shop)
    monkeypatch.setenv("GUSSET_HOMEGROWN", str(shop))
    dlg = ManufacturerSettingsDialog(None, controller=None, select="homegrown")
    qtbot.addWidget(dlg)
    dlg.show()
    assert dlg.overview.rowCount() == 6
    rows = {dlg.overview.item(i, 0).text(): dlg.overview.item(i, 4).text() for i in range(6)}
    assert rows["SendCutSend"] == "not downloaded: Stock ▸ Refresh" and rows["RMFG"].startswith("up to date · 20")
    assert rows["JLCCNC"] == "curated · 2026-11-29"
    assert dlg.tabs.currentWidget() is dlg.shop and dlg.shop.table.rowCount() == 6
    dlg.shop.add_machine("voron_2_4_350", "Voron")
    assert dlg.shop.table.rowCount() == 7 and "350 × 350 × 340" in dlg.shop.table.item(6, 2).text()
    dlg.resize(900, 520)
    qtbot.wait(50)
    dlg.grab().save(str(evidence_dir / "ui-manufacturers-homegrown.png"))
    dlg.tabs.setCurrentIndex(0)
    qtbot.wait(50)
    dlg.grab().save(str(evidence_dir / "ui-manufacturers-makers.png"))
    dlg.tabs.setCurrentWidget(dlg.shop)
    dlg.save()
    assert 'template = "voron_2_4_350"' in shop.read_text(encoding="utf-8")

"""Maker stock in the app: Settings ▸ Manufacturers ▸ Stock shows each maker's state, refreshes one maker or
all of them; the window refreshes stale stock on start without blocking; a part whose maker has no stock yet
offers Refresh in the Process / DFM panel, and the project rebuilds once the stock arrives. Sources come from
the local stand-in (tests/fixtures/stock_server.py)."""

from __future__ import annotations

import pytest

from gusset.makers import stock
from gusset.makers.stock import http, oshcut, sendcutsend
from gusset.processes import data
from tests.conftest import STOCK_FIXTURES
from tests.fixtures.stock_server import StockServer, closed_port
from tests.stock.test_stock import FixtureOshCut, _age


@pytest.fixture
def server():
    with StockServer() as s:
        yield s


@pytest.fixture
def maker_dir(tmp_path, monkeypatch, server):
    d = tmp_path / "makers"
    monkeypatch.setenv(data.MAKER_DATA_ENV, str(d))
    monkeypatch.setenv(http.ORIGIN_ENV, server.url)
    monkeypatch.setattr(sendcutsend, "SPACING", 0.0)
    monkeypatch.setattr(oshcut, "PACE", 0.0)
    data.clear_caches()
    yield d
    data.clear_caches()


def _table(dlg) -> dict[str, tuple[str, str, str]]:
    t = dlg.stock.table
    return {t.item(i, 0).text(): (t.item(i, 1).text(), t.item(i, 2).text(), t.item(i, 3).text())
            for i in range(t.rowCount())}


def test_settings_lists_every_makers_stock_state(qtbot, maker_dir, server, monkeypatch, evidence_dir):
    from gusset.app.maker_dialog import ManufacturerSettingsDialog

    stock.refresh("oshcut")
    stock.refresh("rmfg")
    _age("rmfg", 9)
    monkeypatch.setenv(http.ORIGIN_ENV, closed_port())
    stock.refresh_many(["sendcutsend"])  # offline on its first download
    dlg = ManufacturerSettingsDialog(None, controller=None, select="stock")
    qtbot.addWidget(dlg)
    dlg.show()
    assert dlg.tabs.currentWidget() is dlg.stock
    rows = _table(dlg)
    assert rows["OSH Cut"][0] == "https://app.oshcut.com/api/mcp" and rows["OSH Cut"][2] == "up to date"
    assert rows["OSH Cut"][1].startswith("20") and rows["OSH Cut"][1].endswith("min ago")
    assert rows["RMFG"][2] == "stale" and rows["RMFG"][1].endswith("9 days ago")
    assert rows["SendCutSend"][2].startswith("not downloaded (failed: cannot reach 127.0.0.1")
    assert rows["JLCCNC"] == ("https://jlccnc.com/help/article/sheet-metal-fabrication-guidelines",
                              "curated by Gusset, 2026-11-29", "curated · no download")
    assert set(dlg.stock.buttons) == {"oshcut", "rmfg", "sendcutsend", "fabworks"}  # no Refresh for curated data
    assert dlg.stock.table.item(3, 4).text() == "no download"
    dlg.resize(1100, 420)
    qtbot.wait(50)
    dlg.grab().save(str(evidence_dir / "ui-stock-states.png"))
    # a failed refresh of downloaded stock: failed with the reason, the copy kept
    stock.refresh_many(["oshcut"])
    dlg.stock.refresh()
    assert _table(dlg)["OSH Cut"][2].startswith("failed: cannot reach")
    # per-maker Refresh and Refresh all (no window: here and now)
    monkeypatch.setenv(http.ORIGIN_ENV, server.url)
    dlg.stock.buttons["sendcutsend"].click()
    assert _table(dlg)["SendCutSend"][2] == "up to date"
    dlg.stock.refresh_all.click()
    assert {r[2] for n, r in _table(dlg).items() if n != "JLCCNC"} == {"up to date"}
    # the age setting
    dlg.stock.max_age.setValue(14)
    assert stock.settings()["max_age_days"] == 14
    overview = {dlg.overview.item(i, 0).text(): dlg.overview.item(i, 4).text() for i in range(dlg.overview.rowCount())}
    assert overview["RMFG"].startswith("up to date · 20") and overview["JLCCNC"] == "curated · 2026-11-29"
    dlg.grab().save(str(evidence_dir / "ui-stock-refreshed.png"))


def test_default_manufacturers_show_traceframe_reference_and_fabworks(qtbot, maker_dir, evidence_dir):
    from gusset.app.maker_dialog import ManufacturerSettingsDialog

    stock.refresh("fabworks")
    dlg = ManufacturerSettingsDialog(None, controller=None)
    qtbot.addWidget(dlg)
    dlg.resize(1100, 420)
    dlg.show()
    rows = {dlg.overview.item(i, 0).text(): i for i in range(dlg.overview.rowCount())}
    traceframe = dlg.overview.item(rows["TraceFrame"], 1)
    assert traceframe.text() == "Composite wet layup (reference only)"
    assert all(m in traceframe.toolTip() for m in ("carbon fiber", "E-glass", "Gurit Ampreg 30"))
    assert dlg.overview.item(rows["Fabworks"], 1).text() == "sheet metal, tube"
    assert _table(dlg)["Fabworks"][2] == "up to date"
    assert "TraceFrame" not in _table(dlg)
    dlg.grab().save(str(evidence_dir / "ui-manufacturers-fabworks-traceframe.png"))


@pytest.mark.gl
def test_window_refreshes_stale_stock_on_start_and_rebuilds(qtbot, maker_dir, server, monkeypatch, tmp_path,
                                                            evidence_dir, fake_cli):
    """An empty maker data folder on a first start: catalog_demo builds with "catalog not downloaded" (and a
    joint frame that moved with the generic bend radius), every maker downloads in the background, the project
    rebuilds and the frame is back. A later refresh that changes the bracket's gauge says so."""
    from gusset import runtime
    from gusset.app.capture import capture_window
    from tests.ui.helpers import open_window

    monkeypatch.setitem(stock.SOURCES, "oshcut", FixtureOshCut)
    monkeypatch.setenv(stock.AUTO_ENV, "1")
    project = runtime.copy_example("catalog_demo", tmp_path)
    monkeypatch.setenv(http.ORIGIN_ENV, closed_port())  # held back until the project is open
    w = open_window(qtbot, project, count=6)
    # the start's attempt (the makers due found on a thread) failed: offline
    qtbot.waitUntil(lambda: bool(w.stock.last) and not w.stock.running, timeout=30000)
    assert w.stock.last["stock"]["oshcut"]["offline"]  # the status bar said so; the build's line followed it
    w.tree.setCurrentItem(w.tree.instance_rows["motor_bracket"])
    head = w.process_panel.header.text()
    assert "catalog not downloaded" in head and 'href="stock:refresh:oshcut"' in head
    assert any(f["rule"] == "assembly.frame_moved" for f in w.assembly["findings"])
    capture_window(w, w.viewer, evidence_dir / "ui-stock-not-downloaded.png")

    monkeypatch.setenv(http.ORIGIN_ENV, server.url)  # back online: the panel's Refresh
    with qtbot.waitSignal(w.stock.finished, timeout=60000):
        w.process_panel._on_link("stock:refresh:oshcut")
    qtbot.waitUntil(lambda: not any(f.get("action") for f in w.items["motor_bracket"].get("dfm", [])), timeout=60000)
    assert not any(f["rule"] == "assembly.frame_moved" for f in w.assembly["findings"])
    assert "updated OSH Cut" in w.statusBar().currentMessage()

    # a stale copy on the next start refreshes in the background; a changed gauge is reported
    _age("oshcut", 30)
    text = (STOCK_FIXTURES / "stock_oshcut.toml").read_text(encoding="utf-8")
    server.files["stock_oshcut"] = text.replace('{ t = 2.032, label = "0.08\\"",', '{ t = 2.0, label = "0.08\\"",')
    assert "oshcut" in w.stock.due()
    with qtbot.waitSignal(w.stock.finished, timeout=120000):
        w.stock.start_due()  # oshcut is due: found on a thread, then refreshed in the background
        assert w.isEnabled()  # never blocks the window
    qtbot.waitUntil(lambda: "motor_bracket" in w.process_panel.stock_notes, timeout=60000)
    assert "is now 2 mm (was 2.032 mm)" in w.statusBar().currentMessage()
    w.tree.setCurrentItem(w.tree.instance_rows["motor_bracket"])
    assert "stock changed: OSH Cut" in w.process_panel.header.text()
    capture_window(w, w.viewer, evidence_dir / "ui-stock-gauge-changed.png")
    assert w.act_refresh_stock.text() == "Refresh all maker stock"

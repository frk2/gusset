"""The BOM tab beside Components: every line of the bill of materials grouped by maker and vendor, with piece counts,
lead times and the total of the prices Gusset has (a cached live quote, a McMaster price looked up on Get prices), "—"
and "+ N without a price" for the rest. Opening the tab reaches nothing; Get prices is the user's click."""

import shutil

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDockWidget

from gusset.app.bom_panel import DETAIL, ROW
from gusset.app.capture import capture_window
from gusset.makers import live
from gusset.makers import registry as makers
from tests.conftest import REPO
from tests.fixtures import mcmaster_standin as standin
from tests.ui.helpers import open_window

CATALOG_DEMO = REPO / "examples" / "catalog_demo"


def _quote(digest: str, qty: int = 1) -> dict:
    return {"maker": "oshcut", "maker_name": "OSH Cut", "part": "motor_bracket", "qty": qty, "hash": digest,
            "at": "2026-12-09T12:00:00Z", "findings": [],
            "price": {"currency": "usd", "quantity": qty, "options": [
                {"name": "Expedited", "days": 3, "total": 61.0}, {"name": "Standard", "days": 8, "total": 38.4}]}}


def _groups(panel) -> dict[str, list]:
    tree = panel.tree
    out = {}
    for i in range(tree.topLevelItemCount()):
        g = tree.topLevelItem(i)
        out[g.text(0)] = [g] + [g.child(j) for j in range(g.childCount())]
    return out


def _row(panel, name):
    return next(it for rows in _groups(panel).values() for it in rows[1:] if it.text(0) == name)


@pytest.mark.pr_ui
def test_bom_tab_groups_by_supplier_with_lead_times_and_totals(qtbot, tmp_path, mcmaster_standin, no_mcmaster,
                                                               evidence_dir):
    project = tmp_path / "catalog_demo"
    shutil.copytree(CATALOG_DEMO, project, ignore=shutil.ignore_patterns(".gusset", "exports"))
    live.write_cached(project, "oshcut", "motor_bracket", _quote("from-an-older-part"))
    w = open_window(qtbot, project, count=12)
    panel = w.bom_panel

    # a tab of the right dock, beside Components, built only once it shows
    assert w.bom_dock.windowTitle() == "BOM" and w.bom_dock in w.tabifiedDockWidgets(w.components_dock)
    assert {d.windowTitle() for d in w.findChildren(QDockWidget)} >= {"Components", "BOM"}
    assert panel.on_screen is False and panel.tree.topLevelItemCount() == 0
    w.bom_dock.raise_()
    qtbot.waitUntil(lambda: panel.tree.topLevelItemCount() > 0, timeout=10000)
    groups = _groups(panel)
    assert list(groups) == ["JLCCNC", "OSH Cut", "McMaster-Carr", "No vendor"]
    assert [len(rows) - 1 for rows in groups.values()] == [1, 1, 9, 1]
    assert [rows[0].text(1) for rows in groups.values()] == ["1", "1", "19", "1"]
    assert "12 lines · 22 pieces" in panel.summary.text() and "3 suppliers" in panel.summary.text()
    jlc = groups["JLCCNC"][0].data(0, DETAIL)
    assert jlc.startswith("made · 1 line · lead time: CNC from 3 d") and groups["JLCCNC"][0].text(2) == "—"
    assert "machined, then bore Ø22 H7 (Homegrown) · 6061-T6 · stock 40 x 46 x 40 mm" in groups["JLCCNC"][1].data(0, DETAIL)

    # a live quote from before the part changed: an estimate (≈); the quote's Standard lead time is the group's
    osh = groups["OSH Cut"]
    assert osh[1].text(2) == "≈ $38.40" and osh[0].text(2) == "≈ $38.40"
    assert "8 business days" in osh[0].data(0, DETAIL) and "part changed" in osh[1].toolTip(0)
    service = w.controller.service
    spec = service._live_spec("motor_bracket", makers.get("oshcut"), w.items["motor_bracket"]["provenance"], 1)
    live.write_cached(project, "oshcut", "motor_bracket", _quote(spec["hash"]))
    panel.refresh()
    assert _row(panel, "motor_bracket").text(2) == "$38.40"

    # library parts are ordered from McMaster by search term: no part number, so no price and nothing to look up
    mc = _groups(panel)["McMaster-Carr"]
    assert all(it.text(2) == "—" for it in mc) and "search: M5 thin hex nut" in _row(panel, "hex_thin_nut_m5").data(0, DETAIL)
    assert not panel.prices_button.isEnabled()
    assert _groups(panel)["No vendor"][1].text(0) == "end_cap"
    assert "$38.40" in panel.total.text() and "1 of 12 lines" in panel.total.text()
    assert "+ 11 without a price" in panel.total.text() and "8 business days" in panel.total.text()
    assert standin.calls(mcmaster_standin) == []  # opening and refreshing the tab asks McMaster nothing

    # a McMaster part by part number: Get prices (the user's click) looks it up; 1 piece is a pack of 2 at $4.10
    w.fetch_vendor_part("mcmaster", "12345A678")
    qtbot.waitUntil(lambda: any(r.get("buy_pn") == "12345A678" for r in panel.lines()), timeout=60000)
    assert panel.prices_button.isEnabled() and "McMaster-Carr" in panel.prices_button.toolTip()
    before = len(standin.calls(mcmaster_standin))
    qtbot.mouseClick(panel.prices_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: not panel.fetching, timeout=30000)
    assert any(c["call"] == "item" for c in standin.calls(mcmaster_standin)[before:])
    name = next(r["name"] for r in panel.lines() if r.get("buy_pn") == "12345A678")
    row = _row(panel, name)
    assert row.text(2) == "$4.10" and "$4.10 / pack of 2" in row.data(0, DETAIL)
    assert _groups(panel)["McMaster-Carr"][0].text(2) == "$4.10 +"
    assert "$42.50" in panel.total.text() and "2 of 13 lines" in panel.total.text()
    w.resizeDocks([w.bom_dock], [430], Qt.Orientation.Horizontal)
    qtbot.wait(200)
    capture_window(w, w.viewer, evidence_dir / "ui-bom-tab.png")

    # a double-click selects the line's component in the view; Copy CSV has every line
    panel.tree.itemDoubleClicked.emit(_row(panel, "motor_bracket"), 0)
    assert [r["component"] for r in w.viewer.selection()] == ["motor_bracket"]
    panel.copy_csv()
    from PySide6.QtGui import QGuiApplication

    csv = QGuiApplication.clipboard().text()
    assert csv.startswith("item,qty,name") and len(csv.strip().splitlines()) == 14
    assert _row(panel, "end_cap").data(0, ROW)["supplier_kind"] == "none"
    w.close()

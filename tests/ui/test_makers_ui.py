"""The maker in the UI: the tree and process panel show each part's maker, the maker chip opens the
maker dialog (every maker ranked with its DFM there) and "Use <maker>" asks the agent to switch it (a
shortcut task); Settings → Manufacturers lists the makers and edits the Homegrown shop."""

import shutil

import pytest

from gusset.app.capture import capture_window
from tests.conftest import MAKER_FIXTURES, native_on_screen, read_log
from tests.ui.helpers import approve_task, open_window

pytestmark = pytest.mark.gl


@pytest.mark.pr_ui
def test_maker_cart_uses_quantities_and_leaves_out_zero(qtbot):
    from gusset.app.maker_dialog import CartDialog

    dialog = CartDialog("OSH Cut", [{"part": "plate", "qty": 2}, {"part": "tab", "qty": 1}])
    qtbot.addWidget(dialog)
    assert dialog.quantities() == {"plate": 2, "tab": 1}
    dialog.spins["plate"].setValue(5)
    dialog.spins["tab"].setValue(0)
    assert dialog.quantities() == {"plate": 5}


def test_tree_and_panel_show_the_maker(qtbot, demo_project, fake_cli):
    w = open_window(qtbot, demo_project)
    assert "OSH Cut · 5052-H32" in w.tree.tag_of("bracket")
    assert "JLCCNC · 6061-T6" in w.tree.tag_of("base_plate")
    assert "Homegrown · PETG" in w.tree.tag_of("knob")
    w.tree.setCurrentItem(w.tree.instance_rows["bracket"])
    assert 'href="maker:change"' in w.process_panel.header.text() and "OSH Cut ▾" in w.process_panel.header.text()


def test_maker_dialog_ranks_and_switches(qtbot, demo_project, fake_cli, evidence_dir):
    w = open_window(qtbot, demo_project)
    qtbot.waitUntil(lambda: w.session.status is not None and w.session.status.ok, timeout=20000)
    w.tree.setCurrentItem(w.tree.instance_rows["bracket"])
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
    dlg.use.click()  # a shortcut: the agent switches the maker in a task, applied when approved
    approve_task(qtbot, w, timeout=120000)
    report = w.controller.report_renderer.widget  # the task's report pictures were rendered offscreen ...
    assert report is not None and not native_on_screen(report)  # ... with no blank window on screen
    log = read_log(fake_cli)[-1]
    assert log["prompt"].startswith("Make bracket with RMFG")
    assert [c["tool"] for c in log["tool_calls"]] == ["set_maker", "dfm", "propose_task"]
    qtbot.waitUntil(lambda: (w.items["bracket"].get("provenance") or {}).get("maker") == "rmfg", timeout=60000)
    assert 'by="rmfg"' in (demo_project / "parts" / "bracket.py").read_text(encoding="utf-8")
    w.tree.setCurrentItem(w.tree.instance_rows["bracket"])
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


def test_maker_dialog_live_check_cart_and_get_quote(qtbot, demo_project, fake_cli, evidence_dir, oshcut_api,
                                                     rmfg_api, monkeypatch):
    """Check live asks first (once per project and maker), shows the maker's findings and price; Prepare cart
    opens the maker's cart page (never checks out); Get quote ↗ exports the files and opens the upload page.
    The agent's maker_quote asks the user through the same prompt and waits for the answer."""
    from gusset.app import maker_dialog
    from tests.fixtures.mock_makers import NARROW

    asked = []
    monkeypatch.setattr(maker_dialog, "ask_live_consent",
                        lambda parent, name, part: asked.append((name, part)) or True)
    oshcut_api.findings = [NARROW]
    w = open_window(qtbot, demo_project)
    w.tree.setCurrentItem(w.tree.instance_rows["bracket"])
    w.process_panel._on_link("maker:change")
    dlg = w.maker_dialog
    opened = []
    dlg.open_url = opened.append
    qtbot.waitUntil(lambda: dlg.table.rowCount() == 6, timeout=120000)
    names = [dlg.table.item(i, 0).text().split("  ")[0] for i in range(6)]
    assert dlg.table.item(names.index("OSH Cut"), 6).text() == "live · Check live"
    assert dlg.check.isVisible() and dlg.cart.isVisible() and not dlg.getquote.isVisible()
    assert "it asks first" in dlg.detail.text()
    dlg.check.click()
    qtbot.waitUntil(lambda: "oshcut" in dlg.live, timeout=60000)
    assert asked == [("OSH Cut", "bracket")]
    assert dlg.table.item(names.index("OSH Cut"), 6).text() == "$10.35 standard"
    assert "Narrow features" in dlg.detail.text() and "Standard $10.35" in dlg.detail.text()
    assert "are on for this project" in dlg.detail.text()
    dlg.resize(1280, 560)
    qtbot.wait(100)
    dlg.grab().save(str(evidence_dir / "ui-maker-live-oshcut.png"))
    # RMFG: its own consent, then its quote
    dlg.table.selectRow(names.index("RMFG"))
    dlg.check.click()
    qtbot.waitUntil(lambda: "rmfg" in dlg.live, timeout=60000)
    assert asked[-1] == ("RMFG", "bracket") and "$18.50" in dlg.table.item(names.index("RMFG"), 6).text()
    # Prepare cart: the quantities dialog, then the cart page opens; Gusset never checks out
    dlg.table.selectRow(names.index("OSH Cut"))
    monkeypatch.setattr(maker_dialog.CartDialog, "exec", lambda self: maker_dialog.QDialog.DialogCode.Accepted)
    dlg.cart.click()
    qtbot.waitUntil(lambda: any(u.startswith("https://app.oshcut.com/cart/") for u in opened), timeout=60000)
    assert "cart ready" in dlg.detail.text() and "never checks out" in dlg.detail.text()
    assert sorted(p["name"] for g, c in oshcut_api.carts.items() if g == dlg.cart_result["cart"] for p in c) == [
        "bracket", "handle"]
    qtbot.wait(50)
    dlg.grab().save(str(evidence_dir / "ui-maker-cart-oshcut.png"))
    # Get quote ↗ at SendCutSend: files exported, the folder and the upload page open
    dlg.table.selectRow(names.index("SendCutSend"))
    assert dlg.getquote.isVisible() and not dlg.check.isVisible()
    dlg.getquote.click()
    qtbot.waitUntil(lambda: "https://app.sendcutsend.com/" in opened, timeout=60000)
    assert (demo_project / "exports" / "sendcutsend" / "bracket.step").is_file()
    assert any(u.startswith("file://") and u.endswith("/exports/sendcutsend") for u in opened)
    qtbot.wait(50)
    dlg.grab().save(str(evidence_dir / "ui-maker-get-quote.png"))
    # turn live checks off from the dialog
    dlg.table.selectRow(names.index("OSH Cut"))
    dlg._on_link("live:off")
    assert w.controller.service.live_consent()["oshcut"] is False
    dlg.reject()
    # the agent's maker_quote: the app asks the user (the window's prompt) and records the answer
    w.controller.service.set_live_consent("rmfg", None)
    w.controller.consent_prompt = lambda name, part: asked.append(("agent", name, part)) or False
    with pytest.raises(Exception, match="did not allow sending geometry to RMFG"):
        w.controller.call_tool("maker_quote", {"part": "bracket", "maker": "rmfg", "refresh": True})
    assert asked[-1] == ("agent", "RMFG", "bracket") and w.controller.service.live_consent()["rmfg"] is False


def test_live_consent_prompt(qtbot, evidence_dir):
    """The question asked once per project and maker before any geometry leaves the machine."""
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication, QMessageBox

    from gusset.app.maker_dialog import ask_live_consent

    seen = {}

    def answer(click: str):
        box = QApplication.activeModalWidget()
        if not isinstance(box, QMessageBox):
            QTimer.singleShot(50, lambda: answer(click))
            return
        seen["title"], seen["text"] = box.windowTitle(), box.text() + box.informativeText()
        if click == "Allow for this project":
            box.grab().save(str(evidence_dir / "ui-live-consent.png"))
        next(b for b in box.buttons() if b.text() == click).click()

    QTimer.singleShot(50, lambda: answer("Allow for this project"))
    assert ask_live_consent(None, "OSH Cut", "bracket") is True
    assert seen["title"] == "Send geometry to OSH Cut?" and "Nothing is ordered" in seen["text"]
    assert "the agent cannot change it" in seen["text"]
    QTimer.singleShot(50, lambda: answer("Not now"))
    assert ask_live_consent(None, "RMFG", None) is False

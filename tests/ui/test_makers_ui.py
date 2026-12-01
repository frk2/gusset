"""The maker in the UI: the tree and process panel show each part's maker, the maker chip opens the
maker dialog (every maker ranked with its DFM there) and "Use <maker>" asks the agent to switch it (a
shortcut task); Settings → Manufacturers lists the makers and edits the Homegrown shop."""

import shutil

import pytest

from gusset.app.capture import capture_window
from tests.conftest import MAKER_FIXTURES, read_log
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
    dlg.close()
    # switch a part another maker makes DFM clean (every other maker of the bracket has a DFM error, and a change
    # with errors cannot be approved: test_a_maker_switch_with_dfm_errors_cannot_be_approved)
    w.tree.setCurrentItem(w.tree.instance_rows["base_plate"])
    with qtbot.waitSignal(w.process_panel.makerChangeRequested, timeout=2000):
        w.process_panel._on_link("maker:change")
    dlg = w.maker_dialog
    qtbot.waitUntil(lambda: dlg.table.rowCount() == 6, timeout=120000)
    names = [dlg.table.item(i, 0).text().split("  ")[0] for i in range(6)]
    dlg.table.selectRow(names.index("Homegrown"))
    assert dlg.use.isEnabled() and dlg.use.text() == "Use Homegrown"
    dlg.use.click()  # a shortcut: the agent switches the maker in a task, applied when approved
    approve_task(qtbot, w, timeout=120000)
    log = read_log(fake_cli)[-1]
    assert log["prompt"].startswith("Make base_plate with Homegrown")
    assert [c["tool"] for c in log["tool_calls"]] == ["set_maker", "dfm", "propose_task"]
    qtbot.waitUntil(lambda: (w.items["base_plate"].get("provenance") or {}).get("maker") == "homegrown",
                    timeout=60000)
    assert 'by="homegrown"' in (demo_project / "parts" / "base_plate.py").read_text(encoding="utf-8")
    w.tree.setCurrentItem(w.tree.instance_rows["base_plate"])
    assert "Homegrown ▾" in w.process_panel.header.text()
    capture_window(w, w.viewer, evidence_dir / "ui-maker-homegrown.png")
    w.controller.run_async(w.controller.service.undo)
    qtbot.waitUntil(lambda: (w.items["base_plate"].get("provenance") or {}).get("maker") == "jlccnc", timeout=60000)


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


def test_a_maker_switch_with_dfm_errors_cannot_be_approved(qtbot, demo_project, fake_cli, evidence_dir):
    """"Use SendCutSend" on the base plate raises a DFM error (its 10 mm stock is under SendCutSend's smallest part).
    The agent does not propose it but asks; Gusset's own proposal of the staged change shows the error and has no
    Approve, and applying it is refused: the project keeps JLCCNC."""
    from tests.ui.helpers import review_buttons

    w = open_window(qtbot, demo_project)
    w.resize(1600, 1000)
    qtbot.waitUntil(lambda: w.session.status is not None and w.session.status.ok, timeout=20000)
    w.tree.setCurrentItem(w.tree.instance_rows["base_plate"])
    with qtbot.waitSignal(w.process_panel.makerChangeRequested, timeout=2000):
        w.process_panel._on_link("maker:change")
    dlg = w.maker_dialog
    qtbot.waitUntil(lambda: dlg.table.rowCount() == 6, timeout=120000)
    names = [dlg.table.item(i, 0).text().split("  ")[0] for i in range(6)]
    dlg.table.selectRow(names.index("SendCutSend"))
    assert dlg.use.isEnabled() and dlg.use.text() == "Use SendCutSend"
    dlg.use.click()
    tasks = w.controller.tasks
    qtbot.waitUntil(lambda: not tasks.turn_active and tasks.open_id is not None
                    and tasks.get(tasks.open_id)["status"] == "proposed", timeout=120000)
    log = read_log(fake_cli)[-1]
    assert [c["tool"] for c in log["tool_calls"]] == ["set_maker", "dfm"]  # it asked instead of proposing
    task = tasks.get(tasks.open_id)
    (err,) = task["revisions"][-1]["errors"]
    assert err["part"] == "base_plate" and err["rule"] == "maker.size"
    qtbot.waitUntil(lambda: "changes" in review_buttons(w.agent.transcript), timeout=10000)
    assert "approve" not in review_buttons(w.agent.transcript)
    chat = w.agent.transcript.toPlainText()
    assert "Cannot be approved: this change adds 1 error(s)." in chat and "SendCutSend's smallest part" in chat
    assert "I did not propose it" in chat
    w.agent_dock.show()
    w.agent.scroll_to_task(task["id"])
    qtbot.wait(300)
    capture_window(w, w.viewer, evidence_dir / "ui-task-blocked-by-dfm-error.png")
    with qtbot.waitSignal(w.controller.errorRaised, timeout=20000) as refused:
        w.task_action("approve", task["id"])  # even a stray Approve (an old card, a script) is refused
    assert "cannot be applied: it adds errors" in refused.args[0]
    assert tasks.get(task["id"])["status"] == "proposed"
    assert 'by="jlccnc"' in (demo_project / "parts" / "base_plate.py").read_text(encoding="utf-8")

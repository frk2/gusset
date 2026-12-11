"""The maker in the UI: the tree and process panel show each part's maker, "Compare makers →" opens the
Manufacturers tab beside Process / DFM (every maker ranked with its DFM there), "Use <maker>" asks the agent to
switch it (a shortcut task) and "+ Add manufacturer…" asks the agent to research and add one (a task; approved, it
is saved for the user); Settings → Manufacturers lists the makers, removes an added one and edits the Homegrown
shop."""

import shutil

import pytest

from gusset.app.capture import capture_window
from tests.conftest import MAKER_FIXTURES, native_on_screen, read_log
from tests.ui.helpers import approve_task, chat_text, open_window

pytestmark = pytest.mark.gl
BUILTIN_MAKERS = 10
COMPARABLE_MAKERS = BUILTIN_MAKERS - 1  # TraceFrame is reference only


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
    head = w.process_panel.header.text()
    assert 'href="maker:change"' in head and "Compare makers →" in head and "▾" not in head
    assert ">OSH Cut</span>" in head  # the chip is a plain label now
    # with no made part selected the Manufacturers tab lists the project's makers and the parts each makes
    w.tree.setCurrentItem(None)
    w._show_item(None, switch=False)
    panel = w.makers_panel
    assert panel.overview.rowCount() == 0  # a hidden tab builds its list only when it is shown
    w.show_makers()
    assert panel.table.isHidden() and panel.overview.rowCount() == BUILTIN_MAKERS
    uses = {panel.overview.item(i, 0).text(): panel.overview.item(i, 5).text() for i in range(BUILTIN_MAKERS)}
    assert uses["OSH Cut"] == "bracket, handle" and uses["JLC3DP"] == "—"
    assert uses["TraceFrame"] == uses["Fabworks"] == "—" and uses["Digital Metal"] == "clevis"


def test_manufacturers_tab_ranks_and_switches(qtbot, demo_project, fake_cli, evidence_dir):
    w = open_window(qtbot, demo_project)
    qtbot.waitUntil(lambda: w.session.status is not None and w.session.status.ok, timeout=20000)
    w.resize(1500, 950)
    w.tree.setCurrentItem(w.tree.instance_rows["bracket"])
    assert w.bottom_tabs.currentWidget() is w.process_panel
    with qtbot.waitSignal(w.process_panel.makerChangeRequested, timeout=2000):
        w.process_panel._on_link("maker:change")
    dlg = w.makers_panel
    assert w.bottom_tabs.currentWidget() is dlg  # a tab beside Process / DFM, not a dialog
    assert w.bottom_tabs.tabText(w.bottom_tabs.indexOf(dlg)) == "Manufacturers"
    qtbot.waitUntil(lambda: dlg.table.rowCount() == COMPARABLE_MAKERS, timeout=120000)
    names = [dlg.table.item(i, 0).text() for i in range(COMPARABLE_MAKERS)]
    assert names[0] == "OSH Cut  (current)"
    verdicts = {name.split("  ")[0]: dlg.table.item(i, 1).text() for i, name in enumerate(names)}
    assert verdicts["OSH Cut"] == "makes it" and verdicts["JLCCNC"] == "cannot" and verdicts["JLC3DP"] == "cannot"
    dfm = {name.split("  ")[0]: dlg.table.item(i, 2).text() for i, name in enumerate(names)}
    assert set(names[-2:]) == {"JLC3DP", "Digital Metal"}  # cannot make sheet metal at all: last
    assert verdicts["Digital Metal"] == "cannot"
    assert verdicts["Fabworks"] == "cannot" and "catalog not downloaded" in dlg.rows[names.index("Fabworks")]["notes"][0]
    assert "TraceFrame" not in verdicts
    assert dfm["OSH Cut"] == "clean" and "error" in dfm["JLCCNC"]
    assert not dlg.use.isEnabled()  # the current maker is selected
    dlg.table.selectRow(names.index("JLCCNC"))  # DFM errors there: Use is off and says why
    assert not dlg.use.isEnabled() and "DFM error" in dlg.use.toolTip()
    w.center.setSizes([520, 380])
    qtbot.wait(100)
    capture_window(w, w.viewer, evidence_dir / "ui-manufacturers-tab.png")
    # another part and back: the comparison is kept until the part changes
    w.tree.setCurrentItem(w.tree.instance_rows["knob"])
    assert w.bottom_tabs.currentWidget() is dlg  # selecting a part keeps the tab
    qtbot.waitUntil(lambda: dlg.part == "knob" and dlg.table.rowCount() == COMPARABLE_MAKERS and dlg.running is None,
                    timeout=120000)
    w.tree.setCurrentItem(w.tree.instance_rows["bracket"])
    assert dlg.part == "bracket" and dlg.table.rowCount() == COMPARABLE_MAKERS and dlg.running is None
    # RMFG cannot make this bracket as drawn (its stock and tooling give DFM errors): Use is off and says why, so a
    # maker change never brings errors (the Use shortcut itself: test_add_manufacturer_is_a_task_saved_for_the_user)
    dlg.table.selectRow(names.index("RMFG"))
    assert dlg.use.text() == "Use RMFG" and not dlg.use.isEnabled()
    assert "DFM error(s) at RMFG" in dlg.use.toolTip() or "cannot make" in dlg.use.toolTip()


def test_manufacturer_settings(qtbot, demo_project, fake_cli, evidence_dir, tmp_path, monkeypatch):
    from gusset.app.maker_dialog import ManufacturerSettingsDialog

    shop = tmp_path / "homegrown.toml"
    shutil.copy(MAKER_FIXTURES / "homegrown.toml", shop)
    monkeypatch.setenv("GUSSET_HOMEGROWN", str(shop))
    dlg = ManufacturerSettingsDialog(None, controller=None, select="homegrown")
    qtbot.addWidget(dlg)
    dlg.show()
    assert dlg.overview.rowCount() == BUILTIN_MAKERS
    rows = {dlg.overview.item(i, 0).text(): dlg.overview.item(i, 4).text() for i in range(BUILTIN_MAKERS)}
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
    dlg = w.makers_panel
    opened = []
    dlg.open_url = opened.append
    qtbot.waitUntil(lambda: dlg.table.rowCount() == COMPARABLE_MAKERS, timeout=120000)
    names = [dlg.table.item(i, 0).text().split("  ")[0] for i in range(COMPARABLE_MAKERS)]
    assert dlg.table.item(names.index("OSH Cut"), dlg.PRICE).text() == "live · Check live"
    assert dlg.check.isVisible() and dlg.cart.isVisible() and not dlg.getquote.isVisible()
    assert "it asks first" in dlg.detail.text()
    dlg.check.click()
    qtbot.waitUntil(lambda: "oshcut" in dlg.live, timeout=60000)
    assert asked == [("OSH Cut", "bracket")]
    assert dlg.table.item(names.index("OSH Cut"), dlg.PRICE).text() == "$10.35 standard"
    assert "Narrow features" in dlg.detail.text() and "Standard $10.35" in dlg.detail.text()
    assert "are on for this project" in dlg.detail.text()
    w.resize(1500, 950)
    w.center.setSizes([500, 400])
    qtbot.wait(100)
    dlg.grab().save(str(evidence_dir / "ui-maker-live-oshcut.png"))
    # RMFG: its own consent, then its quote
    dlg.table.selectRow(names.index("RMFG"))
    dlg.check.click()
    qtbot.waitUntil(lambda: "rmfg" in dlg.live, timeout=60000)
    assert asked[-1] == ("RMFG", "bracket") and "$18.50" in dlg.table.item(names.index("RMFG"), dlg.PRICE).text()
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
    # the agent's maker_quote: the app asks the user (the window's prompt) and records the answer
    w.controller.service.set_live_consent("rmfg", None)
    w.controller.consent_prompt = lambda name, part: asked.append(("agent", name, part)) or False
    with pytest.raises(Exception, match="did not allow sending geometry to RMFG"):
        w.controller.call_tool("maker_quote", {"part": "bracket", "maker": "rmfg", "refresh": True})
    assert asked[-1] == ("agent", "RMFG", "bracket") and w.controller.service.live_consent()["rmfg"] is False


@pytest.fixture
def maker_site():
    """A manufacturer's public page on the loopback (tests never reach a real maker)."""
    import http.server
    import threading

    class Site(http.server.BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            body = {"/robots.txt": "User-agent: *\nAllow: /\n",
                    "/capabilities": "<html><head><title>Bay Area Laser · Capabilities</title></head><body>"
                                     "<h1>Laser cutting and bending</h1><p>5052-H32 aluminum, 0.063 in</p>"
                                     "</body></html>"}.get(self.path)
            self.send_response(200 if body else 404)
            self.end_headers()
            if body:
                self.wfile.write(body.encode())

        def log_message(self, *args):
            pass

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Site)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()


@pytest.fixture
def no_added_makers():
    from gusset.processes import data

    data.added_path().unlink(missing_ok=True)
    data.clear_caches()
    yield
    data.added_path().unlink(missing_ok=True)
    data.clear_caches()


def test_add_manufacturer_is_a_task_saved_for_the_user(qtbot, demo_project, fake_cli, evidence_dir, maker_site,
                                                       no_added_makers, monkeypatch):
    """"+ Add manufacturer…" asks only for a name or website; the agent reads the maker's page, works out what it
    makes and stages it in a task (nothing saved yet); Approve saves it for the user, and the Manufacturers tab
    then builds the part there too. Settings → Manufacturers removes it."""
    from gusset.app import maker_dialog
    from gusset.makers import registry
    from gusset.processes import data

    w = open_window(qtbot, demo_project)
    qtbot.waitUntil(lambda: w.session.status is not None and w.session.status.ok, timeout=20000)
    w.resize(1500, 950)
    w.tree.setCurrentItem(w.tree.instance_rows["bracket"])
    w.show_makers("bracket")
    panel = w.makers_panel
    qtbot.waitUntil(lambda: panel.table.rowCount() == COMPARABLE_MAKERS, timeout=120000)
    panel.add.click()
    dlg = w.add_maker_dialog
    assert dlg.isVisible() and not dlg.ok.isEnabled()
    assert [type(c).__name__ for c in dlg.findChildren(maker_dialog.QLineEdit)] == ["QLineEdit"]  # one field
    dlg.query.setText(f"{maker_site}/capabilities")
    dlg.grab().save(str(evidence_dir / "ui-add-maker-dialog.png"))
    dlg.ok.click()
    tasks = w.controller.tasks
    qtbot.waitUntil(lambda: not tasks.turn_active and tasks.open_id is not None
                    and tasks.get(tasks.open_id)["status"] == "proposed", timeout=120000)
    log = read_log(fake_cli)[-1]
    assert log["prompt"].startswith(f"Add manufacturer: {maker_site}/capabilities")
    assert "Do not ask me what it makes" in log["prompt"]
    assert [c["tool"] for c in log["tool_calls"]] == ["maker_page", "add_maker", "propose_task"]
    assert log["tool_calls"][0]["result"]["title"] == "Bay Area Laser · Capabilities"
    task = tasks.get(tasks.open_id)
    rev = task["revisions"][-1]
    assert rev["files"] == [] and rev["makers"][0]["name"] == "Bay Area Laser"
    assert registry.get("bayarealaser") is None and not data.added_path().exists()  # nothing saved before Approve
    qtbot.waitUntil(lambda: "new manufacturer" in w.agent.transcript.toHtml(), timeout=10000)
    card = w.agent.transcript.toPlainText()  # the brief card, at the top of the task's conversation
    assert "Bay Area Laser" in card and "bayarealaser" in card
    capture_window(w, w.viewer, evidence_dir / "ui-add-maker-task.png")
    applied = approve_task(qtbot, w, timeout=120000)
    assert registry.get("bayarealaser").origin == "added" and data.added_path().is_file()
    assert applied["step"] is None  # not a project change: no history step to undo
    assert "saved for you" in w.statusBar().currentMessage() and "Ctrl+Z" not in w.statusBar().currentMessage()
    # Approve switches back to the main conversation. Reopen the applied card to inspect its footer.
    qtbot.waitUntil(lambda: w.agent.current == "", timeout=10000)
    w.open_conversation(applied["id"])
    qtbot.waitUntil(lambda: "is saved for you" in w.agent.transcript.toHtml(), timeout=10000)
    assert "One undoable step" not in w.agent.transcript.toHtml()
    with_added = COMPARABLE_MAKERS + 1
    qtbot.waitUntil(lambda: panel.table.rowCount() == with_added, timeout=120000)  # compared again, with the new maker
    names = [panel.table.item(i, 0).text() for i in range(with_added)]
    row = names.index("Bay Area Laser  (added)")
    assert panel.table.item(row, 1).text() == "makes it" and panel.table.item(row, 2).text() == "clean"
    panel.table.selectRow(row)
    assert panel.use.isEnabled() and panel.getquote.isVisible() and "added by you" in panel.detail.text()
    w.center.setSizes([520, 380])
    qtbot.wait(100)
    capture_window(w, w.viewer, evidence_dir / "ui-manufacturers-added.png")
    # Use Bay Area Laser: a shortcut, the agent switches the maker in a task; approved, the part builds there
    panel.use.click()
    approve_task(qtbot, w, timeout=120000)
    report = w.controller.report_renderer.widget  # the task's report pictures were rendered offscreen ...
    assert report is not None and not native_on_screen(report)  # ... with no blank window on screen
    log = read_log(fake_cli)[-1]
    assert log["prompt"].startswith("Make bracket with Bay Area Laser")
    assert [c["tool"] for c in log["tool_calls"]] == ["set_maker", "dfm", "propose_task"]
    qtbot.waitUntil(lambda: (w.items["bracket"].get("provenance") or {}).get("maker") == "bayarealaser",
                    timeout=60000)
    assert w.items["bracket"]["ok"] and w.items["bracket"]["dfm_summary"]["errors"] == 0
    assert ">Bay Area Laser</span>" in w.process_panel.header.text()
    qtbot.waitUntil(lambda: panel.table.rowCount() == with_added and "Bay Area Laser  (current)  (added)" in [
        panel.table.item(i, 0).text() for i in range(with_added)], timeout=120000)  # the part changed: compared again
    capture_window(w, w.viewer, evidence_dir / "ui-manufacturers-used-added.png")
    w.controller.run_async(w.controller.service.undo)
    qtbot.waitUntil(lambda: (w.items["bracket"].get("provenance") or {}).get("maker") == "oshcut", timeout=60000)
    # Settings → Manufacturers lists it as yours and removes it
    settings = maker_dialog.ManufacturerSettingsDialog(None, controller=w.controller)
    qtbot.addWidget(settings)
    settings.show()
    ids = [m.id for m in settings.makers]
    i = ids.index("bayarealaser")
    assert settings.overview.item(i, 4).text().startswith("added by you")
    settings.overview.selectRow(ids.index("oshcut"))
    assert not settings.remove.isEnabled()
    settings.overview.selectRow(i)
    assert settings.remove.isEnabled() and settings.remove.text() == "Remove Bay Area Laser"
    settings.resize(900, 520)
    qtbot.wait(50)
    settings.grab().save(str(evidence_dir / "ui-manufacturers-settings-added.png"))
    settings.remove_selected(confirm=False)
    assert registry.get("bayarealaser") is None and len(settings.makers) == BUILTIN_MAKERS
    settings.close()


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
    """Making the base plate with SendCutSend raises a DFM error (its 10 mm stock is under SendCutSend's smallest
    part). The Manufacturers tab keeps Use off for it, but the same change can still reach the agent (typed, or a
    shortcut sent before the comparison changed): the agent does not propose it but asks; Gusset's own proposal of
    the staged change shows the error and has no Approve, and applying it is refused: the project keeps JLCCNC."""
    from tests.ui.helpers import review_buttons

    w = open_window(qtbot, demo_project)
    w.resize(1600, 1000)
    qtbot.waitUntil(lambda: w.session.status is not None and w.session.status.ok, timeout=20000)
    w.tree.setCurrentItem(w.tree.instance_rows["base_plate"])
    with qtbot.waitSignal(w.process_panel.makerChangeRequested, timeout=2000):
        w.process_panel._on_link("maker:change")
    dlg = w.makers_panel
    qtbot.waitUntil(lambda: dlg.part == "base_plate" and dlg.table.rowCount() == COMPARABLE_MAKERS and dlg.running is None,
                    timeout=120000)
    names = [dlg.table.item(i, 0).text().split("  ")[0] for i in range(COMPARABLE_MAKERS)]
    dlg.table.selectRow(names.index("SendCutSend"))
    assert dlg.use.text() == "Use SendCutSend" and not dlg.use.isEnabled()
    assert w.send_shortcut("Make base_plate with SendCutSend", "set_maker",
                           {"part": "base_plate", "maker": "sendcutsend"}, "maker")
    tasks = w.controller.tasks
    qtbot.waitUntil(lambda: not tasks.turn_active and tasks.open_id is not None
                    and tasks.get(tasks.open_id)["status"] == "blocked", timeout=120000)
    log = read_log(fake_cli)[-1]
    assert [c["tool"] for c in log["tool_calls"]] == ["set_maker", "dfm"]  # it asked instead of proposing
    task = tasks.get(tasks.open_id)
    (err,) = task["revisions"][-1]["errors"]
    assert err["part"] == "base_plate" and err["rule"] == "maker.size"
    qtbot.waitUntil(lambda: "Cannot be approved yet" in chat_text(w) and "reject" in review_buttons(w.agent), timeout=10000)
    assert "approve" not in review_buttons(w.agent)
    chat = chat_text(w)
    assert "Cannot be approved yet: base_plate:" in chat and "SendCutSend's smallest part" in chat
    assert "I did not propose it" in chat
    w.agent_dock.show()
    w.agent.scroll_to_task(task["id"])
    qtbot.wait(300)
    capture_window(w, w.viewer, evidence_dir / "ui-task-blocked-by-dfm-error.png")
    with qtbot.waitSignal(w.controller.errorRaised, timeout=20000) as refused:
        w.task_action("approve", task["id"])  # even a stray Approve (an old card, a script) is refused
    assert "cannot be applied: it adds errors" in refused.args[0]
    assert tasks.get(task["id"])["status"] == "blocked"
    assert 'by="jlccnc"' in (demo_project / "parts" / "base_plate.py").read_text(encoding="utf-8")


@pytest.mark.pr_ui
def test_arthan_by_rest_or_mcp_from_the_manufacturers_tab(qtbot, demo_project, fake_cli, evidence_dir, arthan_api,
                                                         monkeypatch):
    """The user picks how Gusset reaches Arthan (REST API or MCP server) beside Check live. By REST Gusset quotes it
    itself (it asks first); by MCP with no server set up Check live opens Arthan's setup page, and with one it asks
    a task agent (a shortcut to maker_step)."""
    import json as _json

    from gusset.app import maker_dialog
    from gusset.makers import mcp, registry

    monkeypatch.setattr(maker_dialog, "ask_live_consent", lambda parent, name, part: True)
    w = open_window(qtbot, demo_project)
    qtbot.waitUntil(lambda: w.session.status is not None and w.session.status.ok, timeout=20000)
    w.resize(1500, 950)
    w.tree.setCurrentItem(w.tree.instance_rows["base_plate"])
    w.process_panel._on_link("maker:change")
    dlg = w.makers_panel
    opened = []
    dlg.open_url = opened.append
    qtbot.waitUntil(lambda: dlg.table.rowCount() == COMPARABLE_MAKERS and dlg.running is None, timeout=120000)
    names = [dlg.table.item(i, 0).text().split("  ")[0] for i in range(COMPARABLE_MAKERS)]
    dlg.table.selectRow(names.index("Arthan"))
    assert dlg.table.item(names.index("Arthan"), 1).text() in ("makes it", "check")
    assert dlg.via.isVisible() and [dlg.via.itemText(i) for i in range(dlg.via.count())] == ["REST API", "MCP server"]
    assert dlg.check.isVisible() and dlg.cart.isVisible()
    # REST: Gusset asks Arthan itself, on the arthan-quote skill's sign-in
    dlg.check.click()
    qtbot.waitUntil(lambda: "arthan" in dlg.live, timeout=60000)
    assert "$84.50" in dlg.table.item(names.index("Arthan"), dlg.PRICE).text()
    assert "48 hours" in dlg.detail.text()
    w.center.setSizes([500, 400])
    qtbot.wait(100)
    dlg.grab().save(str(evidence_dir / "ui-maker-arthan-rest.png"))
    # MCP, not set up in any agent CLI: Check live opens Arthan's setup page; no cart by MCP
    dlg.via.setCurrentIndex(1)
    dlg.via.activated.emit(1)
    assert mcp.connection(registry.get("arthan")) == "mcp" and not dlg.cart.isVisible()
    assert "set it up" in dlg.detail.text()
    dlg.check.click()
    assert opened == ["https://arthan.com/docs/api"] and "setup page" in dlg.detail.text()
    qtbot.wait(50)
    dlg.grab().save(str(evidence_dir / "ui-maker-arthan-mcp-missing.png"))
    # set up in Claude Code: Check live sends the agent the exact call
    home = mcp._home()
    (home / ".claude.json").write_text(_json.dumps({"mcpServers": {"arthan": {"type": "http",
                                                                              "url": "https://arthan.com/api/v1/mcp"}}}))
    dlg._selected()
    assert "set up in Claude Code" in dlg.detail.text()
    sent = []
    monkeypatch.setattr(w, "send_shortcut", lambda *a, **k: sent.append(a) or True)
    dlg.check.click()
    assert sent == [("Check base_plate at Arthan", "maker_step", {"part": "base_plate", "maker": "arthan"},
                     "maker_quote")]
    assert opened == ["https://arthan.com/docs/api"]
    # with no part selected the tab lists every maker, each live one with its own choice
    w.tree.setCurrentItem(None)
    w._show_item(None, switch=False)
    w.show_makers()
    rows = {dlg.overview.item(i, 0).text(): i for i in range(dlg.overview.rowCount())}
    assert dlg.overview.cellWidget(rows["Arthan"], 1).currentData() == "mcp"
    rmfg = dlg.overview.cellWidget(rows["RMFG"], 1)
    rmfg.setCurrentIndex(1)
    rmfg.activated.emit(1)
    assert mcp.connection(registry.get("rmfg")) == "mcp" and dlg.overview.cellWidget(rows["JLCCNC"], 1) is None
    qtbot.wait(50)
    dlg.grab().save(str(evidence_dir / "ui-manufacturers-overview-reached-by.png"))


@pytest.mark.pr_ui
def test_each_live_maker_is_reached_by_rest_or_mcp_from_settings(qtbot, evidence_dir):
    """Settings → Manufacturers: a Reached by choice per live maker (OSH Cut: REST only, and says why); an MCP server
    not set up in any agent CLI says so; the pick is saved for every project."""
    from PySide6.QtWidgets import QComboBox

    from gusset.app.maker_dialog import ManufacturerSettingsDialog
    from gusset.makers import mcp, registry

    dlg = ManufacturerSettingsDialog(None, controller=None)
    qtbot.addWidget(dlg)
    dlg.resize(1100, 520)
    dlg.show()
    combos = {dlg.overview.item(i, 0).text(): dlg.overview.cellWidget(i, 5) for i in range(dlg.overview.rowCount())}
    live = {name: c for name, c in combos.items() if isinstance(c, QComboBox)}
    assert set(live) == {"OSH Cut", "RMFG", "Arthan"}
    assert not live["OSH Cut"].isEnabled() and "inside a tool call" in live["OSH Cut"].toolTip()
    arthan = live["Arthan"]
    assert [arthan.itemText(i) for i in range(arthan.count())] == ["REST API", "MCP server · not set up"]
    arthan.setCurrentIndex(1)
    arthan.activated.emit(1)
    assert mcp.connection(registry.get("arthan")) == "mcp" and mcp.connection(registry.get("rmfg")) == "rest"
    qtbot.wait(50)
    dlg.grab().save(str(evidence_dir / "ui-manufacturers-reached-by.png"))
    # a new dialog (or project) shows the saved pick
    again = ManufacturerSettingsDialog(None, controller=None)
    qtbot.addWidget(again)
    rows = {again.overview.item(i, 0).text(): i for i in range(again.overview.rowCount())}
    assert again.overview.cellWidget(rows["Arthan"], 5).currentData() == "mcp"

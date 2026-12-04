"""The in-app vendor browser on a local stand-in for McMaster's pages (never mcmaster.com): opened
from the Components panel and by the agent's vendor_browse; a STEP the user downloads there is
intercepted into the project (not Downloads), its part number read from the page URL, and
imported as one undoable step; other files are refused. Reopening a project whose McMaster model is
git-ignored offers the re-fetch; a McMaster part that leaves the project offers to release its API
subscription."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from PySide6.QtCore import QUrl
from PySide6.QtWidgets import QDialog

from gusset.app import vendor_browser as vb
from gusset.app.capture import capture_window
from gusset.app.components_panel import ImportDialog
from tests.ui.helpers import assert_panel_reflows, open_window

pytestmark = pytest.mark.gl


@pytest.fixture
def accept_import(monkeypatch):
    """The import dialog is accepted as prefilled; what it showed is recorded."""
    seen = []

    def fake_exec(self):
        seen.append(self.values())
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(ImportDialog, "exec", fake_exec)
    return seen


def _wait_loaded(qtbot, browser, want: str, timeout=30000):
    qtbot.waitUntil(lambda: want in browser.current_url() and not browser.view.page().isLoading()
                    and browser.view.title() != "", timeout=timeout)


def _history(w) -> int:
    return w.controller.service.history.summary()["count"]


@pytest.mark.pr_ui
def test_browser_stages_step_download_without_opening_a_cad_project(qtbot, tmp_path, monkeypatch):
    from gusset import vendors
    from tests.fixtures.standin_site import StandinSite

    payload = b"TEST STEP DOWNLOAD"
    site = StandinSite(payload)
    monkeypatch.setenv("GUSSET_BROWSER_REWRITE", f"https://www.mcmaster.com={site.url}")
    try:
        staging = tmp_path / "staged"
        browser = vb.VendorBrowser(vendors.get("mcmaster"), lambda: staging)
        qtbot.addWidget(browser)
        browser.show()
        try:
            url = "https://www.mcmaster.com/12345A678/"
            browser.open(url)
            _wait_loaded(qtbot, browser, "12345A678")
            assert "Flanged Sleeve Bearing" in browser.view.title()
            with qtbot.waitSignal(browser.stepDownloaded, timeout=20000) as download:
                browser.page.download(QUrl(vb.to_browser("https://www.mcmaster.com/cad/12345A678/bushing.STEP")))
            info, = download.args
            assert info["part_number"] == "12345A678" and info["page_url"] == url
            path = Path(info["path"])
            assert path.parent == staging and path.read_bytes() == payload
        finally:
            browser.shutdown()
    finally:
        site.close()


def test_search_in_gusset_and_an_intercepted_download(qtbot, plate_project, my_library, fake_cli, standin_mcmaster,
                                                       accept_import, evidence_dir, monkeypatch):
    opened_externally = []
    monkeypatch.setattr("gusset.app.vendor_browser.QDesktopServices.openUrl", lambda url: opened_externally.append(url))
    vb.BLOCKED.clear()
    w = open_window(qtbot, plate_project, count=1)
    qtbot.waitUntil(lambda: bool(w.assembly) and w.assembly.get("ok"), timeout=60000)
    panel = w.components
    w.show_components()
    panel.search_box.setText("6215-2RS bearing 75 mm bore")
    panel.run_search()
    assert "Not in the built-in catalog: press Enter to search McMaster-Carr" in panel.empty.text()
    order = assert_panel_reflows(panel)
    assert order[0] == "catalog:mcmaster" and order.index("vendor:mcmaster") < order.index("builtin"), order
    sec = panel.vendor_sections["mcmaster"]
    assert sec.browse_button.text() == "Search in Gusset ↗" and "API: not configured" in sec.api_status.text()
    assert sec.header.text() == "MCMASTER-CARR · IN-APP BROWSER" and not sec.fetch_row.isVisible()
    capture_window(w, w.viewer, evidence_dir / "ui-vendor-section.png")
    sec.browse_button.click()
    browser = w.vendor_browsers["mcmaster"]
    _wait_loaded(qtbot, browser, "6215")
    assert browser.current_url() == "https://www.mcmaster.com/6215-2RS%20bearing%2075%20mm%20bore/"
    assert panel.opened_urls == [browser.current_url()] and browser.opened == [browser.current_url()]
    assert "6215-2RS" in browser.address.text() and w.vendor_docks["mcmaster"].isVisible()
    qtbot.wait(300)
    capture_window(w, w.viewer, evidence_dir / "ui-vendor-browser-search.png")
    # the user clicks through to a product (a stand-in for their click) and downloads its STEP
    browser.view.load(QUrl(vb.to_browser("https://www.mcmaster.com/12345A678/")))
    _wait_loaded(qtbot, browser, "12345A678")
    qtbot.wait(300)
    capture_window(w, w.viewer, evidence_dir / "ui-vendor-browser-product.png")
    steps = _history(w)
    w.last_import = None
    browser.page.download(QUrl(vb.to_browser("https://www.mcmaster.com/cad/12345A678/bushing.STEP")))
    qtbot.waitUntil(lambda: w.last_import is not None, timeout=60000)
    (shown,) = accept_import
    assert shown["vendor"] == "mcmaster" and shown["part_number"] == "12345A678"  # from the page URL
    assert shown["cad_origin"] == "in_app_download"
    dl = browser.downloads[0]
    assert dl["filename"] == "bushing.STEP" and dl["page_url"] == "https://www.mcmaster.com/12345A678/"
    assert dl["path"].startswith(str(plate_project / ".gusset" / "staging" / "downloads"))
    imp = w.last_import
    prov = imp["provenance"]
    assert prov["cad_origin"] == "in_app_download" and prov["part_number"] == "12345A678"
    assert prov["url"] == "https://www.mcmaster.com/12345A678/"
    comp = imp["component"]
    assert _history(w) == steps + 1 and imp["placed"]["placed"]  # imported and dropped in: one step
    assert f"/components/{comp}/model.step" in (plate_project / ".gitignore").read_text(encoding="utf-8")
    qtbot.waitUntil(lambda: comp in panel.project_rows, timeout=30000)
    assert not any((plate_project / ".gusset" / "staging" / "downloads").glob("*"))  # the staged copy is gone
    assert "Imported bushing.STEP as" in w.agent.transcript_text("*")
    # anything but a STEP is refused
    browser.page.download(QUrl(vb.to_browser("https://www.mcmaster.com/cad/12345A678/drawing.pdf")))
    qtbot.waitUntil(lambda: "Gusset takes STEP files here" in browser.status.text(), timeout=20000)
    qtbot.wait(200)
    capture_window(w, w.viewer, evidence_dir / "ui-vendor-browser-imported.png")
    # one undo takes the import, the instance and the .gitignore line back
    w.act_undo.trigger()
    qtbot.waitUntil(lambda: comp not in w.tree.instance_rows and comp not in panel.project_rows, timeout=60000)
    assert not (plate_project / "components" / comp).exists() and not (plate_project / ".gitignore").exists()
    assert vb.BLOCKED == [] and opened_externally == []
    # the stand-in served every page: the browser asked nothing of anyone else
    assert any(r.startswith("/cad/12345A678/bushing.STEP") for r in standin_mcmaster.requests)


def test_agent_vendor_browse_opens_it_for_the_user(qtbot, plate_project, my_library, fake_cli, standin_mcmaster):
    w = open_window(qtbot, plate_project, count=1)
    out = w.controller.call_tool("vendor_browse", {"vendor": "mcmaster", "part_number": "12345a678"})
    assert out["opened"] and out["url_text"] == "https://www.mcmaster.com/12345A678/"
    assert "Do not open or fetch the page yourself" in out["note"]
    browser = w.vendor_browsers["mcmaster"]
    _wait_loaded(qtbot, browser, "12345A678")
    assert "Opened McMaster-Carr in Gusset's browser" in w.agent.transcript_text("*")


def test_reopen_offers_the_refetch_of_a_gitignored_model(qtbot, plate_project, my_library, fake_cli, step_files,
                                                         standin_mcmaster, accept_import, evidence_dir):
    from gusset.kernel.client import KernelClient
    from gusset.service import ProjectService

    kernel = KernelClient()
    try:
        s = ProjectService(plate_project, kernel)
        s.regen()
        bore = next(f["ref"] for f in s.joint_frames("plate")["faces"]
                    if f["type"] == "cylinder" and abs(f.get("radius", 0) - 13) < 1e-3)
        comp = s.import_step(str(step_files["mcmaster_named"]), place={"target": bore})["component"]
        dof = s.assembly["dof"]["total"]
    finally:
        kernel.close()
    model = plate_project / "components" / comp / "model.step"
    model.unlink()  # a clone of the shared repository: the git-ignored model is not there
    shutil.rmtree(plate_project / ".gusset" / "cache", ignore_errors=True)
    w = open_window(qtbot, plate_project, count=1)
    panel = w.components
    qtbot.waitUntil(lambda: f"missing:{comp}" in panel.notices, timeout=60000)
    notice = panel.notices[f"missing:{comp}"]
    assert "12345A678" in notice.label.text() and "git-ignored" in notice.label.text()
    # not downloaded is a state, not a build error: amber in the tree, no error in the checks, still listed,
    # still joined and counted in the DOF, left out of the interference checks
    item = w.items[comp]
    inst = next(i for i in w.assembly["instances"] if i["source"] == comp)
    assert item["missing_model"] and "does not build" not in w.tree.instance_text(inst["name"])
    assert "model not downloaded · 12345A678 · Re-fetch in Components" in w.tree.instance_text(inst["name"])
    assert inst["ok"] and inst["missing_model"] and inst["name"] in w.tree.instance_rows
    w.tree.setCurrentItem(w.tree.instance_rows[inst["name"]])
    assert w.process_panel.property("item") == comp
    assert w.assembly["summary"]["errors"] == 0 and w.assembly["floating"] == []
    assert w.assembly["dof"]["total"] == dof and all(j.get("status") == "ok" for j in w.assembly["joints"])
    assert "✗" not in w.bottom_tabs.tabText(w.bottom_tabs.indexOf(w.assembly_panel))
    assert not any(f["rule"] == "assembly.interference" and inst["name"] in (f.get("components") or [])
                   for f in w.assembly["findings"])
    assert comp in panel.project_rows and "model not downloaded" in panel.project_rows[comp].findChild(
        type(panel.empty)).text()
    assert "Built 2 item(s)" not in w.statusBar().currentMessage() or "with errors" not in w.statusBar().currentMessage()
    assert_panel_reflows(panel)
    w.show_components()
    qtbot.wait(200)
    capture_window(w, w.viewer, evidence_dir / "ui-vendor-refetch-offer.png")
    notice.buttons[f"refetch_{comp}"].click()  # no API: McMaster's product page in Gusset's browser
    qtbot.waitUntil(lambda: "mcmaster" in w.vendor_browsers, timeout=20000)
    browser = w.vendor_browsers["mcmaster"]
    _wait_loaded(qtbot, browser, "12345A678")
    assert browser.current_url() == "https://www.mcmaster.com/12345A678/"
    w.last_import = None
    browser.page.download(QUrl(vb.to_browser("https://www.mcmaster.com/cad/12345A678/bushing.STEP")))
    qtbot.waitUntil(lambda: w.last_import is not None, timeout=60000)
    assert accept_import[-1]["name"] == comp  # back into the component that lacked it
    assert w.last_import["refetched"] and model.is_file()
    qtbot.waitUntil(lambda: f"missing:{comp}" not in panel.notices, timeout=30000)


def test_a_part_that_leaves_offers_to_release_its_subscription(qtbot, plate_project, my_library, fake_cli,
                                                                mcmaster_api, evidence_dir, monkeypatch):
    w = open_window(qtbot, plate_project, count=1)
    qtbot.waitUntil(lambda: bool(w.assembly) and w.assembly.get("ok"), timeout=60000)
    panel = w.components
    w.show_components()
    sec = panel.vendor_sections["mcmaster"]
    panel.refresh_vendors()
    assert sec.fetch_row.isVisible() and sec.api_status.text() == "API: configured"
    sec.part_number.setText("12345A678")

    history = w.controller.service.history
    record = history.record
    before_commit = []

    def record_after_results(title, files, kind="edit", info=None):
        if kind == "import":
            # Drain the result events already queued by the import before letting its worker commit.
            before_commit.append(w.controller.run_on_main(lambda: (bool(panel.project_rows), w.act_undo.isEnabled())))
        return record(title, files, kind, info)

    monkeypatch.setattr(history, "record", record_after_results)
    w.last_import = None
    sec.fetch_button.click()
    qtbot.waitUntil(lambda: w.last_import is not None, timeout=60000)
    comp = w.last_import["component"]
    assert w.last_import["provenance"]["cad_origin"] == "vendor_api" and mcmaster_api.count("PUT", "/v1/products") == 1
    assert "Fetched 12345A678 through the mcmaster API" in w.agent.transcript_text("*")
    qtbot.waitUntil(lambda: comp in panel.project_rows, timeout=30000)
    assert before_commit == [(True, False)]  # the component was visible before it was undoable
    assert w.act_undo.isEnabled()
    w.act_undo.trigger()  # the part leaves the project
    key = "unsub:mcmaster:12345A678"
    qtbot.waitUntil(lambda: key in panel.notices, timeout=60000)
    assert "Subscriptions count against the account's cap" in panel.notices[key].label.text()
    qtbot.wait(200)
    capture_window(w, w.viewer, evidence_dir / "ui-vendor-unsubscribe-offer.png")
    panel.notices[key].buttons["unsubscribe_12345A678"].click()
    qtbot.waitUntil(lambda: mcmaster_api.count("DELETE", "/v1/products") == 1, timeout=30000)
    qtbot.waitUntil(lambda: "Unsubscribed 12345A678" in w.agent.transcript_text("*"), timeout=10000)

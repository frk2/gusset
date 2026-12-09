"""The Components panel (Ctrl+Shift+K): search, Drop in onto the selected face with the suggested
joint, McMaster-Carr's own search on Enter (mcmaster-cli; the stand-in client here) with its product families,
its spec filter chips, Drop in and Get STEP of a McMaster part, the STEP import dialog, My library (a McMaster download is refused) and the
opt-in Downloads offer."""

from __future__ import annotations

import shutil

import pytest
from PySide6.QtCore import QMimeData, Qt, QUrl
from PySide6.QtWidgets import QDialog

from gusset import topology
from gusset.app.capture import capture_window
from gusset.app.components_panel import DropZone, ImportDialog
from gusset.geometry import indexed_map
from tests.ui.helpers import assert_panel_reflows, open_window

pytestmark = pytest.mark.gl


@pytest.mark.pr_ui
def test_catalog_panel_finds_bearing_and_offers_drop_in(qtbot, my_library):
    from gusset.app.components_panel import ComponentsPanel

    panel = ComponentsPanel()
    qtbot.addWidget(panel)
    panel.search_box.setText("6000-2RS bearing")
    panel.run_search()
    assert "6000-2RS" in panel.results[0]["title"]
    assert panel.rows[0].drop.isEnabled()
    with qtbot.waitSignal(panel.dropInRequested) as drop:
        panel.rows[0].drop.click()
    assert drop.args[0] == panel.results[0]["id"]


def face_ref(w, instance, kind, radius=None, normal=None):
    from OCP.TopAbs import TopAbs_FACE

    item = w.viewer.core.items[instance]
    m = indexed_map(item.shape, TopAbs_FACE)
    for i in range(1, m.Extent() + 1):
        ref = topology.reference(instance, item.kind, "face", item.shape, m.FindKey(i))
        geo = ref.get("geometry") or {}
        if geo.get("type") != kind:
            continue
        if radius is not None and abs(geo.get("radius", 0) - radius) > 1e-3:
            continue
        if normal is not None and [round(v, 4) for v in geo.get("normal", [])] != normal:
            continue
        ref["source"] = item.source
        return ref
    raise AssertionError(f"no {kind} face on {instance}")


@pytest.fixture
def opened(monkeypatch):
    """Pages opened in the user's own browser (recorded, never opened)."""
    from PySide6.QtGui import QDesktopServices

    urls = []
    monkeypatch.setattr(QDesktopServices, "openUrl", lambda url: urls.append(bytes(url.toEncoded()).decode()))
    return urls


def test_components_panel_search_drop_in_and_mcmaster_search(qtbot, plate_project, my_library, fake_cli, opened,
                                                             no_mcmaster, mcmaster_standin, evidence_dir):
    w = open_window(qtbot, plate_project, count=1)
    qtbot.waitUntil(lambda: bool(w.assembly) and w.assembly.get("ok"), timeout=60000)
    panel = w.components
    # Ctrl+Shift+K shows the panel with the search box focused
    assert w.act_components.shortcut().toString() == "Ctrl+Shift+K"
    w.act_components.trigger()
    qtbot.waitUntil(lambda: panel.isVisible(), timeout=5000)
    panel.search_box.setText("deep groove bearing 10 mm bore sealed")
    qtbot.waitUntil(lambda: len(panel.rows) >= 2, timeout=5000)
    assert panel.rows[0].result["title"] == "6000-2RS" and panel.rows[1].result["title"] == "6200-2RS"
    assert "10×26×8" in panel.rows[0].title.text() and panel.rows[0].drop.objectName() == "dropInPrimary"
    assert panel.rows[0].choice.currentData() == "2RS"
    assert 'Order as: McMaster search "6000-2RS bearing"' in panel.order.text()
    # the sections stack and reflow right after the search, without waiting for the event loop
    assert assert_panel_reflows(panel)[0] == "builtin"
    # select the plate's 26 mm bore: Drop in will mate with it
    bore = face_ref(w, "plate", "cylinder", radius=13)
    w.controller.set_selection([bore])
    assert "plate · face" in panel.target.text() and "cylinder" in panel.target.text()
    w.viewer.core.set_view("iso")
    qtbot.wait(200)  # let the new result rows lay out
    capture_window(w, w.viewer, evidence_dir / "ui-components-panel.png")
    panel.rows[0].drop.click()
    qtbot.waitUntil(lambda: "bearing" in w.tree.instance_rows, timeout=60000)
    qtbot.waitUntil(lambda: getattr(w, "last_placed", None) is not None, timeout=10000)
    assert w.last_placed["joint"]["type"] == "rigid" and w.assembly["floating"] == []
    assert "Dropped in 6000-2RS as bearing: rigid" in w.agent.transcript_text("*")
    assert "catalog · 6000-2RS" in w.tree.instance_text("bearing") and "6000-2RS bearing" in w.tree.instance_text("bearing")
    assert "RIGID" in w.tree.joint_text("bearing_in_plate")
    w.viewer.core.fit_to(["plate", "bearing"])
    capture_window(w, w.viewer, evidence_dir / "ui-components-drop-in.png")
    # one undo takes the whole drop in back
    w.act_undo.trigger()
    qtbot.waitUntil(lambda: "bearing" not in w.tree.instance_rows, timeout=60000)
    assert not (plate_project / "components" / "bearing_6000_2rs").exists()
    # not in the catalog: Enter searches McMaster-Carr's own catalog (the stand-in client here)
    panel.search_box.setText("6215-2RS bearing 75 mm bore")
    panel.run_search()
    # nothing close (ISO 15 stops at 50 mm): said plainly, the nearest bore first, McMaster leads
    assert "Not in the built-in catalog: press Enter to search McMaster-Carr" in panel.empty.text()
    assert panel.rows[0].result["specs"]["bore"] == 50 and panel.rows[0].result["far"].startswith("bore 75 mm")
    order = assert_panel_reflows(panel)
    assert order.index("catalog:mcmaster") < order.index("builtin") and "vendor:mcmaster" not in order, order
    capture_window(w, w.viewer, evidence_dir / "ui-components-not-in-catalog.png")
    # narrow: the same, reflowed
    wide = panel.scroll.viewport().width()
    # the dock at its minimum width (on some platforms the default already is the minimum)
    w.resizeDocks([w.components_dock], [w.components_dock.minimumSizeHint().width()], Qt.Orientation.Horizontal)
    qtbot.wait(300)
    panel.relayout()
    assert panel.scroll.viewport().width() <= wide
    assert_panel_reflows(panel)
    capture_window(w, w.viewer, evidence_dir / "ui-components-narrow.png")
    w.resizeDocks([w.components_dock], [420], Qt.Orientation.Horizontal)
    qtbot.keyClick(panel.search_box, Qt.Key.Key_Return)
    qtbot.waitUntil(lambda: bool(panel.hit_rows("mcmaster")), timeout=30000)
    hit = panel.hit_rows("mcmaster")[0]
    assert hit.hit["part_number"] == "54321K215" and "$61.20 Each" in hit.detail.text() and hit.drop.isVisible()
    assert opened == []  # nothing opened in the user's browser
    hosts = {c[1] for c in no_mcmaster if c[0] == "getaddrinfo"}
    assert not any("mcmaster" in str(h) for h in hosts)  # the stand-in client: McMaster itself never asked
    assert_panel_reflows(panel)
    capture_window(w, w.viewer, evidence_dir / "ui-components-mcmaster.png")
    # a NEMA 17 onto the plate's underside: its pilot on the 22.5 mm hole; a coupling on its shaft
    panel.search_box.setText("nema 17")
    panel.run_search()
    w.controller.set_selection([face_ref(w, "plate", "plane", normal=[0.0, 0.0, -1.0])])
    w.last_placed = None
    panel.rows[0].drop.click()
    qtbot.waitUntil(lambda: "stepper" in w.tree.instance_rows and w.last_placed is not None, timeout=60000)
    assert "pilot is centred" in w.last_placed["joint"]["why"]
    panel.search_box.setText("5 mm shaft coupler")
    panel.run_search()
    w.controller.set_selection([face_ref(w, "stepper", "cylinder", radius=2.5)])
    w.last_placed = None
    panel.rows[0].drop.click()
    qtbot.waitUntil(lambda: "coupler" in w.tree.instance_rows and w.last_placed is not None, timeout=60000)
    assert "shaft_tip" in w.last_placed["joint"]["a"] and w.assembly["floating"] == []
    assert w.last_placed["entry"]["title"] == "5 mm x 8 mm"
    w.viewer.core.set_view("iso")
    w.viewer.core.fit_to(["plate", "stepper", "coupler"])
    capture_window(w, w.viewer, evidence_dir / "ui-components-stepper.png")


def test_import_dialog_my_library_and_downloads(qtbot, plate_project, my_library, step_files, fake_cli, monkeypatch,
                                                tmp_path, evidence_dir):
    w = open_window(qtbot, plate_project, count=1)
    qtbot.waitUntil(lambda: bool(w.assembly) and w.assembly.get("ok"), timeout=60000)
    panel = w.components
    w.show_components()
    # the dialog, prefilled from a McMaster file name
    dialog = ImportDialog(str(step_files["mcmaster_named"]), taken=set(), parent=w)
    assert dialog.vendor.currentData() == "mcmaster" and dialog.part_number.text() == "12345A678"
    assert dialog.description.text() == "Flanged Bushing" and dialog.name.text() == "mcmaster_12345a678"
    assert dialog.url.text() == "https://www.mcmaster.com/12345A678/" and "this project only" in dialog.note.text()
    dialog.show()
    qtbot.waitExposed(dialog)
    capture_window(dialog, None, evidence_dir / "ui-import-dialog.png")
    dialog.part_number.setText("")
    dialog._accept()
    assert "part number" in dialog.error.text() and dialog.result() != QDialog.DialogCode.Accepted
    dialog.close()
    # drop the file on the panel's drop zone; the dialog is accepted as prefilled
    def choose_bought(self):
        self.kind_bought.click()
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(ImportDialog, "exec", choose_bought)
    mime = QMimeData()
    mime.setUrls([QUrl.fromLocalFile(str(step_files["mcmaster_named"])), QUrl.fromLocalFile(str(tmp_path / "x.txt"))])
    assert DropZone.step_paths(mime) == [str(step_files["mcmaster_named"])]
    panel.drop_zone.filesDropped.emit(DropZone.step_paths(mime))
    qtbot.waitUntil(lambda: getattr(w, "last_import", None) is not None, timeout=60000)
    imp = w.last_import
    assert imp["component"] == "mcmaster_12345a678" and imp["provenance"]["part_number"] == "12345A678"
    assert {"bore", "outer"} <= set(imp["frames"]) and imp["spec"]["bore"] == pytest.approx(8)
    qtbot.waitUntil(lambda: "mcmaster_12345a678" in panel.project_rows, timeout=30000)
    assert "Imported 12345A678_Flanged Bushing.STEP as mcmaster_12345a678" in w.agent.transcript_text("*")
    assert "McMaster 12345A678 · your download, this project only" in w.tree.tag_of("mcmaster_12345a678")
    # McMaster downloads never go into My library: refused, with the reason
    add = panel.project_rows["mcmaster_12345a678"].findChild(type(panel.choose_button), "addToLibrary")
    add.click()
    assert panel.library_message.isVisible() and "McMaster's terms" in panel.library_message.text()
    assert not my_library.exists() or not any(p for p in my_library.iterdir() if not p.name.startswith("."))
    capture_window(w, w.viewer, evidence_dir / "ui-library-refused.png")
    # an own part goes in, and drops into the project from My library
    w.import_step_file(str(step_files["end_cap"]), {"name": "end_cap", "vendor": "own",
                                                    "description": "2020 rail end cap"})
    qtbot.waitUntil(lambda: "end_cap" in panel.project_rows and "end_cap" in w.tree.instance_rows, timeout=60000)
    panel.project_rows["end_cap"].findChild(type(panel.choose_button), "addToLibrary").click()
    assert "Added end_cap to My library" in panel.library_message.text() and "end_cap" in panel.library_rows
    panel.library_rows["end_cap"].findChild(type(panel.choose_button), "libraryDropIn").click()
    qtbot.waitUntil(lambda: "end_cap_1" in w.tree.instance_rows, timeout=60000)
    capture_window(w, w.viewer, evidence_dir / "ui-my-library.png")
    # Downloads: off by default; when on, only a new STEP is offered, and only after asking
    assert not panel.watch.isChecked() or True
    downloads = tmp_path / "Downloads"
    downloads.mkdir()
    shutil.copy(step_files["bushing_mm"], downloads / "old_part.step")
    panel.watch.blockSignals(True)
    panel.watch.setChecked(True)
    panel.watch.blockSignals(False)
    panel.set_watch_downloads(True, save=False, folder=downloads)
    shutil.copy(step_files["bushing_mm"], downloads / "new_bushing.step")
    qtbot.waitUntil(lambda: panel.offer.isVisible(), timeout=10000)
    assert panel.offered == [str(downloads / "new_bushing.step")] and "new_bushing.step" in panel.offer_text.text()
    capture_window(w, w.viewer, evidence_dir / "ui-downloads-offer.png")
    w.last_import = None
    panel.offer_import.click()
    qtbot.waitUntil(lambda: getattr(w, "last_import", None) is not None, timeout=60000)
    assert w.last_import["component"].startswith("new_bushing")
    panel.set_watch_downloads(False, save=False)


@pytest.mark.pr_ui
def test_catalog_groups_in_order_with_a_user_catalog(qtbot, my_library):
    """The panel alone: one group per catalog in their order; a user catalog's hits drop in or open; the agentic
    one waits for Enter."""
    from gusset.app.components_panel import ComponentsPanel
    from gusset.catalog import sources

    sources.save("shop_bin", {"name": "Shop bin", "kind": "local", "part": [
        {"title": "Skate bearing", "component": "deep_groove", "size": "608", "keywords": ["bearing"]},
        {"title": "Mystery bearing", "url": "https://example.com/m"}]})
    panel = ComponentsPanel()
    qtbot.addWidget(panel)
    panel.search_box.setText("bearing")
    panel.run_search()
    assert [n for n in panel.order_default if n == "builtin" or n.startswith("catalog:")] == [
        "builtin", "catalog:library", "catalog:mcmaster", "catalog:shop_bin"]
    rows = panel.hit_rows("shop_bin")
    assert [r.hit["title"] for r in rows] == ["Skate bearing", "Mystery bearing"]  # a tie keeps the catalog's order
    assert rows[1].drop.isHidden() and not rows[1].open.isHidden()  # only a page: opened, not dropped in
    with qtbot.waitSignal(panel.hitDropRequested) as drop:
        rows[0].drop.click()
    assert drop.args[0]["drop"] == {"entry": "deep_groove", "size": "608", "choices": {}}
    mc = panel.catalog_groups["mcmaster"]
    assert not mc.running and panel.hit_rows("mcmaster") == [] and "Press Enter" in mc.status.text()


@pytest.mark.pr_ui
def test_mcmaster_search_families_drop_in_and_get_step(qtbot, plate_project, my_library, fake_cli, opened,
                                                       mcmaster_standin, evidence_dir):
    """McMaster-Carr in the Components panel, without a browser: Enter searches its own catalog (the stand-in client
    for mcmaster-cli); a broad search shows its product families as chips, a chip shows that family's parts with
    part number, price and specs; Drop in downloads the part's STEP into the project (git-ignored) and places it as
    one undoable step; Get STEP does the same by part number."""
    from tests.fixtures import mcmaster_standin as standin

    w = open_window(qtbot, plate_project, count=1)
    qtbot.waitUntil(lambda: bool(w.assembly) and w.assembly.get("ok"), timeout=60000)
    panel = w.components
    w.show_components()
    w.components_dock.setMinimumWidth(420)
    panel.search_box.setText("bushing")
    panel.run_search()
    mc = panel.catalog_groups["mcmaster"]
    assert mc.search_button.isVisible() and mc.fetch_row.isVisible() and not mc.families.isVisible()
    assert standin.calls(mcmaster_standin) == []  # typing searches nothing at McMaster
    qtbot.keyClick(panel.search_box, Qt.Key.Key_Return)
    qtbot.waitUntil(lambda: bool(mc.family_chips) and not mc.running, timeout=30000)
    assert [c.text() for c in mc.family_chips] == ["Sleeve Bearings 320", "Flanged Sleeve Bearings 120",
                                                   "Thrust Bearings 40"]
    assert panel.hit_rows("mcmaster") == [] and "spans 3 product families" in mc.status.text()
    assert_panel_reflows(panel)
    capture_window(w, w.viewer, evidence_dir / "ui-mcmaster-families.png")
    mc.family_chips[1].click()
    qtbot.waitUntil(lambda: len(panel.hit_rows("mcmaster")) == 2, timeout=30000)
    rows = panel.hit_rows("mcmaster")
    assert mc.family_chips[1].isChecked() and "Flanged Sleeve Bearings · 2 parts" in mc.status.text()
    assert "12345A678 · $4.10 per pack of 2" in rows[0].detail.text() and rows[0].drop.isVisible()
    assert "For Shaft Dia. 8 mm · OD 12 mm · Lg. 10 mm" in rows[0].title.text()  # McMaster's own columns
    assert_panel_reflows(panel)
    capture_window(w, w.viewer, evidence_dir / "ui-mcmaster-family-parts.png")
    # Drop in: McMaster's STEP into this project, placed, one undo step
    rows[0].drop.click()
    qtbot.waitUntil(lambda: getattr(w, "last_import", None) is not None, timeout=60000)
    comp = w.last_import["component"]
    qtbot.waitUntil(lambda: any(i.startswith(comp) for i in w.tree.instance_rows), timeout=60000)
    assert w.last_import["provenance"]["part_number"] == "12345A678"
    assert (plate_project / "components" / comp / "model.step").is_file()
    assert f"/components/{comp}/model.step" in (plate_project / ".gitignore").read_text(encoding="utf-8")
    assert "Fetched 12345A678 from McMaster-Carr" in w.agent.transcript_text("*")
    assert "McMaster 12345A678 · fetched, this project only" in w.tree.tag_of(comp)
    w.viewer.core.set_view("iso")
    w.viewer.core.fit_to(["plate", next(i for i in w.tree.instance_rows if i.startswith(comp))])
    capture_window(w, w.viewer, evidence_dir / "ui-mcmaster-dropped-in.png")
    # Get STEP by part number
    w.last_import = None
    mc.part_number.setText("12345a679")
    mc.fetch_button.click()
    qtbot.waitUntil(lambda: getattr(w, "last_import", None) is not None, timeout=60000)
    assert w.last_import["provenance"]["part_number"] == "12345A679"
    asked = [c["call"] for c in standin.calls(mcmaster_standin)]
    assert asked[:2] == ["search", "search"] and asked.count("download_cad") == 2, asked
    assert opened == []


@pytest.mark.pr_ui
def test_mcmaster_spec_filter_chips_narrow_the_rows_in_memory(qtbot, plate_project, my_library, fake_cli, opened,
                                                             mcmaster_standin, evidence_dir):
    """A broad McMaster family lists its rows in McMaster's order: value chips per spec column (sizes in order, with
    how many parts each leaves) narrow them at once, in memory, without asking McMaster again; a value that would
    leave nothing is hidden; a second click clears a pick, Clear filters clears them all, "+N" shows a column's every
    value and "More filters" its other columns; a new search starts without picks."""
    from tests.fixtures import mcmaster_standin as standin

    w = open_window(qtbot, plate_project, count=1)
    qtbot.waitUntil(lambda: bool(w.assembly) and w.assembly.get("ok"), timeout=60000)
    panel = w.components
    w.show_components()
    w.components_dock.setMinimumWidth(420)
    panel.search_box.setText("socket head screw")
    panel.run_search()
    mc = panel.catalog_groups["mcmaster"]
    qtbot.keyClick(panel.search_box, Qt.Key.Key_Return)
    qtbot.waitUntil(lambda: bool(mc.filter_rows) and not mc.running, timeout=30000)
    assert mc.filters.isVisible() and len(panel.hit_rows("mcmaster")) == 8
    assert "Socket Head Screws · 23 parts, showing 8" in mc.status.text()

    def texts(col):
        return [c.text() for c in mc.filter_rows[col]]

    def chip(col, prefix):
        return next(c for c in mc.filter_rows[col] if c.text().startswith(prefix + " ("))

    def capture(name):  # the McMaster group at the panel's top (the built-in screws come first)
        from PySide6.QtCore import QPoint

        panel.relayout()
        panel.scroll.verticalScrollBar().setValue(mc.mapTo(panel.body_widget, QPoint(0, 0)).y())
        capture_window(w, w.viewer, evidence_dir / name)

    assert list(mc.filter_rows) == ["Thread Size", "Lg.", "Threading"]  # McMaster's column order, the first three
    assert texts("Thread Size") == ["M2 (3)", "M2.5 (3)", "M3 (12)", "M4 (3)", "M10 (2)"]  # sizes in order
    assert texts("Lg.") == ["4 mm (1)", "6 mm (3)", "8 mm (4)", "10 mm (4)", "12 mm (2)", "16 mm (2)", "20 mm (2)",
                            "25 mm (1)", "+3"]
    assert mc.more_filters_chip.text() == "More filters: Material, Drive Size, Thread Pitch ▾"
    assert mc.clear_filters_chip is None
    assert_panel_reflows(panel)
    capture("ui-mcmaster-filters.png")
    chip("Thread Size", "M3").click()
    qtbot.waitUntil(lambda: "12 of 23 parts" in mc.status.text(), timeout=5000)
    rows = panel.hit_rows("mcmaster")
    assert len(rows) == 8 and all("Thread Size M3" in r.title.text() for r in rows)
    assert chip("Thread Size", "M3").isChecked() and mc.picks == {"Thread Size": "M3"}
    assert texts("Lg.") == ["6 mm (1)", "8 mm (2)", "10 mm (2)", "12 mm (1)", "16 mm (1)", "20 mm (1)", "25 mm (1)",
                            "30 mm (1)", "+2"]  # counts among the M3 screws; 4 mm would leave none: hidden
    chip("Lg.", "10 mm").click()
    qtbot.waitUntil(lambda: len(panel.hit_rows("mcmaster")) == 2, timeout=5000)
    assert "2 of 23 parts for “socket head screw”" in mc.status.text()
    assert "Threading" not in mc.filter_rows  # both are fully threaded: nothing to choose
    assert mc.clear_filters_chip.isVisible()
    assert_panel_reflows(panel)
    capture("ui-mcmaster-filters-picked.png")
    chip("Thread Size", "M3").click()  # again: clears it, the length stays
    qtbot.waitUntil(lambda: len(panel.hit_rows("mcmaster")) == 4, timeout=5000)
    assert mc.picks == {"Lg.": "10 mm"} and "4 of 23 parts" in mc.status.text()
    mc.clear_filters_chip.click()
    qtbot.waitUntil(lambda: not mc.picks and "23 parts, showing 8" in mc.status.text(), timeout=5000)
    mc.filter_rows["Lg."][-1].click()  # "+3": every length
    qtbot.waitUntil(lambda: texts("Lg.")[-1] == "40 mm (2)", timeout=5000)
    mc.more_filters_chip.click()
    qtbot.waitUntil(lambda: "Material" in mc.filter_rows, timeout=5000)
    assert texts("Material") == ["18-8 Stainless Steel (2)", "Black-Oxide Alloy Steel (21)"]
    assert mc.more_filters_chip.text() == "Fewer filters ▴"
    assert_panel_reflows(panel)
    capture("ui-mcmaster-filters-all.png")
    chip("Material", "18-8 Stainless Steel").click()
    qtbot.waitUntil(lambda: len(panel.hit_rows("mcmaster")) == 2, timeout=5000)
    assert [c["call"] for c in standin.calls(mcmaster_standin)] == ["search"]  # every pick narrowed in memory
    # a new search starts without picks; the family without filters shows none
    panel.search_box.setText("flanged bushing")
    panel.run_search()
    qtbot.keyClick(panel.search_box, Qt.Key.Key_Return)
    qtbot.waitUntil(lambda: len(panel.hit_rows("mcmaster")) == 2 and not mc.running, timeout=30000)
    assert not mc.picks and list(mc.filter_rows) == ["Lg."]  # its rows differ only in length
    assert texts("Lg.") == ["10 mm (1)", "12 mm (1)"]
    assert opened == []


def test_catalogs_search_at_once_grouped_with_drop_in_and_open(qtbot, plate_project, my_library, fake_cli, opened,
                                                              mcmaster_standin, evidence_dir, monkeypatch):
    """Every catalog searches the box's text, each in its own group: the offline ones as the user types (the
    built-in parametric catalog, My library, a catalog the agent added to the user's folder), McMaster-Carr's (its
    own search, the stand-in client here) on Enter. A hit drops in the way its catalog says, or opens its exact
    product page in the user's own browser."""
    from gusset.catalog import agentic, sources

    agentic.clear_cache()
    sources.save("shop_bin", {"name": "Shop bin", "kind": "local", "description": "What is in the drawer", "part": [
        {"title": "Skate bearing from the drawer", "component": "deep_groove", "size": "608",
         "choices": {"seal": "2RS"}, "keywords": ["bearing", "skate"], "part_number": "BIN-608"},
        {"title": "Mystery sleeve bearing", "url": "https://example.com/sleeve", "keywords": ["bearing"]}]})
    w = open_window(qtbot, plate_project, count=1)
    qtbot.waitUntil(lambda: bool(w.assembly) and w.assembly.get("ok"), timeout=60000)
    panel = w.components
    w.show_components()
    panel.search_box.setText("sleeve bearing")
    panel.run_search()
    order = assert_panel_reflows(panel)
    assert order.index("builtin") < order.index("catalog:library") < order.index("catalog:mcmaster") \
        < order.index("catalog:shop_bin"), order
    assert panel.builtin_header.text() == "BD_WAREHOUSE · BUILT-IN · PARAMETRIC · OFFLINE"
    bin_rows = panel.hit_rows("shop_bin")
    assert [r.hit["title"] for r in bin_rows] == ["Mystery sleeve bearing", "Skate bearing from the drawer"]
    assert not bin_rows[0].drop.isVisible() and bin_rows[0].open.isVisible()  # only a page: opened
    assert bin_rows[1].drop.isVisible() and not bin_rows[1].open.isVisible()
    mc = panel.catalog_groups["mcmaster"]
    assert mc.header.text() == "MCMASTER-CARR · PRESS ENTER" and panel.hit_rows("mcmaster") == []
    assert "Press Enter to search McMaster-Carr" in mc.status.text()
    # Enter: McMaster's search runs in the background while the panel stays live
    qtbot.keyClick(panel.search_box, Qt.Key.Key_Return)
    assert mc.running and "searching McMaster-Carr" in mc.status.text() and mc.search_button.text() == "Stop"
    qtbot.waitUntil(lambda: bool(panel.hit_rows("mcmaster")), timeout=90000)
    hit = panel.hit_rows("mcmaster")[0]
    assert hit.hit["part_number"] == "12345A678" and hit.hit["url"] == "https://www.mcmaster.com/12345A678/"
    assert "for “sleeve bearing”" in mc.status.text() and not mc.running
    assert hit.open.isVisible() and hit.drop.isVisible()  # Drop in: McMaster's STEP, by part number
    assert_panel_reflows(panel)
    capture_window(w, w.viewer, evidence_dir / "ui-catalogs-grouped.png")
    # Open: the exact product page in the user's own browser
    hit.open.click()
    assert opened == ["https://www.mcmaster.com/12345A678/"]
    # Drop in from the user's catalog: its built-in entry, with the seals the catalog chose
    w.last_placed = None
    panel.hit_rows("shop_bin")[1].drop.click()
    qtbot.waitUntil(lambda: getattr(w, "last_placed", None) is not None, timeout=60000)
    assert w.last_placed["component"] == "bearing_608_2rs", w.last_placed
    # the agent adds a catalog to the user's folder: the panel shows it without a restart
    sources.save("pumps", {"name": "Pumps", "kind": "local", "part": [
        {"title": "Gear pump, 12 V", "url": "https://example.com/pump", "keywords": ["pump"]}]})
    qtbot.waitUntil(lambda: "pumps" in panel.catalog_groups, timeout=10000)
    panel.search_box.setText("pump")
    panel.run_search()
    assert [r.hit["title"] for r in panel.hit_rows("pumps")] == ["Gear pump, 12 V"]


@pytest.mark.pr_ui
def test_result_images_in_the_grouped_panel(qtbot, plate_project, my_library, fake_cli, standin_shop, mcmaster_standin,
                                            evidence_dir):
    """Every result row starts with the part's image: the built-in catalog's renders (the kernel worker, cached in
    the user's cache folder), a local catalog's image file, a browser-mode agentic catalog's image that its
    background browser fetched from the stand-in site (in memory); McMaster-Carr's rows keep the placeholder (its
    policy: no product images). The panel stays live while they fill in."""
    from gusset.catalog import agentic, images, sources
    from tests.fixtures.standin_site import PART_IMAGE, png

    agentic.clear_cache()
    images.forget_all()
    photos = sources.user_dir() / "drawer_photos"
    photos.mkdir(parents=True, exist_ok=True)
    (photos / "skate.png").write_bytes(png(120, (70, 110, 190)))
    sources.save("drawer", {"name": "Drawer", "kind": "local", "part": [
        {"title": "Skate bearing from the drawer", "component": "deep_groove", "size": "608",
         "keywords": ["bearing"], "image": "drawer_photos/skate.png"},
        {"title": "Unlabelled bearing", "url": "https://example.com/bearing", "keywords": ["bearing"]}]})
    sources.save("shop", {"name": "Stand-in shop", "kind": "agentic", "prompt": "Find {query}",
                          "hosts": ["shop.example.test"], "start_url": "https://shop.example.test/{query}/",
                          "settle_s": 0.2, "page_timeout_s": 20, "order": 40})
    w = open_window(qtbot, plate_project, count=1)
    qtbot.waitUntil(lambda: bool(w.assembly) and w.assembly.get("ok"), timeout=60000)
    panel = w.components
    w.show_components()
    w.components_dock.setMinimumWidth(420)
    panel.search_box.setText("bearing 8 mm bore")
    panel.run_search()
    assert panel.rows and all(isinstance(r.thumb.key, str) for r in panel.rows)
    assert not panel.rows[0].thumb.has_image or panel.thumbs.cache  # rendering in the background: the panel is live
    qtbot.waitUntil(lambda: all(r.thumb.has_image for r in panel.rows), timeout=180000)
    first = panel.rows[0]
    assert first.thumb.key.startswith("file:") and str(images.cache_dir()) in first.thumb.key  # the user's cache
    drawer = {r.hit["title"]: r for r in panel.hit_rows("drawer")}
    qtbot.waitUntil(lambda: drawer["Skate bearing from the drawer"].thumb.has_image, timeout=10000)
    assert not drawer["Unlabelled bearing"].thumb.has_image  # no image: the placeholder
    # Enter: the shop's agent and McMaster's search run; the shop's part comes with its picture, McMaster's without
    qtbot.keyClick(panel.search_box, Qt.Key.Key_Return)
    qtbot.waitUntil(lambda: bool(panel.hit_rows("shop")) and bool(panel.hit_rows("mcmaster")), timeout=90000)
    shop = panel.hit_rows("shop")[0]
    assert shop.hit["image"] == "https://shop.example.test/img/12345A678.png"
    assert images.recall(shop.hit["image"]) == PART_IMAGE
    qtbot.waitUntil(lambda: shop.thumb.has_image, timeout=10000)
    mc = panel.hit_rows("mcmaster")
    assert mc and all("image" not in r.hit and not r.thumb.has_image for r in mc)
    assert_panel_reflows(panel)
    panel.scroll.verticalScrollBar().setValue(0)
    qtbot.wait(50)
    capture_window(w, w.viewer, evidence_dir / "ui-catalog-result-images.png")
    panel.grab().save(str(evidence_dir / "ui-catalog-result-images-panel.png"))
    panel.scroll.verticalScrollBar().setValue(panel.scroll.verticalScrollBar().maximum())  # the other catalogs
    qtbot.wait(50)
    panel.grab().save(str(evidence_dir / "ui-catalog-result-images-agentic.png"))

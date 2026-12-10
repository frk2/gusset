"""Modified bought parts in the app: BOUGHT and a ✎ MACHINED pill in the tree, the bought part and the changes in
the process panel, Modify… on a bought component, and the agent's card that asks before it modifies one."""

import shutil

import pytest

from gusset.app.capture import capture_window
from tests.conftest import REPO
from tests.ui.helpers import open_window, review_buttons

pytestmark = pytest.mark.gl

BOUGHT = {"kind": "bought", "tag": "BOUGHT", "vendor": "mcmaster", "part_number": "47065T101",
          "description": "T-slotted framing rail, 20 x 20 mm, 300 mm", "cad_origin": "vendor_api",
          "url": "https://www.mcmaster.com/47065T101", "component": "rail_2020"}
PROV = {"kind": "made", "tag": "MACHINED", "process": "machined", "material": "6061-T6", "axes": 3,
        "min_tool_diameter": 3.0, "maker": "homegrown", "maker_name": "Homegrown",
        "modified": {"component": "rail_2020", "changes": ["Cut to 280 mm", "Two 5.5 mm holes"], "bought": BOUGHT}}
INFO = {"bought": BOUGHT, "changes": [{"text": "Cut to 280 mm", "measured": "−1.94 cm³ removed"},
                                      {"text": "Two 5.5 mm holes", "measured": "new hole Ø5.5 ×2"}],
        "unexplained": ["−20 mm³ removed"], "removed_volume": 1960.0, "checked_faces": 5, "faces": 43,
        "why": "the motor plate must bolt through the rail", "not_checked": ["machined.tap"],
        "not_checked_titles": ["Tap drill and depth"]}


@pytest.mark.pr_ui
def test_tree_and_panel_show_the_bought_part_and_its_changes(qtbot):
    from gusset.app.panels import DfmPanel, ModelTree

    tree = ModelTree()
    qtbot.addWidget(tree)
    item = {"name": "rail_cut", "kind": "part", "ok": True, "provenance": PROV, "dfm": [],
            "dfm_summary": {"errors": 0, "warnings": 0, "info": 0}, "metrics": {"volume": 1, "valid": True},
            "process_info": {"modified": INFO}}
    stock = {"name": "rail_2020", "kind": "component", "ok": True, "provenance": BOUGHT}
    asm = {"ok": True, "instances": [{"name": "rail", "source": "rail_cut", "tag": "MACHINED", "provenance": PROV,
                                      "ok": True, "ground": True}],
           "joints": [], "dof": {"total": 0}, "annotations": None}
    tree.set_model([item, stock], asm)
    text = tree.instance_text("rail")
    assert "BOUGHT" in text and "✎ MACHINED" in text
    assert "McMaster 47065T101 · machined by Homegrown · 2 changes" in text
    assert "2. Two 5.5 mm holes" in tree.instance_rows["rail"].toolTip(0)
    assert "Bought as stock for rail_cut" in tree.labels["rail_2020"].text()  # not "Not in assembly"

    panel = DfmPanel()
    qtbot.addWidget(panel)
    panel.show_item(item)
    head = panel.header.text()
    assert "BOUGHT PART" in head and "McMaster 47065T101" in head and "Product page" in head
    assert "1. Cut to 280 mm" in head and "−1.94 cm³ removed" in head and "new hole Ø5.5 ×2" in head
    assert "not in the list: −20 mm³ removed" in head and "Why not a made part" in head
    assert "DFM checks only the 5 faces the changes made (of 43)" in head
    assert "the bought part is the stock" in panel.toPlainText()
    with qtbot.waitSignal(panel.boughtShowRequested) as shown:
        panel._on_link("bought:show:rail_2020")
    assert shown.args == ["rail_2020"]
    # a bought component offers Modify…, the user's own choice
    panel.show_item(stock)
    assert 'href="modify:bought"' in panel.header.text() and "Only when no made part can do it" in panel.header.text()
    with qtbot.waitSignal(panel.modifyRequested) as asked:
        panel._on_link("modify:bought")
    assert asked.args == ["rail_2020"]


@pytest.mark.pr_ui
def test_modify_card_and_dialog(qtbot, tmp_path):
    from gusset.app.agent_panel import AgentPanel
    from gusset.app.modify_dialog import ModifyBoughtDialog
    from gusset.app.task_report import modify_card_html

    card = {"component": "rail_2020", "label": "McMaster 47065T101", "changes": ["Cut to 280 mm"],
            "why": "the plate cannot reach", "tried": ["a clamp bracket"], "process": "machined", "answer": None}
    seen = []
    html = modify_card_html({"id": "T-1", "status": "open"}, card, 400,
                            buttons=lambda ref, acts: seen.append((ref, acts)) or "BUTTONS")
    assert "Modify a bought part?" in html and "Machine <b>rail_2020</b>" in html and "BUTTONS" in html
    assert "Tried first: a clamp bracket" in html and "Costs a purchase plus a machining job" in html
    assert seen == [("T-1/rail_2020", [("modify_other", "Find another way"), ("modify_allow", "Allow: modify it")])]
    assert "You allowed it" in modify_card_html({"id": "T-1", "status": "open"}, {**card, "answer": "allow"}, 400,
                                                buttons=None)
    # in the task's conversation: the card, but not for the user's own Modify… (that is their message)
    panel = AgentPanel()
    qtbot.addWidget(panel)
    panel.task_root = tmp_path
    asked = {**card, "seq": 1}
    panel.show_task({"id": "T-1", "title": "Cable clips", "status": "open", "revisions": [],
                     "cards": {"modify": {"rail_2020": asked, "shaft": {**asked, "component": "shaft", "by_user": True}}}})
    panel.show_conversation("T-1")
    qtbot.waitUntil(lambda: "Modify a bought part?" in panel.transcript.toPlainText(), timeout=3000)
    assert "shaft" not in panel.transcript.toPlainText()
    buttons = review_buttons(panel.transcript)
    assert {"modify_allow", "modify_other"} <= set(buttons) and buttons["modify_allow"].text() == "Allow: modify it"
    dialog = ModifyBoughtDialog("rail_2020", "McMaster 47065T101")
    qtbot.addWidget(dialog)
    assert not dialog.ok.isEnabled()
    dialog.request.setPlainText("  cut to 280 mm ")
    assert dialog.ok.isEnabled() and dialog.text() == "cut to 280 mm"
    assert dialog.message().startswith("Modify the bought part rail_2020 (machined): cut to 280 mm")
    assert "is allowed in this task" in dialog.message()


DRILLED_RAIL = '''from build123d import *
from gusset import Machined, modified

PART = modified("rail_2020x300", by="homegrown", process=Machined(material="6061-T6"),
                changes=["Two 5.5 mm holes through the slot faces, 40 mm and 260 mm from the end"],
                why="the cable clips bolt through the rail; no made part reaches there")


def machine(rail):
    return rail - [Pos(0, 0, z) * Rot(0, 90, 0) * Cylinder(2.75, 40) for z in (40, 260)]


result = PART.builder(modify=machine, setups=["+Z", "-Z", "+X"]).part()
'''


@pytest.mark.pr_ui
def test_a_modified_rail_in_the_window(qtbot, tmp_path, fake_cli, evidence_dir):
    """The catalog demo's rail drilled by Homegrown: the tree's badges, the panel's bought part and changes, the
    bought rail as its stock, and the rail still looking like the anodized extrusion it is bought as."""
    from gusset.app import look

    project = tmp_path / "catalog_demo"
    shutil.copytree(REPO / "examples" / "catalog_demo", project, ignore=shutil.ignore_patterns(".gusset", "exports"))
    (project / "parts" / "rail_drilled.py").write_text(DRILLED_RAIL, encoding="utf-8")
    asm = project / "assembly.py"
    asm.write_text(asm.read_text(encoding="utf-8").replace('"rail", "rail_2020x300"', '"rail", "rail_drilled"'),
                   encoding="utf-8")
    w = open_window(qtbot, project, count=12)
    assert w.assembly["ok"]
    text = w.tree.instance_text("rail")
    assert "✎ MACHINED" in text and "machined by Homegrown · 1 change" in text
    assert "Bought as stock for rail_drilled" in w.tree.labels["rail_2020x300"].text()
    prov = w.items["rail_drilled"]["provenance"]
    assert look.finish_name(prov) == look.finish_name(w.items["rail_2020x300"]["provenance"])
    w.tree.setCurrentItem(w.tree.instance_rows["rail"])
    head = w.process_panel.header.text()
    assert "BOUGHT PART" in head and "1. Two 5.5 mm holes" in head and "new hole Ø5.5 ×2" in head
    assert "dfm_error" not in w.items["rail_drilled"] and w.items["rail_drilled"]["dfm_summary"]["errors"] == 0
    w.status_panel.drain()  # the log is the whole session's: only this part's errors count
    assert [ln for ln in w.status_panel.text().splitlines() if " error " in ln and "rail_drilled" in ln] == []
    w.viewer.clear_selection()
    capture_window(w, w.viewer, evidence_dir / "ui-modified-bought-rail.png")
    w.process_panel._on_link("bought:show:rail_2020x300")
    assert w.process_panel.item["name"] == "rail_2020x300" and 'href="modify:bought"' in w.process_panel.header.text()
    capture_window(w, w.viewer, evidence_dir / "ui-modified-bought-stock.png")

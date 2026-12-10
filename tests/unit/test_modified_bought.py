"""Modified bought parts: a bought component machined or turned to fit, only when the user allowed it."""

import shutil
from pathlib import Path

import pytest

from gusset import Machined, SheetMetal, Turned, modified
from gusset.assembly import bom
from gusset.project import check_part_source, modified_component, part_header_kind
from gusset.provenance import ProvenanceError
from gusset.service import ProjectService, ServiceError
from gusset.tasks import TaskError, TaskManager, asking_modify

EXAMPLES = Path(__file__).resolve().parents[2] / "examples"

SHORT_SCREW = '''from build123d import *
from gusset import Machined, modified

PART = modified("screw_m5x12", by="homegrown", process=Machined(material="304 stainless"),
                changes=["Cut 1 mm off the tip"], why="the plate below is 1 mm thinner than the screw needs")


def cut(screw):
    return screw - Pos(0, 0, -11) * Box(20, 20, 4, align=(Align.CENTER, Align.CENTER, Align.MAX))


result = PART.builder(modify=cut).part()
'''

DRILLED_RAIL = '''from build123d import *
from gusset import Machined, modified

PART = modified("rail_2020x300", by="homegrown", process=Machined(material="6061-T6"),
                changes=["Two 5.5 mm holes through, 40 mm and 260 mm from the end"{more}])


def machine(rail):
    holes = [Pos(0, 0, z) * Rot(0, 90, 0) * Cylinder(2.75, 40) for z in (40, 260)]
    return {body}


result = PART.builder(modify=machine, setups=["+Z", "-Z", "+X"]).part()
'''


# ---------------------------------------------------------------- provenance
def test_modified_declares_the_bought_part_its_maker_and_changes():
    p = modified("rail_2020", by="homegrown", process=Machined(material="6061-T6"), changes=[" Cut to 280 mm "],
                 why="no made part can")
    d = p.to_dict()
    assert d["kind"] == "made" and d["tag"] == "MACHINED" and d["maker"] == "homegrown"
    assert d["modified"] == {"component": "rail_2020", "changes": ["Cut to 280 mm"], "why": "no made part can"}
    assert modified("shaft", by="homegrown", process=Turned(material="1045", bar_diameter=8), changes=["x"])
    with pytest.raises(ProvenanceError, match="Machined.*or Turned"):
        modified("plate", by="oshcut", process=SheetMetal(material="5052-H32", thickness=1.6), changes=["bend"])
    with pytest.raises(ProvenanceError, match="changes"):
        modified("rail_2020", by="homegrown", process=Machined(material="6061-T6"), changes=[])
    with pytest.raises(ProvenanceError, match="component"):
        modified("Rail 2020", by="homegrown", process=Machined(material="6061-T6"), changes=["x"])
    with pytest.raises(ProvenanceError, match="by="):
        modified("rail_2020", process=Machined(material="6061-T6"), changes=["x"])
    with pytest.raises(ProvenanceError, match="not a STEP"):
        p.imported("rail.step")


def test_a_modified_header_is_a_part_header():
    assert part_header_kind(SHORT_SCREW) == "modified"
    assert modified_component(SHORT_SCREW) == "screw_m5x12"
    assert modified_component("PART = made(by='x', process=Machined(material='a'))\nresult = 1\n") is None
    check_part_source(SHORT_SCREW)
    with pytest.raises(ProvenanceError, match="names no maker"):
        check_part_source('PART = modified("screw_m5x12", process=None)\nresult = 1\n')


# --------------------------------------------------------------------- kernel
@pytest.fixture
def rail_project(tmp_path):
    dest = tmp_path / "catalog_demo"
    shutil.copytree(EXAMPLES / "catalog_demo", dest, ignore=shutil.ignore_patterns(".gusset", "exports"))
    return dest


def _build(root: Path, code: str, kernel) -> dict:
    (root / "parts" / "rail_drilled.py").write_text(code, encoding="utf-8")
    service = ProjectService(root, kernel)
    service.regen(["rail_drilled"], components=["rail_2020x300"], motion=False)
    return service.results["rail_drilled"]


def test_the_kernel_starts_from_the_bought_part_and_checks_only_the_changes(rail_project, kernel):
    """The bought rail's solid is machined; its frames carry over; DFM runs only on the faces the changes made (the
    T-slot's own sharp corners and undercuts are the vendor's), and each change gets what Gusset measures."""
    item = _build(rail_project, DRILLED_RAIL.format(more="", body="rail - holes"), kernel)
    assert item["ok"], item.get("error")
    prov = item["provenance"]
    assert prov["modified"]["bought"]["component"] == "rail_2020x300"
    assert prov["modified"]["bought"]["library"]["generator"].endswith("TSlotExtrusion")
    assert {"end_a", "end_b", "side_nx", "axis"} <= set(item["frames"])
    assert "dfm_error" not in item and item["dfm_summary"]["errors"] == 0, (item.get("dfm_error"), item["dfm"])
    info = item["process_info"]["modified"]
    assert "imported" not in item["process_info"]
    assert [c["measured"] for c in info["changes"]] == ["new hole Ø5.5 ×2"]
    assert info["unexplained"] == [] and 0 < info["checked_faces"] < info["faces"]


def test_dfm_still_fires_on_the_changes(rail_project, kernel):
    """Holes across the rail need a setup that reaches them: from the ends (+Z, -Z) alone the maker cannot drill
    them, and that error is about the changes, so it stays."""
    code = DRILLED_RAIL.format(more="", body="rail - holes").replace('setups=["+Z", "-Z", "+X"]', 'setups=["+Z", "-Z"]')
    item = _build(rail_project, code, kernel)
    assert item["ok"] and "dfm_error" not in item, item.get("dfm_error")
    assert [f["rule"] for f in item["dfm"] if f["severity"] == "error"] == ["machined.reach"]


def test_a_change_the_list_does_not_name_is_unexplained(rail_project, kernel):
    item = _build(rail_project, DRILLED_RAIL.format(more="", body="rail - holes - Pos(0, 0, 300) * Box(40, 40, 20)"),
                  kernel)
    assert item["ok"], item.get("error")
    assert len(item["process_info"]["modified"]["unexplained"]) == 1


def test_a_modification_only_removes_material(rail_project, kernel):
    item = _build(rail_project, DRILLED_RAIL.format(more="", body="rail + Pos(0, 0, 150) * Box(30, 30, 5)"), kernel)
    assert not item["ok"] and "only removes material" in item["error"]
    item = _build(rail_project, DRILLED_RAIL.format(more="", body="rail"), kernel)
    assert not item["ok"] and "leaves the bought part as it is" in item["error"]
    item = _build(rail_project, DRILLED_RAIL.format(more="", body="rail - holes").replace(
        "rail_2020x300", "no_such_rail"), kernel)
    assert not item["ok"] and "no bought component 'no_such_rail'" in item["error"]


# ---------------------------------------------------------------------- tasks
@pytest.fixture
def setup(kernel, demo_project):
    service = ProjectService(demo_project, kernel)
    service.regen()
    return service, TaskManager(service)


def test_only_the_users_allow_lets_the_agent_modify_a_bought_part(setup, demo_project):
    """ask_modify_bought puts a card in the task; until the user's Allow, modify_bought, new_part and edit_part refuse
    a file that modifies the component. Allowed, modify_bought makes the part and swaps the instances in one step."""
    service, tasks = setup
    tasks.turn_active = True
    sb = tasks.ensure_open()
    sb.add_component("bracket", name="spare")  # a change, so only the open question holds the proposal
    with pytest.raises(ServiceError, match="has not allowed"):
        sb.new_part("short_screw", SHORT_SCREW)
    with pytest.raises(ServiceError, match="has not allowed.*ask_modify_bought"):
        sb.modify_bought("screw_m5x12", "short_screw", SHORT_SCREW)
    with pytest.raises(TaskError, match="no bought component"):
        tasks.modify_card(None, "nothing", ["x"], why="y", tried=["z"])
    with pytest.raises(TaskError, match="tried"):
        tasks.modify_card(None, "screw_m5x12", ["Cut 1 mm off"], why="the plate is thin")
    out = tasks.modify_card(None, "screw_m5x12", ["Cut 1 mm off the tip"], why="the plate is thin",
                            tried=["a shorter catalog screw: M5 x 10 is too short"], process="machined")
    assert out["asked"] and "End your turn" in out["note"]
    task = tasks.get("T-1")
    assert asking_modify(task) == ["screw_m5x12"] and task["cards"]["modify"]["screw_m5x12"]["label"]
    with pytest.raises(TaskError, match="wait for their answer"):
        tasks.propose(title="x", summary="x", changes=[{"part": "assembly", "what": "x"}])
    tasks.answer_modify("T-1", "screw_m5x12", allow=False)
    assert tasks.modify_grants("T-1") == {}
    with pytest.raises(ServiceError, match="has not allowed"):
        sb.modify_bought("screw_m5x12", "short_screw", SHORT_SCREW)
    tasks.answer_modify("T-1", "screw_m5x12", allow=True)
    assert set(tasks.modify_grants("T-1")) == {"screw_m5x12"}
    with pytest.raises(ServiceError, match="PART = modified\\('screw_m5x12'"):
        sb.modify_bought("screw_m5x12", "short_screw", SHORT_SCREW.replace("screw_m5x12", "set_screw_m3x4"))
    out = sb.modify_bought("screw_m5x12", "short_screw", SHORT_SCREW)
    assert out["instances"] == ["screw_1", "screw_2"] and out["changes"][0]["text"] == "Cut 1 mm off the tip"
    text = (sb.root / "assembly.py").read_text(encoding="utf-8")
    assert 'ASSEMBLY.add("screw_1", "short_screw")' in text and "screw_m5x12" not in text.split("# joints")[0]
    assert (sb.root / "components" / "screw_m5x12" / "component.toml").is_file()  # the stock stays
    assert sb.results["short_screw"]["provenance"]["modified"]["component"] == "screw_m5x12"
    sb.edit_part("short_screw", find="Cut 1 mm off the tip", replace="Cut 1 mm off the screw's tip")  # same part
    assert "short_screw" not in (demo_project / "assembly.py").read_text(encoding="utf-8")  # project untouched


def test_the_users_modify_request_is_their_allow(setup):
    _service, tasks = setup
    tid = tasks.start("Modify screw_m5x12", "Modify screw_m5x12")["id"]
    tasks.grant_modify(tid, "screw_m5x12", "cut 1 mm off the tip")
    assert set(tasks.modify_grants(tid)) == {"screw_m5x12"} and asking_modify(tasks.get(tid)) == []
    assert tasks.sandbox(tid).modify_bought("screw_m5x12", "short_screw", SHORT_SCREW)["part"] == "short_screw"


# ------------------------------------------------------------------------ BOM
def test_the_bom_buys_the_bought_part_first_and_lists_its_maker():
    bought = {"kind": "bought", "tag": "BOUGHT", "vendor": "mcmaster", "part_number": "47065T101",
              "description": "T-slotted framing rail", "cad_origin": "vendor_api", "component": "rail"}
    prov = {"kind": "made", "tag": "MACHINED", "process": "machined", "material": "6061-T6", "maker": "homegrown",
            "maker_name": "Homegrown",
            "modified": {"component": "rail", "changes": ["Cut to 280 mm", "Two holes"], "bought": bought}}
    table = bom.rows({"instances": [{"name": "rail", "source": "rail_cut", "kind": "part", "provenance": prov}]})
    made, buy = table
    assert made["kind"] == "made" and made["maker"] == "Homegrown" and made["stock"] == "bought: rail"
    assert "Cut to 280 mm; Two holes" in made["description"]
    assert buy["kind"] == "bought" and buy["name"] == "rail" and buy["qty"] == 1
    assert buy["supplier"] == "McMaster-Carr" and buy["order_ref"] == "McMaster-Carr 47065T101"
    assert "buy first: Homegrown modifies it into rail_cut" in buy["description"]

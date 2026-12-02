"""Bridge: context, variants from every template (built in staging, DFM, interference, mass,
FE flex), apply as one history step, undo byte-for-byte, rollback, and the rules (components
only, never change a bought component)."""

import hashlib
import json
import shutil

import pytest

from gusset.kernel.client import KernelClient
from gusset.service import ProjectService, ServiceError
from tests.conftest import BRIDGE_DEMO

TOP = "base_plate/face/11"  # the plate's top face
SELECTION = ["bearing", TOP]


def snapshot(root):
    return {p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest() for p in root.rglob("*")
            if p.is_file() and ".gusset" not in p.parts and "exports" not in p.parts}


@pytest.fixture(scope="module")
def proposed(tmp_path_factory):
    """One proposal of the three default variants on a copy of the demo (shared, read-only)."""
    root = tmp_path_factory.mktemp("bridge") / "bridge_demo"
    shutil.copytree(BRIDGE_DEMO, root, ignore=shutil.ignore_patterns(".gusset", "exports"))
    kernel = KernelClient()
    service = ProjectService(root, kernel)
    service.regen()
    before = snapshot(root)
    ctx = service.bridge_context(SELECTION)
    summary = service.propose_bridge(selection=SELECTION)
    yield {"service": service, "root": root, "ctx": ctx, "summary": summary, "before": before}
    kernel.close()


def _save(evidence_dir, name, obj):
    (evidence_dir / name).write_text(json.dumps(obj, indent=1, default=str), encoding="utf-8")


def test_context_for_the_demo(proposed, evidence_dir):
    ctx = proposed["ctx"]
    _save(evidence_dir, "bridge-context.json", ctx)
    comps = {c["component"]: c for c in ctx["components"]}
    assert ctx["support"] == "base_plate" and ctx["supported"] == ["bearing"]
    assert comps["bearing"]["kind"] == "seat" and comps["bearing"]["diameter"] == 26.0
    assert comps["bearing"]["frame_ref"] == {"frame": "outer"} and comps["bearing"]["floating"]
    assert comps["base_plate"]["kind"] == "plane" and comps["base_plate"]["frame_world"]["z"] == [0, 0, 1]
    pair = ctx["pairs"][0]
    assert pair["gap"] == pytest.approx(58.0) and pair["span"] == pytest.approx(58.0)
    assert pair["foot"] == pytest.approx([0, 0, 2.032]) and pair["axis_angle_to_normal"] == 0
    # keep-out: the lever, swept over its +-40 degree swing (wider than at 0 degrees)
    lever = next(k for k in ctx["keepout"] if k["component"] == "lever")
    assert lever["moving"] and lever["swept_by"] == ["lever_pivot"]
    assert lever["box"][1][1] > 20 and lever["box"][0][1] < -20
    assert ctx["process"]["default"] == "sheet_metal" and set(ctx["process"]["others"]) == {"machined", "printed"}
    m4 = next(s for s in ctx["fasteners"]["screws"] if s["size"] == "M4")
    assert m4["support"] == {"kind": "pem", "part_number": "CLS-M4-2", "hole": 5.41, "min_edge": 6.9,
                             "min_sheet": 1.4}
    assert ctx["load"]["source"] == "default" and ctx["load"]["force"] >= 5 and "bearing weight" in ctx["load"]["text"]
    ok = [t["template"] for t in ctx["templates"] if t["ok"]]
    assert ok[0] == "sheet_z_bracket" and set(ok) == {"sheet_z_bracket", "machined_block", "printed_tower"}
    assert any(not t["ok"] and t["template"] == "tube_strut" for t in ctx["templates"])


def test_every_template_builds_and_is_dfm_clean(proposed, evidence_dir):
    summary = proposed["summary"]
    _save(evidence_dir, "bridge-variants.json", summary)
    variants = {v["letter"]: v for v in summary["variants"]}
    assert [v["template"] for v in variants.values()] == ["sheet_z_bracket", "machined_block", "printed_tower"]
    assert len({v["process"] for v in variants.values()}) == 3  # different processes
    for v in variants.values():
        assert v["ok"], v
        assert v["dfm"]["errors"] == 0 and v["dfm"]["warnings"] == 0, (v["letter"], v["dfm"])
        assert v["mass_g"] > 0 and v["flex_mm"] > 0 and v["stiffness"]["estimate"]
        assert "bearing weight" in v["stiffness"]["load"]
        assert v["interference"] == [], v["interference"]
        assert v["checks"]["floating_after"] == [] and v["checks"]["dof_after"] == v["checks"]["dof_before"] == 1
        assert v["checks"]["supported_moved"]["distance"] < 1e-6  # the bearing stays where it was
        screws = [f for f in v["fasteners"] if f.get("kind") != "pem"]
        assert screws and screws[0]["size"] == "M4" and screws[0]["qty"] == 2
        assert v["changes"] and v["changes"][0]["part"] == "base_plate" and "CLS-M4-2" in v["changes"][0]["what"]
    # stiffer and heavier as the process changes: the sheet Z flexes most, the machined block least
    assert variants["B"]["flex_mm"] < variants["C"]["flex_mm"] < variants["A"]["flex_mm"]
    assert variants["A"]["mass_g"] < variants["C"]["mass_g"] < variants["B"]["mass_g"]


def test_staging_never_touches_the_project(proposed):
    assert snapshot(proposed["root"]) == proposed["before"]
    stage = proposed["root"] / ".gusset" / "staging" / proposed["summary"]["bridge"]
    assert (stage / "A" / "parts" / "bearing_bracket.py").is_file() and (stage / "proposal.json").is_file()


def test_ghost_has_part_screws_and_new_holes(proposed):
    g = proposed["service"].ghost("A")
    assert g["part"]["name"] == "bearing_bracket" and g["part"]["tag"] == "SHEET"
    assert len(g["fasteners"]) == 2 and all(f["brep"] for f in g["fasteners"])
    assert g["changed"][0]["name"] == "base_plate" and len(g["changed"][0]["faces"]) == 2


def test_apply_then_undo_restores_every_file(proposed, evidence_dir):
    service, root, before = proposed["service"], proposed["root"], proposed["before"]
    bearing_files = {k: v for k, v in before.items() if k.startswith("components/bearing_6000/")}
    report = service.apply_bridge("A")
    _save(evidence_dir, "bridge-apply.json", report)
    after = snapshot(root)
    changed = sorted(k for k in set(after) | set(before) if after.get(k) != before.get(k))
    assert changed == ["assembly.py", "components/screw_m4x8/component.toml", "parts/base_plate.py",
                       "parts/bearing_bracket.py"]
    # a bought component is never changed
    assert {k: after[k] for k in bearing_files} == bearing_files
    # the new part: made, with provenance, DFM clean; rigid joints to both components; screws and PEM in the BOM
    item = service.results["bearing_bracket"]
    assert item["ok"] and item["provenance"]["kind"] == "made" and item["provenance"]["tag"] == "SHEET"
    assert report["dfm"]["bearing_bracket"]["errors"] == 0
    joints = {j["name"]: j for j in service.assembly["joints"]}
    assert joints["bearing_bracket_on_base_plate"]["type"] == "rigid"
    assert {joints["bearing_bracket_on_base_plate"]["a"]["instance"],
            joints["bearing_on_bearing_bracket"]["b"]["instance"]} == {"base_plate", "bearing"}
    # how each is held: the bracket by its two screws into the PEM nuts pressed into the plate, the bearing pressed in
    mount, seat = joints["bearing_bracket_on_base_plate"], joints["bearing_on_bearing_bracket"]
    assert mount["join"]["kind"] == "fastened" and len(mount["join"]["screws"]) == 2 and mount["join_ok"], mount
    assert seat["join"] == {"kind": "pressed"} and seat["join_ok"]
    assert not [e for e in report["checks"]["errors"] if "rigid joint" in e], report["checks"]["errors"]
    assert report["checks"]["floating"] == [] and report["checks"]["dof"] == 1  # 0 DOF added
    assert report["checks"]["interference"] == [] and report["checks"]["motion_interference"] == []
    bom = {r["name"]: r for r in report["bom"]}
    assert bom["screw_m4x8"]["qty"] == 2 and bom["CLS-M4-2"]["qty"] == 2 and bom["CLS-M4-2"]["kind"] == "hardware"
    assert report["history_step"]["title"].startswith("bridge bearing → base_plate: A")
    # undo: one step restores every file byte-for-byte and rebuilds
    out = service.undo()
    assert out["undone"][0]["title"] == report["history_step"]["title"]
    assert snapshot(root) == before
    assert "bearing_bracket" not in service.results and service.assembly["floating"] == ["bearing"]
    _save(evidence_dir, "bridge-undo.json", {"undone": out["undone"], "files_restored": changed,
                                             "byte_for_byte": snapshot(root) == before})
    # the proposal is still valid after its apply is undone: no variant is applied, and it applies again
    variants = {v["letter"]: v for v in service.bridge_proposal()["variants"]}
    assert not any(v.get("applied") for v in variants.values())
    # redo puts the bridge back (and the proposal says A is applied again)
    service.redo()
    assert snapshot(root) == after and service.assembly["floating"] == []
    assert variants["A"]["applied"] and not variants["B"]["applied"]
    with pytest.raises(ServiceError, match="already applied"):
        service.apply_bridge("A")
    # undo, then apply B instead: the undone proposal is appliable
    service.undo()
    report_b = service.apply_bridge("B")
    assert report_b["applied"] == "B" and "bearing_block" in service.results
    assert variants["B"]["applied"] and not variants["A"]["applied"]
    service.undo()
    assert snapshot(root) == before


def test_selection_must_be_components(bridge_project, kernel):
    service = ProjectService(bridge_project, kernel)
    service.regen()
    shutil.copy(bridge_project / "parts" / "lever.py", bridge_project / "parts" / "spare.py")
    service.regen(["spare"])
    for bad, why in ((["bearing_6000", TOP], "not a component of the assembly"),  # the source, not an instance
                     (["spare", TOP], "not instanced in assembly.py"),  # a part that is not in the assembly
                     (["bearing"], "two or more components"),
                     ([TOP, "base_plate/face/3"], "two or more components"),
                     ([{"component": "nowhere", "topology": "face", "index": 1}, "bearing"], "not a component")):
        with pytest.raises(ServiceError, match=why):
            service.bridge_context(bad)
        with pytest.raises(ServiceError, match=why):
            service.propose_bridge(selection=bad)


def test_never_changes_a_bought_component(bridge_project, kernel):
    service = ProjectService(bridge_project, kernel)
    service.regen()
    out = service.propose_bridge(variants=[{"template": "printed_tower", "edits": [
        {"part": "bearing", "find": "SKT", "replace": "SKF"}]}], selection=SELECTION)
    v = out["variants"][0]
    assert not v["ok"] and "never changes a bought component" in v["error"]
    with pytest.raises(ServiceError, match="cannot be applied"):
        service.apply_bridge("A")


def test_failed_apply_rolls_the_whole_step_back(bridge_project, kernel):
    service = ProjectService(bridge_project, kernel)
    service.regen()
    before = snapshot(bridge_project)
    out = service.propose_bridge(variants=[{"template": "printed_tower"}], selection=SELECTION)
    assert out["variants"][0]["ok"]
    # the part file fails to run at apply (as if it changed under us): nothing may stay behind
    v = service.bridge_proposal()["variants"][0]
    v["file_text"]["parts/bearing_tower.py"] = v["file_text"]["parts/bearing_tower.py"].replace(
        "result = p.part()", "result = p.part()\nraise RuntimeError('boom')")
    with pytest.raises(ServiceError, match="rolled back"):
        service.apply_bridge("A")
    assert snapshot(bridge_project) == before and service.history_summary()["count"] == 0
    assert service.assembly["ok"] and service.assembly["floating"] == ["bearing"]


def test_stale_proposal_is_refused(bridge_project, kernel):
    service = ProjectService(bridge_project, kernel)
    service.regen()
    service.propose_bridge(variants=[{"template": "printed_tower"}], selection=SELECTION)
    path = bridge_project / "assembly.py"
    path.write_text(path.read_text(encoding="utf-8") + "\n# edited by hand\n", encoding="utf-8")
    with pytest.raises(ServiceError, match="changed since the proposal"):
        service.apply_bridge("A")


def test_custom_code_and_stated_load(bridge_project, kernel):
    """The agent's own part file (bridge coordinates) with its screw holes, and a stated load."""
    service = ProjectService(bridge_project, kernel)
    service.regen()
    code = '''\
from build123d import *
from gusset import made, Machined

PART = made(by="jlccnc", process=Machined(material="6061-T6", stock=(64, 34, 64), min_tool_diameter=16), description="slab")

m = PART.builder()
m.stock()
top = m.setup("top", "+Z")
top.profile(Rectangle(34, 34), depth=56)
top.bore(26, depth=6)
top.drill(17, through=True)
bottom = m.setup("bottom", "-Z")
bottom.drill(4.5, depth=9, at=[(-24, 0), (24, 0)])
result = m.part()
'''
    holes = [{"at": [-24, 0], "size": "M4"}, {"at": [24, 0], "size": "M4"}]
    out = service.propose_bridge(variants=[{"code": code, "name": "slab", "holes": holes}], selection=SELECTION,
                                 load={"force": 40})
    v = out["variants"][0]
    # along x the slab runs into the lever's keep-out: the variant reports it
    assert not v["ok"] and {c for f in v["interference"] for c in f["components"]} >= {"lever", "slab"}
    turned = (code.replace("stock=(64, 34, 64)", "stock=(34, 64, 64)")
              .replace("at=[(-24, 0), (24, 0)]", "at=[(0, -24), (0, 24)]"))
    holes = [{"at": [0, -24], "size": "M4"}, {"at": [0, 24], "size": "M4"}]
    out = service.propose_bridge(variants=[{"code": turned, "name": "slab", "holes": holes}], selection=SELECTION,
                                 load={"force": 40})
    v = out["variants"][0]
    assert v["ok"], v
    assert v["name"] == "slab" and v["template"] == "custom" and v["stiffness"]["force"] == 40
    assert v["stiffness"]["load"] == "40 N stated"


def test_tube_strut_welds_between_made_plates(tmp_path, kernel, evidence_dir):
    """The tube template on two made aluminium plates facing each other: DFM clean, welded."""
    root = tmp_path / "struts"
    (root / "parts").mkdir(parents=True)
    (root / "gusset.toml").write_text('[project]\nname = "struts"\nunits = "mm"\n', encoding="utf-8")
    for name in ("deck", "lid"):
        (root / "parts" / f"{name}.py").write_text(
            "from build123d import *\nfrom gusset import made, Machined\n"
            "PART = made(by='jlccnc', process=Machined(material=\"6061-T6\", stock=(60, 60, 6)))\n"
            "m = PART.builder()\nm.stock()\nresult = m.part()\n", encoding="utf-8")
    (root / "assembly.py").write_text(
        "from gusset.assembly import *\nASSEMBLY = Assembly(\"struts\")\n# components\n"
        "ASSEMBLY.add(\"deck\", ground=True)\nASSEMBLY.add(\"lid\", at=(0, 0, 56))\n# joints\n", encoding="utf-8")
    service = ProjectService(root, kernel)
    service.regen()
    ctx = service.bridge_context(["deck", "lid"])
    assert ctx["pairs"][0]["gap"] == pytest.approx(50.0)
    out = service.propose_bridge(variants=[{"template": "tube_strut"}], selection=["deck", "lid"])
    v = out["variants"][0]
    _save(evidence_dir, "bridge-tube-strut.json", v)
    assert v["ok"], v
    assert v["tag"] == "TUBE" and v["dfm"]["errors"] == 0 and v["dfm"]["warnings"] == 0
    assert v["fasteners"] == [] and v["changes"] == [] and v["flex_mm"] > 0
    assert v["checks"]["errors"] == []  # both ends welded along the tube's end edges
    rep = service.apply_bridge("A")
    assert rep["checks"]["floating"] == [] and rep["checks"]["interference"] == []
    text = (root / "assembly.py").read_text(encoding="utf-8")
    assert text.count('join=welded(edge("lid_strut",') == 2


def test_template_params_are_honoured_or_refused(bridge_project, kernel):
    """The agent's parameters change the part (a wider column, a bigger tower); unknown ones are refused."""
    from gusset.bridge import templates as tpl
    from gusset.bridge.context import BridgeError

    service = ProjectService(bridge_project, kernel)
    service.regen()
    ctx = service._context(SELECTION, None)
    assert tpl.draft("machined_block", ctx, {"column": 40}).params["column"] == 40
    assert "Rectangle(40, 40)" in tpl.draft("machined_block", ctx, {"column": 40}).code
    assert tpl.draft("printed_tower", ctx, {"od": 40}).params["od"] == 40
    assert tpl.draft("sheet_z_bracket", ctx, {"thickness": 3.175}).params["thickness"] == 3.175
    with pytest.raises(BridgeError, match="has no parameter colour"):
        tpl.draft("printed_tower", ctx, {"colour": "red"})
    with pytest.raises(BridgeError, match="less than 1.5 mm of wall"):
        tpl.draft("machined_block", ctx, {"column": 27})


def test_a_variant_proposed_before_a_task_is_used_in_it(bridge_project, kernel):
    """Use on a card is a shortcut: the agent's apply_bridge opens a task, whose sandbox has the proposal
    made on the project; the task step records the variant, so undo and redo of the task move the card."""
    from gusset.tasks import TaskError, TaskManager

    service = ProjectService(bridge_project, kernel)
    service.regen()
    service.propose_bridge(variants=[{"template": "printed_tower"}], selection=SELECTION)
    uid = service.bridge_proposal()["uid"]
    before = snapshot(bridge_project)
    tasks = TaskManager(service)
    tasks.request = "Use bridge variant A"
    tasks.turn_active = True
    sb = tasks.ensure_open()
    assert sb.bridge_proposal()["uid"] == uid  # adopted, a copy
    assert sb.bridge_proposal() is not service.bridge_proposal()
    rep = sb.apply_bridge("A")
    assert snapshot(bridge_project) == before and sb.applied_bridges() == [[uid, "A"]]
    assert service.applied_bridges() == [] and not service.bridge_proposal()["variants"][0].get("applied")
    with pytest.raises(TaskError, match=r"base_plate \(part changed\): no note explains it"):
        tasks.propose(title="Use bridge variant A", summary="the printed tower",
                      changes=[{"part": rep["part"], "what": "New printed tower", "why": "the user's pick"}])
    tasks.propose(title="Use bridge variant A", summary="the printed tower", changes=[
        {"part": rep["part"], "what": "New printed tower", "why": "the user's pick"},
        {"part": "base_plate", "what": "Two holes for the tower's screws", "why": "they hold the tower"},
        {"part": "assembly", "what": "Tower fastened to the plate with 2 × screw_m4x12 (screw_m4x12_1, screw_m4x12_2)",
         "why": "the bridge's screws"}])
    tasks.turn_active = False
    tasks.apply("T-1")
    step = service.history.steps()[-1]
    assert step["kind"] == "task" and step["info"]["bridges"] == [[uid, "A"]]
    assert service.applied_bridges() == [[uid, "A"]]
    assert service.sync_bridge_applied() == {service.bridge_proposal()["id"]: "A"}
    service.undo()
    assert service.applied_bridges() == [] and snapshot(bridge_project) == before
    assert not service.bridge_proposal()["variants"][0]["applied"]
    service.redo()
    assert service.applied_bridges() == [[uid, "A"]] and service.bridge_proposal()["variants"][0]["applied"]

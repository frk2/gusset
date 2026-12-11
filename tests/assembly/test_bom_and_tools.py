"""The BOM from the demo assembly and the assembly tools of the project service."""

import csv
import io
import shutil

import pytest

from gusset.service import ProjectService, ServiceError


@pytest.fixture
def service(demo_project, kernel):
    s = ProjectService(demo_project, kernel)
    s.regen()
    return s


def test_bom_contents(service, demo_project, evidence_dir):
    out = service.export_bom()
    assert [f["path"] for f in out["files"]] == ["exports/bom.csv", "exports/bom.md"]
    rows = {r["name"]: r for r in out["rows"]}
    assert out["components"] == 8 and out["lines"] == 7
    assert rows["screw_m5x12"]["qty"] == 2 and rows["screw_m5x12"]["instances"] == "screw_1 screw_2"
    assert rows["screw_m5x12"]["order_ref"] == "McMaster-Carr M5 x 12 socket head cap screw"
    assert rows["screw_m5x12"]["generator"] == "bd_warehouse.fastener.SocketHeadCapScrew M5-0.8"
    assert rows["bearing_6000"]["order_ref"] == "McMaster-Carr 6000-2RS" and rows["bearing_6000"]["kind"] == "bought"
    assert rows["base_plate"]["process"] == "machined, then bore Ø26 H7 (Homegrown)" and rows["base_plate"]["material"] == "6061-T6"
    assert rows["bracket"]["stock"] == "1.6 mm sheet" and rows["shaft"]["stock"] == "Ø12 mm bar"
    assert rows["knob"]["tag"] == "PRINTED"
    assert "handle" not in rows  # not instanced, not in the assembly
    text = (demo_project / "exports" / "bom.csv").read_text(encoding="utf-8")
    parsed = list(csv.DictReader(io.StringIO(text)))
    assert sum(int(r["qty"]) for r in parsed) == 8
    md = (demo_project / "exports" / "bom.md").read_text(encoding="utf-8")
    assert "| 2 | screw_m5x12 | bought | library |" in md
    shutil.copy(demo_project / "exports" / "bom.csv", evidence_dir / "bom-demo.csv")
    shutil.copy(demo_project / "exports" / "bom.md", evidence_dir / "bom-demo.md")


def test_tools_build_an_assembly(service, demo_project):
    (demo_project / "assembly.py").unlink()
    service.solve()
    assert service.list_assembly()["exists"] is False
    out = service.add_component("base_plate")
    assert out["instances"][0]["grounded"] and out["code"] == ['ASSEMBLY.add("base_plate", ground=True)']
    service.add_component("bearing_6000", name="bearing")
    assert service.list_assembly()["floating"] == ["bearing"]
    frames = service.joint_frames("bearing")
    assert {"bearing/frame/bore", "bearing/frame/outer"} <= {f["ref"] for f in frames["frames"]}
    pocket = next(f for f in service.joint_frames("base_plate")["faces"] if f.get("radius") == 13)
    with pytest.raises(ServiceError, match="must say how base_plate and bearing are held.*Suggested here: pressed"):
        service.add_joint("rigid", pocket["ref"], "bearing/frame/outer", name="seat")
    with pytest.raises(ServiceError, match="join must be one of"):
        service.add_joint("rigid", pocket["ref"], "bearing/frame/outer", name="seat", join="glued")
    out = service.add_joint("rigid", pocket["ref"], "bearing/frame/outer", name="seat", join="pressed")
    assert out["floating"] == [] and out["dof"] == 0 and 'join=pressed()' in out["code"][0]
    assert out["joint"]["join"] == {"kind": "pressed"}
    service.add_component("shaft")
    out = service.add_joint("revolute", "bearing/frame/bore", "shaft", offset=-2)
    assert out["dof"] == 1 and out["joint"]["type"] == "revolute"
    out = service.set_joint_value("shaft_revolute", 90)
    assert "angle=90" in out["code"][0]
    with pytest.raises(ServiceError, match="outside its limits"):
        service.set_joint_value("shaft_revolute", 400)
    out = service.edit_joint("shaft_revolute", type="cylindrical", position_limits=[-5, 5])
    assert out["dof"] == 2 and "ASSEMBLY.cylindrical" in out["code"][0] and "offset=-2" in out["code"][0]
    service.add_component("bracket")
    # fastened with no screws yet: allowed, and the check says what is missing
    out = service.add_joint("rigid", "base_plate/face/13@end", "bracket/face/11", join="fastened")
    assert 'join=fastened()' in out["code"][0]
    assert "names no screws" in out["joint"]["join_error"]
    # fasten puts the screw into the bracket's hole and adds it to the one fastened joint on the bracket
    out = service.fasten("screw_m5x12", "bracket/face/10")
    assert out["changed"] == ["screw_m5x12_1", "fasten_screw_m5x12_1", "bracket_rigid"] and out["holds"] == "bracket_rigid"
    pose = next(i for i in out["instances"] if i["name"] == "screw_m5x12_1")["pose"]
    assert pose["position"] == [-30, -20, 9.6]
    text = (demo_project / "assembly.py").read_text(encoding="utf-8")
    assert 'join=fastened("screw_m5x12_1")' in text
    joint = next(j for j in out["joints"] if j["name"] == "bracket_rigid")
    assert "join_error" not in joint  # its thread runs into base_plate's tapped M5 hole
    check = service.check_assembly()
    assert check["dof"] == 2 and check["interference"] == [] and check["motion_interference"] == []
    assert not [e for e in check["errors"] if "held" in e["message"] or "rigid joint" in e["message"]]
    out = service.remove("shaft")
    assert out["changed"] == ["shaft", "shaft_revolute"]
    text = (demo_project / "assembly.py").read_text(encoding="utf-8")
    assert "shaft" not in text and 'ASSEMBLY.fasten("screw_m5x12_1"' in text
    # removing the screw takes it out of the joint's fastened list too
    service.remove("screw_m5x12_1")
    text = (demo_project / "assembly.py").read_text(encoding="utf-8")
    assert "join=fastened()" in text and "screw_m5x12_1" not in text
    # edit_joint changes the join; a welded join needs an edge of one of the two sides
    with pytest.raises(ServiceError, match="weld edge must be an edge of base_plate or bracket"):
        service.edit_joint("bracket_rigid", join={"kind": "welded", "edge": "bearing/edge/1"})
    out = service.edit_joint("bracket_rigid", join="pressed")
    assert "join=pressed()" in out["code"][0]
    assert "neither base_plate nor bracket is a press-in part" in next(
        j for j in out["joints"] if j["name"] == "bracket_rigid")["join_error"]
    with pytest.raises(ServiceError, match="join is for rigid joints"):
        service.add_joint("revolute", "bearing/frame/bore", "bracket", join="pressed")


def test_tools_refuse_non_components(service):
    with pytest.raises(ServiceError, match="not a component of the assembly.*add_component"):
        service.add_joint("rigid", "handle", "base_plate")
    with pytest.raises(ServiceError, match="Joints connect components only"):
        service.add_joint("rigid", [1, 2, 3], "base_plate")
    with pytest.raises(ServiceError, match="no frame 'nope'"):
        service.add_joint("rigid", "bearing/frame/nope", "base_plate")


def test_a_change_that_breaks_the_file_is_undone(service, demo_project):
    before = (demo_project / "assembly.py").read_text(encoding="utf-8")
    with pytest.raises(ServiceError, match="undone"):
        service.edit_joint("shaft_spin", limits=[10, 5])  # min > max raises in assembly.py
    assert (demo_project / "assembly.py").read_text(encoding="utf-8") == before
    assert service.assembly["ok"]


def test_fasten_finds_the_joint_its_screw_holds(tmp_path, kernel):
    """The motor bracket has two fastened joints (on the rail, and the stepper on it): a new screw in
    one of the stepper's holes threads into the stepper, so it joins the stepper's joint."""
    from tests.conftest import REPO

    root = tmp_path / "catalog_demo"
    shutil.copytree(REPO / "examples" / "catalog_demo", root, ignore=shutil.ignore_patterns(".gusset", "exports"))
    asm_file = root / "assembly.py"
    text = asm_file.read_text(encoding="utf-8")
    text = text.replace(', "motor_screw_4"))', "))").replace('ASSEMBLY.add("motor_screw_4", "shcs_m3x6")\n', "")
    text = "\n".join(x for x in text.splitlines() if 'ASSEMBLY.fasten("motor_screw_4"' not in x) + "\n"
    asm_file.write_text(text, encoding="utf-8")
    s = ProjectService(root, kernel)
    s.regen()
    assert s.assembly["summary"]["errors"] == 0, s.assembly["findings"]
    steps = s.history_summary()["count"]
    out = s.fasten("shcs_m3x6", "motor_bracket/face/12")
    assert out["holds"] == "stepper_on_motor_bracket"
    after = asm_file.read_text(encoding="utf-8")
    assert 'fastened("motor_screw_1", "motor_screw_2", "motor_screw_3", "shcs_m3x6_1")' in after
    assert s.assembly["summary"]["errors"] == 0, s.assembly["findings"]
    # one step (the solve that found the stepper ran inside it): undo restores the file
    assert s.history_summary()["count"] == steps + 1
    s.undo()
    assert asm_file.read_text(encoding="utf-8") == text


def test_a_position_is_refused_without_the_users_yes(service, demo_project):
    """Every component but the grounded one is placed by a joint: a position is refused, and so is a rigid joint
    that only offsets one origin from another; fix_position holds one only at the position the user allowed."""
    with pytest.raises(ServiceError, match="places only the grounded component.*ask_position"):
        service.add_component("bracket", name="spare", at=[0, 0, 120])
    with pytest.raises(ServiceError, match="places only the grounded component"):
        service.add_component("bracket", name="spare", rotate=[0, 90, 0])
    out = service.add_component("bracket", name="spare")  # without a position: it floats until joined
    assert out["floating"] == ["spare"]
    with pytest.raises(ServiceError, match="a position, not a joint"):
        service.add_joint("rigid", "base_plate", "spare", offset=[0, 0, 120], join="fastened")
    with pytest.raises(ServiceError, match="a position, not a joint"):
        service.add_joint("rigid", "base_plate/body", "spare", offset_rotate=[0, 0, 90], join="pressed")

    grants: dict[str, dict] = {}
    service.position_grants = lambda: grants
    with pytest.raises(ServiceError, match="has not allowed a position for spare"):
        service.fix_position("spare", at=[0, 0, 120])
    grants["spare"] = {"at": [0, 0, 120], "rotate": [0, 0, 0]}
    with pytest.raises(ServiceError, match=r"allowed spare at \(0, 0, 120\).*not at \(0, 0, 80\)"):
        service.fix_position("spare", at=[0, 0, 80])
    out = service.fix_position("spare", at=[0, 0, 120])
    assert out["code"] == ['ASSEMBLY.add("spare", "bracket", at=(0, 0, 120), fixed=True)']
    assert out["floating"] == [] and out["fixed"] == ["spare"] and out["dof"] == 1  # the shaft still spins
    spare = next(i for i in out["instances"] if i["name"] == "spare")
    assert spare["fixed"] and spare["placed_by"] == "fixed" and spare["pose"]["position"] == [0, 0, 120]
    assert any(f["rule"] == "assembly.floating" and f["severity"] == "info" and "spare is fixed at (0, 0, 120)"
               in f["message"] for f in out["findings"])
    anchors = service.assembly["annotations"]["anchors"]
    assert [(a["instance"], a["how"]) for a in anchors] == [("base_plate", "ground"), ("spare", "fixed")]
    with pytest.raises(ServiceError, match="grounded component: it is fixed already"):
        service.fix_position("base_plate", at=[0, 0, 0])
    out = service.fix_position("spare", release=True)
    assert out["code"] == ['ASSEMBLY.add("spare", "bracket")'] and out["floating"] == ["spare"]
    # a real joint, with an offset, is fine
    out = service.add_joint("rigid", "base_plate/face/13@end", "spare/face/11", offset=[0, 0, 5], join="fastened")
    assert out["floating"] == []
    with pytest.raises(ServiceError, match="a position, not a joint"):
        service.edit_joint("spare_rigid", a="base_plate", b="spare")


def test_without_the_app_fix_position_trusts_the_chat(service):
    """The standalone server has no card to ask with: its agent asks in chat, and fix_position takes its word."""
    assert service.position_grants is None
    service.add_component("bracket", name="spare")
    out = service.fix_position("spare", at=[10, 0, 50], rotate=[0, 0, 90])
    assert out["code"] == ['ASSEMBLY.add("spare", "bracket", at=(10, 0, 50), rotate=(0, 0, 90), fixed=True)']

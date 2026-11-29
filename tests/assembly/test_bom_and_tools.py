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
    assert out["components"] == 7 and out["lines"] == 6
    assert rows["screw_m5x12"]["qty"] == 2 and rows["screw_m5x12"]["instances"] == "screw_1 screw_2"
    assert rows["screw_m5x12"]["order_ref"] == "McMaster-Carr M5 x 12 socket head cap screw"
    assert rows["screw_m5x12"]["generator"] == "bd_warehouse.fastener.SocketHeadCapScrew M5-0.8"
    assert rows["bearing_6000"]["order_ref"] == "McMaster-Carr 6000-2RS" and rows["bearing_6000"]["kind"] == "bought"
    assert rows["base_plate"]["process"] == "machined" and rows["base_plate"]["material"] == "6061-T6"
    assert rows["bracket"]["stock"] == "1.6 mm sheet" and rows["shaft"]["stock"] == "Ø12 mm bar"
    assert rows["knob"]["tag"] == "PRINTED"
    assert "handle" not in rows  # not instanced, not in the assembly
    text = (demo_project / "exports" / "bom.csv").read_text(encoding="utf-8")
    parsed = list(csv.DictReader(io.StringIO(text)))
    assert sum(int(r["qty"]) for r in parsed) == 7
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
    out = service.add_joint("rigid", pocket["ref"], "bearing/frame/outer", name="seat")
    assert out["floating"] == [] and out["dof"] == 0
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
    service.add_joint("rigid", "base_plate/face/12@end", "bracket/face/11")
    out = service.fasten("screw_m5x12", "bracket/face/10")
    assert out["changed"] == ["screw_m5x12_1", "fasten_screw_m5x12_1"]
    pose = next(i for i in out["instances"] if i["name"] == "screw_m5x12_1")["pose"]
    assert pose["position"] == [-30, -20, 9.6]
    check = service.check_assembly()
    assert check["dof"] == 2 and check["interference"] == [] and check["motion_interference"] == []
    out = service.remove("shaft")
    assert out["changed"] == ["shaft", "shaft_revolute"]
    text = (demo_project / "assembly.py").read_text(encoding="utf-8")
    assert "shaft" not in text and 'ASSEMBLY.fasten("screw_m5x12_1"' in text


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

"""Mock parts through the kernel: examples/mock_demo builds and solves, a mock has no maker, DFM rules or
quote, new_mock adds one at its attach points as one step, lock_mock replaces it with a bought component
(joints moved to the component's frames, the size compared) and undo restores both."""

import json
import shutil

import pytest

from gusset.service import ProjectService, ServiceError
from tests.conftest import REPO

MOCK_DEMO = REPO / "examples" / "mock_demo"


@pytest.fixture
def mock_project(tmp_path):
    dest = tmp_path / "mock_demo"
    shutil.copytree(MOCK_DEMO, dest, ignore=shutil.ignore_patterns(".gusset", "exports"))
    return dest


@pytest.fixture
def service(mock_project, kernel):
    s = ProjectService(mock_project, kernel)
    s.regen()
    return s


def test_mock_demo_builds_and_solves(service, evidence_dir):
    pump = service.results["pump"]
    assert pump["ok"], pump.get("error")
    assert pump["provenance"] == {"kind": "mock", "tag": "MOCK", "becomes": "bought", "mass": 0.35,
                                  "description": pump["provenance"]["description"]}
    assert sorted(pump["frames"]) == ["mount", "shaft"]
    assert [f["rule"] for f in pump["dfm"]] == ["mock.undecided"] and pump["dfm_summary"]["warnings"] == 1
    asm = service.assembly
    assert asm["ok"] and asm["summary"]["errors"] == 0 and asm["summary"]["warnings"] == 0, asm["findings"]
    inst = next(i for i in asm["instances"] if i["name"] == "pump")
    assert inst["tag"] == "MOCK" and inst["provenance"]["kind"] == "mock"
    # two attach points: the feet on the rail place it, the shaft in the coupler closes a loop that fits
    joints = {j["name"]: j for j in asm["joints"]}
    assert joints["pump_on_rail"]["status"] == "ok"
    assert any(j["status"] == "loop_ok" for j in asm["joints"])
    assert not [f for f in asm["findings"] if f["rule"] in ("assembly.interference", "assembly.motion_interference")
                and f["severity"] == "error"]
    report = service.mocks()
    assert report["count"] == 1
    m = report["mocks"][0]
    assert m["part"] == "pump" and m["attach_points"] == ["mount", "shaft"] and m["mass_kg"] == 0.35
    assert {j["name"] for j in m["joints"]} == {"pump_on_rail", "pump_drive"} and m["checks"] == []
    d = service.dfm("pump")
    assert d["mock"] and d["tag"] == "MOCK" and [r["rule"] for r in d["rules"]] == ["mock.undecided"]
    (evidence_dir / "mock-demo.json").write_text(json.dumps({"mocks": report, "dfm": d}, indent=1), encoding="utf-8")


def test_a_mock_has_no_maker_dfm_or_quote(service):
    for call, what in ((lambda: service.maker_quote("pump"), "quote"),
                       (lambda: service.quote_files("pump", "sendcutsend"), "quote"),
                       (lambda: service.set_maker("pump", "oshcut"), "maker"),
                       (lambda: service.compare_makers(part="pump"), "compare makers"),
                       (lambda: service.live_results("pump"), "quote")):
        with pytest.raises(ServiceError, match="mock part") as err:
            call()
        assert "lock_mock" in str(err.value), what
    # nothing changed: the file is as it was
    assert "PART = mock(" in (service.root / "parts" / "pump.py").read_text(encoding="utf-8")
    # it exports only its STEP
    out = service.export("pump", "all")
    assert out["mock"] and [f["name"] for f in out["files"]] == ["pump.step"]
    with pytest.raises(ServiceError, match="exports only its STEP"):
        service.export("pump", "dxf")
    # BOM: the to-be-decided line
    bom = service.export_bom("md")
    assert bom["not_decided"] == ["pump"]
    row = next(r for r in bom["rows"] if r["name"] == "pump")
    assert row["kind"] == "mock" and row["order_ref"] == "to be decided: bought part" and "0.35 kg" in row["stock"]
    # a bridge weighs it by its stated mass, and never edits it
    from gusset.bridge.context import mass_of

    assert mass_of(service.results["pump"])["grams"] == 350.0


def _without_pump(root):
    (root / "parts" / "pump.py").unlink()
    text = (root / "assembly.py").read_text(encoding="utf-8")
    (root / "assembly.py").write_text("\n".join(x for x in text.splitlines() if "pump" not in x) + "\n",
                                      encoding="utf-8")


def test_new_mock_at_its_attach_points_is_one_step(mock_project, kernel, evidence_dir):
    code = (MOCK_DEMO / "parts" / "pump.py").read_text(encoding="utf-8")
    _without_pump(mock_project)
    s = ProjectService(mock_project, kernel)
    s.regen()
    before = (mock_project / "assembly.py").read_bytes()
    # refused up front: no attach point, a frame it does not have, a made part, no FRAMES
    with pytest.raises(ServiceError, match="at least one attach point"):
        s.new_mock("pump", code, attach=[])
    with pytest.raises(ServiceError, match="'nope' is not in pump's FRAMES"):
        s.new_mock("pump", code, attach=[{"frame": "nope", "to": "rail/frame/side_nx"}])
    with pytest.raises(ServiceError, match="mock part file"):
        s.new_mock("pump", (REPO / "examples/mock_demo/parts/motor_bracket.py").read_text(encoding="utf-8"),
                   attach=[{"frame": "foot", "to": "rail/frame/side_nx"}])
    with pytest.raises(ServiceError, match="attach point"):
        s.new_mock("pump", code.replace("FRAMES =", "OTHER ="), attach=[{"frame": "mount", "to": "rail/frame/side_nx"}])
    assert not (mock_project / "parts" / "pump.py").exists()
    assert (mock_project / "assembly.py").read_bytes() == before and s.history_summary()["count"] == 0

    out = s.new_mock("pump", code, attach=[
        {"frame": "mount", "to": "rail/frame/side_nx", "offset": [-22, 0, 0], "name": "pump_on_rail"},
        {"frame": "shaft", "to": "coupler/frame/bore_b", "type": "revolute", "name": "pump_drive"}])
    assert out["ok"] and out["instance"] == "pump" and out["attach_points"] == ["mount", "shaft"]
    assert out["code"][0] == 'ASSEMBLY.add("pump")' and len(out["code"]) == 3
    assert out["assembly"]["summary"]["errors"] == 0 and out["checks"] == []
    hist = s.history_summary()
    assert hist["count"] == 1 and sorted(hist["steps"][0]["files"]) == ["assembly.py", "parts/pump.py"]
    (evidence_dir / "mock-new.json").write_text(json.dumps(out, indent=1), encoding="utf-8")
    s.undo()
    assert not (mock_project / "parts" / "pump.py").exists()
    assert (mock_project / "assembly.py").read_bytes() == before


def test_new_mock_that_fails_rolls_back(mock_project, kernel):
    _without_pump(mock_project)
    s = ProjectService(mock_project, kernel)
    s.regen()
    broken = (MOCK_DEMO / "parts" / "pump.py").read_text(encoding="utf-8").replace("result = pump", "result = pump / 0")
    with pytest.raises(ServiceError, match="does not build"):
        s.new_mock("pump", broken, attach=[{"frame": "mount", "to": "rail/frame/side_nx"}])
    assert not (mock_project / "parts" / "pump.py").exists() and s.history_summary()["count"] == 0


def test_unattached_mock_is_an_assembly_error(service):
    text = (service.root / "assembly.py").read_text(encoding="utf-8")
    text = "\n".join(x for x in text.splitlines() if not x.startswith("ASSEMBLY.rigid(\"pump_on_rail\"")
                     and not x.startswith("ASSEMBLY.revolute(\"pump_drive\""))
    (service.root / "assembly.py").write_text(text + "\n", encoding="utf-8")
    service.regen([])
    fired = [f for f in service.assembly["findings"] if f["rule"] == "assembly.mock_unattached"]
    assert fired and fired[0]["severity"] == "error" and "mount, shaft" in fired[0]["message"]


def test_lock_mock_to_a_bought_component(service, evidence_dir):
    root = service.root
    before = {p: (root / p).read_bytes() for p in ("assembly.py", "parts/pump.py")}
    service.export("pump", "step")
    service.import_step("exports/pump.step", name="gear_pump", vendor="own", description="Gear pump (vendor STEP)")
    with pytest.raises(ServiceError, match="say which frame of gear_pump takes the mock's attach point"):
        service.lock_mock("pump", "gear_pump")
    with pytest.raises(ServiceError, match="has no frame 'nope'"):
        service.lock_mock("pump", "gear_pump", frame_map={"mount": "nope", "shaft": "bottom"})
    assert {p: (root / p).read_bytes() for p in before} == before  # refusals change nothing
    service.component_frames("gear_pump", frames={
        "feet": {"origin": [0, 0, 0], "z": [0, 0, -1], "x": [1, 0, 0], "kind": "plane"},
        "drive": {"origin": [-31.5, 0, 30], "z": [-1, 0, 0], "kind": "axis"}})
    steps = service.history_summary()["count"]
    out = service.lock_mock("pump", "gear_pump", frame_map={"mount": "feet", "shaft": "drive"})
    assert out["locked"] == "pump" and out["component"] == "gear_pump" and out["instances"] == ["pump"]
    assert out["frame_map"] == {"mount": "feet", "shaft": "drive"}
    assert out["placed_by"] == {"pump": "pump_on_rail"}  # the joint the guided assembly flies it in by
    assert out["size"]["pump"]["difference"] == [0.0, 0.0, 0.0]
    assert out["assembly"]["floating"] == []
    # a real component now: its rigid joint must say how the pump is held (the mock's did not have to)
    assert out["assembly"]["summary"]["errors"] == 1 and "pump_on_rail" in out["assembly"]["problems"][0]
    assert "now that pump is a real component, say how it is held" in out["note"] and "pump_on_rail" in out["note"]
    assert service.history_summary()["count"] == steps + 1
    assert not (root / "parts" / "pump.py").exists()
    text = (root / "assembly.py").read_text(encoding="utf-8")
    assert 'ASSEMBLY.add("pump", "gear_pump")' in text
    assert 'frame("pump", "feet")' in text and 'frame("pump", "drive")' in text and '"mount"' not in text
    inst = next(i for i in service.assembly["instances"] if i["name"] == "pump")
    assert inst["provenance"]["kind"] == "bought" and inst["provenance"]["vendor"] == "own"
    assert service.mocks()["count"] == 0
    (evidence_dir / "mock-lock.json").write_text(json.dumps(out, indent=1), encoding="utf-8")
    service.undo()
    assert {p: (root / p).read_bytes() for p in before} == before
    assert service.results["pump"]["provenance"]["kind"] == "mock"


def test_lock_mock_to_a_made_part_through_edit_part(service):
    """Locking down to a made part is the agent's edit: the same file as made(by=...) through a builder,
    with its FRAMES, so its joints still hold."""
    code = '''from build123d import *
from gusset import Machined, made

PART = made(by="jlccnc", process=Machined(material="6061-T6", stock=(56, 40, 60), min_tool_diameter=6))

m = PART.builder()
m.stock()
top = m.setup("top", "+Z")
top.face(depth=2)

result = m.part()

FRAMES = {
    "mount": Plane(origin=(0, 0, -29), x_dir=(1, 0, 0), z_dir=(0, 0, -1)),
    "shaft": Axis((-31.5, 0, 1), (-1, 0, 0)),
}
'''
    out = service.edit_part("pump", code=code)
    assert out["part"]["ok"], out["part"].get("error")
    assert out["part"]["provenance"]["kind"] == "made" and out["part"]["provenance"]["maker"] == "jlccnc"
    asm = service.assembly
    assert next(i for i in asm["instances"] if i["name"] == "pump")["tag"] == "MACHINED"
    assert not [f for f in asm["findings"] if f["rule"] in ("assembly.frame_lost", "assembly.mock_unattached")]
    # now a made part: the makers' tools take it
    assert service.compare_makers(part="pump")["process"] == "machined"

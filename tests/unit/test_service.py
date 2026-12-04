import pytest

from gusset.service import ProjectService, ServiceError
from tests.fake_claude import BAD_CODE, PLATE_CODE


@pytest.fixture
def service(kernel, demo_project):
    s = ProjectService(demo_project, kernel)
    s.regen()
    return s


def test_list_project(service):
    out = service.list_project()
    assert [p["name"] for p in out["parts"]] == ["base_plate", "bracket", "clevis", "handle", "knob", "shaft"]
    assert all(p["ok"] for p in out["parts"] + out["components"])
    assert out["parts"][0]["provenance"]["tag"] == "MACHINED"


def test_new_part_builds_with_tag(service):
    events = []
    service.listeners.append(events.append)
    out = service.new_part("plate", PLATE_CODE)
    part = out["part"]
    assert part["ok"] and part["provenance"]["tag"] == "MACHINED"
    assert part["metrics"]["bbox"]["size"] == [60.0, 40.0, 5.0]
    assert part["metrics"]["volume"] == pytest.approx(60 * 40 * 5 - 4 * 3.14159265 * 2.75**2 * 5, rel=1e-4)
    assert events and events[-1]["changed"] == ["plate"]
    assert "plate" in [i["name"] for i in events[-1]["items"]]
    with pytest.raises(ServiceError, match="already exists"):
        service.new_part("plate", PLATE_CODE)


def test_new_part_without_provenance_is_refused(service, demo_project):
    with pytest.raises(ServiceError, match="missing provenance header"):
        service.new_part("bad", BAD_CODE)
    assert not (demo_project / "parts" / "bad.py").exists()


def test_edit_part_find_replace_and_history(service, demo_project):
    service.new_part("plate", PLATE_CODE)
    out = service.edit_part("plate", find="stock=(60, 40, 5)", replace="stock=(80, 40, 5)")
    assert out["part"]["metrics"]["bbox"]["size"] == [80.0, 40.0, 5.0]
    hist = service.history_summary()
    assert [st["title"] for st in hist["steps"][:2]] == ["edit part plate", "new part plate"]
    assert hist["steps"][0]["files"] == ["parts/plate.py"]
    # undo restores the earlier bytes; redo the edit again
    service.undo()
    assert "stock=(60, 40, 5)" in (demo_project / "parts" / "plate.py").read_text(encoding="utf-8")
    assert service.results["plate"]["metrics"]["bbox"]["size"] == [60.0, 40.0, 5.0]
    service.redo()
    assert service.results["plate"]["metrics"]["bbox"]["size"] == [80.0, 40.0, 5.0]
    with pytest.raises(ServiceError, match="matched 0 times"):
        service.edit_part("plate", find="nope", replace="x")
    with pytest.raises(ServiceError, match="no part named"):
        service.edit_part("ghost", code=PLATE_CODE)


def test_names_cannot_escape_the_project(service):
    with pytest.raises(ServiceError, match="invalid name"):
        service.new_part("../evil", PLATE_CODE)


def test_delete_part(service, demo_project):
    service.new_part("plate", PLATE_CODE)
    service.delete_part("plate")
    assert "plate" not in service.results
    assert not (demo_project / "parts" / "plate.py").exists()


def test_materials_lookup(service):
    out = service.materials("chromoly", "tube")
    assert [m["name"] for m in out["materials"]] == ["4130 steel"]
    tubes = out["materials"][0]["tube"]
    assert any(t["label"] == '1" OD x 0.065" wall' and t["bends"] for t in tubes)
    assert "sheet" not in out["materials"][0]  # only the asked process's stock
    sheet = service.materials("5052", "sheet_metal")["materials"]
    assert sheet[0]["sheet"][0]["t"] == pytest.approx(0.508)
    with pytest.raises(ServiceError, match="process must be"):
        service.materials("", "welded")


TI_PART = '''from build123d import *
from gusset import made, SheetMetal
PART = made(by="oshcut", process=SheetMetal(material="ti64", thickness=1.0))
sm = PART.builder()
base = sm.base_flange(Rectangle(40, 30, align=(Align.MAX, Align.CENTER)))
sm.edge_flange(base, "+x", length=20)
result = sm.part()
'''


def test_define_material_writes_materials_toml_and_rebuilds(service, demo_project):
    out = service.new_part("ti_bracket", TI_PART)
    rules = {f["rule"] for f in out["part"]["dfm"]["findings"]}
    assert "common.material" in rules  # unknown until the project defines it
    out = service.define_material("Ti 6Al-4V", family="titanium", aliases=["ti64"], processes=["sheet_metal"],
                                  sheet=[{"t": 1.0, "radius": 3.0, "k": 0.45, "flange": 8.0}])
    assert out["path"] == "materials.toml" and (demo_project / "materials.toml").is_file()
    part = next(i for i in out["built"] if i["name"] == "ti_bracket")
    assert part["dfm"]["errors"] == part["dfm"]["warnings"] == 0, part["dfm"]
    assert part["process_info"]["bends"][0]["inside_radius"] == 3.0
    with pytest.raises(ServiceError, match="shape must be"):
        service.define_material("Bad", tube=[{"shape": "hex", "size": [10], "wall": 1}])
    assert "Bad" not in (demo_project / "materials.toml").read_text(encoding="utf-8")

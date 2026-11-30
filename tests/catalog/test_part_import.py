"""``import_part_step``: a STEP the user designed becomes a made part (parts/<name>.py + parts/<name>.step),
built with DFM, dropped into the assembly, one undoable history step."""

from __future__ import annotations

import pytest

from gusset.kernel.client import KernelClient
from gusset.service import ProjectService, ServiceError


@pytest.fixture
def service(plate_project, my_library):
    kernel = KernelClient()
    s = ProjectService(plate_project, kernel)
    s.regen()
    yield s
    kernel.close()


def test_sheet_part_from_step(service, step_files):
    root = service.root
    out = service.import_part_step(str(step_files["sheet_bracket"]), "sheet", maker="oshcut", place={})
    assert out["part"] == "sheet_bracket" and out["process"] == "sheet_metal"
    assert (root / "parts" / "sheet_bracket.step").read_bytes() == step_files["sheet_bracket"].read_bytes()
    code = (root / "parts" / "sheet_bracket.py").read_text(encoding="utf-8")
    assert 'PART = made(by="oshcut", process=SheetMetal(material="5052-H32", thickness=2.03)' in code
    assert 'PART.imported("sheet_bracket.step")' in code
    assert out["notes"] == ["thickness 2.03 mm measured from the file"]
    assert out["provenance"]["imported"] == "sheet_bracket.step"
    assert out["dfm_summary"]["errors"] == 1 and out["dfm"][0]["rule"] == "sheet.hole_to_bend"
    assert 'ASSEMBLY.add("sheet_bracket"' in (root / "assembly.py").read_text(encoding="utf-8")
    assert out["history_step"]["title"] == "import sheet_bracket.step as part sheet_bracket"
    status = {r["rule"]: r["status"] for r in service.dfm("sheet_bracket")["rules"]}
    assert status["sheet.bend_relief"] == "not checked" and status["sheet.hole_to_bend"] == "error"
    assert status["sheet.bend_radius"] == "pass"
    # the maker's view: a bent imported part has no flat DXF (the maker unfolds the STEP)
    exp = service.export("sheet_bracket", "dxf")
    assert exp["files"] == [] and "unfolds" in exp["note"]
    assert [f["name"] for f in service.export("sheet_bracket", "step")["files"]] == ["sheet_bracket.step"]
    # set_maker rewrites the header of an imported part like any other
    service.set_maker("sheet_bracket", "rmfg")
    assert 'made(by="rmfg"' in (root / "parts" / "sheet_bracket.py").read_text(encoding="utf-8")
    service.undo()
    service.undo()
    assert not (root / "parts" / "sheet_bracket.step").exists() and not (root / "parts" / "sheet_bracket.py").exists()
    assert "sheet_bracket" not in (root / "assembly.py").read_text(encoding="utf-8")


def test_turned_and_machined_defaults(service, step_files):
    pin = service.import_part_step(str(step_files["turned_pin"]), "turning", maker="homegrown", material="6061-T6",
                                   name="pin")
    code = (service.root / "parts" / "pin.py").read_text(encoding="utf-8")
    assert "Turned(material=\"6061-T6\", bar_diameter=20)" in code
    assert pin["process_info"]["max_diameter"] == pytest.approx(20)
    block = service.import_part_step(str(step_files["pocket_block"]), "machining", maker="jlccnc",
                                     setups=["+Z"], description="pocket block")
    code = (service.root / "parts" / "pocket_block.py").read_text(encoding="utf-8")
    assert 'PART.imported("pocket_block.step", setups=["+Z"])' in code
    assert any(f["rule"] == "machined.internal_radius" for f in block["dfm"])
    assert service.list_project()["parts"][-1]["name"] in ("pin", "pocket_block")


def test_refusals_leave_the_project_unchanged(service, step_files):
    before = sorted(p.name for p in (service.root / "parts").iterdir())
    with pytest.raises(ServiceError, match="sheet_metal, printed, machined or turned"):
        service.import_part_step(str(step_files["sheet_bracket"]), "tube")
    with pytest.raises(ServiceError, match="not a URL"):
        service.import_part_step("https://example.com/part.step", "sheet")
    with pytest.raises(ServiceError, match="2 solids"):
        service.import_part_step(str(step_files["two_solids"]), "printed")
    with pytest.raises(ServiceError, match="does not make"):
        service.import_part_step(str(step_files["end_cap"]), "printed", maker="oshcut")
    with pytest.raises(ServiceError, match="already has"):
        service.import_part_step(str(step_files["end_cap"]), "printed", name="plate")
    assert sorted(p.name for p in (service.root / "parts").iterdir()) == before

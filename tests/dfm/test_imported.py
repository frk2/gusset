"""Made parts from a STEP file (``PART.imported``): the file's geometry, Gusset's DFM on it.

The fixtures (tests/fixtures/step_fixtures.py) stand in for parts the user designed in another CAD
program; several are designed with Gusset's own builders, so the imported part's checks can be
compared with the designed part's.
"""

from __future__ import annotations

import math
import re

import pytest

from gusset.processes.base import BuilderError
from gusset.provenance import Cast, Machined, Printed, SheetMetal, Tube, Turned, made

SHEET = made(by="oshcut", process=SheetMetal(material="5052-H32", thickness=2.03))


def rules(builder) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for f in builder.dfm():
        out.setdefault(f.rule, []).append(f.severity)
    return out


def test_sheet_bracket_bends_holes_and_dfm_match_the_designed_part(step_files):
    from tests.fixtures.step_fixtures import sheet_bracket

    designed = sheet_bracket()._gusset_builder
    b = SHEET.imported(str(step_files["sheet_bracket"]))
    f = b.features
    assert f["thickness"] == pytest.approx(2.03, abs=1e-3)
    assert not f["odd"]
    [bend] = f["bends"]
    [native] = designed.bends
    assert bend["angle"] == pytest.approx(native.angle, abs=0.01)
    assert bend["inside_radius"] == pytest.approx(native.radius, abs=1e-3)
    assert bend["length"] == pytest.approx(native.width, abs=1e-3)
    assert sorted(round(h["diameter"], 3) for h in f["holes"]) == [5.5, 5.5, 5.5]
    got = rules(b)
    assert got.get("sheet.hole_to_bend") == ["error"]  # the hole 2.5 mm from the bend line
    assert "sheet.hole_to_bend" in rules(designed)
    assert "sheet.uniform_thickness" not in got and "sheet.gauge" not in got and "sheet.bend_radius" not in got
    assert got["sheet.flat_pattern"] == ["info"]  # the maker unfolds an imported bent part
    s = b.summary()
    assert s["imported"]["file"] == "sheet_bracket.step" and "sheet.bend_relief" in s["imported"]["not_checked"]
    assert "flat_size" not in s and s["bends"][0]["angle"] == pytest.approx(90, abs=0.01)


def test_inch_file_is_read_in_mm(step_files):
    b = SHEET.imported(str(step_files["sheet_bracket_inch"]))
    assert b.features["thickness"] == pytest.approx(2.03, abs=1e-3)
    assert [u.lower() for u in b.source["file_units"]] == ["inch"]


def test_declared_thickness_must_match_the_file(step_files):
    part = made(by="oshcut", process=SheetMetal(material="5052-H32", thickness=3.175))
    got = [f for f in part.imported(str(step_files["sheet_bracket"])).dfm() if f.rule == "sheet.uniform_thickness"]
    assert got and got[0].severity == "error" and "2.03 mm sheet" in got[0].message


def test_sharp_inside_corner_is_a_bend_with_radius_zero(step_files):
    part = made(by="oshcut", process=SheetMetal(material="5052-H32", thickness=2.03))
    b = part.imported(str(step_files["sharp_l"]))
    [bend] = b.features["bends"]
    assert bend["inside_radius"] == 0 and bend["angle"] == pytest.approx(90, abs=0.01)
    sharp = [f for f in b.dfm() if f.rule == "sheet.bend_radius"]
    assert sharp and "sharp inside corner" in sharp[0].message and sharp[0].edges


def test_a_boss_is_not_one_sheet(step_files):
    b = SHEET.imported(str(step_files["boss_plate"]))
    odd = [f for f in b.dfm() if f.rule == "sheet.uniform_thickness"]
    assert odd and odd[-1].faces and "not part of one 2 mm sheet" in odd[-1].message


def test_flat_sheet_part_has_a_blank_and_a_dxf(step_files, tmp_path):
    from build123d import Box, Cylinder, Pos

    from tests.fixtures.step_fixtures import _write

    path = _write(Box(80, 50, 2.03) - Pos(30, 0, 0) * Cylinder(0.4, 3), tmp_path / "flat.step")
    b = SHEET.imported(str(path))
    assert b.flat and b.flat_size() == pytest.approx((80, 50))
    assert rules(b).get("sheet.hole_diameter") == ["warning"]  # Ø0.8 is below the recommended 1.016 mm
    files = b.export("all", tmp_path / "out", "flat")
    assert sorted(p.name for p in files) == ["flat-flat.dxf", "flat.step"]


def test_machined_block_checks_run_on_the_file(step_files, tmp_path):
    part = made(by="jlccnc", process=Machined(material="6061-T6", min_tool_diameter=6))
    b = part.imported(str(step_files["pocket_block"]), setups=["+Z"])
    assert [s.name for s in b.setups] == ["top"]
    assert b.summary()["stock"] == pytest.approx([60, 40, 20])
    assert sorted(round(h["diameter"], 3) for h in b.holes()) == [5, 5]
    got = rules(b)
    assert got.get("machined.internal_radius") == ["error"]  # r1 corners, a Ø6 tool
    assert "machined.drill_size" not in got and "machined.reach" not in got
    # from the bottom only, the pocket cannot be reached
    assert "machined.reach" in rules(part.imported(str(step_files["pocket_block"]), setups=["-Z"]))
    files = b.export("setup_sheet", tmp_path, "block")
    assert "top (tool from +Z)" in files[0].read_text(encoding="utf-8")


def test_declared_stock_must_hold_the_part(step_files):
    part = made(by="jlccnc", process=Machined(material="6061-T6", stock=(50, 40, 20)))
    with pytest.raises(BuilderError, match="smaller than the part"):
        part.imported(str(step_files["pocket_block"]))


def test_turned_pin_finds_its_axis_and_profile(step_files):
    part = made(by="homegrown", process=Turned(material="6061-T6", bar_diameter=20))
    b = part.imported(str(step_files["turned_pin"]))
    s = b.summary()
    assert s["length"] == pytest.approx(55, abs=1e-3) and s["max_diameter"] == pytest.approx(20, abs=1e-3)
    assert [d["diameter"] for d in s["diameters"]] == pytest.approx([20, 12])
    assert s["imported"]["axis_in_file"]["direction"] != [0, 0, 1]
    assert rules(b) == {}  # the cross hole is not an enclosed cavity: it is not turned
    small = made(by="homegrown", process=Turned(material="6061-T6", bar_diameter=16))
    assert rules(small.imported(str(step_files["turned_pin"])))["turned.bar_stock"] == ["error"]


def test_printed_part_takes_the_file_and_its_orientation(step_files):
    part = made(by="homegrown", process=Printed(material="PETG"))
    b = part.imported(str(step_files["end_cap"])).orient("-Z")
    assert b.summary()["build_direction"] == [0, 0, -1]
    assert b.summary()["imported"]["file"] == "rail_end_cap.step"


def test_cast_part_takes_the_file_and_every_casting_rule_runs(tmp_path):
    from build123d import Box, Cylinder, export_step

    path = tmp_path / "cast_plate.step"
    export_step(Box(60, 30, 1.8) - Cylinder(1, 2), str(path))  # a 1.8 mm wall and a Ø2 hole
    source = path.read_bytes()
    part = made(by="digitalmetal", process=Cast(material="A356"))
    b = part.imported(str(path))
    assert rules(b) == {"cast.min_wall": ["error"], "cast.hole": ["warning"], "cast.tolerance": ["info"]}
    assert b.summary()["imported"]["file"] == "cast_plate.step" and b.summary()["method"] == "investment"
    with pytest.raises(BuilderError, match="PART.imported"):
        b.solid(None)
    revised = part.imported(str(path), modify=lambda shape: Box(60, 30, 4))
    assert "cast.min_wall" not in rules(revised) and revised.part().volume > b.part().volume
    assert revised.summary()["imported"]["file"] == "cast_plate.step" and path.read_bytes() == source


def test_imported_builder_explains_how_to_edit_geometry(step_files):
    with pytest.raises(BuilderError, match="geometry comes from sheet_bracket.step"):
        SHEET.imported(str(step_files["sheet_bracket"])).hole(5, at=(0, 0))
    part = made(by="homegrown", process=Printed(material="PETG"))
    with pytest.raises(BuilderError, match="PART.imported"):
        part.imported(str(step_files["end_cap"])).solid(None)


def test_imported_geometry_can_be_edited_and_checks_use_the_edit(step_files):
    from build123d import Box, Pos

    path = step_files["sheet_bracket"]
    source = path.read_bytes()
    original = SHEET.imported(str(path))
    # Replace the geometry outright, still using the imported process builder.
    builder = SHEET.imported(str(path), modify=lambda shape: Pos(100, 0, 0) * Box(50, 40, 2.03))
    assert builder.flat and builder.flat_size() == pytest.approx((50, 40))
    assert "sheet.hole_to_bend" not in rules(builder)
    assert builder.part().bounding_box().center().X == pytest.approx(100)
    assert not original.flat and "sheet.hole_to_bend" in rules(original)
    assert path.read_bytes() == source


def test_imported_edit_must_return_a_valid_single_solid(step_files):
    from build123d import Box, Compound, Pos

    path = str(step_files["sheet_bracket"])
    for modify in (lambda shape: None, lambda shape: Compound([Box(1, 1, 1), Pos(20, 0, 0) * Box(1, 1, 1)])):
        with pytest.raises(BuilderError, match="one valid build123d solid"):
            SHEET.imported(path, modify=modify)


def test_one_solid_only_and_not_every_solid_is_tube_stock(step_files):
    with pytest.raises(BuilderError, match="2 solids"):
        SHEET.imported(str(step_files["two_solids"]))
    tube = made(by="oshcut", process=Tube(material="6061-T6", profile="round", size=25.4, wall=1.65))
    with pytest.raises(BuilderError, match="no recognizable stock tube"):
        tube.imported(str(step_files["sheet_bracket"]))


@pytest.mark.parametrize(("key", "profile", "size", "operations"), [
    ("round_tube", "round", 25.4, ["cut"]),
    ("coped_tube", "round", 25.4, ["cope", "cut"]),
    ("square_tube", "square", 25.4, ["cut"]),
    ("rectangular_tube_inch", "rectangular", [38.1, 25.4], ["cut"]),
])
def test_imported_straight_tube_matches_stock_and_source(step_files, tmp_path, key, profile, size, operations):
    from gusset.geometry import metrics
    from gusset.processes.imported import inspect

    path = step_files[key]
    inspected = inspect(path)
    tube = made(by="homegrown", process=Tube(material="4130", profile=profile, size=size, wall=1.651))
    b = tube.imported(str(path))
    spec = b.summary()
    assert (spec["profile"], spec["size"], spec["wall"], spec["operations"]) == (profile, size, 1.651, operations)
    if profile == "round":
        assert spec["inside_diameter"] == pytest.approx(22.098)
    assert spec["cut_length"] == pytest.approx(90.2681 if key == "coped_tube" else 100)
    assert metrics(b.part().wrapped) == inspected["metrics"]
    assert "tube.hole_size" in spec["imported"]["not_checked"]
    assert [p.name for p in b.export("all", tmp_path, key)] == [f"{key}.step"]
    with pytest.raises(BuilderError, match="geometry comes from"):
        b.cope("end", 32)


def test_bent_tube_checks_actual_tooling_without_inventing_a_bend_program(step_files, tmp_path):
    path = str(step_files["bent_tube"])
    spec = Tube(material="4130", size=25.4, wall=1.651)
    builder = made(by="oshcut", process=spec).imported(path)
    assert sorted((b["angle"], b["radius"]) for b in builder.summary()["bends"]) == [(45, 76.2), (90, 76.2)]
    assert "tube.bend_tooling" not in rules(builder)
    assert "tube.length" not in builder.summary()["imported"]["not_checked"]
    assert builder.summary()["centerline_length"] == pytest.approx(300 + 76.2 * math.radians(135), abs=0.0001)
    assert "cut_length" not in builder.summary()
    assert rules(made(by="rmfg", process=spec).imported(path))["tube.bend_tooling"] == ["error", "error"]
    with pytest.raises(BuilderError, match="not 'bends'"):
        builder.export("bends", tmp_path, "bent")
    with pytest.raises(BuilderError, match="match the Tube declaration"):
        made(by="oshcut", process=Tube(material="4130", size=30, wall=2)).imported(path)

    cut = made(by="oshcut", process=spec).imported(str(step_files["coped_bend"])).summary()
    assert len(cut["bends"]) == 2
    assert cut["centerline_length"] == pytest.approx(290.2681 + 76.2 * math.radians(135), abs=0.0001)
    assert "cope" in cut["operations"] and "tube.length" not in cut["imported"]["not_checked"]


@pytest.mark.parametrize(("profile", "cut"), [("round", "hole"), ("round", "slot"), ("round", "miter"),
                                              ("square", "hole")])
def test_imported_straight_tube_with_laser_cuts(tmp_path, profile, cut):
    from gusset.processes.imported import inspect
    from tests.fixtures.step_fixtures import _write, stock_tube

    path = _write(stock_tube(profile, cut=cut), tmp_path / "cut.step")
    tube = inspect(path)["tube"]
    assert (tube["profile"], tube["size"], tube["wall"]) == (profile, 25.4, 1.651)
    assert cut in tube["operations"] and not tube["bends"]


@pytest.mark.parametrize(("defect", "diagnostic"), [
    ("varying", r"varying wall.*outer R15.*inner R12.*inner R10"),
    ("eccentric", r"outer R15, inner R12: axes offset 1 mm"),
    ("tapered", r"cone face doesn't fit.*R10–R15"),
])
def test_non_stock_tube_has_measured_refusal(tmp_path, defect, diagnostic):
    from build123d import Cone, Cylinder, Pos

    from gusset.processes.imported import inspect
    from tests.fixtures.step_fixtures import _write

    stock = Cylinder(15, 100)
    if defect == "varying":
        shape = stock - Cylinder(12, 102) + Cylinder(12.5, 30) - Cylinder(10, 102)
    elif defect == "eccentric":
        shape = stock - Pos(1, 0, 0) * Cylinder(12, 102)
    else:
        bore = (Pos(0, 0, -30) * Cylinder(10, 42) + Pos(0, 0, -5) * Cone(10, 9, 10)
                + Pos(0, 0, 5) * Cone(9, 10, 10) + Pos(0, 0, 30) * Cylinder(10, 42))
        shape = stock - bore
    path = _write(shape, tmp_path / "not_stock.step")
    result = inspect(path)
    assert "tube" not in result
    assert re.search(diagnostic, result["tube_rejection"])


def test_mitered_round_tube_measures_four_transverse_sections(tmp_path, monkeypatch):
    from gusset.processes import tube_step
    from gusset.processes.imported import inspect
    from tests.fixtures.step_fixtures import _write, stock_tube

    section = tube_step._section_radii
    checked = []

    def capture(shape, point, axis):
        radii = section(shape, point, axis)
        checked.append((point, radii))
        return radii

    monkeypatch.setattr(tube_step, "_section_radii", capture)
    path = _write(stock_tube(cut="miter"), tmp_path / "miter.step")
    assert inspect(path)["tube"]["wall"] == 1.651
    assert len({p for p, _ in checked}) == 4
    assert all(r == pytest.approx([11.049, 12.7]) for _, r in checked)


def test_every_gusset_made_kind_has_a_step_builder():
    from gusset.processes.imported import IMPORT_BUILDERS
    from gusset.provenance import PROCESSES

    assert {kind: builder.process_cls for kind, builder in IMPORT_BUILDERS.items()} == PROCESSES


def test_inspect_measures_sheet_and_turned(step_files):
    from gusset.processes.imported import inspect

    sheet = inspect(step_files["sheet_bracket"])
    assert sheet["sheet"]["thickness"] == pytest.approx(2.03, abs=1e-3) and sheet["sheet"]["bends"] == 1
    pin = inspect(step_files["turned_pin"])
    assert pin["turned"] == pytest.approx({"max_diameter": 20, "length": 55}, abs=1e-3)

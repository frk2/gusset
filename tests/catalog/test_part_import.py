"""``import_part_step``: a STEP the user designed becomes a made part (parts/<name>.py + parts/<name>.step),
built with DFM, dropped into the assembly, one undoable history step."""

from __future__ import annotations

import math

import pytest

from gusset.kernel.client import KernelClient
from gusset.service import ProjectService, ServiceError
from gusset.tasks import TaskManager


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


def test_cast_part_from_step(service, tmp_path):
    from build123d import Box, Pos, export_step

    path = tmp_path / "cast_foot.step"
    export_step(Box(50, 30, 6) + Pos(0, 0, 8) * Box(50, 4, 10), str(path))  # a rib on a foot: sharp corners
    out = service.import_part_step(str(path), "investment casting", maker="digitalmetal")
    assert out["process"] == "cast" and out["part"] == "cast_foot"
    code = (service.root / "parts" / "cast_foot.py").read_text(encoding="utf-8")
    assert 'PART = made(by="digitalmetal", process=Cast(material="A356"),' in code
    assert 'PART.imported("cast_foot.step")' in code
    assert {f["rule"] for f in out["dfm"]} >= {"cast.fillet"}
    service.undo()
    assert not (service.root / "parts" / "cast_foot.py").exists()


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


def propose_import(service, source, name="notch"):
    tasks = TaskManager(service)
    sb = tasks.ensure_open()
    tasks.begin_turn("T-1", "import")
    sb.import_part_step(str(source), "machined", maker="jlccnc", material="6061-T6", name=name)
    tasks.propose(title="Import as machined", changes=[{"part": name, "what": "Import the source", "why": "Mill it"}])
    return tasks, sb, tasks.end_turn("T-1")["revisions"][-1]


def repairs(sb, name="notch"):
    from gusset import import_review

    return import_review.repair_options(sb, name)["repairs"]


def offer_repair(tasks, sb, name="notch"):
    """The task agent's part card: Gusset's verified repair (built, previewed) and the part as drawn; the user's
    pick of the repair stages it."""
    r = repairs(sb, name)[0]
    tasks.begin_turn("T-1", "repair")
    card = tasks.part_card("T-1", name, "sharp internal corners", [
        {"label": r["label"], "what": r["what"], "why": r["why"], "code": r["code"]},
        {"label": "Keep as drawn", "why": "the STEP as it is"}])
    tasks.use_part_option("T-1", name, 0)
    return r, card


@pytest.mark.parametrize("batch", [False, True])
def test_option_diff_uses_the_import_even_after_the_recommendation_is_staged(service, step_files, batch):
    from gusset.geometry import metrics, read_brep

    tasks = TaskManager(service)
    sb = tasks.ensure_open()
    source = str(step_files["sharp_notch"])
    plan = {"name": "notch", "process": "machined", "maker": "jlccnc", "material": "6061-T6"}
    if batch:
        sb.import_step_parts(source, [dict(plan, solid=1)])
        # Another task can add the same name to the live project while this task remains open.
        service.new_part("notch", (service.root / "parts/plate.py").read_text())
    else:
        sb.import_part_step(source, **plan)
    original = sb.results["notch"]["metrics"]["volume"]
    as_drawn = sb.read_part("notch")["source"]
    repair = repairs(sb)[0]
    sb.edit_part("notch", code=repair["code"])
    # A restored task may have no drawn snapshot. Opening the card for the first time must not record
    # the already-staged recommendation as the original.
    card = tasks.part_card("T-1", "notch", options=[
        {"label": "Round the corners", "why": "Use an end mill"},
        {"label": "Keep as drawn", "why": "Preserve the CAD", "code": as_drawn},
    ])
    assert [o["staged"] for o in card["options"]] == [True, False]
    recommended = tasks.option_spec("T-1", "notch", 0)
    alternative = tasks.option_spec("T-1", "notch", 1)
    assert alternative["before"] == recommended["before"]
    assert metrics(read_brep(alternative["before"]))["volume"] == pytest.approx(original)
    assert recommended["added"] and not recommended["removed"]
    assert not alternative["added"] and not alternative["removed"] and not alternative["groups"]
    assert metrics(read_brep(alternative["after"]))["volume"] == pytest.approx(original)


def test_import_sharp_corner_repair_is_an_option_and_reproducible(service, step_files):
    source = step_files["sharp_notch"]
    tasks, sb, rev = propose_import(service, source)
    original = sb.results["notch"]["metrics"]
    assert rev["errors"][0]["rule"] == "machined.internal_radius"
    assert "round_corners" not in (sb.root / "parts/notch.py").read_text()
    assert (sb.root / "parts/notch.step").read_bytes() == source.read_bytes()
    r, card = offer_repair(tasks, sb)
    assert r["added_volume"] == pytest.approx(2 * 12 * 1.5**2 * (1 - math.pi / 4), abs=1e-5)
    assert not r["remaining_errors"] and r["why"] and "round_corners" in r["code"]
    repair, keep = card["options"]
    assert repair["builds"] and repair["dfm"]["errors"] == 0 and keep["dfm"]["errors"] > 0 and keep["staged"]
    staged = [o["staged"] for o in tasks.get("T-1")["cards"]["parts"]["notch"]["options"]]
    assert staged == [True, False]
    assert not any(f["severity"] == "error" for f in sb.results["notch"]["dfm"])
    task = tasks.end_turn("T-1")
    assert task["status"] == "proposed" and len(task["revisions"]) == 2
    updated = sb.results["notch"]["metrics"]
    assert updated["bbox"]["size"] == original["bbox"]["size"] == [60, 40, 12]
    assert updated["volume"] == pytest.approx(original["volume"] + r["added_volume"])
    assert (sb.root / "parts/notch.step").read_bytes() == source.read_bytes()
    tasks.apply("T-1")
    assert (service.root / "parts/notch.step").read_bytes() == source.read_bytes()
    service.undo()
    assert not (service.root / "parts/notch.step").exists()
    service.redo()
    assert service.results["notch"]["metrics"] == updated


def test_mixed_dfm_options_diff_only_the_repair_against_the_geometry_each_uses(service, step_files):
    from gusset.geometry import metrics, read_brep
    from tests.fixtures.step_fixtures import with_notch_rebuild

    source = step_files["sharp_notch"]
    tasks, sb, _ = propose_import(service, source)
    original = sb.results["notch"]["metrics"]["volume"]
    repair = repairs(sb)[0]
    code = with_notch_rebuild(repair["code"], "notch")
    sb.edit_part("notch", code=code)
    assert sb.results["notch"]["provenance"]["geometry"] == "rebuild"

    staged = tasks.staged_diff("notch", "T-1")
    assert staged["from"] == "reconstructed import"
    assert staged["added_mm3"] == pytest.approx(repair["added_volume"], abs=1e-4)
    assert staged["removed_mm3"] == 0
    card = tasks.part_card("T-1", "notch", options=[
        {"label": "Repair the rebuild", "why": "Round the corners"},
        {"label": "Repair the STEP", "why": "Keep the file geometry", "code": repair["code"]},
        {"label": "Repair with STEP selected", "why": "Disable the rebuild",
         "code": with_notch_rebuild(repair["code"], "notch", use_step=True)},
        {"label": "Repair with bad rebuild", "why": "Fall back to STEP",
         "code": with_notch_rebuild(repair["code"], "notch", trim=1.0)},
    ])
    assert [o["staged"] for o in card["options"]] == [True, False, False, False]
    assert all(o["builds"] and o["dfm"]["errors"] == 0 for o in card["options"])
    for i in range(4):
        spec = tasks.option_spec("T-1", "notch", i)
        before = metrics(read_brep(spec["before"]))["volume"]
        assert before == pytest.approx(original - (0.01 * 40 * 12 if i == 0 else 0), abs=1e-5)
        assert metrics(read_brep(spec["added"]))["volume"] == pytest.approx(repair["added_volume"], abs=1e-4)
        assert not spec["removed"]
    assert (sb.root / "parts/notch.step").read_bytes() == source.read_bytes()
    assert sb.read_part("notch")["source"] == code


def test_import_does_not_offer_repair_for_small_bore_or_existing_radius(service, step_files):
    _, sb, rev = propose_import(service, step_files["pocket_block"])
    assert any(f["rule"] == "machined.internal_radius" and f["measured"] > 0 for f in sb.results["notch"]["dfm"])
    assert not repairs(sb)


def test_import_repairs_reach_with_one_verified_side_setup(service, step_files):
    tasks, sb, rev = propose_import(service, step_files["sharp_side_pocket"])
    assert {e["rule"] for e in rev["errors"]} == {"machined.internal_radius", "machined.reach"}
    r, card = offer_repair(tasks, sb)
    assert "setups=['+Z', '-Z', '+X']" in r["code"].replace('"', "'")
    assert "re-fixturing" in r["why"] and not r["remaining_errors"]
    assert card["options"][0]["dfm"]["errors"] == 0
    assert not any(f["severity"] == "error" for f in sb.results["notch"]["dfm"])
    assert (sb.root / "parts/notch.step").read_bytes() == step_files["sharp_side_pocket"].read_bytes()


def test_import_does_not_offer_a_large_local_repair(service, tmp_path):
    from build123d import Box, Pos

    from tests.fixtures.step_fixtures import _write

    # The fillet can fit, but the same R1.5 adds a much larger fraction to this small part.
    source = _write(Box(6, 6, 12) - Pos(2, 0, 0) * Box(4, 3.2, 12), tmp_path / "small_notch.step")
    _, sb, rev = propose_import(service, source)
    assert any(f["rule"] == "machined.internal_radius" and f["measured"] == 0 for f in sb.results["notch"]["dfm"])
    assert not repairs(sb)


def test_refusals_leave_the_project_unchanged(service, step_files):
    before = sorted(p.name for p in (service.root / "parts").iterdir())
    with pytest.raises(ServiceError, match="no recognizable stock tube"):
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


def test_part_import_requires_a_gusset_process_and_compatible_material(service, step_files):
    path = str(step_files["round_tube"])
    before = service.history.steps()
    with pytest.raises(ServiceError, match="process must be one of"):
        service.import_part_step(path, "unknown_process")
    for material in ("PETG", "not_a_material"):
        with pytest.raises(ServiceError, match="not a known material for tube"):
            service.import_part_step(path, "tube", maker="homegrown", material=material, place={})
        assert not (service.root / "parts" / "round_tube.step").exists()
    assert service.history.steps() == before

    (service.root / "materials.toml").write_text(
        '[material."Shop tubing"]\nfamily = "steel"\nprocesses = ["tube"]\n', encoding="utf-8")
    out = service.import_part_step(path, "tube", maker="homegrown", material="Shop tubing")
    assert out["provenance"]["material"] == "Shop tubing"


def test_tube_import_keeps_geometry_and_undoes_atomically(service, step_files):
    path = step_files["coped_tube"]
    before = service.history.steps()
    discovered, = service.inspect_step_parts(str(path))["parts"]
    assert discovered["tube"]["operations"] == ["cope", "cut"]
    out = service.import_step_parts(str(path), [{"solid": 1, "name": "coped_tube", "process": "tube",
                                                "material": "4130", "maker": "oshcut"}])
    part, = out["parts"]
    assert part["process"] == "tube" and part["maker"] == "oshcut" and part["dfm_summary"]["errors"] == 0
    assert part["provenance"]["material"] == "4130" and part["provenance"]["profile"] == "round"
    assert part["process_info"]["wall"] == pytest.approx(1.651)
    assert (service.root / "parts" / path.name).read_bytes() == path.read_bytes()
    assert len(service.history.steps()) == len(before) + 1
    assert "coped_tube" in service._names()
    service.undo()
    assert "coped_tube" not in service._names()
    assert not (service.root / "parts" / path.name).exists()


@pytest.mark.parametrize("override", [{"profile": "square"}, {"size": 25}, {"wall": 1.65 - 0.01}])
def test_single_tube_override_is_verified_before_writing(service, step_files, override):
    path = str(step_files["round_tube"])
    before = service.history.steps()
    with pytest.raises(ServiceError, match=r"round tube with outside size 25.4 mm and wall 1.651 mm"):
        service.import_part_step(path, "tube", **override)
    assert service.history.steps() == before
    assert not (service.root / "parts" / "round_tube.step").exists()


def test_single_tube_override_accepts_rectangular_size_in_either_order(service, step_files):
    path = str(step_files["rectangular_tube_inch"])
    result = service.import_part_step(path, "tube", maker="homegrown", profile="rectangular",
                                      size=[25.4, 38.1], wall=1.65)
    assert result["provenance"]["size"] == [25.4, 38.1]
    assert result["provenance"]["wall"] == 1.65
    assert result["process_info"]["wall"] == 1.651


def test_cut_bent_tubes_stage_as_one_import(service, step_files):
    import math

    from OCP.TopLoc import TopLoc_Location

    from gusset.assembly import pose
    from gusset.geometry import metrics, read_brep

    path = str(step_files["swingarm_legs"])
    scanned = service.inspect_step_parts(path)["parts"]
    specs = [dict(solid=i, name=f"leg_{i}", process="tube", maker="oshcut", material="1020 steel",
                  profile="round", size=31.75, wall=3.048) for i in (1, 2)]
    for solid in scanned:
        assert solid["surfaces"]["Torus"] >= 4  # reproduce the original split-face failure
        tube = solid["tube"]
        assert tube["profile"] == "round"
        assert (tube["size"], tube["wall"], tube["inside_diameter"]) == (31.75, 3.048, 25.654)
        [bend] = tube["bends"]
        assert bend["radius"] == 95.25 and bend["angle"] == 18.6
        assert tube["centerline_length"] == pytest.approx(457 + 95.25 * math.radians(18.6), abs=0.001)
        assert {"bend", "hole", "slot", "miter"} <= set(tube["operations"])

    sb = TaskManager(service).ensure_open()
    before = sb.history.steps()
    with pytest.raises(ServiceError, match=r"outside size 31.75 mm and wall 3.048 mm"):
        sb.import_step_parts(path, [specs[0], dict(specs[1], wall=2)])
    assert not list((sb.root / "parts").glob("leg_*")) and sb.history.steps() == before
    out = sb.import_step_parts(path, specs)
    assert len(out["parts"]) == 2 and len(sb.history.steps()) == len(before) + 1
    assert not list((service.root / "parts").glob("leg_*"))
    items = {i["source"]: i for i in sb.assembly["instances"]}
    for original, part in zip(scanned, out["parts"], strict=True):
        name = part["part"]
        status = {r["rule"]: r["status"] for r in sb.dfm(name)["rules"]}
        assert status["tube.stock"] == status["tube.bend_tooling"] == "pass"
        transformed = read_brep(sb.results[name]["brep"]).Moved(TopLoc_Location(
            pose.from_list(items[name]["placement"])))
        actual = metrics(transformed)
        assert actual["volume"] == pytest.approx(original["metrics"]["volume"], rel=1e-6)
        assert actual["faces"] == original["metrics"]["faces"]
        for side in ("min", "max"):
            expected = [v + d for v, d in zip(original["metrics"]["bbox"][side], out["offset"], strict=True)]
            assert actual["bbox"][side] == pytest.approx(expected, abs=0.001)


def test_turned_import_does_not_invent_a_bar_size(service, tmp_path):
    from build123d import Cylinder

    from gusset.processes.data import bar_sizes
    from tests.fixtures.step_fixtures import _write

    radius = max(bar_sizes())
    path = _write(Cylinder(radius, 40), tmp_path / "oversize.step")
    with pytest.raises(ServiceError, match=f"measures Ø{2 * radius:g} mm.*give a confirmed bar diameter"):
        service.import_part_step(str(path), "turned", maker="homegrown", material="6061-T6")
    assert not (service.root / "parts" / "oversize.step").exists()


def _made_parts():
    return [
        {"solid": 1, "name": "cut_plate", "process": "sheet_metal", "maker": "oshcut", "material": "5052-H32"},
        {"solid": 2, "name": "pivot_pin", "process": "turned", "maker": "homegrown", "material": "6061-T6"},
    ]


def test_step_parts_inspect_import_preserve_pose_and_undo(service, step_files):
    from OCP.TopLoc import TopLoc_Location

    from gusset.assembly import pose
    from gusset.geometry import metrics, read_brep

    path = str(step_files["made_assembly"])
    before = service.history.steps()
    found = service.inspect_step_parts(path)
    assert service.history.steps() == before
    cut, pin = found["parts"]
    assert cut["solid"] == 1 and cut["sheet"]["uniform"]
    assert cut["sheet"]["thickness"] == pytest.approx(2.03)
    assert pin["solid"] == 2 and pin["turned"]["coaxial_area_fraction"] > 0.9

    out = service.import_step_parts(path, _made_parts())
    assert [p["process"] for p in out["parts"]] == ["sheet_metal", "turned"]
    assert [p["provenance"]["material"] for p in out["parts"]] == ["5052-H32", "6061-T6"]
    assert len(service.history.steps()) == len(before) + 1
    assert all(service.kernel.inspect_part_step(service.root / p["files"][1]) for p in out["parts"])
    # Compare geometry in the assembled placements to the STEP solids, allowing one shared offset.
    items = {i["source"]: i for i in service.assembly["instances"]}
    for r, spec in zip((cut, pin), _made_parts(), strict=True):
        name = spec["name"]
        built = read_brep(service.results[name]["brep"])
        transformed = built.Moved(TopLoc_Location(pose.from_list(items[name]["placement"])))
        actual = metrics(transformed)
        assert actual["volume"] == pytest.approx(r["metrics"]["volume"], rel=1e-6)
        for side in ("min", "max"):
            expected = [v + d for v, d in zip(r["metrics"]["bbox"][side], out["offset"], strict=True)]
            assert actual["bbox"][side] == pytest.approx(expected, abs=0.001)
    service.undo()
    assert "cut_plate" not in service.results and "pivot_pin" not in service.results
    assert not (service.root / "parts" / "cut_plate.step").exists()


def test_step_parts_import_is_all_or_nothing(service, step_files):
    path = str(step_files["made_assembly"])
    before = service.history.steps()
    assembly = (service.root / "assembly.py").read_bytes()
    specs = _made_parts()
    with pytest.raises(ServiceError, match="missing 2"):
        service.import_step_parts(path, specs[:1])
    with pytest.raises(ServiceError, match="repeated solid"):
        service.import_step_parts(path, specs[:1] * 2)
    with pytest.raises(ServiceError, match="chosen or suggested material"):
        service.import_step_parts(path, [specs[0], dict(specs[1], material="")])
    with pytest.raises(ServiceError, match="already has"):
        service.import_step_parts(path, [specs[0], dict(specs[1], name="plate")])
    assert "cut_plate" not in service.results
    assert not (service.root / "parts" / "cut_plate.py").exists()
    assert (service.root / "assembly.py").read_bytes() == assembly
    assert service.history.steps() == before


def test_try_part_builds_code_without_staging_it(service, step_files):
    """try_part: the agent tries code in a scratch copy (the build error, DFM and size), never through the task."""
    service.import_part_step(str(step_files["pocket_block"]), "machining", maker="jlccnc", material="6061-T6",
                             place={})
    path = service.root / "parts" / "pocket_block.py"
    code = path.read_text(encoding="utf-8")
    steps = service.history_summary()["count"]
    probe = service.try_part("pocket_block", code.replace("result =", 'raise RuntimeError("probe")\nresult ='))
    assert probe["ok"] is False and "probe" in probe["error"] and probe["staged"] is False
    same = service.try_part("pocket_block", code)
    assert same["ok"] and set(same["dfm"]) == {"errors", "warnings"} and len(same["bbox"]) == 3
    assert path.read_text(encoding="utf-8") == code and service.history_summary()["count"] == steps
    assert service.results["pocket_block"]["ok"]  # the part as staged still builds from its own file
    assert not (service.root / ".gusset" / "try" / "pocket_block").exists()

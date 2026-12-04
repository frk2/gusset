"""A STEP import's rebuild from first principles (processes/rebuild.py): the comparison with the STEP, when the
rebuild is used and when the STEP is kept, the part-file switch and component.toml's [geometry]."""

from __future__ import annotations

import pytest
from build123d import Box, Cylinder, Pos, Solid

from gusset.part_import import imported_step_name, set_geometry_source
from gusset.processes import data, rebuild
from gusset.provenance import ProvenanceError, parse_bought


def nurbs(shape):
    """The same solid with every face converted to a B-spline (what a STEP from another CAD program can hold)."""
    from OCP.BRepBuilderAPI import BRepBuilderAPI_NurbsConvert

    return Solid(BRepBuilderAPI_NurbsConvert(shape.wrapped, True).Shape())


def block(dr: float = 0.0):
    return Box(40, 30, 10) + Pos(0, 0, 10) * Cylinder(6 + dr, 10)


def test_limits_are_data():
    lim = data.load("rebuild")["compare"]
    assert lim["max_deviation"] == 0.02 and lim["volume_rel"] == 0.001
    assert rebuild.limits() == lim


def test_a_matching_rebuild_passes_and_keeps_fewer_splines():
    step = nurbs(block())
    out = rebuild.compare(block().solids()[0].wrapped, step.wrapped)
    assert out["passed"] and out["max_deviation"] < 1e-3 and out["volume_rel"] < 1e-6
    assert out["spline_faces_step"] == out["faces_step"] and out["spline_faces_rebuild"] == 0
    assert out["face_kinds_rebuild"] == {"Cylinder": 1, "Plane": 7}


def test_a_rebuild_off_by_more_than_the_limit_fails_and_says_where():
    out = rebuild.compare(block(dr=0.05).solids()[0].wrapped, nurbs(block()).wrapped)
    assert not out["passed"] and out["max_deviation"] == pytest.approx(0.05, abs=2e-3)
    assert "the limit is 0.02 mm" in out["reason"] and out["worst_at"][2] >= 4.99


def test_the_volume_check_catches_a_missing_hole():
    # a 0.3 mm hole: every point of the rebuild is on the STEP, but the STEP's bore is not on the rebuild
    step = block() - Cylinder(0.15, 5)
    out = rebuild.compare(block().solids()[0].wrapped, step.solids()[0].wrapped)
    assert not out["passed"]


def test_comparisons_are_cached(tmp_path):
    a, b = block().solids()[0].wrapped, nurbs(block()).wrapped
    first = rebuild.compare(a, b, cache_dir=tmp_path)
    assert len(list((tmp_path / "rebuild").glob("*.json"))) == 1
    assert rebuild.compare(a, b, cache_dir=tmp_path) == first


def test_choose_uses_the_rebuild_only_when_it_matches():
    step = nurbs(block())
    shape, rec = rebuild.choose(step, lambda: block(), "rebuild")
    assert rec["source"] == "rebuild" and rebuild.spline_faces(rebuild.face_kinds(shape.wrapped)) == 0
    shape, rec = rebuild.choose(step, lambda: block(dr=1.0), "rebuild")
    assert rec["source"] == "step" and shape is step and "from the other solid" in rec["reason"]
    shape, rec = rebuild.choose(step, lambda: block(), "step")
    assert rec == {"source": "step", "rebuild": "kept", "chosen": True,
                   "reason": 'switched back to the STEP (use="step")'} and shape is step
    _shape, rec = rebuild.choose(step, None, "rebuild")
    assert rec == {"source": "step", "rebuild": None}


def test_a_failing_or_wrong_rebuild_falls_back_to_the_step():
    step = nurbs(block())

    def broken():
        raise ValueError("no such face")

    shape, rec = rebuild.choose(step, broken, "rebuild")
    assert shape is step and rec["rebuild"] == "failed" and "ValueError: no such face" in rec["reason"]
    _shape, rec = rebuild.choose(step, lambda: Box(1, 1, 1) + Pos(5, 0, 0) * Box(1, 1, 1), "rebuild")
    assert rec["rebuild"] == "failed" and "one valid build123d solid" in rec["reason"]
    with pytest.raises(Exception, match='"rebuild" or "step"'):
        rebuild.choose(step, None, "mesh")


SOURCE = '''from gusset import Cast, made

PART = made(by="digitalmetal", process=Cast(material="17-4PH"))


def rebuild():
    return None


part = PART.imported("foot.step", rebuild=rebuild)
result = part.part()
'''


def test_the_part_file_switches_between_rebuild_and_step():
    assert imported_step_name(SOURCE) == "foot.step"
    step = set_geometry_source(SOURCE, "step")
    assert 'PART.imported("foot.step", rebuild=rebuild, use="step")' in step
    assert set_geometry_source(step, "step") == step
    assert set_geometry_source(step, "rebuild") == SOURCE
    assert set_geometry_source(SOURCE, "rebuild") == SOURCE
    multi = SOURCE.replace('PART.imported("foot.step", rebuild=rebuild)',
                           'PART.imported(\n    "foot.step",\n    rebuild=rebuild,\n)')
    assert 'rebuild=rebuild, use="step",\n)' in set_geometry_source(multi, "step")
    assert set_geometry_source(set_geometry_source(multi, "step"), "rebuild") == multi
    with pytest.raises(ValueError, match="has no rebuild"):
        set_geometry_source(SOURCE.replace(", rebuild=rebuild", ""), "rebuild")
    with pytest.raises(ValueError, match="not imported"):
        set_geometry_source("PART = 1\nresult = 2\n", "step")


def bought(extra: dict | None = None, library: bool = False) -> dict:
    doc = {"source": {"kind": "bought", "vendor": "own", "description": "a bracket", "cad_origin": "user_step"}}
    if library:
        doc["source"].update(vendor="library", cad_origin="parametric")
        doc["library"] = {"generator": "bd_warehouse.fastener.SocketHeadCapScrew", "size": "M3-0.5"}
    return {**doc, **(extra or {})}


def test_component_toml_geometry_table():
    assert parse_bought(bought()).geometry_use == "rebuild"
    src = parse_bought(bought({"geometry": {"use": "step"}}))
    assert src.geometry_use == "step" and src.to_dict()["geometry_use"] == "step"
    assert "geometry_use" not in parse_bought(bought()).to_dict()
    with pytest.raises(ProvenanceError, match='"rebuild" or "step"'):
        parse_bought(bought({"geometry": {"use": "mesh"}}))
    with pytest.raises(ProvenanceError, match="only for a component from a STEP"):
        parse_bought(bought({"geometry": {"use": "step"}}, library=True))

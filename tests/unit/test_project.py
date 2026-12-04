import pytest

from gusset.project import ProjectError, check_name, check_part_source, load_project
from gusset.provenance import ProvenanceError
from gusset.validate import validate_project
from tests.conftest import BAD_PROJECT, EXAMPLE

GOOD = '''"""doc"""
from build123d import *
from gusset import made, Machined
SIZE = 10
PART = made(by="jlccnc", process=Machined(material="6061-T6"))
result = Box(SIZE, SIZE, SIZE)
'''


def test_example_project_lists_parts_and_components():
    p = load_project(EXAMPLE)
    assert p.name == "Demo bracket" and p.units == "mm"
    assert [x.name for x in p.parts] == ["base_plate", "bracket", "clevis", "handle", "knob", "shaft"]
    assert [c.name for c in p.components] == ["bearing_6000", "screw_m5x12", "set_screw_m3x4"]
    assert all(c.error is None for c in p.components)


def test_good_header_passes():
    check_part_source(GOOD)


@pytest.mark.parametrize(
    "source, match",
    [
        ("from build123d import *\nresult = Box(1,1,1)\n", "missing provenance header"),
        ("from build123d import *\nb = Box(1,1,1)\nPART = made(by='oshcut', process=X())\nresult = b\n", "before any geometry"),
        ("PART = made(by='oshcut', process=X())\nx = 1\n", "result"),
        ("PART = made(process=X()\n", "syntax error"),
    ],
)
def test_bad_headers(source, match):
    with pytest.raises(ProvenanceError, match=match):
        check_part_source(source)


@pytest.mark.parametrize("name", ["Plate", "1plate", "../etc", "a-b", "", "x" * 70])
def test_invalid_names(name):
    with pytest.raises(ProjectError):
        check_name(name)


def test_missing_project_file(tmp_path):
    with pytest.raises(ProjectError):
        load_project(tmp_path)


def test_validate_example_is_clean():
    report = validate_project(EXAMPLE)
    assert report["ok"], report


def test_validate_bad_fixture_reports_every_problem():
    report = validate_project(BAD_PROJECT)
    assert not report["ok"]
    errors = {e["name"]: e.get("error", "") for e in report["items"] if not e["ok"]}
    assert set(errors) == {
        "no_header", "header_after_geometry", "no_result",
        "no_toml", "mcmaster_no_pn", "library_no_table", "bad_origin",
    }
    assert "missing component.toml" in errors["no_toml"]
    # bad_process_params passes the static check; the kernel build catches it (see test_kernel)

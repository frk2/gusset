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


def test_a_staged_copy_shares_its_projects_content_caches(tmp_path):
    """A task's sandbox, a scratch copy or a bridge overlay inside a project keeps the caches named by content
    (STEP reads, metrics, interference pairs) in the project's folder; its own BREPs stay in its own."""
    from gusset.project import shared_cache_dir

    root = tmp_path / "bike"
    sandbox = root / ".gusset" / "staging" / "tasks" / "T-3"
    scratch = sandbox / ".gusset" / "staging" / "scratchpad" / "T-3" / "p1"
    for folder in (root, sandbox, scratch):
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "gusset.toml").write_text('[project]\nname = "bike"\n', encoding="utf-8")
    cache = root.resolve() / ".gusset" / "cache"
    assert shared_cache_dir(root) == root / ".gusset" / "cache"
    assert load_project(root).shared_cache_dir == cache
    assert load_project(sandbox).shared_cache_dir == cache
    assert load_project(sandbox).cache_dir == sandbox.resolve() / ".gusset" / "cache"
    assert load_project(scratch).shared_cache_dir == cache
    overlay = root / ".gusset" / "staging" / "bridge-1" / "A"
    overlay.mkdir(parents=True)
    staged = load_project(root, overlay)
    assert staged.shared_cache_dir == cache and staged.cache_dir == overlay.resolve() / "cache"

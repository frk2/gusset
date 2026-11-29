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
    assert [p["name"] for p in out["parts"]] == ["base_plate", "bracket", "knob", "shaft"]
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
    out = service.edit_part("plate", find="L, W, T, INSET = 60, 40, 5, 6", replace="L, W, T, INSET = 80, 40, 5, 6")
    assert out["part"]["metrics"]["bbox"]["size"] == [80.0, 40.0, 5.0]
    assert list((demo_project / ".gusset" / "history").glob("plate.*.py"))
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

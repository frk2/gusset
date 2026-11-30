"""Part versions (gusset.versions): a version per change of a part's shape, linked to its history step, kept
when undone, and diffed between any two."""

import pytest

from gusset.service import ProjectService, ServiceError
from gusset.tasks import TaskManager


@pytest.fixture
def service(kernel, demo_project):
    s = ProjectService(demo_project, kernel)
    s.regen()
    return s


def test_versions_follow_edits_undo_and_redo(service, demo_project):
    store = service.versions
    first = store.timeline("bracket")
    assert [(v["v"], v["label"], v["state"]) for v in first] == [(1, "as opened", "current")]
    assert (demo_project / ".gusset" / "versions" / "bracket" / "v1.brep").is_file()
    service.regen()  # the same source and shape again: no new version
    assert len(store.timeline("bracket")) == 1

    service.edit_part("bracket", find="sm.hole(8.5, at=(0, 18)", replace="sm.hole(10.5, at=(0, 18)")
    tl = store.timeline("bracket")
    assert [(v["v"], v["label"], v["state"]) for v in tl] == [(1, "as opened", "applied"), (2, "edit", "current")]
    assert tl[1]["title"] == "edit part bracket" and tl[1]["step"] == service.history.steps()[-1]["id"]
    assert tl[1]["snapshot"]["volume"] < tl[0]["snapshot"]["volume"]

    service.undo()  # v1 is current again; v2 stays, undone
    assert [(v["v"], v["state"]) for v in store.timeline("bracket")] == [(1, "current"), (2, "undone")]
    service.redo()
    assert [(v["v"], v["state"]) for v in store.timeline("bracket")] == [(1, "applied"), (2, "current")]
    # only the edited part has a second version
    assert len(store.timeline("knob")) == 1
    assert service.version_timeline()["parts"][0]["part"] == "base_plate"


def test_part_diff_between_versions(service):
    service.edit_part("bracket", find="sm.hole(8.5, at=(0, 18)", replace="sm.hole(10.5, at=(0, 18)")
    out = service.part_diff("bracket")
    assert out["from"]["v"] == 1 and out["to"]["v"] == 2
    assert [c["change"] for c in out["changes"]] == ["hole Ø8.5 → Ø10.5"]
    assert out["removed_mm3"] > 0 and out["added_mm3"] == 0
    again = service.part_diff("bracket", 1, 2)  # cached
    assert again["changes"] == out["changes"]
    with pytest.raises(ServiceError, match="first version"):
        service.part_diff("knob")
    with pytest.raises(ServiceError, match="no version v9"):
        service.part_diff("bracket", 9)


def test_an_applied_task_is_a_version_linked_to_it(kernel, service, demo_project):
    tasks = TaskManager(service)
    tasks.turn_active = True
    sb = tasks.ensure_open()
    assert sb.versions is None  # the sandbox keeps no versions
    sb.edit_part("bracket", find="sm.hole(8.5, at=(0, 18)", replace="sm.hole(10.5, at=(0, 18)")
    tasks.propose(title="Bigger cable hole", changes=[{"part": "bracket", "what": "Cable hole Ø8.5 → Ø10.5"}])
    tasks.end_turn()
    assert len(service.versions.timeline("bracket")) == 1  # nothing applied yet
    tasks.apply("T-1")
    v2 = service.versions.timeline("bracket")[-1]
    assert (v2["v"], v2["label"], v2["task"], v2["state"]) == (2, "T-1", "T-1", "current")
    assert v2["title"] == "T-1: Bigger cable hole"
    assert tasks.get("T-1")["versions"] == {"bracket": [1, 2]}
    service.undo()  # the task is undone; its version stays in the record
    assert [(v["v"], v["state"]) for v in service.versions.timeline("bracket")] == [(1, "current"), (2, "undone")]

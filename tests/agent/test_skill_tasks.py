"""A task that changes the user's skills (skill_save, skill_remove): staged in its sandbox, proposed with the skill on
its card, written to the user's skills folder only on Approve (no project history step), nothing on Reject."""

import pytest

from gusset import skills
from gusset.service import ProjectService
from gusset.tasks import TaskManager

DESC = "Use when you design a machined part's outside edges: chamfer them 0.5 mm unless told otherwise."
BODY = "# Deburred edges\n\n- Chamfer every outside edge 0.5 mm x 45°."


@pytest.fixture
def service(kernel, demo_project):
    s = ProjectService(demo_project, kernel)
    s.regen()
    return s


def test_skill_in_a_task_is_saved_for_the_user_on_approve(service):
    tasks = TaskManager(service)
    out = tasks.ensure_open().skill_save("deburr", DESC, BODY)
    assert "staged in this task" in out["where"] and skills.find("deburr") is None
    report = tasks.propose(title="Add skill: deburr", summary="Chamfer outside edges.",
                           changes=[{"part": "project", "what": "Skill deburr: chamfer outside edges 0.5 mm"}])
    assert report["files"] == [] and report["skills"][0]["action"] == "add"
    assert report["skills"][0]["skill"] == "user:deburr" and report["skills"][0]["body"] == BODY
    steps = len(service.history.steps())
    applied = tasks.apply(report["task"])
    assert applied["skills"] == ["deburr"] and applied["step"] is None and applied["files"] == []
    assert skills.find("deburr")["loaded"] and skills.find("deburr")["skill"] == "user:deburr"
    assert len(service.history.steps()) == steps  # not a project change


def test_rejected_task_saves_no_skill(service):
    tasks = TaskManager(service)
    tasks.ensure_open().skill_save("deburr", DESC, BODY)
    tid = tasks.propose(title="Add skill: deburr")["task"]
    tasks.reject(tid)
    assert skills.find("deburr") is None


def test_task_with_only_a_staged_skill_is_proposed_at_turn_end(service):
    skills.save("deburr", DESC, BODY)
    tasks = TaskManager(service)
    tasks.turn_active = True
    tasks.ensure_open().skill_save("deburr", DESC, BODY.replace("0.5", "0.3"))
    task = tasks.end_turn()
    (change,) = task["revisions"][-1]["skills"]
    assert task["status"] == "proposed" and change["action"] == "change"
    assert any(line.startswith("+") and "0.3" in line for line in change["diff"])

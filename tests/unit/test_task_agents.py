"""Task agents: several tasks open at once, each with its own sandbox and turn; the dispatcher's tools; the material
rewrite the ready card's chips ask for; how a task's parts are joined (the brief card)."""

import asyncio

import pytest

from gusset.agent.mcp_server import DISPATCH_ONLY, DISPATCHER_TOOLS, INSTRUCTIONS, build_server
from gusset.agent.prompt import BRIEF_OPEN, compose_dispatch, compose_task_start
from gusset.makers.base import MakerError
from gusset.makers.tools import set_material_source
from gusset.service import ProjectService
from gusset.tasks import TaskError, TaskManager, is_mutating


@pytest.fixture
def setup(kernel, demo_project):
    service = ProjectService(demo_project, kernel)
    service.regen()
    return service, TaskManager(service)


def test_several_tasks_stay_open_each_in_its_own_sandbox(setup, demo_project):
    service, tasks = setup
    one, two = tasks.start("Bigger cable hole", "bigger hole"), tasks.start("Thicker bracket", "thicker")
    assert tasks.open_ids == ["T-2", "T-1"] and tasks.open_id == "T-2"
    a, b = tasks.ensure_open("T-1"), tasks.ensure_open("T-2")
    assert a is tasks.sandbox(one["id"]) and b is tasks.sandbox(two["id"]) and a.root != b.root
    tasks.begin_turn("T-1", "bigger hole")
    a.edit_part("bracket", find="sm.hole(8.5, at=(0, 18)", replace="sm.hole(10.5, at=(0, 18)")
    assert tasks.in_turn("T-1") and not tasks.in_turn("T-2")
    with pytest.raises(TaskError, match="still working"):
        tasks.apply("T-1")
    tasks.end_turn("T-1")
    assert tasks.get("T-1")["status"] == "proposed" and tasks.get("T-2")["status"] == "open"
    assert "sm.hole(8.5" in b.read_part("bracket")["source"]  # T-2's copy does not see T-1's change
    tasks.begin_turn("T-2", "thicker")
    b.edit_part("bracket", find="sm.hole(8.5, at=(0, 18)", replace="sm.hole(9, at=(0, 18)")
    assert tasks.end_turn("T-2")["status"] == "proposed"
    tasks.apply("T-1")
    assert "sm.hole(10.5" in (demo_project / "parts" / "bracket.py").read_text()
    assert tasks.open_ids == ["T-2"]
    with pytest.raises(TaskError, match="changed in the project"):  # T-1 changed the file T-2 changes
        tasks.apply("T-2")


def test_a_task_agent_that_staged_nothing_keeps_its_task(setup):
    _, tasks = setup
    task = tasks.start("Look at the bracket", "look")
    tasks.begin_turn(task["id"], "look")
    assert (tasks.end_turn(task["id"], keep_empty=True) or {"status": "open"})["status"] == "open"
    assert tasks.is_open(task["id"]) and tasks.get(task["id"])["status"] == "open"
    tasks.save_chat(task["id"], [{"role": "user", "text": "look"}])
    assert tasks.load_chat(task["id"]) == [{"role": "user", "text": "look"}]
    tasks.set_session(task["id"], "abc")
    assert tasks.get(task["id"])["session_id"] == "abc"


def test_set_material_rewrites_only_the_process_material():
    src = ('from gusset import made, SheetMetal\n\nPART = made(by="oshcut", process=SheetMetal(material="5052-H32",'
           ' thickness=2.0), description="plate, 5052-H32")\nresult = None\n')
    out = set_material_source(src, "6061-T6")
    assert 'SheetMetal(material="6061-T6", thickness=2.0)' in out and 'description="plate, 5052-H32"' in out
    with pytest.raises(MakerError, match="no `PART = made"):
        set_material_source("result = None\n", "6061-T6")
    assert is_mutating("set_material") and not is_mutating("repair_options") and not is_mutating("try_part")


def test_the_dispatcher_reads_and_hands_off_and_task_agents_do_the_rest():
    class Backend:
        def call(self, tool, **args):
            return {}

    def names(agent):
        return {t.name for t in asyncio.run(build_server(Backend(), agent=agent).list_tools())}

    dispatcher, task, standalone = names("dispatcher"), names("T-1"), names(None)
    assert dispatcher == set(DISPATCHER_TOOLS) & standalone | DISPATCH_ONLY
    assert not any(is_mutating(t) for t in dispatcher)
    assert {"show_part_options", "show_ready_parts", "use_part_option", "set_material", "propose_task",
            "edit_part", "preview_staged"} <= task
    assert "preview_staged" not in dispatcher | standalone and not is_mutating("preview_staged")
    assert not task & DISPATCH_ONLY and not standalone & DISPATCH_ONLY
    assert "without a user option click" in INSTRUCTIONS and "Keep the saved STEP unchanged" in INSTRUCTIONS


def test_the_dispatcher_sees_the_open_tasks_and_a_task_agent_gets_the_users_message():
    msg = compose_dispatch("make the plate thicker", [{"component": "plate", "topology": "body"}],
                           [{"id": "T-3", "title": "Motor plate", "status": "proposed", "parts": ["plate"]}])
    assert msg.startswith("make the plate thicker") and 'T-3 "Motor plate" (proposed): plate' in msg
    assert "<gusset-selection>" in msg
    start = compose_task_start("make the plate thicker", "Thicken plate to 4 mm",
                               {"id": "T-4", "title": "Thicker plate", "status": "open", "revisions": []})
    assert start.startswith("make the plate thicker") and BRIEF_OPEN in start and "You are task T-4's agent" in start


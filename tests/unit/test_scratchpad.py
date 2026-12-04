"""Agent scratchpads: one per conversation, its model and views checked, proposals built on a scratch copy and held
to Gusset's rules (a made part with process, maker and material, no new errors, joined), released with its task."""

import pytest

from gusset.scratchpad import (
    LINK_HOST,
    MAIN,
    ScratchpadError,
    Scratchpads,
    agent_key,
    browser_html,
    link_target,
    links_in,
)
from gusset.service import ProjectService
from gusset.tasks import TaskManager

CAP = '''from build123d import *
from gusset import Printed, made

PART = made(by="homegrown", process=Printed(material="PETG", technology="FDM", layer_height=0.2, infill=0.4))

p = PART.builder()
p.solid(Cylinder(12, 4, align=(Align.CENTER, Align.CENTER, Align.MIN)))
p.orient("+Z")
result = p.part()
'''
PAGE = '<h3>Bigger cable hole</h3><p>The <a href="gusset:view/hole">cable hole</a> grows to 10.5 mm.</p>'
HOLE = {"id": "hole", "label": "Cable hole", "parts": ["bracket"], "direction": "front"}
BIGGER = {"id": "A", "label": "Ø10.5 cable hole", "calls": [
    {"tool": "edit_part", "args": {"name": "bracket", "find": "sm.hole(8.5, at=(0, 18)",
                                   "replace": "sm.hole(10.5, at=(0, 18)"}}]}


@pytest.fixture
def setup(kernel, demo_project):
    service = ProjectService(demo_project, kernel)
    service.regen()
    tasks = TaskManager(service)
    pads = Scratchpads(service, base=lambda agent: tasks.current(agent if agent != MAIN else None)
                       if agent != MAIN else service)
    return service, tasks, pads


def test_links_go_to_a_reserved_host_and_back():
    page = '<a href="gusset:view/bend">bend</a> <a href=\'gusset:model/A\'>A</a> <a href="https://x.org">x</a>'
    assert links_in(page) == [("view", "bend"), ("model", "A")]
    shown = browser_html(page)
    assert f'href="https://{LINK_HOST}/view/bend"' in shown and "https://x.org" in shown
    assert link_target(f"https://{LINK_HOST}/view/bend") == ("view", "bend")
    assert link_target("gusset:model/A") == ("model", "A") and link_target("https://x.org/view/a") is None
    assert agent_key("T-3") == "T-3" and agent_key("dispatcher") == MAIN and agent_key(None) == MAIN


def test_one_scratchpad_per_conversation_replaced_and_released(setup):
    _service, tasks, pads = setup
    seen = []
    pads.listeners.append(lambda agent, rec: seen.append((agent, rec and rec["title"])))
    out = pads.write(MAIN, "The bracket's cable hole", PAGE, views=[HOLE])
    assert out["model"] == {"show": "project"} and out["views"] == ["hole"]
    assert pads.get(MAIN)["seq"] == 1 and pads.agents() == [MAIN]
    pads.write(MAIN, "Again", PAGE, views=[HOLE])
    assert pads.get(MAIN)["title"] == "Again" and pads.get(MAIN)["seq"] == 2  # replaced, still one
    task = tasks.start("Bigger hole", "bigger hole")
    tasks.ensure_open(task["id"])
    assert pads.write(task["id"], "Hole options", PAGE, views=[HOLE])["model"] == {"show": "staged"}
    assert pads.path(task["id"]).is_file() and pads.agents() == [MAIN, task["id"]]
    assert pads.release(task["id"]) and not pads.path(task["id"]).exists() and pads.get(task["id"]) is None
    assert not pads.release(task["id"])
    assert seen[-1] == (task["id"], None)


def test_the_page_and_its_model_are_checked(setup):
    _service, _tasks, pads = setup
    with pytest.raises(ScratchpadError, match="title"):
        pads.write(MAIN, "", PAGE)
    with pytest.raises(ScratchpadError, match="html is the page"):
        pads.write(MAIN, "t", "  ")
    with pytest.raises(ScratchpadError, match="no staged model"):
        pads.write(MAIN, "t", "<p>x</p>", model="staged")
    with pytest.raises(ScratchpadError, match="does not define"):
        pads.write(MAIN, "t", PAGE)  # links to gusset:view/hole without the view
    with pytest.raises(ScratchpadError, match="not in the project model"):
        pads.write(MAIN, "t", PAGE, views=[{**HOLE, "parts": ["nope"]}])
    with pytest.raises(ScratchpadError, match="name what to show"):
        pads.write(MAIN, "t", "<p>x</p>", views=[{"id": "v"}])
    with pytest.raises(ScratchpadError, match="index"):
        pads.write(MAIN, "t", "<p>x</p>", views=[{"id": "v", "refs": [{"component": "bracket", "topology": "face"}]}])
    with pytest.raises(ScratchpadError, match="no part 'nope' to diff"):
        pads.write(MAIN, "t", "<p>x</p>", model={"diff": "nope"})
    point = {"id": "p", "point": [0, 0, 20], "size": 30, "direction": [1, -1, 1]}
    out = pads.write(MAIN, "t", '<a href="gusset:view/p">here</a>', model={"diff": "bracket"}, views=[point])
    assert out["model"] == {"diff": "bracket"} and pads.get(MAIN)["views"][0]["size"] == 30
    assert pads.get(MAIN) is not None


def test_a_proposal_is_built_on_a_scratch_copy_and_never_reaches_the_project(setup, demo_project):
    service, _tasks, pads = setup
    page = PAGE + '<a href="gusset:model/A">see A</a>'
    out = pads.write(MAIN, "Cable hole", page, model="A", views=[{**HOLE, "model": "A"}], proposals=[BIGGER])
    a = out["proposals"][0]
    assert a["id"] == "A" and a["parts"][0]["name"] == "bracket" and a["parts"][0]["status"] == "modified"
    assert a["parts"][0]["maker"] == "oshcut" and a["parts"][0]["material"] == "5052-H32"
    assert {j["how"] for j in a["joins"]} and all(j["b"] for j in a["joins"])  # bolted to the plate
    assert "sm.hole(8.5, at=(0, 18)" in (demo_project / "parts" / "bracket.py").read_text(encoding="utf-8")  # project untouched
    svc = pads.proposal_service(MAIN, "A")
    assert "sm.hole(10.5" in svc.read_part("bracket")["source"] and svc.root != service.root
    assert svc.root.is_relative_to(demo_project / ".gusset" / "staging" / "scratchpad" / MAIN)
    pads._services.clear()  # as after a restart: rebuilt from its calls
    assert "sm.hole(10.5" in pads.proposal_service(MAIN, "A").read_part("bracket")["source"]
    pads.release(MAIN)
    assert not (demo_project / ".gusset" / "staging" / "scratchpad" / MAIN).exists()


def test_a_proposal_follows_gussets_rules(setup):
    _service, _tasks, pads = setup
    loose = {"id": "B", "calls": [{"tool": "new_part", "args": {"name": "cap", "code": CAP}}]}
    with pytest.raises(ScratchpadError, match="cap is not in the assembly"):
        pads.write(MAIN, "Cap", "<p>a cap</p>", proposals=[loose])
    floating = {"id": "B", "calls": [*loose["calls"], {"tool": "add_component", "args": {"source": "cap"}}]}
    with pytest.raises(ScratchpadError, match="cap is not joined"):
        pads.write(MAIN, "Cap", "<p>a cap</p>", proposals=[floating])
    unheld = {"id": "B", "calls": [*floating["calls"],
                                   {"tool": "add_joint", "args": {"type": "rigid", "a": "knob", "b": "cap"}}]}
    with pytest.raises(ScratchpadError, match="call 3 \\(add_joint\\)"):
        pads.write(MAIN, "Cap", "<p>a cap</p>", proposals=[unheld])  # a rigid joint says how it is held
    mock = {"id": "M", "calls": [{"tool": "new_mock", "args": {"name": "m", "code": "", "attach": []}}]}
    with pytest.raises(ScratchpadError, match="tool is one of"):
        pads.write(MAIN, "Mock", "<p>m</p>", proposals=[mock])
    broken = {"id": "X", "calls": [{"tool": "edit_part", "args": {
        "name": "bracket", "find": "sm.hole(8.5, at=(0, 18)", "replace": "sm.hole(80, at=(0, 18)"}}]}
    with pytest.raises(ScratchpadError, match="proposal X does not meet Gusset's rules: bracket"):
        pads.write(MAIN, "Huge", "<p>x</p>", proposals=[broken])
    joined = {"id": "B", "label": "Clamped cap", "calls": [*floating["calls"], {"tool": "add_joint", "args": {
        "type": "rigid", "a": "knob", "b": "cap", "offset": [0, 0, 20], "join": {"kind": "clamped", "clamps": ["knob_set_screw"]}}}]}
    out = pads.write(MAIN, "Cap", "<p>a cap</p>", model="B", proposals=[joined])
    cap = out["proposals"][0]
    assert cap["parts"] == [{"name": "cap", "status": "added", "tag": cap["parts"][0]["tag"], "process": "printed",
                             "maker": "homegrown", "material": "PETG", **{k: cap["parts"][0][k]
                                                                          for k in ("mass_g", "dfm")
                                                                          if k in cap["parts"][0]}}]
    assert any(j["how"] and j["b"] for j in cap["joins"])
    assert not (pads.root / "parts" / "cap.py").exists()


def test_every_agent_has_the_tool_and_the_skill_says_how():
    import asyncio

    from gusset.agent import cli
    from gusset.agent.mcp_server import build_server
    from gusset.tasks import is_mutating

    class Backend:
        def call(self, tool, **args):
            return {}

    for agent in ("dispatcher", "T-1"):
        tools = {t.name: t for t in asyncio.run(build_server(Backend(), agent=agent).list_tools())}
        assert "gusset:gusset-scratchpad" in tools["scratchpad"].description
    assert not is_mutating("scratchpad")  # it never changes the project: no task opens for it
    skill = (cli.PLUGIN_DIR / "skills" / "gusset-scratchpad" / "SKILL.md").read_text(encoding="utf-8")
    assert skill.startswith("---\nname: gusset-scratchpad\n") and "gusset:view/" in skill
    assert "gusset:gusset-scratchpad" in (cli.PLUGIN_DIR / "skills" / "gusset-task" / "SKILL.md").read_text(encoding="utf-8")
    assert "scratchpad" not in cli.SYSTEM_PROMPT  # the prompt is near Windows' command line limit: the skill says it

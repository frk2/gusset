"""Agent scratchpads: one per conversation; a task's is what it staged, shown as a diff as it stages; its Show me's
are checked against the model and their dimensions measured by Gusset; released with its task."""

import pytest

from gusset.scratchpad import MAIN, ScratchpadError, Scratchpads, agent_key, link_target, refresh_view, view_names
from gusset.service import ProjectService
from gusset.taskdiff import change_items
from gusset.tasks import TaskManager

HOLE = {"id": "hole", "label": "Cable hole", "parts": ["bracket"], "direction": "front"}


@pytest.fixture
def setup(kernel, demo_project):
    service = ProjectService(demo_project, kernel)
    service.regen()
    tasks = TaskManager(service)
    pads = Scratchpads(service, base=lambda agent: tasks.current(agent) if agent != MAIN else service)
    return service, tasks, pads


def _circle_edge(service, part: str, diameter: float) -> int:
    """The index of a circular edge of ``diameter`` in ``part``'s build (as get_selection numbers edges)."""
    from OCP.BRepAdaptor import BRepAdaptor_Curve
    from OCP.GeomAbs import GeomAbs_Circle
    from OCP.TopAbs import TopAbs_EDGE
    from OCP.TopoDS import TopoDS

    from gusset.geometry import indexed_map, read_brep

    m = indexed_map(read_brep(service.results[part]["brep"]), TopAbs_EDGE)
    for i in range(1, m.Extent() + 1):
        c = BRepAdaptor_Curve(TopoDS.Edge(m.FindKey(i)))
        if c.GetType() == GeomAbs_Circle and abs(2 * c.Circle().Radius() - diameter) < 1e-6:
            return i
    raise AssertionError(f"no Ø{diameter} edge in {part}")


def test_links_in_the_agents_words():
    assert link_target("gusset:view/bend") == ("view", "bend") and link_target("gusset:view/A#x") == ("view", "A")
    assert link_target("gusset:model/A") is None  # one model: the scratchpad's
    assert link_target("https://x.org/view/a") is None and link_target("gusset:other/a") is None
    assert link_target("gusset:view/") is None
    assert agent_key("T-3") == "T-3" and agent_key("dispatcher") == MAIN and agent_key(None) == MAIN


def test_one_scratchpad_per_conversation_replaced_and_released(setup):
    _service, tasks, pads = setup
    seen = []
    pads.listeners.append(lambda agent, rec: seen.append((agent, rec and rec["title"])))
    out = pads.write(MAIN, "The bracket's cable hole", views=[HOLE])
    assert out["shows"].startswith("the project") and out["views"] == ["hole"]
    assert pads.get(MAIN)["seq"] == 1 and pads.agents() == [MAIN]
    pads.write(MAIN, "Again", views=[HOLE])
    assert pads.get(MAIN)["title"] == "Again" and pads.get(MAIN)["seq"] == 2  # replaced, still one
    task = tasks.start("Bigger hole", "bigger hole")
    tasks.ensure_open(task["id"])
    assert pads.write(task["id"], "Hole options", views=[HOLE])["shows"].startswith("your task's staged model")
    assert pads.path(task["id"]).is_file() and pads.agents() == [MAIN, task["id"]]
    assert pads.release(task["id"]) and not pads.path(task["id"]).exists() and pads.get(task["id"]) is None
    assert not pads.release(task["id"])
    assert seen[-1] == (task["id"], None)


def test_show_mes_are_checked(setup):
    _service, _tasks, pads = setup
    with pytest.raises(ScratchpadError, match="title"):
        pads.write(MAIN, "")
    with pytest.raises(ScratchpadError, match="not in the project model"):
        pads.write(MAIN, "t", views=[{**HOLE, "parts": ["nope"]}])
    with pytest.raises(ScratchpadError, match="name what to show"):
        pads.write(MAIN, "t", views=[{"id": "v"}])
    with pytest.raises(ScratchpadError, match="index"):
        pads.write(MAIN, "t", views=[{"id": "v", "refs": [{"component": "bracket", "topology": "face"}]}])
    with pytest.raises(ScratchpadError, match="a note is"):
        pads.write(MAIN, "t", views=[{**HOLE, "notes": [{"text": "here"}]}])
    with pytest.raises(ScratchpadError, match="never the number"):
        pads.write(MAIN, "t", views=[{**HOLE, "dimensions": [{"value": 12}]}])
    with pytest.raises(ScratchpadError, match="has no face 9999"):
        pads.write(MAIN, "t", views=[{**HOLE, "notes": [{"text": "x", "at": {
            "component": "bracket", "topology": "face", "index": 9999}}]}])
    point = {"id": "p", "point": [0, 0, 20], "size": 30, "direction": [1, -1, 1]}
    pads.write(MAIN, "t", views=[point])
    assert pads.get(MAIN)["views"][0]["size"] == 30


def test_gusset_measures_every_dimension(setup):
    service, _tasks, pads = setup
    edge = _circle_edge(service, "bracket", 8.5)  # the cable hole: sm.hole(8.5, ...)
    rim = {"component": "bracket", "topology": "edge", "index": edge}
    view = {"id": "hole", "label": "Cable hole", "text": "An M8 gland needs Ø10.5.",
            "notes": [{"text": "Cable gland goes here", "at": rim}],
            "dimensions": [{"of": rim, "label": "now"},
                           {"between": [[0, 0, 0], [0, 0, 25]], "label": "reach"}]}
    out = pads.write(MAIN, "Cable hole", views=[view])
    assert out["measured"] == [{"view": "hole", "dimensions": ["Ø8.5 mm (now)", "25 mm (reach)"]}]
    saved = pads.get(MAIN)["views"][0]
    assert saved["text"] == "An M8 gland needs Ø10.5." and "value" not in saved["dimensions"][0]
    assert view_names(saved) == ["bracket"]  # what stays solid while the rest turns see-through


def test_a_tasks_scratchpad_is_its_staged_changes(setup):
    _service, tasks, _pads = setup
    task = tasks.start("Bigger hole", "bigger hole")
    sb = tasks.ensure_open(task["id"])
    assert tasks.scratch_spec(task["id"]) is None  # nothing staged yet
    sb.edit_part("bracket", find="sm.hole(8.5, at=(0, 18)", replace="sm.hole(10.5, at=(0, 18)")
    spec = tasks.scratch_spec(task["id"])
    assert spec["staged"] and not spec["proposed"] and spec["rev"] == 0
    items = change_items(spec)
    assert items and all(it["label"] != "?" for it in items)  # numbered, not grey: each change in its kind's colour
    assert {it["kind"] for it in items} <= {"added", "removed", "changed"}
    assert tasks.scratch_spec(task["id"]) is spec  # the same staged files: the same comparison
    tasks.propose(changes=[{"part": "bracket", "what": "Cable hole Ø8.5 → Ø10.5", "why": "M8 gland"}],
                  task_id=task["id"])
    proposed = tasks.scratch_spec(task["id"])
    assert proposed["proposed"] and proposed["rev"] == 1
    assert any(it["text"] == "Cable hole Ø8.5 → Ø10.5" for it in change_items(proposed))


def test_a_ref_by_its_nearest_point_is_pinned_to_an_index(setup):
    _service, tasks, pads = setup
    task = tasks.start("Bigger hole", "bigger hole")
    sb = tasks.ensure_open(task["id"])
    sb.edit_part("bracket", find="sm.hole(8.5, at=(0, 18)", replace="sm.hole(10.5, at=(0, 18)")
    at = tasks.staged_diff("bracket", task["id"])["changes"][0]["at"]  # on the hole's wall, part coordinates
    rim = {"component": "bracket", "topology": "edge", "near": at}  # the nearest rim, never the wall's seam
    wall = {"component": "bracket", "topology": "face", "near": at}
    out = pads.write(task["id"], "Hole", views=[{"id": "h", "dimensions": [{"of": rim}, {"of": wall}]}])
    assert out["measured"] == [{"view": "h", "dimensions": ["Ø10.5 mm", "Ø10.5 mm"]}]
    saved = [d["of"] for d in pads.get(task["id"])["views"][0]["dimensions"]]
    assert all("near" not in r and r["index"] >= 1 and r["id"].endswith(f"/{r['index']}") for r in saved)


def test_older_links_find_their_show_me_again_or_no_longer_apply(setup):
    """A later scratchpad drops the earlier Show me's, a rebuild renumbers faces and Approve releases the record: a
    link in an older reply still finds its Show me (its faces again by the point each remembers), and one whose
    face is gone no longer applies."""
    from gusset.showme_geometry import instance_lookup
    from gusset.taskdiff import scene_of

    _service, tasks, pads = setup
    task = tasks.start("Bigger hole", "bigger hole")
    tid = task["id"]
    sb = tasks.ensure_open(tid)
    sb.edit_part("bracket", find="sm.hole(8.5, at=(0, 18)", replace="sm.hole(10.5, at=(0, 18)")
    at = tasks.staged_diff("bracket", tid)["changes"][0]["at"]
    wall = {"component": "bracket", "topology": "face", "near": at}
    top = {"component": "bracket", "topology": "face", "near": [12, 0, 1.6]}  # the base's top face
    pads.write(tid, "Hole", views=[{"id": "hole", "refs": [wall], "dimensions": [{"of": wall}]},
                                   {"id": "base", "refs": [top], "notes": [{"text": "flat", "at": top}]},
                                   {"id": "screws", "parts": ["screw_1", "screw_2"]}])
    first = pads.get(tid)["views"]
    assert all(r["was"]["kind"] for v in first for r in v["refs"])  # each face remembers a point and its kind
    base_index = first[1]["refs"][0]["index"]
    assert pads.gone_links(tid) == {}

    # the agent moves the hole, adds two holes before it (the faces renumber) and writes a new scratchpad
    sb.edit_part("bracket", find="sm.hole(10.5, at=(0, 18)",
                 replace="sm.hole(4, at=[(18, -8), (18, 8)], on=base)\nsm.hole(10.5, at=(0, 22)")
    pads.write(tid, "Lower hole", views=[{"id": "lower", "parts": ["bracket"]}])
    record = pads.get(tid)
    assert [v["id"] for v in record["views"]] == ["lower"]
    assert [v["id"] for v in record["earlier"]] == ["hole", "base", "screws"]  # kept for the older links
    view, current = pads.find_view(tid, "base")
    assert not current and view["refs"][0]["index"] == base_index
    lookup = instance_lookup(sb.results, scene_of(sb.assembly))
    fresh, why = refresh_view(view, lookup)
    assert why is None and fresh["refs"][0]["index"] != base_index  # found again: renumbered, the same face
    assert fresh["notes"][0]["at"]["index"] == fresh["refs"][0]["index"]
    gone = pads.gone_links(tid)
    assert set(gone) == {"hole"} and "gone" in gone["hole"]  # the Ø10.5 wall at 18 mm is not there now
    assert pads.find_view(tid, "lower") == (record["views"][0], True)

    # released with its task: the links in its conversation still find their Show me's, on the project
    tasks.propose(changes=[{"part": "bracket", "what": "Lower hole", "why": "x"}], task_id=tid)
    tasks.apply(tid)
    assert pads.release(tid) and pads.get(tid) is None
    assert {v["id"] for v in pads.all_views(tid)} == {"lower", "hole", "base", "screws"}
    assert pads.find_view(tid, "screws")[1] is False
    assert set(pads.gone_links(tid)) == {"hole"}


def test_a_face_with_a_hole_is_pointed_at_on_the_face():
    """A face whose middle (in its parameters) is in a hole, as an axle's end with a centre hole: its Show me points at
    the face itself, and a Show me written when it remembered that middle (off the face) still finds the face, never
    the face nearest to the hole's middle."""
    import math

    from build123d import Box, Cylinder, Pos
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeVertex
    from OCP.BRepExtrema import BRepExtrema_DistShapeShape
    from OCP.gp import gp_Pnt

    from gusset.scratchpad import _sub
    from gusset.showme_geometry import anchor, face_middle, index_near

    plate = (Box(40, 40, 4) - Pos(0, 0, 1.5) * Cylinder(5, 1) - Cylinder(2, 4)).wrapped  # a counterbore, a hole
    top = index_near(plate, "face", [15, 15, 2])
    face = _sub(plate, "face", top)

    def off(p):
        return BRepExtrema_DistShapeShape(face, BRepBuilderAPI_MakeVertex(gp_Pnt(*p)).Vertex()).Value()

    middle = face_middle(face)
    assert math.dist(middle, [0, 0, 2]) < 1e-6 and off(middle) > 4.9  # in the hole
    assert off(anchor(face)) < 1e-6 and abs(anchor(face)[2] - 2) < 1e-6  # on the face
    assert index_near(plate, "face", middle) != top  # the nearest face to the hole's middle is another one

    ref = {"component": "plate", "topology": "face", "index": top, "id": f"plate/face/{top}",
           "was": {"at": middle, "kind": "GeomAbs_Plane"}}  # as a Show me remembered it before
    view = {"id": "end", "label": "Axle end", "parts": ["plate"], "refs": [ref], "notes": [{"text": "end", "at": ref}]}
    fresh, why = refresh_view(view, lambda _name: (plate, None))
    assert why is None and fresh["refs"][0]["index"] == top
    ref2 = dict(ref, index=1 if top != 1 else 2)  # renumbered by a rebuild: found again by its point and kind
    fresh, why = refresh_view(dict(view, refs=[ref2]), lambda _name: (plate, None))
    assert why is None and fresh["refs"][0]["index"] == top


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
        assert "gusset:gusset-show-me" in tools["show_me"].description
        assert "scratchpad" not in tools["show_me"].description.lower()  # the app says Diff and Show me's
        props = tools["show_me"].input_schema["properties"]
        assert set(props) == {"title", "views"}  # no proposals, no model: a task's Diff is what is staged
        assert "scratchpad" not in tools
    assert not is_mutating("show_me")  # it never changes the project: no task opens for it
    skills = cli.PLUGIN_DIR / "skills"
    skill = (skills / "gusset-show-me" / "SKILL.md").read_text(encoding="utf-8")
    assert skill.startswith("---\nname: gusset-show-me\n") and "gusset:view/" in skill
    assert "never write the number" in skill
    assert "gusset:gusset-show-me" in (skills / "gusset-task" / "SKILL.md").read_text(encoding="utf-8")
    assert "scratchpad" not in cli.SYSTEM_PROMPT  # the prompt is near Windows' command line limit: the skill says it
    # no skill or prompt the agents get says scratchpad: the user sees a Diff and Show me's, never a scratchpad
    for path in skills.glob("*/SKILL.md"):
        assert "scratchpad" not in path.read_text(encoding="utf-8").lower(), path
    assert "scratchpad" not in cli.DISPATCHER_PROMPT.lower()
    assert "gusset:gusset-show-me" in cli.DISPATCHER_PROMPT  # the main agent explains its Show me's before start_task

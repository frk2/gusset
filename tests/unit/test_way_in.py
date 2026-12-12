"""The way a part comes in as it joins is the agent's to say (asked for by Faraz on 2026-12-10: "ask the agent to
understand the part and give you this direction instead of codifying it"): a joint tool's ``comes_from`` (app/flyin.py
``parse_way``), kept with the task by the joint it makes (app/incoming.py ``way_keys``, ``tasks.note_way``). And the
parts a task's agent re-arranged, each with what moves with it (app/incoming.py ``rearranged``: "do the fly join
animation any time the agent calls joint or constrain")."""

import math

import pytest

from gusset.app.flyin import approach, parse_way
from gusset.app.incoming import join_words, moved_from, rearranged, relative, way_keys

HOME = [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0]  # the identity placement (12 floats, row major)


def at(x=0.0, y=0.0, z=0.0, upside_down=False):
    """A placement: moved by (x, y, z), turned a half turn about x when ``upside_down``."""
    s = -1 if upside_down else 1
    return [1, 0, 0, x, 0, s, 0, y, 0, 0, s, z]


def test_comes_from_is_a_world_direction_or_a_named_one():
    assert parse_way([0, 0, 5]) == (0.0, 0.0, 1.0)
    assert parse_way((3, 4, 0)) == (0.6, 0.8, 0.0)
    assert parse_way("-y") == (0.0, -1.0, 0.0) and parse_way("x") == (1.0, 0.0, 0.0)
    assert parse_way(" Above ") == (0.0, 0.0, 1.0) and parse_way("below") == (0.0, 0.0, -1.0)
    assert parse_way(None) is None and parse_way("") is None
    for bad in ([0, 0, 0], [1, 2], "sideways", [1, "a", 2], [True, 0, 0], [math.inf, 0, 0], 7):
        with pytest.raises(ValueError, match="comes_from"):
            parse_way(bad)


def test_the_agents_way_in_wins_over_the_axis_rule():
    part = ((-4.0, -4.0, -6.0), (4.0, 4.0, 13.0))
    rest = ((-50.0, -50.0, -200.0), (50.0, 50.0, -100.0))  # the assembly below: the axis rule comes from above
    assert approach(part, (0, 0, 1), rest)[2] > 0
    move = approach(part, (0, 0, 1), rest, (0, 0, -1))  # a bolt driven up from underneath: the agent says below
    assert move[2] < 0 and move[0] == move[1] == 0
    assert math.isclose(abs(move[2]), max(1.2 * math.dist(*part), 30))


def test_a_way_is_kept_by_the_joint_a_call_makes_else_its_parts():
    assert way_keys("add_joint", {"name": None}, {"joint": {"name": "bolt_in_hole"}}) == ["bolt_in_hole"]
    assert way_keys("add_joint", {"name": "j1"}, {}) == ["j1"]
    assert way_keys("edit_joint", {"name": "axle_spin"}, {}) == ["axle_spin"]
    assert way_keys("fasten", {"screw": "screw_3"}, {}) == ["fasten_screw_3"]
    assert way_keys("fasten", {"screw": "screw_3", "name": "s3"}, {}) == ["s3"]
    assert way_keys("place", {"name": "bearing_2"}, {"joint": {"name": "bearing_2_in_bore"}}) == ["bearing_2_in_bore"]
    assert way_keys("place", {"name": "bearing_2"}, {"placed": "bearing_2"}) == []  # floating: nothing to join yet
    assert way_keys("fix_position", {"component": "pump"}, {}) == ["pump"]
    assert way_keys("add_constraint", {"a": "axle/frame/axis", "b": "ref:line_1"}, {}) == ["axle"]
    # a mock's lock-down: by the joints that place its instances (now the bought part's), else by the instances
    locked = {"instances": ["pump", "pump_2"], "placed_by": {"pump": "pump_on_rail"}}
    assert way_keys("lock_mock", {"part": "pump"}, locked) == ["pump_on_rail", "pump_2"]
    assert way_keys("lock_mock", {"part": "pump"}, {"instances": ["pump"]}) == ["pump"]


def test_the_task_keeps_the_agents_ways(tmp_path):
    import threading

    from gusset.tasks import TaskManager

    tasks = TaskManager.__new__(TaskManager)  # only its ways: no project, no sandbox
    tasks._lock = threading.RLock()
    tasks.is_open = lambda tid: tid == "T-1"
    tasks.task_dir = lambda tid: tmp_path / tid
    tasks.note_way("T-1", ["bolt_in_hole"], (0.0, 0.0, 1.0))
    tasks.note_way("T-1", ["axle_spin"], (1.0, 0.0, 0.0))
    tasks.note_way("T-2", ["other"], (1.0, 0.0, 0.0))  # not open: not kept
    assert tasks.ways("T-1") == {"bolt_in_hole": [0.0, 0.0, 1.0], "axle_spin": [1.0, 0.0, 0.0]}
    assert tasks.ways("T-2") == {} and tasks.ways(None) == {}
    assert not (tmp_path / "T-1" / "ways.json.tmp").exists()


def _two(base_at, arm_at, joint=None, base_by="ground", arm_by="arm_on_base", pin_at=None):
    insts = [{"name": "base", "placed_by": base_by, "placement": base_at, "ground": base_by == "ground"},
             {"name": "arm", "placed_by": arm_by, "placement": arm_at}]
    joints = [joint or {"name": "arm_on_base", "type": "rigid", "a": {"instance": "base", "id": "base/face/1"},
                        "b": {"instance": "arm"}, "offset": [0, 0, 0], "parent": "base"}]
    if pin_at is not None:
        insts.append({"name": "pin", "placed_by": "pin_in_arm", "placement": pin_at})
        joints.append({"name": "pin_in_arm", "type": "rigid", "a": {"instance": "arm"}, "b": {"instance": "pin"},
                       "offset": [0, 0, 0], "parent": "arm"})
    return {"ok": True, "instances": insts, "joints": joints}


def test_a_part_a_changed_joint_moved_takes_a_turn_with_what_hangs_on_it():
    before = _two(HOME, at(0, 0, 10), pin_at=at(5, 0, 10))
    moved_joint = {"name": "arm_on_base", "type": "rigid", "a": {"instance": "base", "id": "base/face/7"},
                   "b": {"instance": "arm"}, "offset": [0, 0, 0], "parent": "base"}
    after = _two(HOME, at(40, 0, 0), joint=moved_joint, pin_at=at(45, 0, 0))
    assert rearranged(before, after) == {"arm": ["pin"]}  # the pin kept its place on the arm: it rides along
    assert rearranged(before, after, skip={"arm"}) == {}
    # the same joint, only its offset changed: re-placed too
    after = _two(HOME, at(0, 0, 30), joint={**moved_joint, "a": before["joints"][0]["a"], "offset": [0, 0, 20]},
                 pin_at=at(5, 0, 30))
    assert rearranged(before, after) == {"arm": ["pin"]}


def test_not_a_turn_a_joints_value_a_shape_change_the_ground_or_nothing():
    before = _two(HOME, at(0, 0, 10))
    # the same joint, the same parent: its value (a hinge turned) or a part's new shape moved it
    assert rearranged(before, _two(HOME, at(0, 0, 12))) == {}
    assert rearranged(before, _two(HOME, at(0, 0, 10.05))) == {}  # under MOVED_MM: not moved
    assert rearranged(before, _two(at(0, 0, 5), at(0, 0, 15))) == {}  # the ground moved and the arm with it
    assert rearranged(None, before) == {} and rearranged(before, {"ok": False}) == {}


def test_a_part_constraints_or_a_position_moved_takes_a_turn():
    before = _two(HOME, at(0, 0, 10), arm_by="constraints")
    assert rearranged(before, _two(HOME, at(25, 0, 10), arm_by="constraints")) == {"arm": []}
    before = _two(HOME, at(0, 0, 10), arm_by="fixed")
    assert rearranged(before, _two(HOME, at(0, 0, 10, upside_down=True), arm_by="fixed")) == {"arm": []}


def test_placements_relative_and_moved():
    assert relative(at(10, 0, 0), at(15, 2, 0)) == [1, 0, 0, 5, 0, 1, 0, 2, 0, 0, 1, 0]
    rel = relative(at(0, 0, 0, upside_down=True), at(0, 0, 4))
    assert rel[7] == 0 and rel[11] == -4
    assert moved_from(HOME, at(0, 0, 0.2)) and not moved_from(HOME, at(0, 0, 0.05))
    turned = [math.cos(0.01), -math.sin(0.01), 0, 0, math.sin(0.01), math.cos(0.01), 0, 0, 0, 0, 1, 0]
    assert moved_from(HOME, turned)  # 0.57°
    assert not moved_from(None, HOME) and not moved_from(HOME, [1, 2])


def test_a_rearranged_parts_bubble_says_it_moves():
    assert join_words("Base plate", moves=True) == ("→ moves onto Base plate", "✓ Moved onto Base plate")
    assert join_words("", moves=True) == ("→ moves to its new place", "✓ Moved")
    assert join_words("Base plate") == ("→ onto Base plate", "✓ Joined to Base plate")


def test_a_call_that_places_or_moves_a_part_needs_its_way_in():
    from gusset.app.incoming import needs_way

    for tool in ("add_joint", "edit_joint", "fasten", "lock_mock"):  # lock_mock: decided by Faraz on 2026-12-11
        assert needs_way(tool, {})
    assert needs_way("place", {"component": "bearing_6000", "target": "base_plate/face/12"})
    assert not needs_way("place", {"component": "bearing_6000"})  # floats beside the assembly
    assert needs_way("fix_position", {"component": "axle", "at": [0, 0, 0]})
    assert not needs_way("fix_position", {"component": "axle", "release": True})  # lets it go: it floats
    assert needs_way("add_constraint", {"kind": "parallel", "a": "axle/axis", "b": "ref:Top"})
    assert needs_way("add_constraint", {"kind": "parallel", "a": {"component": "axle"}, "b": "ref:Top"})
    assert not needs_way("add_constraint", {"kind": "parallel", "a": "ref:A", "b": "ref:Top"})  # no part
    assert not needs_way("add_component", {"source": "knob"})  # not a placing call

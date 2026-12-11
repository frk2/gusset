"""The one fly-in's pure parts (app/flyin.py): which joint places a part and which side comes in, the face's normal
turned to the camera's side, a box's thinnest side, and the fade in tenths."""

import pytest

from gusset.app.flyin import SEE_THROUGH, facing, fade, joint_side, placing_joint, thinnest, within


def _asm():
    return {
        "instances": [{"name": "plate", "placed_by": "ground"}, {"name": "bracket", "placed_by": "bracket_on_plate"},
                      {"name": "loose", "placed_by": "floating"}, {"name": "pin", "placed_by": "pin_in_bracket"}],
        "joints": [
            {"name": "bracket_on_plate", "a": {"instance": "plate", "face": 5}, "b": {"instance": "bracket"},
             "world": {"origin": [1, 2, 3], "z": [0, 0, 1]}},
            # the part it places is on side a: it still comes in, the other side is its target
            {"name": "pin_in_bracket", "a": {"instance": "pin"}, "b": {"instance": "bracket", "frame": "bore"},
             "world": {"origin": [0, 0, 0], "z": [1, 0, 0]}},
        ],
    }


def test_the_joint_that_places_a_part():
    asm = _asm()
    assert placing_joint(asm, "bracket") == "bracket_on_plate"
    assert placing_joint(asm, "plate") is None  # grounded
    assert placing_joint(asm, "loose") is None  # floating: no such joint
    assert placing_joint(asm, "nothing") is None
    assert placing_joint(None, "bracket") is None


def test_a_joints_side_that_comes_in_and_its_target():
    asm = _asm()
    side = joint_side(asm, "bracket_on_plate")
    assert side["instance"] == "bracket" and side["ref"] == {"instance": "plate", "face": 5}
    assert side["origin"] == [1, 2, 3] and side["axis"] == [0, 0, 1]
    side = joint_side(asm, "pin_in_bracket")
    assert side["instance"] == "pin" and side["ref"]["instance"] == "bracket"
    assert joint_side(asm, "nope") is None and joint_side(asm, None) is None


def test_a_faces_normal_turns_to_the_cameras_side():
    assert facing((0, 0, 1), (0.3, -1, 0.5)) == (0, 0, 1)
    assert facing((0, 0, 2), (0, 0, -1)) == (0, 0, -1)
    assert facing((0, 0, 0), (0, 0, 1)) == (0.0, 0.0, 1.0)  # no normal: the world's up


def test_a_boxs_thinnest_side():
    assert thinnest(((0, 0, 0), (100, 50, 3))) == (0, 0, 1)  # a plate: its top
    assert thinnest(((0, 0, 0), (2, 50, 30))) == (1, 0, 0)
    assert thinnest(((0, 0, 0), (10, 10, 10))) == (0, 0, 1)  # a cube: up wins the tie


class _Core:
    def __init__(self):
        self.guide_faded: dict[str, float] = {}
        self.calls = 0

    def set_see_through(self, fade: dict[str, float], redraw: bool = True) -> None:
        self.guide_faded = dict(fade)
        self.calls += 1


def test_the_way_fades_in_tenths_as_the_camera_flies():
    core = _Core()
    fade(core, ["tube"], 0.0)
    assert core.calls == 0  # not yet
    fade(core, ["tube"], 0.51)
    assert core.guide_faded == {"tube": 0.4}
    fade(core, ["tube"], 0.52)
    assert core.calls == 1  # the same tenth: not restyled
    fade(core, ["tube"], 1.0)
    assert core.guide_faded == {"tube": pytest.approx(SEE_THROUGH)}
    fade(core, [], 1.0)
    assert core.calls == 2


def test_the_room_around_never_reaches_past_the_whole_model():
    model = ((0, 0, 0), (100, 100, 10))
    assert within(((-20, -20, -5), (50, 50, 15)), model) == ((0, 0, 0), (50, 50, 10))
    assert within(((10, 10, 2), (20, 20, 4)), model) == ((10, 10, 2), (20, 20, 4))
    assert within(((200, 200, 200), (300, 300, 300)), model) == ((200, 200, 200), (300, 300, 300))  # apart
    assert within(((1, 1, 1), (2, 2, 2)), None) == ((1, 1, 1), (2, 2, 2))

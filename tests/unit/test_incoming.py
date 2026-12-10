"""The Incoming row's pure parts (app/incoming.py): which parts wait, where the row goes, the ticker's words."""

import math

from gusset.app.incoming import change_words, incoming_names, named_in, row_axes, row_layout


def _inst(name, source=None, **kw):
    return {"name": name, "source": source or name, "placement": [[1, 0, 0, 0], [0, 1, 0, 0], [0, 0, 1, 0]], **kw}


ASM = {"ok": True, "instances": [
    _inst("plate", ground=True, floating=False, placed_by="ground"),
    _inst("bearing_2", "bearing", floating=True, placed_by="floating", hold={"kind": "floating", "free": 6}),
    _inst("shaft_2", "shaft", floating=False, placed_by="spin"),  # joined
    _inst("anchor", "block", fixed=True, floating=False, placed_by="fixed"),
    _inst("held", "block", floating=True, placed_by="floating", hold={"kind": "constrained", "free": 3}),
    _inst("root", "frame", floating=True, placed_by="floating", hold={"kind": "floating", "free": 6}),
    _inst("child", "arm", floating=True, placed_by="hinge", hold={"kind": "on_floating", "on": "root"}),
    _inst("old_spare", "bearing", floating=True, placed_by="floating", hold={"kind": "floating"}),
]}
RESULTS = [{"name": n, "ok": True, "brep": f"{n}.brep"} for n in
           ("plate", "bearing", "shaft", "block", "frame", "arm", "new_bracket", "old_loose")]


def test_waiting_are_the_tasks_new_parts_that_nothing_holds():
    project = {"instances": [{"name": "plate"}, {"name": "old_spare"}]}
    names = incoming_names(ASM, RESULTS, project, ["plate", "bearing", "old_loose"])
    # a new instance nothing holds, and a new part no instance uses; not the joined, fixed, constrained or the root
    # of a group (its arm hangs on it), nor what the project had already
    assert names == ["bearing_2", "new_bracket"]
    # the order they came in is kept; newcomers go last
    assert incoming_names(ASM, RESULTS, project, ["plate"], order=["new_bracket"])[:2] == ["new_bracket", "bearing_2"]
    assert incoming_names({"ok": False}, RESULTS, project, []) == []


def test_the_row_stands_in_front_of_the_assembly_centred_and_spaced():
    right, front = row_axes((1, 1, 0), (1, -1, 1), (-1, 1, 2))  # the default iso view
    assert math.isclose(right[0], right[1]) and right[0] > 0
    assert front[0] > 0 > front[1]  # toward the viewer: +X, -Y
    placed = ((-50.0, -50.0, 0.0), (50.0, 50.0, 20.0))
    boxes = [((0.0, 0.0, 0.0), (10.0, 10.0, 10.0)), ((100.0, 100.0, -2.0), (120.0, 120.0, 40.0))]
    row = row_layout(placed, boxes, (1.0, 0.0), (0.0, -1.0))
    centres = [((lo[0] + hi[0]) / 2 + m[0], (lo[1] + hi[1]) / 2 + m[1], lo[2] + m[2])
               for (lo, hi), m in zip(boxes, row["moves"], strict=True)]
    assert all(math.isclose(c[2], 0.0) for c in centres)  # standing on the assembly's lowest point
    assert all(c[1] < -50 for c in centres) and math.isclose(centres[0][1], centres[1][1])  # in front, one line
    assert math.isclose((centres[0][0] - 5 + centres[1][0] + 10) / 2, 0.0, abs_tol=1e-9)  # the row centred
    assert centres[1][0] - 10 - (centres[0][0] + 5) >= 15  # spaced
    assert len(row["tray"]) == 4 and len(row["anchors"]) == 2
    assert row_layout(placed, [], (1.0, 0.0), (0.0, -1.0))["moves"] == []
    # nothing else in the scene: around the origin
    assert row_layout(None, boxes[:1])["moves"] == [(-5.0, -5.0, 0.0)]


def test_the_tickers_words_and_the_names_a_call_added():
    assert change_words("new_part", {"name": "plate"}) == "added part plate"
    assert change_words("place", {"component": "bearing_deep_groove/608", "target": "plate/face/3"},
                        {"placed": "bearing_1"}) == "dropped in bearing_1 on plate/face/3"
    assert change_words("add_joint", {"type": "revolute", "name": "spin", "a": "plate/face/3",
                                      "b": {"component": "arm", "id": "arm/face/2"}}) == \
        "revolute joint spin: arm/face/2 → plate/face/3"
    assert change_words("fix_position", {"component": "box", "release": True}) == "released box"
    assert change_words("add_component", {"source": "knob"}, {"changed": ["knob_2"]}) == "added knob_2"
    assert named_in({"component": "bearing_deep_groove/608"}, {"placed": "bearing_1"}) == ["bearing_1"]
    assert named_in({"name": "plate"}, {"part": "plate"}) == ["plate"]

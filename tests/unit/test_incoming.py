"""The guided assembly's pure parts (app/incoming.py): which parts wait, the timeline, where a part hovers and
where it comes in from, how close a join is framed, the words."""

import math

from gusset.app.flyin import approach, iso_view, sight_points
from gusset.app.incoming import (
    JOIN_PHASES,
    change_words,
    described,
    details_of,
    hover_move,
    humanize,
    incoming_names,
    join_words,
    made_by,
    named_in,
    numbered,
    phase_at,
    smooth,
    target_words,
    total_ms,
    words_of,
)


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
    project = {"instances": [{"name": "plate", "source": "plate"}, {"name": "old_spare", "source": "bearing"}]}
    names = incoming_names(ASM, RESULTS, project, ["plate", "bearing", "old_loose"])
    # a new instance nothing holds, and a new part no instance uses; not the joined, fixed, constrained or the root
    # of a group (its arm hangs on it), nor what the project had already
    assert names == ["bearing_2", "new_bracket"]
    # the order they came in is kept; newcomers go last
    assert incoming_names(ASM, RESULTS, project, ["plate"], order=["new_bracket"])[:2] == ["new_bracket", "bearing_2"]
    assert incoming_names({"ok": False}, RESULTS, project, []) == []


def test_a_join_is_slow_and_eased_with_its_phases_in_order():
    assert [p for p, _ in JOIN_PHASES] == ["zoom", "hold", "join", "landed", "out"]
    assert 6000 <= total_ms(JOIN_PHASES) <= 8000 and dict(JOIN_PHASES)["join"] >= 2000  # decided: about 8 s a part
    assert phase_at(0, JOIN_PHASES) == ("zoom", 0.0)
    assert phase_at(1400 + 400, JOIN_PHASES) == ("hold", 0.5)
    assert phase_at(1400 + 800 + 1200, JOIN_PHASES) == ("join", 0.5)
    assert phase_at(10 ** 6, JOIN_PHASES) == ("out", 1.0)
    assert smooth(0) == 0 and smooth(1) == 1 and math.isclose(smooth(0.5), 0.5)
    assert smooth(0.02) < 0.001 and smooth(0.98) > 0.999  # slow in and out: no jump at either end


def test_a_part_comes_in_along_its_joints_axis_from_outside():
    rest = ((-50.0, -50.0, -10.0), (50.0, 50.0, 0.0))  # a plate
    final = ((-5.0, -5.0, 0.0), (5.0, 5.0, 10.0))  # a block on top of it
    move = approach(final, (0, 0, -1), rest)  # the face's axis either way: it comes from above, away from the plate
    assert move[2] > 0 and math.isclose(move[0], 0) and math.isclose(move[1], 0)
    assert move[2] >= 1.2 * math.dist(*final) - 1e-9
    side = approach(((60.0, -5.0, -5.0), (70.0, 5.0, 5.0)), None, rest)  # no axis: straight out from the assembly
    assert side[0] > 0 and abs(side[1]) < 1e-9
    assert approach(final, None, None)[2] > 0  # nothing else: from above


def test_a_new_part_hovers_beside_the_assembly_to_the_screens_right():
    rest = ((-50.0, -50.0, 0.0), (50.0, 50.0, 20.0))
    part = ((200.0, 0.0, 0.0), (210.0, 10.0, 10.0))
    move = hover_move(rest, part, (1.0, 0.0, 0.0))
    lo = [a + m for a, m in zip(part[0], move, strict=True)]
    assert lo[0] >= 50 + 15  # clear of the assembly, on its right
    assert math.isclose(lo[1] + 5, 0.0)  # level with its middle
    assert hover_move(None, part, (1.0, 0.0, 0.0))[0] == -205.0  # nothing else: at the origin


def test_a_parts_words_and_its_name_in_words_without_them():
    uses = {"bearing_2": {"title": "Shaft end bearing", "use": "holds the shaft's free end"}}
    assert words_of("bearing_2", "bearing_6000", uses) == {"title": "Shaft end bearing",
                                                          "use": "holds the shaft's free end", "by": "",
                                                          "name": "Shaft end bearing"}
    assert words_of("plate", "base_plate", {}) == {"title": "Base plate", "use": "", "by": "",
                                                    "name": "Base plate"}
    assert humanize("lead_screw-bearing") == "Lead screw bearing"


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


def test_a_replaced_instance_is_new_to_the_guide():
    # a mock locked down to a bought part keeps its instance name: its source changed, so it is the task's new part
    asm = {"ok": True, "instances": [
        _inst("plate", ground=True, floating=False, placed_by="ground"),
        _inst("pivot_washer", "washer_91201a033", floating=True, placed_by="floating", hold={"kind": "floating"}),
        _inst("pivot_nut", "pivot_locknut", floating=True, placed_by="floating", hold={"kind": "floating"}),
    ]}
    project = {"instances": [{"name": "plate", "source": "plate"}, {"name": "pivot_washer", "source": "pivot_washer"},
                             {"name": "pivot_nut", "source": "pivot_locknut"}]}
    assert incoming_names(asm, [], project, []) == ["pivot_washer"]


def test_a_parts_sizes_join_its_name_and_its_maker_or_vendor_is_said():
    """Asked for by Faraz on 2026-12-10: "numerical part details too (m6, length, bore, etc) as part of its name. And
    the vendor or maker of the part"."""
    bolt = {"kind": "bought", "vendor": "library", "library": {
        "generator": "bd_warehouse.fastener.HexHeadScrew", "size": "M12-1.75",
        "params": {"length": 30, "fastener_type": "iso4017"}, "order_as": {"vendor": "mcmaster"}}}
    said = {"arm_bolt": {"title": "Arm bolt", "use": "closes the hole"}}
    assert words_of("arm_bolt", "bolt_m12x30", said, bolt) == {
        "title": "Arm bolt · M12 × 30", "use": "closes the hole", "by": "Catalog part · from McMaster-Carr",
        "name": "Arm bolt"}
    said = {"arm_bolt": {"title": "M12 x 30 arm bolt", "use": ""}}  # in its name already: not twice
    assert words_of("arm_bolt", "bolt_m12x30", said, bolt)["title"] == "M12 x 30 arm bolt"
    bearing = {"kind": "bought", "vendor": "library", "library": {
        "generator": "bd_warehouse.bearing.SingleRowDeepGrooveBallBearing", "size": "M8-22-7",
        "params": {"bearing_type": "SKT"}, "family": "bearing_deep_groove", "options": {"seal": "2RS"}}}
    assert details_of(bearing) == "608-2RS, 8 × 22 × 7"  # bore × OD × width
    assert made_by(bearing) == "Catalog part"
    shaft = {"kind": "bought", "vendor": "library", "library": {
        "generator": "gusset.catalog.generators.Shaft", "size": "12", "params": {"length": 400}, "family": "shaft_round"}}
    assert details_of(shaft) == "12 mm × 400"
    assert words_of("axle", "axle_12x400", {}, shaft)["title"] == "Axle 12x400"  # its name has its sizes already
    tube = {"kind": "made", "process": "tube", "material": "6063-T52", "profile": "round", "size": 25.4, "wall": 3.175,
            "maker": "oshcut", "maker_name": "OSH Cut"}
    assert (details_of(tube), made_by(tube)) == ("Ø25.4 × 3.175 tube", "OSH Cut · 6063-T52")
    assert details_of({"kind": "made", "process": "sheet_metal", "thickness": 1.6}) == "1.6 mm sheet"
    assert details_of({"kind": "made", "process": "turned", "bar_diameter": 12}) == "Ø12 bar"
    assert details_of({"kind": "made", "process": "machined", "stock": [85, 65, 10]}) == "85 × 65 × 10 block"
    assert details_of({"kind": "made", "process": "printed"}) == ""
    step = {"kind": "bought", "vendor": "own", "spec": {"bbox": [20.0, 20.0, 4.0], "thread": "M5 clearance"}}
    assert (details_of(step), made_by(step)) == ("20 × 20 × 4", "Your own STEP")
    screw = {"kind": "bought", "vendor": "mcmaster", "part_number": "91290A123",
             "description": "Black-Oxide Alloy Steel Socket Head Screw, M6 x 1 mm Thread, 20 mm Long"}
    assert (details_of(screw), made_by(screw)) == ("M6 × 20", "McMaster-Carr 91290A123")
    assert made_by({"kind": "mock"}) == "Mock: source not decided" and details_of(None) == made_by(None) == ""


def test_a_part_without_words_is_named_by_its_description_never_its_part_number():
    bought = {"kind": "bought", "vendor": "mcmaster", "part_number": "91201A033",
              "description": 'Steel Oversized Washer, for 1/2" Screw Size, 0.531" ID, 1.000" OD'}
    # a mock locked down to it keeps its instance's name; the description says what it is
    assert words_of("pivot_washer", "washer_91201a033", {}, bought) == {
        "title": "Pivot washer", "use": 'Steel Oversized Washer, for 1/2" Screw Size, 0.531" ID, 1.000" OD',
        "by": "McMaster-Carr 91201A033", "name": "Pivot washer"}
    # nothing but part numbers: the description's first clause, the rest as its use
    assert words_of("mcm_91201a033", "mcm_91201a033", {}, bought) == {
        "title": "Steel Oversized Washer", "use": 'for 1/2" Screw Size, 0.531" ID, 1.000" OD',
        "by": "McMaster-Carr 91201A033", "name": "Steel Oversized Washer"}
    assert numbered("washer_91201a033") and numbered("mcm_6659k712_bushing") and numbered("91201A033")
    assert not any(numbered(n) for n in ("pivot_washer", "bearing_2", "shcs_m5x25", "bearing_6000", "stepper_nema_17x48"))
    # what the agent said wins; a bought part without a use says its vendor and part number
    said = {"washer_91201a033": {"title": "Pivot washer", "use": ""}}
    assert words_of("pivot_washer", "washer_91201a033", said, bought) == {
        "title": "Pivot washer", "use": "McMaster-Carr 91201A033", "by": "",
        "name": "Pivot washer"}  # said once
    assert described("a " + "very " * 20 + "long clause, and more")[0].endswith("very")
    assert len(described("a " + "very " * 20 + "long clause")[0]) <= 60
    assert words_of("plate", "base_plate", {}, {"kind": "made", "description": ""})["title"] == "Base plate"


def test_the_bubble_says_where_a_part_goes_or_what_it_replaces():
    datum = {"instance": "swingarmbracket", "kind": "frame", "label": "swingarmbracket · swingarm_pivot_axis"}
    assert target_words("Swingarm bracket", datum) == "Swingarm bracket: swingarm pivot axis"
    assert target_words("Base plate", {"kind": "face", "label": "base_plate · face 12 (plane)"}) == "Base plate"
    assert join_words("Base plate") == ("→ onto Base plate", "✓ Joined to Base plate")
    assert join_words("Base plate", "the Pivot washer mock") == (
        "→ in place of the Pivot washer mock", "✓ Replaced the Pivot washer mock")
    assert join_words("") == ("→ into place", "✓ In place")


def _angle(a, b):
    return math.degrees(math.acos(sum(x * y for x, y in zip(a, b, strict=True))))


def test_the_camera_looks_at_the_joint_face_isometrically_from_the_side_the_part_comes_from():
    iso = math.degrees(math.acos(1 / math.sqrt(3)))  # 54.7°: a cube's face in an isometric view
    # a wall facing +Y (a bushing going in along its axis): up the wall and across it, toward the camera's side
    eye, up = iso_view((0, 1, 0), eye_now=(1, -0.2, 0.5))
    assert math.isclose(_angle(eye, (0, 1, 0)), iso, abs_tol=0.01)
    assert eye[0] > 0 and eye[2] > 0 and up == (0.0, 0.0, 1.0)  # the camera's side (+X), from above, Z up
    assert math.isclose(_angle(eye, (1, 0, 0)), iso, abs_tol=0.01) and math.isclose(_angle(eye, (0, 0, 1)), iso,
                                                                                    abs_tol=0.01)
    eye, _ = iso_view((0, 1, 0), eye_now=(-1, 0, 0))
    assert eye[0] < 0  # the other side when the camera is there
    # a level face, the part coming from above: the iso elevation, the camera's heading kept
    eye, up = iso_view((0, 0, 1), eye_now=(0, -1, 1))
    assert math.isclose(_angle(eye, (0, 0, 1)), iso, abs_tol=0.01) and abs(eye[0]) < 1e-9 and eye[1] < 0
    # the part coming from below: seen from below, the face toward the eye
    eye, up = iso_view((0, 0, -0.5), eye_now=(0, 0, 1), up_now=(0, 1, 0))
    assert math.isclose(_angle(eye, (0, 0, -1)), iso, abs_tol=0.01) and up == (0.0, 0.0, 1.0)
    # any normal: the iso angle, a unit eye
    for n in ((1, 1, 0), (0.3, -0.2, 0.9), (-1, 0, 0.2)):
        eye, _ = iso_view(n, eye_now=(1, -1, 1))
        unit = tuple(x / math.hypot(*n) for x in n)
        assert math.isclose(math.hypot(*eye), 1.0) and math.isclose(_angle(eye, unit), iso, abs_tol=0.01)


def test_sight_points_fill_the_part_a_little_in_from_its_faces():
    pts = sight_points(((0, 0, 0), (10, 20, 30)))
    assert len(pts) == 27 and (1, 2, 3) in pts and (5, 10, 15) in pts and (9, 18, 27) in pts


def test_a_join_is_framed_as_close_as_leaves_half_the_part_in_view():
    """Asked for by Faraz on 2026-12-11: the view centres on the joint and zooms in no closer than leaves at least
    half the joined part in view."""
    from gusset.app.viewer import joint_view_share, smallest_scale

    # a 20 mm bolt shank straight down from its joint, 6 mm across, in a square view
    across, upward = [-3, 3, -3, 3], [0, 0, -20, -20]
    share_at = joint_view_share(across, upward, 1.0, 1.0)
    assert share_at(40) == 1.0 and share_at(20) == 0.5 and share_at(0.001) < 0.01
    scale = smallest_scale(share_at, 0.6, across, upward, 1.0, 1.0)
    assert math.isclose(scale, 24, rel_tol=1e-3)  # half the view's height is 12 mm: 60 % of the shank
    assert share_at(scale) >= 0.6 > share_at(0.98 * scale)
    # a part all on one side of the joint still shows: the view only grows to see enough of it
    far = joint_view_share([50, 60], [50, 60], 1.5, 0.84)
    scale = smallest_scale(far, 0.6, [50, 60], [50, 60], 1.5, 0.84)
    assert far(scale) >= 0.6 and math.isfinite(scale)


def test_a_bubble_line_too_long_is_cut_short():
    from gusset.app.diff_callouts import _width
    from gusset.app.incoming import elided

    assert elided("Arm bolt", 13, 500) == "Arm bolt"
    cut = elided("closes the old axle hole in the swing arm's end", 12, 120)
    assert cut.endswith("…") and _width(cut, 12) <= 120 and cut.startswith("closes")
    assert elided("Arm bolt", 13, 2) == ""

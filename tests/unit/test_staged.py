"""Joining camera, approach directions and sizes displayed in Diff."""

import math

from gusset.app.diff_view import details_of, made_by
from gusset.app.flyin import approach, iso_view, sight_points


def test_a_part_comes_in_along_its_joints_axis_from_outside():
    rest = ((-50.0, -50.0, -10.0), (50.0, 50.0, 0.0))  # a plate
    final = ((-5.0, -5.0, 0.0), (5.0, 5.0, 10.0))  # a block on top of it
    move = approach(final, (0, 0, -1), rest)  # the face's axis either way: it comes from above, away from the plate
    assert move[2] > 0 and math.isclose(move[0], 0) and math.isclose(move[1], 0)
    assert move[2] >= 1.2 * math.dist(*final) - 1e-9
    side = approach(((60.0, -5.0, -5.0), (70.0, 5.0, 5.0)), None, rest)  # no axis: straight out from the assembly
    assert side[0] > 0 and abs(side[1]) < 1e-9
    assert approach(final, None, None)[2] > 0  # nothing else: from above


def test_a_parts_sizes_join_its_name_and_its_maker_or_vendor_is_said():
    """Asked for by Faraz on 2026-12-10: "numerical part details too (m6, length, bore, etc) as part of its name. And
    the vendor or maker of the part"."""
    bolt = {"kind": "bought", "vendor": "library", "library": {
        "generator": "bd_warehouse.fastener.HexHeadScrew", "size": "M12-1.75",
        "params": {"length": 30, "fastener_type": "iso4017"}, "order_as": {"vendor": "mcmaster"}}}
    assert details_of(bolt) == "M12 × 30"
    bearing = {"kind": "bought", "vendor": "library", "library": {
        "generator": "bd_warehouse.bearing.SingleRowDeepGrooveBallBearing", "size": "M8-22-7",
        "params": {"bearing_type": "SKT"}, "family": "bearing_deep_groove", "options": {"seal": "2RS"}}}
    assert details_of(bearing) == "608-2RS, 8 × 22 × 7"  # bore × OD × width
    assert made_by(bearing) == "Catalog part"
    shaft = {"kind": "bought", "vendor": "library", "library": {
        "generator": "gusset.catalog.generators.Shaft", "size": "12", "params": {"length": 400}, "family": "shaft_round"}}
    assert details_of(shaft) == "12 mm × 400"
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

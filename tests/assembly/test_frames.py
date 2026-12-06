"""Frames inferred from faces and edges, re-finding by signature, and the screw seat."""

import pytest
from build123d import Align, Box, Cylinder, Pos, Sphere
from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE

from gusset.assembly.frames import edge_frame, face_frame, find, seat_frame, signature
from gusset.geometry import indexed_map


@pytest.fixture(scope="module")
def block():
    """40 x 30 x 10 block (z 0..10) with a 6 mm through hole at (10, 5) and a ball on top."""
    shape = Box(40, 30, 10, align=(Align.CENTER, Align.CENTER, Align.MIN)) - Pos(10, 5, 0) * Cylinder(
        3, 10, align=(Align.CENTER, Align.CENTER, Align.MIN))
    shape = shape + Pos(-10, 0, 10) * Sphere(4)
    return shape.wrapped


def _faces(shape, kind):
    m = indexed_map(shape, TopAbs_FACE)
    return [(i, m.FindKey(i)) for i in range(1, m.Extent() + 1) if signature(m.FindKey(i), "face")["type"] == kind]


def test_plane_frame_points_out_of_the_material(block):
    for _i, f in _faces(block, "plane"):
        fr = face_frame(f)
        sig = signature(f, "face")
        assert fr["kind"] == "plane" and fr["z"] == pytest.approx(sig["normal"], abs=1e-9)
    top = next(f for _i, f in _faces(block, "plane") if signature(f, "face")["center"][2] == pytest.approx(10))
    fr = face_frame(top, at=(1, 2, 50))  # a point projects onto the plane
    assert fr["origin"] == pytest.approx([1, 2, 10]) and fr["z"] == pytest.approx([0, 0, 1])


def test_cylinder_frame_is_an_axis_at_start_mid_end(block):
    (_i, hole), = _faces(block, "cylinder")
    for at, z in ((None, 0), ("start", 0), ("mid", 5), ("end", 10)):
        fr = face_frame(hole, at)
        assert fr["kind"] == "axis" and fr["z"] == pytest.approx([0, 0, 1])  # signed toward +Z
        assert fr["origin"] == pytest.approx([10, 5, z])
    assert face_frame(hole, (0, 0, 3))["origin"] == pytest.approx([10, 5, 3])


def test_sphere_gives_its_centre(block):
    (_i, ball), = _faces(block, "sphere")
    fr = face_frame(ball)
    assert fr["kind"] == "point" and fr["origin"] == pytest.approx([-10, 0, 10])


def test_edges_give_axes(block):
    m = indexed_map(block, TopAbs_EDGE)
    sigs = {i: signature(m.FindKey(i), "edge") for i in range(1, m.Extent() + 1)}
    circle = next(i for i, s in sigs.items() if s["type"] == "circle" and s.get("radius") == pytest.approx(3))
    fr = edge_frame(m.FindKey(circle))
    assert fr["kind"] == "axis" and fr["origin"][:2] == pytest.approx([10, 5]) and fr["z"] == pytest.approx([0, 0, 1])
    line = next(i for i, s in sigs.items() if s["type"] == "line" and s["length"] == pytest.approx(40))
    fr = edge_frame(m.FindKey(line), "mid")
    assert fr["z"] == pytest.approx([1, 0, 0]) and fr["origin"][0] == pytest.approx(0)


def test_find_by_signature(block):
    (i, hole), = _faces(block, "cylinder")
    sig = signature(hole, "face")
    assert find(block, "face", i, sig)["status"] == "ok"
    wrong = 1 if i != 1 else 2
    got = find(block, "face", wrong, sig)
    assert got["status"] == "renumbered" and got["index"] == i
    moved = dict(sig, center=[sig["center"][0] + 2, sig["center"][1], sig["center"][2]])
    got = find(block, "face", wrong, moved)
    assert got["status"] == "moved" and got["index"] == i and got["distance"] == pytest.approx(2)
    gone = dict(sig, radius=7.5)
    assert find(block, "face", i, gone)["status"] == "lost"
    assert find(block, "face", 999, {})["status"] == "lost"


def test_find_takes_the_nearest_of_several_alike():
    """Two bores of one size: a reference to one that moved (or whose centre a new cut shifted) finds it when it is by
    far the nearest; halfway between them it is lost."""
    from build123d import Box, Cylinder, Pos

    shape = (Box(100, 20, 10) - Pos(-30, 0, 0) * Cylinder(3, 10) - Pos(30, 0, 0) * Cylinder(3, 10)).wrapped
    holes = _faces(shape, "cylinder")
    assert len(holes) == 2
    (i, a), (j, b) = sorted(holes, key=lambda h: signature(h[1], "face")["center"][0])
    sig = signature(a, "face")
    near = dict(sig, center=[sig["center"][0] - 10, sig["center"][1], sig["center"][2]])
    got = find(shape, "face", 999, near)
    assert got["status"] == "moved" and got["index"] == i and got["distance"] == pytest.approx(10)
    half = dict(sig, center=[0.0, sig["center"][1], sig["center"][2]])
    got = find(shape, "face", 999, half)
    assert got["status"] == "lost" and {c["index"] for c in got["candidates"]} == {i, j}


def test_seat_frame_sits_on_the_hole_end(block):
    (_i, hole), = _faces(block, "cylinder")
    fr, seat = seat_frame(block, hole, "face")
    assert seat is not None and fr["kind"] == "plane"
    assert fr["origin"] == pytest.approx([10, 5, 10]) and fr["z"] == pytest.approx([0, 0, 1])
    bottom = next(f for _i, f in _faces(block, "plane") if signature(f, "face")["center"][2] == pytest.approx(0))
    fr, _ = seat_frame(block, hole, "face", bottom)
    assert fr["origin"] == pytest.approx([10, 5, 0]) and fr["z"] == pytest.approx([0, 0, -1])

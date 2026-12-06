"""Mark up's highlighter geometry (no OpenGL): the pixels a stroke picks, the smoothing, and the stroke's band."""

import math

import pytest

from gusset.app.markup import sample_points, smooth, stroke_triangles


def _area(tri):
    (ax, ay), (bx, by), (cx, cy) = tri
    return abs((bx - ax) * (cy - ay) - (cx - ax) * (by - ay)) / 2


def test_sample_points_follow_the_stroke_from_its_start_to_its_end():
    mark = {"kind": "highlight", "points": [[float(x), 50.0] for x in range(0, 101)]}
    pts = sample_points(mark, step=10)
    assert pts[0] == (0, 50) and pts[-1] == (100, 50)
    assert [x for x, _ in pts] == list(range(0, 101, 10))
    assert sample_points({"kind": "highlight", "points": [[5.0, 6.0]]}) == [(5, 6)]


def test_smooth_keeps_the_ends_and_rounds_the_corner():
    pts = [(0.0, 0.0), (10.0, 0.0), (10.0, 10.0)]
    out = smooth(pts, passes=2)
    assert out[0] == pts[0] and out[-1] == pts[-1] and len(out) > len(pts)
    assert (10.0, 0.0) not in out  # the corner is cut


def test_a_straight_stroke_is_one_band_of_its_width_without_overlaps():
    tris = stroke_triangles([(0.0, 0.0), (50.0, 0.0), (100.0, 0.0)], half=8.0)
    assert len(tris) == 4
    assert sum(_area(t) for t in tris) == 100 * 16  # laid once: no ink twice at the joins
    ys = sorted({round(y, 6) for t in tris for _, y in t})
    assert ys == [-8.0, 8.0]


def test_a_turn_keeps_the_width_with_a_mitre():
    tris = stroke_triangles([(0.0, 0.0), (50.0, 0.0), (50.0, 50.0)], half=5.0)
    corner = {p for t in tris for p in t if math.hypot(p[0] - 50, p[1]) < 10}
    assert len(corner) == 2  # the mitre's two points: inner and outer
    assert all(math.hypot(x - 50, y) == pytest.approx(5 * math.sqrt(2)) for x, y in corner)
    assert all(_area(t) > 0 for t in tris)


def test_a_dot_is_a_square():
    tris = stroke_triangles([(10.0, 10.0), (10.2, 10.1)], half=4.0)
    assert len(tris) == 2 and sum(_area(t) for t in tris) == 64

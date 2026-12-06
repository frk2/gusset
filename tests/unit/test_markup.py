"""Mark up's pen geometry (no OpenGL): the pixels a mark picks, the smoothing, the pen's line and what makes a loop."""

import math

import pytest

from gusset.app.markup import inside_points, is_loop, sample_points, smooth, stroke_triangles


def _area(tri):
    (ax, ay), (bx, by), (cx, cy) = tri
    return abs((bx - ax) * (cy - ay) - (cx - ax) * (by - ay)) / 2


def _circle(cx, cy, r, turn=1.0, n=40):
    return [(cx + r * math.cos(2 * math.pi * turn * i / n), cy + r * math.sin(2 * math.pi * turn * i / n))
            for i in range(n + 1)]


def _covers(tris, x, y):
    def sign(p, q, r):
        return (p[0] - r[0]) * (q[1] - r[1]) - (q[0] - r[0]) * (p[1] - r[1])

    for a, b, c in tris:
        d1, d2, d3 = sign((x, y), a, b), sign((x, y), b, c), sign((x, y), c, a)
        if not ((d1 < 0 or d2 < 0 or d3 < 0) and (d1 > 0 or d2 > 0 or d3 > 0)):
            return True
    return False


def test_sample_points_follow_the_line_from_its_start_to_its_end():
    mark = {"kind": "pen", "points": [[float(x), 50.0] for x in range(0, 101)]}
    pts = sample_points(mark, step=10)
    assert pts[0] == (0, 50) and pts[-1] == (100, 50)
    assert [x for x, _ in pts] == list(range(0, 101, 10))
    assert sample_points({"kind": "pen", "points": [[5.0, 6.0]]}) == [(5, 6)]


def test_smooth_keeps_the_ends_and_rounds_the_corner():
    pts = [(0.0, 0.0), (10.0, 0.0), (10.0, 10.0)]
    out = smooth(pts, passes=2)
    assert out[0] == pts[0] and out[-1] == pts[-1] and len(out) > len(pts)
    assert (10.0, 0.0) not in out  # the corner is cut


def test_a_pen_line_has_its_width_and_round_ends():
    tris = stroke_triangles([(0.0, 0.0), (50.0, 0.0), (100.0, 0.0)], half=1.5)
    assert all(_area(t) > 0 for t in tris)
    assert _covers(tris, 25, 1.4) and _covers(tris, 75, -1.4) and not _covers(tris, 50, 1.6)  # 3 px wide
    assert _covers(tris, -1.0, 0.5) and not _covers(tris, -1.4, 1.4)  # a round end, not a square one
    xs = [x for t in tris for x, _ in t]
    assert min(xs) == pytest.approx(-1.5) and max(xs) == pytest.approx(101.5)


def test_a_sharp_turn_keeps_the_width():
    tris = stroke_triangles([(0.0, 0.0), (50.0, 0.0), (0.0, 1.0)], half=1.5)  # back on itself
    assert _covers(tris, 51.2, 0.3)  # the tip is round and full width, not cut off by a mitre
    assert not _covers(tris, 53.0, 0.0)


def test_a_dot_is_a_round_dot():
    tris = stroke_triangles([(10.0, 10.0), (10.2, 10.1)], half=2.0)
    assert sum(_area(t) for t in tris) == pytest.approx(math.pi * 4, rel=0.1)


def test_a_circle_drawn_around_something_is_a_loop():
    assert is_loop(_circle(100, 100, 40))
    assert is_loop(_circle(100, 100, 40, turn=1.1))  # past its start
    assert is_loop(_circle(100, 100, 40, turn=0.92))  # a little short of it
    assert is_loop([(0, 0), (80, 0), (80, 50), (0, 50), (2, 3)])  # a box


def test_a_line_a_scribble_or_a_tiny_circle_is_not_a_loop():
    assert not is_loop([(float(x), 0.0) for x in range(100)])
    assert not is_loop(_circle(100, 100, 40, turn=0.5))  # an arc
    assert not is_loop([(0, 0), (100, 2), (0, 4), (100, 6), (0, 8), (3, 1)])  # a zigzag along a line
    assert not is_loop([(0, 0), (50, 0), (50, 50), (50, 0), (2, 1)])  # there and back: no area
    assert not is_loop(_circle(100, 100, 6))  # smaller than a loop
    assert is_loop(_circle(100, 100, 12), scale=0.5) and not is_loop(_circle(100, 100, 12), scale=2.0)


def test_a_loop_picks_inside_it_first_from_its_middle():
    ring = _circle(200, 150, 50)
    mark = {"kind": "loop", "points": [list(p) for p in ring]}
    pts = sample_points(mark, step=10)
    inside = inside_points(ring, step=10)
    assert pts[:len(inside)] == inside and len(inside) > 20
    assert inside[0] == (200, 150)  # what the loop is drawn around comes first
    assert all(math.hypot(x - 200, y - 150) <= 50 for x, y in inside)
    d = [math.hypot(x - 200, y - 150) for x, y in inside]
    assert d == sorted(d)
    assert pts[len(inside)] == (250, 150)  # then the line, from its start
    # a big loop picks a bounded number of pixels inside it
    assert len(inside_points(_circle(500, 500, 400), step=10)) <= 200
    # a pen line picks only along itself
    assert sample_points({"kind": "pen", "points": mark["points"]}, step=10)[0] == (250, 150)


def test_regions_are_numbered_in_drawing_order():
    from gusset.app.markup import MarkupOverlay

    overlay = MarkupOverlay(manager=None)
    assert overlay.next_label() == "1"
    overlay.marks = [{"label": "1"}, {"label": "2"}]
    assert overlay.next_label() == "3" and overlay.labels() == ["1", "2"]
    overlay.marks.pop()  # Undo: the next region takes the number again
    assert overlay.next_label() == "2"


def test_the_agent_reads_regions_by_number():
    from gusset.agent.prompt import compose_feedback
    from gusset.app.agent_panel import markup_label

    assert markup_label(["1"]) == "Markup region 1" and markup_label(["1", "2"]) == "Markup regions 1, 2"
    ref = {"component": "bracket", "topology": "face", "index": 8, "point": [0.0, 1.0, 2.0]}
    msg = compose_feedback({"note": "Make 2 bigger", "marks": [
        {"label": "1", "kind": "pen", "refs": [ref], "note": ""},
        {"label": "2", "kind": "loop", "refs": []},
    ]}, None)
    assert msg.startswith("Look at what I marked on the view. Make 2 bigger")
    assert 'Region 1 (pen) -> [{"component": "bracket"' in msg
    assert "Region 2 (loop) -> nothing of the model under it" in msg
    old = compose_feedback({"note": "", "marks": [{"label": "A", "kind": "circle", "note": "here", "refs": []}]}, None)
    assert 'A (circle): "here" -> nothing' in old  # an older task's lettered mark with its own note

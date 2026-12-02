"""Change labels are laid out in viewport pixels, even when features share a projected point."""

from itertools import combinations

from PySide6.QtCore import QPointF, QRectF

from gusset.app.diff_callouts import Balloon, _width, place_balloons, wrap_caption
from gusset.versions import version_spec


def test_crowded_balloons_move_clear_of_other_labels_anchors_and_the_view_cube():
    viewport = QRectF(0, 0, 420, 250)
    cube = QRectF(280, 0, 140, 140)
    anchors = [(QPointF(235, 65), QPointF(200, 80)), (QPointF(235, 65),), (QPointF(240, 67),), (QPointF(10, 12),)]
    boxes = place_balloons(anchors, [(150, 65), (131, 24), (160, 40), (120, 24)], viewport, cube, 1.0)
    for points, box in zip(anchors, boxes, strict=True):
        assert box is not None
        assert viewport.contains(box) and not cube.intersects(box)
        assert not any(box.contains(anchor) for group in anchors for anchor in group)
        balloon = Balloon(("Change",), points, box)
        assert all(box.contains(balloon.tail(point)) for point in points)
    assert all(not a.intersects(b) for a, b in combinations(boxes, 2))


def test_caption_wrap_preserves_dimensions_and_long_identifiers():
    caption = "2 · Added 4 socket heads Ø3.4 through the bracket"
    lines = wrap_caption(caption, 14, 110)
    assert len(lines) > 1 and " ".join(lines) == caption
    assert all(_width(line, 14) <= 110 for line in lines)
    identifier = "hex_head_socket_cap_screw_4762_stainless_m3x5"
    lines = wrap_caption(identifier, 14, 95)
    assert len(lines) > 1 and "".join(lines) == identifier
    assert all(_width(line, 14) <= 95 for line in lines)


def test_version_diff_labels_a_measured_pattern_once():
    spec = version_spec({"groups": [{"text": "hole Ø3 → Ø4 ×2", "points": [[0, 0, 0], [0, 10, 0]]}]})
    assert spec["captions"]
    assert [(p["label"], p["text"], p["point"]) for p in spec["pins"]] == [
        ("1", "hole Ø3 → Ø4 ×2", [0, 0, 0])]
    assert spec["pins"][0]["points"] == [[0, 0, 0], [0, 10, 0]]

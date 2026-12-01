"""Change labels are laid out in viewport pixels, even when features share a projected point."""

from itertools import combinations

from PySide6.QtCore import QPointF, QRectF

from gusset.app.diff_callouts import Balloon, place_balloons
from gusset.versions import version_spec


def test_crowded_balloons_move_clear_of_other_labels_anchors_and_the_view_cube():
    viewport = QRectF(0, 0, 420, 250)
    cube = QRectF(280, 0, 140, 140)
    anchors = [QPointF(235, 65), QPointF(235, 65), QPointF(240, 67), QPointF(10, 12)]
    boxes = place_balloons(anchors, [150, 131, 160, 120], 24, viewport, cube, 1.0)
    for point, box in zip(anchors, boxes, strict=True):
        assert box is not None
        assert viewport.contains(box) and not cube.intersects(box)
        assert not any(box.contains(anchor) for anchor in anchors)
        balloon = Balloon("Change", point, box)
        assert box.contains(balloon.tail()) and balloon.anchor == point
    assert all(not a.intersects(b) for a, b in combinations(boxes, 2))
    assert (Balloon("Change", anchors[1], boxes[1]).tail() - anchors[1]).manhattanLength() > 24


def test_version_diff_labels_a_measured_pattern_once():
    spec = version_spec({"groups": [{"text": "hole Ø3 → Ø4 ×2", "points": [[0, 0, 0], [0, 10, 0]]}]})
    assert spec["captions"]
    assert [(p["label"], p["text"], p["point"]) for p in spec["pins"]] == [
        ("1", "hole Ø3 → Ø4 ×2", [0, 0, 0])]

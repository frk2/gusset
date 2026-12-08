"""Datums, references, dimensions, constraints and joints in the selection: their chips' text, and the screen
distance that finds one under the cursor."""

import pytest

from gusset import topology
from gusset.app.annotations import segment_distance


def test_chip_labels_name_what_is_selected():
    assert topology.label({"component": "", "topology": "dimension", "name": "pivot_to_axle",
                           "text": "420.0"}) == "dimension pivot_to_axle (420.0)"
    assert topology.label({"component": "", "topology": "constraint", "name": "axle_parallel"}) == (
        "constraint axle_parallel")
    assert topology.label({"component": "", "topology": "reference", "name": "point_1"}) == "reference point_1"
    assert topology.label({"component": "", "topology": "reference", "name": "origin", "builtin": True}) == "Origin"
    assert topology.label({"component": "", "topology": "reference", "name": "top", "builtin": True}) == "Top plane"
    assert topology.label({"component": "", "topology": "reference", "name": "line_1", "at": "end"}) == "line_1 end"
    assert topology.label({"component": "", "topology": "joint", "name": "axle_spin",
                           "type": "revolute"}) == "joint axle_spin (revolute)"
    assert topology.label({"component": "swingarm", "topology": "datum", "name": "pivot"}) == "swingarm · pivot"


@pytest.mark.parametrize(("p", "d"), [((5, 3), 3.0), ((-4, 3), 5.0), ((14, -3), 5.0), ((5, 0), 0.0)])
def test_segment_distance(p, d):
    assert segment_distance((0, 0), (10, 0), p) == pytest.approx(d)


def test_segment_distance_of_a_point():
    assert segment_distance((2, 2), (2, 2), (5, 6)) == pytest.approx(5.0)

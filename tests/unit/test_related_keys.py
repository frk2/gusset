"""What relates to a component (``app/annotations.related_keys``): its datums, the references placed on it, the
dimensions and constraints with an end on it (or on a reference placed on it), and what those tie it to."""

from gusset.app.annotations import related_keys

ANN = {
    "datums": [{"instance": "arm", "name": "pivot"}, {"instance": "arm", "name": "axle"},
               {"instance": "frame", "name": "seat"}],
    "references": [
        {"name": "plane_1", "on": "front"},  # on a primary plane: nobody's
        {"name": "face_plane", "on": {"instance": "axle", "kind": "face", "index": 3}},
        {"name": "line_1", "on": "top", "chain": ["line_1"]},
    ],
    "dimensions": [
        {"name": "pivot_to_axle", "targets": [{"instance": "arm", "kind": "frame", "name": "pivot"},
                                              {"instance": "arm", "kind": "frame", "name": "axle"}]},
        {"name": "plane_gap", "targets": [{"instance": "", "kind": "reference", "name": "face_plane"},
                                          {"instance": "", "kind": "reference", "name": "top"}]},
        {"name": "broken"},  # an error: no targets
    ],
    "constraints": [
        {"name": "on_axis", "targets": [{"instance": "arm", "kind": "frame", "name": "axle"},
                                        {"instance": "axle", "kind": "frame", "name": "axis"}]},
        {"name": "line_par", "targets": [{"instance": "", "kind": "reference", "name": "line_1", "at": "end"},
                                         {"instance": "frame", "kind": "frame", "name": "seat"}]},
        {"name": "face_flush", "targets": [{"instance": "axle", "kind": "face", "index": 2},
                                           {"instance": "", "kind": "reference", "name": "plane_1"}]},
    ],
}


def test_a_component_with_datums_relates_its_dimensions_and_constraints():
    assert related_keys(ANN, ["arm"]) == ["datum:arm/axle", "datum:arm/pivot", "dimension:pivot_to_axle",
                                          "constraint:on_axis"]


def test_the_other_end_and_a_reference_on_the_component_relate_too():
    # the axle: the reference on its face, what measures to that reference (and its other end, the Top plane), the
    # constraint to its own frame and the arm's datum at its other end, and the reference plane its face is flush with
    assert related_keys(ANN, ["axle"]) == ["reference:face_plane", "dimension:plane_gap", "reference:top",
                                           "constraint:on_axis", "datum:arm/axle", "constraint:face_flush",
                                           "reference:plane_1"]


def test_a_line_end_relates_its_line():
    assert related_keys(ANN, ["frame"]) == ["datum:frame/seat", "constraint:line_par", "reference:line_1"]


def test_nothing_selected_or_no_assembly_relates_nothing():
    assert related_keys(ANN, []) == []
    assert related_keys(None, ["arm"]) == []
    assert related_keys(ANN, ["unknown"]) == []

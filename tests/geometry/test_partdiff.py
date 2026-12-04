"""The part diff (gusset.partdiff): regions of added and removed material, round features matched between two
builds, change groups, and the agent's notes matched to them (the "Unexplained" check)."""

import pytest

from gusset import partdiff
from gusset.geometry import metrics, read_brep, write_brep


def _brep(shape, path):
    write_brep(shape.wrapped, path)
    return str(path)


@pytest.fixture
def plates(tmp_path):
    from build123d import Box, Cylinder, Pos

    plate = Box(40, 30, 5)
    before = plate - Pos(10, 0, 0) * Cylinder(3, 5) - Pos(-10, 0, 0) * Cylinder(3, 5)
    after = plate - Pos(10, 0, 0) * Cylinder(4, 5) - Pos(-10, 0, 0) * Cylinder(4, 5) + Pos(0, 0, 5) * Box(4, 4, 5)
    moved = plate - Pos(12, 0, 0) * Cylinder(3, 5) - Pos(-10, 0, 0) * Cylinder(3, 5)
    return {k: _brep(v, tmp_path / f"{k}.brep") for k, v in
            {"before": before, "after": after, "moved": moved}.items()}


def test_regions_features_and_groups(plates, tmp_path):
    d = partdiff.diff_breps(plates["before"], plates["after"], str(tmp_path), "x-")
    (holes,) = d["features"]
    assert holes["change"] == "diameter" and (holes["from"], holes["to"], holes["count"]) == (6.0, 8.0, 2)
    assert holes["text"] == "hole Ø6 → Ø8 ×2"
    assert sorted(tuple(p) for p in holes["at"]) == [(-10.0, 0.0, 0.0), (10.0, 0.0, 0.0)]
    kinds = sorted(r["kind"] for r in d["regions"])
    assert kinds == ["added", "removed", "removed"]
    ring = 3.14159265 * (4 ** 2 - 3 ** 2) * 5
    assert sum(r["volume"] for r in d["regions"] if r["kind"] == "removed") == pytest.approx(2 * ring, rel=1e-3)
    boss = next(r for r in d["regions"] if r["kind"] == "added")
    assert boss["volume"] == pytest.approx(80.0, rel=1e-6) and boss["centroid"] == pytest.approx([0, 0, 5])
    g_holes, g_boss = d["groups"]
    assert g_holes["text"] == "hole Ø6 → Ø8 ×2" and len(g_holes["regions"]) == 2 and g_holes["kind"] == "removed"
    assert g_boss["text"] == "+80 mm³ added" and g_boss["kind"] == "added"
    assert (tmp_path / "x-added.brep").is_file() and (tmp_path / "x-removed.brep").is_file()


def test_same_build_has_no_changes_and_moves_are_named(plates):
    same = partdiff.diff_breps(plates["before"], plates["before"])
    assert same["regions"] == [] and same["groups"] == [] and same["features"] == []
    moved = partdiff.diff_breps(plates["before"], plates["moved"])
    (f,) = moved["features"]
    assert f["change"] == "moved" and f["by"] == 2.0 and f["text"] == "hole Ø6 moved 2 mm"
    (g,) = moved["groups"]  # the crescent added and the crescent removed are one change
    assert g["kind"] == "mixed" and len(g["regions"]) == 2


@pytest.mark.parametrize("width", [0.03, 0.6], ids=["below-absolute-cutoff", "below-relative-cutoff"])
def test_small_additions_and_removals_are_kept(tmp_path, width):
    from build123d import Box, Pos

    plate = Box(50, 40, 20)
    before = _brep(plate, tmp_path / "before.brep")
    # Equal volumes on opposite sides: the net volume is unchanged.
    added = Pos(10, 0, 10) * Box(width, width, 2)
    removed = Pos(-10, 0, 10) * Box(width, width, 2)
    after = _brep(plate + added - removed, tmp_path / "after.brep")
    delta = partdiff.diff_breps(before, after, str(tmp_path))
    volumes = {r["kind"]: r["volume"] for r in delta["regions"]}
    assert len(delta["regions"]) == len(delta["groups"]) == 2
    for kind, sign in (("added", "+"), ("removed", "−")):
        assert volumes[kind] == pytest.approx(width**2)
        rendered = metrics(read_brep(delta[kind]))
        assert rendered["solids"] == 1 and rendered["volume"] == pytest.approx(width**2)
        group, = (g for g in delta["groups"] if g["kind"] == kind)
        assert group["text"].startswith(sign) and group["volume"] == pytest.approx(width**2)
        assert not group["text"].startswith(f"{sign}0 mm³")
        assert partdiff.compact(delta)[f"{kind}_mm3"] > 0


def test_bends_are_not_holes(kernel, demo_project):
    """A sheet part's bends are part-cylinders, not features; its holes are."""
    items = {i["name"]: i for i in kernel.build(demo_project, motion=False)["items"]}

    feats = partdiff.features(read_brep(items["bracket"]["brep"]))
    assert sorted(f["d"] for f in feats) == [5.5, 5.5, 8.5]
    assert all(f["kind"] == "hole" for f in feats)


def test_new_and_deleted_parts(plates):
    d = partdiff.diff_breps(None, plates["after"])
    assert [g["text"] for g in d["groups"]] == ["new part"] and d["groups"][0]["kind"] == "added"
    d = partdiff.diff_breps(plates["before"], None)
    assert [g["text"] for g in d["groups"]] == ["part removed"]


def test_notes_match_changes_and_the_rest_is_unexplained(plates):
    d = partdiff.diff_breps(plates["before"], plates["after"])
    groups, regs = d["groups"], d["regions"]
    # a note that names the holes' sizes takes the holes; the boss is unexplained
    m = partdiff.match_notes(groups, regs, [{"what": "Holes Ø6 -> Ø8 for M8"}])
    assert m == {"notes": ["G1"], "unexplained": ["G2"], "no_change": [], "points": [None], "also": {}}
    # a located note takes the change at its point; one far from any change found nothing
    m = partdiff.match_notes(groups, regs, [{"what": "boss", "where": [0, 0, 7]}, {"what": "x", "where": [90, 0, 0]}])
    assert m["notes"] == ["G2", None] and m["no_change"] == [1] and m["unexplained"] == ["G1"]
    # a face of the after build locates a note too
    m = partdiff.match_notes(groups, regs, [{"what": "y", "where": "face/3"}], faces={"3": [10, 0, 0]})
    assert m["notes"] == ["G1"] and m["points"] == [[10, 0, 0]]
    # vague notes take the largest changes left, one each
    m = partdiff.match_notes(groups, regs, [{"what": "tidied up"}, {"what": "and more"}])
    assert sorted(m["notes"]) == ["G1", "G2"] and m["unexplained"] == []
    assert partdiff.where_faces({"topology": "face", "index": 12}) == [12] and partdiff.where_faces("a/face/4") == [4]


def test_compact_form_for_tools(plates):
    c = partdiff.compact(partdiff.diff_breps(plates["before"], plates["after"]))
    assert [x["change"] for x in c["changes"]] == ["hole Ø6 → Ø8 ×2", "+80 mm³ added"]
    assert c["added_mm3"] == pytest.approx(80.0) and c["regions"] == 3

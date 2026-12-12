"""Interference is OCCT's exact Common: Gusset's OCCT build, exact fits and contacts, reused pair results."""

import math
import os
import platform
import sys
from importlib import metadata

import pytest
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
from OCP.gp import gp_Pnt
from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE

from gusset.assembly import Assembly, origin
from gusset.assembly import solve as solver
from gusset.geometry import indexed_map
from tests.assembly.cases import coped_tube_pair, flush_contact_pair, half_cope_and_cylinder, rotated_exact_fit_pair

# Linux x86_64, Windows and Intel macOS get OCCT 8.0.1 with the Boolean fixes (pyproject.toml); Apple silicon keeps
# PyPI's build.
PATCHED = not (sys.platform == "darwin" and platform.machine() == "arm64")


def _sources(a, b):
    return solver.sources_from({name: ({"ok": True, "kind": "part"}, s, {})
                                for name, s in (("a", a), ("b", b))})


def _assembly():
    asm = Assembly("interference")
    asm.add("a", ground=True)
    asm.add("b")
    return asm


def test_coped_tube_overlap():
    """Do not rely on the unpatched Boolean missing on a particular OCCT build."""
    assert solver.overlap(*coped_tube_pair())["volume"] > 200


@pytest.mark.skipif(not PATCHED, reason="no OCCT build with the Boolean fixes for Apple silicon yet")
def test_gusset_occt_build_has_the_boolean_fix():
    assert "+frk2." in metadata.version("cadquery-ocp-novtk")


@pytest.mark.skipif(not PATCHED, reason="no OCCT build with the Boolean fixes for Apple silicon yet")
def test_section_curve_ending_on_a_cope_boundary_is_kept():
    """OCCT's GTest for the fix (BOPAlgo_PaveFillerTest.SectionCurveEndingOnBoundaryEdgeWithinTolerance): a ruled
    spline tube cope against a cylinder. PyPI's OCCT 8.0.1 loses the crossing section curve (one section edge, the
    cope face not split), which made Common miss a real cope overlap."""
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Section, BRepAlgoAPI_Splitter
    from OCP.BRepCheck import BRepCheck_Analyzer
    from OCP.collections import List_TopoDS_Shape

    cope, cylinder = half_cope_and_cylinder()
    assert BRepCheck_Analyzer(cope).IsValid()
    section = BRepAlgoAPI_Section(cope, cylinder, False)
    section.Approximation(True)
    section.ComputePCurveOn1(True)
    section.ComputePCurveOn2(True)
    section.Build()
    assert section.IsDone() and indexed_map(section.Shape(), TopAbs_EDGE).Extent() >= 2
    arguments, tools = List_TopoDS_Shape(), List_TopoDS_Shape()
    arguments.Append(cope)
    tools.Append(cylinder)
    splitter = BRepAlgoAPI_Splitter()
    splitter.SetArguments(arguments)
    splitter.SetTools(tools)
    splitter.Build()
    assert indexed_map(splitter.Shape(), TopAbs_FACE).Extent() == 2
    assert BRepCheck_Analyzer(splitter.Shape()).IsValid()


def test_flush_contact_is_not_overlap():
    assert solver.overlap(*flush_contact_pair()) is None


def test_rotated_exact_fit_is_not_overlap():
    assert solver.overlap(*rotated_exact_fit_pair()) is None


def test_shallow_real_overlap_is_found_with_faces():
    # a 0.03 mm radial interference of a pin in a bore
    hit = solver.overlap(*rotated_exact_fit_pair(bore_radius=4.97))
    expected = math.pi * (5.0**2 - 4.97**2) * 20  # the bore is 20 mm deep
    assert hit["volume"] == pytest.approx(expected, rel=0.01)
    assert hit["faces_a"] and hit["faces_b"] and hit["shape"] is not None


def test_exact_overlap_keeps_face_history():
    a = BRepPrimAPI_MakeBox(4, 4, 4).Shape()
    b = BRepPrimAPI_MakeBox(gp_Pnt(2, 0, 0), 4, 4, 4).Shape()
    hit = solver.overlap(a, b)
    assert hit["volume"] == pytest.approx(32)
    assert hit["shape"] is not None and hit["faces_a"] and hit["faces_b"]


def test_static_and_motion_findings_are_exact():
    asm = _assembly()
    asm.linear("slide", origin("a"), origin("b"), limits=(0, 6))
    a = BRepPrimAPI_MakeBox(4, 4, 4).Shape()
    b = BRepPrimAPI_MakeBox(gp_Pnt(1, 1, -5), 2, 2, 2).Shape()
    report = solver.solve(asm, _sources(a, b))
    rules = {f["rule"]: f for f in report["findings"]}
    assert "assembly.interference" not in rules
    hit = rules["assembly.motion_interference"]
    assert hit["components"] == ["b", "a"] and hit["measured"] == pytest.approx(8) and hit["refs"]
    assert "approx" not in hit["message"] and len(hit["values"]) > 1
    assert set(report["seconds"]) == {"total", "interference", "motion"}


def test_parallel_exact_common_matches_the_serial_boolean():
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Common

    stay, pivot = coped_tube_pair()
    serial, parallel = BRepAlgoAPI_Common(stay, pivot), solver._exact_common(stay, pivot)

    def result(op):
        faces = [indexed_map(s, TopAbs_FACE) for s in (stay, pivot)]
        return (solver._volume(op.Shape(), precision=solver.VOLUME_PRECISION),
                [[i for i in range(1, m.Extent() + 1) if not op.IsDeleted(m.FindKey(i))] for m in faces])

    assert result(parallel) == result(serial)


def test_resolve_reuses_exact_results_until_a_source_or_pose_changes(monkeypatch):
    calls = 0
    exact = solver._exact_common

    def count(a, b):
        nonlocal calls
        calls += 1
        return exact(a, b)

    monkeypatch.setattr(solver, "_exact_common", count)
    asm = _assembly()
    asm.linear("slide", origin("a"), origin("b"), limits=(0, 6))
    a = BRepPrimAPI_MakeBox(4, 4, 4).Shape()
    b = BRepPrimAPI_MakeBox(gp_Pnt(1, 1, -5), 2, 2, 2).Shape()
    sources = _sources(a, b)
    report = solver.solve(asm, sources)
    hit, = [f for f in report["findings"] if f["rule"] == "assembly.motion_interference"]
    assert hit["measured"] == pytest.approx(8)
    checked = calls
    assert checked > 1
    assert solver.solve(asm, sources)["findings"] == report["findings"]
    assert calls == checked  # the same shapes at the same placements: nothing to compute again
    moved = solver.solve(asm, sources, motion=False, overrides={"slide": {"position": 5.9}})
    assert [f["measured"] for f in moved["findings"] if f["rule"] == "assembly.interference"] == [
        pytest.approx(8)]
    assert calls == checked + 1
    narrower = BRepPrimAPI_MakeBox(gp_Pnt(1, 1, -5), 1, 2, 2).Shape()
    rebuilt = solver.solve(asm, _sources(a, narrower), motion=False, overrides={"slide": {"position": 5.9}})
    assert [f["measured"] for f in rebuilt["findings"] if f["rule"] == "assembly.interference"] == [
        pytest.approx(4)]
    assert calls == checked + 2



def test_parts_moved_together_keep_their_result(monkeypatch):
    """A pair's result is kept by the relative pose: two parts moved and turned together as one (a swing arm's
    subtree after a Ctrl-drag) are not intersected again, and the common shape comes back where they are now."""
    from OCP.gp import gp_Ax1, gp_Dir, gp_Trsf, gp_Vec
    from OCP.TopLoc import TopLoc_Location

    from gusset.assembly.interference import PairResults

    calls = _counting(monkeypatch)
    a = BRepPrimAPI_MakeBox(4, 4, 4).Shape()
    b = BRepPrimAPI_MakeBox(gp_Pnt(1.9, -0.2, -0.3), 4, 4, 4).Shape()
    tb = gp_Trsf()
    tb.SetTranslation(gp_Vec(0.1, 0.2, 0.3))  # b's own placement: the box is where a's overlaps it by 2 mm
    pairs = PairResults([a, b])
    first = solver.overlap(a, b.Moved(TopLoc_Location(tb)), pairs)
    assert len(calls) == 1 and first["volume"] == pytest.approx(32)
    move = gp_Trsf()
    move.SetRotation(gp_Ax1(gp_Pnt(-300, 10, 5), gp_Dir(0.3, 1, 0.2)), math.radians(14.5404))
    shift = gp_Trsf()
    shift.SetTranslation(gp_Vec(126.5, -550.001, 0.589))
    move = shift.Multiplied(move)
    # each part's own placement times the move, as the tree derives them: float noise in the relative pose
    pa = move.Multiplied(gp_Trsf())
    pb = move.Multiplied(tb)
    moved = solver.overlap(a.Moved(TopLoc_Location(pa)), b.Moved(TopLoc_Location(pb)), pairs)
    assert len(calls) == 1  # nothing intersected again
    assert (moved["volume"], moved["faces_a"], moved["faces_b"]) == (first["volume"], first["faces_a"],
                                                                     first["faces_b"])
    centre = solver._bbox(moved["shape"])
    lo, hi = centre.CornerMin(), centre.CornerMax()
    expect = gp_Pnt(3, 2, 2).Transformed(pa)  # the common box's centre, carried by the move
    assert [(lo.X() + hi.X()) / 2, (lo.Y() + hi.Y()) / 2, (lo.Z() + hi.Z()) / 2] == pytest.approx(
        [expect.X(), expect.Y(), expect.Z()], abs=1e-6)
    # one of them moved on its own: its relative pose changed, so it is intersected
    nudge = gp_Trsf()
    nudge.SetTranslation(gp_Vec(0.5, 0, 0))
    again = solver.overlap(a.Moved(TopLoc_Location(pa)), b.Moved(TopLoc_Location(pb.Multiplied(nudge))), pairs)
    assert len(calls) == 2 and again["volume"] == pytest.approx(24)


def _hashed_sources(a, b, ha="a" * 32, hb="b" * 32):
    return solver.sources_from({name: ({"ok": True, "kind": "part", "brep_hash": h}, s, {})
                                for name, s, h in (("a", a, ha), ("b", b, hb))})


def _counting(monkeypatch):
    calls = []
    exact = solver._exact_common

    def count(a, b):
        calls.append(1)
        return exact(a, b)

    monkeypatch.setattr(solver, "_exact_common", count)
    return calls


def _interference(report):
    return sorted((f["rule"], f["measured"], tuple(f["components"]), len(f.get("refs") or []))
                  for f in report["findings"] if "interference" in f["rule"])


def test_results_on_disk_serve_the_same_shapes_in_a_new_session(monkeypatch, tmp_path):
    """A pair's results are kept in the project's cache by both BREPs' content hashes and placements: a later
    session (new shape objects with the same hashes) reuses them, with the overlap's faces and common shape."""
    calls = _counting(monkeypatch)
    asm = _assembly()
    asm.linear("slide", origin("a"), origin("b"), limits=(0, 6))

    def shapes():
        return BRepPrimAPI_MakeBox(4, 4, 4).Shape(), BRepPrimAPI_MakeBox(gp_Pnt(1, 1, -5), 2, 2, 2).Shape()

    first = solver.solve(asm, _hashed_sources(*shapes()), cache_dir=tmp_path)
    computed = len(calls)
    assert computed > 1 and _interference(first)
    assert any(p.suffix == ".brep" for p in (tmp_path / "interference").iterdir())  # an overlap's common shape

    again = solver.solve(asm, _hashed_sources(*shapes()), cache_dir=tmp_path)
    assert len(calls) == computed  # nothing computed again
    assert _interference(again) == _interference(first)

    hit = solver.solve(asm, _hashed_sources(*shapes()), motion=False, overrides={"slide": {"position": 5.9}},
                       cache_dir=tmp_path)
    assert len(calls) == computed + 1  # a new placement
    assert [f["measured"] for f in hit["findings"] if f["rule"] == "assembly.interference"] == [pytest.approx(8)]
    hit_again = solver.solve(asm, _hashed_sources(*shapes()), motion=False, overrides={"slide": {"position": 5.9}},
                             cache_dir=tmp_path)
    assert len(calls) == computed + 1
    assert hit_again["findings"] == hit["findings"]

    before = len(calls)
    changed = solver.solve(asm, _hashed_sources(*shapes(), hb="c" * 32), motion=False,
                           overrides={"slide": {"position": 5.9}}, cache_dir=tmp_path)
    assert len(calls) == before + 1  # another build of b (here the same box): its own results
    assert changed["findings"] == hit["findings"]


def test_stored_overlap_keeps_its_common_shape(tmp_path):
    from gusset.assembly.interference import PairResults, PairStore

    a = BRepPrimAPI_MakeBox(4, 4, 4).Shape()
    b = BRepPrimAPI_MakeBox(gp_Pnt(2, 0, 0), 4, 4, 4).Shape()
    pairs = PairResults([(a, "a" * 32), (b, "b" * 32)], store=PairStore(tmp_path))
    computed = solver.overlap(a, b, pairs)
    pairs.save()
    fresh_a, fresh_b = BRepPrimAPI_MakeBox(4, 4, 4).Shape(), BRepPrimAPI_MakeBox(gp_Pnt(2, 0, 0), 4, 4, 4).Shape()
    stored = PairResults([(fresh_a, "a" * 32), (fresh_b, "b" * 32)], store=PairStore(tmp_path)).reuse(
        fresh_a, fresh_b, lambda: pytest.fail("computed again"))
    assert stored["volume"] == pytest.approx(computed["volume"])
    assert (stored["faces_a"], stored["faces_b"]) == (computed["faces_a"], computed["faces_b"])
    assert solver._volume(stored["shape"]) == pytest.approx(32)


def test_stored_results_from_another_occt_build_or_broken_are_computed_again(monkeypatch, tmp_path):
    from gusset.assembly import interference

    asm = _assembly()
    a, b = BRepPrimAPI_MakeBox(4, 4, 4).Shape(), BRepPrimAPI_MakeBox(gp_Pnt(2, 0, 0), 4, 4, 4).Shape()
    first = solver.solve(asm, _hashed_sources(a, b), motion=False, cache_dir=tmp_path)
    calls = _counting(monkeypatch)
    monkeypatch.setattr(interference, "_salt", lambda: "another OCCT build")
    fresh = lambda: _hashed_sources(BRepPrimAPI_MakeBox(4, 4, 4).Shape(),  # noqa: E731
                                    BRepPrimAPI_MakeBox(gp_Pnt(2, 0, 0), 4, 4, 4).Shape())
    assert _interference(solver.solve(asm, fresh(), motion=False, cache_dir=tmp_path)) == _interference(first)
    assert len(calls) == 1
    for brep in (tmp_path / "interference").glob("*.brep"):
        brep.write_text("not a BREP")
    assert _interference(solver.solve(asm, fresh(), motion=False, cache_dir=tmp_path)) == _interference(first)
    assert len(calls) == 2


def test_store_keeps_the_most_recently_used_pairs(monkeypatch, tmp_path):
    from gusset.assembly import interference

    monkeypatch.setattr(interference, "STORE_LIMIT", 2)
    asm = _assembly()
    for n in range(4):
        a, b = BRepPrimAPI_MakeBox(4, 4, 4).Shape(), BRepPrimAPI_MakeBox(gp_Pnt(2, 0, 0), 4, 4, 4).Shape()
        solver.solve(asm, _hashed_sources(a, b, hb=f"{n}" * 32), motion=False, cache_dir=tmp_path)
        for p in (tmp_path / "interference").glob(f"*-{n}*"):  # used in this order, whatever the clock's grain
            os.utime(p, ns=(1_000_000_000 * (n + 1),) * 2)
    stems = {p.name[:65] for p in (tmp_path / "interference").iterdir()}
    assert stems == {f"{'a' * 32}-{'2' * 32}", f"{'a' * 32}-{'3' * 32}"}


def _box(x, y, z, dx, dy, dz):
    return BRepPrimAPI_MakeBox(gp_Pnt(x, y, z), dx, dy, dz).Shape()


def _l_shape():
    """An L, 10 mm tall: its box holds the notch between its arms."""
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Fuse

    return BRepAlgoAPI_Fuse(_box(0, 0, 0, 10, 2, 10), _box(0, 0, 0, 2, 10, 10)).Shape()


def _no_common(monkeypatch):
    def fail(a, b):
        raise AssertionError("Common was run for a pair that is apart")

    monkeypatch.setattr(solver, "_exact_common", fail)


def test_a_body_in_the_notch_of_another_is_apart_without_a_common(monkeypatch):
    """The boxes of the whole shapes overlap, but no face of one comes near a face of the other: no Common."""
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Common

    from gusset.assembly.interference import apart

    l_shape, cube = _l_shape(), _box(5, 5, 3, 2, 2, 3)
    assert BRepAlgoAPI_Common(l_shape, cube).Shape().NbChildren() == 0  # OCCT agrees: nothing in common
    assert apart(l_shape, cube) and apart(cube, l_shape)
    _no_common(monkeypatch)
    assert solver.overlap(l_shape, cube) is None


def test_apart_follows_the_placements(monkeypatch):
    """Turned and moved by their placements, as a solve locates them: still apart in the notch, and a placement
    that pushes the cube into an arm is checked (and overlaps)."""
    from OCP.gp import gp_Ax1, gp_Dir, gp_Trsf, gp_Vec

    from gusset.assembly.interference import apart

    turn = gp_Trsf()
    turn.SetRotation(gp_Ax1(gp_Pnt(0, 0, 0), gp_Dir(0, 0, 1)), math.radians(30))
    shift = gp_Trsf()
    shift.SetTranslation(gp_Vec(40, -20, 5))
    place = shift.Multiplied(turn)
    l_shape = solver._located(_l_shape(), place)
    cube = solver._located(_box(5, 5, 3, 2, 2, 3), place)
    assert apart(l_shape, cube)
    into_arm = gp_Trsf()
    into_arm.SetTranslation(gp_Vec(-4, 0, 0))
    pushed = solver._located(_box(5, 5, 3, 2, 2, 3), place.Multiplied(into_arm))
    assert not apart(l_shape, pushed)
    assert solver.overlap(l_shape, pushed)["volume"] == pytest.approx(1 * 2 * 3)  # x 1..3 against the arm (0..2)


def test_a_body_inside_another_is_not_apart():
    """No faces meet, but one is inside the other: Common decides (all of the small one overlaps)."""
    from gusset.assembly.interference import apart

    big, small = _box(0, 0, 0, 10, 10, 10), _box(3, 3, 3, 3, 3, 3)
    assert not apart(big, small) and not apart(small, big)
    assert solver.overlap(big, small)["volume"] == pytest.approx(27)


def test_one_solid_of_a_compound_inside_another_is_not_apart():
    """A compound reaching outside the other body can still have a solid inside it."""
    from OCP.BRep import BRep_Builder
    from OCP.TopoDS import TopoDS_Compound

    from gusset.assembly.interference import apart

    compound = TopoDS_Compound()
    builder = BRep_Builder()
    builder.MakeCompound(compound)
    builder.Add(compound, _box(20, 20, 20, 2, 2, 2))
    builder.Add(compound, _box(3, 3, 3, 3, 3, 3))
    big = _box(0, 0, 0, 10, 10, 10)
    assert not apart(big, compound) and not apart(compound, big)
    assert solver.overlap(big, compound)["volume"] == pytest.approx(27)


def test_a_body_in_a_hollow_is_apart(monkeypatch):
    """A cube floating in a closed cavity of a box shares no volume with it: apart, as Common says."""
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Common, BRepAlgoAPI_Cut

    from gusset.assembly.interference import apart

    hollow = BRepAlgoAPI_Cut(_box(0, 0, 0, 10, 10, 10), _box(2, 2, 2, 6, 6, 6)).Shape()
    cube = _box(4, 4, 4, 2, 2, 2)
    assert solver._volume(BRepAlgoAPI_Common(hollow, cube).Shape()) == pytest.approx(0, abs=1e-9)
    assert apart(hollow, cube)
    _no_common(monkeypatch)
    assert solver.overlap(hollow, cube) is None


def test_touching_bodies_are_left_to_common():
    from gusset.assembly.interference import apart

    a, b = flush_contact_pair()
    assert not apart(a, b)
    assert solver.overlap(a, b) is None


def test_known_only_leaves_unknown_pairs_pending_until_a_full_solve(monkeypatch, tmp_path):
    """The app's first look at a build: pairs not known in memory or on disk are not checked; the result says how
    many wait and leaves out what they could change. Once known, a known-only solve is the full solve."""
    calls = _counting(monkeypatch)
    asm = _assembly()
    asm.linear("slide", origin("a"), origin("b"), limits=(0, 6))

    def shapes():
        return BRepPrimAPI_MakeBox(4, 4, 4).Shape(), BRepPrimAPI_MakeBox(gp_Pnt(1, 1, -5), 2, 2, 2).Shape()

    first = solver.solve(asm, _hashed_sources(*shapes()), cache_dir=tmp_path, known_only=True)
    assert calls == []
    assert first["pending"]["pairs"] == 1 and set(first["pending"]["rules"]) == set(solver.PENDING_RULES)
    assert not [f for f in first["findings"] if f["rule"] in solver.PENDING_RULES]
    assert first["dof"]["total"] == 1 and first["instances"][1]["placement"]

    full = solver.solve(asm, _hashed_sources(*shapes()), cache_dir=tmp_path)
    assert calls and "pending" not in full and _interference(full)
    computed = len(calls)
    known = solver.solve(asm, _hashed_sources(*shapes()), cache_dir=tmp_path, known_only=True)
    assert len(calls) == computed and "pending" not in known
    assert known["findings"] == full["findings"]


def _compound(*shapes):
    from OCP.BRep import BRep_Builder
    from OCP.TopoDS import TopoDS_Compound

    compound = TopoDS_Compound()
    builder = BRep_Builder()
    builder.MakeCompound(compound)
    for s in shapes:
        builder.Add(compound, s)
    return compound


def test_common_gets_only_the_solids_that_come_near(monkeypatch):
    """A many-solid component (a motor) against a small part: Common is given only its solids that are not apart from
    the part, and finds the same volume and the same faces, in the component's own numbering, as Common of the whole
    shapes."""
    from gusset.assembly.interference import near

    motor = _compound(_box(20, 0, 0, 2, 2, 2), _box(0, 0, 0, 4, 4, 4), _box(0, 20, 0, 2, 2, 2),
                      _box(3, 3, 3, 3, 3, 3))  # the 2nd and the 4th reach the part
    part = _box(2, 2, 2, 3, 3, 3)
    near_motor = near(motor, part)
    assert indexed_map(near_motor, TopAbs_FACE).Extent() == 12  # two of the four boxes
    assert near(part, motor) is part  # one solid: given as it is

    whole = solver._exact_common(motor, part)
    faces = [indexed_map(s, TopAbs_FACE) for s in (motor, part)]
    expected = [[i for i in range(1, m.Extent() + 1) if not whole.IsDeleted(m.FindKey(i))] for m in faces]
    given = []
    exact = solver._exact_common

    def record(a, b):
        given.append(indexed_map(a, TopAbs_FACE).Extent())
        return exact(a, b)

    monkeypatch.setattr(solver, "_exact_common", record)
    hit = solver.overlap(motor, part)
    assert given == [12]
    assert hit["volume"] == pytest.approx(solver._volume(whole.Shape(), precision=solver.VOLUME_PRECISION))
    assert [hit["faces_a"], hit["faces_b"]] == expected


def _ring(r_in=50.0, r_out=60.0, h=20.0):
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeCylinder

    return BRepAlgoAPI_Cut(BRepPrimAPI_MakeCylinder(r_out, h).Shape(), BRepPrimAPI_MakeCylinder(r_in, h).Shape()).Shape()


def _hub(r, h=40.0):
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeCylinder
    from OCP.gp import gp_Ax2, gp_Dir

    return BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(0, 0, -10), gp_Dir(0, 0, 1)), r, h).Shape()


def test_a_hub_in_a_ring_is_apart_by_their_meshes(monkeypatch):
    """A hub 10 mm inside a ring: their faces' boxes meet (the ring's bore holds the hub), so ``apart`` cannot tell,
    but their meshes never come near and neither is inside the other: no Common."""
    from gusset.assembly.interference import apart, meshes_apart

    ring, hub = _ring(), _hub(40)
    assert not apart(ring, hub)
    assert meshes_apart(ring, hub) and meshes_apart(hub, ring)
    monkeypatch.setattr(solver, "MESH_MIN_COST", 0)
    _no_common(monkeypatch)
    assert solver.overlap(ring, hub) is None


def test_touching_or_overlapping_meshes_are_left_to_common(monkeypatch):
    from gusset.assembly.interference import meshes_apart

    monkeypatch.setattr(solver, "MESH_MIN_COST", 0)
    ring = _ring()
    assert not meshes_apart(ring, _hub(50))  # flush in the bore: Common says no volume
    assert solver.overlap(ring, _hub(50)) is None
    assert not meshes_apart(ring, _hub(50.05))  # a 0.05 mm interference all round
    hit = solver.overlap(ring, _hub(50.05))
    assert hit["volume"] == pytest.approx(math.pi * (50.05**2 - 50**2) * 20, rel=0.01)


def test_a_body_inside_the_wall_of_a_ring_is_not_apart_by_meshes():
    """Its faces are all far from the ring's, but it is inside the ring's material: Common decides."""
    from gusset.assembly.interference import meshes_apart

    ring, block = _ring(), _box(54, -1, 9, 2, 2, 2)
    assert not meshes_apart(ring, block) and not meshes_apart(block, ring)
    assert solver.overlap(ring, block)["volume"] == pytest.approx(8)

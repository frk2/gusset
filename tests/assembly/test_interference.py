"""Static and motion checks with an exact Boolean miss, independent of the OCCT build."""

import pytest
from OCP.BRep import BRep_Builder
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
from OCP.gp import gp_Pnt
from OCP.TopAbs import TopAbs_FACE, TopAbs_SOLID
from OCP.TopoDS import TopoDS, TopoDS_Compound

from gusset.assembly import Assembly, origin
from gusset.assembly import solve as solver
from gusset.assembly.interference import _triangulate
from gusset.geometry import indexed_map
from tests.assembly.cases import coped_tube_pair, flush_contact_pair, rotated_exact_fit_pair


@pytest.fixture
def empty_common(monkeypatch):
    class EmptyCommon:
        def __init__(self, a, b):
            self.shape = TopoDS_Compound()
            BRep_Builder().MakeCompound(self.shape)

        def IsDone(self):
            return True

        def Shape(self):
            return self.shape

    monkeypatch.setattr(solver, "_exact_common", EmptyCommon)


def _sources(a, b):
    return solver.sources_from({name: ({"ok": True, "kind": "part"}, s, {})
                                for name, s in (("a", a), ("b", b))})


def _assembly():
    asm = Assembly("mesh cross-check")
    asm.add("a", ground=True)
    asm.add("b")
    return asm


def test_coped_tube_overlap():
    """Do not rely on the unpatched Boolean missing on a particular OCCT build."""
    assert solver.overlap(*coped_tube_pair())["volume"] > 200


def test_empty_common_reports_static_cross_check(empty_common, monkeypatch):
    from gusset.assembly import interference

    mesh_settings = []
    triangulate = interference._triangulate

    def record(solid, *, elementary):
        mesh_settings.append(elementary)
        return triangulate(solid, elementary=elementary)

    monkeypatch.setattr(interference, "_triangulate", record)
    asm = _assembly()
    asm.rigid("seat", origin("a"), origin("b"))
    report = solver.solve(asm, _sources(*coped_tube_pair()), motion=False)
    hit, = [f for f in report["findings"] if f["rule"] == "assembly.interference"]
    assert hit["severity"] == "error"
    assert hit["components"] == ["a", "b"]
    assert hit["measured"] == pytest.approx(338, abs=2)
    assert hit["depth"] > 0.01
    assert "OCCT's Boolean did not report" in hit["message"]
    assert hit["refs"] == []  # no fabricated face history from a mesh
    assert mesh_settings == [False, False]  # both operands keep fine meshing for a spline pair
    assert 0 < report["seconds"]["mesh_cross_check"] <= report["seconds"]["interference"]


def test_flush_contact_is_not_overlap(empty_common):
    assert solver.overlap(*flush_contact_pair()) is None


def test_rotated_exact_fit_rejects_mesh_sliver(empty_common):
    pin, bore = rotated_exact_fit_pair()
    a, b = (_triangulate(TopoDS.Solid(indexed_map(s, TopAbs_SOLID).FindKey(1)), elementary=True)
            for s in (pin, bore))
    assert (a ^ b).volume() > solver.INTERFERENCE_MIN
    assert solver.overlap(pin, bore) is None


def test_elementary_mesh_keeps_a_shallow_real_overlap(empty_common):
    # A 0.03 mm radial interference leaves a witness only 0.015 mm deep at most.
    hit = solver.overlap(*rotated_exact_fit_pair(bore_radius=4.97))
    assert hit is not None and hit["depth"] > 0.01


def test_rejected_elementary_mesh_retries_fine_mesh(empty_common, monkeypatch):
    from gusset.assembly import interference

    triangulate = interference._triangulate

    def reject_elementary(solid, *, elementary):
        return None if elementary else triangulate(solid)

    monkeypatch.setattr(interference, "_triangulate", reject_elementary)
    a = BRepPrimAPI_MakeBox(4, 4, 4).Shape()
    b = BRepPrimAPI_MakeBox(gp_Pnt(2, 0, 0), 4, 4, 4).Shape()
    assert solver.overlap(a, b)["volume"] == pytest.approx(32)


def test_empty_common_reports_motion_and_caches_meshes(empty_common, monkeypatch):
    from gusset.assembly import interference

    nmeshed, nchecked = 0, 0
    triangulate = interference._triangulate
    check_pose = interference._check_pose

    def count_mesh(solid, *, elementary):
        nonlocal nmeshed
        nmeshed += 1
        return triangulate(solid, elementary=elementary)

    def count_pose(*args):
        nonlocal nchecked
        nchecked += 1
        return check_pose(*args)

    monkeypatch.setattr(interference, "_triangulate", count_mesh)
    monkeypatch.setattr(interference, "_check_pose", count_pose)
    asm = _assembly()
    asm.linear("slide", origin("a"), origin("b"), limits=(0, 6))
    a = BRepPrimAPI_MakeBox(4, 4, 4).Shape()
    b = BRepPrimAPI_MakeBox(gp_Pnt(1, 1, -5), 2, 2, 2).Shape()
    sources = _sources(a, b)
    report = solver.solve(asm, sources)
    rules = {f["rule"]: f for f in report["findings"]}
    assert "assembly.interference" not in rules
    hit = rules["assembly.motion_interference"]
    assert hit["components"] == ["b", "a"]
    assert hit["measured"] == pytest.approx(8)
    assert hit["cross_check"]["depth"] > 0.01
    assert "OCCT's Boolean did not report" in hit["message"]
    assert len(hit["values"]) > 1
    assert nchecked > 1
    assert nmeshed == 2
    checked = nchecked
    assert solver.solve(asm, sources)["findings"] == report["findings"]
    assert (nmeshed, nchecked) == (2, checked)
    moved = solver.solve(asm, sources, motion=False, overrides={"slide": {"position": 5.9}})
    assert [f["measured"] for f in moved["findings"] if f["rule"] == "assembly.interference"] == [8]
    assert (nmeshed, nchecked) == (2, checked + 1)
    narrower = BRepPrimAPI_MakeBox(gp_Pnt(1, 1, -5), 1, 2, 2).Shape()
    rebuilt = solver.solve(asm, _sources(a, narrower), motion=False, overrides={"slide": {"position": 5.9}})
    assert [f["measured"] for f in rebuilt["findings"] if f["rule"] == "assembly.interference"] == [4]
    assert (nmeshed, nchecked) == (3, checked + 2)


def test_exact_overlap_keeps_face_history_and_skips_mesh(monkeypatch):
    from gusset.assembly.interference import MeshCrossCheck

    def unexpected(*args):
        pytest.fail("an exact overlap must not call the mesh cross-check")

    monkeypatch.setattr(MeshCrossCheck, "overlap", unexpected)
    a = BRepPrimAPI_MakeBox(4, 4, 4).Shape()
    b = BRepPrimAPI_MakeBox(gp_Pnt(2, 0, 0), 4, 4, 4).Shape()
    hit = solver.overlap(a, b)
    assert hit["volume"] == pytest.approx(32)
    assert hit["shape"] is not None and hit["faces_a"] and hit["faces_b"]
    assert "depth" not in hit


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
    assert hit["measured"] == pytest.approx(8) and "depth" not in hit  # the exact Boolean found it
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


"""Static and motion checks with an exact Boolean miss, independent of the OCCT build."""

import pytest
from OCP.BRep import BRep_Builder
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
from OCP.gp import gp_Pnt
from OCP.TopAbs import TopAbs_SOLID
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

        def Build(self):
            pass

        def IsDone(self):
            return True

        def Shape(self):
            return self.shape

    monkeypatch.setattr(solver, "BRepAlgoAPI_Common", EmptyCommon)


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


def test_empty_common_reports_static_cross_check(empty_common):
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
    assert 0 < report["seconds"]["mesh_cross_check"] <= report["seconds"]["interference"]


def test_flush_contact_is_not_overlap(empty_common):
    assert solver.overlap(*flush_contact_pair()) is None


def test_rotated_exact_fit_rejects_mesh_sliver(empty_common):
    pin, bore = rotated_exact_fit_pair()
    a, b = (_triangulate(TopoDS.Solid(indexed_map(s, TopAbs_SOLID).FindKey(1))) for s in (pin, bore))
    assert (a ^ b).volume() > solver.INTERFERENCE_MIN
    assert solver.overlap(pin, bore) is None


def test_empty_common_reports_motion_and_caches_meshes(empty_common, monkeypatch):
    from gusset.assembly import interference

    nmeshed = 0
    triangulate = interference._triangulate

    def count(solid):
        nonlocal nmeshed
        nmeshed += 1
        return triangulate(solid)

    monkeypatch.setattr(interference, "_triangulate", count)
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
    assert nmeshed == 2
    solver.solve(asm, sources)
    assert nmeshed == 2  # unchanged kernel builds are reused across solves as well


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

"""Datums, dimensions and constraints: the model, assembly.py edits, the kernel's measurements, the tools, a bought
component's [datums], the task diff and the viewport's tags."""

import json
import shutil

import pytest

from gusset.assembly import model
from gusset.assembly.annotations import angle, distance
from gusset.assembly.source import constraint_code, dimension_code
from tests.conftest import REPO

SWINGARM = REPO / "examples" / "swingarm"


@pytest.fixture
def swingarm(tmp_path):
    dest = tmp_path / "swingarm"
    shutil.copytree(SWINGARM, dest, ignore=shutil.ignore_patterns(".gusset", "exports"))
    return dest


@pytest.fixture
def service(swingarm, kernel):
    from gusset.service import ProjectService

    s = ProjectService(swingarm, kernel)
    s.regen()
    return s


# ------------------------------------------------------------------ the model
def test_dimension_and_constraint_records():
    asm = model.Assembly("t")
    asm.add("a")
    asm.add("b")
    d = asm.dimension("gap", model.datum("a", "pivot"), model.frame("b", "axis"), value=420, tol=0.5)
    assert d.kind == "distance" and d.value == 420 and d.tol == 0.5
    assert asm.dimension("bore", model.face("a", 3)).kind == "diameter"  # one ref: its diameter
    c = asm.constrain("square", "perpendicular", model.datum("a", "pivot"), model.frame("b", "axis"))
    assert c.to_dict()["kind"] == "perpendicular"
    with pytest.raises(model.AssemblyError, match="already"):
        asm.constrain("gap", "parallel", model.datum("a", "pivot"), model.frame("b", "axis"))
    with pytest.raises(model.AssemblyError):
        asm.constrain("bad", "tangent", model.datum("a", "pivot"), model.frame("b", "axis"))
    with pytest.raises(model.AssemblyError):
        asm.dimension("bad_kind", model.datum("a", "pivot"), model.frame("b", "axis"), kind="area")
    out = asm.to_dict()
    assert {d["name"] for d in out["dimensions"]} == {"gap", "bore"}
    assert [c["name"] for c in out["constraints"]] == ["square"]


def test_code_round_trip():
    pivot = {"instance": "swingarm", "kind": "frame", "name": "pivot", "datum": True}
    axle = {"instance": "swingarm", "kind": "frame", "name": "axle", "datum": True}
    axis = {"instance": "axle", "kind": "frame", "name": "axis"}
    assert dimension_code("gap", [pivot, axis], None, 420.0, 0.5) == (
        'ASSEMBLY.dimension("gap", datum("swingarm", "pivot"), frame("axle", "axis"), value=420, tol=0.5)')
    assert constraint_code("same", "coaxial", axle, axis, None) == (
        'ASSEMBLY.constrain("same", "coaxial", datum("swingarm", "axle"), frame("axle", "axis"))')


# ----------------------------------------------------------------- geometry
def _el(kind, p, d=(0.0, 0.0, 1.0)):
    from gusset.assembly.annotations import Element

    return Element(model.datum("a", kind), kind, list(p), list(d), None, label=kind)


def test_distance_between_kinds():
    mm, *_ = distance(_el("axis", (0, 0, 0), (1, 0, 0)), _el("axis", (0, 0, 420), (1, 0, 0)), 0.001)
    assert mm == pytest.approx(420)
    mm, *_ = distance(_el("point", (3, 4, 0)), _el("axis", (0, 0, 0), (0, 0, 1)), 0.001)
    assert mm == pytest.approx(5)
    mm, *_ = distance(_el("plane", (0, 0, 0), (0, 0, 1)), _el("point", (7, 2, 12)), 0.001)
    assert mm == pytest.approx(12)
    with pytest.raises(ValueError):  # planes that are not parallel have no one distance
        distance(_el("plane", (0, 0, 0), (0, 0, 1)), _el("plane", (0, 0, 0), (1, 0, 0)), 0.001)
    assert angle(_el("axis", (0, 0, 0), (1, 0, 0)), _el("axis", (0, 0, 0), (1, 1, 0))) == pytest.approx(45)


# --------------------------------------------------------- the kernel, examples
def test_swingarm_annotations(swingarm, kernel, evidence_dir):
    import json

    built = kernel.build(swingarm)
    asm = built["assembly"]
    assert asm["ok"], asm.get("error")
    ann = asm["annotations"]
    assert {(d["instance"], d["name"], d["kind"]) for d in ann["datums"]} == {
        ("swingarm", "pivot", "axis"), ("swingarm", "axle", "axis"), ("swingarm", "centre_plane", "plane")}
    dim = {d["name"]: d for d in ann["dimensions"]}["pivot_to_axle"]
    assert dim["value"] == pytest.approx(420, abs=1e-3) and dim["status"] == "ok" and dim["text"] == "420.0"
    assert {c["name"]: c["status"] for c in ann["constraints"]} == {"axle_parallel": "ok", "axle_on_axis": "ok"}
    assert not [f for f in asm["findings"] if f["rule"] == "assembly.constraint" and f["severity"] == "error"]
    swing = {i["name"]: i for i in built["items"]}["swingarm"]
    assert {k for k, v in swing["frames"].items() if v.get("datum")} == {"pivot", "axle", "centre_plane"}
    (evidence_dir / "swingarm-annotations.json").write_text(json.dumps(ann, indent=1), encoding="utf-8")


def test_part_frames_reads_datums():
    from build123d import Axis, Location

    from gusset.assembly.library import FramesError, part_frames

    frames = part_frames({"FRAMES": {"mount": Location((0, 0, 0))}, "DATUMS": {"pivot": Axis((0, 0, 5), (1, 0, 0))}},
                         "p.py")
    assert frames["pivot"]["datum"] and frames["pivot"]["kind"] == "axis" and not frames["mount"].get("datum")
    with pytest.raises(FramesError):
        part_frames({"FRAMES": {"pivot": Location()}, "DATUMS": {"pivot": Axis((0, 0, 0), (1, 0, 0))}}, "p.py")


def test_component_datums_table():
    from gusset.catalog.component_file import load, render
    from gusset.provenance import ProvenanceError, parse_datums

    doc = {"source": {"kind": "library"}, "datums": {"bore": {"kind": "axis", "origin": [0, 0, 0], "z": [0, 0, 1]}}}
    text = render(doc)
    assert "[datums.bore]" in text and load(text)["datums"]["bore"]["kind"] == "axis"
    assert set(parse_datums(load(text)["datums"], None)) == {"bore"}
    with pytest.raises(ProvenanceError):
        parse_datums({"bore": {"kind": "axis", "origin": [0, 0, 0], "z": [0, 0, 1]}},
                     {"bore": {"kind": "axis", "origin": [0, 0, 0], "z": [0, 0, 1]}})


# --------------------------------------------------------------------- tools
def test_tools_add_replace_and_refuse(service, swingarm):
    out = service.add_dimension("axle_dia", "axle/face/1")
    assert out["dimension"]["text"].endswith("12.0") and out["dimension"]["status"] == "reference"
    out = service.add_dimension("pivot_to_axle", "swingarm/datum/pivot", "swingarm/datum/axle", value=425, tol=0.5)
    assert out["dimension"]["status"] == "off"  # the same name replaces it; now it misses its target
    text = (swingarm / "assembly.py").read_text(encoding="utf-8")
    assert text.count('ASSEMBLY.dimension("pivot_to_axle"') == 1 and "value=425" in text
    out = service.add_constraint("square", "perpendicular", "swingarm/datum/pivot", "swingarm/datum/centre_plane")
    assert out["constraint"]["status"] == "ok"
    before = (swingarm / "assembly.py").read_text(encoding="utf-8")
    with pytest.raises(Exception, match="undone"):  # a flat face has no diameter: refused, the file unchanged
        service.add_dimension("flat", "swingarm/datum/centre_plane")
    assert (swingarm / "assembly.py").read_text(encoding="utf-8") == before
    listed = service.list_assembly()
    assert {"pivot_to_axle", "axle_dia"} <= {d["name"] for d in listed["dimensions"]}


def test_removing_an_instance_removes_its_annotations(service, swingarm):
    service.remove("axle")
    text = (swingarm / "assembly.py").read_text(encoding="utf-8")
    assert "axle_on_axis" not in text and "pivot_to_axle" in text


# ----------------------------------------------------------------- task diff
def test_task_diff_lists_annotation_changes():
    from gusset.taskdiff import assembly_changes

    inst = {"name": "arm", "source": "arm", "ok": True, "placement": None}
    dim = {"name": "gap", "kind": "distance", "refs": ["arm · pivot", "arm · axle"], "target": 420, "tol": 0.5,
           "text": "420.0", "anchors": [["arm", [0, 0, 0]], ["arm", [0, 0, 420]]]}
    base = {"ok": True, "instances": [inst], "joints": [], "tree": [], "annotations": {"dimensions": [dim]}}
    moved = {**dim, "target": 425, "text": "420.0"}
    con = {"name": "par", "kind": "parallel", "refs": ["arm · pivot", "arm · axle"], "anchors": dim["anchors"]}
    after = {**base, "annotations": {"dimensions": [moved], "constraints": [con]}}
    changes = assembly_changes(base, after)
    got = {(c["kind"], c["change"], c["name"]) for c in changes}
    assert got == {("dimension", "changed", "gap"), ("constraint", "added", "par")}
    gap = next(c for c in changes if c["name"] == "gap")
    assert "was 420" in gap["text"] and gap["point"] == [0.0, 0.0, 210.0]
    same = {**base, "annotations": {"dimensions": [{**dim, "text": "419.0"}]}}  # only the value moved
    assert assembly_changes(base, same) == []


# ------------------------------------------------------------- viewport tags
def test_tag_text():
    from gusset.app.annotations import label

    d = {"name": "gap", "text": "420.0", "target": 420, "tol": 0.5, "unit": "mm"}
    assert label("dimension", {**d, "status": "ok"}) == "420.0 ±0.5"
    assert label("dimension", {**d, "status": "reference"}) == "(420.0)"
    assert label("dimension", {**d, "text": "412.0", "status": "off"}) == "412.0 ≠ 420 ±0.5"
    assert label("constraint", {"name": "par", "symbol": "∥", "status": "ok"}) == "∥ par"
    assert label("constraint", {"name": "par", "symbol": "∥", "status": "off", "off": {"deg": 3.0}}) == "∥ par off 3°"
    # every dimension's tag names it, under its value: a distance, a diameter, an angle, a variable one
    from gusset.app.annotations import tag_text

    assert tag_text({**d, "status": "ok"}) == "420.0 ±0.5\ngap"
    assert tag_text({**d, "kind": "diameter", "text": "⌀12.0", "status": "reference"}) == "(⌀12.0)\ngap"
    assert tag_text({**d, "kind": "angle", "unit": "deg", "text": "90.0°", "status": "ok", "tol": 0.1}) == \
        "90.0° ±0.1°\ngap"
    assert tag_text({"name": "gap", "status": "error"}) == "gap ?"  # not measured: the name once


def test_tag_font_has_the_symbols():
    """On Windows the tags' font itself has ∥ ⊥ ◎ ≡ ⌀ (OCCT's fallback there has none); on Linux the theme's
    font, with OCCT's fallback, which a font on the system has them for."""
    import sys

    from gusset.app.annotations import has_glyphs, label_font

    if sys.platform == "win32":
        assert has_glyphs(label_font()), label_font()
    else:
        assert has_glyphs("sans-serif") or has_glyphs("DejaVu Sans")


# ------------------------------------------------------------- picked by hand
def test_vertex_and_point_refs():
    v = model.vertex("axle", 2, center=(6, 0, 0))
    assert v.kind == "vertex" and v.signature == {"type": "vertex", "center": [6.0, 0.0, 0.0]}
    assert v.label() == "axle · vertex 2" and v.id == "axle/vertex/2"
    p = model.point(model.edge("axle", 3, type="circle", radius=6), "center")
    assert p.point and p.at == "center" and p.label() == "axle · centre of edge 3" and p.id == "axle/edge/3/center"
    assert p.to_dict()["point"] is True
    with pytest.raises(model.AssemblyError):
        model.point(model.face("axle", 1), "mid")  # a point is on an edge
    with pytest.raises(model.AssemblyError):
        model.point(model.edge("axle", 1), "corner")
    vd, pd = v.to_dict(), p.to_dict()
    assert dimension_code("ends", [vd, pd]) == (
        'ASSEMBLY.dimension("ends", vertex("axle", 2, center=(6, 0, 0)), '
        'point(edge("axle", 3, type="circle", radius=6), "center"))')


def test_rename_in_source():
    from gusset.assembly.source import SourceError, rename

    text = 'ASSEMBLY.add("a")\nASSEMBLY.dimension("gap", datum("a", "p"), datum("a", "q"), value=3)\n'
    assert rename(text, "gap", "spacing") == text.replace('"gap"', '"spacing"')
    with pytest.raises(SourceError):
        rename(text, "a", "b")  # an instance is not renamed this way


def test_tools_vertex_point_driving_variable_rename(service, swingarm):
    out = service.add_dimension("ends", "axle/edge/1/center", "axle/edge/3/center")
    assert out["dimension"]["value"] == pytest.approx(400) and out["dimension"]["status"] == "reference"
    assert 'point(edge("axle", 1, type="circle"' in out["code"][0]
    out = service.add_dimension("corner", "axle/vertex/1", {"component": "swingarm", "topology": "datum",
                                                            "name": "pivot"})
    assert out["dimension"]["refs"] == ["axle · vertex 1", "swingarm · pivot"]
    with pytest.raises(Exception, match="not a circle"):
        service.add_dimension("bad", "axle/edge/2/center", "axle/vertex/1")
    # driving: holds what it measures now; variable: display only again
    out = service.set_dimension("ends")
    assert out["dimension"]["status"] == "ok" and out["dimension"]["target"] == pytest.approx(400)
    out = service.set_dimension("ends", value=410, tol=0.1)
    assert out["dimension"]["status"] == "off"  # a target the model does not meet yet: an error until it does
    assert any(f["rule"] == "assembly.constraint" and f["severity"] == "error" and "'ends'" in f["message"]
               for f in service.assembly["findings"])
    out = service.set_dimension("ends", variable=True)
    assert out["dimension"]["status"] == "reference" and "value=" not in out["code"][0] and "tol=" not in out["code"][0]
    out = service.rename_annotation("ends", "axle_length")
    assert out["dimension"]["name"] == "axle_length"
    text = (swingarm / "assembly.py").read_text(encoding="utf-8")
    assert '"axle_length"' in text and '"ends"' not in text
    with pytest.raises(Exception, match="already used"):
        service.rename_annotation("axle_length", "corner")
    with pytest.raises(Exception, match="no dimension"):
        service.set_dimension("axle_parallel")  # a constraint has no value


def test_point_refs_survive_renumbering(service, swingarm):
    """A dimension follows its points when a rebuild renumbers the edges and vertices (their signature re-finds
    them), and a driving one that the change breaks is an error."""
    service.add_dimension("ends", "axle/edge/1/center", "axle/edge/3/center", value=400)
    path = swingarm / "assembly.py"
    text = path.read_text(encoding="utf-8")
    # the indices as another build might number them: the signatures say which is which
    text = text.replace('point(edge("axle", 1, type="circle"', 'point(edge("axle", 3, type="circle"', 1).replace(
        'point(edge("axle", 3, type="circle", radius=6, center=(0, 0, 0))',
        'point(edge("axle", 1, type="circle", radius=6, center=(0, 0, 0))', 1)
    assert 'point(edge("axle", 3, type="circle", radius=6, center=(0, 0, 400))' in text
    assert 'point(edge("axle", 1, type="circle", radius=6, center=(0, 0, 0))' in text
    text += 'ASSEMBLY.dimension("corner", vertex("axle", 2, center=(6, 0, 400)), datum("swingarm", "pivot"))\n'
    path.write_text(text, encoding="utf-8")
    service.solve()
    dims = {d["name"]: d for d in service.assembly["annotations"]["dimensions"]}
    assert dims["ends"]["status"] == "ok" and dims["ends"]["value"] == pytest.approx(400)
    assert dims["corner"]["status"] == "reference" and dims["corner"]["value"] == pytest.approx(414)


def test_driving_dimension_reattaches_when_the_part_changes(service, swingarm):
    """The live run's case: the arms' bores (one size, three straights) dimensioned; the agent widens the U (one bore
    moves 10 mm) and then cuts a drain hole in each arm (the faces renumber, their centres shift). Each time the
    dimension finds its faces again, with no edit to its references."""
    service.add_dimension("arm_width", "swingarm/face/6", "swingarm/face/16", value=352.4)
    path = swingarm / "assembly.py"
    refs = path.read_text(encoding="utf-8").split('ASSEMBLY.dimension("arm_width"')[1]
    part = swingarm / "parts" / "swingarm.py"
    code = part.read_text(encoding="utf-8")

    part.write_text(code.replace("ARM, SPAN, AXLE_FROM_END = 373.8, 200, 30", "ARM, SPAN, AXLE_FROM_END = 373.8, 210, 30"),
                    encoding="utf-8")
    service.regen()
    d = {d["name"]: d for d in service.assembly["annotations"]["dimensions"]}["arm_width"]
    assert d["status"] == "off" and d["value"] == pytest.approx(362.4), json.dumps(d, default=str)  # found: off 352.4

    service.set_dimension("arm_width", value=362.4)
    code = part.read_text(encoding="utf-8").replace(
        "result = tb.part()", "tb.hole(8, at=[100, tb.length - 100], angle=90)\n\nresult = tb.part()")
    part.write_text(code, encoding="utf-8")
    service.regen()
    d = {d["name"]: d for d in service.assembly["annotations"]["dimensions"]}["arm_width"]
    assert d["status"] == "ok" and d["value"] == pytest.approx(362.4), d
    assert path.read_text(encoding="utf-8").split('ASSEMBLY.dimension("arm_width"')[1].split(", value=")[0] == \
        refs.split(", value=")[0]  # the references were not rewritten


def test_rename_and_remove_a_datum_nothing_uses(service, swingarm):
    """A datum that no joint, dimension or constraint uses is renamed or removed in its part's DATUMS (one undoable
    step, the part rebuilt); one that something uses is refused, the file unchanged."""
    part = swingarm / "parts" / "swingarm.py"
    before = part.read_text(encoding="utf-8")
    for name, users in (("pivot", "pivot_to_axle, axle_parallel"), ("axle", "axle_spin")):
        with pytest.raises(Exception, match=f"used by {users}"):
            service.remove_datum("swingarm", name)
    with pytest.raises(Exception, match="used by"):
        service.rename_datum("swingarm", "pivot", "turn")
    with pytest.raises(Exception, match="already has a datum"):
        service.rename_datum("swingarm", "centre_plane", "pivot")
    with pytest.raises(Exception, match="invalid name"):
        service.rename_datum("swingarm", "centre_plane", "Mid Plane")
    assert part.read_text(encoding="utf-8") == before

    out = service.rename_datum("swingarm", "centre_plane", "mid_plane")
    assert out["datum"] == "mid_plane" and out["file"] == "parts/swingarm.py"
    names = {d["name"] for d in service.assembly["annotations"]["datums"]}
    assert names == {"pivot", "axle", "mid_plane"}
    out = service.remove_datum("swingarm", "mid_plane")
    assert out["removed"] and "mid_plane" not in part.read_text(encoding="utf-8")
    assert {d["name"] for d in service.assembly["annotations"]["datums"]} == {"pivot", "axle"}
    service.undo(2)
    assert part.read_text(encoding="utf-8") == before


# ------------------------------------------------------------------ the fewest that define the model
def _redundant(service) -> dict[str, str]:
    return {r["name"]: r["why"] for r in service.list_assembly().get("redundant", [])}


def test_redundant_lists_what_defines_nothing(service):
    """The swingarm example's centre plane is used by nothing, axle_parallel relates two datums of one part and the
    revolute joint axle_spin already holds axle_on_axis; pivot, axle and pivot_to_axle define the model."""
    found = _redundant(service)
    assert set(found) == {"swingarm · centre_plane", "axle_parallel", "axle_on_axis"}, found
    assert "no joint" in found["swingarm · centre_plane"]
    assert "its own geometry" in found["axle_parallel"]
    assert "revolute joint axle_spin" in found["axle_on_axis"]
    assert {r["name"] for r in service.check_assembly(motion=False)["redundant"]} == set(found)


def test_redundant_duplicate_dimensions_and_datums(service, swingarm):
    service.add_dimension("axle_dia", "axle/face/1", value=12)
    service.add_dimension("axle_r", "axle/face/1", kind="radius")  # the same size again, as a radius
    service.add_dimension("again", "swingarm/datum/axle", "swingarm/datum/pivot")  # pivot_to_axle, reversed
    service.add_dimension("other_size", "axle/face/1", value=13)  # a second target, not the same: a conflict
    part = swingarm / "parts" / "swingarm.py"
    code = part.read_text(encoding="utf-8")
    part.write_text(code.replace('    "axle": Axis(', '    "axle_too": Axis((WIDTH / 2, 0, AXLE_FROM_END), (-1, 0, 0)),\n'
                                 '    "axle": Axis(', 1), encoding="utf-8")
    service.regen()
    found = _redundant(service)
    assert found["axle_r"] == "measures what axle_dia does"
    assert found["again"] == "measures what pivot_to_axle does"  # the driving one is kept, the reference goes
    assert "other_size" not in found and "axle_dia" not in found and "pivot_to_axle" not in found
    assert found["swingarm · axle"] == "the same axis as datum axle_too"  # the later of two names for one axis


def test_the_fewest_still_define_the_model(service, swingarm):
    """Removing what redundant lists leaves the model as defined: the same DOF, the joint on its datum, the
    driving dimension holding, and nothing redundant left."""
    before = service.list_assembly()
    service.remove("axle_parallel")
    service.remove("axle_on_axis")
    part = swingarm / "parts" / "swingarm.py"
    lines = [ln for ln in part.read_text(encoding="utf-8").splitlines() if '"centre_plane"' not in ln]
    part.write_text("\n".join(lines) + "\n", encoding="utf-8")
    service.regen()
    after = service.list_assembly()
    assert "redundant" not in after
    assert after["dof"] == before["dof"] == 1
    assert [j["status"] for j in after["joints"]] == [j["status"] for j in before["joints"]]
    assert [(d["name"], d["status"]) for d in after["dimensions"]] == [("pivot_to_axle", "ok")]
    assert after["datums"] == {"swingarm": ["axle (axis)", "pivot (axis)"]}
    assert not [f for f in after["findings"] if f["severity"] == "error"]


# ---------------------------------------------------------- where its value sits (the Dimension tool's placement)
def test_a_dimension_keeps_where_the_user_placed_it(service, swingarm):
    """``at=`` (the first ref's component's coordinates) is written, kept by set_dimension, moved by place_dimension
    (one undoable step), and passed through by the kernel as ``place``; a bad one is refused."""
    assert dimension_code("gap", [{"kind": "reference", "name": "origin"}], at=(1.234, -5, 0.004)) \
        .endswith('at=(1.23, -5, 0))')
    with pytest.raises(model.AssemblyError, match="at must be"):
        model.Assembly("t").dimension("bad", model.face("a", 1), at=(1, 2))
    out = service.add_dimension("ends", "axle/edge/1/center", "axle/edge/3/center", value=400, at=[60, 0, 200])
    assert out["dimension"]["status"] == "ok"
    line = next(x for x in (swingarm / "assembly.py").read_text(encoding="utf-8").splitlines() if '"ends"' in x)
    assert line.endswith("value=400, at=(60, 0, 200))"), line
    d = next(x for x in service.assembly["annotations"]["dimensions"] if x["name"] == "ends")
    assert d["place"] == ["axle", [60.0, 0.0, 200.0]]
    service.set_dimension("ends", tol=0.2)
    assert "at=(60, 0, 200)" in (swingarm / "assembly.py").read_text(encoding="utf-8")
    service.place_dimension("ends", [-40.5, 10, 100])
    d = next(x for x in service.assembly["annotations"]["dimensions"] if x["name"] == "ends")
    assert d["place"] == ["axle", [-40.5, 10.0, 100.0]] and d["value"] == pytest.approx(400)
    service.undo()
    assert "at=(60, 0, 200)" in (swingarm / "assembly.py").read_text(encoding="utf-8")
    with pytest.raises(Exception, match="no dimension named"):
        service.place_dimension("axle_on_axis", [0, 0, 0])


def test_iso2768_tolerances_by_size():
    """The right-click's tolerances: the default, then ISO 2768-1 f, m, c and v at the dimension's size."""
    from gusset.app.dimension_tool import iso2768, tolerance_choices

    assert iso2768("distance", 400) == [("f", "fine", 0.2), ("m", "medium", 0.5), ("c", "coarse", 1.2),
                                        ("v", "very coarse", 2.5)]
    assert [t for _c, _n, t in iso2768("distance", 12)] == [0.1, 0.2, 0.5, 1.0]
    assert [t for _c, _n, t in iso2768("distance", 2)] == [0.05, 0.1, 0.2, None]  # v sets none under 3 mm
    assert [t for _c, _n, t in iso2768("distance", 3000)] == [None, 2.0, 4.0, 8.0]
    assert [t for _c, _n, t in iso2768("angle", 30)] == [0.5, 0.5, 1.0, 2.0]
    got = tolerance_choices("distance", 46, {"distance": 0.01, "angle": 0.01})
    assert [c["label"] for c in got] == ["±0.01 mm (default)", "ISO 2768-f (fine): ±0.15 mm",
                                         "ISO 2768-m (medium): ±0.3 mm", "ISO 2768-c (coarse): ±0.8 mm",
                                         "ISO 2768-v (very coarse): ±1.5 mm"]

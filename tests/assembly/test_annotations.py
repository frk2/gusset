"""Datums, dimensions and constraints: the model, assembly.py edits, the kernel's measurements, the tools, a bought
component's [datums], the task diff and the viewport's tags."""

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


def test_tag_font_has_the_symbols():
    """On Windows the tags' font itself has ∥ ⊥ ◎ ≡ ⌀ (OCCT's fallback there has none); on Linux the theme's
    font, with OCCT's fallback, which a font on the system has them for."""
    import sys

    from gusset.app.annotations import has_glyphs, label_font

    if sys.platform == "win32":
        assert has_glyphs(label_font()), label_font()
    else:
        assert has_glyphs("sans-serif") or has_glyphs("DejaVu Sans")

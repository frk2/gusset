"""Reference geometry: the assembly's own points, axes and planes, each placed from a primary plane. The math, the
model, assembly.py edits, the kernel's measurements to them, the tools and the task diff."""

import shutil

import pytest

from gusset.assembly import model
from gusset.assembly import source as src
from gusset.assembly.references import PRIMARY, GeometryError, check, frame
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


# ------------------------------------------------------------------- the math
def test_primary_planes():
    assert {on: p["plane"] for on, p in PRIMARY.items()} == {"top": "XY", "front": "XZ", "right": "YZ"}
    assert frame("plane", "top")["z"] == [0, 0, 1]
    assert frame("plane", "front")["z"] == [0, -1, 0]  # the front view looks along +Y
    assert frame("plane", "right")["z"] == [1, 0, 0]


def test_frames_from_a_primary_plane():
    p = frame("plane", "front", offset=45)
    assert p["origin"] == [0, -45, 0] and p["z"] == [0, -1, 0]
    tilted = frame("plane", "top", offset=10, tilt=90, about="x")
    assert tilted["origin"] == [0, 0, 10] and tilted["z"] == pytest.approx([0, -1, 0])
    a = frame("axis", "top", at=(40, 10))
    assert a["origin"] == [40, 10, 0] and a["z"] == [0, 0, 1]
    along = frame("axis", "front", at=(5, 20), along="z", offset=3)
    assert along["origin"] == [5, -3, 20] and along["z"] == [0, 0, 1]
    pt = frame("point", "right", at=(1, 2), offset=-3)
    assert pt["origin"] == [-3, 1, 2]


@pytest.mark.parametrize("args, why", [
    (("plane", "side"), "primary plane"),
    (("axis", "top", (1, 2), 0, "z"), "along must be"),
    (("plane", "front", None, 0, None, 10, "y"), "about must be"),
    (("point", "top", (1,)), "at must be"),
    (("point", "top", None, 0, None, 5), "tilt and about are for a plane"),
])
def test_bad_placements_are_refused(args, why):
    with pytest.raises(GeometryError, match=why):
        check(*args)


# ------------------------------------------------------------------ the model
def test_model_references():
    asm = model.Assembly("t")
    asm.add("a")
    asm.plane("floor", "top", offset=-50)
    asm.axis("centre", "front", at=(0, 0), along="x")
    asm.point("mark", "right", at=(10, 20))
    assert [r.kind for r in asm.references.values()] == ["plane", "axis", "point"]
    with pytest.raises(model.AssemblyError, match="already used"):
        asm.plane("a", "top")
    with pytest.raises(model.AssemblyError, match="primary plane"):
        asm.plane("top", "front")
    d = asm.dimension("height", model.reference("floor"), model.frame("a", "axis"))
    assert d.error is None and d.refs[0].label() == "floor" and model.reference("top").label() == "Top plane"
    j = asm.rigid("held", model.reference("floor"), model.origin("a"))
    assert "joints connect components only" in j.error
    assert asm.to_dict()["references"][0] == {"name": "floor", "kind": "plane", "on": "top", "at": [0.0, 0.0],
                                              "offset": -50.0, "line": asm.references["floor"].line, "tilt": 0.0,
                                              "about": "x"}


# ------------------------------------------------------------ assembly.py edits
def test_code_and_its_section():
    assert src.reference_code("plane_1", "plane", "front", offset=45) == 'ASSEMBLY.plane("plane_1", "front", offset=45)'
    assert (src.reference_code("axis_1", "axis", "top", at=(40, 10)) ==
            'ASSEMBLY.axis("axis_1", "top", at=(40, 10))')
    assert (src.reference_code("p", "plane", "top", tilt=30, about="y") ==
            'ASSEMBLY.plane("p", "top", tilt=30, about="y")')
    text = SWINGARM.joinpath("assembly.py").read_text(encoding="utf-8")
    text = src.insert(text, src.reference_code("plane_1", "plane", "front", offset=45), "reference")
    text = src.insert(text, src.reference_code("axis_1", "axis", "top", at=(1, 2)), "reference")
    # its own section, before the dimensions (which may measure to it)
    assert text.index(src.REFERENCES_MARKER) < text.index("plane_1") < text.index("axis_1") < text.index(
        src.ANNOTATIONS_MARKER)
    assert [s.kind for s in src.statements(text) if s.name in ("plane_1", "axis_1")] == ["reference", "reference"]
    # a new name follows into the dimensions that measure to it
    text = src.insert(text, src.dimension_code("gap", [{"kind": "reference", "name": "plane_1"},
                                                       {"instance": "axle", "kind": "frame", "name": "axis"}]),
                      "annotation")
    assert 'reference("plane_1")' in text
    renamed = src.rename(text, "plane_1", "front_face")
    assert 'reference("front_face")' in renamed and "plane_1" not in renamed
    # removing it: the dimension references it
    assert src.references(src.find(renamed, "gap"), "front_face")


# --------------------------------------------------------- kernel and tools
def test_tools_measure_to_references(service, swingarm):
    out = service.add_reference("floor", "plane", "top", offset=-50)
    assert out["code"] == ['ASSEMBLY.plane("floor", "top", offset=-50)']
    assert out["reference"]["origin"] == [0, 0, -50] and out["reference"]["z"] == [0, 0, 1]
    service.add_reference("centre", "axis", "front", at=[0, 0], along="x")
    d = service.add_dimension("pivot_floor", "swingarm/datum/pivot", "ref:floor")["dimension"]
    assert d["status"] == "reference" and d["value"] == pytest.approx(50.0) and d["refs"][1] == "floor"
    d = service.add_dimension("pivot_top", "swingarm/datum/pivot", "ref:top")["dimension"]
    assert d["value"] == pytest.approx(0.0) and d["refs"][1] == "Top plane"
    c = service.add_constraint("level", "parallel", "ref:floor", "ref:top")["constraint"]
    assert c["status"] == "ok"
    ann = service.assembly["annotations"]
    assert [r["name"] for r in ann["references"]] == ["floor", "centre"]
    dim = next(x for x in ann["dimensions"] if x["name"] == "pivot_floor")
    assert dim["anchors"][1][0] == ""  # a world anchor: the viewer draws it where it is
    assert service.list_assembly()["references"] == {"floor": "plane on top", "centre": "axis on front"}

    # refused: a ref that is not there, a joint to a reference, a primary plane's name, a bad placement
    from gusset.service import ServiceError

    with pytest.raises(ServiceError, match="no reference 'nope'"):
        service.add_dimension("bad", "ref:nope", "ref:top")
    with pytest.raises(ServiceError, match="joints connect components only"):
        service.add_joint("rigid", "ref:floor", "axle", name="bad")
    with pytest.raises(ServiceError, match="primary plane"):
        service.add_reference("top", "plane", "front")
    with pytest.raises(ServiceError, match="along must be"):
        service.add_reference("bad", "axis", "top", along="z")

    # the same name replaces; a rename follows into the dimensions; removing takes what measures to it
    service.add_reference("floor", "plane", "top", offset=-60)
    assert next(x for x in service.assembly["annotations"]["dimensions"]
                if x["name"] == "pivot_floor")["value"] == pytest.approx(60.0)
    service.rename_annotation("floor", "ground")
    text = (swingarm / "assembly.py").read_text(encoding="utf-8")
    assert 'reference("ground")' in text and "floor" not in text.replace("pivot_floor", "")
    out = service.remove("ground")
    assert set(out["changed"]) == {"ground", "pivot_floor", "level"}
    assert "pivot_top" in {x["name"] for x in service.assembly["annotations"]["dimensions"]}
    service.undo()
    assert "ground" in {r["name"] for r in service.assembly["annotations"]["references"]}


def test_task_diff_lists_references():
    from gusset.taskdiff import _annotation_changes

    before = {"references": []}
    after = {"references": [{"name": "floor", "kind": "plane", "on": "top", "at": [0, 0], "offset": -50,
                             "origin": [0, 0, -50], "z": [0, 0, 1]}]}
    out = _annotation_changes(before, after, {}, {})
    assert out[0]["kind"] == "reference" and out[0]["change"] == "added" and out[0]["point"] == [0, 0, -50]
    assert "floor" in out[0]["text"] and out[0]["instances"] == []

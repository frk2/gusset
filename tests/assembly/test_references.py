"""Reference geometry: the assembly's own points, axes, planes and lines, each placed on a primary plane and left
floating until dimensions place it. The math, the solver, the model, assembly.py edits, the kernel's measurements,
the tools and the task diff."""

import shutil

import pytest

from gusset.assembly import model
from gusset.assembly import source as src
from gusset.assembly.annotations import references, solve_references, tolerances
from gusset.assembly.references import (
    BUILTIN,
    PRIMARY,
    GeometryError,
    check,
    frame,
    free,
    place,
    primary_frame,
    start,
)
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


def test_the_origin_is_a_built_in_point():
    assert primary_frame("origin") == {"kind": "point", "origin": [0, 0, 0], "z": [0, 0, 1], "x": [1, 0, 0]}
    assert BUILTIN == ("top", "front", "right", "origin")


def test_where_each_kind_starts_and_its_freedom():
    p = frame("plane", "front", 45)
    assert p["origin"] == [0, -45, 0] and p["z"] == [0, -1, 0]
    assert free(check("plane", "front", 45)) == 1 and free(check("plane", "top", (10, 30), about="x")) == 2
    tilted = frame("plane", "top", (10, 90), about="x")
    assert tilted["z"] == pytest.approx([0, -1, 0]) and tilted["origin"] == pytest.approx([0, -10, 0])
    a = frame("axis", "top", (40, 10))
    assert a["origin"] == [40, 10, 0] and a["z"] == [0, 0, 1]
    along = frame("axis", "front", (5, 20), along="z")
    assert along["origin"] == pytest.approx([5, 0, 20]) and along["z"] == pytest.approx([0, 0, 1])
    assert free(check("axis", "front", (5, 20), along="z")) == 2
    assert frame("point", "right", (1, 2))["origin"] == [0, 1, 2] and free(check("point", "right")) == 2
    ln = frame("line", "top", ((0, 0), (30, 40)))
    assert ln["ends"] == [[0, 0, 0], [30, 40, 0]] and ln["length"] == 50 and free(check("line", "top")) == 4
    # an in-plane axis moved by its free values: offset square to it, then its angle in the plane
    spec = check("axis", "top", (10, 5), along="x")
    assert start(spec) == pytest.approx([5, 0])
    moved = place(spec, [5, 90])
    assert moved["z"] == pytest.approx([0, 1, 0]) and moved["origin"] == pytest.approx([-5, 10, 0])


def test_a_file_from_before_references_floated_reads_as_where_they_start():
    assert check("plane", "front", offset=45)["near"] == 45
    assert check("plane", "top", offset=10, tilt=30, about="y") == {"kind": "plane", "on": "top", "near": (10, 30),
                                                                    "about": "y"}
    assert check("point", "right", at=(1, 2), offset=-3) == {"kind": "point", "on": "right", "near": (1, 2),
                                                             "offset": -3}
    assert frame("point", "right", at=(1, 2), offset=-3)["origin"] == [-3, 1, 2]


@pytest.mark.parametrize("args, kw, why", [
    (("plane", 3), {}, "primary plane"),
    (("point", "origin"), {}, "must be a plane"),
    (("axis", "top", (1, 2), "z"), {}, "along must be"),
    (("plane", "front", None, None, "y"), {"tilt": 10}, "about must be"),
    (("point", "top", (1,)), {}, "near must be"),
    (("line", "top", ((1, 2),)), {}, "near must be its two ends"),
    (("point", "top"), {"tilt": 5}, "tilt and about are for a plane"),
])
def test_bad_placements_are_refused(args, kw, why):
    with pytest.raises(GeometryError, match=why):
        check(*args, **kw)


# ------------------------------------------------------------------ the solver
def _solve(asm):
    out = solve_references(asm, {}, {}, tolerances())
    return out, {r["name"]: r for r in references(asm, out)}


def test_dimensions_place_a_floating_point_until_it_is_fixed():
    asm = model.Assembly("t")
    asm.point("p", "top", near=(40, 10))
    _out, refs = _solve(asm)
    assert refs["p"]["origin"] == [40, 10, 0] and refs["p"]["free"] == 2 and refs["p"]["status"] == "free"
    asm.dimension("to_right", model.reference("p"), model.reference("right"), value=20)
    _out, refs = _solve(asm)
    assert refs["p"]["origin"] == pytest.approx([20, 10, 0]) and refs["p"]["free"] == 1  # the least move: y stays
    asm.dimension("to_front", model.reference("p"), model.reference("front"), value=15)
    asm.dimension("variable", model.reference("p"), model.reference("right"))  # display only: never drives
    out, refs = _solve(asm)
    assert refs["p"]["origin"] == pytest.approx([20, 15, 0]) and refs["p"]["free"] == 0
    assert refs["p"]["status"] == "fixed" and refs["p"]["driven_by"] == ["to_right", "to_front"]
    # one more over-defines it: the last one is left out, the others still hold
    asm.dimension("again", model.reference("p"), model.reference("right"), value=30)
    out, refs = _solve(asm)
    assert refs["p"]["origin"] == pytest.approx([20, 15, 0])
    assert list(out["conflicts"]) == ["dimension:again"] and "to_right" in out["conflicts"]["dimension:again"]


def test_axis_plane_and_line_float_and_are_placed():
    asm = model.Assembly("t")
    asm.axis("ax", "top", near=(5, 5))
    asm.plane("pl", "front", near=12)
    asm.plane("tilt", "top", near=(10, 0), about="x")
    asm.line("ln", "top", near=((0, 0), (60, 20)))
    asm.dimension("ax_x", model.reference("ax"), model.reference("right"), value=30)
    asm.dimension("pl_y", model.reference("pl"), model.reference("front"), value=45)
    asm.dimension("tilt_a", model.reference("tilt"), model.reference("top"), kind="angle", value=30)
    asm.dimension("len", model.reference("ln"), value=80)
    asm.constrain("start_on_ax", "coincident", model.reference("ln", "start"), model.reference("ax"))
    asm.constrain("level", "parallel", model.reference("ln"), model.reference("front"))
    out, refs = _solve(asm)
    assert not out["conflicts"] and not out["errors"]
    assert refs["ax"]["origin"][0] == pytest.approx(30) and refs["ax"]["free"] == 1
    assert refs["pl"]["origin"] == pytest.approx([0, -45, 0]) and refs["pl"]["free"] == 0
    assert refs["tilt"]["z"] == pytest.approx([0, -0.5, 0.866025], abs=1e-5) and refs["tilt"]["free"] == 1
    a, b = refs["ln"]["ends"]
    assert refs["ln"]["length"] == pytest.approx(80) and b[1] == pytest.approx(a[1])  # level: along X
    assert a[:2] == pytest.approx(refs["ax"]["origin"][:2])  # its start on the axis (both moved, the least)
    assert asm.dimensions["len"].kind == "length"


def test_midpoint_and_equal_place_lines_and_points():
    """The two constraint kinds that only reference geometry has: a point at a line's middle, two lines of one
    length (Scratchpad mockup "Constrain two references")."""
    asm = model.Assembly("t")
    asm.line("a", "top", near=((0, 0), (60, 0)))
    asm.line("b", "top", near=((0, 20), (30, 30)))
    asm.point("p", "top", near=(10, 40))
    asm.constrain("same", "equal", model.reference("a"), model.reference("b"))
    asm.constrain("middle", "midpoint", model.reference("p"), model.reference("a"))
    out, refs = _solve(asm)
    assert not out["conflicts"] and not out["errors"]
    assert refs["a"]["length"] == pytest.approx(refs["b"]["length"], abs=1e-6)
    a0, a1 = refs["a"]["ends"]
    assert refs["p"]["origin"] == pytest.approx([(a0[i] + a1[i]) / 2 for i in range(3)], abs=1e-6)
    # the point goes where line a goes: fixing a's ends fixes it
    asm.dimension("a_start", model.reference("a", "start"), model.reference("origin"), value=0)
    asm.constrain("a_end", "coincident", model.reference("a", "end"), model.reference("front"))
    asm.dimension("a_len", model.reference("a"), value=50)
    asm.constrain("a_level", "parallel", model.reference("a"), model.reference("front"))
    out, refs = _solve(asm)
    assert refs["p"]["origin"] == pytest.approx([25, 0, 0], abs=1e-6) and refs["p"]["free"] == 0
    assert refs["b"]["length"] == pytest.approx(50, abs=1e-6)
    # midpoint and equal are for reference lines: on a primary plane they cannot be measured
    asm.constrain("bad", "equal", model.reference("a"), model.reference("top"))
    out, _ = _solve(asm)
    assert "constraint:bad" in out["errors"] and "two reference lines" in out["errors"]["constraint:bad"]


def test_symmetric_mirrors_two_references_about_a_plane_or_axis():
    """Two points, two lines, two axes, two planes mirrored about a plane, an axis or a line (decided with Faraz on
    2026-12-08, Scratchpad mockup "Symmetric constraint", Q1 A)."""
    asm = model.Assembly("t")
    asm.point("p", "top", near=(-30, 12))
    asm.point("q", "top", near=(25, 5))
    asm.constrain("sym", "symmetric", model.reference("p"), model.reference("q"), about=model.reference("right"))
    out, refs = _solve(asm)
    assert not out["conflicts"] and not out["errors"]
    p, q = refs["p"]["origin"], refs["q"]["origin"]
    assert q == pytest.approx([-p[0], p[1], 0], abs=1e-6)
    assert refs["q"]["driven_by"] == ["sym"]
    # fixing p fixes q
    asm.dimension("px", model.reference("p"), model.reference("right"), value=40)
    asm.dimension("py", model.reference("p"), model.reference("front"), value=10)
    out, refs = _solve(asm)
    assert refs["q"]["free"] == 0 and refs["q"]["origin"] == pytest.approx([40, 10, 0], abs=1e-6)
    assert refs["p"]["origin"] == pytest.approx([-40, 10, 0], abs=1e-6)

    # two lines about a reference axis lying in the Top plane: each end mirrors an end (the nearer way round)
    asm = model.Assembly("t")
    asm.axis("c", "top", near=(0, 0), along="y")
    asm.line("l", "top", near=((-50, 0), (-10, 30)))
    asm.line("r", "top", near=((12, 28), (45, 2)))
    asm.constrain("sym", "symmetric", model.reference("l"), model.reference("r"), about=model.reference("c"))
    out, refs = _solve(asm)
    assert not out["conflicts"] and not out["errors"]
    (l0, l1), (r0, r1) = refs["l"]["ends"], refs["r"]["ends"]
    ax = refs["c"]
    def mirror(pt):  # a half turn about the axis
        o, d = ax["origin"], ax["z"]
        t = sum((pt[i] - o[i]) * d[i] for i in range(3))
        return [2 * (o[i] + t * d[i]) - pt[i] for i in range(3)]
    got, want = sorted([r0, r1]), sorted([mirror(l0), mirror(l1)])
    assert got[0] + got[1] == pytest.approx(want[0] + want[1], abs=1e-6)

    # two planes about a third: a floating plane between two fixed ones lands in the middle
    asm = model.Assembly("t")
    asm.plane("a", "front", near=10)
    asm.plane("b", "front", near=50)
    asm.plane("mid", "front", near=20)
    asm.dimension("a_at", model.reference("a"), model.reference("front"), value=10)
    asm.dimension("b_at", model.reference("b"), model.reference("front"), value=50)
    asm.constrain("sym", "symmetric", model.reference("a"), model.reference("b"), about=model.reference("mid"))
    out, refs = _solve(asm)
    assert not out["conflicts"] and refs["mid"]["origin"] == pytest.approx([0, -30, 0], abs=1e-6)
    assert refs["mid"]["free"] == 0

    # two axes square to Top, about the Front plane
    asm = model.Assembly("t")
    asm.axis("u", "top", near=(10, 20))
    asm.axis("v", "top", near=(14, -15))
    asm.constrain("sym", "symmetric", model.reference("u"), model.reference("v"), about=model.reference("front"))
    out, refs = _solve(asm)
    u, v = refs["u"]["origin"], refs["v"]["origin"]
    assert not out["conflicts"] and v[:2] == pytest.approx([u[0], -u[1]], abs=1e-6)

    # a point and a plane cannot be symmetric; nor two points about a point; about= only with symmetric
    asm.point("pt", "top", near=(1, 1))
    asm.constrain("bad", "symmetric", model.reference("pt"), model.reference("top"), about=model.reference("u"))
    asm.constrain("bad2", "symmetric", model.reference("pt"), model.reference("origin"),
                  about=model.reference("origin"))
    out, _ = _solve(asm)
    assert "two of one kind" in out["errors"]["constraint:bad"]
    assert "about a plane, axis or line" in out["errors"]["constraint:bad2"]
    with pytest.raises(model.AssemblyError, match="needs about"):
        asm.constrain("x", "symmetric", model.reference("u"), model.reference("v"))
    with pytest.raises(model.AssemblyError, match="about= is for a symmetric"):
        asm.constrain("y", "parallel", model.reference("u"), model.reference("v"), about=model.reference("top"))


def test_symmetric_in_assembly_py_and_its_badge():
    def ref(n):
        return {"kind": "reference", "name": n}

    code = src.constraint_code("symmetric_1", "symmetric", ref("p"), ref("q"), about=ref("right"))
    assert code == ('ASSEMBLY.constrain("symmetric_1", "symmetric", reference("p"), reference("q"), '
                    'about=reference("right"))')
    with pytest.raises(src.SourceError, match="needs about"):
        src.constraint_code("s", "symmetric", ref("p"), ref("q"))
    # the kernel's check: measured off, then holding, with the badge's place on the mirror
    from gusset.assembly.annotations import measure

    asm = model.Assembly("t")
    asm.point("p", "top", near=(-30, 12))
    asm.point("q", "top", near=(25, 5))
    asm.constrain("symmetric_1", "symmetric", model.reference("p"), model.reference("q"),
                  about=model.reference("right"))
    ann, findings = measure(asm, {}, {})
    c = ann["constraints"][0]
    assert c["status"] == "ok" and c["symbol"] == "⇋" and c["about"] == "Right plane"
    assert c["mirror"][1][0] == pytest.approx(0, abs=1e-6)  # on the Right plane
    assert asm.constraints["symmetric_1"].to_dict()["about"]["name"] == "right"


@pytest.mark.parametrize("a, b, offered", [
    (("point", "top", (5, 5)), "origin", ["coincident:Coincident"]),
    (("point", "top", (5, 5)), "top", ["coincident:On plane"]),
    (("point", "front", (5, 5)), ("line", "top", ((0, 0), (40, 0))), ["coincident:On line", "midpoint:Midpoint"]),
    (("point", "top", (5, 5)), ("axis", "top", (0, 0)), ["coincident:On axis"]),
    (("axis", "top", (5, 5)), ("axis", "top", (0, 0)),
     ["parallel:Parallel", "perpendicular:Perpendicular", "coaxial:Concentric"]),
    (("line", "top", ((0, 0), (10, 10))), ("line", "top", ((0, 5), (20, 0))),
     ["parallel:Parallel", "perpendicular:Perpendicular", "coincident:Collinear", "equal:Equal length"]),
    (("line", "top", ((0, 0), (10, 10))), "front", ["parallel:Parallel", "perpendicular:Perpendicular",
                                                     "coincident:In plane"]),
    (("plane", "front", 12), "right", ["parallel:Parallel", "perpendicular:Perpendicular", "coincident:Coincident"]),
])
def test_what_two_references_offer(a, b, offered):
    from gusset.assembly.measure import pair_offer

    asm = model.Assembly("t")
    names = []
    for i, side in enumerate((a, b)):
        if isinstance(side, str):
            names.append(side)
            continue
        kind, on, near = side
        getattr(asm, kind)(f"r{i}", on, near=near)
        names.append(f"r{i}")
    from gusset.assembly.annotations import _simple, reference_frame

    els = [_simple(model.reference(n), reference_frame(model.reference(n), asm)) for n in names]
    tol = tolerances()
    got = pair_offer(els[0], els[1], tol["parallel"], tol["constraint_distance"], tol["constraint_angle"], True)
    assert [f"{c['kind']}:{c['label']}" for c in got["constraints"]] == offered
    assert not any(c["agent"] for c in got["constraints"])  # a reference moves: every one adds directly
    # two things nothing can change (the Origin and a primary plane): only what holds now
    fixed = [_simple(model.reference(n), reference_frame(model.reference(n), asm)) for n in ("origin", "top")]
    got = pair_offer(*fixed, tol["parallel"], tol["constraint_distance"], tol["constraint_angle"], False, False)
    assert [c["label"] for c in got["constraints"]] == ["On plane"] and got["constraints"][0]["holds"]
    planes = [_simple(model.reference(n), reference_frame(model.reference(n), asm)) for n in ("top", "front")]
    got = pair_offer(*planes, tol["parallel"], tol["constraint_distance"], tol["constraint_angle"], False, False)
    assert [c["kind"] for c in got["constraints"]] == ["perpendicular"]


def test_two_fixed_parts_offer_every_constraint_the_agent_makes_hold():
    """A part's faces, edges and vertices are fixed: every constraint of the pair is offered, one that does not hold
    now marked ``agent`` (decided with Faraz on 2026-12-08, "Constrain any two" Q1 A); a straight edge is a line."""
    from gusset.assembly.measure import Simple, constraint_options, pair_offer

    tol = tolerances()
    top = Simple("plane", [0, 0, 5], [0, 0, 1], "plate · face 1")
    side = Simple("plane", [10, 0, 0], [1, 0, 0], "bracket · face 13")
    got = pair_offer(top, side, tol["parallel"], tol["constraint_distance"], tol["constraint_angle"], False)
    assert {c["kind"]: (c["holds"], c["agent"]) for c in got["constraints"]} == {
        "parallel": (False, True), "perpendicular": (True, False), "coincident": (False, True)}
    assert [d["kind"] for d in got["dimensions"]] == ["angle"]
    edge = Simple("axis", [0, 0, 2.5], [0, 0, 1], "plate · edge 40", [[0, 0, 0], [0, 0, 5]])
    vertex = Simple("point", [0, 0, 5], [0, 0, 1], "plate · vertex 3")
    assert [c["label"] for c in constraint_options(vertex, edge)] == ["On line", "Midpoint"]
    got = pair_offer(vertex, edge, tol["parallel"], tol["constraint_distance"], tol["constraint_angle"], False)
    assert {c["kind"]: c["agent"] for c in got["constraints"]} == {"coincident": False, "midpoint": True}


def test_a_straight_part_edge_is_measured_as_a_line():
    """The kernel measures a part's straight edge with its two ends (midpoint, equal length), placed."""
    from build123d import Box
    from OCP.gp import gp_Trsf, gp_Vec

    from gusset.assembly.annotations import _line_ends

    box = Box(10, 20, 30)
    move = gp_Trsf()
    move.SetTranslation(gp_Vec(100, 0, 0))
    lines = [_line_ends(e.wrapped, move) for e in box.edges()]
    assert all(e is not None for e in lines)
    assert sorted(round(abs(b[2] - a[2])) for a, b in lines)[-1] == 30
    assert all(abs(abs(a[0]) - 100) <= 5 for a, _b in lines)
    from build123d import Cylinder

    assert any(_line_ends(e.wrapped, move) is None for e in Cylinder(5, 10).edges())


def test_a_reference_follows_a_part_that_changes(service, swingarm):
    """A dimension from a floating plane to a part's datum keeps holding when the part changes."""
    service.add_reference("rear", "plane", "right", near=-300)
    d = service.add_dimension("axle_rear", "swingarm/datum/axle", "ref:rear", value=25)["dimension"]
    assert d["status"] == "ok" and d["value"] == pytest.approx(25) and d["drives"] == ["rear"]

    def where():
        ann = service.assembly["annotations"]
        axle = next(x for x in ann["dimensions"] if x["name"] == "axle_rear")
        rear = next(r for r in ann["references"] if r["name"] == "rear")
        return axle, rear

    axle, rear = where()
    x0 = rear["origin"][0]
    assert rear["status"] == "fixed" and rear["z"] == [1, 0, 0]
    # the part changes: the axle hole moves 30 mm toward the pivot; the plane follows it
    service.edit_part("swingarm", find="373.8, 200, 30", replace="373.8, 200, 60")
    axle, rear = where()
    assert axle["status"] == "ok" and axle["value"] == pytest.approx(25)
    assert abs(rear["origin"][0] - x0) == pytest.approx(30)


# ------------------------------------------------------------------ the model
def test_model_references():
    asm = model.Assembly("t")
    asm.add("a")
    asm.plane("floor", "top", near=-50)
    asm.axis("centre", "front", near=(0, 0), along="x")
    asm.point("mark", "right", near=(10, 20))
    asm.line("edge_line", "top", near=((0, 0), (10, 0)))
    assert [r.kind for r in asm.references.values()] == ["plane", "axis", "point", "line"]
    with pytest.raises(model.AssemblyError, match="already used"):
        asm.plane("a", "top")
    with pytest.raises(model.AssemblyError, match="built-in reference"):
        asm.plane("top", "front")
    with pytest.raises(model.AssemblyError, match="built-in reference"):
        asm.point("origin", "top")
    with pytest.raises(model.AssemblyError, match="point of a line"):
        model.reference("edge_line", "corner")
    d = asm.dimension("height", model.reference("floor"), model.frame("a", "axis"))
    assert d.error is None and d.refs[0].label() == "floor" and model.reference("top").label() == "Top plane"
    assert model.reference("origin").label() == "Origin"
    assert model.reference("edge_line", "end").label() == "edge_line end"
    assert "a length is of a reference line" in asm.dimension("bad", model.reference("mark"), kind="length").error
    j = asm.rigid("held", model.reference("floor"), model.origin("a"))
    assert "joints connect components only" in j.error
    assert asm.to_dict()["references"][0] == {"name": "floor", "kind": "plane", "on": "top", "near": -50.0,
                                              "line": asm.references["floor"].line, "about": None}


# ------------------------------------------------------------ assembly.py edits
def test_code_and_its_section():
    assert src.reference_code("plane_1", "plane", "front", 45) == 'ASSEMBLY.plane("plane_1", "front", near=45)'
    assert src.reference_code("axis_1", "axis", "top", (40, 10)) == 'ASSEMBLY.axis("axis_1", "top", near=(40, 10))'
    assert (src.reference_code("p", "plane", "top", (5, 30), about="y") ==
            'ASSEMBLY.plane("p", "top", about="y", near=(5, 30))')
    assert (src.reference_code("l", "line", "top", ((0, 0), (60, 20.5))) ==
            'ASSEMBLY.line("l", "top", near=((0, 0), (60, 20.5)))')
    assert src.ref_code({"kind": "reference", "name": "l", "at": "end"}) == 'reference("l", "end")'
    text = SWINGARM.joinpath("assembly.py").read_text(encoding="utf-8")
    text = src.insert(text, src.reference_code("plane_1", "plane", "front", 45), "reference")
    text = src.insert(text, src.reference_code("axis_1", "axis", "top", (1, 2)), "reference")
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
    # a file with the section's earlier heading keeps one section
    old = text.replace(src.REFERENCES_MARKER, src.REFERENCES_MARKERS[1])
    more = src.insert(old, src.reference_code("point_9", "point", "top", (1, 1)), "reference")
    assert src.REFERENCES_MARKER not in more and more.count("# reference geometry") == 1


# --------------------------------------------------------- kernel and tools
def test_tools_place_references(service, swingarm):
    out = service.add_reference("floor", "plane", "top", near=-50)
    assert out["code"] == ['ASSEMBLY.plane("floor", "top", near=-50)']
    assert out["reference"]["origin"] == [0, 0, -50] and out["reference"]["free"] == 1
    service.add_reference("centre", "axis", "front", near=[0, 0], along="x")
    service.add_reference("guide", "line", "top", near=[[0, 0], [40, 0]])
    d = service.add_dimension("pivot_floor", "swingarm/datum/pivot", "ref:floor")["dimension"]
    assert d["status"] == "reference" and d["value"] == pytest.approx(50.0) and d["refs"][1] == "floor"
    d = service.add_dimension("pivot_top", "swingarm/datum/pivot", "ref:top")["dimension"]
    assert d["value"] == pytest.approx(0.0) and d["refs"][1] == "Top plane"
    c = service.add_constraint("level", "parallel", "ref:floor", "ref:top")["constraint"]
    assert c["status"] == "ok"
    d = service.add_dimension("guide_len", "ref:guide", value=60)["dimension"]
    assert d["kind"] == "length" and d["value"] == pytest.approx(60) and d["status"] == "ok"
    d = service.add_dimension("guide_end", "ref:guide/end", "ref:right", value=70)["dimension"]
    assert d["value"] == pytest.approx(70) and d["refs"][0] == "guide end"
    ann = service.assembly["annotations"]
    assert [r["name"] for r in ann["references"]] == ["floor", "centre", "guide"]
    dim = next(x for x in ann["dimensions"] if x["name"] == "pivot_floor")
    assert dim["anchors"][1][0] == ""  # a world anchor: the viewer draws it where it is
    assert service.list_assembly()["references"] == {"floor": "plane on top, 1 of 1 free",
                                                     "centre": "axis on front, 2 of 2 free",
                                                     "guide": "line on top, 2 of 4 free"}

    # a driving dimension places the plane: no part changes, and its value acts directly
    service.set_dimension("pivot_floor", 80)
    floor = next(r for r in service.assembly["annotations"]["references"] if r["name"] == "floor")
    pivot = next(x for x in service.assembly["annotations"]["dimensions"] if x["name"] == "pivot_floor")
    assert pivot["status"] == "ok" and pivot["value"] == pytest.approx(80) and floor["status"] == "fixed"

    from gusset.service import ServiceError

    # one that over-defines it is refused and undone
    with pytest.raises(ServiceError, match="over-defines floor"):
        service.add_dimension("again", "ref:floor", "ref:top", value=10)
    assert "again" not in (swingarm / "assembly.py").read_text(encoding="utf-8")
    # refused: a ref that is not there, a joint to a reference, a primary plane's name, a bad placement
    with pytest.raises(ServiceError, match="no reference 'nope'"):
        service.add_dimension("bad", "ref:nope", "ref:top")
    with pytest.raises(ServiceError, match="only a reference line has a point"):
        service.add_dimension("bad", "ref:floor/end", "ref:top")
    with pytest.raises(ServiceError, match="joints connect components only"):
        service.add_joint("rigid", "ref:floor", "axle", name="bad")
    with pytest.raises(ServiceError, match="primary plane"):
        service.add_reference("top", "plane", "front")
    with pytest.raises(ServiceError, match="along must be"):
        service.add_reference("bad", "axis", "top", along="z")

    # the same name replaces; a rename follows into the dimensions; removing takes what measures to it
    service.add_reference("floor", "plane", "top", near=-60)
    assert next(x for x in service.assembly["annotations"]["dimensions"]
                if x["name"] == "pivot_floor")["value"] == pytest.approx(80.0)  # still placed by its dimension
    service.rename_annotation("floor", "ground")
    text = (swingarm / "assembly.py").read_text(encoding="utf-8")
    assert 'reference("ground")' in text and "floor" not in text.replace("pivot_floor", "")
    out = service.remove("ground")
    assert set(out["changed"]) == {"ground", "pivot_floor", "level"}
    assert "pivot_top" in {x["name"] for x in service.assembly["annotations"]["dimensions"]}
    service.undo()
    assert "ground" in {r["name"] for r in service.assembly["annotations"]["references"]}

    # symmetric: two points about the axis, its mirror given as about=; it follows a rename and goes with the axis
    service.add_reference("p1", "point", "front", near=[10, 30])
    service.add_reference("p2", "point", "front", near=[25, -20])
    c = service.add_constraint("symmetric_1", "symmetric", "ref:p1", "ref:p2", about="ref:centre")["constraint"]
    assert c["status"] == "ok" and c["about"] == "centre"
    text = (swingarm / "assembly.py").read_text(encoding="utf-8")
    assert ('ASSEMBLY.constrain("symmetric_1", "symmetric", reference("p1"), reference("p2"), '
            'about=reference("centre"))') in text
    with pytest.raises(ServiceError, match="needs about"):
        service.add_constraint("bad", "symmetric", "ref:p1", "ref:p2")
    service.rename_annotation("centre", "mid")
    assert 'about=reference("mid")' in (swingarm / "assembly.py").read_text(encoding="utf-8")
    assert set(service.remove("mid")["changed"]) == {"mid", "symmetric_1"}


def test_task_diff_lists_references():
    from gusset.taskdiff import _annotation_changes

    before = {"references": []}
    after = {"references": [{"name": "floor", "kind": "plane", "on": "top", "near": -50,
                             "origin": [0, 0, -50], "z": [0, 0, 1]}]}
    out = _annotation_changes(before, after, {}, {})
    assert out[0]["kind"] == "reference" and out[0]["change"] == "added" and out[0]["point"] == [0, 0, -50]
    assert "floor" in out[0]["text"] and out[0]["instances"] == []


def test_references_and_dimensions_in_an_empty_project(tmp_path, kernel):
    """A new project (no part, no assembly.py): the first reference creates assembly.py, and dimensions measure from
    the origin and the primary planes; nothing asks for a part first."""
    from gusset.service import ProjectService, ServiceError

    root = tmp_path / "empty"
    (root / "parts").mkdir(parents=True)
    (root / "components").mkdir()
    (root / "gusset.toml").write_text('[project]\nname = "empty"\nunits = "mm"\n', encoding="utf-8")
    s = ProjectService(root, kernel)
    s.regen()
    assert s.assembly is None and not (root / "assembly.py").exists()
    with pytest.raises(ServiceError, match="built-in reference"):
        s.add_reference("origin", "point", "top")
    out = s.add_reference("point_1", "point", "top", near=[10, 5])
    assert (root / "assembly.py").is_file() and out["reference"]["free"] == 2
    assert s.assembly["ok"] and s.assembly["instances"] == []
    s.add_reference("line_1", "line", "front", near=[[0, 0], [30, 0]])
    d = s.add_dimension("from_origin", "ref:point_1", "ref:origin", value=25)["dimension"]
    assert d["status"] == "ok" and d["value"] == pytest.approx(25)
    s.add_dimension("x", "ref:point_1", "ref:right", value=15)
    refs = {r["name"]: r for r in s.assembly["annotations"]["references"]}
    assert refs["point_1"]["origin"] == pytest.approx([15, 20, 0]) and refs["point_1"]["status"] == "fixed"
    assert 'reference("origin")' in (root / "assembly.py").read_text(encoding="utf-8")
    c = s.add_constraint("flat", "parallel", "ref:line_1", "ref:top")["constraint"]
    assert c["status"] == "ok"
    with pytest.raises(ServiceError, match="ref:origin"):
        s.add_dimension("bad", "ref:nowhere", "ref:origin")
    s.history.undo()  # one step each; the first undo takes the constraint away
    assert "flat" not in (root / "assembly.py").read_text(encoding="utf-8")


def test_an_empty_project_dimension_before_any_reference(tmp_path, kernel):
    """A dimension between built-in references alone also creates assembly.py."""
    from gusset.service import ProjectService

    root = tmp_path / "empty2"
    root.mkdir()
    (root / "gusset.toml").write_text('[project]\nname = "empty2"\nunits = "mm"\n', encoding="utf-8")
    s = ProjectService(root, kernel)
    d = s.add_dimension("check", "ref:origin", "ref:top")["dimension"]
    assert d["value"] == pytest.approx(0) and (root / "assembly.py").is_file()


def _edge_along_y(shape, x, z):
    """The index of the straight edge of ``shape`` along Y through (x, *, z)."""
    from OCP.BRep import BRep_Tool
    from OCP.TopAbs import TopAbs_EDGE
    from OCP.TopExp import TopExp
    from OCP.TopoDS import TopoDS

    from gusset.geometry import indexed_map

    m = indexed_map(shape, TopAbs_EDGE)
    for i in range(1, m.Extent() + 1):
        e = TopoDS.Edge(m.FindKey(i))
        a, b = (BRep_Tool.Pnt_s(v) for v in (TopExp.FirstVertex_s(e), TopExp.LastVertex_s(e)))
        if all(abs(p.X() - x) < 1e-6 and abs(p.Z() - z) < 1e-6 for p in (a, b)) and abs(a.Y() - b.Y()) > 1:
            return i
    raise AssertionError(f"no edge along Y at x={x}, z={z}")


def test_a_polyline_is_lines_joined_end_to_end(tmp_path, kernel):
    """The Line tool's chain: one line per segment, each end coincident with the next start, a vertex held on a
    part's edge where it crosses the plane and one on an existing point, the last closing on the first; one step."""
    from gusset.service import ProjectService, ServiceError

    root = tmp_path / "bracket"
    shutil.copytree(REPO / "examples" / "demo_bracket", root, ignore=shutil.ignore_patterns(".gusset", "exports"))
    s = ProjectService(root, kernel)
    s.regen()
    s.add_reference("point_1", "point", "front", near=[-10, 20])
    edge = _edge_along_y(s._source_shape("base_plate"), 40, 0)  # the plate's +X bottom edge pierces Front at (40, 0)
    steps = len(s.history.steps())
    out = s.add_polyline("front", [[0, 20], [40, 0], [-10, 20], [-20, -10]],
                         joins=[{"at": 1, "to": f"base_plate/edge/{edge}"}, {"at": 2, "to": "ref:point_1"},
                                {"at": 3, "to": {"vertex": 0}}])
    assert out["lines"] == ["line_1", "line_2", "line_3"]
    assert out["constraints"] == [f"coincident_{i}" for i in range(1, 6)]
    text = (root / "assembly.py").read_text(encoding="utf-8")
    assert 'ASSEMBLY.line("line_2", "front", near=((40, 0), (-10, 20)))' in text
    assert ('ASSEMBLY.constrain("coincident_1", "coincident", reference("line_1", "end"), '
            'reference("line_2", "start"))') in text
    assert f'reference("line_1", "end"), edge("base_plate", {edge}' in text
    assert 'reference("line_2", "end"), reference("point_1"))' in text
    assert 'reference("line_3", "end"), reference("line_1", "start"))' in text
    cons = {c["name"]: c for c in s.assembly["annotations"]["constraints"]}
    assert all(cons[n]["status"] == "ok" for n in out["constraints"]), cons
    refs = {r["name"]: r for r in s.assembly["annotations"]["references"]}
    # the vertex on the edge is pinned there: line_1's end and line_2's start do not move
    assert refs["line_1"]["ends"][1] == pytest.approx([40, 0, 0])
    assert refs["line_2"]["ends"][0] == pytest.approx([40, 0, 0])
    assert refs["line_3"]["ends"][1] == pytest.approx(refs["line_1"]["ends"][0])
    # left free: the first vertex (line_1's start, line_3's end) and the one on point_1 (line_2's end, line_3's start)
    assert [refs[n]["free"] for n in ("line_1", "line_2", "line_3", "point_1")] == [2, 2, 4, 2]
    assert len(s.history.steps()) == steps + 1
    s.history.undo()  # one step: every line and join goes
    text = (root / "assembly.py").read_text(encoding="utf-8")
    assert "line_1" not in text and "coincident_" not in text and "point_1" in text
    with pytest.raises(ServiceError, match="at least two"):
        s.add_polyline("front", [[0, 0]])
    with pytest.raises(ServiceError, match="same point"):
        s.add_polyline("front", [[0, 0], [0, 0]])
    with pytest.raises(ServiceError, match="a vertex is 0 to 1"):
        s.add_polyline("front", [[0, 0], [5, 0]], joins=[{"at": 2, "to": "ref:origin"}])


def test_a_reference_joined_where_it_snapped(tmp_path, kernel):
    """The Point and Axis tools' click: ``add_reference`` with no name takes the next id, and ``joins`` holds it
    coincident with what it snapped to, in the same undoable step; one that cannot hold is undone whole."""
    from gusset.service import ProjectService, ServiceError

    root = tmp_path / "joins"
    root.mkdir()
    (root / "gusset.toml").write_text('[project]\nname = "joins"\nunits = "mm"\n', encoding="utf-8")
    (root / "parts").mkdir()
    s = ProjectService(root, kernel)
    s.add_reference("plane_1", "plane", "right", near=40)
    steps = len(s.history.steps())
    out = s.add_reference(None, "point", "top", near=[1, 1], joins=["ref:origin"])
    assert out["name"] == "point_1" and out["constraints"] == ["coincident_1"]
    assert out["reference"]["origin"] == pytest.approx([0, 0, 0], abs=1e-6)
    assert len(s.history.steps()) == steps + 1
    out = s.add_reference(None, "axis", "top", near=[40, 1], joins=["ref:front"])  # square to Top, in Front
    assert out["name"] == "axis_1" and out["reference"]["free"] == 1
    assert out["reference"]["origin"][1] == pytest.approx(0, abs=1e-6)
    text = (root / "assembly.py").read_text(encoding="utf-8")
    assert 'ASSEMBLY.constrain("coincident_2", "coincident", reference("axis_1"), reference("front"))' in text
    s.history.undo()
    assert "axis_1" not in (root / "assembly.py").read_text(encoding="utf-8")
    # a join that cannot be measured is refused, and nothing is written
    with pytest.raises(ServiceError):
        s.add_reference(None, "point", "top", near=[0, 0], joins=["ref:origin", "ref:nothing_here"])
    assert "point_2" not in (root / "assembly.py").read_text(encoding="utf-8")


def test_unnamed_references():
    """A reference left unnamed gets an id of its kind and a number, and the viewport draws no tag for it."""
    from gusset.assembly.references import named, title

    assert not any(named(n) for n in ("point_1", "axis_2", "plane_10", "line_3", "origin", "top", ""))
    assert all(named(n) for n in ("pivot", "point_a", "line", "rail_2", "points_1"))
    assert title("line") == "Line"


def test_a_chain_is_one_line(tmp_path, kernel):
    """Lines joined end to end are one chain (each line's ``chain``); its own joints are marked so the viewer shows
    the chain as one line; ``remove`` takes the whole chain in one step."""
    from gusset.service import ProjectService

    root = tmp_path / "chain"
    root.mkdir()
    (root / "gusset.toml").write_text('[project]\nname = "chain"\nunits = "mm"\n', encoding="utf-8")
    (root / "parts").mkdir()
    s = ProjectService(root, kernel)
    s.add_reference("pivot", "point", "top", near=[-30, 0])
    s.add_polyline("top", [[0, 0], [20, 0], [20, 20], [0, 20]], joins=[{"at": 3, "to": {"vertex": 1}}])
    s.add_polyline("top", [[50, 0], [60, 0]])
    ann = s.assembly["annotations"]
    refs = {r["name"]: r for r in ann["references"]}
    assert [refs[n].get("chain") for n in ("line_1", "line_2", "line_3")] == [["line_1", "line_2", "line_3"]] * 3
    assert "chain" not in refs["line_4"] and "chain" not in refs["pivot"]
    # its freedom counted together: 2 per distinct vertex (3: the last of 4 points is held on the second), not 4 per
    # line
    assert [refs[n]["free"] for n in ("line_1", "line_2", "line_3")] == [4, 4, 4]
    assert refs["line_1"]["chain_free"] == 6
    cons = {c["name"]: c for c in ann["constraints"]}
    assert all(c.get("joins_chain") for c in cons.values()), cons  # 2 in the chain, one closing a loop on itself
    s.add_constraint("on_pivot", "coincident", "ref:line_4/start", "ref:pivot")
    assert not {c["name"]: c for c in s.assembly["annotations"]["constraints"]}["on_pivot"].get("joins_chain")
    steps = len(s.history.steps())
    out = s.remove(["line_1", "line_2", "line_3"])
    assert {"line_1", "line_2", "line_3", "coincident_1", "coincident_3"} <= set(out["changed"])
    text = (root / "assembly.py").read_text(encoding="utf-8")
    assert "line_1" not in text and "line_3" not in text and "coincident_" not in text and "line_4" in text
    assert len(s.history.steps()) == steps + 1
    s.history.undo()
    assert "line_3" in (root / "assembly.py").read_text(encoding="utf-8")


# ------------------------------------------------------------- on any face (Scratchpad "Sketch on any face")
def _flat_face(shape, normal, z=None):
    """The index of the flat face of ``shape`` with this outward normal (and centre height ``z``)."""
    from OCP.TopAbs import TopAbs_FACE

    from gusset.assembly.frames import flat_face_frame
    from gusset.geometry import indexed_map

    m = indexed_map(shape, TopAbs_FACE)
    for i in range(1, m.Extent() + 1):
        fr = flat_face_frame(m.FindKey(i))
        if fr and fr["z"] == pytest.approx(normal, abs=1e-6) and (z is None or fr["origin"][2] == pytest.approx(z)):
            return i, fr
    raise AssertionError(f"no flat face with normal {normal}")


def test_a_reference_on_a_part_face_follows_it(tmp_path, kernel):
    """Point, Axis, Plane and Line on a part's flat face: placed on its plane (a face parallel to Top takes X and Y,
    measured from the origin's foot; a slanted one u along its longest edge), written as face(...), following the
    face when the part changes; on a reference plane, moving with it; a round face refused; removing the plane
    removes what is on it (decided with Faraz on 2026-12-08: Scratchpad "Sketch on any face", all A)."""
    import math

    from gusset.service import ProjectService, ServiceError

    root = tmp_path / "bracket"
    shutil.copytree(REPO / "examples" / "demo_bracket", root, ignore=shutil.ignore_patterns(".gusset", "exports"))
    s = ProjectService(root, kernel)
    s.regen()
    top, _ = _flat_face(s._source_shape("base_plate"), [0, 0, 1], 8)
    out = s.add_reference("p_top", "point", f"base_plate/face/{top}", near=[10, 5])
    assert out["reference"]["origin"] == pytest.approx([10, 5, 8])
    assert out["reference"]["basis"]["names"] == ["x", "y"] and "error" not in out["reference"]
    text = (root / "assembly.py").read_text(encoding="utf-8")
    assert f'ASSEMBLY.point("p_top", face("base_plate", {top}, type="plane"' in text
    ax = s.add_reference("a_top", "axis", f"base_plate/face/{top}", near=[0, 20], along="y")["reference"]
    assert ax["z"] == pytest.approx([0, 1, 0]) and ax["origin"][2] == pytest.approx(8)
    pl = s.add_reference("pl_top", "plane", f"base_plate/face/{top}", near=12)["reference"]
    assert pl["origin"] == pytest.approx([0, 0, 20]) and pl["z"] == pytest.approx([0, 0, 1])
    ln = s.add_polyline(f"base_plate/face/{top}", [[0, 0], [20, 10]])["references"][0]
    assert [*ln["ends"][0], *ln["ends"][1]] == pytest.approx([0, 0, 8, 20, 10, 8])
    # a slanted chamfer face: u along its longest straight edge, v across it
    r = 1 / math.sqrt(2)
    cham, fr = _flat_face(s._source_shape("base_plate"), [r, 0, r])
    p = s.add_reference("p_cham", "point", f"base_plate/face/{cham}", near=[3, 0])["reference"]
    assert p["basis"]["names"] == ["u", "v"] and p["basis"]["u"] == pytest.approx([0, 1, 0])
    assert sum((p["origin"][i] - fr["origin"][i]) * fr["z"][i] for i in range(3)) == pytest.approx(0, abs=1e-6)
    tilted = s.add_reference("pl_cham", "plane", f"base_plate/face/{cham}", near=[0, 10], about="u")["reference"]
    assert tilted["about"] == "u" and "error" not in tilted
    # the part changes: the plate is 9 mm thick now, and what is on its top face rises with it
    s.edit_part("base_plate", find="L, W, T = 80, 60, 8", replace="L, W, T = 80, 60, 9")
    refs = {x["name"]: x for x in s.assembly["annotations"]["references"]}
    assert refs["p_top"]["origin"] == pytest.approx([10, 5, 9]) and "error" not in refs["p_top"]
    assert refs["pl_top"]["origin"] == pytest.approx([0, 0, 21])
    # on a reference plane: it moves with the plane a dimension places
    s.add_reference("shelf", "plane", "top", near=30)
    q = s.add_reference("q", "point", "ref:shelf", near=[5, 5])["reference"]
    assert q["origin"] == pytest.approx([5, 5, 30])
    s.add_dimension("shelf_height", "ref:origin", "ref:shelf", value=40)
    refs = {x["name"]: x for x in s.assembly["annotations"]["references"]}
    assert refs["q"]["origin"] == pytest.approx([5, 5, 40]) and refs["shelf"]["status"] == "fixed"
    assert 'ASSEMBLY.point("q", reference("shelf"), near=(5, 5))' in (root / "assembly.py").read_text(encoding="utf-8")
    # what is not a plane is refused
    bore = next(i for i in range(1, 60) if (s._ref(f"base_plate/face/{i}", what="ref on").get("signature") or {})
                .get("type") == "cylinder")
    with pytest.raises(ServiceError, match="not flat"):
        s.add_reference(None, "point", f"base_plate/face/{bore}", near=[0, 0])
    with pytest.raises(ServiceError, match="not a reference plane"):
        s.add_reference(None, "point", "ref:p_top", near=[0, 0])
    # renaming the plane renames it in what is on it; removing it removes them too
    s.rename_annotation("shelf", "deck")
    assert 'ASSEMBLY.point("q", reference("deck")' in (root / "assembly.py").read_text(encoding="utf-8")
    assert set(s.remove("deck")["changed"]) == {"deck", "q", "shelf_height"}
    text = (root / "assembly.py").read_text(encoding="utf-8")
    assert '"q"' not in text and '"deck"' not in text


def test_a_lost_face_keeps_its_place_and_is_an_error():
    """A face a rebuild lost: the reference keeps the plane its signature recorded, and says so."""
    from gusset.assembly.annotations import sketch_basis

    asm = model.Assembly("t")
    asm.add("plate")
    on = model.face("plate", 4, type="plane", center=(0, 0, 8), normal=(0, 0, 1)).to_dict()
    b, problem = sketch_basis(on, {}, asm, {})
    assert "not placed" in problem and b["origin"] == pytest.approx([0, 0, 8]) and b["names"] == ("x", "y")
    asm.point("p", model.face("plate", 4, type="plane", center=(0, 0, 8), normal=(0, 0, 1)), near=(1, 2))
    item = _solve(asm)[1]["p"]
    assert item["origin"] == pytest.approx([1, 2, 8]) and "not placed" in item["error"]
    with pytest.raises(model.AssemblyError, match="reference plane defined above"):
        asm.point("q", model.reference("nope"))


def test_a_reference_on_a_plane_datum(service, swingarm):
    """A part's plane datum is a sketch plane too; an axis datum is refused."""
    from gusset.service import ServiceError

    p = service.add_reference("mid", "point", "swingarm/datum/centre_plane", near=[0, 0])["reference"]
    assert "error" not in p and p["basis"]["on"]["name"] == "centre_plane"
    d = service.add_dimension("on_mid", "ref:mid", "swingarm/datum/centre_plane")["dimension"]
    assert d["value"] == pytest.approx(0, abs=1e-6)
    with pytest.raises(ServiceError, match="not a plane"):
        service.add_reference(None, "point", "swingarm/datum/pivot", near=[0, 0])


def _faces_edges(shape):
    """The plate's round faces ((index, radius, centre)), circle edges ((index, radius, centre)), straight edges
    ((index, start, end)) and vertices ((index, point)), local coordinates."""
    from OCP.BRep import BRep_Tool
    from OCP.BRepAdaptor import BRepAdaptor_Curve, BRepAdaptor_Surface
    from OCP.GeomAbs import GeomAbs_Circle, GeomAbs_Cylinder, GeomAbs_Line
    from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE, TopAbs_VERTEX
    from OCP.TopoDS import TopoDS

    from gusset.geometry import indexed_map

    def xyz(p):
        return [p.X(), p.Y(), p.Z()]

    faces, circles, lines, verts = [], [], [], []
    m = indexed_map(shape, TopAbs_FACE)
    for i in range(1, m.Extent() + 1):
        sf = BRepAdaptor_Surface(TopoDS.Face(m.FindKey(i)))
        if sf.GetType() == GeomAbs_Cylinder:
            faces.append((i, sf.Cylinder().Radius(), xyz(sf.Cylinder().Location())))
    m = indexed_map(shape, TopAbs_EDGE)
    for i in range(1, m.Extent() + 1):
        e = TopoDS.Edge(m.FindKey(i))
        if BRep_Tool.Degenerated_s(e):
            continue
        c = BRepAdaptor_Curve(e)
        if c.GetType() == GeomAbs_Circle:
            circles.append((i, c.Circle().Radius(), xyz(c.Circle().Location())))
        elif c.GetType() == GeomAbs_Line:
            lines.append((i, xyz(c.Value(c.FirstParameter())), xyz(c.Value(c.LastParameter()))))
    m = indexed_map(shape, TopAbs_VERTEX)
    for i in range(1, m.Extent() + 1):
        verts.append((i, xyz(BRep_Tool.Pnt_s(TopoDS.Vertex(m.FindKey(i))))))
    return faces, circles, lines, verts


def _on_line(p, o, d) -> float:
    """How far ``p`` is from the line through ``o`` along the unit ``d``."""
    import math

    w = [p[i] - o[i] for i in range(3)]
    t = sum(w[i] * d[i] for i in range(3))
    return math.dist(p, [o[i] + t * d[i] for i in range(3)])


def test_an_axis_made_from_geometry(tmp_path, kernel):
    """An axis on no plane, held by the constraints written with it in one step (requested by Faraz on 2026-12-08,
    Scratchpad mockup "Axis from geometry", Q5 and Q6 both A): coaxial with a round face; coincident with a straight
    edge; through two circles' centres; midway between two parallel edges; through a point along an edge, or square to
    a flat face. Each starts a little off, and the solver puts it where its constraints say: 0 DOF."""
    import math

    from gusset.service import ProjectService, ServiceError

    root = tmp_path / "bracket"
    shutil.copytree(REPO / "examples" / "demo_bracket", root, ignore=shutil.ignore_patterns(".gusset", "exports"))
    s = ProjectService(root, kernel)
    s.regen()
    faces, circles, lines, verts = _faces_edges(s._source_shape("base_plate"))  # the plate sits at the origin
    bore = max(faces, key=lambda f: f[1])
    # a round face: coaxial with it
    out = s.add_reference(None, "axis", None, near=[[1, 1, 4], [0.05, 0, 1]],
                          joins=[{"constraint": "coaxial", "to": f"base_plate/face/{bore[0]}"}])
    a = out["reference"]
    assert a["on"] is None and a["dof"] == 4 and a["free"] == 0, a
    assert abs(a["z"][2]) == pytest.approx(1, abs=1e-6) and a["origin"][:2] == pytest.approx(bore[2][:2], abs=1e-5)
    text = (root / "assembly.py").read_text(encoding="utf-8")
    assert 'ASSEMBLY.axis("axis_1", near=((1, 1, 4), (0.0499, 0, 0.9988)))' in text
    assert f'ASSEMBLY.constrain("coaxial_1", "coaxial", reference("axis_1"), face("base_plate", {bore[0]}' in text
    # a straight edge: along it
    e = next(x for x in lines if abs(x[1][0] - x[2][0]) > 10)  # an edge along X
    d = [(e[2][i] - e[1][i]) / math.dist(e[1], e[2]) for i in range(3)]
    a = s.add_reference("along_edge", "axis", None, near=[[e[1][0], e[1][1] + 0.5, e[1][2]], d],
                        joins=[{"constraint": "coincident", "to": f"base_plate/edge/{e[0]}"}])["reference"]
    assert a["free"] == 0 and _on_line(e[1], a["origin"], a["z"]) < 1e-5 and _on_line(e[2], a["origin"], a["z"]) < 1e-5
    # two circle edges: through both centres (two small holes' top rims)
    small = sorted((c for c in circles if c[1] < 3 and c[2][2] > 7), key=lambda c: (c[2][0], c[2][1]))
    c1, c2 = small[0], small[-1]
    d = [c2[2][i] - c1[2][i] for i in range(3)]
    a = s.add_reference("through", "axis", None, near=[[c1[2][0] + 1, c1[2][1], c1[2][2]], d],
                        joins=[f"base_plate/edge/{c1[0]}/center", f"base_plate/edge/{c2[0]}/center"])["reference"]
    assert a["free"] == 0 and _on_line(c1[2], a["origin"], a["z"]) < 1e-5 and _on_line(c2[2], a["origin"], a["z"]) < 1e-5
    # two parallel straight edges: midway, parallel to them (the plate's two long top edges)
    top_x = sorted((x for x in lines if abs(x[1][0] - x[2][0]) > 50 and x[1][2] > 7.9 and x[2][2] > 7.9),
                   key=lambda x: x[1][1])
    e1, e2 = top_x[0], top_x[-1]
    mid = [(e1[1][i] + e2[1][i]) / 2 for i in range(3)]
    d = [(e1[2][i] - e1[1][i]) / math.dist(e1[1], e1[2]) for i in range(3)]
    a = s.add_reference("midway", "axis", None, near=[[mid[0], mid[1] + 2, mid[2]], [d[0], d[1] + 0.05, d[2]]],
                        joins=[{"constraint": "parallel", "to": f"base_plate/edge/{e1[0]}"},
                               {"constraint": "symmetric", "between": [f"base_plate/edge/{e1[0]}",
                                                                        f"base_plate/edge/{e2[0]}"]}])["reference"]
    assert a["free"] == 0 and _on_line(mid, a["origin"], a["z"]) < 1e-4 and abs(abs(a["z"][0]) - 1) < 1e-6, a
    text = (root / "assembly.py").read_text(encoding="utf-8")
    assert 'ASSEMBLY.constrain("symmetric_1", "symmetric", edge("base_plate"' in text and 'about=reference("midway")' \
        in text
    # a point, then a straight edge: through the point, parallel to the edge
    v = next(x for x in verts if x[1][2] > 7.9)
    a = s.add_reference("pt_edge", "axis", None, near=[[v[1][0], v[1][1] + 1, v[1][2]], [1, 0.05, 0.1]],
                        joins=[f"base_plate/vertex/{v[0]}",
                               {"constraint": "parallel", "to": f"base_plate/edge/{e[0]}"}])["reference"]
    assert a["free"] == 0 and _on_line(v[1], a["origin"], a["z"]) < 1e-5 and abs(abs(a["z"][0]) - 1) < 1e-6
    # a point, then a flat face: through the point, square to the face
    top, _ = _flat_face(s._source_shape("base_plate"), [0, 0, 1], 8)
    a = s.add_reference("pt_face", "axis", None, near=[[v[1][0], v[1][1] + 1, v[1][2]], [0.1, 0, 1]],
                        joins=[f"base_plate/vertex/{v[0]}",
                               {"constraint": "perpendicular", "to": f"base_plate/face/{top}"}])["reference"]
    assert a["free"] == 0 and _on_line(v[1], a["origin"], a["z"]) < 1e-5 and abs(abs(a["z"][2]) - 1) < 1e-6
    # an axis on no plane is the only reference without one; a bad join undoes the whole step
    with pytest.raises(ServiceError, match="only an axis made from geometry has none"):
        s.add_reference("p", "point", None, near=[[0, 0, 0], [0, 0, 1]])
    with pytest.raises(ServiceError, match="constraint is coincident, coaxial"):
        s.add_reference("x", "axis", None, near=[[0, 0, 0], [0, 0, 1]], joins=[{"constraint": "equal", "to": "ref:top"}])
    # the file reads back: the free axes keep their place after a regenerate
    s.regen()
    refs = {x["name"]: x for x in s.assembly["annotations"]["references"]}
    assert {n: refs[n]["free"] for n in ("axis_1", "along_edge", "through", "midway", "pt_edge", "pt_face")} == dict.fromkeys(
        ("axis_1", "along_edge", "through", "midway", "pt_edge", "pt_face"), 0)

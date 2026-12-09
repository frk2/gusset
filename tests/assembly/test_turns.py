"""A floating component turns as far as a constraint needs: any angle, also 90° and 180° (bug "Solver can't rotate a
floating component", 2026-12-08). Where two directions are square a cross product is flat, so Gauss-Newton could not
start the turn, and the failure was reported as over-defining the fixed reference. Now the solver tries again from
turned starts (``refsolve``'s seeds), and says "over-defines" only where nothing left free can change the equation.

Synthetic only: examples/assembly_problems' arm, whose pivot hole is a cylinder along its own Z, and the solver's math
on hand-made unknowns."""

import math
import shutil

import pytest

from gusset.assembly.refsolve import Equation, Unknown, solve
from tests.assembly.cases import HEAD
from tests.conftest import REPO


# ------------------------------------------------------------------------------------------ the math
def _turning(x0: float, seeds: bool = True) -> Unknown:
    """A part that only turns in the plane (one value, degrees): its direction ``d``."""
    def place(x):
        return {"d": [math.cos(math.radians(x[0])), math.sin(math.radians(x[0]))]}

    return Unknown("@part", [x0], place, tiers=[1], label="part",
                   seeds=(lambda x: [[x[0] + 90], [x[0] - 90], [x[0] + 180]]) if seeds else None)


def _parallel_to_x(frames):
    return [frames["@part"]["d"][1]]  # the 2D cross product with (1, 0)


def test_a_square_start_turns_instead_of_stalling():
    result = solve([_turning(90.0)], [Equation("constraint:c", ("@part",), _parallel_to_x)])
    assert result.held == ["constraint:c"] and not result.conflicts
    assert result.values["@part"][0] % 180 == pytest.approx(0, abs=1e-6)  # a quarter turn, either way


def test_a_stall_without_seeds_is_not_reached_not_over_defined():
    result = solve([_turning(90.0, seeds=False)], [Equation("constraint:c", ("@part",), _parallel_to_x)])
    assert result.unreached["constraint:c"] == "the solver found no pose of part (1 degrees of freedom free) where it holds"
    assert result.values["@part"] == [90.0]


def test_held_by_another_it_over_defines():
    eqs = [Equation("constraint:a", ("@part",), lambda f: [f["@part"]["d"][1]]),
           Equation("constraint:b", ("@part",), lambda f: [f["@part"]["d"][0]])]  # parallel, then square, to X
    result = solve([_turning(10.0)], eqs)
    assert result.held == ["constraint:a"] and not result.unreached
    assert result.conflicts["constraint:b"] == "it cannot hold with a (part has no freedom left for it)"


def test_freedom_that_cannot_change_it_over_defines():
    """A part that turns and rises, its height held at 0: one more height (10) is over-defined though it still turns."""
    part = Unknown("@part", [0.0, 0.0], lambda x: {"a": x[0], "z": x[1]}, tiers=[1, 0], label="part",
                   seeds=lambda x: [[x[0] + 90, x[1]]])
    eqs = [Equation("constraint:floor", ("@part",), lambda f: [f["@part"]["z"]]),
           Equation("constraint:shelf", ("@part",), lambda f: [f["@part"]["z"] - 10])]
    result = solve([part], eqs)
    assert result.free["@part"] == 1 and not result.unreached
    assert "no freedom left" in result.conflicts["constraint:shelf"]


# ---------------------------------------------------------------------------------------- the kernel
# a fixed reference axis along world X through the origin: square to Right, held by a coincident on the origin
AXIS = ('ASSEMBLY.axis("ax", "right", near=(0, 0))\n'
        'ASSEMBLY.constrain("ax_at", "coincident", reference("ax"), reference("origin"))\n')
SHAFT = 'face("arm", 10, type="cylinder", radius=3, center=(-20, 0, 2.5))'
ANGLES = [0, 45, 90, 135, 180]


def _arm(angle: float) -> str:
    """The arm floating with its pivot axis ``angle`` degrees from world X (turned about Y), away from the axis."""
    return f'ASSEMBLY.add("arm", at=(40, 30, 20), rotate=(0, {90 - angle}, 0))\n'


@pytest.fixture(scope="module")
def project(tmp_path_factory, kernel):
    root = tmp_path_factory.mktemp("turns") / "turns"
    shutil.copytree(REPO / "examples" / "assembly_problems", root, ignore=shutil.ignore_patterns(".gusset", "exports"))
    (root / "assembly.py").write_text(HEAD, encoding="utf-8")
    assert all(i["ok"] for i in kernel.build(root)["items"])
    return root


def _solve(kernel, root, body):
    (root / "assembly.py").write_text(HEAD + body, encoding="utf-8")
    asm = kernel.build(root, parts=[], components=False)["assembly"]
    assert asm["ok"], asm.get("error")
    return asm


def _con(asm, name):
    return next(c for c in asm["annotations"]["constraints"] if c["name"] == name)


def _turned(asm) -> float:
    arm = next(i for i in asm["instances"] if i["name"] == "arm")
    return (arm.get("moved") or {}).get("deg", 0.0)


def _axis_stays(asm):
    ax = next(r for r in asm["annotations"]["references"] if r["name"] == "ax")
    assert ax["free"] == 0
    assert ax["origin"] == pytest.approx([0, 0, 0], abs=1e-9) and ax["z"] == pytest.approx([1, 0, 0], abs=1e-9)


@pytest.mark.parametrize("angle", ANGLES)
@pytest.mark.parametrize("kind", ["coaxial", "parallel"])
def test_a_floating_shaft_turns_onto_a_fixed_axis(project, kernel, kind, angle):
    asm = _solve(kernel, project, AXIS + _arm(angle) + f'ASSEMBLY.constrain("c", "{kind}", {SHAFT}, reference("ax"))\n')
    con = _con(asm, "c")
    assert con["status"] == "ok", con
    assert con["off"]["deg"] <= con["tol"]["deg"] and (con["off"].get("mm") or 0) <= con["tol"]["mm"]
    assert _turned(asm) == pytest.approx(min(angle, 180 - angle), abs=1)  # the short way: 180° is already parallel
    _axis_stays(asm)


@pytest.mark.parametrize("angle", ANGLES)
def test_a_floating_shaft_turns_square_to_a_primary_plane(project, kernel, angle):
    asm = _solve(kernel, project, _arm(angle) + f'ASSEMBLY.constrain("c", "perpendicular", {SHAFT}, reference("right"))\n')
    con = _con(asm, "c")
    assert con["status"] == "ok", con
    assert _turned(asm) == pytest.approx(min(angle, 180 - angle), abs=1)


def test_on_the_axis_after_a_coincident_it_still_turns(project, kernel):
    """The report's case 4: the shaft first on a point of the axis (it moves there), then coaxial with the axis."""
    asm = _solve(kernel, project, AXIS + _arm(90)
                 + f'ASSEMBLY.constrain("on", "coincident", reference("origin"), {SHAFT})\n'
                 + f'ASSEMBLY.constrain("c", "coaxial", {SHAFT}, reference("ax"))\n')
    assert _con(asm, "on")["status"] == "ok" and _con(asm, "c")["status"] == "ok"
    _axis_stays(asm)


def test_a_hinge_turns_a_quarter_turn_through_its_joint(project, kernel):
    """A jointed component turns only through its joint, as far as it must: the arm's side face (normal -Y at 0°)
    parallel to Right (normal X) is a quarter turn about the hinge, within its limits."""
    from tests.assembly.test_layout import HINGE

    asm = _solve(kernel, project, HINGE + 'ASSEMBLY.constrain("c", "parallel", face("arm", 3, type="plane"), '
                 'reference("right"))\n')
    assert _con(asm, "c")["status"] == "ok"
    assert next(j for j in asm["joints"] if j["name"] == "hinge")["values"]["angle"] == pytest.approx(90, abs=1e-6)


def test_a_face_on_two_parallel_planes_over_defines_them(project, kernel):
    """Really no solution: the arm's top face on Top, then on a plane held 10 mm above it. The arm still turns and
    slides, but none of that changes the second: over-defined, not "not reached"."""
    asm = _solve(kernel, project, 'ASSEMBLY.add("arm", at=(40, 30, 20))\n'
                 'ASSEMBLY.plane("shelf", "top", near=10)\n'
                 'ASSEMBLY.dimension("shelf_at", reference("shelf"), reference("top"), value=10)\n'
                 'ASSEMBLY.constrain("flat", "coincident", face("arm", 1, type="plane"), reference("top"))\n'
                 'ASSEMBLY.constrain("c", "coincident", face("arm", 1, type="plane"), reference("shelf"))\n')
    assert _con(asm, "flat")["status"] == "ok"
    c = _con(asm, "c")
    assert c["status"] == "error" and "over-defines" in c["error"] and "unreached" not in c


def test_the_users_add_at_a_quarter_turn_holds(project, kernel):
    """The report's case 1, the user's own add: accepted, the shaft on the axis, the axis where it was."""
    from gusset.service import ProjectService

    (project / "assembly.py").write_text(HEAD + AXIS + _arm(90), encoding="utf-8")
    service = ProjectService(project, kernel)
    service.regen()
    out = service.add_constraint("coaxial_3", "coaxial", "arm/face/10", "ref:ax", direct=True)
    assert out["constraint"]["status"] == "ok", out["constraint"]
    _axis_stays(service.assembly)

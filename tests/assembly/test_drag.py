"""Ctrl-drag through a component's degrees of freedom (decided with Faraz on 2026-12-08, Scratchpad mockup "Component
DOF and Ctrl-drag", Q2 A and Q3 B): the kernel pulls the grabbed point toward the cursor's line of sight, moving only
what the component's freedom allows, with every driving dimension and constraint that held still holding; release
writes the new place into assembly.py as one undoable step. The pull's math, then the kernel and the service through
the case project (examples/assembly_problems' parts)."""

import re
import shutil

import numpy as np
import pytest

from gusset.assembly.drag import _pull
from tests.assembly.cases import HEAD
from tests.conftest import REPO

BLOCK = 'ASSEMBLY.add("block", "stop_block", at=(0, 60, 0))\n'
FLAT = 'ASSEMBLY.constrain("flat", "coincident", face("block", 1, type="plane"), reference("top"))\n'
HINGE = ('ASSEMBLY.add("arm")\nASSEMBLY.revolute("hinge", frame("plate", "hinge"), face("arm", 10, type="cylinder", '
         'radius=3, center=(-20, 0, 2.5)), angle=0, limits=(0, 120))\n')
GROUP = ('ASSEMBLY.add("base", "plate", at=(0, 0, 80))\nASSEMBLY.add("arm")\n'
         'ASSEMBLY.revolute("hinge", frame("base", "hinge"), face("arm", 10, type="cylinder", radius=3, '
         'center=(-20, 0, 2.5)), angle=0, limits=(0, 120))\n')
DOWN = [0.0, 0.0, -1.0]  # looking down on Top
# a plane square to Front, dimensioned 40° from it (its near: on Front), and the arm's side face parallel to it
TILTED = ('ASSEMBLY.plane("pl", "front", near=(0, 0), about="z")\n'
          'ASSEMBLY.dimension("tilt", reference("pl"), reference("front"), kind="angle", value=40)\n'
          'ASSEMBLY.constrain("arm_along", "parallel", face("arm", 3, type="plane"), reference("pl"))\n')


# ------------------------------------------------------------------------------------------ the math
def test_a_pull_moves_before_it_turns_and_keeps_what_holds():
    # a point pulled 5 mm along x by a part that can slide (tier 0) or turn (tier 1): it slides
    jd = np.array([[1.0, 0.0, 0.0, 2.0], [0.0, 1.0, 0.0, 0.0], [0.0, 0.0, 1.0, 0.0]])
    assert _pull(jd, np.array([-5.0, 0.0, 0.0]), np.zeros((0, 4)), np.array([0, 0, 0, 1])) == pytest.approx(
        [5, 0, 0, 0])
    # a held equation that keeps x where it is: only the turn can take the pull
    hj = np.array([[1.0, 0.0, 0.0, 0.0]])
    assert _pull(jd, np.array([-5.0, 0.0, 0.0]), hj, np.array([0, 0, 0, 1])) == pytest.approx([0, 0, 0, 2.5])


# ---------------------------------------------------------------------------------------- the kernel
@pytest.fixture(scope="module")
def project(tmp_path_factory, kernel):
    root = tmp_path_factory.mktemp("drag") / "drag"
    shutil.copytree(REPO / "examples" / "assembly_problems", root, ignore=shutil.ignore_patterns(".gusset", "exports"))
    (root / "assembly.py").write_text(HEAD, encoding="utf-8")
    assert all(i["ok"] for i in kernel.build(root)["items"])
    return root


def _solve(kernel, root, body):
    (root / "assembly.py").write_text(HEAD + body, encoding="utf-8")
    asm = kernel.build(root, parts=[], components=False)["assembly"]
    assert asm["ok"], asm.get("error")
    return asm


def _inst(asm, name):
    return next(i for i in asm["instances"] if i["name"] == name)


def test_a_free_component_slides_square_to_the_line_of_sight(project, kernel):
    _solve(kernel, project, BLOCK)
    start = kernel.drag_start(project, "block", [1, 61, 1])
    assert start["free"] == 6 and start["placements"] == {}
    out = kernel.drag_move([31, 61, 500], DOWN)
    assert out["point"] == pytest.approx([31, 61, 1], abs=1e-4)  # nearer or farther from the eye: never
    assert out["moved"]["deg"] == pytest.approx(0, abs=1e-6) and out["moved"]["mm"] == pytest.approx(30, abs=1e-4)
    end = kernel.drag_end()
    assert end["poses"]["block"]["at"] == pytest.approx([30, 60, 0], abs=1e-3) and end["joints"] == {}


def test_a_constrained_component_moves_only_as_its_constraint_lets_it(project, kernel):
    asm = _solve(kernel, project, BLOCK + FLAT)
    assert _inst(asm, "block")["free"] == 3
    z = _inst(asm, "block")["pose"]["position"][2]
    assert kernel.drag_start(project, "block", [2, 62, z])["free"] == 3
    out = kernel.drag_move([30, 62, 40], [0, 1, 0])  # the line of sight is 40 mm up: the face stays on Top
    assert out["point"] == pytest.approx([30, 62, z], abs=1e-4)
    kernel.drag_end()
    # grabbed on a side face, below the plane the constraint holds, seen at a slant: it slides, it never turns
    d = np.array([-1.0, 1.0, -1.0]) / 3 ** 0.5
    kernel.drag_start(project, "block", [3, 48, z + 5])
    for k in range(1, 8):
        target = np.array([3 + 15 * k, 48 - 4.5 * k, z + 5])
        out = kernel.drag_move(list(target - 300 * d), list(d))
        assert out["point"] == pytest.approx(list(target), abs=1e-3) and out["moved"]["deg"] == pytest.approx(0, abs=1e-6)
    kernel.drag_end()


def test_a_hinged_component_swings_within_its_limits(project, kernel):
    _solve(kernel, project, HINGE)  # the hinge's axis at (-30, 0) along z; the arm reaches +x
    assert kernel.drag_start(project, "arm", [0, 0, 10])["free"] == 1
    out = kernel.drag_move([-30, 30, 500], DOWN)
    assert out["point"] == pytest.approx([-30, 30, 10], abs=1e-3) and out["moved"]["deg"] == pytest.approx(90, abs=1e-3)
    out = kernel.drag_move([-60, 0.1, 500], DOWN)  # past its 120° limit: it stops there
    assert out["moved"]["deg"] == pytest.approx(120, abs=1e-3)
    assert kernel.drag_end()["joints"] == {"hinge": {"angle": pytest.approx(120, abs=1e-3)}}


def test_a_floating_group_moves_its_root_for_what_the_joint_cannot(project, kernel):
    _solve(kernel, project, GROUP)
    assert kernel.drag_start(project, "arm", [0, 0, 90])["free"] == 7
    out = kernel.drag_move([-30, 300, 500], DOWN)
    assert set(out["placements"]) == {"base", "arm"} and out["point"][:2] == pytest.approx([-30, 300], abs=1e-3)
    end = kernel.drag_end()
    assert set(end["poses"]) == {"base"} and set(end["joints"]) == {"hinge"}


def test_what_cannot_move_is_not_dragged(project, kernel):
    from gusset.kernel.client import KernelError

    _solve(kernel, project, HINGE)
    with pytest.raises(KernelError, match="plate has no freedom to move: it is grounded"):
        kernel.drag_start(project, "plate", [0, 0, 0])


def test_a_constraint_through_a_reference_holds_during_a_drag(project, kernel):
    """The references start where the solve put them, not at their near: the plane is 40° from Front, so the arm
    held parallel to it has no freedom left, and the drag says what holds it (on the swing arm, a dimension and a
    coaxial constraint through reference geometry held the arm, and the drag swung it anyway)."""
    from gusset.kernel.client import KernelError

    asm = _solve(kernel, project, HINGE + TILTED)
    assert next(j for j in asm["joints"] if j["name"] == "hinge")["values"]["angle"] == pytest.approx(40, abs=1e-6)
    assert _inst(asm, "arm")["free"] == 0
    with pytest.raises(KernelError, match=r"arm has no freedom to move: it is fully constrained \(arm_along\)"):
        kernel.drag_start(project, "arm", [0, 0, 10])


def test_release_writes_one_undoable_step(project, kernel):
    from gusset.service import ProjectService

    (project / "assembly.py").write_text(HEAD + HINGE + BLOCK, encoding="utf-8")
    service = ProjectService(project, kernel)
    service.regen([])
    service.drag_start("arm", [0, 0, 10])
    service.drag_move([-30, 30, 500], DOWN)
    out = service.drag_end()
    assert out["written"] and out["joints"]["hinge"]["angle"] == pytest.approx(90, abs=1e-3)
    text = (project / "assembly.py").read_text()
    assert float(re.search(r'revolute\("hinge".*angle=([-\d.]+)', text).group(1)) == pytest.approx(90, abs=1e-3)
    hinge = next(j for j in service.assembly["joints"] if j["name"] == "hinge")
    assert hinge["values"]["angle"] == pytest.approx(90, abs=1e-3)
    service.drag_start("block", [1, 61, 1])
    service.drag_move([41, 61, 500], DOWN)
    service.drag_end()
    assert 'ASSEMBLY.add("block", "stop_block", at=(40, 60, 0))' in (project / "assembly.py").read_text()
    service.undo()
    assert 'at=(0, 60, 0)' in (project / "assembly.py").read_text()
    service.undo()
    assert "angle=0" in (project / "assembly.py").read_text()
    # Esc: nothing written
    service.drag_start("block", [1, 61, 1])
    service.drag_move([41, 61, 500], DOWN)
    assert not service.drag_end(keep=False)["written"]
    assert 'at=(0, 60, 0)' in (project / "assembly.py").read_text()

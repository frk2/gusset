"""Constraints move components within their degrees of freedom (decided with Faraz on 2026-12-08, Scratchpad mockup
"Constraints move components", all three answers A): a floating component in all six, a jointed one through its
joints' free values; parts move before references; assembly.py keeps where they start. The solver's tiers, the pose
math, and the kernel through the case project (examples/assembly_problems' parts)."""

import shutil

import numpy as np
import pytest

from gusset.assembly import pose
from gusset.assembly.refsolve import _step
from tests.assembly.cases import HEAD
from tests.conftest import REPO

BLOCK = 'ASSEMBLY.add("block", "stop_block", at=(0, 60, 0))\n'
POINT = 'ASSEMBLY.point("p", "top", near=(40, 40))\n'
HINGE = ('ASSEMBLY.add("arm")\nASSEMBLY.revolute("hinge", frame("plate", "hinge"), face("arm", 10, type="cylinder", '
         'radius=3, center=(-20, 0, 2.5)), angle=0, limits=(0, 120))\n')
# a plane square to Front that tilts about Z, set 40° from Front; the arm's side face (its normal -Y) parallel to it
TILTED = ('ASSEMBLY.plane("pl", "front", near=(0, 0), about="z")\n'
          'ASSEMBLY.dimension("tilt", reference("pl"), reference("front"), kind="angle", value=40)\n')
ALONG = 'ASSEMBLY.constrain("arm_along", "parallel", face("arm", 3, type="plane"), reference("pl"))\n'


# ------------------------------------------------------------------------------------------ the math
def test_a_step_takes_the_costlier_tiers_only_for_what_the_cheaper_cannot():
    # a point (tier 2) on a part's origin (translations tier 0, rotations tier 1): the part moves, the point stays
    jac = np.hstack([np.eye(3), np.zeros((3, 3)), -np.eye(3)[:, :2]])
    assert _step(jac, np.array([40.0, -20.0, 0.0]), [0, 0, 0, 1, 1, 1, 2, 2]) == pytest.approx(
        [-40, 20, 0, 0, 0, 0, 0, 0])
    # what only the point can do (a residual the part's columns do not reach) moves the point
    jac = np.array([[1.0, 0.0], [0.0, 1.0]])
    assert _step(jac, np.array([3.0, 0.0]), [0, 2]) == pytest.approx([-3, 0])
    jac = np.array([[0.0, 1.0]])
    assert _step(jac, np.array([5.0]), [0, 2]) == pytest.approx([0, -5])


def test_between_glides_straight_and_the_short_way_round():
    a = pose.placement((0, 0, 0), (0, 0, 0))
    b = pose.placement((10, 20, 0), (0, 0, 90))
    half = pose.describe(pose.between(a, b, 0.5))
    assert half["position"] == pytest.approx([5, 10, 0]) and half["rotation"] == pytest.approx([0, 0, 45])
    assert pose.to_list(pose.between(a, b, 1.0)) == pytest.approx(pose.to_list(b), abs=1e-9)


# ---------------------------------------------------------------------------------------- the kernel
@pytest.fixture(scope="module")
def project(tmp_path_factory, kernel):
    root = tmp_path_factory.mktemp("layout") / "layout"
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


def _con(asm, name):
    return next(c for c in asm["annotations"]["constraints"] + asm["annotations"]["dimensions"] if c["name"] == name)


def _ref(asm, name):
    return next(r for r in asm["annotations"]["references"] if r["name"] == name)


def test_a_floating_component_moves_to_a_reference_and_the_reference_stays(project, kernel):
    asm = _solve(kernel, project, BLOCK + POINT
                 + 'ASSEMBLY.constrain("on_p", "coincident", origin("block"), reference("p"))\n')
    block = _inst(asm, "block")
    assert block["pose"]["position"] == pytest.approx([40, 40, 0]) and block["pose"]["rotation"] == pytest.approx(
        [0, 0, 0])
    assert _ref(asm, "p")["origin"] == pytest.approx([40, 40, 0])  # the layout stays: the part goes to it
    assert block["moved"]["mm"] == pytest.approx(44.72136, abs=1e-4)
    assert _con(asm, "on_p")["status"] == "ok"
    assert block["free"] == 5 and asm["annotations"]["moving"]["block"] == 5
    assert 'at=(0, 60, 0)' in (project / "assembly.py").read_text()  # the file keeps where it starts


def test_a_floating_component_turns_too(project, kernel):
    body = (BLOCK.replace("at=(0, 60, 0)", "at=(0, 60, 0), rotate=(10, 0, 20)")
            + 'ASSEMBLY.constrain("flat", "coincident", face("block", 1, type="plane"), reference("top"))\n')
    asm = _solve(kernel, project, body)
    block = _inst(asm, "block")
    assert block["pose"]["rotation"] == pytest.approx([0, 0, 20], abs=1e-4)  # the tilt gone; its own spin kept
    assert _con(asm, "flat")["status"] == "ok" and block["free"] == 3


def test_a_reference_on_its_face_rides_with_the_part(project, kernel):
    """A point sketched on the block's top face (face 1, z 10) where the block starts: a constraint moves the block
    40 mm over and 20 mm back, and the point rides along on the face, not left where the block was."""
    asm = _solve(kernel, project, BLOCK + POINT
                 + 'ASSEMBLY.constrain("on_p", "coincident", origin("block"), reference("p"))\n'
                 + 'ASSEMBLY.point("q", face("block", 1, type="plane"), near=(3, 62))\n')
    assert _inst(asm, "block")["pose"]["position"] == pytest.approx([40, 40, 0])
    q = _ref(asm, "q")
    assert q["origin"] == pytest.approx([43, 42, 10], abs=1e-6) and q["free"] == 2 and "error" not in q
    assert q["basis"]["names"] == ["x", "y"] and q["basis"]["u"] == pytest.approx([1, 0, 0])
    assert _ref(asm, "p")["origin"] == pytest.approx([40, 40, 0])  # the layout's own point stays


def test_a_reference_on_its_face_turns_with_the_part_and_holds_its_dimension(project, kernel):
    """A point sketched on the block's tilted top face, which a constraint lays on Top: the point is on Top where the
    block ends up, not on the face's plane where it started, and its own dimension still holds there."""
    body = (BLOCK.replace("at=(0, 60, 0)", "at=(0, 60, 0), rotate=(10, 0, 20)")
            + 'ASSEMBLY.constrain("flat", "coincident", face("block", 1, type="plane"), reference("top"))\n'
            + 'ASSEMBLY.point("q", face("block", 1, type="plane"), near=(40, 40))\n'
            + 'ASSEMBLY.dimension("q_x", reference("q"), reference("right"), value=25)\n')
    asm = _solve(kernel, project, body)
    q = _ref(asm, "q")
    assert q["origin"][2] == pytest.approx(0, abs=1e-6) and q["origin"][0] == pytest.approx(25, abs=1e-6)
    assert [abs(c) for c in q["z"]] == pytest.approx([0, 0, 1], abs=1e-6)  # the face's plane where it ended up
    assert q["free"] == 1 and q["driven_by"] == ["q_x"] and "error" not in q
    assert _con(asm, "flat")["status"] == "ok" and _con(asm, "q_x")["status"] == "ok"
    block = _inst(asm, "block")
    assert block["pose"]["rotation"] == pytest.approx([0, 0, 20], abs=1e-4) and block["free"] == 3


def test_fully_held_it_is_placed_by_its_constraints(project, kernel):
    body = (BLOCK + 'ASSEMBLY.constrain("flat", "coincident", face("block", 10, type="plane"), reference("top"))\n'
            'ASSEMBLY.constrain("square", "parallel", face("block", 9, type="plane"), reference("front"))\n'
            'ASSEMBLY.constrain("at_o", "coincident", origin("block"), reference("origin"))\n')
    asm = _solve(kernel, project, body)
    block = _inst(asm, "block")
    assert block["placed_by"] == "constraints" and block["free"] == 0 and not block["floating"]
    assert "block" not in asm["floating"] and "block" not in asm["annotations"]["moving"]
    found = [f for f in asm["findings"] if f["rule"] == "assembly.floating"]
    assert found and all(f["severity"] == "info" for f in found)


def test_a_jointed_component_moves_only_through_its_joint(project, kernel):
    asm = _solve(kernel, project, HINGE + TILTED + ALONG)
    hinge = next(j for j in asm["joints"] if j["name"] == "hinge")
    assert hinge["values"]["angle"] == pytest.approx(40, abs=1e-6)
    assert hinge["held"] == 1 and hinge["held_by"] == ["arm_along"]
    assert _con(asm, "arm_along")["status"] == "ok"
    assert asm["dof"]["total"] == 0 and asm["dof"]["held"] == 1
    assert _inst(asm, "arm")["free"] == 0 and "arm" not in asm["annotations"]["moving"]
    assert all(m["joint"] != "hinge" for m in asm["motion"])  # held: no motion sweep
    assert _ref(asm, "pl")["z"][2] == pytest.approx(0, abs=1e-9)  # the reference kept its own hold


def test_what_its_joint_cannot_reach_stays_a_target(project, kernel):
    """The arm's top face cannot reach the Top plane by turning about Z: the constraint is a target the model must
    meet (an assembly.constraint error), not one that over-defines a reference."""
    asm = _solve(kernel, project, HINGE
                 + 'ASSEMBLY.constrain("far", "coincident", face("arm", 1, type="plane"), reference("top"))\n')
    far = _con(asm, "far")
    assert far["status"] == "off" and "joint hinge" in far["unreached"]
    assert next(j for j in asm["joints"] if j["name"] == "hinge")["values"]["angle"] == pytest.approx(0)
    assert asm["annotations"]["moving"] == {"arm": 1}


def test_grounded_and_fixed_never_move(project, kernel):
    body = ('ASSEMBLY.add("block", "stop_block", at=(0, 60, 0), fixed=True)\n'
            'ASSEMBLY.constrain("on_o", "coincident", origin("block"), reference("origin"))\n'
            'ASSEMBLY.constrain("plate_o", "coincident", origin("plate"), reference("origin"))\n')
    asm = _solve(kernel, project, body)
    assert _inst(asm, "block")["pose"]["position"] == pytest.approx([0, 60, 0])
    assert "moved" not in _inst(asm, "block") and "moved" not in _inst(asm, "plate")
    assert _con(asm, "on_o")["status"] == "off" and not asm["annotations"]["moving"]


def test_the_users_add_is_refused_where_the_agents_is_kept(project, kernel):
    from gusset.service import ProjectService, ServiceError

    (project / "assembly.py").write_text(HEAD + HINGE, encoding="utf-8")
    service = ProjectService(project, kernel)
    service.regen()
    with pytest.raises(ServiceError, match="far cannot hold: joint hinge cannot move so it holds"):
        service.add_constraint("far", "coincident", "arm/face/1", "ref:top", direct=True)
    assert "far" not in (project / "assembly.py").read_text()
    out = service.add_constraint("far", "coincident", "arm/face/1", "ref:top")  # the agent's: a target to meet
    assert out["constraint"]["status"] == "off"
    # one the joint can reach moves the arm, directly
    service.add_reference("pl", "plane", "front", near=(0, 0), about="z")
    service.add_dimension("tilt", "ref:pl", "ref:front", kind="angle", value=40, direct=True)
    service.remove("far")
    out = service.add_constraint("arm_along", "parallel", "arm/face/3", "ref:pl", direct=True)
    assert out["constraint"]["status"] == "ok"
    hinge = next(j for j in service.assembly["joints"] if j["name"] == "hinge")
    assert hinge["values"]["angle"] == pytest.approx(40, abs=1e-6)


def test_moves_needs_a_moving_side_apart():
    """The bar's test of what the solver changes: a free component against anything else, or a reference; never a
    diameter or two faces of one component (moving it carries both)."""
    from gusset.app.constrain import moves

    moving = {"block": 6}
    face = {"topology": "face", "component": "block", "index": 1}
    other = {"topology": "face", "component": "plate", "index": 2}
    top = {"topology": "reference", "name": "top"}
    p = {"topology": "reference", "name": "p"}
    assert moves([face, other], moving) and moves([face, top], moving) and moves([other, p], moving)
    assert not moves([face], moving) and not moves([face, dict(face, index=3)], moving)
    assert not moves([other, top], moving) and not moves([face, other], {})


# ----------------------------------------------------------------------------- a floating group (2026-12-08)
# a second plate that nothing joins to the grounded one, with the arm hinged on it: a group posed from its root
GROUP = ('ASSEMBLY.add("base", "plate", at=(0, 0, 80))\nASSEMBLY.add("arm")\n'
         'ASSEMBLY.revolute("hinge", frame("base", "hinge"), face("arm", 10, type="cylinder", radius=3, '
         'center=(-20, 0, 2.5)), angle=0, limits=(0, 120))\n')


def _on_its_joints(asm):
    """Every component sits where the joint tree puts it from its parent (the solved joint values)."""
    poses = pose.repose(asm)
    return all(pose.to_list(poses[i["name"]]) == pytest.approx(i["placement"], abs=1e-6) for i in asm["instances"])


def test_a_floating_group_hangs_on_its_root(project, kernel):
    asm = _solve(kernel, project, GROUP)
    hinge = next(j for j in asm["joints"] if j["name"] == "hinge")
    assert hinge["status"] == "ok" and (hinge["parent"], hinge["child"]) == ("base", "arm")
    assert _inst(asm, "arm")["placed_by"] == "hinge" and _on_its_joints(asm)
    assert _inst(asm, "arm")["pose"]["position"][2] == pytest.approx(90)  # on the base's hinge, not at its own at
    assert set(asm["floating"]) == {"base", "arm"}
    assert asm["dof"]["floating"] == {"base": 6, "arm": 1} and asm["dof"]["total"] == 0
    assert asm["annotations"]["moving"] == {"base": 6, "arm": 7}
    found = next(f for f in asm["findings"] if f["rule"] == "assembly.floating" and "arm" in f["message"])
    assert found["severity"] == "warning" and "joined to base" in found["message"]


def test_what_a_childs_joint_cannot_reach_moves_its_floating_root(project, kernel):
    """The arm's origin on a point its hinge cannot swing it to: the root (the base) moves, and the arm stays on its
    hinge, instead of a target the model must meet."""
    asm = _solve(kernel, project, GROUP + POINT
                 + 'ASSEMBLY.constrain("on_p", "coincident", origin("arm"), reference("p"))\n')
    on_p = _con(asm, "on_p")
    assert on_p["status"] == "ok" and "unreached" not in on_p
    assert {"base", "joint hinge"} <= set(on_p["drives"])
    assert _inst(asm, "arm")["pose"]["position"] == pytest.approx([40, 40, 0], abs=1e-6)
    assert _ref(asm, "p")["origin"] == pytest.approx([40, 40, 0])  # the layout stays: the group goes to it
    assert _inst(asm, "base")["moved"]["mm"] > 1 and _on_its_joints(asm)
    assert 'ASSEMBLY.add("base", "plate", at=(0, 0, 80))' in (project / "assembly.py").read_text()


def test_a_childs_own_joint_moves_before_its_root(project, kernel):
    """What the hinge can do alone (turn the arm parallel to a tilted plane) turns the hinge; the root stays."""
    asm = _solve(kernel, project, GROUP + TILTED + ALONG)
    assert _con(asm, "arm_along")["status"] == "ok"
    hinge = next(j for j in asm["joints"] if j["name"] == "hinge")
    assert hinge["values"]["angle"] == pytest.approx(40, abs=1e-6) and hinge["held_by"] == ["arm_along"]
    assert "moved" not in _inst(asm, "base") and _on_its_joints(asm)


def test_a_child_held_fully_places_its_floating_root(project, kernel):
    """A block welded on a floating plate, held fully by its constraints: the plate goes where the block must be."""
    body = ('ASSEMBLY.add("base", "plate", at=(0, 0, 80))\nASSEMBLY.add("block", "stop_block")\n'
            'ASSEMBLY.rigid("seat", frame("base", "block_seat"), origin("block"), '
            'join=welded(edge("block", 24, type="line", center=(0, -5, 0))))\n'
            'ASSEMBLY.constrain("flat", "coincident", face("block", 10, type="plane"), reference("top"))\n'
            'ASSEMBLY.constrain("square", "parallel", face("block", 9, type="plane"), reference("front"))\n'
            'ASSEMBLY.constrain("at_o", "coincident", origin("block"), reference("origin"))\n')
    asm = _solve(kernel, project, body)
    assert all(_con(asm, n)["status"] == "ok" for n in ("flat", "square", "at_o"))
    assert _inst(asm, "block")["pose"]["position"] == pytest.approx([0, 0, 0], abs=1e-6)
    assert _inst(asm, "base")["placed_by"] == "constraints" and _inst(asm, "base")["moved"]["mm"] > 1
    assert _inst(asm, "block")["placed_by"] == "seat" and _on_its_joints(asm)
    assert not asm["floating"] and not asm["annotations"]["moving"]
    found = [f for f in asm["findings"] if f["rule"] == "assembly.floating"]
    assert found and all(f["severity"] == "info" for f in found)

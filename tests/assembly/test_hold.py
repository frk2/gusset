"""What holds each component, for its row in the model tree (decided with Faraz on 2026-12-09, Scratchpad mockup "DOF
on every held component's row": "floating" only for what nothing holds; every jointed or constrained component shows
the DOF it has left; "fully constrained" when constraints hold the last of it). The kernel's ``hold`` per instance,
through the case project (examples/assembly_problems' parts)."""

import shutil

import pytest

from tests.assembly.cases import HEAD
from tests.conftest import REPO

BLOCK = 'ASSEMBLY.add("block", "stop_block", at=(0, 60, 0))\n'
FLAT = 'ASSEMBLY.constrain("flat", "coincident", face("block", 1, type="plane"), reference("top"))\n'
HELD = ('ASSEMBLY.constrain("flat", "coincident", face("block", 10, type="plane"), reference("top"))\n'
        'ASSEMBLY.constrain("square", "parallel", face("block", 9, type="plane"), reference("front"))\n'
        'ASSEMBLY.constrain("at_o", "coincident", origin("block"), reference("origin"))\n')
# a plane square to Front, set 40° from it, and the arm's side face parallel to it: the hinge's angle is held
TILTED = ('ASSEMBLY.plane("pl", "front", near=(0, 0), about="z")\n'
          'ASSEMBLY.dimension("tilt", reference("pl"), reference("front"), kind="angle", value=40)\n'
          'ASSEMBLY.constrain("arm_along", "parallel", face("arm", 3, type="plane"), reference("pl"))\n')
HINGE = ('ASSEMBLY.add("arm")\nASSEMBLY.revolute("hinge", frame("plate", "hinge"), face("arm", 10, type="cylinder", '
         'radius=3, center=(-20, 0, 2.5)), angle=0, limits=(0, 120))\n')
ON_ARM = 'ASSEMBLY.add("post")\nASSEMBLY.rigid("post_on_arm", origin("arm"), origin("post"), join=pressed())\n'
GROUP = ('ASSEMBLY.add("base", "plate", at=(0, 0, 80))\nASSEMBLY.add("arm")\n'
         'ASSEMBLY.revolute("hinge", frame("base", "hinge"), face("arm", 10, type="cylinder", radius=3, '
         'center=(-20, 0, 2.5)), angle=0, limits=(0, 120))\n')
WELDED = ('ASSEMBLY.rigid("seat", frame("plate", "block_seat"), origin("block"), '
          'join=welded(edge("block", 24, type="line", center=(0, -5, 0))))\n')


@pytest.fixture(scope="module")
def project(tmp_path_factory, kernel):
    root = tmp_path_factory.mktemp("hold") / "hold"
    shutil.copytree(REPO / "examples" / "assembly_problems", root, ignore=shutil.ignore_patterns(".gusset", "exports"))
    (root / "assembly.py").write_text(HEAD, encoding="utf-8")
    assert all(i["ok"] for i in kernel.build(root)["items"])
    return root


def _holds(kernel, root, body):
    (root / "assembly.py").write_text(HEAD + body, encoding="utf-8")
    asm = kernel.build(root, parts=[], components=False)["assembly"]
    assert asm["ok"], asm.get("error")
    return {i["name"]: i.get("hold") for i in asm["instances"]}


def test_floating_only_when_nothing_holds_it(project, kernel):
    holds = _holds(kernel, project, BLOCK)
    assert holds == {"plate": None, "block": {"kind": "floating", "free": 6}}


def test_a_partly_constrained_component_lists_its_dof(project, kernel):
    assert _holds(kernel, project, BLOCK + FLAT)["block"] == {"kind": "constrained", "free": 3}


def test_a_fully_constrained_component(project, kernel):
    assert _holds(kernel, project, BLOCK + HELD)["block"] == {"kind": "full", "free": 0}
    # a hinged arm whose angle its constraints hold, and what rides on it
    holds = _holds(kernel, project, HINGE + TILTED + ON_ARM)
    assert holds["arm"] == {"kind": "full", "free": 0} and holds["post"] == {"kind": "full", "free": 0}


def test_a_jointed_component_and_what_rides_on_it(project, kernel):
    holds = _holds(kernel, project, HINGE + ON_ARM + BLOCK.replace(", at=(0, 60, 0)", "") + WELDED)
    assert holds["arm"] == {"kind": "joint", "free": 1, "joint": "revolute"}
    assert holds["post"] == {"kind": "on", "free": 1, "on": "arm"}
    assert holds["block"] is None  # rigid on the grounded plate: nothing to say


def test_a_component_joined_to_a_floating_one(project, kernel):
    holds = _holds(kernel, project, GROUP)
    assert holds["base"] == {"kind": "floating", "free": 6}
    assert holds["arm"] == {"kind": "on_floating", "free": 7, "on": "base"}

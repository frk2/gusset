"""assembly.py as a recorded model and as text that tools edit statement by statement."""

import pytest

from gusset.assembly import source as src
from gusset.assembly.model import Assembly, AssemblyError, frame, origin
from gusset.assembly.suggest import suggest

TEXT = '''"""Demo."""

from gusset.assembly import *

ASSEMBLY = Assembly("t")

# components: instances
ASSEMBLY.add("base", ground=True)  # stays put
ASSEMBLY.add("arm")

# joints: side a <-> side b
ASSEMBLY.revolute("hinge", frame("base", "hinge"), face("arm", 10, type="cylinder", radius=3),
                  angle=30, limits=(0, 90))
'''


def test_model_records_instances_and_joints():
    a = Assembly()
    a.add("base", ground=True)
    arm = a.add("arm", at=(1, 2, 3))
    j = a.revolute("hinge", frame("base", "hinge"), arm.face(10, type="cylinder", radius=3), angle=30,
                   limits=(0, 90))
    assert j.dof == 1 and j.limits == {"angle": (0, 90)} and j.values == {"angle": 30}
    assert a.instances["arm"].at == (1, 2, 3)
    b = a.ball("b", origin("base"), origin("arm"))
    assert b.limits == {"rx": (-45, 45), "ry": (-45, 45), "rz": (-45, 45)} and b.dof == 3
    with pytest.raises(AssemblyError):
        a.add("arm")  # duplicate
    with pytest.raises(AssemblyError):
        a.linear("bad", origin("base"), origin("arm"), limits=(5, 1))
    with pytest.raises(AssemblyError):
        a.add("Not Valid")


def test_components_only_is_recorded_not_raised():
    a = Assembly()
    a.add("base", ground=True)
    j = a.rigid("p", origin("base"), (1, 2, 3))
    assert "joints connect components only" in j.error
    j = a.rigid("s", origin("base"), origin("base"))
    assert "both sides" in j.error


def test_statements_and_edits():
    stmts = src.statements(TEXT)
    assert [(s.kind, s.name) for s in stmts] == [("add", "base"), ("add", "arm"), ("joint", "hinge")]
    text = src.insert(TEXT, src.add_code("pin", "pin_part"), "add")
    assert 'ASSEMBLY.add("arm")\nASSEMBLY.add("pin", "pin_part")\n' in text
    text = src.set_kwargs(text, "hinge", {"angle": "45", "flip": "True"})
    assert "angle=45, limits=(0, 90), flip=True)" in text
    text = src.set_kwargs(text, "hinge", {"flip": None})
    assert "flip" not in text and "# stays put" in text
    ref = {"instance": "pin", "kind": "face", "index": 4, "signature": {"type": "cylinder", "radius": 2.5,
                                                                         "center": [0, 0, 1.25]}, "at": "end"}
    code = src.joint_code("cylindrical", "slide", {"instance": "base", "kind": "frame", "name": "bore"}, ref,
                          values={"angle": 0, "position": 2}, limits={"position": (0, 10)})
    assert code == ('ASSEMBLY.cylindrical("slide", frame("base", "bore"), face("pin", 4, type="cylinder", radius=2.5, '
                    'center=(0, 0, 1.25), at="end"), angle=0, position=2, position_limits=(0, 10))')
    text = src.insert(text, code, "joint")
    assert src.find(text, "slide").kind == "joint"
    assert [s.name for s in src.statements(text) if s.kind == "joint" and src.references(s, "pin")] == ["slide"]
    text = src.remove(text, "slide")
    assert src.find(text, "slide") is None and "ASSEMBLY.revolute(\"hinge\"" in text
    exec(compile(text, "assembly.py", "exec"), {})  # still a valid file


def test_fasten_statement_name():
    text = TEXT + 'ASSEMBLY.fasten("screw_1", hole=face("arm", 3))\n'
    assert src.find(text, "fasten_screw_1").method == "fasten"


def test_new_file_runs():
    ns = {}
    exec(compile(src.new_file("My mechanism"), "assembly.py", "exec"), ns)
    assert ns["ASSEMBLY"].name == "My mechanism"


@pytest.mark.parametrize("ga,gb,ta,tb,want", [
    ("cylinder", "cylinder", "face", "face", "revolute"),
    ("plane", "plane", "face", "face", "rigid"),
    ("sphere", "sphere", "face", "face", "ball"),
    ("line", "line", "edge", "edge", "linear"),
    ("circle", "cylinder", "edge", "face", "revolute"),
])
def test_mate_suggestion(ga, gb, ta, tb, want):
    a = {"topology": ta, "geometry": {"type": ga}}
    b = {"topology": tb, "geometry": {"type": gb}}
    assert suggest(a, b)[0] == want


def test_mate_suggests_fasten_for_a_screw():
    screw = {"library": {"generator": "bd_warehouse.fastener.SocketHeadCapScrew"}}
    a = {"topology": "face", "geometry": {"type": "cylinder"}}
    assert suggest(a, a, screw, {"kind": "made"})[0] == "fasten"

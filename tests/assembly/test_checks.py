"""Assembly checks through the kernel worker: every check's passing and firing fixture, the
example assemblies' DOF and poses, library and part frames, re-finding frames after a rebuild."""

import json
import shutil

import pytest

from tests.assembly.cases import CASES, HEAD
from tests.conftest import REPO

PROBLEMS = REPO / "examples" / "assembly_problems"
ZOO = REPO / "examples" / "joints_zoo"


def _copy(src, tmp_path, name):
    dest = tmp_path / name
    shutil.copytree(src, dest, ignore=shutil.ignore_patterns(".gusset", "exports"))
    return dest


def _fired(asm, rule):
    return [f for f in asm["findings"] if f["rule"] == rule and f["severity"] in ("error", "warning")]


@pytest.fixture(scope="module")
def case_project(tmp_path_factory, kernel):
    root = _copy(PROBLEMS, tmp_path_factory.mktemp("cases"), "cases")
    (root / "assembly.py").write_text(HEAD, encoding="utf-8")
    built = kernel.build(root)  # build the parts once; each case re-solves the assembly only
    assert all(i["ok"] for i in built["items"])
    return root


def test_every_rule_has_cases():
    from gusset.assembly.solve import RULES

    assert {c[0] for c in CASES} == set(RULES) - {"assembly.dof"}


def test_check_cases(case_project, kernel, evidence_dir):
    report = []
    for rule, severity, passing, firing in CASES:
        for kind, body in (("pass", passing), ("fire", firing)):
            (case_project / "assembly.py").write_text(HEAD + body, encoding="utf-8")
            asm = kernel.build(case_project, parts=[], components=False)["assembly"]
            assert asm["ok"], asm.get("error")
            hits = _fired(asm, rule)
            report.append({"rule": rule, "case": kind, "fired": [f["message"] for f in hits],
                           "dof": asm["dof"]["total"]})
            if kind == "pass":
                assert not hits, (rule, hits)
            else:
                assert hits and hits[0]["severity"] == severity, (rule, asm["findings"])
    (evidence_dir / "assembly-check-cases.json").write_text(json.dumps(report, indent=1), encoding="utf-8")


RIGID_JOIN = [
    # (join code, the message it fires with, or None when it holds, and its severity)
    ('welded(edge("block", 24, type="line", center=(0, -5, 0)))', None, None),
    # a weld's fit-up (the edge strays from the other part) is a warning: the weld still holds the joint
    ('welded(edge("block", 8, type="line", center=(0, -5, 10)))', "strays 10.00 mm from plate", "warning"),
    ('welded(edge("block", 10, type="line", center=(-7, -5, 5)))', "strays 10.00 mm from plate", "warning"),
    ("pressed()", "neither plate nor block is a press-in part", "error"),
    ('clamped("block")', "clamp block is one of the two clamped components", "error"),
    ('clamped("ghost")', "clamp ghost is not a component of the assembly", "error"),
    ('clamped("spare")', "clamp spare is not joined to the assembly", "error"),
    ("clamped()", "is clamped but names no clamp", "error"),
    ('fastened("spare")', "screw spare is not fastened into a hole", "error"),
    ("fastened()", "is fastened but names no screws", "error"),
]


def test_rigid_join_holds_up(case_project, kernel):
    """Each join's own test: a weld edge that does not lie along the other part, a press fit
    without a press-in part, a clamp that is a side, missing or floating, screws that are not there."""
    for join, message, severity in RIGID_JOIN:
        body = ('ASSEMBLY.add("block", "stop_block")\nASSEMBLY.add("spare", "stop_block", at=(80, 0, 0))\n'
                f'ASSEMBLY.rigid("seat", frame("plate", "block_seat"), origin("block"), join={join})\n')
        (case_project / "assembly.py").write_text(HEAD + body, encoding="utf-8")
        asm = kernel.build(case_project, parts=[], components=False)["assembly"]
        assert asm["ok"], asm.get("error")
        fired = _fired(asm, "assembly.rigid_join")
        hits = [f["message"] for f in fired]
        seat = next(j for j in asm["joints"] if j["name"] == "seat")
        if message is None:
            assert hits == [] and seat["join_ok"], (join, hits)
            continue
        assert len(hits) == 1 and message in hits[0] and fired[0]["severity"] == severity, (join, fired)
        if severity == "error":
            assert not seat["join_ok"] and message in seat["join_error"] and "join_warning" not in seat
        else:
            assert seat["join_ok"] and message in seat["join_warning"] and "join_error" not in seat
            assert fired[0]["measured"] == 10.0 and fired[0]["unit"] == "mm"
            assert [r["id"] for r in fired[0]["refs"]] == [f"block/edge/{seat['join']['edge']['index']}"]
            assert asm["summary"]["errors"] == 0, asm["findings"]
    # a mock part, or hardware on a side, needs no join
    (case_project / "assembly.py").write_text(
        HEAD + 'ASSEMBLY.add("sensor", "sensor_mock")\n'
               'ASSEMBLY.rigid("sensor_seat", frame("plate", "block_seat"), frame("sensor", "mount"))\n',
        encoding="utf-8")
    asm = kernel.build(case_project, parts=[], components=False)["assembly"]
    assert not _fired(asm, "assembly.rigid_join")
    assert next(j for j in asm["joints"] if j["name"] == "sensor_seat")["join_exempt"] == "mock"


def test_demo_assembly_poses_and_dof(demo_project, kernel):
    asm = kernel.build(demo_project)["assembly"]
    assert asm["ok"] and asm["summary"]["errors"] == 0 and asm["summary"]["warnings"] == 0, asm["findings"]
    poses = {i["name"]: i["pose"] for i in asm["instances"]}
    assert poses["base_plate"]["position"] == [0, 0, 0]
    assert poses["bearing"]["position"] == [0, 0, 2]  # in the 6 mm pocket of the 8 mm plate
    assert poses["shaft"]["position"] == [0, 0, 0]  # offset -2 from the bearing's bottom
    assert poses["knob"]["position"] == [0, 0, 42]  # bore top on the shaft's top (52 - 10)
    assert poses["bracket"]["position"] == [-40, 0, 8]
    for n, y in (("screw_1", -20), ("screw_2", 20)):
        assert poses[n]["position"] == [-30, y, 9.6]  # under the head on the bracket's 1.6 mm base
    assert poses["knob_set_screw"]["position"] == [7.2, 0, 47]  # its tip on the shaft's D-flat (x = 3.2)
    assert asm["dof"]["total"] == 1 and asm["dof"]["joints"]["shaft_spin"] == 1
    joins = {j["name"]: (j.get("join"), j.get("join_exempt"), j.get("join_ok")) for j in asm["joints"]}
    assert joins["bearing_in_bore"] == ({"kind": "pressed"}, None, True)
    assert joins["knob_on_shaft"] == ({"kind": "clamped", "clamps": ["knob_set_screw"]}, None, True)
    assert joins["bracket_on_plate"] == ({"kind": "fastened", "screws": ["screw_1", "screw_2"]}, None, True)
    assert joins["knob_set_screw_in_knob"] == (None, "hardware", None)
    threads = {i["name"]: i.get("threads_into") for i in asm["instances"]}
    assert threads["screw_1"] == threads["screw_2"] == ["base_plate"]  # the plate's tapped M5 holes
    assert {j["name"]: j["type"] for j in asm["joints"]}["shaft_spin"] == "revolute"
    motion = {m["joint"]: m for m in asm["motion"]}
    assert motion["shaft_spin"]["samples"] == 12 and motion["shaft_spin"]["collisions"] == 0
    assert set(motion["shaft_spin"]["moving"]) == {"shaft", "knob", "knob_set_screw"}
    # provenance flows to every instance
    prov = {i["name"]: i["provenance"] for i in asm["instances"]}
    assert prov["screw_2"]["vendor"] == "library" and prov["shaft"]["tag"] == "TURNED"


def test_joints_zoo_has_all_five(tmp_path, kernel):
    root = _copy(ZOO, tmp_path, "zoo")
    asm = kernel.build(root)["assembly"]
    assert asm["ok"] and asm["summary"]["errors"] == 0 and asm["summary"]["warnings"] == 0, asm["findings"]
    types = {j["type"] for j in asm["joints"]}
    assert types == {"rigid", "revolute", "linear", "cylindrical", "ball"}
    assert asm["dof"]["joints"] == {"block_on_base": 0, "arm_hinge": 1, "slider_rail": 1, "plunger_bore": 2,
                                    "joystick_ball": 3}
    assert asm["dof"]["total"] == 7
    poses = {i["name"]: i["pose"] for i in asm["instances"]}
    assert poses["slider"]["position"] == [-50, -30, 10]  # rail start + 10 mm
    assert poses["plunger"]["position"] == [30, -25, -15]  # lifted 5 mm: shank top 5 above the plate
    assert poses["joystick"]["position"] == [40, 30, 18] and poses["joystick"]["rotation"] == [10, -15, 0]
    assert poses["arm"]["rotation"] == [0, 0, 30]
    assert sum(m["samples"] for m in asm["motion"]) == 13 + 9 + 40 + 15


def test_problems_fire_every_check(tmp_path, kernel, evidence_dir):
    root = _copy(PROBLEMS, tmp_path, "problems")
    asm = kernel.build(root)["assembly"]
    fired = {f["rule"] for f in asm["findings"] if f["severity"] in ("error", "warning")}
    assert fired >= {"assembly.ground", "assembly.joint_target", "assembly.frame_lost", "assembly.limits",
                     "assembly.floating", "assembly.loop", "assembly.interference",
                     "assembly.motion_interference", "assembly.mock_unattached", "assembly.rigid_join"}, fired
    held = [f for f in asm["findings"] if f["rule"] == "assembly.rigid_join"]
    assert [f["joint"] for f in held] == ["post_seat"] and "does not say how it is held" in held[0]["message"]
    mock = next(f for f in asm["findings"] if f["rule"] == "assembly.mock_unattached")
    assert "loose_sensor" in mock["message"] and "mount" in mock["message"]
    loop = next(f for f in asm["findings"] if f["rule"] == "assembly.loop")
    assert loop["measured"] == pytest.approx(5.0)
    motion = next(f for f in asm["findings"] if f["rule"] == "assembly.motion_interference")
    assert motion["components"] == ["arm", "post"] and motion["refs"]
    assert {r["component"] for r in motion["refs"]} == {"arm", "post"}
    targets = [f["message"] for f in asm["findings"] if f["rule"] == "assembly.joint_target"]
    assert any("tuple" in m for m in targets) and any("bare_part" in m for m in targets)
    (evidence_dir / "assembly-problems.json").write_text(json.dumps(asm["findings"], indent=1), encoding="utf-8")


def test_library_and_part_frames(demo_project, kernel):
    items = {i["name"]: i for i in kernel.build(demo_project, assembly=False)["items"]}
    bearing = items["bearing_6000"]["frames"]
    assert {"bore", "outer", "top", "bottom", "a", "b"} <= set(bearing)
    assert bearing["bore"]["origin"] == [0, 0, 0] and bearing["bore"]["z"] == [0, 0, 1]
    assert bearing["top"]["origin"][2] == pytest.approx(8, abs=1e-3)
    screw = items["screw_m5x12"]["frames"]
    assert screw["head"]["z"] == [0, 0, -1] and screw["axis"]["z"] == [0, 0, 1]
    assert screw["tip"]["origin"] == [0, 0, -12]


def test_named_frames_in_part_files(tmp_path, kernel):
    root = _copy(ZOO, tmp_path, "zoo")
    items = {i["name"]: i for i in kernel.build(root, parts=["base", "slider"], components=False,
                                                assembly=False)["items"]}
    frames = items["base"]["frames"]
    assert frames["hinge"]["kind"] == "axis" and frames["hinge"]["origin"] == [-55, 25, 10]
    assert frames["rail"]["z"] == [1, 0, 0]
    assert frames["socket"]["origin"] == [40, 30, 18]
    bad = root / "parts" / "slider.py"
    bad.write_text(bad.read_text(encoding="utf-8").replace('FRAMES = {"carriage": Axis((0, 0, 0), (1, 0, 0))}',
                                                           'FRAMES = {"carriage": 42}'), encoding="utf-8")
    item = kernel.build(root, parts=["slider"], components=False, assembly=False)["items"][0]
    assert not item["ok"] and "FRAMES['carriage']" in item["error"]


def test_frames_refound_after_rebuild(demo_project, kernel):
    """A face whose index changed is re-found by its signature; a moved one is re-found with a
    warning; one the rebuild removed (the bearing pocket) loses its joint and says so."""
    kernel.build(demo_project)
    asm_file = demo_project / "assembly.py"
    text = asm_file.read_text(encoding="utf-8")
    # the index the file remembers is stale (as after a rebuild that renumbers faces); the signature is not
    asm_file.write_text(text.replace('face("base_plate", 12,', 'face("base_plate", 3,'), encoding="utf-8")
    asm = kernel.build(demo_project, parts=[], components=False)["assembly"]
    moved = [f for f in asm["findings"] if f["rule"] == "assembly.frame_moved"]
    assert asm["summary"]["errors"] == 0, asm["findings"]
    assert moved and all(f["severity"] == "info" and "is now face" in f["message"] for f in moved)
    assert {i["name"]: i["pose"]["position"] for i in asm["instances"]}["bearing"] == [0, 0, 2]
    assert "face 3 is now face 12" in moved[0]["message"]
    asm_file.write_text(text, encoding="utf-8")
    # the pocket moves 1 mm deeper: the only r13 cylinder is re-found where it is now, with a warning
    plate = demo_project / "parts" / "base_plate.py"
    src = plate.read_text(encoding="utf-8")
    plate.write_text(src.replace("top.bore(BEARING_OD, depth=6,", "top.bore(BEARING_OD, depth=7,"), encoding="utf-8")
    asm = kernel.build(demo_project, parts=["base_plate"], components=False)["assembly"]
    moved = [f for f in asm["findings"] if f["rule"] == "assembly.frame_moved"]
    assert moved and moved[0]["severity"] == "warning" and "0.5 mm from where it was" in moved[0]["message"]
    assert {i["name"]: i["pose"]["position"] for i in asm["instances"]}["bearing"] == [0, 0, 1]
    # take the bearing pocket away
    plate.write_text(src.replace('top.bore(BEARING_OD, depth=6, finish="bore")', "pass"), encoding="utf-8")
    asm = kernel.build(demo_project, parts=["base_plate"], components=False)["assembly"]
    lost = [f for f in asm["findings"] if f["rule"] == "assembly.frame_lost"]
    assert lost and "bearing_in_bore" in lost[0]["message"] and "cannot be found" in lost[0]["message"]
    assert "bearing" in asm["floating"]


SCREW_TOML = '''[source]
kind = "bought"
vendor = "library"
description = "Socket head cap screw M4 x 12"
cad_origin = "parametric"
retrieved = "2026-11-29"

[library]
generator = "bd_warehouse.fastener.SocketHeadCapScrew"
size = "M4-0.7"
params = { length = 12, fastener_type = "iso4762" }
'''


@pytest.mark.parametrize("tapped, severity", [(True, "info"), (False, "error")])
def test_screw_in_a_tapped_hole_is_thread_engagement(tmp_path, kernel, tapped, severity):
    """A fastened screw whose thread overlaps a tapped hole's wall is engagement (info); the same
    screw driven into solid stock is interference (error)."""
    from gusset.service import ProjectService

    root = tmp_path / "tapped"
    (root / "parts").mkdir(parents=True)
    (root / "components" / "screw_m4x12").mkdir(parents=True)
    (root / "gusset.toml").write_text('[project]\nname = "tapped"\nunits = "mm"\n', encoding="utf-8")
    (root / "components" / "screw_m4x12" / "component.toml").write_text(SCREW_TOML, encoding="utf-8")
    tap = 'top.tap("M4", depth=10, at=(0, 0), drill_diameter=3.0)' if tapped else "pass"
    (root / "parts" / "block.py").write_text(
        "from build123d import *\nfrom gusset import made, Machined\n"
        'PART = made(by="jlccnc", process=Machined(material="6061-T6", stock=(30, 30, 20)))\n'
        f'm = PART.builder()\nm.stock()\ntop = m.setup("top", "+Z")\n{tap}\nresult = m.part()\n', encoding="utf-8")
    (root / "parts" / "plate.py").write_text(
        "from build123d import *\nfrom gusset import made, Machined\n"
        'PART = made(by="jlccnc", process=Machined(material="6061-T6", stock=(30, 30, 4)))\n'
        'm = PART.builder()\nm.stock()\ntop = m.setup("top", "+Z")\ntop.drill(4.5, through=True, at=(0, 0))\n'
        "result = m.part()\n", encoding="utf-8")
    s = ProjectService(root, kernel)
    s.regen()
    s.add_component("block", ground=True)
    s.add_component("plate")
    up = next(f["ref"] for f in s.joint_frames("block")["faces"] if f["type"] == "plane" and f.get("normal") == [0, 0, 1])
    down = next(f["ref"] for f in s.joint_frames("plate")["faces"] if f["type"] == "plane"
                and f.get("normal") == [0, 0, -1])
    s.add_joint("rigid", up, down, join="fastened")
    out = s.fasten("screw_m4x12", next(f["ref"] for f in s.joint_frames("plate")["faces"] if f["type"] == "cylinder"))
    assert out["holds"] == "plate_rigid"
    found = [f for f in s.assembly["findings"] if f["rule"] == "assembly.interference"]
    assert [f["severity"] for f in found] == [severity]
    assert ("engages a tapped hole" in found[0]["message"]) == tapped
    # the fastened joint holds when the screw ends in the tapped hole, and not in solid stock
    held = [f["message"] for f in s.assembly["findings"] if f["rule"] == "assembly.rigid_join"]
    assert held == ([] if tapped else ["rigid joint 'plate_rigid': screw screw_m4x12_1 ends in neither a nut nor a "
                                       "tapped thread: tap the hole in block for it, or put a nut on it"])

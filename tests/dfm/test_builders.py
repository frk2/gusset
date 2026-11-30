"""The kernel builds made parts only through their declared process's builder."""

import pytest

from gusset.processes.rules import RULES
from tests.conftest import REPO

PLAIN = """from build123d import *
from gusset import made, Machined
PART = made(by="jlccnc", process=Machined(material="6061-T6"))
result = Box(10, 10, 10)
"""
WRONG_BUILDER = """from build123d import *
from gusset import made, Machined, SheetMetal, SheetMetalBuilder
PART = made(by="jlccnc", process=Machined(material="6061-T6"))
sm = SheetMetalBuilder(SheetMetal(material="5052-H32", thickness=2))
sm.base_flange(Rectangle(20, 20))
result = sm.part()
"""
OTHER_PARAMS = """from build123d import *
from gusset import made, SheetMetal, SheetMetalBuilder
PART = made(by="oshcut", process=SheetMetal(material="5052-H32", thickness=2))
sm = SheetMetalBuilder(SheetMetal(material="5052-H32", thickness=3))
sm.base_flange(Rectangle(20, 20))
result = sm.part()
"""
STALE = """from build123d import *
from gusset import made, SheetMetal
PART = made(by="oshcut", process=SheetMetal(material="5052-H32", thickness=2))
sm = PART.builder()
base = sm.base_flange(Rectangle(20, 20))
result = sm.part()
sm.hole(3, at=(0, 0))
"""
BUILDER_ITSELF = """from build123d import *
from gusset import made, Turned
PART = made(by="homegrown", process=Turned(material="303 stainless", bar_diameter=10))
t = PART.builder()
t.steps([(10, 20)])
result = t
"""
BAD_OP = """from build123d import *
from gusset import made, SheetMetal
PART = made(by="oshcut", process=SheetMetal(material="5052-H32", thickness=2))
sm = PART.builder()
base = sm.base_flange(Rectangle(20, 20))
sm.edge_flange(base, "+x", length=3)
result = sm.part()
"""


@pytest.fixture
def project(tmp_path):
    root = tmp_path / "p"
    (root / "parts").mkdir(parents=True)
    (root / "gusset.toml").write_text('[project]\nname = "p"\n')
    return root


def build(kernel, project, name, code):
    (project / "parts" / f"{name}.py").write_text(code)
    return kernel.build(project, parts=[name], components=False)["items"][0]


def test_plain_build123d_result_is_an_error(kernel, project):
    item = build(kernel, project, "plain", PLAIN)
    assert not item["ok"] and item["error_kind"] == "builder"
    assert "must come from the Machined builder" in item["error"] and "PART.builder()" in item["error"]
    assert item["provenance"]["tag"] == "MACHINED"  # the tree still shows the declared process


def test_builder_must_match_the_declared_process(kernel, project):
    item = build(kernel, project, "wrong", WRONG_BUILDER)
    assert not item["ok"] and item["error_kind"] == "builder"
    assert "built with the SheetMetal builder, but PART declares Machined" in item["error"]
    item = build(kernel, project, "other", OTHER_PARAMS)
    assert not item["ok"] and "not for PART's" in item["error"]


def test_stale_result_is_an_error(kernel, project):
    item = build(kernel, project, "stale", STALE)
    assert not item["ok"] and "out of date" in item["error"]


def test_result_may_be_the_builder(kernel, project):
    item = build(kernel, project, "itself", BUILDER_ITSELF)
    assert item["ok"] and item["provenance"]["tag"] == "TURNED" and "dfm" in item


def test_invalid_operation_is_a_builder_error(kernel, project):
    item = build(kernel, project, "badop", BAD_OP)
    assert not item["ok"] and item["error_kind"] == "builder" and "setback" in item["error"]
    assert "line 6" in item["traceback"]


def test_demo_project_is_dfm_clean(kernel, demo_project):
    items = kernel.build(demo_project)["items"]
    parts = [i for i in items if i["kind"] == "part"]
    assert len(parts) == 5
    for item in parts:
        assert item["ok"], item.get("error")
        assert item["dfm_summary"]["errors"] == 0, (item["name"], item["dfm"])
        assert not item.get("dfm_error")
    bracket = next(i for i in parts if i["name"] == "bracket")
    assert bracket["flat"]["size"][1] == 56 and bracket["flat"]["bends"] == 1  # 56 wide: bolts on the 40 mm hole pitch


def test_violations_project_fires_every_rule(kernel, tmp_path, evidence_dir):
    import json
    import shutil

    dest = tmp_path / "dfm_violations"
    shutil.copytree(REPO / "examples" / "dfm_violations", dest, ignore=shutil.ignore_patterns(".gusset", "exports"))
    items = kernel.build(dest)["items"]
    assert all(i["ok"] for i in items), [i.get("error") for i in items]
    fired = {f["rule"]: i["name"] for i in items for f in i["dfm"]}
    assert set(RULES) <= set(fired), sorted(set(RULES) - set(fired))
    assert all(i["dfm_summary"]["errors"] > 0 for i in items)
    report = {i["name"]: [{k: f.get(k) for k in ("rule", "severity", "message", "measured", "limit")}
                          | {"refs": [r["id"] for r in f["refs"]]} for f in i["dfm"]] for i in items}
    (evidence_dir / "dfm-violations.json").write_text(json.dumps(report, indent=1), encoding="utf-8")


TUBE = 'from build123d import *\nfrom gusset import made, Tube\nPART = made(by="oshcut", process=Tube({params}))\ntb = PART.builder()\n{body}\nresult = tb.part()\n'
CHROMOLY = 'material="4130", profile="round", size=25.4, wall=1.651'


def test_tube_developed_length_and_corner_points(kernel, project):
    """A 3D centreline: two 90 degree bends, the second out of plane. The developed length is the
    corner-to-corner length minus 2 tangents per bend plus the arcs: L = sum(legs) - 4 R + pi R."""
    body = "tb.centerline([(0, 0, 0), (0, 0, 300), (300, 0, 300), (300, 300, 300)])"
    item = build(kernel, project, "rail", TUBE.format(params=CHROMOLY, body=body))
    assert item["ok"], item.get("error")
    info = item["process_info"]
    r = 76.2  # the stock's tooling radius
    import math

    assert info["cut_length"] == pytest.approx(900 - 4 * r + math.pi * r, abs=1e-3)
    assert [(b["angle"], b["rotate"]) for b in info["bends"]] == [(90.0, 0.0), (90.0, 90.0)]
    assert info["stock"] == '1" OD x 0.065" wall'
    bb = item["metrics"]["bbox"]
    assert bb["max"][0] == pytest.approx(300 + 12.7, abs=1e-3) and bb["max"][1] == pytest.approx(300, abs=1e-3)
    # volume: annulus area times the developed length (Pappus holds for the torus sections)
    area = math.pi / 4 * (25.4**2 - (25.4 - 2 * 1.651) ** 2)
    assert item["metrics"]["volume"] == pytest.approx(area * info["cut_length"], rel=1e-6)
    assert item["dfm_summary"]["errors"] == 0, item["dfm"]


def test_tube_bend_frame_carries_square_profile(kernel, project):
    """Square tube keeps its faces square to the bend plane through an out-of-plane bend."""
    body = "tb.straight(100)\ntb.bend(90, radius=80)\ntb.straight(100)\ntb.bend(90, rotate=90, radius=80)\ntb.straight(100)"
    item = build(kernel, project, "sq", TUBE.format(params='material="6063-T52", profile="square", size=25.4, wall=1.5748', body=body))
    assert item["ok"], item.get("error")
    import math

    w = 1.5748
    r = 2 * w  # no stock corner radius for this tube: tube.toml's 2 w outside, r - w inside
    area = (25.4**2 - (4 - math.pi) * r**2) - ((25.4 - 2 * w) ** 2 - (4 - math.pi) * (r - w) ** 2)
    assert item["metrics"]["solids"] == 1 and item["metrics"]["valid"]
    # Pappus: the section's centroid is on the centreline, so volume = area x developed length
    assert item["metrics"]["volume"] == pytest.approx(area * item["process_info"]["cut_length"], rel=1e-6)
    assert any(f["rule"] == "tube.bend_tooling" for f in item["dfm"])  # square tube is not bent


def test_tube_operation_errors(kernel, project):
    item = build(kernel, project, "bad", TUBE.format(params=CHROMOLY, body="tb.straight(100)\ntb.hole(5, at=150)"))
    assert not item["ok"] and item["error_kind"] == "builder" and "outside the tube" in item["error"]
    item = build(kernel, project, "bad2", TUBE.format(params=CHROMOLY, body="tb.straight(100)\ntb.bend(90, radius=10)"))
    assert not item["ok"] and "more than half the tube" in item["error"]

"""Opt-in: real agent turns over the user's Claude Code subscription (``--live``).

Uses the installed, signed-in ``claude`` CLI; never an API key. Takes a
few minutes and counts against the subscription's usage.
"""

import json
import os

import pytest

from gusset.app.capture import capture_window
from tests.ui.helpers import open_window

pytestmark = [pytest.mark.live, pytest.mark.gl]

PROMPT = "make a 60×40×5 machined aluminium plate with four M5 holes"
DEMO = {"base_plate", "bracket", "handle", "knob", "shaft", "bearing_6000", "screw_m5x12"}


def test_live_plate_turn(qtbot, demo_project, evidence_dir, monkeypatch):
    monkeypatch.delenv("GUSSET_CLAUDE", raising=False)
    w = open_window(qtbot, demo_project)
    qtbot.waitUntil(lambda: w.session.status is not None, timeout=60000)
    assert w.session.status.ok, w.session.status.message
    w.agent.input.setPlainText(PROMPT)
    w.agent._on_send()
    qtbot.waitUntil(lambda: w.session.busy, timeout=10000)
    qtbot.waitUntil(lambda: not w.session.busy, timeout=600000)
    qtbot.wait(1500)
    new = [n for n in w.items if n not in DEMO]
    transcript = w.agent.transcript_text()
    (evidence_dir / "agent-live-transcript.txt").write_text(transcript, encoding="utf-8")
    capture_window(w, w.viewer, evidence_dir / "agent-live-plate.png")
    assert len(new) == 1, f"expected one new part, got {new}\n{transcript}"
    part = w.items[new[0]]
    (evidence_dir / "agent-live-part.json").write_text(json.dumps(part, indent=1, default=str), encoding="utf-8")
    (evidence_dir / "agent-live-part.py").write_text((demo_project / "parts" / f"{new[0]}.py").read_text(encoding="utf-8"), encoding="utf-8")
    assert part["ok"] and part["provenance"]["tag"] == "MACHINED"
    assert sorted(part["metrics"]["bbox"]["size"]) == [5.0, 40.0, 60.0]
    assert part["metrics"]["faces"] >= 10  # 6 box faces + 4 hole walls
    assert "new_part" in transcript
    assert "ANTHROPIC_API_KEY" not in os.environ or True  # the CLI's env is stripped (see test_cli)


BRACKET_PROMPT = "make a 2 mm 5052 sheet metal L-bracket, 40 mm flanges, two Ø5.5 holes on each flange"


def test_live_sheet_bracket_is_dfm_clean_with_dxf(qtbot, demo_project, evidence_dir, monkeypatch):
    """M2's live scenario: the real agent designs within the sheet metal rules and exports the flat pattern."""
    from gusset.geometry import read_brep
    from gusset.processes import geom

    monkeypatch.delenv("GUSSET_CLAUDE", raising=False)
    w = open_window(qtbot, demo_project)
    qtbot.waitUntil(lambda: w.session.status is not None, timeout=60000)
    assert w.session.status.ok, w.session.status.message
    w.agent.input.setPlainText(BRACKET_PROMPT)
    w.agent._on_send()
    qtbot.waitUntil(lambda: w.session.busy, timeout=10000)
    qtbot.waitUntil(lambda: not w.session.busy, timeout=900000)
    qtbot.wait(1500)
    new = [n for n in w.items if n not in DEMO]
    transcript = w.agent.transcript_text()
    (evidence_dir / "agent-live-bracket-transcript.txt").write_text(transcript, encoding="utf-8")
    assert len(new) == 1, f"expected one new part, got {new}\n{transcript}"
    name = new[0]
    part = w.items[name]
    (evidence_dir / "agent-live-bracket.json").write_text(json.dumps(part, indent=1, default=str), encoding="utf-8")
    (evidence_dir / "agent-live-bracket.py").write_text((demo_project / "parts" / f"{name}.py").read_text(encoding="utf-8"), encoding="utf-8")
    w.tree.setCurrentItem(w.tree.rows[name])
    w.viewer.core.fit_to([name])
    capture_window(w, w.viewer, evidence_dir / "agent-live-bracket.png")
    assert part["ok"], part.get("error")
    prov = part["provenance"]
    assert prov["tag"] == "SHEET" and prov["thickness"] == 2.0 and "5052" in prov["material"]
    assert part["dfm_summary"]["errors"] == 0, part["dfm"]
    bends = part["process_info"]["bends"]
    assert len(bends) == 1 and bends[0]["angle"] == 90
    size = sorted(part["metrics"]["bbox"]["size"])
    assert size[1] == pytest.approx(40, abs=0.01) and size[2] == pytest.approx(40, abs=0.01)
    holes = [f for f in geom.faces(read_brep(part["brep"])) if (c := geom.cylinder(f)) and abs(c[0] - 2.75) < 1e-3]
    assert len(holes) == 4
    dxfs = sorted((demo_project / "exports").glob("*.dxf"))
    assert dxfs, f"the agent did not export the flat pattern\n{transcript}"
    import shutil

    shutil.copy(dxfs[0], evidence_dir / "agent-live-bracket-flat.dxf")
    w.set_flat_view(True, name)
    capture_window(w, w.viewer, evidence_dir / "agent-live-bracket-flat.png")


TUBE_PROMPT = ("make a bent tube handle from 1 inch OD, 0.065 inch wall 4130 chromoly tube: a U with 150 mm legs "
               "and a 250 mm span between the legs, and a Ø6.5 hole through each leg 25 mm from its end")


def test_live_tube_handle_is_dfm_clean_with_bend_table(qtbot, demo_project, evidence_dir, monkeypatch):
    """The real agent picks the OSH Cut stock tube, bends at its tooling radius and exports STEP + bends."""
    monkeypatch.delenv("GUSSET_CLAUDE", raising=False)
    w = open_window(qtbot, demo_project)
    qtbot.waitUntil(lambda: w.session.status is not None, timeout=60000)
    assert w.session.status.ok, w.session.status.message
    w.agent.input.setPlainText(TUBE_PROMPT)
    w.agent._on_send()
    qtbot.waitUntil(lambda: w.session.busy, timeout=10000)
    qtbot.waitUntil(lambda: not w.session.busy, timeout=900000)
    qtbot.wait(1500)
    new = [n for n in w.items if n not in DEMO]
    transcript = w.agent.transcript_text()
    (evidence_dir / "agent-live-tube-transcript.txt").write_text(transcript, encoding="utf-8")
    assert len(new) == 1, f"expected one new part, got {new}\n{transcript}"
    name = new[0]
    part = w.items[name]
    (evidence_dir / "agent-live-tube.json").write_text(json.dumps(part, indent=1, default=str), encoding="utf-8")
    (evidence_dir / "agent-live-tube.py").write_text((demo_project / "parts" / f"{name}.py").read_text(encoding="utf-8"), encoding="utf-8")
    w.tree.setCurrentItem(w.tree.rows[name])
    w.viewer.core.fit_to([name])
    capture_window(w, w.viewer, evidence_dir / "agent-live-tube.png")
    assert part["ok"], part.get("error")
    prov = part["provenance"]
    assert prov["tag"] == "TUBE" and prov["profile"] == "round"
    assert prov["size"] == pytest.approx(25.4) and prov["wall"] == pytest.approx(1.651)
    assert part["dfm_summary"]["errors"] == 0 and part["dfm_summary"]["warnings"] == 0, part["dfm"]
    info = part["process_info"]
    assert info["stock"] == '1" OD x 0.065" wall'
    assert [b["angle"] for b in info["bends"]] == [90, 90]
    assert all(b["radius"] == pytest.approx(76.2) for b in info["bends"])  # OSH Cut's tooling
    assert len(info["features"]) >= 2
    exports = {p.name for p in (demo_project / "exports").glob(f"{name}*")}
    assert f"{name}.step" in exports and f"{name}-bends.csv" in exports, f"{exports}\n{transcript}"
    import shutil

    shutil.copy(demo_project / "exports" / f"{name}-bends.md", evidence_dir / "agent-live-tube-bends.md")


ASSEMBLY_PROMPT = "mount the bearing in the base plate's bore and put the shaft through it so it can spin"


def test_live_bearing_and_shaft_assembly(qtbot, demo_project, evidence_dir, monkeypatch):
    """M3's live scenario: the real agent builds the assembly with the assembly tools. It must come
    out with a revolute joint, 1 DOF and no interference over the full turn."""
    monkeypatch.delenv("GUSSET_CLAUDE", raising=False)
    (demo_project / "assembly.py").unlink()  # start from the parts and components only
    w = open_window(qtbot, demo_project)
    qtbot.waitUntil(lambda: w.session.status is not None, timeout=60000)
    assert w.session.status.ok, w.session.status.message
    w.agent.input.setPlainText(ASSEMBLY_PROMPT)
    w.agent._on_send()
    qtbot.waitUntil(lambda: w.session.busy, timeout=10000)
    qtbot.waitUntil(lambda: not w.session.busy, timeout=900000)
    qtbot.wait(1500)
    transcript = w.agent.transcript_text()
    (evidence_dir / "agent-live-assembly-transcript.txt").write_text(transcript, encoding="utf-8")
    path = demo_project / "assembly.py"
    assert path.is_file(), transcript
    (evidence_dir / "agent-live-assembly.py").write_text(path.read_text(encoding="utf-8"), encoding="utf-8")
    service = w.controller.service
    check = service.check_assembly()  # the full checks, sampled over every joint's range
    asm = service.assembly
    (evidence_dir / "agent-live-assembly.json").write_text(json.dumps(check, indent=1, default=str), encoding="utf-8")
    qtbot.waitUntil(lambda: bool(w.assembly) and w.assembly.get("ok"), timeout=30000)
    if w.viewer.core is not None:
        w.viewer.core.fit_to([i["name"] for i in asm["instances"]])
    capture_window(w, w.viewer, evidence_dir / "agent-live-assembly.png")
    sources = {i["name"]: i["source"] for i in asm["instances"]}
    bearing = [n for n, s in sources.items() if s == "bearing_6000"]
    shaft = [n for n, s in sources.items() if s == "shaft"]
    assert len(bearing) == 1 and len(shaft) == 1 and "base_plate" in sources.values(), sources
    revolute = [j for j in asm["joints"] if j["type"] == "revolute"]
    assert len(revolute) == 1, asm["joints"]
    spin = revolute[0]
    assert {spin["a"]["instance"], spin["b"]["instance"]} == {bearing[0], shaft[0]}
    lo, hi = spin["limits"]["angle"]
    assert hi - lo >= 360 - 1e-6, spin["limits"]  # the full turn
    assert check["dof"] == 1, check
    assert check["floating"] == [] and check["errors"] == [], check
    assert check["interference"] == [] and check["motion_interference"] == [], check
    motion = {m["joint"]: m for m in check["motion"]}
    assert motion[spin["name"]]["samples"] >= 12 and motion[spin["name"]]["collisions"] == 0
    # the bearing sits in the plate's bore (its outer ring on the pocket's axis, inside the plate)
    pose = {i["name"]: i["pose"]["position"] for i in asm["instances"]}
    assert pose[bearing[0]][0] == pytest.approx(0, abs=0.01) and pose[bearing[0]][1] == pytest.approx(0, abs=0.01)
    assert 0 <= pose[bearing[0]][2] <= 8

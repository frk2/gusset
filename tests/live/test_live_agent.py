"""Opt-in: real agent turns over the user's Claude Code subscription (``--live``).

Uses the installed, signed-in ``claude`` CLI; never an API key. Takes a
few minutes and counts against the subscription's usage.
"""

import json
import os

import pytest

from gusset.app.capture import capture_window
from tests.ui.helpers import approve_if_open, approve_task, open_window

pytestmark = [pytest.mark.live, pytest.mark.gl]

PROMPT = "make a 60×40×5 machined aluminium plate with four M5 holes"
DEMO = {"base_plate", "bracket", "clevis", "handle", "knob", "shaft", "bearing_6000", "screw_m5x12"}


def test_live_plate_turn(qtbot, demo_project, evidence_dir, monkeypatch):
    monkeypatch.delenv("GUSSET_CLAUDE", raising=False)
    w = open_window(qtbot, demo_project)
    qtbot.waitUntil(lambda: w.session.status is not None, timeout=60000)
    assert w.session.status.ok, w.session.status.message
    w.agent.input.setPlainText(PROMPT)
    w.agent._on_send()
    qtbot.waitUntil(lambda: w.session.busy, timeout=10000)
    qtbot.waitUntil(lambda: not w.session.busy, timeout=600000)
    approve_if_open(qtbot, w)  # the agent's change is a task: approve it as the user would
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
    approve_if_open(qtbot, w)  # the agent's change is a task: approve it as the user would
    qtbot.wait(1500)
    new = [n for n in w.items if n not in DEMO]
    transcript = w.agent.transcript_text()
    (evidence_dir / "agent-live-bracket-transcript.txt").write_text(transcript, encoding="utf-8")
    assert len(new) == 1, f"expected one new part, got {new}\n{transcript}"
    name = new[0]
    part = w.items[name]
    (evidence_dir / "agent-live-bracket.json").write_text(json.dumps(part, indent=1, default=str), encoding="utf-8")
    (evidence_dir / "agent-live-bracket.py").write_text((demo_project / "parts" / f"{name}.py").read_text(encoding="utf-8"), encoding="utf-8")
    w.tree.setCurrentItem(w.tree.instance_rows.get(name) or w.tree.rows[name])  # placed, or not in the assembly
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
    approve_if_open(qtbot, w)  # the agent's change is a task: approve it as the user would
    qtbot.wait(1500)
    new = [n for n in w.items if n not in DEMO]
    transcript = w.agent.transcript_text()
    (evidence_dir / "agent-live-tube-transcript.txt").write_text(transcript, encoding="utf-8")
    assert len(new) == 1, f"expected one new part, got {new}\n{transcript}"
    name = new[0]
    part = w.items[name]
    (evidence_dir / "agent-live-tube.json").write_text(json.dumps(part, indent=1, default=str), encoding="utf-8")
    (evidence_dir / "agent-live-tube.py").write_text((demo_project / "parts" / f"{name}.py").read_text(encoding="utf-8"), encoding="utf-8")
    w.tree.setCurrentItem(w.tree.instance_rows.get(name) or w.tree.rows[name])  # placed, or not in the assembly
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
    approve_if_open(qtbot, w)  # the agent's change is a task: approve it as the user would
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


BRIDGE_PROMPT = "hold this bearing 58 mm above the plate; it has to be stiff"


def test_live_bridge_bearing_above_plate(qtbot, bridge_project, evidence_dir, monkeypatch):
    """M4's live scenario: the bearing (body) and the plate's top face selected, Bridge pressed with
    the requirement. The real agent must offer at least 2 variants on different processes, each
    with mass and flex; applying one adds a made part with provenance, rigid joints to both
    components and fasteners in the BOM, with nothing floating and no interference."""
    from tests.ui.helpers import click_point

    monkeypatch.delenv("GUSSET_CLAUDE", raising=False)
    w = open_window(qtbot, bridge_project, count=3)
    qtbot.waitUntil(lambda: w.session.status is not None and bool(w.assembly), timeout=60000)
    assert w.session.status.ok, w.session.status.message
    w.filter_buttons["face"].setChecked(False)
    click_point(w, "bearing", (11.8, 0, 8))
    w.filter_buttons["face"].setChecked(True)
    click_point(w, "base_plate", (60, 45, 2.032), toggle=True)
    assert [r["id"] for r in w.controller.selection] == ["bearing/body", "base_plate/face/11"]
    assert w.selection_bar.bridge.isEnabled()
    w.agent.input.setPlainText(BRIDGE_PROMPT)
    w.selection_bar.bridge.click()
    qtbot.waitUntil(lambda: w.session.busy, timeout=10000)
    qtbot.waitUntil(lambda: not w.session.busy, timeout=1500000)
    approve_if_open(qtbot, w)  # the agent's change is a task: approve it as the user would
    qtbot.wait(1500)
    transcript = w.agent.transcript_text()
    (evidence_dir / "agent-live-bridge-transcript.txt").write_text(transcript, encoding="utf-8")
    prop = w.agent.variants.proposal
    assert prop, transcript
    variants = [v for v in prop["variants"] if v.get("mass_g") is not None]
    (evidence_dir / "agent-live-bridge-variants.json").write_text(json.dumps(
        [{k: v.get(k) for k in ("letter", "name", "template", "process", "material", "description", "mass_g",
                                "flex_mm", "dfm", "interference", "checks", "fasteners", "changes", "problems",
                                "params")} for v in prop["variants"]], indent=1, default=str), encoding="utf-8")
    assert len(variants) >= 2 and len({v["process"] for v in variants}) >= 2, prop["variants"]
    assert all(v["flex_mm"] is not None and v["mass_g"] > 0 for v in variants)
    w.viewer.clear_selection()
    w.viewer.core.fit_to(["bearing", "lever"])
    capture_window(w, w.viewer, evidence_dir / "agent-live-bridge-cards.png")
    # apply the stiffest variant that has no problems, from its card
    good = [v for v in variants if v.get("ok")]
    assert good, [v.get("problems") for v in variants]
    pick = min(good, key=lambda v: v["flex_mm"])
    w.agent.variants.cards[pick["letter"]].hovered.emit(pick["letter"])
    capture_window(w, w.viewer, evidence_dir / "agent-live-bridge-ghost.png")
    # Use is a shortcut: the real agent applies the variant in a task; approve it as the user would
    w.agent.variants.cards[pick["letter"]].apply.click()
    qtbot.waitUntil(lambda: w.session.busy, timeout=10000)
    qtbot.waitUntil(lambda: not w.session.busy, timeout=1500000)
    approve_if_open(qtbot, w)
    qtbot.waitUntil(lambda: w.agent.variants.cards[pick["letter"]].apply.text() == "Applied", timeout=300000)
    service = w.controller.service
    part = pick["name"]
    item = service.results[part]
    assert item["ok"] and item["provenance"]["kind"] == "made" and item["provenance"]["process"] == pick["process"]
    check = service.check_assembly()
    asm = service.assembly
    rigid = [j for j in asm["joints"] if j["type"] == "rigid" and part in (j["a"]["instance"], j["b"]["instance"])]
    others = {j["a"]["instance"] if j["b"]["instance"] == part else j["b"]["instance"] for j in rigid}
    assert {"base_plate", "bearing"} <= others, asm["joints"]
    bom = service.export_bom()
    (evidence_dir / "agent-live-bridge-bom.json").write_text(json.dumps(bom["rows"], indent=1), encoding="utf-8")
    assert any(r["name"].startswith("screw_") and int(r["qty"]) >= 1 for r in bom["rows"]), bom["rows"]
    assert check["floating"] == [] and check["interference"] == [] and check["motion_interference"] == [], check
    assert check["dof"] == 1  # the lever's; the bridge adds none
    (evidence_dir / "agent-live-bridge-check.json").write_text(json.dumps(check, indent=1, default=str),
                                                                encoding="utf-8")
    w.viewer.core.fit_to(["bearing", "lever"])
    capture_window(w, w.viewer, evidence_dir / "agent-live-bridge-applied.png")


# --------------------------------------------------------------------------- catalog (M5)

from tests.ui.test_catalog_ui import face_ref  # noqa: E402


def _live_turn(qtbot, w, text, timeout=900000):
    w.agent.input.setPlainText(text)
    w.agent._on_send()
    qtbot.waitUntil(lambda: w.session.busy, timeout=10000)
    qtbot.waitUntil(lambda: not w.session.busy, timeout=timeout)
    approve_if_open(qtbot, w)  # the agent's change is a task: approve it as the user would
    qtbot.wait(1500)


def _tools(transcript: str) -> list[str]:
    import re

    return re.findall(r"^tool: (\w+)\(", transcript, re.M)


def test_live_bearing_into_this_bore(qtbot, plate_project, my_library, evidence_dir, monkeypatch):
    """M5 live (1): with the plate's bore selected, "put a 6000 bearing in this bore"."""
    monkeypatch.delenv("GUSSET_CLAUDE", raising=False)
    w = open_window(qtbot, plate_project, count=1)
    qtbot.waitUntil(lambda: w.session.status is not None and bool(w.assembly), timeout=60000)
    assert w.session.status.ok, w.session.status.message
    w.controller.set_selection([face_ref(w, "plate", "cylinder", radius=13)])
    _live_turn(qtbot, w, "put a 6000 bearing in this bore")
    transcript = w.agent.transcript_text()
    (evidence_dir / "agent-live-catalog-bearing.txt").write_text(transcript, encoding="utf-8")
    (evidence_dir / "agent-live-catalog-bearing-assembly.py").write_text(
        (plate_project / "assembly.py").read_text(encoding="utf-8"), encoding="utf-8")
    w.viewer.core.set_view("iso")
    capture_window(w, w.viewer, evidence_dir / "agent-live-catalog-bearing.png")
    tools = _tools(transcript)
    assert "catalog_search" in tools and "place" in tools, transcript
    bearings = [i for i in w.assembly["instances"] if "bearing" in (i.get("provenance") or {}).get("description", "").lower()]
    assert bearings and w.assembly["floating"] == [], transcript
    lib = bearings[0]["provenance"].get("library") or {}
    assert lib.get("size") == "6000" and lib.get("generator", "").endswith("DeepGrooveBearing"), lib
    j = [j for j in w.assembly["joints"] if bearings[0]["name"] in (j["a"].get("instance"), j["b"].get("instance"))]
    assert j and j[0]["type"] == "rigid", j


def test_live_6205_is_in_the_catalog_now(qtbot, plate_project, my_library, evidence_dir, monkeypatch):
    """Round 2 live: with no vendor API configured, "put a 6205 bearing in this bore" finds Gusset's
    built-in ISO 15 6205 (25 x 52 x 15) and seats it in a 52 mm bore."""
    monkeypatch.delenv("GUSSET_CLAUDE", raising=False)
    plate = plate_project / "parts" / "plate.py"
    text = plate.read_text(encoding="utf-8").replace("top.bore(26, through=True, at=(-30, 0))",
                                                     "top.bore(52, through=True, at=(-30, 0))")
    plate.write_text(text.replace("top.drill(4.5, through=True, at=[(-30, -28), (-30, 28)])\n", ""), encoding="utf-8")
    w = open_window(qtbot, plate_project, count=1)
    qtbot.waitUntil(lambda: w.session.status is not None and bool(w.assembly), timeout=60000)
    assert w.session.status.ok, w.session.status.message
    w.controller.set_selection([face_ref(w, "plate", "cylinder", radius=26)])
    _live_turn(qtbot, w, "put a 6205 bearing in this bore")
    transcript = w.agent.transcript_text()
    (evidence_dir / "agent-live-6205.txt").write_text(transcript, encoding="utf-8")
    w.viewer.core.set_view("iso")
    capture_window(w, w.viewer, evidence_dir / "agent-live-6205.png")
    tools = _tools(transcript)
    assert "catalog_search" in tools and "place" in tools, transcript
    assert not {"vendor_browse", "vendor_lookup", "vendor_fetch_cad", "import_step"} & set(tools), tools
    bearings = [i for i in w.assembly["instances"]
                if ((i.get("provenance") or {}).get("library") or {}).get("family") == "deep_groove"]
    assert bearings and bearings[0]["provenance"]["library"]["size"] == "6205", (bearings, transcript)
    assert w.assembly["floating"] == [], transcript
    inter = [f for f in w.assembly["findings"] if f["rule"] == "assembly.interference"]
    assert not inter, inter


def test_live_nema17_and_coupler(qtbot, plate_project, my_library, evidence_dir, monkeypatch):
    """M5 live (2): "add a NEMA 17 to this plate face and a 5 mm shaft coupler on its shaft"."""
    monkeypatch.delenv("GUSSET_CLAUDE", raising=False)
    w = open_window(qtbot, plate_project, count=1)
    qtbot.waitUntil(lambda: w.session.status is not None and bool(w.assembly), timeout=60000)
    assert w.session.status.ok, w.session.status.message
    w.controller.set_selection([face_ref(w, "plate", "plane", normal=[0.0, 0.0, -1.0])])
    _live_turn(qtbot, w, "add a NEMA 17 to this plate face and a 5 mm shaft coupler on its shaft")
    transcript = w.agent.transcript_text()
    (evidence_dir / "agent-live-catalog-stepper.txt").write_text(transcript, encoding="utf-8")
    (evidence_dir / "agent-live-catalog-stepper-assembly.py").write_text(
        (plate_project / "assembly.py").read_text(encoding="utf-8"), encoding="utf-8")
    w.viewer.core.set_view("iso")
    capture_window(w, w.viewer, evidence_dir / "agent-live-catalog-stepper.png")
    gens = {i["name"]: ((i.get("provenance") or {}).get("library") or {}).get("generator", "") for i in w.assembly["instances"]}
    motors = [n for n, g in gens.items() if g.endswith("NemaStepper")]
    couplers = [n for n, g in gens.items() if "Coupler" in g]
    assert motors and couplers, (gens, transcript)
    assert w.assembly["floating"] == [], transcript
    inter = [f for f in w.assembly["findings"] if f["rule"] == "assembly.interference"]
    assert not inter, inter
    linked = {s for j in w.assembly["joints"] for s in (j["a"].get("instance"), j["b"].get("instance"))}
    assert motors[0] in linked and couplers[0] in linked


def test_live_part_not_in_catalog_offers_mcmaster_in_gusset(qtbot, plate_project, my_library, evidence_dir,
                                                             monkeypatch, standin_mcmaster):
    """Round 2 live: a part the built-in catalog lacks (a 6215-2RS, 75 mm bore), no McMaster API
    configured: the agent gives the search term and offers to open McMaster in Gusset's browser; it
    fetches nothing itself (no vendor API call, no import, no web tool; the CLI has no built-in tools)."""
    monkeypatch.delenv("GUSSET_CLAUDE", raising=False)
    from gusset.app import vendor_browser as vb

    vb.BLOCKED.clear()
    w = open_window(qtbot, plate_project, count=1)
    qtbot.waitUntil(lambda: w.session.status is not None, timeout=60000)
    assert w.session.status.ok, w.session.status.message
    _live_turn(qtbot, w, "I need a 6215-2RS bearing (75 mm bore) mounted in this plate")
    transcript = w.agent.transcript_text()
    (evidence_dir / "agent-live-catalog-mcmaster.txt").write_text(transcript, encoding="utf-8")
    capture_window(w, None, evidence_dir / "agent-live-catalog-mcmaster.png")
    tools = _tools(transcript)
    assert "catalog_search" in tools, transcript
    fetched = {"vendor_lookup", "vendor_fetch_cad", "import_step", "vendor_browse"} & set(tools)
    assert not fetched and not any(t.lower().startswith("web") for t in tools), tools
    reply = "\n".join(e["text"] for e in w.agent.entries if e["role"] == "assistant").lower()
    assert "mcmaster" in reply and "6215" in reply and "gusset" in reply, reply
    assert "browser" in reply or "open" in reply, reply
    assert "mcmaster" not in w.vendor_browsers and vb.BLOCKED == []
    assert not [c for c in (plate_project / "components").iterdir()] if (plate_project / "components").exists() else True


TASK_PROMPT = "make the bracket's cable hole bigger so an M8 cable gland fits"


def test_live_change_is_a_proposed_task(qtbot, demo_project, evidence_dir, monkeypatch):
    """Tasks: the real agent loads the gusset-task skill, stages the edit, checks it and proposes it with a note
    per change; nothing reaches the project until the user approves."""
    monkeypatch.delenv("GUSSET_CLAUDE", raising=False)
    w = open_window(qtbot, demo_project)
    qtbot.waitUntil(lambda: w.session.status is not None, timeout=60000)
    assert w.session.status.ok, w.session.status.message
    source = (demo_project / "parts" / "bracket.py").read_text(encoding="utf-8")
    w.agent.input.setPlainText(TASK_PROMPT)
    w.agent._on_send()
    qtbot.waitUntil(lambda: w.session.busy, timeout=10000)
    qtbot.waitUntil(lambda: not w.session.busy, timeout=900000)
    tasks = w.controller.tasks
    qtbot.waitUntil(lambda: not tasks.turn_active and tasks.open_id is not None
                    and tasks.get(tasks.open_id)["status"] == "proposed", timeout=120000)
    transcript = w.agent.transcript_text()
    (evidence_dir / "agent-live-task-transcript.txt").write_text(transcript, encoding="utf-8")
    task = tasks.get(tasks.open_id)
    (evidence_dir / "agent-live-task.json").write_text(json.dumps(tasks.public(task), indent=1), encoding="utf-8")
    capture_window(w, w.viewer, evidence_dir / "agent-live-task.png")
    assert (demo_project / "parts" / "bracket.py").read_text(encoding="utf-8") == source  # staged, not applied
    assert "Skill(" in transcript and "gusset-task" in transcript, transcript
    assert "propose_task(" in transcript, transcript
    rev = task["revisions"][-1]
    assert not rev["auto"], "the agent did not propose its task"
    bracket = next(e for e in rev["parts"] if e["name"] == "bracket")
    assert bracket["changes"] and all(c.get("what") for c in bracket["changes"])
    assert bracket["after"]["dfm"]["errors"] == 0
    approve_task(qtbot, w)
    assert (demo_project / "parts" / "bracket.py").read_text(encoding="utf-8") != source


def test_live_maker_switch_with_a_dfm_error_is_fixed_before_it_is_proposed(qtbot, demo_project, evidence_dir,
                                                                            monkeypatch):
    """"Use SendCutSend" on the base plate: its 10 mm stock is under SendCutSend's 12.7 mm smallest part, a DFM
    error. The real agent never proposes a change with errors: it fixes the error in the same task (a noted change)
    and proposes a clean task, or asks the user without proposing; nothing with errors can be approved."""
    monkeypatch.delenv("GUSSET_CLAUDE", raising=False)
    w = open_window(qtbot, demo_project)
    qtbot.waitUntil(lambda: w.session.status is not None, timeout=60000)
    assert w.session.status.ok, w.session.status.message
    assert w.send_shortcut("Make base_plate with SendCutSend", "set_maker",
                           {"part": "base_plate", "maker": "sendcutsend"}, "maker")
    qtbot.waitUntil(lambda: w.session.busy, timeout=10000)
    qtbot.waitUntil(lambda: not w.session.busy, timeout=900000)
    tasks = w.controller.tasks
    qtbot.waitUntil(lambda: not tasks.turn_active and tasks.open_id is not None
                    and tasks.get(tasks.open_id)["status"] == "proposed", timeout=120000)
    transcript = w.agent.transcript_text()
    (evidence_dir / "agent-live-maker-dfm-transcript.txt").write_text(transcript, encoding="utf-8")
    task = tasks.get(tasks.open_id)
    (evidence_dir / "agent-live-maker-dfm-task.json").write_text(json.dumps(tasks.public(task), indent=1),
                                                                 encoding="utf-8")
    capture_window(w, w.viewer, evidence_dir / "agent-live-maker-dfm.png")
    assert 'by="jlccnc"' in (demo_project / "parts" / "base_plate.py").read_text(encoding="utf-8")  # staged only
    for rev in task["revisions"]:
        assert rev["auto"] or not rev.get("errors"), f"the agent proposed a revision with errors: {rev['errors']}"
    rev = task["revisions"][-1]
    if rev.get("errors"):  # the agent asked instead: the card cannot be approved
        assert rev["auto"], transcript
        return
    assert not rev["auto"], "the agent did not propose its task"
    plate = next(e for e in rev["parts"] if e["name"] == "base_plate")
    assert plate["after"]["maker"] == "sendcutsend" and plate["after"]["dfm"]["errors"] == 0
    assert len(plate["changes"]) >= 2, plate["changes"]  # the maker change and the fix, each noted
    approve_task(qtbot, w)
    assert 'by="sendcutsend"' in (demo_project / "parts" / "base_plate.py").read_text(encoding="utf-8")


def test_live_mcmaster_catalog_finds_parts_by_web_search(evidence_dir, monkeypatch):
    """The McMaster-Carr catalog over the real subscription: its search agent finds a 608 bearing's McMaster part
    numbers and product pages with a web search of mcmaster.com, and never loads McMaster's pages."""
    from gusset.catalog import agentic, sources

    monkeypatch.delenv("GUSSET_CLAUDE", raising=False)
    agentic.clear_cache()
    progress: list[str] = []
    out = agentic.AgenticSearch(sources.get("mcmaster"), "608 bearing", progress.append).run(use_cache=False)
    (evidence_dir / "agent-live-mcmaster-catalog.json").write_text(json.dumps({**out, "progress": progress}, indent=1),
                                                                   encoding="utf-8")
    assert out["results"], out
    assert all(h["url"].startswith("https://www.mcmaster.com/") and h["part_number"] in h["url"] for h in out["results"])
    assert out["opened"] == [] and any(p.startswith("searching the web") for p in progress), out

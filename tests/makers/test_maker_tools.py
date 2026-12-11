"""The maker tools of the project service on the demo project: compare_makers builds a part at every
maker in staging (parts/ never changes), set_maker is one undoable step that changes the part's DFM,
and the agent tools and prompt carry makers. Plus the guard that no code reaches a maker but the
stock client (makers/stock/http.py) and the live request (after the user's OK)."""

import json
import re
from pathlib import Path

import pytest

from gusset.service import ProjectService, ServiceError

REPO = Path(__file__).resolve().parents[2]


@pytest.fixture
def service(kernel, demo_project):
    s = ProjectService(demo_project, kernel)
    s.regen()
    return s


def test_makers_lists_makers_and_project_settings(service):
    out = service.makers()
    assert [m["id"] for m in out["makers"]] == [
        "oshcut", "rmfg", "sendcutsend", "jlccnc", "arthan", "jlc3dp", "fabworks", "traceframe", "digitalmetal", "homegrown",
    ]
    hg = next(m for m in out["makers"] if m["id"] == "homegrown")
    assert hg["shop"] == "project" and {m["id"] for m in hg["machines"]} == {"bridgeport", "tormach", "lathe", "voron"}
    assert out["project"]["default"]["machined"] == "jlccnc" and out["project"]["ship_to"] == "US"


def test_every_demo_part_names_its_maker(service):
    parts = {p["name"]: p["provenance"] for p in service.list_project()["parts"]}
    assert {n: p["maker"] for n, p in parts.items()} == {
        "base_plate": "jlccnc", "bracket": "oshcut", "clevis": "digitalmetal", "handle": "oshcut", "knob": "homegrown",
        "shaft": "homegrown"}


def test_compare_makers_builds_the_part_at_every_maker(service, demo_project, evidence_dir):
    before = (demo_project / "parts" / "bracket.py").read_text(encoding="utf-8")
    out = service.compare_makers("bracket")
    (evidence_dir / "compare-makers-bracket.json").write_text(json.dumps(out, indent=1, default=str), encoding="utf-8")
    rows = {r["maker"]: r for r in out["makers"]}
    assert out["process"] == "sheet_metal" and out["material"] == "5052-H32"
    assert rows["oshcut"]["current"] and rows["oshcut"]["dfm"]["errors"] == 0 and rows["oshcut"]["verdict"] == "ok"
    assert rows["jlccnc"]["verdict"] == "no" and rows["jlccnc"]["dfm"]["errors"] >= 1  # no 1.6 mm gauge
    assert any("sheet.gauge" in f for f in rows["jlccnc"]["dfm"]["findings"])
    assert rows["jlc3dp"]["verdict"] == "no" and "dfm" not in rows["jlc3dp"]
    assert "dfm" in rows["rmfg"] and "dfm" in rows["homegrown"]
    assert out["makers"][0]["maker"] == "oshcut"  # the maker that makes it cleanly ranks first
    assert (demo_project / "parts" / "bracket.py").read_text(encoding="utf-8") == before
    assert not (demo_project / ".gusset" / "staging" / "makers").exists() or not any(
        (demo_project / ".gusset" / "staging" / "makers").iterdir())


def test_compare_makers_before_geometry(service):
    out = service.compare_makers(process="machined", material="303 stainless")
    rows = {r["maker"]: r for r in out["makers"]}
    assert rows["jlccnc"]["verdict"] == "no" and rows["homegrown"]["verdict"] == "ok"
    with pytest.raises(ServiceError):
        service.compare_makers()


def test_set_maker_is_one_undoable_step(service, demo_project):
    path = demo_project / "parts" / "bracket.py"
    before = path.read_bytes()
    out = service.set_maker("bracket", "jlccnc")
    assert out["changed"] and out["previous"] == "oshcut" and out["maker"] == "jlccnc"
    assert out["dfm_before"]["errors"] == 0 and out["dfm_after"]["errors"] >= 1
    assert 'by="jlccnc"' in path.read_text(encoding="utf-8")
    assert service.results["bracket"]["provenance"]["maker"] == "jlccnc"
    assert service.history_summary()["steps"][0]["title"] == "maker of bracket: oshcut -> jlccnc"
    service.undo()
    assert path.read_bytes() == before
    assert service.results["bracket"]["provenance"]["maker"] == "oshcut"
    with pytest.raises(ServiceError, match="does not make sheet metal"):
        service.set_maker("bracket", "jlc3dp")
    with pytest.raises(ServiceError, match="no maker"):
        service.set_maker("bracket", "acme")


def test_materials_by_maker(service):
    out = service.materials("5052", "sheet_metal", maker="rmfg")
    assert [m["name"] for m in out["materials"]] == ["5052-H32"]
    assert {r["maker"] for r in out["materials"][0]["sheet"]} == {"rmfg"}
    out = service.materials("", "machined", maker="jlccnc")
    assert "303 stainless" not in [m["name"] for m in out["materials"]]
    assert "6061-T6" in [m["name"] for m in out["materials"]]


def test_new_part_needs_a_maker(service):
    with pytest.raises(ServiceError, match="names no maker"):
        service.new_part("plate2", "from build123d import *\nfrom gusset import made, SheetMetal\n"
                                   "PART = made(process=SheetMetal(material='5052-H32', thickness=1.6))\n"
                                   "sm = PART.builder()\nsm.base_flange(Rectangle(20, 20))\nresult = sm.part()\n")


def test_agent_tools_and_prompt_carry_makers():
    from gusset.agent.prompt import EXAMPLES, SYSTEM_PROMPT, compose_add_maker
    from gusset.app.controller import AGENT_TOOLS

    assert {"makers", "compare_makers", "set_maker", "add_maker", "maker_page"} <= set(AGENT_TOOLS)
    from gusset.agent.cli import PLUGIN_DIR

    skill = (PLUGIN_DIR / "skills" / "gusset-task" / "SKILL.md").read_text(encoding="utf-8")
    assert "maker_page" in skill and "never ask what it makes" in skill  # the skill, not the long system prompt
    msg = compose_add_maker("Xometry")
    assert msg.startswith("Add manufacturer: Xometry\n") and "Do not ask me what it makes" in msg
    assert "compare_makers" in SYSTEM_PROMPT and "made(by=" in SYSTEM_PROMPT and "maker.capability" in SYSTEM_PROMPT
    assert all('made(by="' in src for src in EXAMPLES.values())


def test_only_the_stock_client_and_the_live_request_reach_a_maker():
    """Two places reach a maker: the stock downloaders, all through one HTTP client (makers/stock/http.py: a
    plain User-Agent, conditional requests, GUSSET_NO_NETWORK, the tests' origin), and makers/live.py's
    request() (OSH Cut's and RMFG's APIs, after the user allowed it for the project; refused but for the
    loopback under GUSSET_NO_NETWORK)."""
    hosts = re.compile(r"oshcut\.com|rmfg\.com|sendcutsend\.com|jlccnc\.com|jlc3dp\.com|jlcpcb\.com|"
                       r"fabworks\.com|traceframe\.ai")
    fetch = re.compile(r"urlopen|requests\.|httpx|QNetworkAccessManager|urllib\.request")
    offenders = []
    for path in (REPO / "src" / "gusset").rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        if fetch.search(text) and (hosts.search(text) or "makers" in path.parts):
            offenders.append(path.relative_to(REPO).as_posix())
    assert sorted(offenders) == ["src/gusset/makers/live.py", "src/gusset/makers/stock/http.py"], offenders

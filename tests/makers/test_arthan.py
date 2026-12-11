"""Arthan (3-axis CNC milling of 6061-T6): its limits and machinist-review warnings in the built-in DFM, its live
check and quote through its REST API against the local mock (tests/fixtures/mock_makers.py; never arthan.com) on
the sign-in the user made with Arthan's arthan-quote skill, and the user's choice of REST or MCP for it."""

from __future__ import annotations

import json

import pytest

from gusset.makers import live, mcp, registry
from gusset.service import ProjectService, ServiceError


@pytest.fixture
def service(kernel, demo_project):
    s = ProjectService(demo_project, kernel)
    s.regen()
    return s


def test_arthan_is_a_live_cnc_maker_with_rest_and_mcp():
    m = registry.get("arthan")
    assert m is not None and m.offers("machined") and m.quote == "live"
    assert m.limits("machined")["materials"] == ["6061-T6"] and m.limits("machined")["axes"] == 3
    assert mcp.connections(m) == ["rest", "mcp"] and mcp.connection(m) == "rest"
    assert mcp.connections(registry.get("oshcut")) == ["rest"]  # its MCP takes files only inline
    assert mcp.connections(registry.get("jlccnc")) == []


def test_the_users_choice_of_connection_is_saved_for_every_project():
    m = registry.get("arthan")
    assert mcp.set_connection(m, "mcp") == "mcp" and mcp.connection(m) == "mcp"
    assert mcp.connection(registry.get("rmfg")) == "rest"
    with pytest.raises(Exception, match="not 'mcp'"):
        mcp.set_connection(registry.get("oshcut"), "mcp")


def test_mcp_servers_are_found_by_url_in_each_cli(maker_mcp_home):
    arthan, rmfg = registry.get("arthan"), registry.get("rmfg")
    st = mcp.status(arthan, cli="")
    assert st["configured"] and st["clis"] == ["Claude Code", "Codex"]
    assert mcp.status(arthan, cli="claude")["name"] == "my-arthan"  # the user's own name for it
    assert mcp.status(arthan, cli="codex")["name"] == "arthan"
    assert not mcp.status(rmfg, cli="codex")["configured"] and not mcp.status(arthan, cli="antigravity")["configured"]
    assert "https://www.rmfg.com/ai-agents" in mcp.not_set_up(rmfg, "codex")
    # only the makers the user reaches by MCP go to a task agent
    assert mcp.agent_servers("claude") == []
    mcp.set_connection(arthan, "mcp")
    assert mcp.agent_servers("claude") == [{"maker": "arthan", "name": "my-arthan", "url": "https://arthan.com/api/v1/mcp",
                                            "deny": []}]
    assert mcp.agent_servers("antigravity") == []


def test_arthan_quote_over_rest_on_the_skills_sign_in(service, arthan_api, demo_project, evidence_dir):
    from tests.fixtures.mock_makers import ARTHAN_ADVISORY

    service.set_live_consent("arthan", True)
    arthan_api.advisories = [ARTHAN_ADVISORY]
    out = service.maker_quote("base_plate", maker="arthan", quantity=2)
    (evidence_dir / "live-arthan-base_plate.json").write_text(json.dumps(out, indent=1), encoding="utf-8")
    assert out["verdict"] == "FEASIBLE" and out["price"]["options"][0]["total"] == 169.0
    assert out["price"]["unit"] == 84.5 and out["price"]["options"][0]["lead_time"] == "48 hours"
    assert [f["severity"] for f in out["findings"]] == ["info"] and "Sharp inside edge" in out["findings"][0]["message"]
    assert "payUrl" not in json.dumps(out) and "/pay/" not in json.dumps(out)  # the checkout link is the user's
    assert arthan_api.count("PUT", "/storage/") == 1 and arthan_api.count("POST", "/api/v1/quotes") == 1
    # cached until the part changes; another quantity quotes the same upload again, never uploads it again
    assert service.maker_quote("base_plate", maker="arthan", quantity=2)["cached"]
    service.maker_quote("base_plate", maker="arthan", quantity=3)
    assert arthan_api.count("POST", "/api/v1/uploads/presign") == 1 and arthan_api.count("POST", "/api/v1/quotes") == 2


def test_a_machinist_review_is_never_uploaded_again(service, arthan_api):
    from tests.fixtures.mock_makers import ARTHAN_CAUSE

    service.set_live_consent("arthan", True)
    arthan_api.review = True
    arthan_api.causes = [ARTHAN_CAUSE]
    out = service.maker_quote("base_plate", maker="arthan")
    assert out["status"] == "in_review" and out["price"] is None and "1 business day" in out["note"]
    arthan_api.review_quote()
    out = service.maker_quote("base_plate", maker="arthan", refresh=True)
    assert out["price"]["options"][0]["total"] == 84.5
    assert arthan_api.count("POST", "/api/v1/uploads/presign") == 1


def test_a_review_arthan_asks_for_is_the_users_to_request(service, arthan_api):
    from tests.fixtures.mock_makers import ARTHAN_CAUSE

    service.set_live_consent("arthan", True)
    arthan_api.causes, arthan_api.unpriced = [ARTHAN_CAUSE], True
    out = service.maker_quote("base_plate", maker="arthan")
    assert out["verdict"] == "NEEDS_REVIEW" and out["price"] is None and "Email us" in out["note"]
    assert out["review_url"].startswith("https://arthan.com/review/")  # the tab's link (the agent's copy drops it)
    assert [f["severity"] for f in out["findings"]] == ["warning"] and out["findings"][0]["measured"] == 4.2


def test_arthan_needs_the_skills_sign_in(service, arthan_api, monkeypatch, tmp_path):
    import os

    service.set_live_consent("arthan", True)
    signed_in = os.environ["GUSSET_ARTHAN_CONFIG"]
    monkeypatch.setenv("GUSSET_ARTHAN_CONFIG", str(tmp_path / "nobody"))
    with pytest.raises(ServiceError, match="arthan-quote skill.*--sign-in"):
        service.maker_quote("base_plate", maker="arthan")
    assert arthan_api.calls == []
    arthan_api.token = "another"  # Arthan rejects the saved sign-in
    monkeypatch.setenv("GUSSET_ARTHAN_CONFIG", signed_in)
    with pytest.raises(ServiceError, match="rejected the skill's sign-in"):
        service.maker_quote("base_plate", maker="arthan")


def test_by_mcp_gusset_uploads_and_keeps_what_the_agent_reports(service, arthan_api, maker_mcp_home, monkeypatch):
    m = registry.get("arthan")
    mcp.set_connection(m, "mcp")
    with pytest.raises(ServiceError, match="maker_step"):
        service.maker_quote("base_plate", maker="arthan")
    monkeypatch.setenv("GUSSET_AGENT_CLI", "antigravity")
    with pytest.raises(ServiceError, match="https://arthan.com/docs/api"):  # not set up there: its setup page
        service.maker_step("base_plate", maker="arthan")
    monkeypatch.setenv("GUSSET_AGENT_CLI", "claude")
    step = service.maker_step("base_plate", maker="arthan")
    assert step["filename"] == "base_plate.step" and step["size_bytes"] > 100 and len(step["sha256"]) == 64
    assert step["server"] == "my-arthan" and step["material_code"] == "AL_6061_T6" and "finalize_upload" in step["how"]
    # the agent reserved an upload with Arthan's own tool; Gusset sends the bytes to its link, without a token
    import urllib.request

    req = urllib.request.Request(f"{arthan_api.url}/api/v1/uploads/presign", method="POST",
                                 data=json.dumps({"filename": "base_plate.step", "size": step["size_bytes"]}).encode(),
                                 headers={"Authorization": f"Bearer {arthan_api.token}", "Idempotency-Key": "k",
                                          "Content-Type": "application/json"})
    up = json.loads(urllib.request.urlopen(req).read())
    got = service.maker_upload("base_plate", "arthan", up["url"], {**up["headers"], "Authorization": "Bearer x"})
    assert got["uploaded"] and arthan_api.uploads[up["uploadId"]]["stored"]
    with pytest.raises(ServiceError, match="https"):
        service.maker_upload("base_plate", "arthan", "http://example.com/x")
    kept = service.record_quote("base_plate", "arthan", quantity=1, status="READY", verdict="FEASIBLE", total=84.5,
                                lead_time="48 hours", findings=[{"severity": "info", "code": "SHARP_INSIDE_EDGE",
                                                                 "message": "Inside vertical edges get a 1.5 mm radius."}])
    assert kept["via"] == "mcp" and kept["price"]["options"][0]["total"] == 84.5
    assert live.read_cached(service.root, "arthan", "base_plate")["dfm"] == {"errors": 0, "warnings": 0, "infos": 1}


def test_arthan_review_limits_warn_in_the_built_in_dfm(service, demo_project):
    # base_plate's Ø5.5 holes are 8 mm deep through (1.5 x D): fine; a 6 mm deep Ø26 bore: fine; set_maker keeps
    # it clean at Arthan, then a deeper bore warns that a machinist reviews it
    src = demo_project / "parts" / "base_plate.py"
    text = src.read_text(encoding="utf-8").replace('by="jlccnc"', 'by="arthan"')
    src.write_text(text, encoding="utf-8")
    service.regen()
    rules = {f["rule"] for f in service.dfm("base_plate")["findings"] if f["severity"] != "info"}
    assert "machined.depth_ratio" not in rules
    src.write_text(text.replace("top.drill(14, through=True)", "top.drill(1.8, depth=7.5)"), encoding="utf-8")
    service.regen()
    found = [f for f in service.dfm("base_plate")["findings"] if f["severity"] == "warning"]
    assert any("machinist reviews it" in f["message"] and "Arthan" in f["message"] for f in found)

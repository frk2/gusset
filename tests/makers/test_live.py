"""Live checks, quotes and carts at OSH Cut and RMFG against local mocks (tests/fixtures/mock_makers.py;
never the makers): nothing leaves the machine before the user allows it for the project, results are
cached by the part's hash and marked stale when the part changes, carts are prepared only by the
user's call (not an agent tool), nothing checks out or pays, and the upload makers get their files
exported with their upload page."""

from __future__ import annotations

import json

import pytest

from gusset.makers import live
from gusset.service import ProjectService, ServiceError
from tests.fixtures.mock_makers import HOLE_NEAR_BEND, NARROW, NO_RELIEF, SMALL_HOLE


@pytest.fixture
def service(kernel, demo_project):
    s = ProjectService(demo_project, kernel)
    s.regen()
    return s


def _allow(service, *makers):
    for m in makers:
        service.set_live_consent(m, True)


def test_nothing_is_sent_before_the_user_allows_it(service, oshcut_api, rmfg_api, demo_project):
    with pytest.raises(live.ConsentNeeded) as exc:
        service.maker_quote("bracket")
    assert exc.value.maker_id == "oshcut" and "Ask the user" in str(exc.value)
    with pytest.raises(live.ConsentNeeded):
        service.maker_quote("bracket", maker="rmfg")
    with pytest.raises(live.ConsentNeeded):
        service.prepare_cart("oshcut")
    assert oshcut_api.calls == [] and rmfg_api.calls == []
    assert service.live_consent() == {"oshcut": None, "rmfg": None}
    # the user said no: the agent is told so, nothing is sent and nothing asks again by itself
    service.set_live_consent("oshcut", False)
    with pytest.raises(ServiceError, match="turned off live checks at OSH Cut"):
        service.maker_quote("bracket")
    assert oshcut_api.calls == []
    # consent is the user's: git-ignored .gusset/, never gusset.toml
    assert json.loads((demo_project / ".gusset" / "makers" / "consent.json").read_text())["oshcut"]["allowed"] is False
    assert "live" not in (demo_project / "gusset.toml").read_text(encoding="utf-8")
    with pytest.raises(ServiceError, match="no live check"):
        service.set_live_consent("jlccnc", True)


def test_oshcut_check_and_quote_cached_until_the_part_changes(service, oshcut_api, demo_project, evidence_dir):
    _allow(service, "oshcut")
    oshcut_api.findings = [NARROW]
    out = service.maker_quote("bracket", quantity=4)
    (evidence_dir / "live-oshcut-bracket.json").write_text(json.dumps(out, indent=1), encoding="utf-8")
    chk = oshcut_api.tools("check_manufacturability")
    # the 1.6 mm 5052 part goes to OSH Cut's 0.063" 5052 sheet: its material_sheet_id from stock_oshcut.toml
    assert len(chk) == 1 and chk[0]["arguments"]["materialId"] == 14 and chk[0]["arguments"]["units"] == "mm"
    assert chk[0]["arguments"]["file"]["filename"] == "bracket.step"
    add = oshcut_api.tools("add_parts_to_cart")[0]["arguments"]
    assert json.loads(add["parts"]) == [{"file": "bracket.step", "qty": 4, "name": "bracket", "material_sheet_id": 14,
                                         "part_type": "sheetMetal"}]
    assert out["dfm"] == {"errors": 0, "warnings": 1, "infos": 0} and out["findings"][0]["code"] == "smallPositiveFeatures"
    std = next(o for o in out["price"]["options"] if o["name"] == "Standard")
    assert std["total"] == round(3.45 * 4 + 6.9, 2) and std["ship_date"] == "2026-12-02" and out["price"]["quantity"] == 4
    assert out["stock"] == '0.063"' and not out["cached"] and not out["stale"]
    n = len(oshcut_api.calls)
    # cached: the same part and quantity never goes out again
    again = service.maker_quote("bracket", quantity=4)
    assert again["cached"] and len(oshcut_api.calls) == n and again["price"] == out["price"]
    # another quantity is a new quote
    service.maker_quote("bracket", quantity=1)
    assert len(oshcut_api.calls) > n
    # the part changes: the old result is kept but stale, in live_results and compare_makers
    path = demo_project / "parts" / "bracket.py"
    service.edit_part("bracket", code=path.read_text(encoding="utf-8") + "\n# moved a hole\n")
    got = {r["maker"]: r for r in service.live_results("bracket")["results"]}
    assert got["oshcut"]["stale"] and got["oshcut"]["price"]
    row = next(r for r in service.compare_makers("bracket")["makers"] if r["maker"] == "oshcut")
    assert row["live"]["stale"] and row["live"]["price"]["name"] == "Standard"
    fresh = service.maker_quote("bracket", quantity=1)
    assert not fresh["cached"] and not fresh["stale"]


def test_oshcut_quote_cart_is_reused_and_holds_one_part(service, oshcut_api):
    _allow(service, "oshcut")
    service.maker_quote("bracket")
    service.maker_quote("handle")  # a tube: no sheet check; its findings and price come from the cart
    adds = oshcut_api.tools("add_parts_to_cart")
    assert len(oshcut_api.tools("check_manufacturability")) == 1
    tube = json.loads(adds[1]["arguments"]["parts"])[0]
    assert tube["part_type"] == "tube" and isinstance(tube["material_tube_id"], int)
    guid = adds[1]["arguments"]["order_guid"]
    assert guid == json.loads(service.root.joinpath(".gusset/makers/oshcut/state.json").read_text())["quote_cart"]
    assert [p["name"] for p in oshcut_api.carts[guid]] == ["handle"]  # the bracket was taken out first


def test_oshcut_errors_mean_no_price(service, oshcut_api):
    _allow(service, "oshcut")
    oshcut_api.findings = [SMALL_HOLE, NARROW]
    out = service.maker_quote("bracket")
    assert out["price"] is None and out["dfm"]["errors"] == 1 and "fix the errors" in out["note"]
    assert oshcut_api.tools("add_parts_to_cart") == [] and oshcut_api.tools("quote_cart") == []


def test_rmfg_quote_reports_every_finding_and_keeps_its_key_in_the_keyring(service, rmfg_api, vendor_sandbox,
                                                                           demo_project, evidence_dir):
    _allow(service, "rmfg")
    rmfg_api.issues = [NO_RELIEF]
    out = service.maker_quote("bracket", maker="rmfg", quantity=3)
    (evidence_dir / "live-rmfg-bracket.json").write_text(json.dumps(out, indent=1), encoding="utf-8")
    assert out["status"] == "ready" and out["dfm"]["warnings"] == 1 and out["findings"][0]["code"] == "no_bend_relief"
    assert out["price"]["unit"] == 18.5 and out["price"]["options"][0] == {
        "name": "Standard", "ship_date": "2026-12-07", "days": 5, "total": 55.5}
    assert out["price"]["options"][1]["total"] == 80.5  # expedited: + its surcharge
    assert "built_at" in out and out["built_at"] == "oshcut"  # geometry as built for OSH Cut, checked at RMFG
    quote = json.loads(next(c["body"] for c in rmfg_api.calls if c["path"] == "/v1/quotes"))
    mid = quote["items"][0]["configuration"]["defaults"]["material_id"]
    assert mid == "ilv1crhk8plt"  # RMFG's catalog id for 0.063" 5052, from stock_rmfg.toml
    assert rmfg_api.count("GET", "/v1/designs/") >= 1 and rmfg_api.count("GET", "/v1/quotes/") >= 1  # polled
    state = (demo_project / ".gusset" / "makers" / "rmfg" / "state.json").read_text(encoding="utf-8")
    key = vendor_sandbox.get_password("gusset/maker/rmfg", json.loads(state)["project_id"])
    assert key in rmfg_api.keys and key not in state
    # a blocking finding: reported as an error and no price; nothing is accepted for the user
    rmfg_api.issues = [HOLE_NEAR_BEND]
    out = service.maker_quote("bracket", maker="rmfg", quantity=2)
    assert out["status"] == "blocked" and out["price"] is None and out["dfm"]["errors"] == 1
    assert out["findings"][0]["hole"] == 3
    assert rmfg_api.count("POST", "/v1/analyze") == 1  # the same part is not uploaded twice


def test_rmfg_expired_project_starts_a_new_one(service, rmfg_api):
    _allow(service, "rmfg")
    service.maker_quote("bracket", maker="rmfg")
    rmfg_api.expire_projects()
    out = service.maker_quote("bracket", maker="rmfg", refresh=True)
    assert out["status"] == "ready" and rmfg_api.count("POST", "/v1/agent-projects") == 2
    assert rmfg_api.count("POST", "/v1/analyze") == 2  # the new project needs the file again


def test_prepare_cart_is_the_users_and_never_checks_out(service, oshcut_api, rmfg_api):
    _allow(service, "oshcut", "rmfg")
    assert service.cart_parts("oshcut")["parts"] == [{"part": "bracket", "qty": 1}, {"part": "handle", "qty": 1}]
    out = service.prepare_cart("oshcut", {"bracket": 2, "handle": 1})
    assert out["cart_url"].startswith("https://app.oshcut.com/cart/O-") and "never checks out" in out["note"]
    guid = out["cart"]
    assert sorted((p["name"], p["qty"]) for p in oshcut_api.carts[guid]) == [("bracket", 2), ("handle", 1)]
    # something the user added on OSH Cut's site stays; Gusset's own parts are replaced
    oshcut_api.carts[guid].append({"guid": "I-user", "part_id": "P-user", "name": "user's part", "qty": 1, "price_cents": 100})
    again = service.prepare_cart("oshcut", {"bracket": 5})
    assert again["cart"] == guid
    assert sorted(p["name"] for p in oshcut_api.carts[guid]) == ["bracket", "user's part"]
    # the quote cart is a different cart
    service.maker_quote("bracket")
    assert oshcut_api.tools("add_parts_to_cart")[-1]["arguments"].get("order_guid") != guid
    # RMFG: a cart link, the minimum order said, never /pay
    out = service.prepare_cart("rmfg", ["bracket"])
    assert out["cart_url"].startswith("https://www.rmfg.com/cart?cart=") and "$32.00" in out["minimum_order"]
    assert rmfg_api.count("POST", "/v1/carts") == 1
    assert not [c for c in rmfg_api.calls if c["path"].endswith("/pay")]
    with pytest.raises(ServiceError, match="no cart"):
        service.prepare_cart("sendcutsend", ["bracket"])


def test_get_quote_exports_the_files_an_upload_maker_takes(service, demo_project):
    out = service.quote_files("base_plate")  # JLCCNC machines it
    assert out["maker"] == "jlccnc" and out["url"] == "https://jlccnc.com/cnc-machining-quote"
    assert [f["name"] for f in out["files"]] == ["base_plate.step"] and out["account"]
    assert (demo_project / "exports" / "jlccnc" / "base_plate.step").is_file()
    out = service.quote_files("bracket", maker="sendcutsend")
    assert sorted(f["name"].rsplit(".", 1)[-1] for f in out["files"]) == ["dxf", "step"]
    out = service.quote_files("knob", maker="jlc3dp")
    assert [f["name"] for f in out["files"]][0].endswith(".stl")
    with pytest.raises(ServiceError, match="quotes live"):
        service.quote_files("bracket", maker="oshcut")
    with pytest.raises(ServiceError, match="does not make"):
        service.quote_files("knob", maker="sendcutsend")


def test_live_makers_have_no_quote_elsewhere(service):
    with pytest.raises(ServiceError, match="no live check or quote.*jlccnc.com"):
        service.maker_quote("base_plate")
    with pytest.raises(ServiceError, match="does not make printed"):
        service.maker_quote("knob", maker="oshcut")


def test_no_network_refuses_every_host_but_the_loopback():
    with pytest.raises(live.LiveError, match="network access is off"):
        live.request("https://app.oshcut.com/api/mcp", method="POST", data=b"{}")
    with pytest.raises(live.LiveError, match="network access is off"):
        live.request("https://api.rmfg.com/v1/agent-projects", method="POST", data=b"{}")


def test_carts_are_never_an_agent_tool():
    from gusset.agent.mcp_server import build_server
    from gusset.app.controller import AGENT_TOOLS

    assert "maker_quote" in AGENT_TOOLS
    assert not {"prepare_cart", "set_live_consent", "quote_files", "cart_parts"} & set(AGENT_TOOLS)
    names = {t.name for t in build_server(backend=object())._tool_manager.list_tools()}
    assert "maker_quote" in names and not {"prepare_cart", "set_live_consent", "quote_files"} & names


def test_a_stock_list_without_oshcut_ids_asks_for_a_refresh(service, oshcut_api, monkeypatch):
    """An installed copy may have downloaded OSH Cut's stock before Gusset kept its ids: say to refresh it,
    not that OSH Cut does not stock the part, and send nothing."""
    _allow(service, "oshcut")
    real = service._stock_row
    monkeypatch.setattr(service, "_stock_row", lambda prov, maker: {k: v for k, v in (real(prov, maker) or {}).items()
                                                                     if k != "id"})
    with pytest.raises(ServiceError, match="no OSH Cut ids yet: refresh it"):
        service.maker_quote("bracket")
    assert oshcut_api.calls == []


def test_the_installed_stock_download_keeps_oshcut_ids(monkeypatch):
    """processes/oshcut.py (what an installed copy runs on first use) writes each row's OSH Cut id."""
    from gusset.processes import oshcut

    def fake_paged(array, fields, step=60):
        if array == "materialTypes":
            return [{"material_id": 3, "name": "Aluminum 5052 H32", "alloy": "5052 H32", "type": "Aluminum",
                     "supertype": "Aluminum", "code": "AL-5052", "finish": "Mill"}]
        if array == "materialSheets":
            return [{"id": 14, "material_id": 3, "t": 0.063, "name": '0.063"', "enabled": 1, "customer": None,
                     "bending": 1, "tapping": 1, "countersinking": 1, "min_hole": 0.01, "min_hole_rec": 0.02,
                     "max_x": 119, "max_y": 59, "k": 0.4, "r": 0.06, "fl90": 0.26, "flgt": 0.41,
                     "ptol": 0.004, "mtol": 0.004}]
        return [{"id": 77, "material_id": 3, "shape": "Round Tube", "x": 1.0, "y": 1.0, "wall": 0.065, "cr": None,
                 "max_len": 235, "seam": 0, "enabled": 1, "customer": None, "nps": None, "sched": None}]

    monkeypatch.setattr(oshcut, "paged", fake_paged)
    monkeypatch.setattr(oshcut, "call", lambda jmespath: [])
    text, _counts = oshcut.generate()
    assert "id = 14 }" in text and "id = 77 }" in text and "material_sheet_id" in text

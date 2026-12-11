"""McMaster-Carr through mcmaster-cli (vendors/mcmaster.py) and its Qt WebEngine session (vendors/mcmaster_session.py):
search, families, lookup, price and STEP from the stand-in client (tests/fixtures/mcmaster_standin.py), the agent's
and the service's tools, the session child's command and output, and the network refused without the stand-in.
Nothing here reaches McMaster."""

from __future__ import annotations

import json
import os
import subprocess
import time
import tomllib
from pathlib import Path

import pytest

from gusset import vendors
from gusset.kernel.client import KernelClient
from gusset.service import ProjectService, ServiceError
from gusset.vendors import mcmaster_session
from gusset.vendors.base import VendorError
from tests.fixtures import mcmaster_standin as standin


@pytest.fixture
def service(plate_project, my_library):
    kernel = KernelClient()
    s = ProjectService(plate_project, kernel)
    s.regen()
    yield s
    kernel.close()


def test_mcmaster_needs_no_settings_and_keeps_its_cad_in_the_project():
    v = vendors.get("mcmaster")
    assert v.capabilities == {"search", "lookup", "cad", "price"} and not v.needs_settings
    assert v.settings_schema() == [] and v.available() == v.capabilities
    assert not v.policy.cad_redistributable and not v.policy.may_add_to_library and not v.policy.product_images


def test_without_the_standin_the_network_is_refused(monkeypatch):
    """Tests run with GUSSET_NO_NETWORK: McMaster's client refuses before any session or request."""
    started = []
    monkeypatch.setattr(mcmaster_session.subprocess, "run", lambda *a, **k: started.append(a))
    with pytest.raises(VendorError, match="network access is off"):
        vendors.get("mcmaster").search_page("bushing")
    assert started == []


def test_search_rows_families_and_a_picked_family(mcmaster_standin):
    v = vendors.get("mcmaster")
    page = v.search_page("flanged bushing", 8)
    assert page["total"] == 2 and page["family"] == "Flanged Sleeve Bearings" and page["families"] == []
    first = page["products"][0]
    assert first.part_number == "12345A678" and first.price_text == "$4.10 per pack of 2"
    assert first.specs == {"For Shaft Dia.": "8 mm", "OD": "12 mm", "Lg.": "10 mm", "Material": "Bronze"}  # no group_1
    assert first.product_url == "https://www.mcmaster.com/12345A678/" and first.family == "Flanged Sleeve Bearings"
    broad = v.search_page("bushing", 8)
    assert broad["products"] == [] and [f["title"] for f in broad["families"]][:2] == [
        "Sleeve Bearings", "Flanged Sleeve Bearings"] and broad["families"][0]["count"] == 320
    picked = v.search_page("bushing", 8, family="Flanged Sleeve Bearings")
    assert [p.part_number for p in picked["products"]] == ["12345A678", "12345A679"]
    assert v.search_page("nothing like it", 8) == {"products": [], "total": 0, "families": []}
    narrowed = v.search_page("flanged bushing", 8, filters={"Lg.": "12"})  # McMaster's spec columns
    assert [p.part_number for p in narrowed["products"]] == ["12345A679"]
    asked = [(c["call"], c.get("query"), c.get("family")) for c in standin.calls(mcmaster_standin)]
    assert asked[:3] == [("search", "flanged bushing", None), ("search", "bushing", None),
                         ("search", "bushing", "Flanged Sleeve Bearings")]


def test_lookup_price_and_step(mcmaster_standin, tmp_path):
    v = vendors.get("mcmaster")
    item = v.lookup("12345a678")
    assert item.part_number == "12345A678" and item.description.startswith("Flanged Bushing, Bronze")
    assert item.cad == ["step"] and item.price_text == "$4.10 per pack of 2" and item.specs["OD"] == "12 mm"
    assert v.price("12345A678")[1] == {"quantity": "10 or more", "price": 3.69, "price_text": "$3.69"}
    path = v.fetch_cad("12345A678", tmp_path / "cad")
    assert path == tmp_path / "cad" / "12345A678.step" and path.read_bytes().startswith(b"ISO-10303-21")
    refused = v.lookup("12345A679")  # its price request refused by the bot check: the part, without a price
    assert refused.description.endswith("12 mm Long") and refused.price is None and refused.cad == ["step"]
    assert [(c["call"], c["price"]) for c in standin.calls(mcmaster_standin) if c.get("part_number") == "12345A679"] \
        == [("item", True), ("item", False)]
    with pytest.raises(VendorError, match="no such part number"):
        v.lookup("11111A111")
    with pytest.raises(VendorError, match="has no STEP"):
        v.fetch_cad("99999Z999", tmp_path / "cad")


def test_service_tools_search_lookup_and_fetch_into_the_project(service, plate_project, mcmaster_standin,
                                                               evidence_dir):
    found = service.catalog_search("flanged bushing", catalog="mcmaster")
    hit = found["results"][0]
    assert (hit["part_number"], hit["price"], hit["title"]) == ("12345A678", "$4.10 per pack of 2",
                                                               "Flanged Sleeve Bearings")
    assert hit["drop"] == {"vendor_cad": "mcmaster", "part_number": "12345A678"} and found["total"] == 2
    assert "filters=" in found["note"]  # the rows are in McMaster's order: the agent is told how to narrow them
    narrowed = service.catalog_search("flanged bushing", catalog="mcmaster", filters={"Lg.": "12"})
    assert [h["part_number"] for h in narrowed["results"]] == ["12345A679"] and narrowed["filters"] == {"Lg.": "12"}
    broad = service.catalog_search("bushing", catalog="mcmaster")
    assert broad["results"] == [] and "family=" in broad["note"] and len(broad["families"]) == 3
    picked = service.catalog_search("bushing", catalog="mcmaster", family="Flanged Sleeve Bearings")
    assert [h["part_number"] for h in picked["results"]] == ["12345A678", "12345A679"]
    # the built-in catalog lacks it: the note sends the agent to McMaster's own search, never its website
    miss = service.catalog_search("6215-2RS bearing 75 mm bore")
    assert not miss["exact"] and 'catalog="mcmaster"' in miss["note"] and "vendor_browse" not in json.dumps(miss)
    info = service.vendor_lookup("mcmaster", "12345A678")
    assert info["price"][0]["price_text"] == "$4.10" and "vendor_fetch_cad" in info["next"]
    out = service.vendor_fetch_cad("mcmaster", "12345A678")
    prov = out["provenance"]
    assert (prov["vendor"], prov["part_number"], prov["cad_origin"]) == ("mcmaster", "12345A678", "vendor_api")
    assert prov["url"] == "https://www.mcmaster.com/12345A678/"
    comp = out["component"]
    assert (plate_project / "components" / comp / "model.step").is_file()
    gi = (plate_project / ".gitignore").read_text(encoding="utf-8")
    assert f"/components/{comp}/model.step" in gi  # McMaster's CAD stays out of the shared repository
    toml = tomllib.loads((plate_project / "components" / comp / "component.toml").read_text(encoding="utf-8"))
    assert toml["source"]["description"].startswith("Flanged Bushing, Bronze")  # from the lookup, kept in the project
    assert not list(plate_project.glob(".gusset/staging/vendor/mcmaster/*.step"))  # the download is not kept
    with pytest.raises(ServiceError, match="McMaster's terms"):
        service.my_library("add", comp)
    (evidence_dir / "mcmaster-cli-service.json").write_text(json.dumps(
        {"search": found, "broad": broad, "lookup": info, "import": prov,
         "standin_calls": standin.calls(mcmaster_standin)}, indent=1, default=str), encoding="utf-8")


def test_session_child_command_output_and_bootstrap(tmp_path, monkeypatch):
    """The session comes from ``-m gusset.vendors.mcmaster_session <out>`` (Qt WebEngine, never Playwright); the
    parent keeps it in mcmaster-cli's format with owner-only permissions, and mcmaster-cli's bootstrap runs it."""
    seen = {}

    def fake_run(cmd, env, capture_output, text, timeout, creationflags):
        seen["cmd"], seen["env"], seen["flags"] = cmd, env, creationflags
        Path(cmd[-1]).write_text(json.dumps({"version": 1, "created": time.time(), "user_agent": "UA QtWebEngine",
                                             "api_version": "mv123456789", "cookies": [
                                                 {"name": "bid", "value": "1", "domain": "www.mcmaster.com",
                                                  "path": "/"}]}), encoding="utf-8")
        return subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setattr(mcmaster_session.subprocess, "run", fake_run)
    out = tmp_path / "cache" / "session.json"
    data = mcmaster_session.mint(out)
    assert seen["cmd"][-3:-1] == ["-m", "gusset.vendors.mcmaster_session"]
    assert seen["flags"] == getattr(subprocess, "CREATE_NO_WINDOW", 0)  # no console window flashes on Windows
    cfg = json.loads(seen["env"][mcmaster_session.ENV_SETTINGS])
    assert cfg["home"] == "https://www.mcmaster.com/" and set(cfg["cookies"]) >= {"bid", "volver"}
    assert data["api_version"] == "mv123456789" and json.loads(out.read_text())["cookies"][0]["name"] == "bid"
    if os.name != "nt":  # Windows has no file modes: the cache folder in the user's profile is the user's alone (ACL)
        assert out.stat().st_mode & 0o077 == 0
    # mcmaster-cli's Session with Gusset's bootstrap: a missing session file runs the child, nothing else
    session = mcmaster_session.gusset_session_class()(session_file=tmp_path / "other" / "session.json",
                                                      min_interval=0)
    assert session.api_version == "mv123456789" and session.data.user_agent == "UA QtWebEngine"
    session.close()

    def failing_run(cmd, env, capture_output, text, timeout, creationflags):
        return subprocess.CompletedProcess(cmd, 1, "", "McMaster-Carr gave no session (missing: bid)\n")

    monkeypatch.setattr(mcmaster_session.subprocess, "run", failing_run)
    with pytest.raises(VendorError, match="Could not open a McMaster-Carr session: McMaster-Carr gave no session"):
        mcmaster_session.mint(tmp_path / "x.json")


def test_an_expired_page_410_renews_gussets_session_and_retries(tmp_path, monkeypatch):
    """McMaster's bot manager answers a stale session with HTTP 410 ("This page has expired"). mcmaster-cli
    (since e875f6b) treats it as a rejected session like 401/403: Gusset's bootstrap makes a new session in its
    Qt WebEngine child and the request is retried with the new cookies, instead of failing "HTTP 410"."""
    import httpx

    minted = []

    def fake_run(cmd, env, capture_output, text, timeout, creationflags=0):
        minted.append(cmd)
        Path(cmd[-1]).write_text(json.dumps({"version": 1, "created": time.time(), "user_agent": "UA QtWebEngine",
                                             "api_version": "mv1", "cookies": [
                                                 {"name": "bid", "value": str(len(minted)),
                                                  "domain": "www.mcmaster.com", "path": "/"}]}), encoding="utf-8")
        return subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setattr(mcmaster_session.subprocess, "run", fake_run)
    monkeypatch.setattr("mcmaster.client.time.sleep", lambda *_: None)
    session = mcmaster_session.gusset_session_class()(session_file=tmp_path / "session.json", min_interval=0)
    assert len(minted) == 1  # no session file yet: the child made one
    sent = []

    def answer(request: httpx.Request) -> httpx.Response:
        sent.append(request.headers.get("cookie", ""))
        return httpx.Response(410 if len(sent) == 1 else 200, text="This page has expired" if len(sent) == 1 else "ok")

    session._client = httpx.Client(transport=httpx.MockTransport(answer), cookies=session._client.cookies)
    response = session.get("/products/")
    assert response.status_code == 200
    assert len(minted) == 2  # the 410 ran Gusset's session child once more
    assert sent == ["bid=1", "bid=2"]  # and the retry carried the new session's cookie
    session.close()


def test_api_version_from_the_page_or_the_cookie():
    assert mcmaster_session._api_version('<script src="/mv1796676537/WebParts/x.js">', {}) == "mv1796676537"
    assert mcmaster_session._api_version("", {"volver": "mv1796676537"}) == "mv1796676537"
    assert mcmaster_session._api_version("", {}) == ""


def test_the_panel_gets_every_row_with_its_columns_the_agent_only_the_rows_shown(mcmaster_standin, service):
    """McMaster sends the family's whole table: the panel's search keeps every row (with every spec column, for its
    filter chips, in memory); the agent's catalog_search still gets the first rows, without the columns."""
    from gusset.catalog import sources
    from gusset.catalog.vendor_search import VendorSearch

    v = vendors.get("mcmaster")
    page = v.search_page("socket head screw", 8, every_row=True)
    assert len(page["products"]) == page["total"] == 23
    assert page["products"][0].columns == {"Thread Size": "M3", "Lg.": "6 mm", "Threading": "Fully Threaded",
                                           "Material": "Black-Oxide Alloy Steel", "Drive Size": "2.5 mm",
                                           "Thread Pitch": "0.5 mm"}  # no group_1
    assert len(v.search_page("socket head screw", 8)["products"]) == 8
    panel = VendorSearch(sources.get("mcmaster"), "socket head screw", rows=True).run()
    assert len(panel["results"]) == 8 and len(panel["rows"]) == 23 and panel["rows"][5]["columns"]["Lg."] == "12 mm"
    agent = service.catalog_search("socket head screw", catalog="mcmaster")
    assert len(agent["results"]) == 8 and "rows" not in agent
    assert all("columns" not in h for h in agent["results"]) and agent["results"][0]["specs"]["Thread Size"] == "M3"
    assert [c["call"] for c in standin.calls(mcmaster_standin)] == ["search"] * 3  # the agent's: the panel's cache

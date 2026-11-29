"""The vendor addon interface: a second vendor (Acme Parts, tests/fixtures/fake_vendor, with a
local HTTP API) registers through the ``gusset.vendors`` entry point and works end to end without
any change to Gusset's core; the vendor's policy drives My library and .gitignore; a project
whose vendor model is git-ignored offers a re-fetch by part number; a broken addon is skipped."""

from __future__ import annotations

import json
import shutil
import threading
import tomllib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from gusset import vendors
from gusset.kernel.client import KernelClient
from gusset.service import ProjectService, ServiceError
from gusset.vendors import VendorPolicy

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"


@pytest.fixture
def service(plate_project, my_library):
    kernel = KernelClient()
    s = ProjectService(plate_project, kernel)
    s.regen()
    yield s
    kernel.close()


@pytest.fixture
def acme(monkeypatch, step_files):
    """Install the Acme addon (its dist-info on sys.path) and start its API."""
    parts = {"AC-1001": {"pn": "AC-1001", "title": "Acme flanged bushing 8 mm", "price": 1.5,
                         "specs": {"bore": "8 mm"}},
             "AC-2002": {"pn": "AC-2002", "title": "Acme spacer 8 mm", "price": 0.4}}
    seen = []
    step = step_files["bushing_mm"].read_bytes()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):  # noqa: N802
            seen.append(self.path)
            if self.headers.get("X-Api-Key") != "acme-key":
                self.send_response(401)
                self.end_headers()
                return
            if self.path.startswith("/search"):
                body = json.dumps([p for p in parts.values() if "bushing" in p["title"]]).encode()
            elif self.path.endswith("/step"):
                body = step
            else:
                body = json.dumps(parts[self.path.split("/")[2]]).encode()
            self.send_response(200)
            self.end_headers()
            self.wfile.write(body)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setenv("ACME_API", f"http://127.0.0.1:{server.server_address[1]}")
    monkeypatch.syspath_prepend(str(FIXTURES / "fake_vendor"))
    vendors.reload()
    yield {"seen": seen}
    server.shutdown()
    server.server_close()
    import sys

    sys.modules.pop("acme_gusset", None)


def test_the_addon_registers_through_its_entry_point(acme):
    reg = vendors.vendors()
    assert list(reg)[:2] == ["mcmaster", "acme"] and vendors.load_errors() == []
    v = reg["acme"]
    assert type(v).__module__ == "acme_gusset" and v.available() == {"browse"}
    assert v.status()["text"].startswith("API not configured")


def test_a_broken_addon_is_skipped_and_reported(monkeypatch):
    monkeypatch.syspath_prepend(str(FIXTURES / "broken_vendor"))
    vendors.reload()
    assert "mcmaster" in vendors.vendors() and "broken" not in vendors.vendors()
    (err,) = vendors.load_errors()
    assert err["entry_point"].startswith("broken = ") and "ModuleNotFoundError" in err["error"]


def test_second_vendor_end_to_end(acme, service, plate_project, my_library, evidence_dir):
    v = vendors.get("acme")
    # not configured: the agent tools refuse with the way forward, and nothing is requested
    with pytest.raises(ServiceError, match="Settings → Vendors"):
        service.vendor_lookup("acme", "AC-1001")
    assert acme["seen"] == []
    v.settings.set("api_key", "acme-key")
    assert v.available() == {"browse", "search", "lookup", "cad"}
    # catalog_search lists every vendor; the catalog lacks the part, so Acme's own search answers
    found = service.catalog_search("flanged bushing 8 mm bore bronze")
    rows = {r["vendor"]: r for r in found["vendors"]}
    assert set(rows) == {"mcmaster", "acme"} and not found["exact"]
    assert rows["acme"]["results"][0]["part_number"] == "AC-1001"
    assert "results" not in rows["mcmaster"] and "browse_url_text" in rows["mcmaster"]
    info = service.vendor_lookup("acme", "ac-1001")
    assert info["description"] == "Acme flanged bushing 8 mm" and info["price"] == [{"Amount": 1.5}]
    out = service.vendor_fetch_cad("acme", "AC-1001")
    prov = out["provenance"]
    assert (prov["vendor"], prov["cad_origin"], prov["part_number"]) == ("acme", "vendor_api", "AC-1001")
    assert prov["url"] == "https://parts.acme.invalid/p/AC-1001" and "gitignored" not in out
    assert not (plate_project / ".gitignore").exists()  # Acme's CAD may be shared
    placed = service.place(out["component"])
    assert placed["placed"]
    # Acme's policy allows My library
    added = service.my_library("add", out["component"])
    assert added["vendor"] == "acme" and (my_library / out["component"] / "model.step").is_file()
    (evidence_dir / "vendor-acme-end-to-end.json").write_text(json.dumps(
        {"catalog_search_vendors": found["vendors"], "lookup": info, "import": prov, "library": added,
         "api_requests": acme["seen"]}, indent=1, default=str), encoding="utf-8")


def test_policy_flags_drive_library_and_gitignore(acme, service, plate_project, my_library, monkeypatch):
    v = vendors.get("acme")
    v.settings.set("api_key", "acme-key")
    monkeypatch.setattr(type(v), "policy", VendorPolicy(cad_redistributable=False, may_add_to_library=False,
                                                        may_cache_globally=False, agent_may_fetch=True,
                                                        terms="Acme's new terms keep its CAD private"))
    out = service.vendor_fetch_cad("acme", "AC-2002")
    gi = (plate_project / ".gitignore").read_text(encoding="utf-8")
    assert f"/components/{out['component']}/model.step" in gi and out["gitignored"]
    with pytest.raises(ServiceError) as err:
        service.my_library("add", out["component"])
    assert "Acme's new terms keep its CAD private" in str(err.value) and "My library" in str(err.value)
    assert not my_library.exists() or not any(my_library.iterdir())
    # agent_may_fetch false: the agent's call is refused, the user's (the panel's) is not
    monkeypatch.setattr(type(v), "policy", VendorPolicy(agent_may_fetch=False, terms="no robots"))
    with pytest.raises(ServiceError, match="do not allow the agent"):
        service.vendor_lookup("acme", "AC-1001")
    assert service.vendor_lookup("acme", "AC-1001", by_agent=False)["part_number"] == "AC-1001"


def test_mcmaster_import_is_gitignored_and_refetched(service, plate_project, step_files, mcmaster_api, evidence_dir):
    """A McMaster STEP (dropped) is git-ignored; on a machine without it, reopening the project
    offers the re-fetch, and the API brings the model back into the same component."""
    out = service.import_step(str(step_files["mcmaster_named"]))
    comp = out["component"]
    assert out["provenance"]["cad_origin"] == "user_download" and out["gitignored"] == f"components/{comp}/model.step"
    gi = (plate_project / ".gitignore").read_text(encoding="utf-8")
    assert f"/components/{comp}/model.step" in gi and gi.startswith("# Vendor CAD that may not be redistributed")
    service.place(comp, target=None)
    frames = (plate_project / "components" / comp / "component.toml").read_text(encoding="utf-8")
    # a clone of the shared repository: component.toml without the git-ignored model
    clone = plate_project.parent / "clone"
    shutil.copytree(plate_project, clone, ignore=shutil.ignore_patterns(".gusset", "model.step"))
    kernel = KernelClient()
    try:
        s2 = ProjectService(clone, kernel)
        s2.regen()
        # not downloaded is a state, not a build error: placed from its frames, no error finding
        assert s2.results[comp]["missing_model"] and s2.results[comp]["error_kind"] == "missing_model"
        inst = next(i for i in s2.assembly["instances"] if i["source"] == comp)
        assert inst["ok"] and inst["missing_model"] and s2.assembly["summary"]["errors"] == 0
        assert any(f["rule"] == "assembly.source" and f["severity"] == "info" for f in s2.assembly["findings"])
        (missing,) = s2.missing_vendor_models()
        assert missing["component"] == comp and missing["part_number"] == "12345A678" and missing["can_fetch"]
        assert missing["product_url"] == "https://www.mcmaster.com/12345A678/"
        vendors.get("mcmaster").settings.set("username", None)  # no API: the browser at the product page
        vendors.get("mcmaster").reset()
        assert s2.refetch_model(comp) == {"component": comp, "browse": "https://www.mcmaster.com/12345A678/",
                                          "vendor": "mcmaster", "part_number": "12345A678"}
        from tests.fixtures.mock_mcmaster import USER

        vendors.get("mcmaster").settings.set("username", USER)
        vendors.get("mcmaster").reset()
        back = s2.refetch_model(comp)
        assert back["refetched"] and back["component"] == comp and back["provenance"]["cad_origin"] == "vendor_api"
        assert (clone / "components" / comp / "model.step").is_file() and s2.missing_vendor_models() == []
        after = tomllib.loads((clone / "components" / comp / "component.toml").read_text(encoding="utf-8"))
        before = tomllib.loads(frames)
        assert after["frames"] == before["frames"] and after["spec"] == before["spec"]  # unchanged
        assert s2.results[comp]["ok"]
        (evidence_dir / "vendor-refetch.json").write_text(json.dumps(
            {"gitignore": gi, "missing": missing, "refetch": {k: back[k] for k in ("component", "provenance", "next")}},
            indent=1, default=str), encoding="utf-8")
    finally:
        kernel.close()

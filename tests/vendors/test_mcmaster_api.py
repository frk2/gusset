"""McMaster-Carr's Product Information API client against the local mock (never McMaster): client
certificate TLS, login and token reuse, subscriptions reused and released, lookup, price, CAD
fetch into the project as one history step, the backoff after a rate limit, one re-login after a
401, and refusals without credentials."""

from __future__ import annotations

import json

import pytest

from gusset import vendors
from gusset.kernel.client import KernelClient
from gusset.service import ProjectService, ServiceError
from gusset.vendors import NotConfigured, RateLimited


@pytest.fixture
def service(plate_project, my_library):
    kernel = KernelClient()
    s = ProjectService(plate_project, kernel)
    s.regen()
    yield s
    kernel.close()


def _mc():
    return vendors.get("mcmaster")


def test_login_once_and_token_reused_across_clients(mcmaster_api, vendor_sandbox):
    v = _mc()
    assert v.configured() and {"lookup", "cad", "price"} <= v.available()
    p = v.lookup("12345a678")
    assert p.part_number == "12345A678" and p.description.startswith("Flanged Bushing") and p.cad == ["step"]
    assert p.specs["OD"] == "22 mm" and p.product_url == "https://www.mcmaster.com/12345A678/"
    v.lookup("12345A678")
    assert mcmaster_api.logins == 1
    # a new client (another process: the MCP server) reuses the token from the keyring
    v.reset()
    v.lookup("12345A678")
    assert mcmaster_api.logins == 1
    token = json.loads(vendor_sandbox.get_password("gusset/mcmaster", "token"))
    assert token["token"] in mcmaster_api.tokens and token["expires"] > 0
    # every request carried the client certificate; the secrets live in the keyring only
    assert all(c["client_cert"] for c in mcmaster_api.calls)
    cfg = (vendors.settings.config_dir() / "vendors.json").read_text(encoding="utf-8")
    assert "not-a-real-password" not in cfg and "pfx-pass" not in cfg and "gusset-test" not in cfg


def test_subscriptions_are_reused_never_added_twice(mcmaster_api):
    v = _mc()
    v.lookup("91290A115")  # the account already subscribes to it
    assert mcmaster_api.count("PUT", "/v1/products") == 0
    v.lookup("12345A678")  # not yet: one subscription
    assert mcmaster_api.count("PUT", "/v1/products") == 1
    v.lookup("12345A678")
    v.price("12345A678")
    v.reset()
    v.lookup("12345A678")
    assert mcmaster_api.count("PUT", "/v1/products") == 1
    assert v.subscriptions() == ["12345A678", "91290A115"]
    # released on request (a part that left the project)
    out = v.forget("12345A678")
    assert out["released"] and mcmaster_api.count("DELETE", "/v1/products") == 1
    assert "12345A678" not in mcmaster_api.subscribed and v.subscriptions() == ["91290A115"]


def test_price(mcmaster_api):
    assert _mc().price("12345A678") == [{"Amount": 3.21, "MinimumQuantity": 1, "UnitOfMeasure": "Each"}]


def test_fetch_cad_imports_into_the_project_as_one_step(mcmaster_api, service, plate_project, evidence_dir):
    steps = service.history.summary()["count"]
    found = service.vendor_lookup("mcmaster", "12345A678")
    assert found["price"][0]["Amount"] == 3.21 and found["next"].startswith("vendor_fetch_cad")
    cache = plate_project / ".gusset" / "vendors" / "mcmaster" / "12345A678.json"
    assert cache.is_file()  # API data stays in the project
    out = service.vendor_fetch_cad("mcmaster", "12345A678")
    comp = out["component"]
    prov = out["provenance"]
    assert prov["vendor"] == "mcmaster" and prov["cad_origin"] == "vendor_api" and prov["part_number"] == "12345A678"
    assert prov["url"] == "https://www.mcmaster.com/12345A678/" and prov["description"].startswith("Flanged Bushing")
    assert {"bore", "outer"} <= set(out["frames"]) and out["spec"]["bore"] == pytest.approx(8)
    assert service.history.summary()["count"] == steps + 1
    assert (plate_project / "components" / comp / "model.step").is_file()
    assert f"/components/{comp}/model.step" in (plate_project / ".gitignore").read_text(encoding="utf-8")
    assert not any((plate_project / ".gusset" / "staging" / "vendor" / "mcmaster").glob("*"))
    (evidence_dir / "vendor-mcmaster-api-fetch.json").write_text(json.dumps(
        {"lookup": found, "import": {k: out[k] for k in ("component", "provenance", "frames", "spec", "gitignored")},
         "requests": mcmaster_api.calls}, indent=1, default=str), encoding="utf-8")
    service.undo()
    assert not (plate_project / "components" / comp).exists() and not (plate_project / ".gitignore").exists()


def test_rate_limit_backs_off_without_retrying(mcmaster_api, tmp_path):
    v = _mc()
    api = v.api()
    clock = [1_000_000.0]
    api.now = lambda: clock[0]
    v.lookup("91290A115")
    mcmaster_api.limit_next = 1
    with pytest.raises(RateLimited) as err:
        v.lookup("12345A678")
    assert "no McMaster API request until" in str(err.value) and err.value.retry_at == pytest.approx(clock[0] + 120)
    n = len(mcmaster_api.calls)
    with pytest.raises(RateLimited):
        v.lookup("12345A678")  # refused here: no request reaches McMaster
    with pytest.raises(RateLimited):
        v.fetch_cad("12345A678", tmp_path)
    assert len(mcmaster_api.calls) == n
    clock[0] += 121
    assert v.lookup("12345A678").part_number == "12345A678"
    # without Retry-After the backoff doubles per consecutive limit (base from data/vendors.toml)
    mcmaster_api.retry_after = None
    mcmaster_api.limit_next = 2
    base = v.data()["api"]["backoff_s"]
    with pytest.raises(RateLimited) as e1:
        v.lookup("12345A678")
    assert e1.value.retry_at == pytest.approx(clock[0] + base)
    clock[0] += base + 1
    with pytest.raises(RateLimited) as e2:
        v.lookup("12345A678")
    assert e2.value.retry_at == pytest.approx(clock[0] + 2 * base)


def test_expired_token_logs_in_again_once(mcmaster_api):
    v = _mc()
    v.lookup("91290A115")
    mcmaster_api.expire_tokens()
    v.lookup("91290A115")
    assert mcmaster_api.logins == 2
    bad = vendors.get("mcmaster")
    bad.settings.set("password", "wrong")
    bad.reset()
    mcmaster_api.expire_tokens()
    with pytest.raises(vendors.VendorError, match="401"):
        bad.lookup("91290A115")
    assert mcmaster_api.logins == 2


def test_missing_credentials_refuse_without_a_request(service, step_files):
    v = _mc()
    assert not v.configured() and v.available() == {"browse"}
    for call in (lambda: service.vendor_lookup("mcmaster", "12345A678"),
                 lambda: service.vendor_fetch_cad("mcmaster", "12345A678")):
        with pytest.raises(ServiceError) as err:
            call()
        assert "Settings → Vendors" in str(err.value) and "vendor_browse" in str(err.value)
    with pytest.raises(NotConfigured):
        v.lookup("12345A678")
    with pytest.raises(ServiceError, match="no search"):
        service._vendor("mcmaster", "search")
    out = service.vendor_browse("mcmaster", query="6215-2RS bearing")
    assert out["url_text"] == "https://www.mcmaster.com/6215-2RS%20bearing/" and out["opened"] is False


def test_bad_certificate_password_is_a_settings_error(mcmaster_api):
    v = _mc()
    v.settings.set("certificate_password", "wrong")
    v.reset()
    with pytest.raises(NotConfigured, match="password"):
        v.lookup("12345A678")
    assert mcmaster_api.calls == []


def test_sign_out_logs_out_and_forgets_the_token(mcmaster_api, vendor_sandbox):
    v = _mc()
    v.lookup("91290A115")
    v.sign_out()
    assert vendor_sandbox.get_password("gusset/mcmaster", "token") is None
    assert mcmaster_api.count("POST", "/v1/logout") == 1 and not mcmaster_api.tokens

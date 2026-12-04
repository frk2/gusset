"""Every maker's stock is downloaded on the user's machine and kept recent (gusset.makers.stock).

No test reaches a maker: ``tests/fixtures/stock_server.py`` serves saved copies of each public source on
127.0.0.1 and ``GUSSET_STOCK_ORIGIN`` points Gusset at it (a closed port is "offline"). Covered: the first
download, a 304 Not Modified, an unchanged source, the stale refresh on start, offline and broken sources
keeping the last good copy, the agent's refresh policy, the parsers failing loudly, the Settings UI states
and the project rebuilding after the first download (with a changed gauge reported).
"""

from __future__ import annotations

import datetime as dt
import json
import tomllib

import pytest

from gusset import __version__
from gusset.makers import stock
from gusset.makers.stock import http, oshcut, rmfg, sendcutsend
from gusset.processes import data
from tests.conftest import STOCK_FIXTURES
from tests.fixtures.stock_server import SOURCES, StockServer, closed_port

DOWNLOADED = ("oshcut", "rmfg", "sendcutsend", "fabworks")


@pytest.fixture
def server():
    with StockServer() as s:
        yield s


@pytest.fixture
def maker_dir(tmp_path, monkeypatch, server):
    """An empty maker data folder and every maker source on the local stand-in."""
    d = tmp_path / "makers"
    monkeypatch.setenv(data.MAKER_DATA_ENV, str(d))
    monkeypatch.setenv(http.ORIGIN_ENV, server.url)
    monkeypatch.setattr(sendcutsend, "SPACING", 0.0)
    monkeypatch.setattr(oshcut, "PACE", 0.0)
    data.clear_caches()
    yield d
    data.clear_caches()


def _age(maker: str, days: float) -> None:
    meta = stock.read_meta(maker)
    meta["checked"] = (dt.datetime.now(dt.UTC) - dt.timedelta(days=days)).replace(microsecond=0).isoformat()
    stock._write_meta(maker, meta)


# ----------------------------------------------------------------- downloads


def test_first_download_of_every_maker(maker_dir, server):
    assert [s["state"] for s in stock.statuses() if s["maker"] in DOWNLOADED] == ["not downloaded"] * len(DOWNLOADED)
    assert stock.due() == list(DOWNLOADED) and stock.missing() == list(DOWNLOADED)
    out = stock.refresh_many()
    assert set(out) == set(DOWNLOADED)
    for m in DOWNLOADED:
        r = out[m]
        assert "error" not in r, r
        assert r["result"] == "downloaded" and r["first"] and r["changed"] and r["state"] == "up to date"
        doc = tomllib.loads((maker_dir / f"stock_{m}.toml").read_text(encoding="utf-8"))
        assert doc["material"] and doc["source"]["maker"] == m
        assert stock.read_meta(m)["checked"] and stock.read_meta(m)["error"] is None
    # the sample's rows went through each converter
    assert out["oshcut"]["materials"] >= 3 and out["oshcut"]["tube"] >= 2 and out["rmfg"]["sheet"] >= 6
    osh = data.load("stock_oshcut")["material"]
    assert any(t.get("bends") for m in osh.values() for t in m.get("tube", []))  # OSH Cut's bend tooling
    # OSH Cut's own ids (material_sheet_id, material_tube_id) for its live check and cart (makers/oshcut_api.py)
    rows = [r for m in osh.values() for key in ("sheet", "tube") for r in m.get(key, [])]
    assert rows and all(isinstance(r["id"], int) for r in rows)
    rmfg = [r for m in data.load("stock_rmfg")["material"].values() for r in m.get("sheet", []) + m.get("tube", [])]
    assert rmfg and all(r.get("id") for r in rmfg)  # RMFG's catalog ids
    assert data.sheet_limits("5052-H32", 1.6, "sendcutsend")["gauge"]["id"] == "ALU-063"
    assert stock.due() == [] and stock.missing() == []
    # a plain User-Agent, nothing else about the user: no cookies, no account, no contact
    for req in server.requests:
        headers = {k.lower(): v for k, v in req["headers"].items()}
        assert headers["user-agent"] == f"Gusset/{__version__}"
        assert not {"cookie", "authorization", "from"} & set(headers)
    curated = stock.status("jlccnc")
    assert curated["state"] == "curated" and not curated["downloadable"] and curated["url"].startswith("https://jlccnc")
    with pytest.raises(stock.StockError, match="curated"):
        stock.refresh("jlccnc")


def test_conditional_requests_and_unchanged_sources(maker_dir, server):
    server.rmfg_etag = '"rev-1"'
    stock.refresh_many()
    before = {m: (maker_dir / f"stock_{m}.toml").read_text(encoding="utf-8") for m in DOWNLOADED}
    _age("sendcutsend", 3)
    server.requests.clear()
    scs = stock.refresh("sendcutsend")
    assert scs["result"] == "not modified" and not scs["changed"] and scs["age"].endswith("min ago")
    sent = [r["headers"] for r in server.requests]
    assert all(h.get("If-Modified-Since") == server.last_modified for h in sent) and len(sent) == 2
    assert stock.read_meta("sendcutsend")["validators"]  # kept for the next refresh
    server.requests.clear()
    assert stock.refresh("rmfg")["result"] == "not modified"
    assert server.requests[0]["headers"].get("If-None-Match") == '"rev-1"'
    # OSH Cut's endpoint is a POST: an unchanged list is recognised by content and the file is not rewritten
    assert stock.refresh("oshcut")["result"] == "unchanged"
    assert {m: (maker_dir / f"stock_{m}.toml").read_text(encoding="utf-8") for m in DOWNLOADED} == before
    # one of SendCutSend's two files changed: both are read again, the catalog is rewritten
    server.last_modified = "Wed, 25 Nov 2026 09:00:00 GMT"
    assert stock.refresh("sendcutsend")["result"] in ("downloaded", "unchanged")


def test_fabworks_stock_is_available_to_materials_and_comparison(maker_dir, demo_project):
    from gusset.makers.compare import compare
    from gusset.service import ProjectService

    out = stock.refresh("fabworks")
    assert (out["materials"], out["sheet"], out["tube"]) == (4, 2, 3)
    lim = data.sheet_limits("5052-H32", 2.54, "fabworks")
    assert lim["gauge"]["tol"] == [0.1016, 0.1016]
    assert lim["bendable"] and lim["min_radius"] == 3.81 and lim["min_flange"] == 7.62
    assert lim["k_factor"] == 0.4 and lim["max_angle"] == 120 and lim["max_bend_length"] == 228.6
    assert lim["min_hole"] == 1.27 and lim["max_blank"] == (254.0, 203.2)
    assert "hole_to_bend" not in lim["gauge"]
    assert not data.sheet_limits("6061-T6", 5.08, "fabworks")["bendable"]
    assert data.tube_stock("6061", "square", 25.4, 2.54, "fabworks")["row"]["bends"] == []
    rect = data.tube_stock("A513", "rectangular", [50.8, 25.4], 2.54, "fabworks")["row"]
    assert rect["corner_radius"] == 5.08 and "max_length" not in rect
    svc = ProjectService(demo_project, kernel=None)
    offered = svc.materials(process="tube", maker="fabworks")["materials"]
    assert {m["name"] for m in offered} == {"6061-T6", "A513 steel", "A519 steel"}
    [row] = compare("tube", "A519", allowed=["fabworks"], profile="round", size=25.4, wall=2.54)
    assert row["verdict"] == "check" and "straight tube only (no bending)" in row["notes"]


def test_sendcutsend_upgrades_old_stock_even_when_upstream_is_unchanged(maker_dir, server):
    catalog_path = "/sendcutsend-catalog.json"
    full = server.scs[catalog_path]
    catalog = json.loads(full)
    catalog["materials"] = [m for m in catalog["materials"] if m["group"] == "Metals"]
    server.scs[catalog_path] = json.dumps(catalog).encode()
    assert stock.refresh("sendcutsend")["sheet"] == 2
    old = stock.stock_path("sendcutsend").read_bytes()
    meta = stock.read_meta("sendcutsend")
    del meta["cache_version"]  # metadata written before converter versions existed
    stock._write_meta("sendcutsend", meta)
    server.scs[catalog_path] = full  # same Last-Modified as the old cache
    assert "sendcutsend" in stock.due()
    assert "sendcutsend" not in stock.due(max_age_days=0)
    server.down.add("sendcutsend")
    with pytest.raises(stock.StockError, match="503"):
        stock.refresh("sendcutsend")
    assert stock.stock_path("sendcutsend").read_bytes() == old
    assert "sendcutsend" in stock.due()
    server.down.remove("sendcutsend")
    server.requests.clear()
    out = stock.refresh("sendcutsend")
    assert out["changed"] and out["sheet"] == 9
    assert all("If-Modified-Since" not in req["headers"] for req in server.requests)
    assert stock.refresh("sendcutsend")["result"] == "not modified"


def test_sendcutsend_nonmetal_sheets_discoverable_and_buildable(maker_dir, demo_project):
    from gusset.kernel.client import KernelClient
    from gusset.makers.compare import compare
    from gusset.service import ProjectService

    stock.refresh("sendcutsend")
    # Both parts are valid CAD; only the flat one is manufacturable at this gauge.
    source = '''from build123d import Rectangle
from gusset import SheetMetal, made
PART = made(by="sendcutsend", process=SheetMetal(material="SendCutSend Acrylic", thickness=2.9972))
b = PART.builder()
base = b.base_flange(Rectangle(60, 40))
'''
    parts = demo_project / "parts"
    (parts / "acrylic_flat.py").write_text(source + "result = b.part()\n", encoding="utf-8")
    bent = source + 'b.edge_flange(base, "-x", length=30)\nresult = b.part()\n'
    (parts / "acrylic_bent.py").write_text(bent, encoding="utf-8")
    with KernelClient() as kernel:
        svc = ProjectService(demo_project, kernel)
        offered = {m["name"]: m for m in svc.materials(process="sheet_metal", maker="sendcutsend")["materials"]}
        for name, family, method in (
            ("SendCutSend Acrylic", "plastic", "CO2 Laser"),
            ("SendCutSend G10", "composite", "Waterjet"),
            ("SendCutSend MDF", "wood", "CNC Router"),
            ("SendCutSend Nitrile", "rubber", "CO2 Laser"),
            ("Delrin", "plastic", "CNC Router"),
        ):
            assert offered[name]["family"] == family
            assert offered[name]["sheet"][0]["cutting_process"] == method and not offered[name]["sheet"][0]["bend"]
        machined = svc.materials(process="machined", maker="sendcutsend")["materials"]
        assert {m["name"] for m in machined} == {"6061-T6"}
        [pc] = offered["SendCutSend Clear Polycarbonate"]["sheet"]
        assert pc["bend"] and pc["radius"] == 1.27 and pc["k"] == 0.38
        assert data.sheet_limits("SendCutSend Clear Polycarbonate", 3.81, "sendcutsend")["max_angle"] == 85
        [row] = compare("sheet_metal", "SendCutSend Acrylic", allowed=["sendcutsend"], thickness=2.9972)
        assert row["verdict"] == "check" and "flat only" in row["notes"][0]
        svc.regen(parts=["acrylic_flat", "acrylic_bent"])
        assert not [f for f in svc.results["acrylic_flat"]["dfm"] if f["severity"] == "error"]
        assert "sheet.bendable" in {f["rule"] for f in svc.results["acrylic_bent"]["dfm"]}
        out = svc.quote_files("acrylic_flat")
        assert sorted(f["name"] for f in out["files"]) == ["acrylic_flat-flat.dxf", "acrylic_flat.step"]


def test_fabworks_refreshes_both_feeds_if_only_one_changed(maker_dir, server):
    stock.refresh("fabworks")
    assert stock.refresh("fabworks")["result"] == "not modified"
    path = "/llms/specs.json"
    before = server.fabworks[path]
    server.fabworks[path] = before.replace(b'0.15', b'0.16')
    server.fabworks_etags[path] = '"rev-2"'
    server.requests.clear()
    assert stock.refresh("fabworks")["changed"]
    assert server.paths() == ["/llms/catalog.json", path, "/llms/catalog.json"]
    assert data.sheet_limits("5052-H32", 2.54, "fabworks")["min_radius"] == 4.064


def test_stale_stock_is_due_on_start_and_the_age_is_a_setting(maker_dir, server):
    stock.refresh_many()
    _age("rmfg", 8)
    assert stock.status("rmfg")["state"] == "stale" and stock.due() == ["rmfg"]
    assert stock.status("rmfg")["age"] == "8 days ago"
    stock.set_max_age(10)
    assert stock.status("rmfg")["state"] == "up to date" and stock.due() == []
    stock.set_max_age(0)  # never by age: only missing stock is fetched on start
    _age("rmfg", 400)
    assert stock.due() == []
    with pytest.raises(stock.StockError):
        stock.set_max_age(-1)
    stock.set_max_age(7)
    assert stock.settings() == {"max_age_days": 7} and stock.due() == ["rmfg"]
    assert stock.refresh("rmfg")["state"] == "up to date" and stock.due() == []


def test_offline_keeps_the_last_good_copy(maker_dir, server, monkeypatch):
    stock.refresh_many()
    good = {m: (maker_dir / f"stock_{m}.toml").read_text(encoding="utf-8") for m in DOWNLOADED}
    monkeypatch.setenv(http.ORIGIN_ENV, closed_port())
    out = stock.refresh_many()
    for m in DOWNLOADED:
        assert out[m]["offline"] and "cannot reach" in out[m]["error"]
        assert (maker_dir / f"stock_{m}.toml").read_text(encoding="utf-8") == good[m]
        st = stock.status(m)
        assert st["state"] == "failed" and "cannot reach" in st["error"] and st["materials"] > 0
    assert data.sheet_limits("5052-H32", 1.6, "sendcutsend")["gauge"]  # still read
    # a failure is retried at the next start only when the copy is also stale: never in a loop
    assert stock.due() == []
    _age("oshcut", 9)
    assert stock.due() == ["oshcut"]
    # back online: the failure clears
    monkeypatch.setenv(http.ORIGIN_ENV, server.url)
    assert stock.refresh("oshcut")["state"] == "up to date" and stock.status("oshcut")["error"] is None
    # offline on a first start: not downloaded, with the reason
    monkeypatch.setenv(data.MAKER_DATA_ENV, str(maker_dir.parent / "empty"))
    monkeypatch.setenv(http.ORIGIN_ENV, closed_port())
    stock.refresh_many()
    st = stock.status("rmfg")
    assert st["state"] == "not downloaded" and "cannot reach" in st["error"]


@pytest.mark.parametrize("maker", DOWNLOADED)
def test_a_broken_source_keeps_the_last_good_copy(maker_dir, server, maker):
    stock.refresh(maker)
    good = (maker_dir / f"stock_{maker}.toml").read_text(encoding="utf-8")
    server.broken.add(maker)
    server.last_modified = "Thu, 26 Nov 2026 00:00:00 GMT"
    with pytest.raises(stock.StockError) as err:
        stock.refresh(maker)
    assert "changed" in str(err.value) or "JSON" in str(err.value)
    assert (maker_dir / f"stock_{maker}.toml").read_text(encoding="utf-8") == good
    assert stock.status(maker)["state"] == "failed"
    assert not list(maker_dir.glob("*.part"))  # nothing half-written
    server.broken.clear()
    server.down.add(maker)
    with pytest.raises(stock.StockError, match="HTTP 503"):
        stock.refresh(maker)
    assert (maker_dir / f"stock_{maker}.toml").read_text(encoding="utf-8") == good


def test_parsers_fail_loudly_on_a_changed_layout():
    rules = (SOURCES / "rmfg_manufacturing-rules.txt").read_text(encoding="utf-8")
    assert "[material." in rmfg.convert(rules)
    for broken in ("<html>not the rules</html>", rules.replace("### Materials", "### Stock"),
                   rules.replace("longest side at most", "longest edge up to"),
                   rules.replace('"thickness_mm"', '"gauge_mm"')):
        with pytest.raises(stock.StockError, match="RMFG's manufacturing rules changed"):
            rmfg.convert(broken)
    osh = json.loads((SOURCES / "oshcut_mcp.json").read_text(encoding="utf-8"))
    types = {t["material_id"]: dict(t, code=t["short_code"]) for t in osh["materialTypes"]}
    with pytest.raises(stock.StockError, match="no enabled sheet or tube"):
        oshcut.convert(types, [], [], {})
    bad = [dict(osh["materialTubes"][0], shape="Hexagon", x=1, y=1, wall=0.1, cr=None, max_len=1, seam=0, id=9)]
    with pytest.raises(stock.StockError, match="tube shape"):
        oshcut.convert(types, [], bad, {})


def test_the_agent_refreshes_only_when_asked_or_missing(maker_dir, server, demo_project):
    from gusset.service import ProjectService, ServiceError

    svc = ProjectService(demo_project, kernel=None)  # nothing is built: no part names a maker yet
    st = svc.maker_stock()
    assert {s["maker"]: s["state"] for s in st["makers"]}["oshcut"] == "not downloaded"
    out = svc.maker_stock("refresh")  # every missing maker, without being asked
    assert set(out["stock"]) == set(DOWNLOADED)
    with pytest.raises(ServiceError, match="only when the user asks"):
        svc.maker_stock("refresh", maker="rmfg")
    with pytest.raises(ServiceError, match="only when the user asks"):
        svc.maker_stock("refresh")
    assert svc.maker_stock("refresh", maker="rmfg", user_asked=True)["stock"]["rmfg"]["state"] == "up to date"
    with pytest.raises(ServiceError, match="curated"):
        svc.maker_stock("refresh", maker="jlccnc", user_asked=True)


def test_cli_lists_and_refreshes(maker_dir, server, capsys):
    from gusset.makers.__main__ import main

    assert main(["refresh", "rmfg"]) == 0
    assert json.loads(capsys.readouterr().out)["rmfg"]["result"] == "downloaded"
    assert main(["stock", "--max-age", "14"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["settings"]["max_age_days"] == 14
    assert {s["maker"]: s["state"] for s in out["makers"]} == {"oshcut": "not downloaded", "rmfg": "up to date",
                                                               "sendcutsend": "not downloaded", "jlccnc": "curated",
                                                               "fabworks": "not downloaded"}


# --------------------------------------------------------------- the project


class FixtureOshCut(stock.StockSource):
    """OSH Cut's whole stock file from the stand-in (the sample in sources/ is too small for catalog_demo)."""

    maker = "oshcut"

    def fetch(self, http_: http.Http) -> str:
        return http_.get("https://app.oshcut.com/fixture/stock_oshcut.toml").text()


@pytest.fixture
def catalog_demo(tmp_path):
    from gusset import runtime

    return runtime.copy_example("catalog_demo", tmp_path)


def test_first_download_rebuilds_the_project_and_reports_changed_gauges(maker_dir, server, catalog_demo,
                                                                        monkeypatch):
    from gusset.kernel.client import KernelClient
    from gusset.service import ProjectService

    monkeypatch.setitem(stock.SOURCES, "oshcut", FixtureOshCut)
    with KernelClient() as kernel:
        svc = ProjectService(catalog_demo, kernel)
        svc.regen()
        bracket = svc.results["motor_bracket"]
        missing = [f for f in bracket["dfm"] if f.get("action") == "refresh_stock:oshcut"]
        assert missing and "catalog not downloaded" in missing[0]["message"]
        moved = [f for f in svc.assembly["findings"] if f["rule"] == "assembly.frame_moved"]
        assert moved, "with generic limits the bracket bends at another radius and a joint frame moves"
        assert svc.stock_gauges()["motor_bracket"] is None

        out = svc.refresh_stock(["oshcut"])
        assert out["stock"]["oshcut"]["first"] and out["regenerated"] and out["gauge_changes"] == []
        bracket = svc.results["motor_bracket"]
        assert not [f for f in bracket["dfm"] if f.get("action")]
        assert not [f for f in svc.assembly["findings"] if f["rule"] == "assembly.frame_moved"]
        assert svc.stock_gauges()["motor_bracket"]["value"] == pytest.approx(2.032)

        # OSH Cut re-measures the 0.080" gauge: the part rebuilds and says so
        text = (STOCK_FIXTURES / "stock_oshcut.toml").read_text(encoding="utf-8")
        server.files["stock_oshcut"] = text.replace('{ t = 2.032, label = "0.08\\"",', '{ t = 2.0, label = "0.08\\"",')
        events = []
        svc.listeners.append(events.append)
        out = svc.refresh_stock(["oshcut"])
        assert out["regenerated"] and [c["part"] for c in out["gauge_changes"]] == ["motor_bracket"]
        note = out["gauge_changes"][0]["message"]
        assert "is now 2 mm (was 2.032 mm)" in note and "OSH Cut" in note
        assert events[-1]["stock_notes"]["motor_bracket"] == note
        # an unchanged refresh does not rebuild
        out = svc.refresh_stock(["oshcut"])
        assert out["stock"]["oshcut"]["result"] == "unchanged" and not out["regenerated"]


def test_a_fresh_copy_of_the_fixtures_is_up_to_date():
    """The suite's maker data folder (conftest) holds the snapshots as if just downloaded."""
    states = {s["maker"]: s["state"] for s in stock.statuses()}
    assert states == {"oshcut": "up to date", "rmfg": "up to date", "sendcutsend": "not downloaded",
                      "jlccnc": "curated", "fabworks": "not downloaded"}
    assert {p.name for p in STOCK_FIXTURES.glob("stock_*.toml")} == {"stock_oshcut.toml", "stock_rmfg.toml"}


def test_a_build_that_ran_while_stock_arrived_says_so(maker_dir, server, demo_project):
    """On a first start the download can land while the project's first build runs: that build used no stock,
    so its event says ``stock_changed`` and the window rebuilds once."""
    from gusset.service import ProjectService

    class Kernel:
        def __init__(self, during=None):
            self.during = during

        def build(self, root, **kw):
            if self.during:
                self.during()
            return {"project": str(root), "parts": [], "components": [], "items": [], "assembly": None}

    events = []
    svc = ProjectService(demo_project, Kernel(lambda: stock.refresh("rmfg")))
    svc.listeners.append(events.append)
    svc.regen()
    assert events[-1]["stock_changed"]
    svc.kernel = Kernel()
    svc.regen()
    assert not events[-1]["stock_changed"]

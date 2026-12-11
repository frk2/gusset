"""Makers: the registry, each maker's stock and limits, comparison, Homegrown shops, SendCutSend's
runtime catalog and the header rewrite. No network: SendCutSend's catalog comes from a synthetic
fixture (tests/fixtures/makers/sendcutsend), converted the same way the downloader converts the real one."""

import json
from pathlib import Path

import pytest

from gusset.makers import compare, registry
from gusset.makers.base import MakerError
from gusset.makers.homegrown import load_shop, resolve, save_shop
from gusset.makers.tools import set_maker_source
from gusset.processes import data
from gusset.project import ProjectError, parse_makers

FIX = Path(__file__).resolve().parents[1] / "fixtures" / "makers"


def test_builtin_makers():
    ms = registry.makers()
    assert list(ms) == ["oshcut", "rmfg", "sendcutsend", "jlccnc", "arthan", "jlc3dp", "fabworks", "traceframe", "digitalmetal",
                        "homegrown"]
    assert ms["rmfg"].processes == ["sheet_metal", "tube"] and ms["rmfg"].limits("tube")["bending"] is False
    assert ms["jlc3dp"].processes == ["printed"] and set(ms["jlc3dp"].technologies()) == {"SLA", "MJF", "SLS", "FDM"}
    assert ms["homegrown"].kind == "homegrown" and not ms["homegrown"].strict and ms["oshcut"].strict
    dm = ms["digitalmetal"]
    assert dm.processes == ["cast"] and dm.quote == "upload" and dm.table["upload_files"] == {"cast": ["step"]}
    assert dm.limits("cast")["envelope"] == [300.0, 195.0, 290.0] and "A356" in dm.materials("cast")
    assert ms["jlccnc"].duty("machined", "aluminum") == 0.9 and ms["oshcut"].duty("sheet_metal", "aluminum") is None
    assert ms["sendcutsend"].ships("CA") and not ms["rmfg"].ships("CA")
    assert {m.id for m in registry.for_process("tube")} == {"oshcut", "rmfg", "fabworks", "homegrown"}


def test_traceframe_reference_does_not_supply_a_gusset_process():
    from gusset.makers.compare import evaluate
    from gusset.provenance import ProvenanceError, SheetMetal, made

    maker = registry.require("traceframe")
    assert maker.processes == [] and maker.stock is None
    assert maker.to_dict()["reference"]["materials"] == [
        "3K carbon fiber cloth (200 g/m², 2×2 twill)", "E-glass cloth (100 g/m², 2×2 twill)",
        "Gurit Ampreg 30 epoxy with Ampreg 3X Standard Hardener",
    ]
    assert evaluate(maker, "sheet_metal", "5052-H32")["verdict"] == "no"
    assert compare.compare("sheet_metal", "5052-H32", allowed=[maker.id]) == []
    with pytest.raises(ProvenanceError, match="does not make"):
        made(by=maker.id, process=SheetMetal(material="5052-H32", thickness=1.6))


def test_each_maker_has_its_own_tooling_for_one_gauge():
    """5052 at 1.6 mm: every maker's stock row and tooling, not one shared catalog."""
    osh = data.sheet_limits("5052-H32", 1.6, "oshcut")
    rmfg = data.sheet_limits("5052-H32", 1.6, "rmfg")
    jlc = data.sheet_limits("5052-H32", 1.6, "jlccnc")
    assert osh["gauge"]["maker"] == "oshcut" and osh["min_radius"] == pytest.approx(1.6002)
    assert osh["hole_to_bend"] == pytest.approx(4.0) and not osh["hole_to_bend_from_data"]  # 2.5 t
    assert rmfg["gauge"]["maker"] == "rmfg" and rmfg["min_radius"] == pytest.approx(1.4)
    assert rmfg["hole_to_bend"] == pytest.approx(4.6) and rmfg["max_angle"] == 120 and rmfg["max_blank"] == (1524, 1206.5)
    assert jlc["gauge"] is None and 1.5 in jlc["gauges"] and jlc["max_blank"] == (800, 800)
    # without a maker (a builder made from a bare process) OSH Cut's stock applies, as before makers
    assert data.sheet_limits("5052-H32", 1.6)["gauge"]["maker"] == "oshcut"


def test_rmfg_cuts_straight_tube_with_its_own_profiles():
    st = data.tube_stock("6061-T6", "round", 25.4, 1.651, "rmfg")
    assert st["row"]["maker"] == "rmfg" and not st["row"].get("bends")
    osh = data.tube_stock("4130 steel", "round", 25.4, 1.651, "oshcut")["row"]
    assert osh["maker"] == "oshcut" and osh["bends"]  # OSH Cut bends round tube


def test_linked_vendor_materials_join_gusset_materials():
    names = [m["name"] for m in data.find_materials("chromoly", "tube")]
    assert names == ["4130 steel"]
    info = data.material("4130 steel")[1]
    assert {"oshcut", "rmfg"} <= set(info["makers"])
    assert data.material("RMFG Steel 4130 Chromoly")[0] == "RMFG Steel 4130 Chromoly"  # still resolvable by name


def test_compare_ranks_makers_for_sheet():
    rows = compare.compare("sheet_metal", "5052-H32", thickness=1.6, ship_to="US")
    by = {r["maker"]: r for r in rows}
    assert by["oshcut"]["verdict"] == "ok" and by["oshcut"]["tooling"]["radius"] == pytest.approx(1.6, abs=1e-3)
    assert by["rmfg"]["verdict"] == "check"  # its 1.6 mm tooling is estimated
    assert by["jlccnc"]["verdict"] == "no" and by["jlccnc"]["nearest"] == [1.5, 2.0]
    assert by["sendcutsend"]["verdict"] == "check"  # its catalog is not downloaded in tests
    assert by["jlc3dp"]["verdict"] == "no"
    assert [r["verdict"] for r in rows] == sorted((r["verdict"] for r in rows), key=compare.VERDICTS.index)


def test_compare_machined_and_printed():
    rows = {r["maker"]: r for r in compare.compare("machined", "303 stainless")}
    assert rows["jlccnc"]["verdict"] == "no" and "303" in rows["jlccnc"]["notes"][0]
    rows = {r["maker"]: r for r in compare.compare("machined", "6061-T6", ship_to="US")}
    assert rows["jlccnc"]["verdict"] == "check" and rows["jlccnc"]["duty"] == 0.9
    rows = {r["maker"]: r for r in compare.compare("printed", "PETG", technology="FDM")}
    assert rows["jlc3dp"]["verdict"] == "no" and rows["homegrown"]["verdict"] == "ok"  # the test shop's Prusa
    assert compare.default_maker("printed", "PETG", {}, technology="FDM") == "homegrown"
    assert compare.default_maker("printed", "PETG", {"default": {"printed": "jlc3dp"}}) == "jlc3dp"


def test_sendcutsend_catalog_converts(tmp_path, monkeypatch):
    from gusset.makers.stock import sendcutsend

    text = sendcutsend.convert(json.loads((FIX / "sendcutsend" / "catalog.json").read_text()),
                               json.loads((FIX / "sendcutsend" / "specs.json").read_text()), fetched="2026-01-02")
    (tmp_path / "stock_sendcutsend.toml").write_text(text, encoding="utf-8")
    monkeypatch.setenv("GUSSET_MAKER_DATA", str(tmp_path))
    data.clear_caches()
    try:
        lim = data.sheet_limits("5052-H32", 1.6, "sendcutsend")
        assert lim["gauge"]["id"] == "ALU-063" and lim["min_radius"] == pytest.approx(1.016)
        assert lim["hole_to_bend"] == pytest.approx(6.35) and lim["max_angle"] == 130
        assert lim["max_bend_length"] == pytest.approx(1016.0) and lim["hole_to_edge"] == pytest.approx(0.635)
        assert data.sheet_limits("1008 CRS", 1.5, "sendcutsend")["gauge"]["id"] == "CRS-059"
        assert data.maker_stock_source("sendcutsend")["fetched"] == "2026-01-02"
        lim = data.sheet_limits("SendCutSend Acrylic", 3.1, "sendcutsend")
        assert lim["gauge"]["id"] == "ACR-118" and not lim["bendable"]
        assert lim["gauge"]["tol"] == [0.1524, 0.0762]
        assert lim["min_hole"] == 1.524 and lim["hole_to_edge"] == 2.032
        assert lim["max_blank"] == (762.0, 635.0)
        assert not data.sheet_limits("SendCutSend Acrylic", 2.9, "sendcutsend")["gauge"]
        assert data.sheet_limits("SendCutSend Black Acrylic", 2.9972, "sendcutsend")["gauge"]["id"] == "ACR-BK-118"
        pom = data.sheet_limits("Delrin", 5.08, "sendcutsend")["gauge"]
        assert pom["id"] == "POM-200" and pom["tap"] and pom["countersink"] and not pom["bend"]
        assert "ALU-BLOCK" not in text  # billet must not become a sheet row
    finally:
        monkeypatch.undo()
        data.clear_caches()
    assert data.maker_stock_source("sendcutsend").get("missing")


def test_stock_refresh_never_reaches_a_maker_in_tests(tmp_path, monkeypatch):
    from gusset.makers import stock

    monkeypatch.setenv("GUSSET_MAKER_DATA", str(tmp_path))
    monkeypatch.delenv(stock.http.ORIGIN_ENV, raising=False)
    for maker in ("oshcut", "rmfg", "sendcutsend"):
        with pytest.raises(stock.Offline, match="network access is off"):
            stock.refresh(maker)
        assert stock.status(maker)["state"] == "not downloaded" and "network access is off" in stock.status(maker)["error"]


def test_homegrown_shop(tmp_path, monkeypatch):
    machines = resolve([{"id": "mill", "template": "tormach_pcnc_1100", "name": "My Tormach"},
                        {"id": "lathe", "template": "jet_ghb_1340a", "swing": 300.0}], "test")
    assert machines[0]["travel"] == [457.2, 241.3, 412.75] and machines[0]["name"] == "My Tormach"
    assert machines[1]["swing"] == 300.0 and machines[1]["between_centers"] == 1016.0
    with pytest.raises(MakerError, match="unknown"):
        resolve([{"template": "nope"}], "test")
    with pytest.raises(MakerError, match="twice"):
        resolve([{"id": "a", "template": "prusa_mk4"}, {"id": "a", "template": "bambu_x1"}], "test")
    path = save_shop([{"id": "voron", "template": "voron_2_4_350"}], tmp_path / "homegrown.toml")
    shop = load_shop(path)
    assert shop["source"] == "user" and shop["machines"][0]["volume"] == [350.0, 350.0, 340.0]


def test_project_shop_replaces_the_user_shop(tmp_path):
    (tmp_path / "gusset.toml").write_text('[project]\nname = "x"\n\n[[homegrown.machine]]\nid = "b"\n'
                                          'template = "bridgeport_series_i"\n', encoding="utf-8")
    data.set_project(tmp_path)
    try:
        hg = registry.get("homegrown")
        assert [m["id"] for m in hg.machines()] == ["b"] and hg.shop()["source"] == "project"
        assert hg.printer("FDM") is None
    finally:
        data.set_project(None)
    assert registry.get("homegrown").printer("FDM")["id"] == "homegrown:printer"  # the test shop again


def test_project_maker_settings():
    s = parse_makers({"makers": {"allowed": ["oshcut", "homegrown"], "default": {"sheet_metal": "oshcut"},
                                 "ship_to": "us"}})
    assert s == {"allowed": ["oshcut", "homegrown"], "default": {"sheet_metal": "oshcut"}, "ship_to": "US"}
    assert parse_makers({"makers": {"default": "rmfg"}})["default"] == {"sheet_metal": "rmfg", "tube": "rmfg"}
    with pytest.raises(ProjectError, match="not a maker"):
        parse_makers({"makers": {"default": "acme"}})
    with pytest.raises(ProjectError, match="does not make printed"):
        parse_makers({"makers": {"default": {"printed": "oshcut"}}})
    with pytest.raises(ProjectError, match="unknown"):
        parse_makers({"homegrown": {"machine": [{"template": "nope"}]}})


@pytest.mark.parametrize("src, want", [
    ('PART = made(by="oshcut", process=SheetMetal(material="5052", thickness=1))\n',
     'PART = made(by="rmfg", process=SheetMetal(material="5052", thickness=1))\n'),
    ("PART = made(process=SheetMetal(material='5052', thickness=1))\n",
     "PART = made(by=\"rmfg\", process=SheetMetal(material='5052', thickness=1))\n"),
    ('"""Doc: Ø5 holes."""\nPART = made(\n    by="jlccnc", process=SheetMetal(material="5052", thickness=1),\n'
     '    description="x",\n)\n',
     '"""Doc: Ø5 holes."""\nPART = made(\n    by="rmfg", process=SheetMetal(material="5052", thickness=1),\n'
     '    description="x",\n)\n'),
])
def test_set_maker_source(src, want):
    assert set_maker_source(src, "rmfg") == want

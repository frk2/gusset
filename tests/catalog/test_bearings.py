"""Gusset's ISO 15 deep groove bearings (data/catalog.toml [bearing_iso15]): every size builds as
one valid solid with the standard's envelope, the replaced bd_warehouse sizes stay resolvable for
existing components, and search prefers the bearing type a designation names."""

from __future__ import annotations

import json

import pytest

from gusset.catalog.generators import DeepGrooveBearing
from gusset.catalog.index import all_entries, catalog_data, entries, entry
from gusset.catalog.search import search

# ISO 15 boundary dimensions d x D x B (mm), checked against the standard's tables by hand
ISO15_SPOT = {"6205": (25, 52, 15), "608": (8, 22, 7), "6000": (10, 26, 8), "6001": (12, 28, 8),
              "6203": (17, 40, 12), "6310": (50, 110, 27), "6810": (50, 65, 7), "6904": (20, 37, 9),
              "623": (3, 10, 4), "6304": (20, 52, 15)}
SERIES = {"60x", "62x", "63x", "60", "62", "63", "68", "69"}


def _bore(part) -> float:
    from build123d import GeomType

    return min(f.radius for f in part.faces().filter_by(GeomType.CYLINDER)) * 2


def test_table_covers_the_series_up_to_50_mm():
    iso = catalog_data()["bearing_iso15"]["series"]
    assert set(iso) == SERIES
    for series in ("60", "62", "63", "68", "69"):
        bores = [row[0] for row in iso[series].values()]
        assert bores[0] == 10 and max(bores) == 50 and len(bores) == 11, series
    fam = [e for e in entries() if e.family == "deep_groove"]
    assert len(fam) == sum(len(r) for r in iso.values()) == 70
    for e in fam:
        assert e.variable["seal"] == ["2RS", "2Z", "open"] and e.order_search() == f"{e.size}-2RS bearing"
        assert e.specs["standard"] == "ISO 15"


@pytest.mark.parametrize("designation", sorted(ISO15_SPOT))
def test_iso15_dimensions(designation):
    d, D, B = ISO15_SPOT[designation]
    e = entry("deep_groove", designation)
    assert (e.specs["bore"], e.specs["od"], e.specs["width"]) == (d, D, B)
    part = DeepGrooveBearing(designation, "2RS")
    bb = part.bounding_box()
    assert bb.size.X == pytest.approx(D, abs=1e-6) and bb.size.Y == pytest.approx(D, abs=1e-6)
    assert bb.size.Z == pytest.approx(B, abs=1e-6) and bb.min.Z == pytest.approx(0, abs=1e-9)
    assert _bore(part) == pytest.approx(d, abs=1e-6)
    assert f"{d} mm bore, {D} mm OD, {B} mm wide" in e.description({"seal": "2RS"})


def test_every_size_builds_as_one_valid_solid(evidence_dir):
    built = {}
    for e in entries():
        if e.family != "deep_groove":
            continue
        part = DeepGrooveBearing(e.size, "2RS")
        assert len(part.solids()) == 1 and part.is_valid, e.size
        assert {"bore", "outer", "bottom", "top", "center"} <= set(part.frames)
        built[e.size] = round(part.volume, 1)
    for designation in ("623", "6205", "6810", "6310"):  # the open bearing's balls bridge the rings
        for seal in ("2Z", "open"):
            part = DeepGrooveBearing(designation, seal)
            assert len(part.solids()) == 1 and part.is_valid, (designation, seal)
    (evidence_dir / "catalog-bearings-iso15.json").write_text(json.dumps(built, indent=1), encoding="utf-8")


def test_component_toml_passes_the_seal_to_the_generator():
    e = entry("deep_groove", "6205")
    text = e.component_toml({"seal": "2Z"})
    assert 'generator = "gusset.catalog.generators.DeepGrooveBearing"' in text
    assert 'params = { seal = "2Z" }' in text and 'family = "deep_groove"' in text
    assert 'search = "6205-2Z bearing"' in text


def test_replaced_bd_warehouse_sizes_stay_resolvable():
    hidden = {e.extra.get("base") for e in all_entries() if e.hidden}
    assert {"608", "6000", "6200", "6300", "61800", "61900"} <= hidden
    assert entry("bearing_deep_groove/M10-26-8").hidden  # existing components keep working
    assert not any(e.family == "bearing_deep_groove" and e.extra.get("base") == "6000" for e in entries())
    assert any(e.family == "bearing_deep_groove" and e.extra.get("base") == "618/4" for e in entries())


@pytest.mark.parametrize("query,family,title", [
    ("6205", "deep_groove", "6205-2RS"),
    ("put a 6205 bearing in this bore", "deep_groove", "6205-2RS"),
    ("6001 bearing 12 mm bore", "deep_groove", "6001-2RS"),
    ("7201", "bearing_angular", "7201 BECBP"),
    ("7203 bearing", "bearing_angular", "7203 BECBM"),
    ("6305 open", "deep_groove", "6305"),
])
def test_designation_names_the_bearing_type(query, family, title):
    top = search(query, limit=3)[0]
    assert (top["family"], top["title"]) == (family, title), top
    assert not top.get("unmatched"), top

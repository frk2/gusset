"""Materials and stock: Gusset's data, the OSH Cut catalog and a project's materials.toml."""

import pytest

from gusset.processes import data
from gusset.provenance import ProvenanceError


@pytest.fixture(autouse=True)
def no_project():
    data.set_project(None)
    yield
    data.set_project(None)


def test_oshcut_catalog_is_loaded_in_mm():
    doc = data.load("stock_oshcut")
    assert doc["source"]["vendor"] == "OSH Cut"
    sheets = sum(len(m.get("sheet", [])) for m in doc["material"].values())
    tubes = sum(len(m.get("tube", [])) for m in doc["material"].values())
    assert sheets > 200 and tubes > 300
    al = doc["material"]["Aluminum 5052 H32"]
    g = next(r for r in al["sheet"] if r["label"] == '0.125" (1/8")')
    assert g["t"] == pytest.approx(3.175) and g["bend"] is True and g["k"] == 0.4
    shapes = {r["shape"] for m in doc["material"].values() for r in m.get("tube", [])}
    assert shapes == {"round", "square", "rectangular"}
    bendable = [r for m in doc["material"].values() for r in m.get("tube", []) if r.get("bends")]
    assert bendable and all(r["shape"] == "round" for r in bendable)


@pytest.mark.parametrize("name, canonical", [
    ("5052", "5052-H32"), ("5052-H32", "5052-H32"), ("AL-5052", "Aluminum 5052 H32"),
    ("chromoly", "4130 steel"), ("304", "304 stainless"), ("A500", "A500 steel"),
    ("Steel, AR500", "Steel, AR500"), ("6063 T52", "6063-T52"), ("PLA", "PLA"),
])
def test_names_aliases_codes_and_alloys_resolve(name, canonical):
    assert data.material(name)[0] == canonical


def test_gusset_material_gets_its_vendor_stock():
    _, info = data.material("304 stainless")
    sources = {r["stock"] for r in info["sheet"]} | {r["stock"] for r in info["tube"]}
    assert "Stainless Steel 304, #2B finish" in sources and "Stainless Steel 304, ornamental" in sources
    assert {"sheet_metal", "tube"} <= set(info["processes"])
    for name in data.known_materials():
        info = data.material(name)[1]
        assert not info["tube"] or "tube" in info["processes"], name
        assert not info["sheet"] or "sheet_metal" in info["processes"], name


def test_sheet_thickness_matches_a_gauge_within_its_tolerance():
    lim = data.sheet_limits("5052-H32", 2.0)  # 0.080" = 2.032 +/- 0.178
    assert lim["gauge"]["label"] == '0.08"'
    assert lim["min_radius"] == pytest.approx(2.1336) and lim["k_factor"] == 0.4
    assert lim["min_flange"] == pytest.approx(8.89) and lim["bendable"]
    assert data.sheet_limits("5052-H32", 1.85)["gauge"] is None
    assert not data.sheet_limits("Steel, AR500", 6.35)["bendable"]
    generic = data.sheet_limits("Unobtainium", 2.0)
    assert generic["gauge"] is None and generic["min_radius"] == 2.0 and generic["k_factor"] == 0.44


def test_tube_stock_lookup():
    row = data.tube_stock("4130", "round", 25.4, 1.651)["row"]
    assert row["label"] == '1" OD x 0.065" wall' and row["bends"][0]["radius"] == pytest.approx(76.2)
    rect = data.tube_stock("A500", "rectangular", (50.8, 76.2), 3.048)["row"]  # either way round
    assert rect is not None and rect["size"] == [76.2, 50.8]
    assert data.tube_stock("4130", "round", 25.4, 1.5)["row"] is None


PROJECT = """
[material."Ti 6Al-4V"]
family = "titanium"
processes = ["machined"]
aliases = ["ti64"]
sheet = [{ t = 1.0, radius = 3.0, k = 0.45, flange = 8.0 }]
tube = [{ shape = "round", size = [19.05], wall = 0.889, bends = [{ radius = 57.15, min_straight = 40.0 }] }]

[material."4130 steel"]
tube = [{ shape = "square", size = [25.4, 25.4], wall = 1.651 }]
bars = [11.0]
"""


def test_project_materials_add_and_extend(tmp_path):
    (tmp_path / "materials.toml").write_text(PROJECT, encoding="utf-8")
    data.set_project(tmp_path)
    name, ti = data.material("ti64")
    assert name == "Ti 6Al-4V" and ti["project"] and set(ti["processes"]) == {"machined", "sheet_metal", "tube"}
    lim = data.sheet_limits("Ti 6Al-4V", 1.0)
    assert lim["gauge"]["stock"] == "project" and lim["min_radius"] == 3.0 and lim["k_factor"] == 0.45
    assert data.tube_stock("ti64", "round", 19.05, 0.889)["row"]["bends"][0]["radius"] == 57.15
    # an existing material keeps its OSH Cut stock and gains the project's
    assert data.tube_stock("chromoly", "square", 25.4, 1.651)["row"]["stock"] == "project"
    assert data.tube_stock("chromoly", "round", 25.4, 1.651)["row"] is not None
    assert data.is_stock_bar(11.0, "4130 steel") and not data.is_stock_bar(11.0)
    data.set_project(None)
    assert data.material("ti64")[0] is None


@pytest.mark.parametrize("text, match", [
    ('[material."X"]\ncolour = "red"', "unknown key"),
    ('[material."X"]\nsheet = [{ radius = 2 }]', "needs t"),
    ('[material."X"]\ntube = [{ shape = "hex", size = [10], wall = 1 }]', "shape must be"),
    ('[material."X"]\ntube = [{ shape = "round", size = [10, 20], wall = 1 }]', r"size must be \[od\]"),
    ('[material."X"]\nprocesses = ["welded"]', "processes must be"),
    ('[stock]\nx = 1', "unknown table"),
    ('[material."X"\n', "materials.toml"),
])
def test_invalid_project_materials_are_errors(tmp_path, text, match):
    (tmp_path / "materials.toml").write_text(text, encoding="utf-8")
    data.set_project(tmp_path)
    with pytest.raises(ProvenanceError, match=match):
        data.material("anything")


def test_dump_round_trips(tmp_path):
    import tomllib

    mats = data.validate_materials(tomllib.loads(PROJECT))
    text = data.dump_materials(mats)
    assert data.validate_materials(tomllib.loads(text)) == mats

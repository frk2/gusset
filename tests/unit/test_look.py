"""Viewer finishes (data/appearance.toml) and the studio environment, without OpenGL."""

import pytest

from gusset.app import look
from gusset.catalog.index import families
from gusset.processes import data


@pytest.mark.parametrize(("provenance", "expected"), [
    ({"kind": "made", "material": "5052-H32"}, "aluminum"),
    ({"kind": "made", "material": "6061"}, "aluminum"),  # an alias
    ({"kind": "made", "material": "303 stainless"}, "stainless"),
    ({"kind": "made", "material": "1018"}, "steel"),
    ({"kind": "made", "material": "C360"}, "brass"),
    ({"kind": "made", "material": "PETG"}, "plastic"),
    ({"kind": "made", "material": "Delrin"}, "delrin"),  # a material over its family
    ({"kind": "made", "material": "unobtainium"}, "steel"),  # the default
    ({"kind": "bought", "library": {"family": "shcs"}}, "black_oxide"),  # by category (screw)
    ({"kind": "bought", "library": {"family": "heat_set"}}, "brass"),  # a family over its category
    ({"kind": "bought", "library": {"family": "t_slot"}}, "anodized"),
    ({"kind": "bought", "library": {"family": "nema_stepper"}}, "black_paint"),
    ({"kind": "bought", "library": {"family": "bearing_deep_groove"}}, "polished_steel"),
    # no family id: the family is found from the generator
    ({"kind": "bought", "library": {"generator": "bd_warehouse.fastener.SocketHeadCapScrew",
                                    "params": {"fastener_type": "iso4762", "length": 12}}}, "black_oxide"),
    ({"kind": "bought", "vendor": "own"}, "steel"),  # an imported STEP
    ({"kind": "mock", "becomes": "machined"}, "mock"),  # a mock part: its own see-through look
    ({}, "steel"),
])
def test_finish_for_provenance(provenance, expected):
    assert look.finish_name(provenance) == expected


def test_appearance_data_is_consistent():
    doc = data.load("appearance")
    fins = doc["finish"]
    for name, spec in fins.items():
        assert len(spec["color"]) == 3 and all(0 <= c <= 1 for c in spec["color"]), name
        assert 0 <= spec["metallic"] <= 1 and 0 <= spec["roughness"] <= 1, name
    assert 0 < fins[doc["mock"]]["transparency"] < 1
    named = [doc["default"], doc["mock"], *doc["family"].values(), *doc["material"].values(), *doc["catalog"].values()]
    assert set(named) <= set(fins), set(named) - set(fins)
    # every material family has a finish, and the material overrides name real materials
    assert {m["family"] for m in data.load("materials")["material"].values()} <= set(doc["family"])
    assert all(data.material(m)[0] == m for m in doc["material"])
    # catalog keys are real family ids or categories, and every category has a finish
    fams = families()
    categories = {f["category"] for f in fams.values()}
    assert set(doc["catalog"]) <= set(fams) | categories, set(doc["catalog"]) - set(fams) - categories
    assert categories <= set(doc["catalog"]), categories - set(doc["catalog"])


def test_material_carries_pbr_and_phong():
    spec = look.finishes()["aluminum"]
    m = look.material(spec)
    pbr = m.PBRMaterial()
    assert pbr.Metallic() == pytest.approx(spec["metallic"])
    assert pbr.Roughness() == pytest.approx(spec["roughness"], abs=0.01)
    assert m.SpecularColor().Red() > 0.5  # a metal's Phong highlight takes its own colour


def test_studio_environment():
    """The packed cubemap is 6 faces in a row; overhead is brighter than the floor (Z up)."""
    import numpy as np

    img = look.studio_image(32)
    assert (img.width(), img.height()) == (6 * 32, 32)
    up = look._studio(np.array([[0.0, 0.0, 1.0]]))[0]
    down = look._studio(np.array([[0.0, 0.0, -1.0]]))[0]
    side = look._studio(np.array([[0.0, -1.0, 0.0]]))[0]
    assert up.mean() > side.mean() > down.mean()
    # the +Z world direction lands on GL's +Y face (index 2), the floor on -Y (index 3)
    assert img.pixelColor(2 * 32 + 16, 16).value() > img.pixelColor(3 * 32 + 16, 16).value()

"""Viewer finishes (data/appearance.toml), edges and the studio environment, without OpenGL."""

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
    ({"kind": "made", "process": "cast", "material": "A356"}, "cast_aluminum"),  # a casting is matte
    ({"kind": "made", "process": "cast", "material": "17-4"}, "cast_steel"),
    ({"kind": "made", "process": "machined", "material": "316 stainless"}, "stainless"),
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
    named = [doc["default"], doc["mock"], *doc["family"].values(), *doc["material"].values(), *doc["catalog"].values(),
             *(f for by_family in doc["process"].values() for f in by_family.values())]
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
    """The packed cubemap is 6 square faces in a row: bright overhead, a mid-grey floor (never black, so a side face
    reflects grey), brighter towards the front left, and smooth: no softbox or wall edge to sweep across a part."""
    import numpy as np
    from PySide6.QtGui import QImage

    img = QImage(str(look.environment_path()))
    assert not img.isNull()
    n = img.height()
    assert img.width() == 6 * n
    lin = look.studio()
    lum = lin.mean(axis=-1)
    up, down = lum[:, 2 * n:3 * n], lum[:, 3 * n:4 * n]  # world +Z is GL's +Y face (index 2), -Z is index 3
    assert up.mean() > 0.9 and up.mean() > down.mean() + 0.5
    assert 0.25 < down.mean() < 0.45
    # at the horizon, world -Y (GL's -X face, index 1: in front of the iso camera) is brighter than world +Y (index 0)
    assert lum[n // 2, n + n // 2] > lum[n // 2, n // 2] + 0.15
    for face in range(6):  # smooth: neighbouring texels differ by little anywhere on a face
        tile = lum[:, face * n:(face + 1) * n]
        assert np.abs(np.diff(tile, axis=0)).max() < 0.05 and np.abs(np.diff(tile, axis=1)).max() < 0.05


def test_edge_colour_by_finish():
    """Edges trace in the theme's colour, and in its lighter one on a near-black finish where dark lines would vanish."""
    fins = look.finishes()
    assert look.edge_color(fins["steel"]) == look.CURRENT.edge
    assert look.edge_color(fins["aluminum"]) == look.CURRENT.edge
    for name in ("black_oxide", "black_paint"):
        assert look.edge_color(fins[name]) == look.CURRENT.edge_on_dark, name


def test_body_edges_outline_only_on_a_gpu():
    """``body_edges`` always traces edges; the outline (silhouette) comes only on "high" and never on a see-through
    body, and only on the body's own shading aspect."""
    from OCP.AIS import AIS_Shape
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox

    def body(tier, spec):
        ais = AIS_Shape(BRepPrimAPI_MakeBox(10, 10, 10).Shape())
        ais.SetMaterial(look.material(spec))
        look.body_edges(ais.Attributes(), spec, tier)
        return ais.Attributes()

    fins = look.finishes()
    high = body("high", fins["steel"])
    assert high.FaceBoundaryDraw() and high.FaceBoundaryAspect().Aspect().Width() == pytest.approx(look.EDGE_WIDTH)
    assert high.ShadingAspect().Aspect().ToDrawSilhouette()
    assert not body("low", fins["steel"]).ShadingAspect().Aspect().ToDrawSilhouette()
    assert not body("high", fins["mock"]).ShadingAspect().Aspect().ToDrawSilhouette()


def test_metals_are_a_little_matte():
    """Bare and plated metals are rough enough that a tube reads as one even surface, not a mirror of the studio."""
    fins = look.finishes()
    for name in ("steel", "stainless", "zinc", "black_oxide", "aluminum", "anodized"):
        assert fins[name]["roughness"] >= 0.36, name
    assert fins["polished_steel"]["roughness"] < fins["steel"]["roughness"]  # ground races and shafts stay brighter


def test_quality_tier(monkeypatch):
    """A hardware GPU gets "high", software OpenGL or an unknown device "low"; the environment overrides both."""
    monkeypatch.delenv("GUSSET_VIEW_QUALITY", raising=False)
    monkeypatch.setattr(look, "gl_device", lambda view: "nvidia rtx 2000 ada generation/pcie/sse2 nvidia corporation")
    assert look.quality(None) == "high"
    monkeypatch.setattr(look, "gl_device", lambda view: "llvmpipe (llvm 21.1.8, 256 bits) mesa")
    assert look.quality(None) == "low"
    monkeypatch.setattr(look, "gl_device", lambda view: " ")
    assert look.quality(None) == "low"
    monkeypatch.setenv("GUSSET_VIEW_QUALITY", "high")
    assert look.quality(None) == "high"


def test_ground_texture_fades_out():
    """The ground disc is opaque in the middle and fully transparent at its rim and corners."""
    from PySide6.QtGui import QImage

    img = QImage(str(look.ground_texture()))
    n = img.width()
    assert img.pixelColor(n // 2, n // 2).alpha() == 255
    assert img.pixelColor(n - 1, n // 2).alpha() == 0
    assert img.pixelColor(0, 0).alpha() == 0


def test_material_emission():
    m = look.material({"color": [0.5, 0.5, 0.5], "metallic": 0.0, "roughness": 0.9, "emission": 0.4})
    assert m.PBRMaterial().Emission().x() == pytest.approx(0.4)


def test_textures_are_kept_in_the_cache_folder(tmp_path, monkeypatch):
    """The studio and the ground's ramp are made once (numpy and a PNG: a sixth of a second on the UI thread as the
    window opened) and kept in Gusset's cache folder under what they are made from: a later start reads the file."""
    from PySide6.QtGui import QImage

    monkeypatch.setenv("GUSSET_CACHE", str(tmp_path))
    look.environment_path.cache_clear()
    look.ground_texture.cache_clear()
    try:
        studio, ground = look.environment_path(), look.ground_texture()
        assert studio.parent == ground.parent == tmp_path / "look"
        assert not QImage(str(studio)).isNull() and not QImage(str(ground)).isNull()
        made = {p: p.stat().st_mtime_ns for p in (studio, ground)}
        look.environment_path.cache_clear()
        look.ground_texture.cache_clear()
        assert look.environment_path() == studio and look.ground_texture() == ground  # as a later start finds them
        assert {p: p.stat().st_mtime_ns for p in (studio, ground)} == made  # read, not written again
        assert sorted(p.name for p in (tmp_path / "look").iterdir()) == sorted([studio.name, ground.name])
        # another studio (one of its numbers changed) is another file
        monkeypatch.setattr(look, "ENV_SIDE", look.ENV_SIDE + 0.01)
        look.environment_path.cache_clear()
        assert look.environment_path() not in (studio, ground)
    finally:
        look.environment_path.cache_clear()
        look.ground_texture.cache_clear()

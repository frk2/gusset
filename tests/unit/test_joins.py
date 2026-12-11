"""How a rigid joint is held (assembly/joins.py): categories, exemptions, suggestions and tool input."""

import pytest

from gusset.assembly import joins

SCREW = {"kind": "bought", "library": {"generator": "bd_warehouse.fastener.SocketHeadCapScrew", "size": "M5-0.8"}}
NUT = {"kind": "bought", "library": {"family": "hex_nut", "generator": "bd_warehouse.fastener.HexNut"}}
BEARING = {"kind": "bought", "library": {"family": "deep_groove"}}
COUPLER = {"kind": "bought", "library": {"family": "flexible_coupler"}}
PLATE = {"kind": "made", "description": "bearing plate"}
MOCK = {"kind": "mock", "description": "a pump"}


@pytest.mark.parametrize("prov, cat", [
    (SCREW, "screw"),  # no family: found from its generator
    (NUT, "nut"), (BEARING, "bearing"), (COUPLER, "coupler"),
    (PLATE, None),  # a made part is never a catalog category, whatever its description says
    ({"kind": "bought", "description": "Flanged Bushing"}, "bushing"),  # a vendor STEP: by its description
    ({"kind": "bought", "description": "Ball bearing with snap ring groove"}, "bearing"),  # its first phrase
    ({"kind": "bought", "description": "Shaft couplings, 5 to 8 mm"}, "coupler"),  # a word from joins.toml
    ({"kind": "bought", "description": "2020 rail end cap"}, None),
])
def test_category(prov, cat):
    assert joins.category(prov) == cat


def test_exempt_and_suggest():
    assert joins.exempt(SCREW, NUT) == "hardware" and joins.exempt(PLATE, MOCK) == "mock"
    assert joins.exempt(PLATE, BEARING) is None
    assert joins.suggest(PLATE, BEARING)["kind"] == "pressed"
    assert joins.suggest(PLATE, COUPLER, ("shaft", "coupler")) | {"why": ""} == {
        "kind": "clamped", "clamps": ["coupler"], "why": ""}
    assert joins.suggest(PLATE, PLATE)["kind"] == "fastened"


def test_normalize_tool_input():
    assert joins.normalize(None) is None
    assert joins.normalize("pressed") == {"kind": "pressed"}
    assert joins.normalize({"kind": "fastened", "screws": "screw_1"}) == {"kind": "fastened", "screws": ["screw_1"]}
    assert joins.normalize({"kind": "clamped", "by": ["a", "a", "b"]}) == {"kind": "clamped", "clamps": ["a", "b"]}
    with pytest.raises(ValueError, match="join must be one of fastened, clamped, welded, pressed"):
        joins.normalize("glued")
    with pytest.raises(ValueError, match="needs the weld's edge"):
        joins.normalize("welded")


@pytest.mark.parametrize("description, cat", [
    ("Sleeve bearing 8mm", "bushing"), ("Snap ring for 8 mm shaft", "retaining_ring"), ("Hex Nuts M5", "nut"),
    ("Washer-faced bracket", None)])
def test_category_from_the_head_noun(description, cat):
    assert joins.category({"kind": "bought", "description": description}) == cat


def test_a_pressed_join_names_its_fit():
    from gusset.assembly import source
    from gusset.assembly.model import AssemblyError, pressed

    assert joins.normalize({"kind": "pressed", "fit": "H7/s7"}) == {"kind": "pressed", "fit": "H7/s7"}
    with pytest.raises(ValueError):
        joins.normalize({"kind": "pressed", "fit": "H7/Z9"})
    assert pressed(fit="H7/p6").fit == "H7/p6" and pressed().fit is None
    with pytest.raises(AssemblyError):
        pressed(fit="seven")
    code = source.join_code({"kind": "pressed", "fit": "H7/s7"})
    assert code == 'pressed(fit="H7/s7")'
    stmt = source.statements(f'ASSEMBLY.rigid("j", frame("a", "s"), frame("b", "s"), join={code})\n')[0]
    assert source.join_of(stmt) == {"kind": "pressed", "fit": "H7/s7"}

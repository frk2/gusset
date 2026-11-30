import pytest

from gusset import Machined, Printed, ProvenanceError, SheetMetal, Tube, Turned, made
from gusset.provenance import parse_bought


def test_made_parts_carry_process_tag():
    assert made(by="oshcut", process=SheetMetal(material="5052-H32", thickness=1.5)).tag == "SHEET"
    assert made(by="jlccnc", process=Machined(material="6061-T6")).tag == "MACHINED"
    assert made(by="homegrown", process=Turned(material="303", bar_diameter=12)).tag == "TURNED"
    assert made(by="homegrown", process=Printed(material="PETG")).tag == "PRINTED"
    assert made(by="oshcut", process=Tube(material="4130", profile="round", size=25.4, wall=1.651)).tag == "TUBE"
    assert made(by="oshcut", process=Tube(material="A500", profile="rectangular", size=(76.2, 50.8), wall=3.048)).tag == "TUBE"
    assert made(by="oshcut", process=Tube(material="Ti 6Al-4V", profile="custom")).tag == "TUBE"


def test_every_process_names_its_material():
    import dataclasses

    from gusset.provenance import PROCESSES

    for cls in PROCESSES.values():
        field = next(f for f in dataclasses.fields(cls) if f.name == "material")
        assert field.default is dataclasses.MISSING, f"{cls.__name__}.material must be required"


def test_made_to_dict_has_process_parameters():
    d = made(by="jlccnc", process=Machined(material="6061-T6", stock=(10, 20, 30)), description="x").to_dict()
    assert d == {
        "kind": "made", "description": "x", "process": "machined", "tag": "MACHINED",
        "material": "6061-T6", "stock": (10, 20, 30), "axes": 3, "min_tool_diameter": 3.0,
        "maker": "jlccnc", "maker_name": "JLCCNC", "maker_kind": "vendor",
    }


def test_made_requires_a_maker_that_makes_the_process():
    sheet = SheetMetal(material="5052-H32", thickness=1.6)
    with pytest.raises(ProvenanceError, match="made\\(by=...\\) is required"):
        made(process=sheet)
    with pytest.raises(ProvenanceError, match="no such maker"):
        made(by="acme", process=sheet)
    with pytest.raises(ProvenanceError, match="JLC3DP does not make sheet metal"):
        made(by="jlc3dp", process=sheet)
    with pytest.raises(ProvenanceError, match="does not make tube"):
        made(by="sendcutsend", process=Tube(material="4130", profile="round", size=25.4, wall=1.651))
    assert made(by="RMFG", process=sheet).maker == "rmfg"
    assert made(by="homegrown", process=sheet).maker == "homegrown"  # its machines are checked by DFM


def test_static_header_check_needs_a_maker():
    from gusset.project import check_part_source

    with pytest.raises(ProvenanceError, match="names no maker"):
        check_part_source("PART = made(process=SheetMetal(material='5052', thickness=1))\nresult = 1\n")
    check_part_source("PART = made(by='oshcut', process=SheetMetal(material='5052', thickness=1))\nresult = 1\n")


@pytest.mark.parametrize(
    "process",
    [
        lambda: SheetMetal(material="5052", thickness=0),
        lambda: SheetMetal(material="", thickness=1),
        lambda: SheetMetal(material="5052", thickness=1, k_factor=1.5),
        lambda: Machined(material="6061", axes=7),
        lambda: Machined(material="6061", stock=(1, 2)),
        lambda: Turned(material="303", bar_diameter=-3),
        lambda: Printed(material="PLA", technology="laser"),
        lambda: Printed(material="PLA", infill=2),
        lambda: Tube(material="4130", profile="hex", size=25, wall=1),
        lambda: Tube(material="4130", profile="round", size=25.4),
        lambda: Tube(material="4130", profile="round", size=25.4, wall=13),
        lambda: Tube(material="4130", profile="rectangular", size=50, wall=2),
        lambda: Tube(material="", profile="round", size=25.4, wall=1.651),
    ],
)
def test_invalid_process_parameters_are_errors(process):
    with pytest.raises(ProvenanceError):
        made(by="homegrown", process=process())


def test_made_requires_a_process():
    with pytest.raises(ProvenanceError):
        made(process="machined")  # type: ignore[arg-type]


LIB = {
    "source": {"kind": "bought", "vendor": "library", "description": "bearing", "cad_origin": "parametric"},
    "library": {"generator": "bd_warehouse.bearing.SingleRowDeepGrooveBallBearing", "size": "M10-26-8",
                "order_as": {"vendor": "mcmaster", "search": "6000-2RS"}},
}


def test_library_component():
    src = parse_bought(LIB)
    assert src.tag == "BOUGHT" and src.library.size == "M10-26-8"
    assert "6000-2RS" in src.label


def test_mcmaster_component_needs_part_number_and_a_vendor_origin():
    base = {"kind": "bought", "vendor": "mcmaster", "description": "bearing", "cad_origin": "user_download"}
    with pytest.raises(ProvenanceError, match="part_number"):
        parse_bought({"source": base})
    ok = parse_bought({"source": {**base, "part_number": "5972K91", "url": "https://www.mcmaster.com/5972K91/"}})
    assert ok.label == "mcmaster 5972K91"
    with pytest.raises(ProvenanceError, match="download or McMaster's API"):
        parse_bought({"source": {**base, "part_number": "5972K91", "cad_origin": "user_step"}})
    for origin in ("in_app_download", "vendor_api"):
        assert parse_bought({"source": {**base, "part_number": "5972K91", "cad_origin": origin}}).cad_origin == origin


@pytest.mark.parametrize(
    "mutate, match",
    [
        (lambda d: d.pop("source"), "missing \\[source\\]"),
        (lambda d: d["source"].update(kind="made"), "kind"),
        (lambda d: d["source"].update(vendor=""), "vendor"),
        (lambda d: d["source"].pop("description"), "description"),
        (lambda d: d["source"].update(cad_origin="scraped"), "cad_origin"),
        (lambda d: d["source"].update(url="ftp://x"), "url"),
        (lambda d: d["source"].update(retrieved="yesterday"), "retrieved"),
        (lambda d: d.pop("library"), "\\[library\\]"),
        (lambda d: d["library"].update(generator="os.system"), "generator"),
        (lambda d: d["source"].update(cad_origin="user_step"), "parametric"),
    ],
)
def test_invalid_bought_provenance(mutate, match):
    import copy

    data = copy.deepcopy(LIB)
    mutate(data)
    with pytest.raises(ProvenanceError, match=match):
        parse_bought(data)

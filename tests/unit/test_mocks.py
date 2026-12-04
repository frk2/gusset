"""Mock parts without the kernel: the mock() header, the static check, the BOM, validate --strict and the
agent's tools and prompt."""

import pytest

from gusset import MockPart, ProvenanceError, mock
from gusset.project import check_part_source, part_header_kind
from tests.conftest import REPO

MOCK_DEMO = REPO / "examples" / "mock_demo"

MOCK_FILE = '''from build123d import *
from gusset import mock

PART = mock("Distance sensor, about 20 x 12 x 10 mm", becomes="bought", mass=0.01)
result = Box(20, 12, 10)
FRAMES = {"mount": Location((0, 0, 0))}
'''


def test_mock_header():
    m = mock("  Gear pump, 8 mm shaft  ", becomes="machined", mass=0.35)
    assert isinstance(m, MockPart) and m.tag == "MOCK"
    assert m.to_dict() == {"kind": "mock", "tag": "MOCK", "description": "Gear pump, 8 mm shaft",
                           "becomes": "machined", "mass": 0.35}
    assert mock("a bracket").becomes == "either" and "mass" not in mock("a bracket").to_dict()
    with pytest.raises(ProvenanceError, match="description"):
        mock("")
    with pytest.raises(ProvenanceError, match="becomes"):
        mock("a pump", becomes="forged")
    with pytest.raises(ProvenanceError, match="mass"):
        mock("a pump", mass=-1)
    # no maker: a mock is the one part without made(by=...)
    with pytest.raises(TypeError):
        mock("a pump", by="oshcut")  # type: ignore[call-arg]


def test_static_check_of_a_mock_file():
    check_part_source(MOCK_FILE, where="parts/sensor.py")  # no by=, plain build123d: fine
    assert part_header_kind(MOCK_FILE) == "mock"
    assert part_header_kind('from gusset import made\nPART = made(by="oshcut", process=None)\nresult = 1\n') == "made"
    assert part_header_kind("result = 1\n") is None and part_header_kind("def (:\n") is None
    with pytest.raises(ProvenanceError, match="attach point"):
        check_part_source(MOCK_FILE.replace('FRAMES = {"mount": Location((0, 0, 0))}\n', ""), where="parts/s.py")
    with pytest.raises(ProvenanceError, match="before any geometry"):
        check_part_source("from build123d import *\nfrom gusset import mock\nb = Box(1, 1, 1)\n"
                          "PART = mock('x')\nresult = b\nFRAMES = {}\n", where="parts/s.py")
    with pytest.raises(ProvenanceError, match="mock"):  # the missing-header message names the mock form too
        check_part_source("result = 1\n", where="parts/s.py")


def test_bom_lists_mocks_as_to_be_decided():
    from gusset.assembly import bom

    asm = {"instances": [
        {"name": "plate", "source": "plate", "kind": "part",
         "provenance": {"kind": "made", "tag": "SHEET", "process": "sheet_metal", "material": "5052-H32",
                        "thickness": 2.0, "maker": "oshcut", "maker_name": "OSH Cut"}},
        {"name": "pump", "source": "pump", "kind": "part",
         "provenance": {"kind": "mock", "tag": "MOCK", "description": "Gear pump", "becomes": "bought", "mass": 0.35}},
        {"name": "lid", "source": "lid", "kind": "part",
         "provenance": {"kind": "mock", "tag": "MOCK", "description": "Lid", "becomes": "printed"}},
        {"name": "bearing", "source": "bearing_608", "kind": "component",
         "provenance": {"kind": "bought", "tag": "BOUGHT", "vendor": "library"}},
    ]}
    table = bom.rows(asm, sizes={"pump": [69.5, 40.0, 58.0]})
    assert [r["name"] for r in table] == ["plate", "bearing_608", "lid", "pump"]  # made, bought, then mocks
    pump = table[-1]
    assert pump["kind"] == "mock" and pump["tag"] == "MOCK" and not pump["maker"]
    assert pump["order_ref"] == "to be decided: bought part"
    assert pump["stock"] == "about 70 x 40 x 58 mm · 0.35 kg"
    assert table[2]["order_ref"] == "to be decided: made (3D printed)" and table[2]["process"] == "3D printed"
    md = bom.to_markdown(table)
    assert "mock · MOCK" in md and "2 part(s) not decided yet (mock): lid, pump" in md
    assert "no maker" not in md  # mocks are not made parts without a maker


def test_validate_lists_mocks_and_strict_fails_them():
    from gusset.validate import main, validate_project

    report = validate_project(MOCK_DEMO)
    assert report["ok"] and report["mocks"] == ["pump"], report
    pump = next(e for e in report["items"] if e["name"] == "pump")
    assert pump["tag"] == "MOCK" and "not decided" in pump["warning"]
    strict = validate_project(MOCK_DEMO, strict=True)
    assert not strict["ok"] and "--strict" in next(e for e in strict["items"] if e["name"] == "pump")["error"]
    assert main([str(MOCK_DEMO)]) == 0 and main([str(MOCK_DEMO), "--strict"]) == 1


def test_agent_has_the_mock_tools_and_rules():
    from gusset.agent.mcp_server import build_server
    from gusset.agent.prompt import SYSTEM_PROMPT, compose_message
    from gusset.app.controller import AGENT_TOOLS

    assert {"new_mock", "lock_mock", "mocks"} <= set(AGENT_TOOLS)
    class Backend:
        def call(self, tool, **args):
            return {}

    server = build_server(Backend())
    import asyncio

    names = {t.name for t in asyncio.run(server.list_tools())}
    assert {"new_mock", "lock_mock", "mocks"} <= names
    assert "MOCK PARTS" in SYSTEM_PROMPT and "new_mock(name, code, attach)" in SYSTEM_PROMPT
    assert "lock_mock(part, component" in SYSTEM_PROMPT
    msg = compose_message("a pump", [{"component": "plate", "topology": "face", "index": 4}], mock=True)
    assert msg.startswith("Mock: a pump") and "<gusset-selection>" in msg

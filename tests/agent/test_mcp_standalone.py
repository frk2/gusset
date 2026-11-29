"""The MCP server without the app (as an interactive Claude Code session would use it)."""

import asyncio
import sys

from tests.fake_claude import PLATE_CODE


def test_standalone_server_tools(demo_project):
    from mcp.client import Client
    from mcp.client.stdio import StdioServerParameters

    async def scenario():
        params = StdioServerParameters(
            command=sys.executable, args=["-m", "gusset.agent.mcp_server"], env={"GUSSET_PROJECT": str(demo_project)}
        )
        async with Client(params) as client:
            names = {t.name for t in (await client.list_tools()).tools}
            assert {"list_project", "get_selection", "read_part", "new_part", "edit_part", "regen", "render_view",
                    "dfm", "export", "materials", "define_material", "list_assembly", "joint_frames", "add_component",
                    "add_joint", "edit_joint", "set_joint_value", "remove", "fasten", "check_assembly",
                    "export_bom"} <= names
            listing = (await client.call_tool("list_project", {})).structured_content
            assert len(listing["parts"]) == 5 and all(p["ok"] for p in listing["parts"])
            made = (await client.call_tool("new_part", {"name": "plate", "code": PLATE_CODE})).structured_content
            assert made["part"]["provenance"]["tag"] == "MACHINED"
            assert made["part"]["dfm"]["errors"] == 0
            report = (await client.call_tool("dfm", {"part": "bracket"})).structured_content
            assert report["tag"] == "SHEET" and report["summary"]["errors"] == 0
            assert all(r["status"] in ("pass", "info") for r in report["rules"])
            exported = (await client.call_tool("export", {"part": "bracket", "kind": "dxf"})).structured_content
            assert exported["files"][0]["path"] == "exports/bracket-flat.dxf"
            tube = (await client.call_tool("dfm", {"part": "handle"})).structured_content
            assert tube["tag"] == "TUBE" and tube["summary"]["errors"] == 0
            assert {r["rule"] for r in tube["rules"]} >= {"tube.bend_tooling", "tube.bend_spacing"}
            bends = (await client.call_tool("export", {"part": "handle", "kind": "bends"})).structured_content
            assert [f["path"] for f in bends["files"]] == ["exports/handle-bends.csv", "exports/handle-bends.md"]
            mats = (await client.call_tool("materials", {"query": "chromoly", "process": "tube"})).structured_content
            assert mats["materials"][0]["name"] == "4130 steel" and mats["materials"][0]["tube"]
            bad_kind = await client.call_tool("export", {"part": "bracket", "kind": "3mf"})
            assert bad_kind.is_error
            sel = (await client.call_tool("get_selection", {})).structured_content
            assert sel["selection"] == []
            bad = await client.call_tool("edit_part", {"name": "plate", "find": "nothing-like-this", "replace": "x"})
            assert bad.is_error
            # assembly tools
            asm = (await client.call_tool("list_assembly", {})).structured_content
            assert asm["dof"] == 1 and len(asm["instances"]) == 7 and asm["summary"]["errors"] == 0
            frames = (await client.call_tool("joint_frames", {"component": "bearing"})).structured_content
            assert "bearing/frame/bore" in {f["ref"] for f in frames["frames"]}
            posed = (await client.call_tool("set_joint_value", {"name": "shaft_spin", "value": 45})).structured_content
            assert next(j for j in posed["joints"] if j["name"] == "shaft_spin")["values"]["angle"] == 45
            check = (await client.call_tool("check_assembly", {})).structured_content
            assert check["dof"] == 1 and check["motion_interference"] == [] and check["floating"] == []
            bom = (await client.call_tool("export_bom", {})).structured_content
            assert bom["components"] == 7 and [f["path"] for f in bom["files"]] == ["exports/bom.csv", "exports/bom.md"]
            refused = await client.call_tool("add_joint", {"type": "rigid", "a": "handle", "b": "base_plate"})
            assert refused.is_error and "not a component of the assembly" in refused.content[0].text

    asyncio.run(scenario())
    assert (demo_project / "parts" / "plate.py").is_file()

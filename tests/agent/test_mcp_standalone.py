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
                    "dfm", "export"} <= names
            listing = (await client.call_tool("list_project", {})).structured_content
            assert len(listing["parts"]) == 4 and all(p["ok"] for p in listing["parts"])
            made = (await client.call_tool("new_part", {"name": "plate", "code": PLATE_CODE})).structured_content
            assert made["part"]["provenance"]["tag"] == "MACHINED"
            assert made["part"]["dfm"]["errors"] == 0
            report = (await client.call_tool("dfm", {"part": "bracket"})).structured_content
            assert report["tag"] == "SHEET" and report["summary"]["errors"] == 0
            assert all(r["status"] in ("pass", "info") for r in report["rules"])
            exported = (await client.call_tool("export", {"part": "bracket", "kind": "dxf"})).structured_content
            assert exported["files"][0]["path"] == "exports/bracket-flat.dxf"
            bad_kind = await client.call_tool("export", {"part": "bracket", "kind": "3mf"})
            assert bad_kind.is_error
            sel = (await client.call_tool("get_selection", {})).structured_content
            assert sel["selection"] == []
            bad = await client.call_tool("edit_part", {"name": "plate", "find": "nothing-like-this", "replace": "x"})
            assert bad.is_error

    asyncio.run(scenario())
    assert (demo_project / "parts" / "plate.py").is_file()

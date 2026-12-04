"""The MCP server without the app (as an interactive Claude Code session would use it)."""

import asyncio
import os
import sys

from tests.fake_claude import PLATE_CODE


def test_standalone_server_tools(demo_project):
    from mcp.client import Client
    from mcp.client.stdio import StdioServerParameters

    async def scenario():
        params = StdioServerParameters(
            command=sys.executable, args=["-m", "gusset.agent.mcp_server"],
            env={"GUSSET_PROJECT": str(demo_project),  # and the tests' maker data (conftest), never the user's
                 **{k: os.environ[k] for k in ("GUSSET_MAKER_DATA", "GUSSET_NO_NETWORK", "GUSSET_STOCK_AUTO",
                                               "GUSSET_HOMEGROWN",
                                               # PR CI runs gusset from src/ (not installed): the server needs it too
                                               "PYTHONPATH") if k in os.environ}},
        )
        async with Client(params) as client:
            names = {t.name for t in (await client.list_tools()).tools}
            assert {"list_project", "get_selection", "read_part", "new_part", "edit_part", "regen", "render_view",
                    "dfm", "export", "materials", "define_material", "list_assembly", "joint_frames", "add_component",
                    "add_joint", "edit_joint", "set_joint_value", "remove", "fasten", "check_assembly",
                    "export_bom"} <= names
            listing = (await client.call_tool("list_project", {})).structured_content
            assert len(listing["parts"]) == 6 and all(p["ok"] for p in listing["parts"])
            vers = (await client.call_tool("versions", {"part": "bracket"})).structured_content
            assert [(v["v"], v["label"], v["state"]) for v in vers["versions"]] == [(1, "as opened", "current")]
            edited = await client.call_tool("edit_part", {"name": "bracket", "find": "sm.hole(8.5, at=(0, 18)",
                                                          "replace": "sm.hole(10.5, at=(0, 18)"})
            assert not edited.is_error
            diff = (await client.call_tool("part_diff", {"part": "bracket"})).structured_content
            assert (diff["from"]["v"], diff["to"]["v"]) == (1, 2)
            assert [c["change"] for c in diff["changes"]] == ["hole Ø8.5 → Ø10.5"]
            await client.call_tool("undo", {})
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
            assert asm["dof"] == 1 and len(asm["instances"]) == 8 and asm["summary"]["errors"] == 0
            frames = (await client.call_tool("joint_frames", {"component": "bearing"})).structured_content
            assert "bearing/frame/bore" in {f["ref"] for f in frames["frames"]}
            posed = (await client.call_tool("set_joint_value", {"name": "shaft_spin", "value": 45})).structured_content
            assert next(j for j in posed["joints"] if j["name"] == "shaft_spin")["values"]["angle"] == 45
            check = (await client.call_tool("check_assembly", {})).structured_content
            assert check["dof"] == 1 and check["motion_interference"] == [] and check["floating"] == []
            bom = (await client.call_tool("export_bom", {})).structured_content
            assert bom["components"] == 8 and [f["path"] for f in bom["files"]] == ["exports/bom.csv", "exports/bom.md"]
            refused = await client.call_tool("add_joint", {"type": "rigid", "a": "handle", "b": "base_plate"})
            assert refused.is_error and "not a component of the assembly" in refused.content[0].text

    asyncio.run(scenario())
    assert (demo_project / "parts" / "plate.py").is_file()


def test_standalone_bridge_tools(bridge_project, evidence_dir):
    """bridge_context, propose_bridge, apply_bridge, undo and render_view(ghost=...) without the app."""
    import base64
    import json

    from mcp.client import Client
    from mcp.client.stdio import StdioServerParameters

    sel = ["bearing", "base_plate/face/11"]

    async def scenario():
        import os

        params = StdioServerParameters(command=sys.executable, args=["-m", "gusset.agent.mcp_server"],
                                       env={**os.environ, "GUSSET_PROJECT": str(bridge_project)})
        async with Client(params) as client:
            names = {t.name for t in (await client.list_tools()).tools}
            assert {"bridge_context", "propose_bridge", "apply_bridge", "undo", "redo", "history"} <= names
            missing = await client.call_tool("bridge_context", {})
            assert missing.is_error and "nothing is selected" in missing.content[0].text
            ctx = (await client.call_tool("bridge_context", {"selection": sel})).structured_content
            assert ctx["process"]["default"] == "sheet_metal" and ctx["pairs"][0]["gap"] == 58
            prop = (await client.call_tool("propose_bridge", {"selection": sel, "variants": [
                {"template": "sheet_z_bracket"}, {"template": "printed_tower"}]})).structured_content
            assert [v["process"] for v in prop["variants"]] == ["sheet_metal", "printed"]
            assert all(v["ok"] for v in prop["variants"]), prop["variants"]
            img = await client.call_tool("render_view", {"view": "iso", "width": 480, "height": 360, "ghost": "A"})
            assert not img.is_error, img.content
            (evidence_dir / "agent-mcp-bridge-ghost.png").write_bytes(base64.b64decode(img.content[0].data))
            before = (bridge_project / "assembly.py").read_bytes()
            rep = (await client.call_tool("apply_bridge", {"variant": "B"})).structured_content
            assert rep["part"] == "bearing_tower" and rep["checks"]["floating"] == []
            hist = (await client.call_tool("history", {})).structured_content
            assert hist["steps"][0]["title"].startswith("bridge bearing")
            undone = (await client.call_tool("undo", {})).structured_content
            assert undone["undone"][0]["title"] == hist["steps"][0]["title"]
            assert (bridge_project / "assembly.py").read_bytes() == before
            assert not (bridge_project / "parts" / "bearing_tower.py").exists()
            (evidence_dir / "agent-mcp-bridge.json").write_text(json.dumps({"apply": rep, "undo": undone}, indent=1,
                                                                           default=str))

    asyncio.run(scenario())

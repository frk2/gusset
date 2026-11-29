"""Gusset's MCP server: ``python -m gusset.agent.mcp_server`` (or ``gusset-mcp``).

Two backends:

* **App** - when ``GUSSET_CONTROL`` is set (the app sets it when it starts the
  CLI), each tool call goes to the running app, which acts on its live
  project, selection and viewport.
* **Standalone** - otherwise the server opens the project in
  ``GUSSET_PROJECT`` (or the current directory) with its own kernel worker,
  so an interactive Claude Code session can drive Gusset without the app.
  Selection is empty and ``render_view`` renders offscreen in a subprocess.
"""

from __future__ import annotations

import base64
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

from mcp.server.mcpserver import Image, MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from .control import ENV_ADDRESS, ENV_TOKEN, ControlClient

INSTRUCTIONS = (
    "Gusset CAD project tools. Parts are build123d files with a provenance header "
    "(PART = made(process=...)) built with their process's builder (PART.builder()); every build runs "
    "the process's DFM rules. Call list_project first for the file format and the current parts."
)


class AppBackend:
    def __init__(self, address: str, token: str):
        self.client = ControlClient(address, token)

    def call(self, tool: str, **args: Any) -> Any:
        return self.client.call(tool, **args)


class StandaloneBackend:
    def __init__(self, root: Path):
        from ..kernel.client import KernelClient
        from ..service import ProjectService

        self.service = ProjectService(root, KernelClient())
        self.service.regen()

    def call(self, tool: str, **args: Any) -> Any:
        s = self.service
        if tool == "get_selection":
            return {"selection": [], "note": "no Gusset window is attached; selection is empty"}
        if tool == "render_view":
            return render_offscreen(s.root, args.get("view") or "iso", args.get("width", 800), args.get("height", 600))
        return getattr(s, tool)(**args)


def render_offscreen(root: Path, view: str, width: int, height: int) -> dict[str, Any]:
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "view.png"
        proc = subprocess.run(
            [sys.executable, "-m", "gusset.render", str(root), "--out", str(out), "--view",
             "iso" if view == "current" else view, "--width", str(width), "--height", str(height)],
            capture_output=True,
            text=True,
            timeout=300,
        )
        if proc.returncode != 0 or not out.is_file():
            raise RuntimeError(f"offscreen render failed: {proc.stderr.strip()[-800:]}")
        return {"png_base64": base64.b64encode(out.read_bytes()).decode(), "view": view}


def make_backend():
    address = os.environ.get(ENV_ADDRESS)
    if address:
        return AppBackend(address, os.environ.get(ENV_TOKEN, ""))
    root = Path(os.environ.get("GUSSET_PROJECT") or os.getcwd())
    return StandaloneBackend(root)


def build_server(backend=None) -> MCPServer:
    server = MCPServer("gusset", instructions=INSTRUCTIONS)
    state: dict[str, Any] = {"backend": backend}

    def call(tool: str, **args: Any) -> Any:
        try:
            if state["backend"] is None:
                state["backend"] = make_backend()
            return state["backend"].call(tool, **args)
        except Exception as exc:
            # Anticipated failures (bad part code, unknown names, kernel errors) must
            # reach the agent with their text so it can fix its code.
            raise ToolError(str(exc) or type(exc).__name__) from exc

    @server.tool(structured_output=True)
    def list_project() -> dict[str, Any]:
        """List the project's parts and bought components with provenance, build status and metrics,
        plus the part file format."""
        return call("list_project")

    @server.tool(structured_output=True)
    def get_selection() -> dict[str, Any]:
        """The bodies, faces and edges the user has selected in the viewport, as structured references
        (component, topology, index, geometry in the component's own coordinates)."""
        return call("get_selection")

    @server.tool(structured_output=True)
    def read_part(name: str) -> dict[str, Any]:
        """Read the source of parts/<name>.py."""
        return call("read_part", name=name)

    @server.tool(structured_output=True)
    def new_part(name: str, code: str) -> dict[str, Any]:
        """Create parts/<name>.py and build it. The code starts with its provenance header
        `PART = made(process=...)`, builds with that process's builder (`b = PART.builder()`) and
        assigns `result = b.part()`. Returns build status, errors, metrics and the DFM summary
        (errors, warnings, info and each finding)."""
        return call("new_part", name=name, code=code)

    @server.tool(structured_output=True)
    def edit_part(name: str, code: str | None = None, find: str | None = None, replace: str | None = None) -> dict[str, Any]:
        """Change parts/<name>.py and rebuild it. Pass the whole new `code`, or `find` (an exact,
        unique snippet) and `replace`. The previous version is kept in .gusset/history. Returns
        the build result with its DFM summary."""
        return call("edit_part", name=name, code=code, find=find, replace=replace)

    @server.tool(structured_output=True)
    def regen(parts: list[str] | None = None) -> dict[str, Any]:
        """Rebuild the named parts, or the whole project (parts and components) when omitted.
        Each built part carries its DFM summary."""
        return call("regen", parts=parts)

    @server.tool(structured_output=True)
    def dfm(part: str) -> dict[str, Any]:
        """The design-for-manufacturing results of a part: every rule of its process with
        pass/info/warning/error, and each finding with its rule id, severity, message, measured
        value, limit and the faces/edges involved (selection references)."""
        return call("dfm", part=part)

    @server.tool(structured_output=True)
    def export(part: str, kind: str = "all") -> dict[str, Any]:
        """Write a part's manufacturing files to exports/. kind: all, or per process -
        sheet metal: step, dxf (flat pattern), bend_table; machined: step, setup_sheet;
        tube: step, bends (LRA bend table and cut length); turned: step, drawing (SVG), dxf
        (profile); printed: 3mf, stl (print orientation), step."""
        return call("export", part=part, kind=kind)

    @server.tool(structured_output=True)
    def materials(query: str = "", process: str | None = None) -> dict[str, Any]:
        """Look up materials and their stock before you pick a thickness or tube size. process:
        sheet_metal, tube, machined, turned or printed. Returns each material's name (use it in the
        process), family and, for sheet metal and tube, its stock: OSH Cut's sheet gauges (thickness,
        bendable, bend radius, K-factor, minimum flange) and tubes (round/square/rectangular size,
        wall, bend tooling radius and minimum straight), plus anything the project defines."""
        return call("materials", query=query, process=process)

    @server.tool(structured_output=True)
    def define_material(name: str, family: str | None = None, processes: list[str] | None = None,
                        aliases: list[str] | None = None, sheet: list[dict[str, Any]] | None = None,
                        tube: list[dict[str, Any]] | None = None, bars: list[float] | None = None) -> dict[str, Any]:
        """Add a material, sheet thickness or tube profile the user can source to the project's
        materials.toml (naming an existing material extends it), then rebuild. sheet rows:
        {t, radius?, k?, flange?, bend?}; tube rows: {shape: round|square|rectangular, size: [od] or
        [x, y], wall, corner_radius?, max_length?, bends?: [{radius, min_straight}]}; bars: turned bar
        diameters. Only do this when the user says they can get the material."""
        return call("define_material", name=name, family=family, processes=processes, aliases=aliases,
                    sheet=sheet, tube=tube, bars=bars)

    @server.tool(structured_output=False)
    def render_view(view: str = "current", width: int = 800, height: int = 600) -> Image:
        """Render the viewport offscreen to a PNG and return it. view: current, iso, front, back,
        top, bottom, left or right."""
        result = call("render_view", view=view, width=width, height=height)
        return Image(data=base64.b64decode(result["png_base64"]), format="png")

    return server


def main() -> None:
    build_server().run("stdio")


if __name__ == "__main__":
    main()

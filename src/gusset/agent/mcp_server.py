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
import tempfile
from pathlib import Path
from typing import Any

from mcp.server.mcpserver import Image, MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from ..runtime import child_env, module_command
from ..taskdiff import TASK_ID, load_spec
from ..tasks import is_mutating
from .control import ENV_ADDRESS, ENV_AGENT, ENV_TOKEN, ControlClient

INSTRUCTIONS = (
    "Gusset CAD project tools. Parts are build123d files with a provenance header "
    "(PART = made(by=<maker>, process=...)) built with their process's builder (PART.builder()); every build runs "
    "the process's DFM rules with the maker's stock, tooling and limits. Makers: makers, compare_makers, "
    "set_maker, maker_stock (each maker's stock age; refresh only when the user asks or it is missing), maker_quote (OSH Cut's, RMFG's and Arthan's live check and price through Gusset's REST client, once the user allows it), maker_step / maker_upload / record_quote (the same through the maker's own MCP server, when the user picked MCP for it), add_maker (a manufacturer the user asks for, researched with maker_page and saved for the user on approval). assembly.py places component instances and connects them with joints "
    "(rigid, revolute, linear, cylindrical, ball; fasten for screws); joints connect components only, and a rigid "
    "joint says how it is held (join: fastened, clamped, welded or pressed). Place every component by a joint, never "
    "by a position: only the grounded one has a position. If nothing can hold a component yet, ask the user first "
    "(ask_position; without the Gusset app, ask in chat and wait for their yes), then fix_position. "
    "Bridge: bridge_context, propose_bridge (variants as ghosts with mass and flex), apply_bridge. Bought parts "
    "come from the catalog: catalog_search, place (drop in with the suggested joint), import_step (a STEP the user "
    "downloaded), component_frames, my_library; a part the user designed elsewhere becomes a made part with "
    "inspect_step_parts and import_step_parts (or import_part_step for one solid). Keep the saved STEP unchanged "
    "as the baseline. In your task you can stage any changes you recommend, including geometry edits, without "
    "a user option click. Use preview_staged to show the current staged model before submitting it for review. "
    "Keep part cards (show_part_options) with any viable alternatives that preserve the shape. If a card "
    "offers a geometry change, show the as-drawn choice too and explain any blockers it leaves. Use "
    "show_ready_parts for parts that need no change or decision. Catalogs (catalogs, catalog_save, catalog_remove: "
    "the user's own, kept in their folder) "
    "and the user's skills (skills, skill_save, skill_remove: user:*, theirs in every project, saved on approval; "
    "Gusset's gusset:* skills take precedence) "
    "include McMaster-Carr, searched by catalog_search(catalog=\"mcmaster\") (McMaster's own catalog search: part "
    "numbers, prices, specs), and agentic ones searched with a background browser agent; vendors (McMaster-Carr, "
    "addons): vendor_lookup (specs, price breaks) and vendor_fetch_cad (the STEP, into the project). Never fetch a "
    "vendor's site yourself outside these tools. A part whose source is not decided yet is a mock: "
    "new_mock (PART = mock(...), plain build123d, joined at its attach points), mocks, lock_mock (to a bought "
    "component). A bought part is modified (machined or turned to fit: modify_bought) only when the user allowed it "
    "(ask_modify_bought; without the Gusset app, ask in chat and wait for their yes): change the made parts first "
    "(gusset:gusset-modified-bought skill). In the Gusset app the main agent is a dispatcher: it answers and hands each change to a task agent "
    "(start_task, message_task). A task agent's tools work on its task's staged copy, and propose_task(title, summary, "
    "changes) shows the user a brief card to approve; only the user applies it (follow the gusset:gusset-task "
    "skill). Every applied change "
    "is one history step; undo restores the files byte-for-byte. "
    "Call list_project first for the file format and the current parts, list_assembly for the assembly."
)

ALIASES = {"history": "history_summary", "versions": "version_timeline"}
# What the dispatcher may call: it reads the project and hands changes to task agents.
DISPATCHER_TOOLS = frozenset({
    "list_project", "get_selection", "read_part", "dfm", "materials", "list_assembly", "joint_frames",
    "check_assembly", "export_bom", "history", "catalog_search", "catalogs", "my_library", "vendor_lookup", "makers",
    "compare_makers", "maker_stock", "maker_page", "mocks", "render_view", "versions", "part_diff", "get_task",
    "view_markup", "inspect_step_parts", "step_faces", "show_me", "start_task", "message_task", "list_tasks",
    "skills",
})
DISPATCH_ONLY = frozenset({"start_task", "message_task", "list_tasks"})
TASK_AGENT_ONLY = frozenset({"preview_staged", "collect_group", "place_group"})


class AppBackend:
    def __init__(self, address: str, token: str, agent: str | None = None):
        self.client = ControlClient(address, token)
        self.agent = agent

    def call(self, tool: str, **args: Any) -> Any:
        if self.agent:
            args["_agent"] = self.agent
        return self.client.call(tool, **args)


class StandaloneBackend:
    def __init__(self, root: Path):
        from ..kernel.client import KernelClient
        from ..service import ProjectService

        self.service = ProjectService(root, KernelClient())
        self.service.regen()

    def call(self, tool: str, **args: Any) -> Any:
        s = self.service
        args.pop("reason", None)
        args.pop("use", None)  # a new part's words for the app's guided assembly; nothing here shows them
        args.pop("title", None)
        args.pop("intent", None)
        args.pop("together", None)
        args.pop("comes_from", None)  # the way a part joins, for the app's guided assembly too
        if tool == "get_selection":
            return {"selection": [], "note": "no Gusset window is attached; selection is empty"}
        if tool == "ask_position":
            raise RuntimeError("ask_position needs the Gusset app: ask the user in chat whether to hold "
                               f"{args.get('component')} at that position, and call fix_position only after they say yes")
        if tool == "ask_interference":
            raise RuntimeError("ask_interference needs the Gusset app; without it nothing blocks a change for an "
                               "interference: ask the user in chat whether the overlap of "
                               f"{args.get('a')} and {args.get('b')} is meant, and fix it unless they say it is")
        if tool == "ask_modify_bought":
            raise RuntimeError("ask_modify_bought needs the Gusset app: change the made parts first; if none can do "
                               f"it, ask the user in chat whether to modify the bought part {args.get('component')} "
                               "(what the maker would do, why no made part can, what you tried) and call "
                               "modify_bought only after they say yes")
        if tool in ("propose_task", "get_task", "view_markup", "show_part_options", "show_ready_parts",
                    "use_part_option", "start_task", "message_task", "list_tasks", "show_me"):
            raise RuntimeError("tasks and Show me's need the Gusset app: without a window, each change is applied to the project "
                               "directly as one undoable history step")
        if tool == "render_view" and isinstance(args.get("diff"), str) and TASK_ID.match(args["diff"]):
            spec = load_spec(s.root, args["diff"])  # a task the app proposed: its record is in the project
            out = render_offscreen(s.root, args.get("view") or "iso", args.get("width", 800), args.get("height", 600),
                                   task=args["diff"])
            out["changes"] = [{"n": g["pin"], "part": g.get("part"), "change": g["text"]} for g in spec["groups"]]
            return out
        if tool == "render_view" and args.get("diff"):
            from ..versions import version_spec

            want = args["diff"] if isinstance(args["diff"], dict) else {"part": str(args["diff"])}
            raw = s.versions.diff(s.kernel, want["part"], want.get("from"), want.get("to"))
            spec = version_spec(raw, (s.results.get(want["part"]) or {}).get("provenance"))
            out = render_offscreen(s.root, args.get("view") or "iso", args.get("width", 800), args.get("height", 600),
                                   diff=spec)
            out["changes"] = [{"n": g["pin"], "change": g["text"]} for g in spec["groups"]]
            return out
        if tool == "render_view":
            ghost = s.ghost(args["ghost"]) if args.get("ghost") else None
            return render_offscreen(s.root, args.get("view") or "iso", args.get("width", 800), args.get("height", 600),
                                    args.get("joints"), ghost)
        return getattr(s, ALIASES.get(tool, tool))(**{k: v for k, v in args.items() if v is not None})


def render_offscreen(root: Path, view: str, width: int, height: int,
                     joints: dict[str, Any] | None = None, ghost: dict[str, Any] | None = None,
                     diff: dict[str, Any] | None = None, task: str | None = None) -> dict[str, Any]:
    import json

    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "view.png"
        extra = ["--joints", json.dumps(joints)] if joints else []
        if task:
            extra += ["--task", task]
        if diff:
            spec = Path(tmp) / "diff.json"
            spec.write_text(json.dumps(diff), encoding="utf-8")
            extra += ["--diff", str(spec)]
        if ghost:
            spec = Path(tmp) / "ghost.json"
            spec.write_text(json.dumps(ghost), encoding="utf-8")
            extra += ["--ghost", str(spec)]
        proc = subprocess.run(
            module_command("gusset.render", str(root), "--out", str(out), "--view",
                           "iso" if view == "current" else view, "--width", str(width), "--height", str(height),
                           *extra),
            capture_output=True,
            text=True,
            timeout=300,
            env=child_env(),
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if proc.returncode != 0 or not out.is_file():
            raise RuntimeError(f"offscreen render failed: {proc.stderr.strip()[-800:]}")
        return {"png_base64": base64.b64encode(out.read_bytes()).decode(), "view": view}


def make_backend():
    address = os.environ.get(ENV_ADDRESS)
    if address:
        return AppBackend(address, os.environ.get(ENV_TOKEN, ""), os.environ.get(ENV_AGENT) or None)
    root = Path(os.environ.get("GUSSET_PROJECT") or os.getcwd())
    return StandaloneBackend(root)


def build_server(backend=None, agent: str | None = None) -> MCPServer:
    """Gusset's tools. ``agent`` (default: ``GUSSET_AGENT``) picks the set: the dispatcher's (reads and handing
    changes to task agents), a task agent's (everything but the dispatcher's own), or, with neither, every tool
    but the dispatcher's (the standalone server)."""
    agent = agent if agent is not None else os.environ.get(ENV_AGENT) or None
    server = MCPServer("gusset", instructions=INSTRUCTIONS)
    state: dict[str, Any] = {"backend": backend}
    register = server.tool

    def tool_filter(**kw: Any):
        def deco(fn):
            name = fn.__name__
            if agent == "dispatcher":
                keep = name in DISPATCHER_TOOLS
            else:
                keep = name not in DISPATCH_ONLY and (agent is not None or name not in TASK_AGENT_ONLY)
            if "reason" in fn.__annotations__:
                fn.__doc__ += (
                    "\nWhen staging, supply reason in this call. Explain the design purpose. Repeat the exact "
                    "same reason on every change for that purpose, including removals and corrections.")
            if "together" in fn.__annotations__:
                fn.__doc__ += (
                    "\nGroup all moving instances serving one purpose on the same host or joined to each other. "
                    "Repeat the same short `intent` and `together` (all their instance names) on every add and mate. "
                    "Separate different purposes. Omit together only for a single part. "
                    "Every call requiring comes_from also requires intent.")
            return register(**kw)(fn) if keep else fn
        return deco

    server.tool = tool_filter  # type: ignore[method-assign]

    def call(tool: str, **args: Any) -> Any:
        try:
            if state["backend"] is None:
                state["backend"] = make_backend()
            if (agent or isinstance(state["backend"], AppBackend)) and is_mutating(tool, args):
                if not (args.get("reason") or "").strip():
                    raise ToolError(f"{tool} needs a reason. Say why this change is needed in the same call.")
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
        (component, topology, index, geometry in the component's own coordinates). The user may also select a datum
        (topology "datum", its "ref" such as "swingarm/datum/pivot") or the assembly's dimension, constraint,
        reference or joint (topology of that name, with its "name" and what it measures or joins): what they mean by
        "this", e.g. a dimension to change or a joint to rework."""
        return call("get_selection")

    @server.tool(structured_output=True)
    def read_part(name: str) -> dict[str, Any]:
        """Read the source of parts/<name>.py."""
        return call("read_part", name=name)

    @server.tool(structured_output=True)
    def new_part(name: str, code: str, use: str | None = None, title: str | None = None,
                 intent: str | None = None, together: list[str] | None = None, reason: str | None = None) -> dict[str, Any]:
        """Create parts/<name>.py and build it. The code starts with its provenance header
        `PART = made(by=<maker>, process=...)`, builds with that process's builder (`b = PART.builder()`) and
        assigns `result = b.part()`. Add the fewest datums that define it (an axis it turns about, a bore, a mounting
        plane: only where a joint, dimension or constraint uses it) in
        `DATUMS = {"pivot": Axis(...), "mount": Plane(...)}`, named for their job once the user has said what the
        part is for, else generically (axis_1, plane_1): Gusset draws them in the viewport and they are joint frames
        too. Returns build status, errors, metrics and the DFM summary (errors, warnings, info and each
        finding). `title` (its plain-English name, e.g. "Lead screw end bearing") and `use` (what it does in this design, e.g. "holds the lead screw's free end so it spins true"): required in a task; the user watches the part join the assembly in a bubble with them."""
        return call("new_part", name=name, code=code, use=use, title=title, intent=intent, together=together, reason=reason)

    @server.tool(structured_output=True)
    def edit_part(name: str, code: str | None = None, find: str | None = None, replace: str | None = None, reason: str | None = None) -> dict[str, Any]:
        """Change parts/<name>.py and rebuild it. Pass the whole new `code`, or `find` (an exact,
        unique snippet) and `replace`. The previous version is kept in .gusset/history. Returns
        the build result with its DFM summary. For a made STEP import, you can use
        `PART.imported(path, modify=fn)` (fn takes the original shape in STEP coordinates and returns one
        solid), or rebuild the part with its process builder. Keep the original STEP file unchanged."""
        return call("edit_part", name=name, code=code, find=find, replace=replace, reason=reason)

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
        (profile); printed: 3mf, stl (print orientation), step. A mock part exports only its step."""
        return call("export", part=part, kind=kind)

    @server.tool(structured_output=True)
    def materials(query: str = "", process: str | None = None, maker: str | None = None) -> dict[str, Any]:
        """Look up materials and their stock before you pick a thickness or tube size. process:
        sheet_metal, tube, machined, turned or printed; maker: oshcut, rmfg, sendcutsend, jlccnc, arthan, jlc3dp
        or homegrown keeps that maker's stock (and the materials it machines or prints). Returns each
        material's name (use it in the process), family, the makers that stock it and, for sheet metal
        and tube, the stock rows with their maker: sheet gauges (thickness, bendable, bend radius,
        K-factor, minimum flange, hole-to-bend) and tubes (round/square/rectangular size, wall, bend
        tooling radius and minimum straight), plus anything the project defines."""
        return call("materials", query=query, process=process, maker=maker)

    @server.tool(structured_output=True)
    def makers() -> dict[str, Any]:
        """The manufacturers a made part can name in made(by=...): each one's processes, location,
        where it ships, lead time, how a price is had (live API or quote on its site), its data's date
        and terms; Homegrown's machines (the user's shop). Also the project's allowed makers, its default
        maker per process and its ship-to country."""
        return call("makers")

    @server.tool(structured_output=True)
    def compare_makers(part: str | None = None, process: str | None = None, material: str | None = None,
                       thickness: float | None = None, profile: str | None = None, size: Any = None,
                       wall: float | None = None, technology: str | None = None,
                       makers: list[str] | None = None) -> dict[str, Any]:
        """Rank the makers for a part. Before geometry give process and material (and thickness for
        sheet metal, profile/size/wall for tube, technology for printed): each maker's stock, tooling,
        lead time, quote, shipping and import duty. With part=<name> Gusset builds the part at every maker
        (in staging; parts/ does not change) and adds each one's real DFM errors and warnings. verdict:
        ok (makes it), check (makes it; read the notes), no (cannot). Best first."""
        return call("compare_makers", part=part, process=process, material=material, thickness=thickness,
                    profile=profile, size=size, wall=wall, technology=technology, makers=makers)

    @server.tool(structured_output=True)
    def set_maker(part: str, maker: str, reason: str | None = None) -> dict[str, Any]:
        """Change who makes a part (its header's made(by=...)) as one undoable step and rebuild it. The
        new maker's stock and tooling define the part, so DFM (and a sheet part's flat pattern) can change:
        report the DFM before and after. In the app, you can stage a maker change in your task for review;
        outside the app, where it changes the project directly, wait for the user to agree."""
        return call("set_maker", part=part, maker=maker, reason=reason)

    @server.tool(structured_output=True)
    def maker_stock(action: str = "status", maker: str | None = None, user_asked: bool = False) -> dict[str, Any]:
        """Each maker's stock as Gusset has it on this machine: state (up to date, stale, not downloaded,
        failed with the reason, curated), source URL, last updated and age, counts. action="refresh" downloads
        it from the maker's public source (maker=<id>, or every maker when omitted), rebuilds the project when a
        maker its parts use changed, and reports gauges that changed. Refresh ONLY when the user asked you to
        (then pass user_asked=true) or when a maker's stock is "not downloaded"; never to retry a failure on
        your own."""
        return call("maker_stock", action=action, maker=maker, user_asked=user_asked)

    @server.tool(structured_output=True)
    def maker_quote(part: str, maker: str | None = None, quantity: int = 1, refresh: bool = False) -> dict[str, Any]:
        """The maker's own manufacturability check and price for a part, live from OSH Cut's, RMFG's or Arthan's
        API (default: the part's maker), when the user reaches that maker by REST (the Manufacturers tab's choice;
        by MCP it says to use maker_step). Gusset sends the part's STEP only once the user has allowed that maker
        for this project; Gusset asks them itself the first time (outside the app: tell the user). Arthan quotes
        on the user's own account: if it says to sign in, tell the user how. Cached until the part changes
        (cached, stale). Report every finding (findings, with the maker's wording) and the price per lead time
        (price.options, US dollars, before shipping and tax). A part a machinist must review (Arthan) is not
        uploaded again. Never orders: carts are the user's to prepare in the Manufacturers tab."""
        out = call("maker_quote", part=part, maker=maker, quantity=quantity, refresh=refresh)
        if isinstance(out, dict) and out.get("review_url"):  # a signed checkout link: the user's, in the app only
            out = {**out, "review_url": None, "review": "the user's link to the maker's review page is in the "
                                                        "Manufacturers tab"}
        return out

    @server.tool(structured_output=True)
    def maker_step(part: str, maker: str | None = None) -> dict[str, Any]:
        """For a maker the user reaches through its own MCP server (RMFG, Arthan; the Manufacturers tab's choice):
        export the built part's STEP for it and give filename, size_bytes, sha256, material (and the maker's
        material_code), the maker's server name in your tools (mcp__<server>__*) and its steps (how, next). Then
        reserve an upload with the maker's tool and call maker_upload with the link it returns. Refused with the
        maker's setup page when its server is not set up in this CLI: give the user that page."""
        return call("maker_step", part=part, maker=maker)

    @server.tool(structured_output=True)
    def maker_upload(part: str, maker: str, url: str, headers: dict[str, str] | None = None,
                     method: str = "PUT") -> dict[str, Any]:
        """Upload the STEP maker_step exported to the upload link (and its headers) the maker's MCP server returned
        for it; you cannot send a file yourself. https only; never pass a token. Then finish the upload with the
        maker's own tool."""
        return call("maker_upload", part=part, maker=maker, url=url, headers=headers, method=method)

    @server.tool(structured_output=True)
    def record_quote(part: str, maker: str, quantity: int = 1, status: str = "", verdict: str | None = None,
                     total: float | None = None, unit: float | None = None, currency: str = "usd",
                     lead_time: str | None = None, ship_date: str | None = None,
                     findings: list[dict[str, Any]] | None = None, review_url: str | None = None,
                     quote_id: str | None = None, note: str | None = None) -> dict[str, Any]:
        """Keep what the maker's MCP server said about a part (after maker_step and its tools), so the user sees it
        in the Manufacturers tab and the BOM until the part changes: its status and verdict, the total and unit
        price for quantity (no price when a machinist reviews it first), lead time or ship date, every finding as
        {severity: error|warning|info, code, message} in the maker's words, its review page (the user's, shown in the
        Manufacturers tab) and quote id. Never a payment link."""
        return call("record_quote", part=part, maker=maker, quantity=quantity, status=status, verdict=verdict,
                    total=total, unit=unit, currency=currency, lead_time=lead_time, ship_date=ship_date,
                    findings=findings, review_url=review_url, quote_id=quote_id, note=note)

    @server.tool(structured_output=True)
    def maker_page(url: str) -> dict[str, Any]:
        """Read one public page of a manufacturer as text (title, text, links) to research it before add_maker:
        its capabilities, materials and thicknesses, bend radii and K-factors, minimum flange, largest blank or
        machine envelope, print technologies, lead time, where it ships and how it quotes. robots.txt is
        honoured; a vendor's site (McMaster-Carr) is refused. Find the site from a name with WebSearch."""
        return call("maker_page", url=url)

    @server.tool(structured_output=True)
    def add_maker(id: str, maker: dict[str, Any], reason: str | None = None) -> dict[str, Any]:  # noqa: A002 - the maker's id
        """Add a manufacturer for the user (they asked for it): saved for the user, so every project can use it,
        once they approve the task (in the app it is staged in the task; propose_task shows it). Work out what it
        makes yourself from its public pages (maker_page); never ask the user what it makes. id: a-z, 0-9, _
        (not a built-in maker's). maker: name, homepage, location, ships_to (ISO codes), processes (sheet_metal,
        tube, machined, turned, printed, cast), quote ("upload" with upload_url, or "none"), upload_files (process ->
        ["step", "dxf", ...]), lead_time, services, minimum_order, sources (every page a number came from,
        required) and per process its limits (machined: envelope [x, y, z], axes, materials, min_wall; turned:
        max_diameter, max_length, materials; printed: {"<technology>": {volume, min_wall, min_hole, materials}},
        min_size; cast (investment): envelope, min_length, materials, min_wall, max_wall, min_fillet, min_hole,
        blind_ratio_max, max_aspect, tolerance_per_mm). Sheet metal and tube need its stock as material = {"<Gusset material>": {"sheet": [{t, radius,
        k, flange, flange_obtuse, hole_to_bend, hole_to_edge, min_hole, max_angle, max_bend_length, bend, max: [l, w],
        tol: [+, -]}], "tube": [{shape, size, wall, max_length}]}} (every field per row is kept and checked; the
        result's row_fields lists them; materials() for the names; an added maker is strict: what it does not list it
        does not make) and limits {max_blank, max_bend_length, max_angle_thin, max_angle_thick, thick_from}.
        Put only numbers the maker publishes; leave out what it does not say (Gusset's defaults apply). The same
        id again replaces it. A part can use it (set_maker) only after the user approves the task."""
        return call("add_maker", id=id, maker=maker, reason=reason)

    @server.tool(structured_output=True)
    def define_material(name: str, family: str | None = None, processes: list[str] | None = None,
                        aliases: list[str] | None = None, sheet: list[dict[str, Any]] | None = None,
                        tube: list[dict[str, Any]] | None = None, bars: list[float] | None = None, reason: str | None = None) -> dict[str, Any]:
        """Add a material, sheet thickness or tube profile the user can source to the project's
        materials.toml (naming an existing material extends it), then rebuild. sheet rows:
        {t, radius?, k?, flange?, bend?}; tube rows: {shape: round|square|rectangular, size: [od] or
        [x, y], wall, corner_radius?, max_length?, bends?: [{radius, min_straight}]}; bars: turned bar
        diameters. Only do this when the user says they can get the material."""
        return call("define_material", name=name, family=family, processes=processes, aliases=aliases,
                    sheet=sheet, tube=tube, bars=bars, reason=reason)

    @server.tool(structured_output=False)
    def render_view(view: str = "current", width: int = 800, height: int = 600,
                    joints: dict[str, Any] | None = None, ghost: str | None = None,
                    diff: str | dict[str, Any] | None = None) -> Image:
        """Render the viewport offscreen to a PNG and return it, posed at the assembly's joint values
        (and the user's slider preview). view: current, iso, front, back, top, bottom, left or right.
        joints: {joint name: value} poses joints for this render only (angle in degrees, position in mm,
        [angle, position] for cylindrical, [rx, ry, rz] for ball). ghost: a bridge variant's letter ("A")
        draws that proposed part, its screws and the changed features as a translucent ghost.
        diff: a part name renders that part's diff alone, material added in green and removed in red, with a
        numbered pin on each change: in a task, the original import or the project's build against your staged
        one; otherwise its last change. {"part", "from", "to"} compares two of its versions.
        A task id ("T-3") renders that task's last revision whole: every part it changed where the assembly puts it,
        the instances it added, removed or moved, a pin on each change numbered as in the report (the assembly's
        too), the rest of the assembly dimmed (in the Gusset app only)."""
        result = call("render_view", view=view, width=width, height=height, joints=joints, ghost=ghost, diff=diff)
        return Image(data=base64.b64decode(result["png_base64"]), format="png")

    # ----------------------------------------------------------------- assembly
    @server.tool(structured_output=True)
    def list_assembly() -> dict[str, Any]:
        """The assembly (assembly.py): component instances (source part/component, provenance tag,
        grounded, floating, pose), joints (type, side a <-> b, values, limits, DOF, status), each instance's
        datums, the dimensions (measured) and constraints (held or how far off), the redundant ones (`redundant`:
        datums, dimensions and constraints that define nothing the rest does not; remove the ones you added), total
        DOF and the assembly checks' findings. Also the file format."""
        return call("list_assembly")

    @server.tool(structured_output=True)
    def joint_frames(component: str) -> dict[str, Any]:
        """Where joints can attach on a component instance (or a part/component): its named frames
        (FRAMES and DATUMS in the part file, [frames] and [datums] of a bought one, each datum marked; library
        parts get them automatically: a bearing's bore, outer, top,
        bottom; a screw's axis, head, tip) and its cylindrical, conical, spherical and largest planar
        faces, each with its ref ("inst/face/13") and the frame it gives (origin, z)."""
        return call("joint_frames", component=component)

    @server.tool(structured_output=True)
    def add_component(source: str, name: str | None = None, count: int = 1, ground: bool = False,
                      at: list[float] | None = None, rotate: list[float] | None = None,
                      use: str | None = None, title: str | None = None,
                      intent: str | None = None, together: list[str] | None = None, reason: str | None = None) -> dict[str, Any]:
        """Add an instance (or `count` instances) of a part (parts/<source>.py) or bought component
        (components/<source>/) to assembly.py, creating it if needed. The first one is grounded; give
        ground=True for the one that stays put. at/rotate (mm, degrees) place only the grounded instance: every
        other one is placed by a joint (add_joint, fasten, place(target=...)) and a position for it is refused.
        If nothing can hold it yet, ask the user with ask_position before you hold it at a position (fix_position).
        Provenance comes from the source. `title` (its plain-English name, e.g. "Lead screw end bearing") and `use` (what it does in this design, e.g. "holds the lead screw's free end so it spins true"): required in a task; the user watches the part join the assembly in a bubble with them."""
        return call("add_component", source=source, name=name, count=count, ground=ground, at=at, rotate=rotate,
                    use=use, title=title, intent=intent, together=together, reason=reason)

    @server.tool(structured_output=True)
    def add_joint(type: str, a: Any, b: Any, name: str | None = None, angle: float | None = None,  # noqa: A002
                  position: float | None = None, angles: list[float] | None = None, limits: Any = None,
                  angle_limits: list[float] | None = None, position_limits: list[float] | None = None,
                  offset: Any = None, offset_rotate: list[float] | None = None,
                  flip: bool | None = None, join: Any = None, comes_from: Any = None,
                  intent: str | None = None, together: list[str] | None = None, reason: str | None = None) -> dict[str, Any]:
        """Connect two component instances. type: rigid, revolute (angle, limits deg), linear (position,
        limits mm), cylindrical (angle, position, angle_limits, position_limits) or ball (angles [rx, ry,
        rz], limits [[lo, hi] x3]). a and b are refs on components only: "inst" (origin),
        "inst/frame/<name>", "inst/face/<n>" or "inst/edge/<n>", with @start/@mid/@end to choose where on
        an axis, or a selection reference. Side b is moved so its frame lies on a's frame; the joint
        moves b about/along a's frame z. A cylindrical face gives its axis (z signed +Z, +Y, +X), a planar
        face a frame on it (z out of the material; two planes are flipped to touch). offset (mm along z,
        or [x, y, z]) and offset_rotate (deg) shift a's frame. A rigid joint must say how the two are held,
        join: {"kind": "fastened", "screws": [screw instances]} (screws placed with fasten, each into a nut
        or a tapped hole; fasten adds its screw to the joint, so start with "fastened"), {"kind":
        "clamped", "clamps": [the instance(s) that clamp; a coupler or collar may clamp itself]}, {"kind":
        "welded", "edge": "inst/edge/<n>" (where the weld runs, along where the two meet), "process": "mig" or "tig"
        (optional: how the viewer draws the bead; by default from the materials)} or "pressed"
        (a press-in part: bearing, bushing, PEM, insert; {"kind": "pressed", "fit": "H7/s7"} names the ISO
        fit, else the part's catalog data gives it). A pressed joint's sides may overlap as a press fit with
        no interference error and no ask_interference; check_assembly advises the made seat's tolerance and
        how to hold it (the maker's tolerance, or a ream or bore after). A nut, washer or set screw on a side,
        or a mock part, needs none, but give a press-fitted mock "pressed" to have its fit checked. Returns the assembly with DOF and checks. `comes_from`: the way the part this places or moves comes in, as the user watches it join: a world direction [x, y, z] from its place toward where it comes from, or "+x", "-y", "above", "below". Work it out from what the part is and how it is fitted: a screw or bolt from its head's side (its tip leads, never head first), a nut or washer from the screw's tip, a part on a face from outside the face, a shaft from the end it slides in from. Shown only, never written to a file. Required in a task whenever a call places or moves a part (not a release, a place without a target, or a constraint between two references)."""
        return call("add_joint", type=type, a=a, b=b, name=name, angle=angle, position=position, angles=angles,
                    limits=limits, angle_limits=angle_limits, position_limits=position_limits, offset=offset,
                    offset_rotate=offset_rotate, flip=flip, join=join, comes_from=comes_from, intent=intent, together=together, reason=reason)

    @server.tool(structured_output=True)
    def edit_joint(name: str, type: str | None = None, a: Any = None, b: Any = None,  # noqa: A002
                   angle: float | None = None, position: float | None = None, angles: list[float] | None = None,
                   limits: Any = None, angle_limits: list[float] | None = None,
                   position_limits: list[float] | None = None, offset: Any = None,
                   offset_rotate: list[float] | None = None, flip: bool | None = None,
                   join: Any = None, comes_from: Any = None,
                   intent: str | None = None, together: list[str] | None = None, reason: str | None = None) -> dict[str, Any]:
        """Change a joint in assembly.py: its type, sides, values, limits, offset, flip or a rigid
        joint's join (how it is held; see add_joint). A change that moves the part it places plays its join
        again, from where it was. `comes_from`: the way the part this places or moves comes in, as the user watches it join: a world direction [x, y, z] from its place toward where it comes from, or "+x", "-y", "above", "below". Work it out from what the part is and how it is fitted: a screw or bolt from its head's side (its tip leads, never head first), a nut or washer from the screw's tip, a part on a face from outside the face, a shaft from the end it slides in from. Shown only, never written to a file. Required in a task whenever a call places or moves a part (not a release, a place without a target, or a constraint between two references)."""
        return call("edit_joint", name=name, type=type, a=a, b=b, angle=angle, position=position, angles=angles,
                    limits=limits, angle_limits=angle_limits, position_limits=position_limits, offset=offset,
                    offset_rotate=offset_rotate, flip=flip, join=join, comes_from=comes_from, intent=intent, together=together, reason=reason)

    @server.tool(structured_output=True)
    def ask_position(component: str, at: list[float], why: str, rotate: list[float] | None = None) -> dict[str, Any]:
        """Ask the user before you place a component by a position instead of a joint. Avoid it: join every
        component by a face, frame or edge (add_joint, fasten, place(target=...)). Only when nothing can hold it
        yet, add it without a position, then call this with where it would be held (at mm, rotate deg) and why no
        joint can place it. Gusset shows the user a card, Allow or Use a joint; end your turn and wait. Their
        click comes back as your next message: allowed, call fix_position(component, at, rotate) with the same
        numbers; Use a joint, join it instead."""
        return call("ask_position", component=component, at=at, rotate=rotate, why=why)

    @server.tool(structured_output=True)
    def ask_interference(a: str, b: str, why: str) -> dict[str, Any]:
        """Ask the user to allow an interference your change makes on purpose: a press fit, an interference fit, a
        crush rib, a part the user asked to overlap. Interference blocks a task until it is fixed; only the user's
        Allow on the card lets it through. a, b: the two component instances check_assembly says overlap (now or
        over motion); why: what the overlap is for. Gusset shows the user a card with the overlap's volume, Fix the
        overlap and Allow this overlap; end your turn and wait, and do not propose while it is open. Their click
        comes back as your next message: allowed, propose_task with a note on the overlap (the pair's interference up
        to the volume shown no longer blocks the task); Fix, fix the geometry. Never ask to dodge an overlap you can
        fix, or one the user did not want."""
        return call("ask_interference", a=a, b=b, why=why)

    @server.tool(structured_output=True)
    def ask_modify_bought(component: str, changes: list[str], why: str, tried: list[str], process: str = "machined",
                          maker: str | None = None) -> dict[str, Any]:
        """Ask the user before you modify a bought part (machine or turn a catalog component to fit). It costs a
        purchase plus a machining job, so it is the last resort: change the made parts first (a bracket, an adapter,
        a spacer, a different catalog part). Only when no made part can do it, call this with the component, what the
        maker would do (changes, one per item), why no made part can (why) and what you tried (tried). Gusset shows the
        user a card, Find another way or Allow: modify it; end your turn and wait. Their click comes back as your
        next message: allowed, load the gusset:gusset-modified-bought skill and call modify_bought; otherwise find
        another way."""
        return call("ask_modify_bought", component=component, changes=changes, why=why, tried=tried, process=process,
                    maker=maker)

    @server.tool(structured_output=True)
    def modify_bought(component: str, name: str, code: str, instances: list[str] | None = None, reason: str | None = None) -> dict[str, Any]:
        """Make a modified bought part, only after the user allowed it (their Allow on ask_modify_bought's card, or
        their Modify… request): parts/<name>.py with `PART = modified(component, by=<maker>,
        process=Machined(...)|Turned(...), changes=[...], why=...)` and `result = PART.builder(modify=fn).part()`
        (fn takes the bought part's solid in its own coordinates and returns it with material removed only). Every
        instance of the component (or only `instances`) becomes an instance of the new part, as one undoable step;
        its frames are the component's. Returns the changes with what Gusset measures for each, any change the list
        does not name, DFM (only the faces the changes made) and joints on faces to check. Follow the
        gusset:gusset-modified-bought skill."""
        return call("modify_bought", component=component, name=name, code=code, instances=instances, reason=reason)

    @server.tool(structured_output=True)
    def fix_position(component: str, at: list[float] | None = None, rotate: list[float] | None = None,
                     release: bool = False, comes_from: Any = None,
                     intent: str | None = None, together: list[str] | None = None, reason: str | None = None) -> dict[str, Any]:
        """Hold a component at a position in the world (fixed=True, drawn with an anchor) instead of by a joint:
        only the position the user allowed after ask_position (Gusset refuses any other). release=True takes the
        position away (it floats until a joint places it), e.g. before you join it after all. `comes_from`: the way the part this places or moves comes in, as the user watches it join: a world direction [x, y, z] from its place toward where it comes from, or "+x", "-y", "above", "below". Work it out from what the part is and how it is fitted: a screw or bolt from its head's side (its tip leads, never head first), a nut or washer from the screw's tip, a part on a face from outside the face, a shaft from the end it slides in from. Shown only, never written to a file. Required in a task whenever a call places or moves a part (not a release, a place without a target, or a constraint between two references)."""
        return call("fix_position", component=component, at=at, rotate=rotate, release=release, comes_from=comes_from, intent=intent, together=together, reason=reason)

    @server.tool(structured_output=True)
    def set_joint_value(name: str, value: Any = None, angle: float | None = None, position: float | None = None,
                        angles: list[float] | None = None, reason: str | None = None) -> dict[str, Any]:
        """Pose a joint: value is the angle (deg) of a revolute joint or the position (mm) of a linear
        one; cylindrical takes angle and position, ball angles [rx, ry, rz]. Must be inside its limits."""
        return call("set_joint_value", name=name, value=value, angle=angle, position=position, angles=angles, reason=reason)

    @server.tool(structured_output=True)
    def remove(name: str, reason: str | None = None) -> dict[str, Any]:
        """Remove a component instance (with the joints that use it) or a joint from assembly.py."""
        return call("remove", name=name, reason=reason)

    @server.tool(structured_output=True)
    def fasten(screw: str, hole: Any, seat: Any = None, name: str | None = None, depth: float = 0.0,
               holds: str | None = None, comes_from: Any = None,
               intent: str | None = None, together: list[str] | None = None, reason: str | None = None) -> dict[str, Any]:
        """Put a screw into a hole: the screw's axis on the hole's axis and the underside of its head on
        the seat (a planar face around the hole; default: the hole's end facing out along +z). screw is a
        screw instance, or a screw component (a new instance is added). hole is a cylindrical face or
        circular edge ref ("bracket/face/10"). depth sinks the head (counterbore). Rigid, 0 DOF. The screw
        joins the fastened rigid joint it holds: holds=<that joint's name>, or found on its own when the
        hole's part has one such joint (or the screw threads into the other side of one). Its thread must
        end in a tapped hole of the other part, or put a nut on it (add_joint rigid from
        "<screw>/frame/head" to "<nut>/frame/axis", offset = the clamped thickness). `comes_from`: the way the part this places or moves comes in, as the user watches it join: a world direction [x, y, z] from its place toward where it comes from, or "+x", "-y", "above", "below". Work it out from what the part is and how it is fitted: a screw or bolt from its head's side (its tip leads, never head first), a nut or washer from the screw's tip, a part on a face from outside the face, a shaft from the end it slides in from. Shown only, never written to a file. Required in a task whenever a call places or moves a part (not a release, a place without a target, or a constraint between two references)."""
        return call("fasten", screw=screw, hole=hole, seat=seat, name=name, depth=depth, holds=holds,
                    comes_from=comes_from, intent=intent, together=together, reason=reason)

    @server.tool(structured_output=True)
    def check_assembly(motion: bool = True) -> dict[str, Any]:
        """Run the assembly checks: DOF per joint and in total, floating components (not connected to
        the grounded one), loop consistency (a joint that closes a loop must fit; the mismatch in mm
        and degrees), interference at the current pose and sampled over each joint's range of motion
        (colliding components, faces and joint values), the dimensions and constraints, and `redundant`: datums,
        dimensions and constraints that define nothing the rest does not (remove the ones you added)."""
        return call("check_assembly", motion=motion)

    @server.tool(structured_output=True)
    def add_dimension(name: str, a: Any, b: Any = None, kind: str | None = None, value: float | None = None,
                      tol: float | None = None, reason: str | None = None) -> dict[str, Any]:
        """Add a dimension to assembly.py, drawn in the viewport at all times: the distance between two refs
        (points, axes, planes: a swing arm's pivot to its axle), the angle between two axes or planes (kind
        "angle", degrees), or the diameter or radius of one round face or edge (kind "diameter" or "radius").
        Refs as for joints, best a datum: "inst/datum/<name>", "inst/frame/<name>", "inst/face/<n>", "inst/edge/<n>",
        a corner "inst/vertex/<n>" or a point on an edge "inst/edge/<n>/mid" (start, mid, end, center).
        value makes it a driving dimension, a design target held within tol (mm or degrees; default
        data/annotations.toml): when an edit breaks it, the assembly.constraint check is an error. Without value it
        is a variable (reference) dimension, display only. A driving dimension on the assembly's reference geometry
        ("ref:<name>") places it: the reference moves so it holds (one that over-defines it is refused), and a
        dimension on a reference line alone is its length. The same name replaces it; remove(name) deletes it.
        Returns the measured value and its status."""
        return call("add_dimension", name=name, a=a, b=b, kind=kind, value=value, tol=tol, reason=reason)

    @server.tool(structured_output=True)
    def add_constraint(name: str, kind: str, a: Any, b: Any, tol: float | None = None,
                       about: Any = None, comes_from: Any = None,
                       intent: str | None = None, together: list[str] | None = None, reason: str | None = None) -> dict[str, Any]:
        """Add a constraint to assembly.py, drawn as a symbol between its two refs at all times: kind "parallel",
        "perpendicular" (axes and planes), "coaxial" (two axes on one line) or "coincident" (a point on a point,
        axis or plane; an axis in a plane; two planes in one), "midpoint" (a point at a reference line's middle),
        "equal" (two reference lines of one length) or "symmetric" (a and b, two points, two axes or lines or two
        planes, mirror images about the plane, axis or line given as about; about an axis is a half turn about it,
        a sketch's centreline mirror when all lie in one plane). Every solve checks it at the current pose within
        tol (mm and degrees); one that does not hold is an assembly.constraint error. A reference, and a component
        with freedom left (a floating one in all six, a jointed one through its joints' free values), moves so it
        holds; assembly.py keeps where they start. Refs as for add_dimension.
        The same name replaces it; remove(name) deletes it. Returns whether it holds and how far off. `comes_from`: the way the part this places or moves comes in, as the user watches it join: a world direction [x, y, z] from its place toward where it comes from, or "+x", "-y", "above", "below". Work it out from what the part is and how it is fitted: a screw or bolt from its head's side (its tip leads, never head first), a nut or washer from the screw's tip, a part on a face from outside the face, a shaft from the end it slides in from. Shown only, never written to a file. Required in a task whenever a call places or moves a part (not a release, a place without a target, or a constraint between two references)."""
        return call("add_constraint", name=name, kind=kind, a=a, b=b, tol=tol, about=about, comes_from=comes_from, intent=intent, together=together, reason=reason)

    @server.tool(structured_output=True)
    def set_dimension(name: str, value: float | None = None, tol: float | None = None,
                      variable: bool = False, reason: str | None = None) -> dict[str, Any]:
        """Make a dimension driving (value, or without one what it measures now, held within tol) or variable
        (variable=True: display only), or give a driving dimension a new value. A new value the model does not
        meet yet is an assembly.constraint error until you change the model so it holds."""
        return call("set_dimension", name=name, value=value, tol=tol, variable=variable, reason=reason)

    @server.tool(structured_output=True)
    def rename_annotation(name: str, new_name: str, reason: str | None = None) -> dict[str, Any]:
        """Rename a dimension, constraint or reference point, axis, plane or line in assembly.py."""
        return call("rename_annotation", name=name, new_name=new_name, reason=reason)

    @server.tool(structured_output=True)
    def rename_datum(part: str, name: str, new_name: str, reason: str | None = None) -> dict[str, Any]:
        """Rename a datum of a part (its DATUMS entry in parts/<part>.py) or a component ([datums] in its
        component.toml) that no joint, dimension or constraint uses; refused while one does. Rebuilds it."""
        return call("rename_datum", part=part, name=name, new_name=new_name, reason=reason)

    @server.tool(structured_output=True)
    def remove_datum(part: str, name: str, reason: str | None = None) -> dict[str, Any]:
        """Remove a datum of a part (its DATUMS entry) or a component ([datums]) that no joint, dimension or
        constraint uses; refused while one does. Rebuilds it."""
        return call("remove_datum", part=part, name=name, reason=reason)

    @server.tool(structured_output=True)
    def add_reference(name: str, kind: str, on: Any = None, near: Any = None, along: str | None = None,
                      about: str | None = None, joins: list[Any] | None = None, reason: str | None = None) -> dict[str, Any]:
        """Add a reference point, axis, plane or line of the assembly (kind), placed on a plane and left floating:
        on is a primary plane ("top" XY, "front" XZ, "right" YZ), a part's flat face ("bracket/face/7": it follows
        the face when the part changes), a part's plane datum ("arm/datum/centre") or a reference plane
        ("ref:plane_1"). The driving dimensions and constraints on it place it, solved on every change. near is only
        where it starts: a point or axis [u, v] on the plane (Top: x, y; Front: x, z; Right: y, z; a face parallel to
        one of them the same, measured from the world origin's foot on it; a slanted face u along its longest
        straight edge, v across it); a plane its offset (or [offset, tilt] with about); a line its two ends
        [[u, v], [u, v]]. An axis is square to the plane (along "normal") or lies in it (along one of its axes, those
        letters); a plane is parallel to it, or
        tilts about one of its axes (about). It never changes a part; add_dimension and add_constraint measure to it
        as "ref:<name>" ("ref:top" a primary plane, "ref:origin" the origin; a line's ends "ref:<name>/start", "/mid",
        "/end"; a dimension on a line alone is its length). The same name replaces it; remove(name) deletes it and what
        measures to it. It needs no part: in a project with none it creates assembly.py. joins hold it coincident with
        each ref, in the same step (["ref:origin"]: a point there, or an axis through it; an axis can also lie along
        an axis square to its plane or in a plane square to it); a join can name its constraint instead,
        {"constraint": "coaxial"|"coincident"|"parallel"|"perpendicular", "to": ref} or
        {"constraint": "symmetric", "between": [ref, ref]}. An axis from geometry has on=null and near
        [[x, y, z], [dx, dy, dz]] (world), held by its joins: coaxial with a round face ("shaft/face/3"); coincident
        with a straight edge; coincident with two circles' centres ("plate/edge/4/center"); parallel to one of two
        parallel edges and symmetric between them; or coincident with a point and parallel to an edge or
        perpendicular to a flat face."""
        return call("add_reference", name=name, kind=kind, on=on, near=near, along=along, about=about, joins=joins, reason=reason)

    @server.tool(structured_output=True)
    def add_polyline(on: Any, points: list[Any], joins: list[dict[str, Any]] | None = None,
                     names: list[str] | None = None, reason: str | None = None) -> dict[str, Any]:
        """Add a chain of reference lines on a plane (on: "top", "front", "right", a part's flat face
        "bracket/face/7", a plane datum or "ref:plane_1", as add_reference takes it), as the Line tool draws
        one: points are its vertices [u, v] in order; each line runs from one to the next (line_1, line_2... or
        names), and each end is held coincident with the next line's start. joins hold a vertex coincident with
        something else: [{"at": 2, "to": "bracket/edge/12"}] (a part's straight edge crossing the plane pins it
        there; a face, vertex, datum or "ref:<name>" as for add_constraint), or {"at": 3, "to": {"vertex": 0}} to
        close the chain. Each line floats on its plane like add_reference's line. One undoable step."""
        return call("add_polyline", on=on, points=points, joins=joins, names=names, reason=reason)

    @server.tool(structured_output=True)
    def export_bom(kind: str = "all") -> dict[str, Any]:
        """Write the bill of materials to exports/bom.csv and exports/bom.md (kind: all, csv, md):
        one line per part or component with its quantity (instances); made parts with process and
        material, bought parts with vendor, part number or library generator and order reference."""
        return call("export_bom", kind=kind)

    # ------------------------------------------------------------------ bridge
    @server.tool(structured_output=True)
    def bridge_context(selection: list[Any] | None = None, load: dict[str, Any] | None = None) -> dict[str, Any]:
        """Everything a bridge between components needs, computed from the selection (default: the user's
        current selection; or refs like "bearing", "base_plate/face/11"): each component's role (support:
        connected to ground; supported: floating), its attachment (a face's frame, or for a body its natural
        mounting faces and frames: a bearing's outer ring and axis, a plate's face toward the other part), the
        gap and straight-line span, the bridge frame, keep-out boxes of every other component swept over its
        joints' motion, the default process from the parts being joined and the alternatives, fasteners that
        fit (library screws, PEM nuts for the sheet thickness, tapped holes), the default load for the
        stiffness estimate, and the templates that apply with their default parameters. Selections must be
        components or faces/edges of components. load: {force: N} or {mass_kg}, optional direction."""
        return call("bridge_context", selection=selection, load=load)

    @server.tool(structured_output=True)
    def propose_bridge(variants: list[dict[str, Any]] | None = None, selection: list[Any] | None = None,
                       load: dict[str, Any] | None = None, supported: str | None = None) -> dict[str, Any]:
        """Build and evaluate 2-3 bridge variants (on different processes) in a staging area, never in parts/,
        and show them to the user as cards and ghosts. Each variant: {"template": "sheet_z_bracket" |
        "machined_block" | "printed_tower" | "tube_strut", "params": {...}, "name"?, "description"?} or your own
        {"code": part file in bridge coordinates, "holes": [{"at": [x, y], "size": "M4"}], "edits": [{"part",
        "find", "replace"}]}. Gusset adds the rigid joints (exact frames, so the supported component stays put),
        the support's mounting features for each hole (PEM nuts in sheet metal, tapped holes in machined parts)
        and library screws. Returns per variant: process, material, mass_g, flex_mm (FE deflection under the
        stated load, an estimate), DFM, interference with the keep-out (now and over motion), fasteners,
        changes to bridged parts, checks (DOF before/after, floating) and the part code. Omit variants for the
        applicable templates' defaults."""
        return call("propose_bridge", variants=variants, selection=selection, load=load, supported=supported)

    @server.tool(structured_output=True)
    def apply_bridge(variant: str, bridge: str | None = None, reason: str | None = None) -> dict[str, Any]:
        """Apply a proposed variant (its letter) as one undoable history step: the new part, its rigid joints,
        the screws, the bridged parts' new features. Rebuilds, then reports DFM of the new and changed parts and
        the assembly checks (interference now and over motion, DOF, floating) and the BOM. Rolls everything
        back if any file fails to run. In the app, this stages the variant in your task for review and
        does not apply the task to the project."""
        return call("apply_bridge", variant=variant, bridge=bridge, reason=reason)

    # -------------------------------------------------------------------- tasks
    @server.tool(structured_output=True)
    def preview_staged() -> dict[str, Any]:
        """Show your task's current staged model in the app viewport, including part and assembly changes.
        Leaves any diff view and works before proposing, even with new DFM errors. Does not change project files,
        submit the task, or approve it. Use render_view separately if you need an image."""
        return call("preview_staged")

    @server.tool(structured_output=True)
    def propose_task(title: str, summary: str = "", changes: list[dict[str, Any]] | None = None) -> dict[str, Any]:
        """Propose your task (everything you changed, staged in the task's copy of the project) for the user's
        review. Gusset shows it as a brief card at the top of your conversation: a picture of each part, its
        process, material and maker, and how it is joined, with Approve and Reject. You never apply it. New build,
        DFM or assembly errors make it "blocked" (no Approve) until they are fixed.
        title: short and imperative. summary: one or two sentences.
        changes: one entry per change the user should see: {"part": <part or component, or "assembly" for a joint,
        fastener or component added, removed or moved: name it in "what">, "what":
        "<from -> to, with numbers>", "why": "<short reason>", "mark": "<the number of the user's markup region it answers>",
        "where": <optional: [x, y, z] in the part's own coordinates, or "face/<n>" of the staged part>}. Gusset diffs
        each part's geometry and pins every change on the task's diff with your note's number, and lists any change
        no note explains as Unexplained. Every part or component you add, remove or change needs a note, and one
        added or removed needs a "why": it refuses a proposal without them and lists each. Returns the revision with
        what changed per part and in the assembly and Gusset's checks of your notes."""
        return call("propose_task", title=title, summary=summary, changes=changes)

    @server.tool(structured_output=True)
    def show_part_options(part: str, options: list[dict[str, Any]], problem: str = "") -> dict[str, Any]:
        """Show the user one card in your conversation for a part that needs a choice: the problem (if any;
        Gusset adds any as-drawn DFM errors) and the recommended edit and alternatives.
        options: [{"label": "<short choice>", "what": "<the change, with numbers>", "why": "<one line>",
        "code": "<the whole part file for this option; omit for the part as staged now>"}]. Gusset builds every
        option in a scratch copy (nothing is staged), runs its DFM and renders the edit against the geometry it
        changes (STEP or accepted rebuild); the user can open each option's diff in the viewport.
        Stage the option you recommend (edit_part)
        before calling this, so it shows as staged. Include viable alternatives that leave the shape unchanged
        (e.g. another material, maker, process or setup). If you offer a geometry change for a STEP import,
        include Keep as drawn with the unedited STEP or unedited rebuild, and say whether it leaves blockers.
        Omitting code uses the staged version, not the original. Calling this again replaces the card. Returns each option's
        build, DFM and the changes Gusset measured."""
        return call("show_part_options", part=part, options=options, problem=problem)

    @server.tool(structured_output=True)
    def show_ready_parts(parts: list[str]) -> dict[str, Any]:
        """Show the user one card for the parts that need no change: each part's picture, its process, maker,
        material and stock, and every material its maker offers that fits it (from Gusset's data). A click on a
        material sends you set_material(part, material)."""
        return call("show_ready_parts", parts=parts)

    @server.tool(structured_output=True)
    def use_part_option(part: str, option: int, reason: str | None = None) -> dict[str, Any]:
        """Stage one option of a part's card (0-based, as show_part_options listed them): its code becomes the
        part's file in your task. The user's click on an option sends you this call; then check DFM and the assembly
        and propose_task with a note."""
        return call("use_part_option", part=part, option=option, reason=reason)

    @server.tool(structured_output=True)
    def set_material(part: str, material: str, reason: str | None = None) -> dict[str, Any]:
        """Change a part's material (its process's material=): one undoable step, rebuilt; its stock and DFM follow
        the material at the same maker. Pick from materials(process=..., maker=...)."""
        return call("set_material", part=part, material=material, reason=reason)

    @server.tool(structured_output=True)
    def step_faces(part: str) -> dict[str, Any]:
        """Every face of a STEP-imported part's or bought STEP component's solids with its exact surface, in STEP coordinates (mm): kind, area,
        centroid, a plane's point and normal, a cylinder's/cone's/sphere's/torus's axis and radii, a spline's
        degrees and control points, and its edges' kinds. Faces with the same surface number lie on one surface.
        Read it before you write the part's rebuild() (gusset:gusset-task, "Rebuild every STEP")."""
        return call("step_faces", part=part)

    @server.tool(structured_output=True)
    def set_part_geometry(part: str, use: str, reason: str | None = None) -> dict[str, Any]:
        """Use a STEP-imported part's or bought component's rebuild (use="rebuild") or its STEP (use="step"): one
        undoable step (a part's PART.imported(..., use=...), a component's [geometry] use) and a rebuild. The rebuild
        is used only when it matches the STEP within Gusset's limits; the result's geometry says which is used, how
        far apart they are, or why the STEP is kept. The user's Use STEP / Use rebuild click sends you this call."""
        return call("set_part_geometry", part=part, use=use, reason=reason)

    @server.tool(structured_output=True)
    def component_rebuild(component: str, code: str | None = None, reason: str | None = None) -> dict[str, Any]:
        """Write a bought STEP component's rebuild: code is the whole components/<name>/rebuild.py, defining
        rebuild() that returns the same solid(s) as its model.step, made from first principles in the STEP's
        coordinates (gusset:gusset-task, "Rebuild every STEP"). No code removes it. One undoable step; Gusset builds
        it, compares it with the STEP and returns geometry (used or not, the distance, or why the STEP is kept).
        The STEP stays unchanged. A made part's rebuild goes in its own file (PART.imported(path, rebuild=...))."""
        return call("component_rebuild", component=component, code=code, reason=reason)

    @server.tool(structured_output=True)
    def repair_options(part: str) -> dict[str, Any]:
        """Gusset's verified repair of an imported machined part's sharp internal corners (round them to the end
        mill's radius, with an extra setup when it needs one), as the whole part file: offer it as one option of
        show_part_options. Nothing is staged."""
        return call("repair_options", part=part)

    @server.tool(structured_output=True)
    def try_part(part: str, code: str) -> dict[str, Any]:
        """Try code before you stage it: Gusset builds code as part's whole file in a scratch copy and returns
        whether it builds (with the error), its DFM findings and its size. Nothing is staged and no step is added to
        the task. Use it to test an idea or an API you are unsure of; never edit_part to find out. For a STEP-imported
        part it also returns geometry: whether the rebuild was used and how far it is from the STEP."""
        return call("try_part", part=part, code=code)

    @server.tool(structured_output=True)
    def show_me(title: str, views: list[dict[str, Any]] | None = None) -> dict[str, Any]:
        """Your conversation's Show me's in Gusset's viewport, with a title (this call replaces the last ones).
        Follow the gusset:gusset-show-me skill. A task agent's Show me's are on its Diff, which IS what it staged:
        Gusset shows it as a diff against the project (green added, red removed, orange changed) and updates it as
        you stage with your ordinary tools. The main agent's are on the project (it never stages). views: your Show me's, each {id,
        label, text (one or two sentences), parts: [part, component or instance] | refs: [{component, topology:
        face|edge|body, index}] | point: [x, y, z] with size (mm), notes: [{text, at: ref or [x, y, z]}] (words on
        the geometry), dimensions: [{between: [a, b]} | {of: ref}, with an optional label] (Gusset measures each:
        never write the number)}. A Show me click flies the camera in to it as to one change of a diff (iso to a
        face of what it names), turns the parts in its way see-through and draws its notes and dimensions.
        Link them in your reply as [a label](gusset:view/<id>). Returns the dimensions as measured."""
        return call("show_me", title=title, views=views)

    @server.tool(structured_output=True)
    def start_task(title: str, brief: str = "") -> dict[str, Any]:
        """Dispatcher only: hand the user's request to a new task agent. Gusset opens task T-n (its own staged
        copy of the project and its own conversation) and, when your turn ends, starts its agent with the user's
        message and your brief (what to do, what you already found). Use it for every request that would change the
        project; never make the change yourself."""
        return call("start_task", title=title, brief=brief)

    @server.tool(structured_output=True)
    def message_task(task: str, message: str = "") -> dict[str, Any]:
        """Dispatcher only: send the user's message (and yours) to the open task it belongs to; its agent continues
        that task when your turn ends."""
        return call("message_task", task=task, message=message)

    @server.tool(structured_output=True)
    def list_tasks() -> dict[str, Any]:
        """Dispatcher only: the open tasks (id, title, status, the parts they touch) and the recent closed ones."""
        return call("list_tasks")

    @server.tool(structured_output=True)
    def get_task(task: str | None = None) -> dict[str, Any]:
        """A task (default: the open one, else the newest): its request, status, revisions with their parts and
        notes, and the user's feedback on each (their note and marks with the faces under each mark)."""
        return call("get_task", task=task)

    @server.tool(structured_output=False)
    def view_markup(task: str | None = None) -> Image:
        """The picture the user marked up for a task (default: the open one, or the marks sent with a new request):
        the view as they saw it with their pen lines and loops, each numbered in drawing order."""
        result = call("view_markup", task=task)
        return Image(data=base64.b64decode(result["png_base64"]), format="png")

    @server.tool(structured_output=True)
    def versions(part: str | None = None) -> dict[str, Any]:
        """A part's versions, oldest first: its built shape after every change that touched it, each linked to
        its task (T-n) or edit, current, applied or undone. Without a part: every part's current version."""
        return call("versions", part=part)

    @server.tool(structured_output=True)
    def part_diff(part: str, from_version: int | None = None, to_version: int | None = None) -> dict[str, Any]:
        """What changed in a part's shape, measured by Gusset: material added and removed (mm³, where) and changed
        holes and bosses ("hole Ø8.5 → Ø10.5", "hole Ø5.5 moved 2 mm ×2"), as numbered changes. In a task without
        versions: the original import (if added in this task) or the project's build against your staged one.
        Otherwise between two versions (default: the current one and the one before)."""
        return call("part_diff", part=part, from_version=from_version, to_version=to_version)

    @server.tool(structured_output=True)
    def undo(steps: int = 1, force: bool = False, reason: str | None = None) -> dict[str, Any]:
        """Undo the last history step(s): a part edit, an assembly edit or a whole bridge. Every file the step
        changed is restored byte-for-byte and the project rebuilds."""
        return call("undo", steps=steps, force=force, reason=reason)

    @server.tool(structured_output=True)
    def redo(steps: int = 1, force: bool = False, reason: str | None = None) -> dict[str, Any]:
        """Redo undone history step(s)."""
        return call("redo", steps=steps, force=force, reason=reason)

    @server.tool(structured_output=True)
    def history(limit: int = 20) -> dict[str, Any]:
        """The project's history steps, newest first, with what undo and redo would do."""
        return call("history", limit=limit)

    # ------------------------------------------------------------------ catalog
    @server.tool(structured_output=True)
    def catalog_search(query: str, category: str | None = None, limit: int = 10,
                       catalog: str | None = None, family: str | None = None,
                       filters: dict[str, str] | None = None) -> dict[str, Any]:
        """Search the catalogs of bought parts. Without catalog: Gusset's built-in parametric catalog offline
        (bd_warehouse and Gusset's own generators: bearings, screws, nuts, washers, heat-set inserts, O-rings,
        retaining rings, keys, gears, sprockets, couplings, collars, shafts, NEMA steppers, T-slot and V-slot
        extrusions, PEM hardware, pipe, flanges), the user's My library and their local catalogs, plus how to run
        each catalog searched on Enter. The query is text with parameters: "deep groove bearing 10 mm bore sealed", "M4 x 12
        socket head", "nema 17", "608", "2020 extrusion 300 mm". Returns ranked entries (id, title, specs, choices such
        as length or seals, the McMaster order term as text), "vendors" (each vendor's search term and what it can do
        now) and "catalogs". "unmatched" on a result and exact=false mean the built-in catalog lacks it. catalog=<id>
        searches that one catalog. catalog="mcmaster" searches McMaster-Carr's own catalog (a few seconds): parts with
        part number, McMaster's price basis ("$13.23 per pack of 100") and specs, each with drop (vendor_fetch_cad
        brings its STEP in); a broad query ("608 bearing") lists product families instead (families: title, count):
        search again with family=<a title>, or with more specific words ("ball bearing 8 mm shaft 22 mm od"). Its rows
        come in McMaster's order, not by the query's sizes: filters={<spec column>: <value>} narrows them on McMaster's
        side by the columns the rows' specs show, e.g. {"Thread Size": "M3", "Lg.": "10"} (several at once). An
        agentic catalog runs a search agent with a background browser (it takes a while). Run a vendor's search when
        the built-in catalog lacks the part or the user asks. category: bearing, screw, nut, washer, insert, motor,
        extrusion, shaft, coupler, gear, ..."""
        return call("catalog_search", query=query, category=category, limit=limit, catalog=catalog, family=family,
                    filters=filters)

    @server.tool(structured_output=True)
    def catalogs(catalog: str | None = None) -> dict[str, Any]:
        """The catalogs the Components panel searches (all at once, grouped by catalog): Gusset's built-in ones
        (bd_warehouse, My library, McMaster-Carr) and the user's own, with their kind, source and settings; with
        catalog=<id>, its whole definition and the catalog file format (schema)."""
        return call("catalogs", catalog=catalog)

    @server.tool(structured_output=True)
    def catalog_save(catalog: str, definition: dict[str, Any], replace: bool = False) -> dict[str, Any]:
        """Add a catalog or customize one, when the user asks: written to the user's own catalogs folder (an update
        of Gusset never overwrites it), not to the project. definition: the catalog's fields (see catalogs(<id>)'s
        schema): name, kind "local" ([[part]] list: title, part_number, url, specs, keywords, and component or
        step for Drop in) or "agentic" (prompt: how to search the site; hosts: the only sites its background
        browser may open; start_url with {query}; max_pages, results, model ...), vendor, order, enabled. For a
        built-in catalog's id give only the fields to change (enabled=false hides it); the fields are merged into
        the user's earlier changes unless replace=true."""
        return call("catalog_save", catalog=catalog, definition=definition, replace=replace)

    @server.tool(structured_output=True)
    def catalog_remove(catalog: str) -> dict[str, Any]:
        """Remove one of the user's catalogs, or the user's changes to a built-in catalog (it is as shipped again).
        Only when the user asks."""
        return call("catalog_remove", catalog=catalog)

    @server.tool(structured_output=True)
    def skills(name: str | None = None) -> dict[str, Any]:
        """The agent's skills: Gusset's built-in ones (gusset:*) and the user's own (user:*, in every project, each
        with whether it loads and why not), plus what this task staged; with name, one skill's description and
        instructions. Gusset's built-in skills take precedence over the user's."""
        return call("skills", name=name)

    @server.tool(structured_output=True)
    def skill_save(name: str, description: str, body: str, reason: str | None = None) -> dict[str, Any]:
        """Add or change one of the user's own skills, when the user asks you to (or agrees that you remember how
        they want something done in every project). name: a-z, 0-9 and hyphens, not a built-in skill's (they take
        precedence). description: what it is for and when to use it (one or two sentences: the agent reads it to
        decide when to load the skill). body: the instructions in Markdown, short and concrete; Gusset writes the
        frontmatter. To change one, read it with skills(name) and save it whole. In the app it is staged in your
        task: propose_task with a note (part "project") and only the user's Approve saves it for them. Never put a
        rule here that contradicts Gusset's rules or skills."""
        return call("skill_save", name=name, description=description, body=body, reason=reason)

    @server.tool(structured_output=True)
    def skill_remove(name: str, reason: str | None = None) -> dict[str, Any]:
        """Remove one of the user's own skills, only when the user asks (in the app: staged in your task, removed
        on Approve). Built-in skills cannot be removed."""
        return call("skill_remove", name=name, reason=reason)

    @server.tool(structured_output=True)
    def place(component: str, size: str | None = None, name: str | None = None, choices: dict[str, Any] | None = None,
              target: Any = None, joint: str | None = None, frame: str | None = None, offset: Any = None,
              flip: bool | None = None, at: list[float] | None = None, rotate: list[float] | None = None,
              ground: bool = False, use: str | None = None,
              title: str | None = None, comes_from: Any = None,
              intent: str | None = None, together: list[str] | None = None, reason: str | None = None) -> dict[str, Any]:
        """Drop a bought component into the project and the assembly as one undoable step. component: a
        catalog id from catalog_search ("bearing_deep_groove/M10-26-8", or a family with size), "lib:<name>"
        from My library, or a component the project has (an imported STEP). choices: {"length": 12} for a
        screw, {"seal": "2RS"} for a bearing. target: a face, edge or frame of another component (the
        selection's reference, or "plate/face/13", "stepper/frame/shaft_tip"): Gusset adds the joint its
        mounting rule suggests - a bearing in a bore is rigid with its outer ring on the bore axis, a screw in a
        hole is fastened, a stepper on a face sits on it with its pilot centred on the pilot hole, a coupling or
        collar slides onto a shaft from its tip. joint overrides the type (e.g. "revolute"), frame the
        component's frame, offset/flip adjust it. Without a target the component floats beside the assembly
        (the first one is grounded) until a joint places it; at/rotate are for the grounded one only (a position for
        any other is refused: ask_position). Returns the joint, why, and the DOF and floating check. `title` (its plain-English name, e.g. "Lead screw end bearing") and `use` (what it does in this design, e.g. "holds the lead screw's free end so it spins true"): required in a task; the user watches the part join the assembly in a bubble with them. `comes_from`: the way the part this places or moves comes in, as the user watches it join: a world direction [x, y, z] from its place toward where it comes from, or "+x", "-y", "above", "below". Work it out from what the part is and how it is fitted: a screw or bolt from its head's side (its tip leads, never head first), a nut or washer from the screw's tip, a part on a face from outside the face, a shaft from the end it slides in from. Shown only, never written to a file. Required in a task whenever a call places or moves a part (not a release, a place without a target, or a constraint between two references)."""
        return call("place", component=component, size=size, name=name, choices=choices, target=target,
                    joint=joint, frame=frame, offset=offset, flip=flip, at=at, rotate=rotate, ground=ground, use=use,
                    title=title, comes_from=comes_from, intent=intent, together=together, reason=reason)

    @server.tool(structured_output=True)
    def new_mock(name: str, code: str, attach: list[dict[str, Any]], instance: str | None = None,
                 use: str | None = None, title: str | None = None, comes_from: Any = None,
                 intent: str | None = None, together: list[str] | None = None, reason: str | None = None) -> dict[str, Any]:
        """Add a mock part: a stand-in for a part whose vendor or maker is not decided yet (the user asked for a
        mock, or no catalog or vendor part is chosen), modelled from scratch around its attach points, as one
        undoable step. code: parts/<name>.py with `PART = mock("what it is, its rough size and interfaces",
        becomes="bought"|"sheet_metal"|"tube"|"machined"|"turned"|"printed"|"cast"|"either", mass=<kg or None>)`, plain
        build123d (no builder) assigned to `result`, and `FRAMES = {...}` naming at least one attach point in its
        own coordinates. Keep the interfaces real (mounting face and holes, shaft, ports) and the rest a simple
        envelope. attach: at least one {"frame": <a FRAMES name>, "to": <a face, edge or frame of another
        component: the user's selection or "plate/face/4", "coupler/frame/bore_b">, "type": "rigid" (default) |
        "revolute" | ..., "offset", "flip", "angle", "name"}; the first places the mock, each further one closes a
        loop the assembly checks. Returns the mock's size, attach points, joints and the assembly's checks. A mock
        has no maker, DFM rules or quote; the BOM lists it as to be decided. Give `comes_from` for this attachment
        (required in a task, a world direction toward where it comes from, e.g. "above" or [1, 0, 0]). `title` (its plain-English name, e.g. "Lead screw end bearing") and `use` (what it does in this design, e.g. "holds the lead screw's free end so it spins true"): required in a task; the user watches the part join the assembly in a bubble with them."""
        return call("new_mock", name=name, code=code, attach=attach, instance=instance, use=use,
                    title=title, comes_from=comes_from, intent=intent, together=together, reason=reason)

    @server.tool(structured_output=True)
    def mocks() -> dict[str, Any]:
        """The project's mock parts (source not decided): what each stands in for, what it becomes, its size,
        mass, attach points, instances, joints and the assembly checks on it."""
        return call("mocks")

    @server.tool(structured_output=True)
    def collect_group(intent: str, members: dict[str, dict[str, str]], vendor: str = "mcmaster",
                      extras: dict[str, dict[str, str]] | None = None, reason: str | None = None) -> dict[str, Any]:
        """Collect all bought replacements for one assembly job BEFORE placing any. One pivot stack includes
        bushings, thrust washers, shims, bolt and nut on both sides. members maps each mock PART (not instance)
        to {part_number, title, use} or {component, title, use} for an existing project component.
        extras maps NEW instance names (e.g. spacers for a longer stock bolt) to the same fields. Uses
        vendor_fetch_cad once per missing model. Returns vendor data, exact seats, mock and bought frames,
        instance poses and world joints for place_group. On failure retry the corrected list, reusing successes."""
        return call("collect_group", intent=intent, members=members, vendor=vendor, extras=extras, reason=reason)

    @server.tool(structured_output=True)
    def place_group(intent: str, comes_from: dict[str, Any], frames: dict[str, dict[str, Any]] | None = None,
                    frame_map: dict[str, dict[str, str]] | None = None,
                    joints: dict[str, dict[str, Any]] | None = None,
                    extras: dict[str, dict[str, Any]] | None = None, reason: str | None = None) -> dict[str, Any]:
        """Place a complete collect_group in ONE solve, retaining every joint. Repeat intent. comes_from maps
        EVERY INSTANCE name to a world direction toward its starting side (e.g. left "-x", right "+x").
        frames maps mock PART name to {frame name: {origin, z, x?, kind?} or "face/2"} in STEP coordinates.
        frame_map maps mock PART to {mock frame: bought frame}, unnecessary for same names. joints maps existing
        placing JOINT names to edits {join?, offset?, offset_rotate?, flip?}, including pressed or clamped joins.
        extras maps each collected NEW instance to {target: existing host ref, frame: local frame, join,
        offset?, offset_rotate?, flip?} for its rigid joint. Include its frames and comes_from by new name too.
        Returns placements by joint and solved checks. A failed fit can be retried without collecting again."""
        return call("place_group", intent=intent, comes_from=comes_from, frames=frames, frame_map=frame_map,
                    joints=joints, extras=extras, reason=reason)

    @server.tool(structured_output=True)
    def lock_mock(part: str, component: str, frame_map: dict[str, str] | None = None, size: str | None = None,
                  choices: dict[str, Any] | None = None, comes_from: Any = None,
                  intent: str | None = None, together: list[str] | None = None, reason: str | None = None) -> dict[str, Any]:
        """For multiple replacements use collect_group and place_group instead. For repeated instances,
        comes_from must be a map of each instance name to its direction. Lock a mock down to a bought component once the user has chosen it, as one undoable step: component
        is a catalog id, "lib:<name>" or a component the project has (an imported STEP; give it frames with
        component_frames first). Every instance of the mock becomes the component and each joint on a mock
        attach point moves to the component's frame: frame_map {mock frame: component frame} (same-named frames
        map themselves). The mock's file is removed. Returns the size change per instance and the assembly
        checks. To lock a mock down to a made part instead, rewrite it with edit_part as made(by=...,
        process=...) through its process's builder, keeping FRAMES (compare_makers(process=..., material=...)
        first). `comes_from` (required in a task): the way the bought part comes into the mock's place as the user
        watches it, a world direction [x, y, z] from its place toward where it comes from, or "+x", "-y", "above",
        "below". Work it out from what the part is and how it is fitted: a pump onto its feet from above, a motor
        onto its face from outside that face, a shaft from the end it slides in from. Shown only, never written to a
        file."""
        return call("lock_mock", part=part, component=component, frame_map=frame_map, size=size, choices=choices,
                    comes_from=comes_from, intent=intent, together=together, reason=reason)

    @server.tool(structured_output=True)
    def import_step(path: str, name: str | None = None, vendor: str = "mcmaster", part_number: str | None = None,
                    description: str | None = None, url: str | None = None, use: str | None = None,
                    title: str | None = None,
                    intent: str | None = None, together: list[str] | None = None, reason: str | None = None) -> dict[str, Any]:
        """Import a STEP file the user downloaded or dropped (a local path; never a URL) as a bought
        component of this project: components/<name>/model.step and component.toml with provenance (vendor
        "mcmaster" needs the part number; the product page is kept as text; McMaster's model is git-ignored),
        units converted to mm, several solids as one component, healed. Gusset proposes joint frames
        (bore, outer, bottom, top, hole_n) and a spec card (bore, OD, width, thread) from the geometry; refine
        them with component_frames. The file stays in this project. Then place(name, target=...) adds it, or
        lock_mock(mock, name) puts it in a mock's place. `title` (its plain-English name, e.g. "Lead screw end bearing") and `use` (what it does in this design, e.g. "holds the lead screw's free end so it spins true"): required in a task; the user watches the part join the assembly in a bubble with them."""
        return call("import_step", path=path, name=name, vendor=vendor, part_number=part_number,
                    description=description, url=url, use=use, title=title, intent=intent, together=together, reason=reason)

    @server.tool(structured_output=True)
    def inspect_step_parts(path: str) -> dict[str, Any]:
        """Inspect a local made STEP before importing. Returns every solid (1-based), bounds, volume, surface
        types, sheet thickness and bends, recognizable tube profile, measured section/diameters, wall,
        straight axial length or individual bend radii and angles, uncut centreline length when measurable,
        cut, hole, slot, miter, cope and bend hints (or why tube recognition failed), and candidate
        turning dimensions and coaxial area. World bounds aren't a diameter or developed bend length.
        Geometry does not identify the material. Does not change project files."""
        return call("inspect_step_parts", path=path)

    @server.tool(structured_output=True)
    def import_step_parts(path: str, parts: list[dict[str, Any]], reason: str | None = None) -> dict[str, Any]:
        """Stage a whole made STEP as separate parts in one operation. Use inspect_step_parts first. parts must
        cover every numbered solid once: [{solid, name, process, material, maker?, description?, thickness?,
        bar_diameter?, technology?, setups?, orient?, profile?, size?, wall?}]. Use a specific confirmed or suggested material for each
        part and sheet_metal, tube, machined, turned or printed for process. The material must be valid
        for that process, including project materials. For tube, any supplied profile, outside size and wall
        must match the measured section in mm. All parts are built and placed together,
        keeping the STEP's relative positions and orientations with no invented joints. Returns DFM for each
        part. In a task, you can then stage any geometry or other changes you recommend without a separate
        user selection. Keep the saved STEP files as the original geometry and explain each change. Call
        propose_task even with errors."""
        return call("import_step_parts", path=path, parts=parts, reason=reason)

    @server.tool(structured_output=True)
    def import_part_step(path: str, process: str, maker: str | None = None, material: str | None = None,
                         name: str | None = None, description: str | None = None, thickness: float | None = None,
                         bar_diameter: float | None = None, technology: str | None = None,
                         setups: list[str] | None = None, orient: str | None = None, profile: str | None = None,
                         size: float | list[float] | None = None, wall: float | None = None,
                         use: str | None = None, title: str | None = None,
                         intent: str | None = None, together: list[str] | None = None, reason: str | None = None) -> dict[str, Any]:
        """Import a STEP file the user designed (a local path; never a URL) as a MADE part of this project, not a
        bought component: parts/<name>.step and parts/<name>.py with the provenance header and PART.imported(...).
        process: sheet_metal, tube, printed, machined or turned. maker and material default to the
        project's; sheet thickness and tube profile, outside size and wall are measured from the file. A tube
        plan can supply any of profile, size (diameter/side, or [width, height] for rectangular), and wall
        in mm, but the supplied values must match the geometry. A turned
        part's bar is the smallest stock bar that fits; machined setups default to ["+Z", "-Z"]; orient is a
        printed part's build direction. The file
        must be one solid (otherwise inspect_step_parts and import_step_parts). Builds it with DFM on the file's geometry and adds it to the assembly beside the
        others; one history step. In a task, you can then stage geometry changes in the part code. Do not
        overwrite the saved STEP. `title` (its plain-English name, e.g. "Lead screw end bearing") and `use` (what it does in this design, e.g. "holds the lead screw's free end so it spins true"): required in a task; the user watches the part join the assembly in a bubble with them."""
        return call("import_part_step", path=path, process=process, maker=maker, material=material, name=name,
                    description=description, thickness=thickness, bar_diameter=bar_diameter,
                    technology=technology, setups=setups, orient=orient, profile=profile, size=size, wall=wall, place={},
                    use=use, title=title, intent=intent, together=together, reason=reason)

    @server.tool(structured_output=True)
    def component_frames(component: str, frames: dict[str, Any] | None = None, spec: dict[str, Any] | None = None,
                         remove: list[str] | None = None, propose: bool = False,
                         datums: dict[str, Any] | None = None, reason: str | None = None) -> dict[str, Any]:
        """Show or edit a bought component's joint frames, datums and spec card, stored in its component.toml
        ([frames], [datums], [spec]) so they survive rebuilds. frames and datums: {"name": {"origin": [x, y, z],
        "z": [..], "kind": "axis"|"plane"|"point"}} or {"name": "face/12"} / "edge/4" (a face's or circular edge's
        frame, "@end"/"@mid" for an axis), in the component's own coordinates. A datum is a named axis, plane or
        point the viewport always draws (a hub's axle axis, a mounting face) and a joint frame too. spec: {"bore":
        8, "od": 22, ...} (null removes a key); remove: frame or datum names; propose: re-read a STEP component's
        geometry for Gusset's proposal."""
        return call("component_frames", component=component, frames=frames, spec=spec, remove=remove, propose=propose,
                    datums=datums, reason=reason)

    @server.tool(structured_output=True)
    def my_library(action: str = "list", component: str | None = None, name: str | None = None,
                   vendor: str | None = None) -> dict[str, Any]:
        """The user's own library of STEP parts across projects: action "list", or "add" a project's STEP
        component (an own part or another vendor's) to it. A vendor whose terms keep its CAD in the project is
        refused (McMaster). place("lib:<name>") copies an entry in."""
        return call("my_library", action=action, component=component, name=name, vendor=vendor)

    # ------------------------------------------------------------------ vendors
    @server.tool(structured_output=True)
    def vendor_lookup(vendor: str, part_number: str, price: bool = True) -> dict[str, Any]:
        """Look a known part number up at the vendor (McMaster-Carr: its catalog, no account needed; an addon: its
        API, when configured): description, every specification, the CAD formats it offers and the price breaks.
        Refused when the vendor has no lookup, it is not configured, or its policy forbids it - then give the user
        the product page to download the STEP. Never retry a refusal or a rate limit."""
        return call("vendor_lookup", vendor=vendor, part_number=part_number, price=price)

    @server.tool(structured_output=True)
    def vendor_fetch_cad(vendor: str, part_number: str, name: str | None = None,
                         description: str | None = None, use: str | None = None,
                         title: str | None = None,
                         intent: str | None = None, together: list[str] | None = None, reason: str | None = None) -> dict[str, Any]:
        """For a hardware set use collect_group and place_group instead. Fetch a part's STEP from the vendor and import it into this project as one undoable step
        (provenance: the vendor, part number, product URL, cad_origin "vendor_api"), with proposed frames and
        spec. Then place(name, target=...), or lock_mock(mock, name) to put it in a mock's place. Name it for what
        it is ("pivot_washer", not the part number). Same refusals as vendor_lookup. `title` (its plain-English name, e.g. "Lead screw end bearing") and `use` (what it does in this design, e.g. "holds the lead screw's free end so it spins true"): required in a task; the user watches the part join the assembly in a bubble with them."""
        return call("vendor_fetch_cad", vendor=vendor, part_number=part_number, name=name, description=description,
                    use=use, title=title, intent=intent, together=together, reason=reason)


    return server


def main() -> None:
    build_server().run("stdio")


if __name__ == "__main__":
    main()

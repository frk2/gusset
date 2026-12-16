"""A stand-in for the ``claude`` CLI, for CI. Point ``GUSSET_CLAUDE`` at this file.

It speaks the same headless protocol Gusset uses (sign-in status, stream-json
initialization for model options, and print-mode turns), loads the MCP config it is given, starts
Gusset's MCP server and calls its tools like the real agent would, following a
script chosen by keywords in the prompt. It never contacts any service.

Env:
  FAKE_CLAUDE_LOGGED_OUT=1   report "not signed in"
  FAKE_CLAUDE_NO_MODELS=1    reject model discovery like an older CLI
  FAKE_CLAUDE_LOG=<path>     append one JSON record per run (argv, prompt, env checks, tool calls)
  FAKE_CLAUDE_TURN_GATE=<path> pause a turn after init until this file exists

Gusset's agent processes read their messages as stream-json lines (``--input-format stream-json``); each is a turn
with its own log record, and the process lives until its input closes, as the real CLI's does.
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
import time
import uuid
from pathlib import Path

PLATE_CODE = '''\
from build123d import *
from gusset import made, Machined

PART = made(by="jlccnc", process=Machined(material="6061-T6", stock=(60, 40, 5)), description="60x40x5 plate, four M5 clearance holes")

L, W, T, INSET = 60, 40, 5, 6
m = PART.builder()
m.stock()
top = m.setup("top", "+Z")
top.drill(5.5, through=True, at=[(x, y) for x in (-L / 2 + INSET, L / 2 - INSET) for y in (-W / 2 + INSET, W / 2 - INSET)])

result = m.part()
'''

BRACKET_CODE = '''\
from build123d import *
from gusset import made, SheetMetal

PART = made(by="oshcut", process=SheetMetal(material="5052-H32", thickness=2.0),
            description="L bracket, 40 mm flanges, two M5 clearance holes on each")

sm = PART.builder()
base = sm.base_flange(Rectangle(40, 30, align=(Align.MAX, Align.CENTER)))
wall = sm.edge_flange(base, "+x", length=40)
sm.hole(5.5, at=[(-20, -8), (-20, 8)], on=base)
sm.hole(5.5, at=[(-8, 25), (8, 25)], on=wall)

result = sm.part()
'''

# the agent's first try: holes too close to the bend, which DFM rejects
BRACKET_FIRST_TRY = BRACKET_CODE.replace("at=[(-20, -8), (-20, 8)]", "at=[(-6, -8), (-6, 8)]")

BAD_CODE = '''\
from build123d import *
result = Box(10, 10, 10)
'''

# a new part's plain-English name and what it does: Gusset refuses a task agent's new part without them
WORDS = {"title": "Test part", "use": "shows the guided assembly"}
WAY_TOOLS = {"new_mock", "add_joint", "edit_joint", "fasten", "place", "fix_position", "add_constraint", "lock_mock"}


def with_way(name: str, args: dict) -> dict:
    """A call that places or moves a part with the way it comes in, which a task refuses without
    (gusset.app.incoming.needs_way): this scripted agent's parts come from above."""
    if name not in WAY_TOOLS or "comes_from" in args:
        return args
    if (name == "place" and not args.get("target")) or (name == "fix_position" and args.get("release")):
        return args
    return {**args, "comes_from": "above", "intent": "Fit the test " + str(args.get("name") or name)}


def emit(obj: dict) -> None:
    sys.stdout.write(json.dumps(obj) + "\n")
    sys.stdout.flush()


def say(text: str) -> None:
    emit({"type": "stream_event", "event": {"type": "message_start"}})
    for i in range(0, len(text), 12):
        emit({"type": "stream_event", "event": {"type": "content_block_delta", "delta": {"type": "text_delta", "text": text[i : i + 12]}}})
    emit({"type": "assistant", "message": {"content": [{"type": "text", "text": text}]}})


def arg_value(argv: list[str], flag: str) -> str | None:
    return argv[argv.index(flag) + 1] if flag in argv else None


async def run_turn(argv: list[str], prompt: str, record: dict) -> str:
    from mcp.client import Client
    from mcp.client.stdio import StdioServerParameters

    config = json.loads(open(arg_value(argv, "--mcp-config"), encoding="utf-8").read())
    if "catalog_browser" in config["mcpServers"]:
        return await catalog_turn(argv, prompt, config["mcpServers"]["catalog_browser"], record)
    server = config["mcpServers"]["gusset"]
    agent = (server.get("env") or {}).get("GUSSET_AGENT")
    record["agent"] = agent
    params = StdioServerParameters(command=server["command"], args=server["args"], env=server.get("env"))
    calls = record.setdefault("tool_calls", [])

    async with Client(params) as client:
        available = (await client.list_tools()).tools
        staging = {t.name for t in available if "reason" in t.input_schema.get("properties", {})}
        tools = sorted(t.name for t in available)
        record["tools"] = tools

        async def call(name: str, args: dict) -> tuple[bool, dict | str]:
            args = with_way(name, args)
            if name in staging:
                reason = args.get("intent") or args.get("use") or f"Fit {args.get('name') or name} for this request"
                args = {"reason": reason, **args}
            tid = f"toolu_{uuid.uuid4().hex[:12]}"
            emit({"type": "assistant", "message": {"content": [{"type": "tool_use", "id": tid, "name": f"mcp__gusset__{name}", "input": args}]}})
            result = await client.call_tool(name, args)
            text = "\n".join(getattr(c, "text", "[image]") for c in result.content)
            data = result.structured_content if getattr(result, "structured_content", None) else text
            calls.append({"tool": name, "is_error": bool(result.is_error), "result": data if isinstance(data, dict) else text[:2000]})
            emit({"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": tid, "is_error": bool(result.is_error), "content": [{"type": "text", "text": text[:4000]}]}]}})
            return (not result.is_error), (data if isinstance(data, dict) else text)

        # the scripts match the user's words, not the task note or the main agent's brief Gusset adds
        low = prompt.split("\n\n<gusset-task ", 1)[0].split("\n\n<gusset-brief>", 1)[0].lower()
        if agent == "dispatcher":
            return await dispatch(call, prompt)
        if "<gusset-shortcut>" in prompt:
            return await shortcut(call, prompt)
        if "spare bracket" in low or low.startswith("use a joint for spare"):
            return await spare_bracket(call, low)
        if "press the knob" in low or "may overlap" in low or low.startswith("fix the overlap"):
            return await press_knob(call, low)
        if "I selected Made for this local CAD file." in prompt:
            return await made_step_import(call, prompt)
        if low.startswith("add manufacturer:"):
            return await add_maker(call, prompt)
        if low.startswith("make a skill:"):
            return await save_skill(call, prompt)
        if low.startswith("changes requested on task"):
            return await revise_task(call, prompt)
        if "replace the sleeve bearings and collar" in low:
            return await replace_bearings(call)
        if "gland, grip and knob" in low:
            return await whole_task(call)
        if "raise the cable hole" in low:
            return await raise_hole_task(call)
        if "scratchpad" in low:
            return await scratchpad_task(call)
        if "cable hole" in low:
            return await cable_hole_task(call)
        if "nema 17" in low:
            return await stepper_and_coupler(call)
        if "bearing in this bore" in low:
            return await bearing_into_bore(call, low)
        if "6215" in low:
            return await not_in_catalog(call, low)
        if "search mcmaster" in low:
            return await from_mcmaster(call)
        if low.startswith("bridge:") or "hold this bearing" in low:
            return await bridge(call, low)
        if low.startswith("mock:"):
            return await mock_at_selection(call)
        if low.startswith("apply variant"):
            letter = low.split()[2].strip(".").upper()
            ok, rep = await call("apply_bridge", {"variant": letter})
            if not ok:
                return f"apply failed: {rep}"
            c = rep["checks"]
            return (f"Applied {letter}: {rep['part']} ({rep['tag']}), DFM {rep['dfm'][rep['part']]['errors']} errors; "
                    f"{len(c['interference']) + len(c['motion_interference'])} interference, {c['dof']} DOF, "
                    f"floating {c['floating'] or 'none'}.")
        if low.startswith("undo"):
            ok, out = await call("undo", {})
            return "Undid: " + (out["undone"][0]["title"] if ok else str(out))
        if "bearing" in low and "shaft" in low:
            return await mount_bearing_and_shaft(call)
        if "bad part" in low:
            ok, out = await call("new_part", {**WORDS, "name": "bad", "code": BAD_CODE})
            return "The part was rejected: " + (str(out)[:200] if not ok else "unexpectedly accepted")
        if "selection" in low:
            ok, out = await call("get_selection", {})
            sel = out.get("selection", []) if isinstance(out, dict) else []
            return f"You selected {len(sel)} item(s): " + ", ".join(r.get("id", "?") for r in sel)
        if "bracket" in low:
            await call("list_project", {})
            ok, out = await call("new_part", {**WORDS, "name": "l_bracket", "code": BRACKET_FIRST_TRY})
            errors = out.get("part", {}).get("dfm", {}).get("errors") if isinstance(out, dict) else None
            if ok and errors:
                await call("dfm", {"part": "l_bracket"})
                ok, out = await call("edit_part", {"name": "l_bracket", "find": "at=[(-6, -8), (-6, 8)]",
                                                   "replace": "at=[(-20, -8), (-20, 8)]"})
            part = out.get("part") if isinstance(out, dict) else None
            if not (ok and part and part.get("ok") and part["dfm"]["errors"] == 0):
                return f"bracket still has DFM errors: {out}"
            ok, exp = await call("export", {"part": "l_bracket", "kind": "dxf"})
            files = ", ".join(f["path"] for f in exp.get("files", [])) if isinstance(exp, dict) else exp
            return (f"Made `l_bracket`: SHEET 5052-H32 2 mm, 40 mm flanges, two Ø5.5 holes on each. "
                    f"DFM clean after moving the base holes off the bend. Flat pattern: {files}.")
        if "plate" in low:
            await call("list_project", {})
            ok, out = await call("new_part", {**WORDS, "name": "plate", "code": PLATE_CODE})
            if "render" in low:
                await call("render_view", {"view": "iso", "width": 400, "height": 300})
            part = out.get("part") if isinstance(out, dict) else None
            if ok and part and part.get("ok"):
                vol = part["metrics"]["volume"]
                return f"Made `plate`: 60 × 40 × 5 mm, MACHINED from 6061-T6, four Ø5.5 holes. Volume {vol:.0f} mm³."
            return f"new_part failed: {out}"
        await call("list_project", {})
        return "The project is loaded."


async def replace_bearings(call) -> str:
    """Exercise the same task MCP schemas as a model, including a missing STEP and a corrected order."""
    intent = "Support the rotating shaft at both ends and locate the thrust collar against the outside bearing"
    members = {"sleeve": {"part_number": "12345A678", "title": "Flanged bronze sleeve bearing",
                          "use": "Supports the shaft"},
               "collar": {"part_number": "99999Z999", "title": "Hardened axial thrust collar",
                          "use": "Sets the end play"}}
    await call("skills", {"name": "gusset-task"})
    extras = {"backing": dict(members["sleeve"])}
    await call("collect_group", {"intent": intent, "members": members, "extras": extras})
    ways = {"east": "+x", "west": "-x", "ring": "+x", "backing": "-x"}
    await call("place_group", {"intent": intent, "comes_from": ways})
    members["collar"]["part_number"] = "12345A679"
    await call("collect_group", {"intent": intent, "members": members, "extras": extras})
    await call("place_group", {"intent": intent, "comes_from": {"east": "+x"}})
    fit = {"intent": intent, "comes_from": ways,
           "frames": {"sleeve": {"seat": {"origin": [0, 0, 0], "z": [0, 0, 1]}}},
           "frame_map": {"collar": {"seat": "bottom"}},
           "extras": {"backing": {"target": "rail/frame/side_nx", "frame": "bottom",
                                  "offset": 80, "join": {"kind": "pressed"}}},
           "joints": {"east_seat": {"join": {"kind": "pressed"}}, "ring_seat": {"offset": 62}}}
    await call("place_group", {**fit, "frame_map": {"collar": {"seat": "nonexistent"}}})
    ok, out = await call("place_group", fit)
    return "Fitted both bearings and collar." if ok else str(out)


async def dispatch(call, prompt: str) -> str:
    """The main agent: answers a question or a greeting itself (read-only tools); passes a message that names an
    open task on to it (message_task); starts a task agent for any other request (start_task)."""
    import re

    text = prompt.split("\n<gusset-open-tasks>", 1)[0].split("\n\n<gusset-selection>", 1)[0].strip()
    low = text.lower()
    open_ids = re.findall(r"^(T-\d+) ", prompt.split("<gusset-open-tasks>", 1)[1], re.M) \
        if "<gusset-open-tasks>" in prompt else []
    named = next((t for t in open_ids if re.search(rf"\b{t.lower()}\b", low)), None)
    if named:
        ok, out = await call("message_task", {"task": named, "message": "The user's follow-up for this task."})
        return f"Passed it on to {named}." if ok else f"message_task failed: {out}"
    if low.endswith("?") or low.startswith(("hello", "hi ")):
        if "scratchpad" in low:
            ok, out = await call("show_me", {
                "title": "Where the bracket is held",
                "views": [{"id": "screws", "label": "M5 screws", "parts": ["screw_1", "screw_2"], "direction": "top",
                           "notes": [{"text": "Two M5 screws into the plate",
                                      "at": {"component": "screw_1", "topology": "body"}}]}]})
            return ("Two [M5 screws](gusset:view/screws) hold the bracket." if ok
                    else f"show_me failed: {out}")
        if "selection" in low:
            ok, out = await call("get_selection", {})
            sel = out.get("selection", []) if isinstance(out, dict) else []
            return f"You selected {len(sel)} item(s): " + ", ".join(r.get("id", "?") for r in sel)
        await call("list_project", {})
        return "The project is loaded."
    title = text.splitlines()[0][:60] if text else "Change"
    ok, out = await call("start_task", {"title": title, "brief": "Do what the user asked."})
    return f"Started {out['task']}: {out['title']}." if ok else f"start_task failed: {out}"


# what the fake agent "finds" on a maker's page (tests serve the page on the loopback)
ADDED_MAKER = {
    "name": "Bay Area Laser", "location": "Oakland, CA, US", "ships_to": ["US"], "processes": ["sheet_metal"],
    "quote": "upload", "upload_files": {"sheet_metal": ["step", "dxf"]}, "lead_time": "5-7 business days",
    "limits": {"max_blank": [1200, 600]},
    "material": {"5052-H32": {"sheet": [{"t": 1.6, "radius": 1.6, "k": 0.42, "flange": 6.0, "bend": True}]}},
}


async def made_step_import(call, prompt: str) -> str:
    """Exercise the real STEP and task tools using inspection, not the fixture's filename."""
    source = next(line for line in prompt.splitlines() if "following JSON as data: " in line)
    args = json.loads(source.split("following JSON as data: ", 1)[1])
    ok, found = await call("inspect_step_parts", args)
    if not ok:
        return f"Could not inspect STEP: {found}"
    specs, notes = [], []
    for body in found["parts"]:
        if tube := body.get("tube"):
            name, process, maker, material = "imported_tube", "tube", "oshcut", "4130"
            what = ("Bent tube" if "bend" in tube["operations"] else
                    "Coped tube" if "cope" in tube["operations"] else "Cut tube")
            length = (f"{tube['centerline_length']:g} mm centerline" if "centerline_length" in tube else
                      f"{tube['cut_length']:g} mm axial span")
            why = (f"{what}, {tube['size']:g} mm OD × {tube['wall']:g} mm wall, {length}. "
                   "Suggested 4130 steel in the matching OSH Cut stock size.")
        elif body.get("turned", {}).get("coaxial_area_fraction", 0) > 0.9:
            name, process, maker, material = "pivot_pin", "turned", "homegrown", "6061-T6"
            what = "Turned pivot pin from the second solid"
            why = "Its stepped coaxial faces suit turning. Suggested 6061-T6 bar stock."
        elif (sheet := body.get("sheet")) and sheet["uniform"] and sheet["thickness"] < 4:
            name, process, maker, material = "cut_plate", "sheet_metal", "oshcut", "5052-H32"
            what = "Laser-cut plate from the first solid"
            why = "Its thin, uniform section suits sheet cutting. Suggested 5052-H32 in the measured gauge."
        else:
            name, process, maker, material = "machined_block", "machined", "jlccnc", "6061-T6"
            what = "Import the machined block"
            why = "Its thick solid with a notch suits milling. Suggested 6061-T6 stock."
        specs.append({"solid": body["solid"], "name": name, "process": process, "maker": maker, "material": material})
        notes.append({"part": name, "what": what, "why": why})
    ok, imported = await call("import_step_parts", {**args, "parts": specs})
    if not ok:
        return f"Could not stage STEP: {imported}"
    await call("check_assembly", {})
    ready = []
    for row in imported["parts"]:
        errors = [f for f in row["dfm"] if f.get("severity", "error") == "error"]
        if not errors:
            ready.append(row["part"])
            continue
        ok, drawn = await call("read_part", {"name": row["part"]})
        options = []
        ok, repair = await call("repair_options", {"part": row["part"]})
        for r in (repair.get("repairs") or []) if ok else []:
            options.append({"label": r["label"], "what": r["what"], "why": r["why"], "code": r["code"]})
        options.append({"label": "Keep as drawn", "what": "The STEP geometry unchanged",
                        "why": "Keeps the source CAD as it is; the DFM errors stay.", "code": drawn["source"]})
        if len(options) > 1:  # stage the recommendation before showing the card, as the task agent does
            await call("edit_part", {"name": row["part"], "code": options[0]["code"]})
            for n in notes:
                if n["part"] == row["part"]:
                    n["what"] += "; " + options[0]["label"].lower()
        await call("show_part_options", {"part": row["part"], "options": options,
                                         "problem": "; ".join(f["message"] for f in errors)[:300]})
    if ready:
        await call("show_ready_parts", {"parts": ready})
    ok, proposed = await call("propose_task", {"title": prompt.splitlines()[0],
                                             "summary": f"{len(specs)} solid(s), each with its process and material.",
                                             "changes": notes})
    return ("The cards show each part: pick an option or a material there."
            if ok else f"Could not propose the import: {proposed}")


async def add_maker(call, prompt: str) -> str:
    """"+ Add manufacturer…": research the maker (its page), add it, propose; never ask what it makes."""
    query = prompt.splitlines()[0].split(":", 1)[1].strip()
    ok, page = await call("maker_page", {"url": query})
    if not ok:
        return f"cannot read {query}: {page}"
    base = query.rsplit("/", 1)[0]
    table = {**ADDED_MAKER, "homepage": base + "/", "upload_url": base + "/quote", "sources": [query]}
    ok, out = await call("add_maker", {"id": "bayarealaser", "maker": table})
    if not ok:
        return f"add_maker failed: {out}"
    ok, prop = await call("propose_task", {
        "title": "Add Bay Area Laser", "summary": f"Bay Area Laser, from {page.get('title') or query}.",
        "changes": [{"part": "project", "what": "Bay Area Laser: laser cut and bent 5052 sheet, 1.6 mm",
                     "why": "the user asked to add it"}]})
    return "Added Bay Area Laser: approve to save it for every project." if ok else f"propose_task failed: {prop}"


async def save_skill(call, prompt: str) -> str:
    """"Make a skill: <name>: <instruction>": save the user's skill (in the app: staged in the task), propose."""
    rest = prompt.splitlines()[0].split(":", 1)[1]
    name, _, instruction = (x.strip() for x in rest.partition(":"))
    ok, out = await call("skill_save", {"name": name, "description": f"Use whenever {instruction[0].lower()}"
                                        f"{instruction[1:].rstrip('.')}.",
                                        "body": f"# {name}\n\n- {instruction}\n- Say so in the task's note."})
    if not ok:
        return f"skill_save failed: {out}"
    ok, prop = await call("propose_task", {"title": f"Add skill: {name}", "summary": instruction,
                                           "changes": [{"part": "project", "what": f"Skill {name}: {instruction}",
                                                        "why": "the user asked for it"}]})
    return f"Staged your skill {name}: approve to use it in every project." if ok else f"propose_task failed: {prop}"


CHECK_AFTER = {"add_joint": "check_assembly", "fasten": "check_assembly", "set_joint_value": "check_assembly",
               "fix_position": "check_assembly",
               "lock_mock": "check_assembly", "apply_bridge": None, "set_maker": "dfm", "use_part_option": "dfm",
               "set_material": "dfm"}


async def catalog_turn(argv: list[str], prompt: str, server: dict, record: dict) -> str:
    """An agentic catalog's search (catalog/agentic.py): open the start page in the background browser, read its
    links to product pages and report them; with search="web" (the CLI's WebSearch), report canned results, one
    of them off the catalog's site. A row's image is the picture inside its link on the page (open_page's images).
    FAKE_CLAUDE_CATALOG=blank opens the stand-in's empty page instead, =orders a page robots.txt disallows."""
    import re

    from mcp.client import Client
    from mcp.client.stdio import StdioServerParameters

    params = StdioServerParameters(command=server["command"], args=server["args"], env=server.get("env"))
    calls = record.setdefault("tool_calls", [])
    record["catalog"] = True
    async with Client(params) as client:
        record["tools"] = sorted(t.name for t in (await client.list_tools()).tools)

        async def call(name: str, args: dict):
            tid = f"toolu_{uuid.uuid4().hex[:12]}"
            emit({"type": "assistant", "message": {"content": [{"type": "tool_use", "id": tid,
                                                                "name": f"mcp__catalog_browser__{name}", "input": args}]}})
            result = await client.call_tool(name, args)
            text = "\n".join(getattr(c, "text", "") for c in result.content)
            data = result.structured_content if getattr(result, "structured_content", None) else text
            calls.append({"tool": name, "args": args, "is_error": bool(result.is_error),
                          "result": data if isinstance(data, dict) else text[:2000]})
            emit({"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": tid,
                                                           "is_error": bool(result.is_error),
                                                           "content": [{"type": "text", "text": text[:4000]}]}]}})
            return (not result.is_error), data

        if arg_value(argv, "--tools") == "WebSearch":
            emit({"type": "assistant", "message": {"content": [{"type": "tool_use", "id": "toolu_web", "name": "WebSearch",
                                                                "input": {"query": "site:mcmaster.com sleeve bearing"}}]}})
            rows = [{"title": "Flanged sleeve bearing, 8 mm ID, 22 mm OD", "part_number": "12345a678"},
                    {"title": "Not the catalog's site", "url": "https://example.com/12345A678/"}]
        else:
            start = re.search(r"Start page: (\S+)", prompt).group(1)
            mode = os.environ.get("FAKE_CLAUDE_CATALOG", "")
            if mode:
                start = start.split("/", 3)[0] + "//" + start.split("/", 3)[2] + ("/blank/" if mode == "blank" else "/orders/")
            ok, page = await call("open_page", {"url": start})
            rows = []
            if ok:
                pictures = {i["link"]: i["url"] for i in page.get("images") or [] if i.get("link")}
                for link in page["links"]:
                    m = re.search(r"/([0-9]{3,5}[A-Z][0-9]{1,4})/?$", link["url"])
                    if m and link["text"]:
                        row = {"title": link["text"], "part_number": m.group(1), "url": link["url"]}
                        if link["url"] in pictures:  # the picture inside the product's link
                            row["image"] = pictures[link["url"]]
                        rows.append(row)
                record["page_title"] = page["title"]
        ok, out = await call("report_results", {"results": rows})
        return f"Reported {len(rows)} parts."


async def shortcut(call, prompt: str) -> str:
    """A UI shortcut, as the system prompt says: the one tool call it names, the check that fits, propose."""
    block = prompt.split("<gusset-shortcut>", 1)[1].split("</gusset-shortcut>", 1)[0]
    sc = json.loads(block)
    title = prompt.splitlines()[0].strip()
    ok, out = await call(sc["tool"], sc["args"])
    if not ok:
        return f"{title} failed: {str(out)[:300]}"
    check = CHECK_AFTER.get(sc["tool"])
    if check == "dfm":
        ok, dfm = await call("dfm", {"part": sc["args"]["part"]})
        errors = [f for f in (dfm.get("findings") or []) if f.get("severity") == "error"] if ok else []
        if errors:  # the skill: a fix this scripted agent cannot make is the user's decision; ask, do not propose
            return (f"{title} causes {len(errors)} DFM error(s): " + "; ".join(f["message"] for f in errors)
                    + ". I did not propose it. Should I change the part to fix it?")
    elif check:
        await call(check, {})
    part = sc["args"].get("part") if sc["tool"] in ("set_maker", "use_part_option", "set_material") else "assembly"
    if sc["tool"] == "apply_bridge":
        part = out.get("part", "assembly") if isinstance(out, dict) else "assembly"
    changes = [{"part": part, "what": title, "why": "the user's shortcut"}]
    ok, prop = await call("propose_task", {"title": title[:60], "summary": title + ".", "changes": changes})
    if not ok and "needs a note" in str(prop):  # Gusset refused: explain each part it lists, propose again
        changes += explain_refused(str(prop), title)
        ok, prop = await call("propose_task", {"title": title[:60], "summary": title + ".", "changes": changes})
    if ok and prop["status"] == "blocked":  # fix the errors the call caused, or ask
        fix = scripted_fix(sc, out)
        if fix is None:
            return (f"{title} adds errors I cannot fix without your decision: {str(prop)[:400]}. See the blocked card. "
                    "How should I fix it?")
        tool, args, note = fix
        await call(tool, args)
        await call("check_assembly", {})
        ok, prop = await call("propose_task", {"title": title[:60], "summary": title + ".",
                                               "changes": [*changes, note]})
    if not ok:
        return f"propose_task failed: {prop}"
    return f"{title}. Approve to apply it."


def explain_refused(message: str, title: str) -> list[dict]:
    """The notes a real agent adds when propose_task refuses unexplained parts: one per item it lists
    ("bracket (part changed): …", "assembly + fastener screw_1 in plate: …"), each with a why."""
    import re

    body = message.split("needs a short why. ", 1)[-1].split(". Add the notes", 1)[0]
    notes = []
    for item in body.split("; "):
        what = item.rsplit(": ", 1)[0]
        m = re.match(r"(\S+) \((?:part|component) (?:added|removed|changed)\)$", what)
        if m:
            notes.append({"part": m.group(1), "what": f"{m.group(1)} for {title}", "why": "the user's shortcut"})
        elif what.startswith("assembly "):
            notes.append({"part": "assembly", "what": what.removeprefix("assembly "), "why": "the user's shortcut"})
    return notes


def scripted_fix(sc: dict, out) -> tuple[str, dict, dict] | None:
    """The fix a real agent makes for the errors a scripted scene's shortcut causes (the gusset-task skill: fix it in
    the task with a note), as (tool, args, note); None when it needs the user's decision (the agent asks)."""
    args = sc["args"]
    if sc["tool"] == "add_joint" and {args["a"].get("component"), args["b"].get("component")} == {"shaft", "knob"}:
        # Mate puts both frames at the faces' starts: the shaft's last 2 mm run into the knob, and nothing clamps it
        joint = out.get("joint") if isinstance(out, dict) else None
        name = joint.get("name") if isinstance(joint, dict) else joint
        return ("edit_joint", {"name": name, "offset": 2, "join": {"kind": "clamped", "clamps": ["knob_set_screw"]}},
                {"part": "assembly", "what": f"{name}: knob lifted 2 mm, clamped by knob_set_screw",
                 "why": "the shaft ran 2 mm into the knob and nothing held it"})
    return None


async def cable_hole_task(call) -> str:
    """Tasks: an edit is staged, checked and proposed with a note per change; the user reviews it."""
    ok, part = await call("read_part", {"name": "bracket"})
    if not ok or "sm.hole(8.5, at=(0, 18)" not in part["source"]:
        return f"unexpected bracket: {part}"
    ok, out = await call("edit_part", {"name": "bracket", "find": "sm.hole(8.5, at=(0, 18)",
                                       "replace": "sm.hole(10.5, at=(0, 18)"})
    if not ok:
        return f"edit_part failed: {out}"
    ok, dfm = await call("dfm", {"part": "bracket"})
    ok, diff = await call("part_diff", {"part": "bracket"})  # what Gusset will compare the notes with
    if not ok or [c["change"] for c in diff["changes"]] != ["hole Ø8.5 → Ø10.5"]:
        return f"unexpected part_diff: {diff}"
    ok, rep = await call("propose_task", {
        "title": "Bigger cable hole in the bracket", "summary": "Ø10.5 clears an M8 cable gland; DFM stays clean.",
        "changes": [{"part": "bracket", "what": "Cable hole Ø8.5 → Ø10.5", "why": "fits an M8 gland"}]})
    if not ok:
        return f"propose_task failed: {rep}"
    return (f"Staged {rep['task']}: the bracket's cable hole goes from Ø8.5 to Ø10.5 for an M8 gland "
            f"(DFM {dfm['summary'].get('errors', 0)} errors). Approve to apply it, or Mark up "
            "what to change.")


SCRATCH_REPLY = ("I staged a Ø10.5 cable hole for an M8 gland: [cable hole](gusset:view/hole) measures {hole}. "
                 "An M10 gland would need Ø12.5, which leaves too little edge. The "
                 "[two M5 screws](gusset:view/screws) stay as they are.")


async def scratchpad_task(call) -> str:
    """Scratchpads: a task agent stages the cable hole it recommends (its scratchpad shows the change as a diff),
    explains it with two Show me's (a note and Gusset's measured diameter on the hole, the screws' spacing) and
    proposes the task."""
    ok, out = await call("edit_part", {"name": "bracket", "find": "sm.hole(8.5, at=(0, 18)",
                                       "replace": "sm.hole(10.5, at=(0, 18)"})
    if not ok:
        return f"edit_part failed: {out}"
    ok, diff = await call("part_diff", {"part": "bracket"})
    if not ok:
        return f"part_diff failed: {diff}"
    at = next((c["at"] for c in diff.get("found") or diff.get("changes") or [] if c.get("at")), None)
    if at is None:
        return f"part_diff found no change: {diff}"
    wall = {"component": "bracket", "topology": "face", "near": at}  # the hole's wall: Gusset measures its Ø
    ok, pad = await call("show_me", {
        "title": "Cable hole for an M8 gland",
        "views": [{"id": "hole", "label": "Cable hole", "text": "Ø10.5 fits an M8 gland; Ø12.5 for M10 leaves too "
                   "little edge.", "parts": ["bracket"], "refs": [wall],
                   "notes": [{"text": "M8 cable gland goes here", "at": wall}],
                   "dimensions": [{"of": wall, "label": "gland hole"}], "direction": "left"},
                  {"id": "screws", "label": "M5 screws", "parts": ["screw_1", "screw_2"], "direction": "top",
                   "dimensions": [{"between": [{"component": "screw_1", "topology": "body"},
                                               {"component": "screw_2", "topology": "body"}], "label": "apart"}]}]})
    if not ok:
        return f"show_me failed: {pad}"
    ok, rep = await call("propose_task", {
        "title": "Bigger cable hole in the bracket", "summary": "Ø10.5 for an M8 gland.",
        "changes": [{"part": "bracket", "what": "Cable hole Ø8.5 → Ø10.5", "why": "fits an M8 gland"}]})
    if not ok:
        return f"propose_task failed: {rep}"
    hole = next((m["dimensions"][0] for m in pad["measured"] if m["view"] == "hole"), "?")
    return SCRATCH_REPLY.format(hole=hole)


async def raise_hole_task(call) -> str:
    """A follow-up in the scratchpad task: the agent moves the hole up 4 mm and writes a new scratchpad with a new
    Show me. The older reply's links stay: its screws' Show me still applies, its hole's wall at 18 mm is gone."""
    ok, out = await call("edit_part", {"name": "bracket", "find": "sm.hole(10.5, at=(0, 18)",
                                       "replace": "sm.hole(10.5, at=(0, 22)"})
    if not ok:
        return f"edit_part failed: {out}"
    ok, diff = await call("part_diff", {"part": "bracket"})
    at = next((c["at"] for c in (diff.get("changes") or []) if c.get("at") and "new hole" in c.get("change", "")),
              None) if ok else None
    if at is None:
        return f"part_diff found no new hole: {diff}"
    wall = {"component": "bracket", "topology": "face", "near": at}
    ok, pad = await call("show_me", {
        "title": "Cable hole 4 mm higher",
        "views": [{"id": "raised", "label": "Raised hole", "parts": ["bracket"], "refs": [wall],
                   "dimensions": [{"of": wall}], "direction": "left"}]})
    if not ok:
        return f"show_me failed: {pad}"
    ok, rep = await call("propose_task", {
        "title": "Bigger cable hole in the bracket, 4 mm higher", "summary": "Ø10.5 for an M8 gland, raised.",
        "changes": [{"part": "bracket", "what": "Cable hole Ø8.5 → Ø10.5, 4 mm higher", "why": "gland clearance"}]})
    if not ok:
        return f"propose_task failed: {rep}"
    return "I raised the cable hole 4 mm: [the raised hole](gusset:view/raised)."


async def whole_task(call) -> str:
    """The whole-task diff: two parts and the assembly change in one task (a joint's value, a fastener removed)."""
    for name, find, replace in (("bracket", "sm.hole(8.5, at=(0, 18)", "sm.hole(10.5, at=(0, 18)"),
                                ("knob", "radius=3)", "radius=1.5)")):
        ok, out = await call("edit_part", {"name": name, "find": find, "replace": replace})
        if not ok:
            return f"edit_part failed: {out}"
    for tool, args in (("set_joint_value", {"name": "shaft_spin", "value": 90}), ("remove", {"name": "screw_2"})):
        ok, out = await call(tool, args)
        if not ok:
            return f"{tool} failed: {out}"
    ok, check = await call("check_assembly", {"motion": False})
    ok, rep = await call("propose_task", {
        "title": "Gland, grip and knob", "summary": "A bigger cable hole, a softer knob edge, the knob turned.",
        "changes": [{"part": "bracket", "what": "Cable hole Ø8.5 → Ø10.5"},
                    {"part": "knob", "what": "Top fillet R3 → R1.5"},
                    {"part": "assembly", "what": "Knob turned to 90° on shaft_spin"},
                    {"part": "assembly", "what": "Dropped screw_2", "why": "one screw holds the bracket"}]})
    if not ok:
        return f"propose_task failed: {rep}"
    ok, pic = await call("render_view", {"diff": rep["task"], "width": 400, "height": 300})
    if not ok:
        return f"render_view failed: {pic}"
    found = "; ".join(f"{f['pin']} {f['change']}" for f in rep["assembly"].get("found", []))
    return f"Staged {rep['task']}: two parts and the assembly ({found}). Approve to apply it."


async def revise_task(call, prompt: str) -> str:
    """Tasks: the user requested changes with marks; look at them and revise the same task."""
    tid = prompt.split()[4].strip(".()")
    ok, task = await call("get_task", {"task": tid})
    if not ok:
        return f"get_task failed: {task}"
    marks = (task["revisions"][-1].get("feedback") or {}).get("marks", [])
    if marks:
        ok, _img = await call("view_markup", {"task": tid})
        if not ok:
            return f"view_markup failed: {_img}"
    under = sorted({r["component"] for m in marks for r in m.get("refs", [])})
    ok, out = await call("edit_part", {"name": "bracket", "find": "sm.hole(10.5, at=(0, 18)",
                                       "replace": "sm.hole(12.5, at=(0, 18)"})
    if not ok:
        return f"edit_part failed: {out}"
    changes = [{"part": "bracket", "what": "Cable hole Ø10.5 → Ø12.5", "why": "room for the gland's nut"}]
    if marks:
        changes[0]["mark"] = marks[0]["label"]
    ok, rep = await call("propose_task", {"title": task["title"], "summary": "Made the hole bigger again.",
                                          "changes": changes})
    if not ok:
        return f"propose_task failed: {rep}"
    return (f"Revised {tid} as rev {rep['rev']}: the hole you marked ({', '.join(m['label'] for m in marks) or 'none'} "
            f"on {', '.join(under) or 'nothing'}) is now Ø12.5.")


async def bridge(call, low: str) -> str:
    """M4: bridge the selected components: context, three templates on different processes, a ghost."""
    ok, ctx = await call("bridge_context", {})
    if not ok:
        return f"bridge_context failed: {ctx}"
    templates = [t["template"] for t in ctx["templates"] if t["ok"]][:3]
    load = {"force": 20} if "stiff" in low else None
    ok, prop = await call("propose_bridge", {"variants": [{"template": t} for t in templates],
                                             **({"load": load} if load else {})})
    if not ok:
        return f"propose_bridge failed: {prop}"
    await call("render_view", {"view": "iso", "width": 400, "height": 300, "ghost": "A"})
    rows = [f"| {v['letter']} | {v['description']} | {v['mass_g']:.0f} g | {v['flex_mm']:.4f} mm | "
            f"DFM {v['dfm']['errors']}E/{v['dfm']['warnings']}W | {len(v['interference'])} |"
            for v in prop["variants"] if v.get("ok") is not None and "mass_g" in v]
    pair = ctx["pairs"][0]
    return (f"Bridge {', '.join(ctx['supported'])} → {ctx['support']}: gap {pair['gap']:g} mm, default process "
            f"{ctx['process']['default']} ({ctx['process']['why']}). Load: {prop['context']['load']['text']}.\n\n"
            "| | variant | mass | flex | DFM | interference |\n|---|---|---|---|---|---|\n" + "\n".join(rows)
            + "\n\nPick one on its card and press Use.")


SENSOR_MOCK = '''"""A distance sensor not chosen yet: a mock on its mounting face."""
from build123d import *
from gusset import mock

PART = mock("Distance sensor, about 20 x 12 x 10 mm on its mounting face; model not chosen", becomes="bought",
            mass=0.01)

result = Box(20, 12, 10, align=(Align.CENTER, Align.CENTER, Align.MIN))

FRAMES = {"mount": Plane(origin=(0, 0, 0), x_dir=(1, 0, 0), z_dir=(0, 0, -1))}
'''


async def mock_at_selection(call) -> str:
    """Mock parts: "Mock: ..." with the attach points selected: a mock part joined at the first one."""
    ok, sel = await call("get_selection", {})
    refs = sel.get("selection", []) if ok and isinstance(sel, dict) else []
    if not refs:
        return "Select where the mock attaches first."
    r = refs[0]
    to = {"component": r["component"], "topology": r["topology"], "index": r.get("index")}
    ok, out = await call("new_mock", {**WORDS, "name": "sensor", "code": SENSOR_MOCK,
                                      "attach": [{"frame": "mount", "to": to}]})
    if not ok:
        return f"new_mock failed: {out}"
    return (f"Added the mock `sensor` ({out['description']}) on {r['component']}: "
            f"{' x '.join(f'{v:g}' for v in out['size'])} mm, attach point mount. "
            f"Assembly: {out['assembly']['summary']['errors']} errors. Lock it down when you choose the sensor.")


async def _selected_face(call, kind: str) -> dict | None:
    ok, sel = await call("get_selection", {})
    refs = sel.get("selection", []) if ok and isinstance(sel, dict) else []
    for r in reversed(refs):
        if r.get("topology") == "face" and (r.get("geometry") or {}).get("type") == kind:
            return {"component": r["component"], "topology": "face", "index": r["index"]}
    return None


async def bearing_into_bore(call, low: str) -> str:
    """M5: "put a 6000 bearing in this bore" with a bore selected: search, place on the bore, check."""
    target = await _selected_face(call, "cylinder")
    if target is None:
        return "Select the bore first."
    ok, found = await call("catalog_search", {"query": "6000 deep groove bearing 10 mm bore sealed"})
    if not ok or not found["results"]:
        return f"catalog_search failed: {found}"
    top = found["results"][0]
    ok, out = await call("place", {**WORDS, "component": top["id"], "choices": top["choices_used"], "target": target})
    if not ok:
        return f"place failed: {out}"
    ok, check = await call("check_assembly", {"motion": False})
    return (f"Placed a {top['title']} ({top['description']}) in {target['component']}'s bore: "
            f"{out['joint']['type']} joint {out['joint']['name']}. {check['dof']} DOF, floating: "
            f"{', '.join(check['floating']) or 'nothing'}. Order: McMaster \"{top['order_as']['search']}\".")


async def stepper_and_coupler(call) -> str:
    """M5: "add a NEMA 17 to this plate face and a 5 mm shaft coupler on its shaft"."""
    target = await _selected_face(call, "plane")
    if target is None:
        return "Select the plate face first."
    ok, motors = await call("catalog_search", {"query": "nema 17 stepper"})
    ok, motor = await call("place", {**WORDS, "component": motors["results"][0]["id"], "name": "stepper", "target": target})
    if not ok:
        return f"place failed: {motor}"
    ok, couplers = await call("catalog_search", {"query": "5 mm shaft coupler"})
    pick = next(r for r in couplers["results"] if r["category"] == "coupler")
    ok, coupler = await call("place", {**WORDS, "component": pick["id"], "name": "coupler",
                                       "target": "stepper/frame/shaft_tip", "joint": "revolute"})
    if not ok:
        return f"place failed: {coupler}"
    ok, check = await call("check_assembly", {})
    await call("render_view", {"view": "iso", "width": 400, "height": 300})
    return (f"Mounted a {motors['results'][0]['title']} on {target['component']} ({motor['joint']['why']}) and a "
            f"{pick['title']} coupling on its shaft ({coupler['joint']['type']}). {check['dof']} DOF, floating: "
            f"{', '.join(check['floating']) or 'nothing'}, {len(check['interference'])} interference.")


async def not_in_catalog(call, low: str) -> str:
    """A part the built-in catalog lacks (round 2): give the search term and offer McMaster-Carr's own search;
    nothing is searched or fetched until the user says so."""
    ok, found = await call("catalog_search", {"query": "6215-2RS bearing 75 mm bore"})
    if ok and found.get("exact"):
        return "unexpected: the catalog has it"
    mc = {v["vendor"]: v for v in found["vendors"]}["mcmaster"]
    if "search" not in mc:
        return "unexpected: no McMaster search offered"
    return (f"The built-in catalog stops at 50 mm bores, so no 6215-2RS. Shall I search McMaster-Carr for "
            f"\"{mc['search_term']}\" and bring in its STEP?")


async def from_mcmaster(call) -> str:
    """The user said yes: McMaster-Carr's catalog (mcmaster-cli; the stand-in in tests), then the first part's STEP
    into the project and placed."""
    ok, found = await call("catalog_search", {"query": "6215-2RS bearing 75 mm bore", "catalog": "mcmaster"})
    if not ok or not found.get("results"):
        return f"McMaster's search failed: {found}"
    hit = found["results"][0]
    ok, out = await call("vendor_fetch_cad", {**WORDS, "vendor": "mcmaster", "part_number": hit["part_number"]})
    if not ok:
        return f"vendor_fetch_cad failed: {out}"
    ok, placed = await call("place", {**WORDS, "component": out["component"]})
    return (f"Brought in McMaster-Carr {hit['part_number']} ({hit.get('price', '')}) as {out['component']}"
            + (" and placed it." if ok else f"; placing failed: {placed}"))


SPARE_AT = [0, 0, 120]


async def spare_bracket(call, low: str) -> str:
    """A spare bracket: joined to the base plate's side when it can be (the skill: joints, never a position); when the
    user says nothing holds it yet, a position is refused, so the agent adds it without one and asks (ask_position)
    and ends its turn; after "Use a joint instead" it joins it."""
    if "nothing holds it" in low:
        await call("list_assembly", {})
        ok, out = await call("add_component", {**WORDS, "source": "bracket", "name": "spare", "at": SPARE_AT})
        if ok:
            return "add_component took a position for spare: it should have been refused"
        await call("add_component", {**WORDS, "source": "bracket", "name": "spare"})
        ok, out = await call("ask_position", {"component": "spare", "at": SPARE_AT,
                                              "why": "Nothing in the design holds the spare bracket yet: the frame it "
                                                     "mounts to is not modelled."})
        if not ok:
            return f"ask_position failed: {out}"
        return ("Nothing in the design can hold the spare bracket yet, so I asked before placing it by position: "
                "fix it in place at (0, 0, 120)? Allow, or Use a joint instead, on the card.")
    if not low.startswith("use a joint for spare"):
        await call("list_assembly", {})
        await call("add_component", {**WORDS, "source": "bracket", "name": "spare"})
    ok, plate = await call("joint_frames", {"component": "base_plate"})
    side = next(f for f in plate["faces"] if f["type"] == "plane" and f["frame"]["z"] == [1.0, 0.0, 0.0])
    ok, out = await call("add_joint", {"type": "rigid", "a": side["ref"], "b": "spare/face/5", "name": "spare_on_plate",
                                       "join": "fastened"})
    if not ok:
        return f"add_joint failed: {out}"
    ok, check = await call("check_assembly", {"motion": False})
    return (f"Joined the spare bracket's foot to the base plate's +X side ({side['ref']}), rigid, by a joint and not "
            f"a position. Floating: {check['floating'] or 'none'}; {check['dof']} DOF.")


async def press_knob(call, low: str) -> str:
    """The knob pressed 10 mm further onto the shaft: an interference the design means. The task is blocked, so the
    agent asks the user to allow each overlap (ask_interference) and ends its turn; after their Allow it proposes
    again, and after Fix the overlap it puts the knob back."""
    note = [{"part": "assembly", "what": "knob 10 mm further onto the shaft", "why": "a press fit holds it"}]
    if "press the knob" in low:
        ok, out = await call("edit_joint", {"name": "knob_on_shaft", "offset": -10})
        if not ok:
            return f"edit_joint failed: {out}"
        await call("check_assembly", {"motion": False})
        ok, out = await call("propose_task", {"title": "Press the knob onto the shaft", "summary": "A press fit.",
                                              "changes": note})
        if not ok or out["status"] != "blocked":
            return f"expected a blocked proposal: {out}"
        for a, b, why in (("knob", "shaft", "The knob is pressed 10 mm onto the shaft's wider section on purpose."),
                          ("knob_set_screw", "shaft", "The set screw bites the shaft's flat, as before.")):
            ok, out = await call("ask_interference", {"a": a, "b": b, "why": why})
            if not ok:
                return f"ask_interference failed: {out}"
        return "The press fit overlaps the shaft on purpose, so I asked you to allow both overlaps on the cards."
    if low.startswith("fix the overlap"):
        ok, out = await call("edit_joint", {"name": "knob_on_shaft", "offset": 0})
        return "Put the knob back where it was." if ok else f"edit_joint failed: {out}"
    await call("check_assembly", {"motion": False})
    ok, out = await call("propose_task", {"title": "Press the knob onto the shaft", "summary": "A press fit.",
                                          "changes": note})
    if not ok:
        return f"Waiting for your other answer: {out}"
    return f"Proposed: {out['status']}, {len(out['errors'])} blocking error(s), {len(out.get('allowed') or [])} allowed."


async def mount_bearing_and_shaft(call) -> str:
    """The M3 scenario: bearing rigid in the base plate's bore, shaft revolute in the bearing."""
    await call("list_assembly", {})
    await call("add_component", {**WORDS, "source": "base_plate", "ground": True})
    await call("add_component", {**WORDS, "source": "bearing_6000", "name": "bearing"})
    ok, plate = await call("joint_frames", {"component": "base_plate"})
    bore = max((f for f in plate["faces"] if f["type"] == "cylinder"), key=lambda f: f.get("radius", 0))
    ok, out = await call("add_joint", {"type": "rigid", "a": bore["ref"], "b": "bearing/frame/outer",
                                       "name": "bearing_in_bore", "join": "pressed"})
    if not ok:
        return f"add_joint failed: {out}"
    await call("add_component", {**WORDS, "source": "shaft"})
    ok, shaft = await call("joint_frames", {"component": "shaft"})
    journal = max((f for f in shaft["faces"] if f["type"] == "cylinder" and f.get("radius") == 5),
                  key=lambda f: -f["frame"]["origin"][2])
    ok, out = await call("add_joint", {"type": "revolute", "a": "bearing/frame/bore", "b": journal["ref"] + "@start",
                                       "name": "shaft_spin", "limits": [0, 360], "offset": -2})
    if not ok:
        return f"add_joint failed: {out}"
    ok, check = await call("check_assembly", {})
    await call("render_view", {"view": "iso", "width": 400, "height": 300, "joints": {"shaft_spin": 45}})
    inter = len(check["interference"]) + len(check["motion_interference"])
    samples = sum(m["samples"] for m in check["motion"])
    return (f"Mounted the bearing rigid in base_plate's Ø26 bore and the shaft on a revolute joint in it "
            f"(shaft_spin, 0..360°). {check['dof']} DOF; {inter} interference over {samples} sampled poses.")


def main() -> int:
    # The real CLI reads and writes UTF-8 whatever the system's code page, and Gusset writes its messages as UTF-8
    # (cli.user_message); Python would read them in the locale's code page (cp1252 on Windows: "°" became "Â°")
    sys.stdin.reconfigure(encoding="utf-8")
    sys.stdout.reconfigure(encoding="utf-8")
    argv = sys.argv[1:]
    if argv[:2] == ["auth", "status"]:
        logged_in = os.environ.get("FAKE_CLAUDE_LOGGED_OUT") != "1"
        print(json.dumps({"loggedIn": logged_in, "authMethod": "claude.ai" if logged_in else "none", "subscriptionType": "max" if logged_in else None}))
        return 0
    if "-p" not in argv:
        print("fake claude: only -p and auth status are supported", file=sys.stderr)
        return 2
    if arg_value(argv, "--input-format") == "stream-json" and "--safe-mode" in argv:  # model discovery
        if os.environ.get("FAKE_CLAUDE_NO_MODELS") == "1":
            return 2
        assert "--safe-mode" in argv and "--no-session-persistence" in argv
        assert arg_value(argv, "--tools") == "" and "--strict-mcp-config" in argv
        assert json.loads(arg_value(argv, "--mcp-config")) == {"mcpServers": {}}
        assert "ANTHROPIC_API_KEY" not in os.environ
        request = json.loads(sys.stdin.read())
        assert request["type"] == "control_request" and request["request"] == {"subtype": "initialize"}
        emit({"type": "control_response", "response": {"subtype": "success", "request_id": request["request_id"],
              "response": {"models": [
                  {"value": "default", "displayName": "Default (recommended)", "supportedEffortLevels": ["low", "high"]},
                  {"value": "sonnet", "displayName": "Sonnet", "supportedEffortLevels": ["low", "high", "xhigh"]},
                  {"value": "opus", "displayName": "Opus", "supportedEffortLevels": ["low", "high", "max"]},
                  {"value": "haiku", "displayName": "Haiku", "supportsEffort": False},
              ]}}})
        return 0
    session = arg_value(argv, "--resume") or str(uuid.uuid4())
    if arg_value(argv, "--input-format") != "stream-json":
        return one_turn(argv, sys.stdin.read(), session, resumed="--resume" in argv)
    # Gusset's agent processes: one user message per line, each a turn; the process may start before the first and
    # stays until its input closes
    code, turns = 0, 0
    for line in sys.stdin:
        if not line.strip():
            continue
        message = json.loads(line)
        assert message["type"] == "user" and message["message"]["role"] == "user", message
        content = message["message"]["content"]
        prompt = content if isinstance(content, str) else "".join(b.get("text", "") for b in content)
        code = one_turn(argv, prompt, session, resumed="--resume" in argv or turns > 0)
        turns += 1
    return code


def one_turn(argv: list[str], prompt: str, session: str, resumed: bool) -> int:
    record = {
        "argv": argv,
        "prompt": prompt,
        "anthropic_api_key_in_env": "ANTHROPIC_API_KEY" in os.environ,
        "resumed": resumed,
        "session_id": session,
        "pid": os.getpid(),
    }
    if prompt_file := arg_value(argv, "--append-system-prompt-file"):  # the real CLI refuses a missing file
        if not Path(prompt_file).is_file():
            print(f"Error: Append system prompt file not found: {prompt_file}", file=sys.stderr)
            return 1
        record["system_prompt_chars"] = len(Path(prompt_file).read_text(encoding="utf-8"))
    emit({"type": "system", "subtype": "init", "session_id": session, "model": arg_value(argv, "--model") or "fake-claude",
          "mcp_servers": [{"name": "gusset", "status": "connected"}],
          "tools": [f"mcp__gusset__{t}" for t in ("list_project", "get_selection", "read_part", "new_part", "edit_part", "regen", "dfm",
                                                    "export", "materials", "define_material", "render_view", "list_assembly",
                                                    "joint_frames", "add_component", "add_joint", "edit_joint",
                                                    "set_joint_value", "remove", "fasten", "check_assembly",
                                                    "export_bom", "bridge_context", "propose_bridge",
                                                    "apply_bridge", "undo", "redo", "history")]})
    try:
        if gate := os.environ.get("FAKE_CLAUDE_TURN_GATE"):
            deadline = time.monotonic() + 30
            while not Path(gate).exists():
                if time.monotonic() >= deadline:
                    raise TimeoutError("The test did not release the mock Claude turn")
                time.sleep(0.02)
        reply = asyncio.run(run_turn(argv, prompt, record))
        say(reply)
        emit({"type": "result", "subtype": "success", "is_error": False, "result": reply, "session_id": session, "duration_ms": 1, "num_turns": 1})
        code = 0
    except Exception as exc:  # report like the CLI does
        record["exception"] = repr(exc)
        emit({"type": "result", "subtype": "error_during_execution", "is_error": True, "result": repr(exc), "session_id": session})
        code = 1
    log = os.environ.get("FAKE_CLAUDE_LOG")
    if log:
        with open(log, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(record) + "\n")
    return code


if __name__ == "__main__":
    sys.exit(main())

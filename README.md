<h1 align="center">Gusset</h1>

<p align="center">
  <b>A DFM-first CAD harness for your coding agent.</b><br> Your agent designs parts that can be made. You point, mark up, review and approve.
</p>

<p align="center">
  <a href="#quick-start">Quick start</a> · <a href="#makers">Makers</a> · <a href="#how-it-works">How it works</a> · <a href="#how-gusset-compares">How it compares</a> · <a href="docs/design.md">Design</a> · <a href="AGENTS.md">Contributing</a>
</p>

<p align="center">
  <img src="docs/images/task-diff.png" alt="Gusset reviewing an agent's task: four numbered changes on a bracket assembly, the agent's report card and Approve" width="100%">
</p>

## Overview

Gusset is a desktop CAD app for functional mechanisms (brackets, linkages, swing arms, motor mounts) built on [build123d](https://github.com/gumyr/build123d) and Open CASCADE. It is not a modelling tool with an AI button. It is a **harness**: it gives a coding agent, your own Claude Code, the tools, the manufacturing rules and the review loop to do the modelling, and gives you the controls to steer it and check its work.

- **It gets out of your agent's way.** The agent writes ordinary build123d Python, one file per part, through Gusset's MCP tools. Gusset doesn't script it or hide the model behind a feature tree: it builds, checks and shows what the agent wrote.
- **You guide and verify instead of drawing.** Select a face, draw on the model, or type a sentence. Every change comes back as a task you review like a pull request, with a diff on the model and numbered notes, and nothing reaches your files until you approve.
- **DFM first.** Every made part names its maker and process up front: `made(by="oshcut", process=SheetMetal(material="5052-H32", thickness=2.0))`. It's built by that process's builder (flanges and bends, tube bends and copes, machining setups, turned profiles, print orientation), and the maker's real stock, tooling and limits are its design rules, checked on every rebuild. A part that can't be made is an error, not a surprise on the quote.
- **Real parts, real vendors.** Bearings, screws, motors and extrusions drop in from the built-in catalog or straight from McMaster-Carr's search, with their STEP files. Assemblies use joints, count degrees of freedom and check interference over the range of motion.

The agent runs on your Claude Code subscription through the `claude` CLI you already have signed in. Gusset never asks for an API key.

## Makers

Gusset knows these shops' stock, tooling and limits, and checks every made part against the one that will make it:

<p align="center">
<a href="https://www.oshcut.com"><img src="docs/images/makers/oshcut.png" alt="OSH Cut: sheet metal and tube" width="180"></a>
<a href="https://www.rmfg.com"><img src="docs/images/makers/rmfg.png" alt="RMFG: sheet metal and tube" width="180"></a>
<a href="https://sendcutsend.com"><img src="docs/images/makers/sendcutsend.png" alt="SendCutSend: sheet metal and machining" width="180"></a>
<a href="https://www.fabworks.com/"><img src="docs/images/makers/fabworks.png" alt="Fabworks: sheet metal and tube" width="180"></a>
<a href="https://jlccnc.com"><img src="docs/images/makers/jlccnc.png" alt="JLCCNC: machining, turning and sheet metal" width="180"></a>
<a href="https://jlc3dp.com"><img src="docs/images/makers/jlc3dp.png" alt="JLC3DP: 3D printing" width="180"></a>
<a href="https://www.digitalmetal.io/"><img src="docs/images/makers/digitalmetal.png" alt="Digital Metal: investment casting" width="180"></a>
<a href="https://traceframe.ai/"><img src="docs/images/makers/traceframe.png" alt="TraceFrame: composites, quoted from an upload" width="180"></a>
<img src="docs/images/makers/homegrown.png" alt="Homegrown: your own shop's machines" width="180">
</p>

OSH Cut and RMFG can check a part live and price a cart once you allow it for the project; nothing ever places an order. The agent can research and add another maker for you, and **Homegrown** checks parts against the machines in your own shop.

<sub>Logos are trademarks of their owners, shown only to identify the services Gusset works with; Gusset is not affiliated with them.</sub>

## Quick start

You need Linux (Ubuntu 24.04 or newer) or Windows 11, and [Claude Code](https://docs.claude.com/en/docs/claude-code/overview) signed in (`claude auth login`) for the agent. Everything except the agent works without it.

**From source** (needs [uv](https://docs.astral.sh/uv/)):

```bash
git clone https://github.com/frk2/gusset.git
cd gusset
uv sync
uv run gusset examples/demo_bracket
```

**Installers:** releases carry a Windows installer (`Gusset-<version>-windows-x64-setup.exe`, per user, no admin rights) and an Ubuntu `.deb` and AppImage. To build them yourself, see [docs/packaging.md](docs/packaging.md).

Then talk to the agent in the panel on the right:

> Add a 2 mm aluminium cover over the bearing, bolted to the base plate with two M3 screws.

The agent opens a task, writes the part, runs DFM, joins it to the assembly and proposes the change. Look at the diff, ask for changes in the chat or by drawing on the model, and press **Approve** when it's right. **Ctrl+Z** undoes a whole task.

On Ubuntu, `python3 scripts/install_desktop_launcher.py` adds Gusset to the app grid (run it from a checkout you'll keep).

## How it works

### 1. Point at it, or draw on it

Select faces, edges or whole parts and they go to the agent with your message. Or press **M** and draw straight on the model: each line or loop gets a number, so you can say what you mean in a few words.

<p align="center">
  <img src="docs/images/markup.png" alt="Mark up: two numbered regions drawn on a bracket and the message that refers to them" width="100%">
</p>

### 2. The agent works in a task

Each request is a task with its own agent, working in a sandbox copy of the project. Its staged changes show on the model as it works (green added, red removed, orange changed), and **Show me** links in its replies glide the camera to what it is talking about, with Gusset's own measurements drawn on the geometry. Several tasks can run at once.

<p align="center">
  <img src="docs/images/show-me.png" alt="A Show me on a staged change: the bracket's new cable hole with Gusset's measured diameter and the agent's note" width="100%">
</p>

### 3. Review the diff, then approve

When the agent proposes, the task's **Diff** shows every part it touched in place, the rest of the assembly dimmed, and a numbered bubble for each change, matched to the agent's notes. Flip between before and after, click a change to frame it alone, or send the task back with comments. Approve applies it as one undoable step. The picture at the top is a task's diff: a bigger cable hole, a softer knob edge, the knob turned a quarter and a screw dropped, each change numbered on the model and in the agent's report.

### 4. Every part is made for a process

The DFM panel lists what a maker would reject and lights the faces each finding is about: a hole too close to a bend, a flange shorter than the maker's tooling allows, a wall too thin for the printer. The agent sees the same findings and fixes them before it proposes.

<p align="center">
  <img src="docs/images/dfm.png" alt="DFM findings on parts that break a maker's rules, with the offending faces highlighted" width="100%">
</p>

The makers are listed [above](#makers). The BOM tab adds up lead times and known prices by maker and vendor.

### 5. Bought parts straight from McMaster-Carr

Search the built-in catalog (bearings, screws, nuts, motors, extrusions) or press **Enter** to search McMaster-Carr itself. Results show the part number, specs and price; **Drop in** fetches the STEP into your project and mates it to the face you selected. The agent can do the same (`catalog_search`, `vendor_fetch_cad`). No account or API key is needed, and McMaster's CAD stays in your project (git-ignored, never redistributed).

<p align="center">
  <img src="docs/images/mcmaster.png" alt="The Components panel searching McMaster-Carr for flanged bushings, with part numbers, specs, prices and Drop in" width="100%">
</p>
<p align="center"><sub>Shown with Gusset's test stand-in for McMaster's search: the part numbers and prices are made up.</sub></p>

### And more

- **Bridge:** select two components and ask for a part that joins them. The agent proposes 2–3 parts on different processes, each previewed as a ghost with its mass and an FE stiffness estimate.
- **Design intent on the model:** datums, driving dimensions and constraints are drawn in the viewport and checked on every solve. Add your own with the Dimension, Point, Axis, Plane and Line tools.
- **Mock parts:** stand in a part whose vendor isn't decided yet, then lock it down to a bought or made part later.
- **Plain files:** a project is a folder of Python and TOML, friendly to git and diff. STEP import and export, DXF flat patterns and bend tables, 3MF for printing.

<p align="center">
  <img src="docs/images/swingarm.png" alt="A bent-tube swing arm with its pivot and axle datums and a 420 mm driving dimension" width="100%">
</p>

## How Gusset compares

Compared with parametric CAD (SolidWorks, Fusion, Onshape), code CAD (build123d, CadQuery, OpenSCAD) and text-to-CAD generators:

| | Other CAD | Gusset |
|---|---|---|
| Who models | You with the mouse, you in code, or a one-shot generator | **Your agent**, in build123d code |
| Your role | Draw, write or re-prompt everything | **Guide, review, approve** |
| Manufacturing | Checked late (add-ins, the shop's quote) or not at all | **Maker and process first; their limits are the rules** |
| Changes | Edit the tree or script, or generate again | **Tasks with a diff, notes and one-step undo** |
| Bought parts | Download from vendor sites, import by hand | **Catalog and McMaster-Carr, dropped in and mated** |
| Files | Proprietary files, a script, or a mesh | **Plain Python and TOML in a folder** |

Gusset isn't trying to replace a full drafting suite: it has no 2D drawings or surfacing. It's for getting a mechanism designed, checked against how it will be made, and ordered.

## Examples

Open any of these with `uv run gusset examples/<name>`:

| Example | What it shows |
|---|---|
| `demo_bracket` | One part per process, all DFM clean, two bought components, a knob that turns |
| `catalog_demo` | A NEMA 17 on a sheet bracket, coupling, shaft in two 608 bearings, 2020 rail, an imported STEP |
| `swingarm` | A bent-tube swing arm with pivot and axle datums and a 420 mm driving dimension |
| `bridge_demo` | A bearing floating above a plate: select both and ask the agent to bridge them |
| `joints_zoo` | All five joint types |
| `mock_demo` | A mock gear pump whose vendor isn't chosen yet |
| `dfm_violations` | Every DFM rule fires |
| `assembly_problems` | Every assembly check fires |

## Documentation

- [docs/design.md](docs/design.md): the design, decisions and milestones
- [AGENTS.md](AGENTS.md): building, running and testing from a checkout, and the project's rules
- [docs/packaging.md](docs/packaging.md): installers and releases
- [CHANGELOG.md](CHANGELOG.md)

## License

Gusset is free software under the GNU General Public License v3 or later ([LICENSE](LICENSE)). It bundles gmsh (GPL-2.0-or-later), Qt (LGPL-3.0), Open CASCADE (LGPL-2.1 with exception) and others; see [docs/licenses.md](docs/licenses.md).

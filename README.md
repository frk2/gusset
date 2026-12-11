<h1 align="center">Gusset</h1>

<p align="center">
  <b>A DFM-first CAD harness for your coding agent.</b><br> Your agent designs parts that can be made. You point, mark up, review and approve.
</p>

<p align="center">
  <a href="#quick-start">Quick start</a> · <a href="#makers">Makers</a> · <a href="docs/design.md">Design</a> · <a href="AGENTS.md">Contributing</a>
</p>

<p align="center">
  <img src="docs/images/task-diff.png" alt="Gusset reviewing an agent's task: four numbered changes on a bracket assembly, the agent's report card and Approve" width="100%">
</p>

## Overview

Gusset is a desktop CAD app for prototyping functional machines fast, built on [build123d](https://github.com/gumyr/build123d) and Open CASCADE. It is a harness for your own Claude Code: you set out what matters, the agent models it with Gusset's tools and the makers' rules, and you review every change before it lands.

I made this app for myself since I was tired of spending hours making pretty things in CAD that nobody could prototype for me. If you've ever spent hours making a shiny machine and then found out everything has to change to fit existing hardware, Gusset is your friend.

The agent runs on your Claude Code subscription through the `claude` CLI you already have signed in. Gusset never asks for an API key.

### 1. What you specify

Start with the design intent, not the model. Bring in what you already have, then place points, axes, planes and lines with **Point**, **Axis**, **Plane** and **Line**, held by dimensions and constraints that Gusset solves on every change. Here, a cargo bike's swing arm: the frame's bracket and the hub motor as STEP files, the pivot axis, and an 850 mm arm out to the axle, before any part exists.

<p align="center">
  <img src="docs/images/swingarm-spec.png" alt="What you specify: a swing arm's pivot axis on the frame bracket, an 850 mm reference line to the hub motor's axle, and the constraints that hold them, with no parts yet" width="100%">
</p>

### 2. What Gusset builds

Then ask for the rest, a task at a time. The agent built this swing arm on those references: 4130 tube arms and a cross brace cut by OSH Cut, machined dropouts, the pivot hardware, your torque arms imported as made parts, and a brake rotor, wheel and tire as mocks until you choose them. A later task shortened the arm to 550 mm. Each made part is checked against its maker's DFM, and every component is fully constrained.

<p align="center">
  <img src="docs/images/swingarm-built.png" alt="What Gusset builds: the finished swing arm with tube arms, dropouts, torque arms, the hub motor, wheel and tire, every component fully constrained" width="100%">
</p>

### 3. Watch the agent work

Each request is a task with its own agent, working in a sandbox copy of the project: it writes ordinary build123d Python, one file per part. Its changes show on the model as it works, and **Show me** links in its replies glide to what it means, with Gusset's own measurements.

<p align="center">
  <img src="docs/images/show-me.png" alt="A Show me on a staged change: the bracket's new cable hole with Gusset's measured diameter and the agent's note" width="100%">
</p>

### 4. Review the diff

When the agent proposes, **Diff** numbers every change on the model and in its report. Flip between before and after, or click a change to see it alone. **Approve** applies the task as one undoable step; nothing reaches your files before that.

<p align="center">
  <img src="docs/images/diff-focus.png" alt="One change of a task's diff shown alone: a seal groove on the shaft, the parts around it see-through" width="100%">
</p>

### 5. Mark it up

To send a task back, select faces or parts, or press **M** and draw on the model. Each mark gets a number, so "1: bigger hole, 2: round this corner" is enough.

<p align="center">
  <img src="docs/images/markup.png" alt="Mark up: two numbered regions drawn on a bracket and the message that refers to them" width="100%">
</p>

### 6. Made for a process

Every part names its maker and process before any geometry, such as `made(by="oshcut", process=SheetMetal(material="5052-H32", thickness=2.0))`, and that process builds it. The maker's stock, tooling and limits are its DFM rules, checked on every rebuild, so a part that can't be made is an error the agent fixes before it proposes.

<p align="center">
  <img src="docs/images/dfm.png" alt="DFM findings on parts that break a maker's rules, with the offending faces highlighted" width="100%">
</p>

### 7. Live DFM and prices from OSH Cut, RMFG and Arthan

OSH Cut, RMFG and Arthan check a part with their own live DFM and price it. Once you allow a maker for the project, the agent sends it the part's STEP, gets the maker's findings and a price for each lead time, edits the part to clear them and checks again. In the Manufacturers tab you choose how Gusset reaches RMFG and Arthan: their REST API, or their MCP server as you set it up in your agent CLI. A price from before an edit is marked stale. Only your click prepares a cart, and Gusset never places an order.

<p align="center">
  <img src="docs/images/live-check.png" alt="The Manufacturers tab after a live check: OSH Cut's finding on the bracket and its price for each lead time" width="100%">
</p>
<p align="center"><sub>Shown with Gusset's test stand-in for OSH Cut's API: the finding and prices are made up.</sub></p>

### 8. Bought parts from McMaster-Carr

Bearings, screws, motors and extrusions come from the built-in catalog, or press **Enter** to search McMaster-Carr. **Drop in** fetches the STEP into your project and mates it to the face you selected. No account is needed, and McMaster's CAD stays in your project.

<p align="center">
  <img src="docs/images/mcmaster.png" alt="The Components panel searching McMaster-Carr for flanged bushings, with part numbers, specs, prices and Drop in" width="100%">
</p>
<p align="center"><sub>Shown with Gusset's test stand-in for McMaster's search: the part numbers and prices are made up.</sub></p>

### 9. Bridge two parts

Select two components and ask for a part that joins them. The agent proposes parts on different processes, each shown as a ghost with its mass and stiffness.

<p align="center">
  <img src="docs/images/bridge.png" alt="Three bridge variants for holding a bearing above a plate, one shown as a ghost" width="100%">
</p>

## Makers

Gusset knows these shops' stock, tooling and limits, and checks every made part against the one that will make it:

<p align="center">
<a href="https://www.oshcut.com"><img src="docs/images/makers/oshcut.png" alt="OSH Cut: sheet metal and tube" width="180"></a>
<a href="https://www.rmfg.com"><img src="docs/images/makers/rmfg.png" alt="RMFG: sheet metal and tube" width="180"></a>
<a href="https://arthan.com"><img src="docs/images/makers/arthan.png" alt="Arthan: CNC machining" width="180"></a>
<a href="https://sendcutsend.com"><img src="docs/images/makers/sendcutsend.png" alt="SendCutSend: sheet metal and machining" width="180"></a>
<a href="https://www.fabworks.com/"><img src="docs/images/makers/fabworks.png" alt="Fabworks: sheet metal and tube" width="180"></a>
<a href="https://jlccnc.com"><img src="docs/images/makers/jlccnc.png" alt="JLCCNC: machining, turning and sheet metal" width="180"></a>
<a href="https://jlc3dp.com"><img src="docs/images/makers/jlc3dp.png" alt="JLC3DP: 3D printing" width="180"></a>
<a href="https://www.digitalmetal.io/"><img src="docs/images/makers/digitalmetal.png" alt="Digital Metal: investment casting" width="180"></a>
<a href="https://traceframe.ai/"><img src="docs/images/makers/traceframe.png" alt="TraceFrame: composites, quoted from an upload" width="180"></a>
<img src="docs/images/makers/homegrown.png" alt="Homegrown: your own shop's machines" width="180">
</p>

The agent can research and add another maker for you, and **Homegrown** checks parts against the machines in your own shop.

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

Then ask the agent in the panel on the right:

> Add a 2 mm aluminium cover over the bearing, bolted to the base plate with two M3 screws.

On Ubuntu, `python3 scripts/install_desktop_launcher.py` adds Gusset to the app grid (run it from a checkout you'll keep).

## Examples

Open any of these with `uv run gusset examples/<name>`:

| Example | What it shows |
|---|---|
| `demo_bracket` | One part per process, all DFM clean, two bought components, a knob that turns |
| `catalog_demo` | A NEMA 17 on a sheet bracket, coupling, shaft in two 608 bearings, 2020 rail, an imported STEP |
| `swingarm` | A small bent-tube swing arm with pivot and axle datums and a 420 mm driving dimension |
| `bridge_demo` | A bearing floating above a plate: select both and ask the agent to bridge them |
| `joints_zoo` | All five joint types |
| `mock_demo` | A mock gear pump whose vendor isn't chosen yet |
| `dfm_violations` | Every DFM rule fires |
| `assembly_problems` | Every assembly check fires |

## Documentation

[docs/design.md](docs/design.md) has the design, decisions and milestones; [AGENTS.md](AGENTS.md) building, running and testing from a checkout, and the project's rules; [docs/packaging.md](docs/packaging.md) installers and releases; and [CHANGELOG.md](CHANGELOG.md) what changed.

## License

Gusset is free software under the GNU General Public License v3 or later ([LICENSE](LICENSE)). It bundles gmsh (GPL-2.0-or-later), Qt (LGPL-3.0), Open CASCADE (LGPL-2.1 with exception) and others; see [docs/licenses.md](docs/licenses.md).

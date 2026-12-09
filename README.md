# Gusset

An agent-first CAD for functional mechanisms, built on build123d.

You describe what a part must do. The agent builds bodies, assemblies, joints
and parts, and it designs each part for a chosen manufacturing process from the
start: bent sheet metal, bent and laser-cut tube, machined, turned, 3D printed or investment cast. Select faces or bodies
to point the agent at them, or select several bodies and ask it to bridge them.
Bought components such as bearings and fasteners drop in from a catalog, and
joints (build123d mates) connect components.

Native desktop app for Ubuntu and Windows with hardware-accelerated graphics.
The agent is your own Claude Code subscription: Gusset drives the signed-in
`claude` CLI with its own MCP tools.

Status: milestone M6, the first installable release (0.6.0). Install Gusset from a release:
Windows 11 (`Gusset-<version>-windows-x64-setup.exe`, per-user, no admin rights) or Ubuntu 24.04+
(`sudo apt install ./gusset_<version>_amd64.deb`, or the AppImage); see `docs/packaging.md` (including the
SmartScreen warning of unsigned builds) and `docs/licenses.md`. Then install Claude Code and sign in
(`claude auth login`) for the agent; everything else works without it.

Gusset is free software under the GNU General Public License v3 or later (`LICENSE`). It bundles gmsh
(GPL-2.0-or-later), Qt (LGPL-3.0), Open CASCADE (LGPL-2.1 with exception) and others: `docs/licenses.md`.

M1–M4 history: M1 brought the app shell, OCCT viewer with selection,
kernel worker, project format with provenance, agent loop and `gusset-verify`.
M2 makes the process first class: every made part is built with its process's
builder (sheet metal with a flat pattern, tube with LRA bends and laser cuts,
machined setups, turned profiles, printed orientation), its DFM rules run on every
regeneration, and the DFM panel highlights the faces each finding is about. Sheet
and tube stock starts with everything OSH Cut offers; a project can define any
other material, thickness or profile in its own `materials.toml`. M3 makes the project an
assembly: `assembly.py` places instances of parts and bought components and connects them with
build123d's five joints (rigid, revolute, linear, cylindrical, ball) and a `fasten` helper for
screws, with joint frames inferred from selected faces. Gusset counts degrees of freedom, flags
floating components, checks loops and interference (also over each joint's range of motion),
poses the assembly with sliders and exports a BOM with provenance. M4 adds Bridge: select two
components (or faces of them) and the agent proposes 2–3 new parts on different processes, each
previewed as a ghost with its mass and an FE stiffness estimate; applying one adds the part, its
rigid joints, library screws and PEM nuts as one step, and every change can be undone
byte-for-byte (Ctrl+Z). M5 adds the catalog of bought parts and vendor addons (McMaster-Carr's search and STEP
files through mcmaster-cli), and M6 the installers and release CI (`CHANGELOG.md`). See `docs/design.md` for the
design and milestones and `AGENTS.md` to build and run.

```bash
uv sync
uv run gusset examples/demo_bracket      # an assembly; every part DFM clean, 1 DOF
uv run gusset examples/joints_zoo        # all five joint types
uv run gusset examples/assembly_problems # every assembly check fires
uv run gusset examples/bridge_demo       # a floating bearing to bridge to the plate
uv run gusset examples/dfm_violations    # every DFM rule fires
```

On Ubuntu, run `python3 scripts/install_desktop_launcher.py` from a checkout you
plan to keep. This adds Gusset to the app grid for your user, with the same dock
icon when you start it with `uv run gusset`. To pin it, right-click its icon and
choose **Pin to Dock** (or **Add to Favorites**, depending on your Ubuntu version).
Run the script again if you move the checkout or `uv`.

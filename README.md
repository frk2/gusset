# Gusset

An agent-first CAD for functional mechanisms, built on build123d.

You describe what a part must do. The agent builds bodies, assemblies, joints
and parts, and it designs each part for a chosen manufacturing process from the
start: bent sheet metal, bent and laser-cut tube, machined, turned or 3D printed. Select faces or bodies
to point the agent at them, or select several bodies and ask it to bridge them.
Bought components such as bearings and fasteners drop in from a catalog, and
joints (build123d mates) connect components.

Native desktop app for Ubuntu and Windows with hardware-accelerated graphics.
The agent is your own Claude Code subscription: Gusset drives the signed-in
`claude` CLI with its own MCP tools.

Status: milestone M2. M1 brought the app shell, OCCT viewer with selection,
kernel worker, project format with provenance, agent loop and `gusset-verify`.
M2 makes the process first class: every made part is built with its process's
builder (sheet metal with a flat pattern, tube with LRA bends and laser cuts,
machined setups, turned profiles, printed orientation), its DFM rules run on every
regeneration, and the DFM panel highlights the faces each finding is about. Sheet
and tube stock starts with everything OSH Cut offers; a project can define any
other material, thickness or profile in its own `materials.toml`. See `docs/design.md` for the design
and milestones and `AGENTS.md` to build and run.

```bash
uv sync
uv run gusset examples/demo_bracket      # every part DFM clean
uv run gusset examples/dfm_violations    # every DFM rule fires
```

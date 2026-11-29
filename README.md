# Gusset

An agent-first CAD for functional mechanisms, built on build123d.

You describe what a part must do. The agent builds bodies, assemblies, joints
and parts, and it designs each part for a chosen manufacturing process from the
start: bent sheet metal, machined, turned or 3D printed. Select faces or bodies
to point the agent at them, or select several bodies and ask it to bridge them.
Bought components such as bearings and fasteners drop in from a catalog, and
joints (build123d mates) connect components.

Native desktop app for Ubuntu and Windows with hardware-accelerated graphics.
The agent is your own Claude Code subscription: Gusset drives the signed-in
`claude` CLI with its own MCP tools.

Status: milestone M1 (app shell, OCCT viewer with selection, kernel worker,
project format with provenance, agent loop, `gusset-verify`). See
`docs/design.md` for the design and milestones and `AGENTS.md` to build and run.

```bash
uv sync
uv run gusset examples/demo_bracket
```

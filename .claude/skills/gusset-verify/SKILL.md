---
name: gusset-verify
description: Verify Gusset end to end and write an evidence report. Use before opening or updating a pull request, after changing the kernel, viewer, project format, provenance, agent loop or MCP tools, and whenever someone asks to "verify", "run the checks" or "prove it works". Runs unit tests, geometry goldens, provenance validation, offscreen render snapshots, pytest-qt UI smoke tests and scripted agent scenarios (mock CLI; real subscription with --live).
---

# gusset-verify (v2, milestone M2)

One command runs every check and writes a report with its evidence.

```bash
uv sync --locked
uv run gusset-verify                    # headless set, as CI runs it
uv run gusset-verify --gpu --live       # on a workstation: + hardware-GPU check + a real agent turn
uv run gusset-verify --only unit,geometry   # a subset while iterating
```

Linux without a display: `xvfb-run -a -s "-screen 0 1920x1080x24" uv run gusset-verify` (Mesa llvmpipe).

## What runs

| step | what it proves | needs |
|---|---|---|
| unit | provenance schema (every process names a material; `Tube` profiles), materials and stock (OSH Cut catalog, aliases, gauge tolerance, tube lookup, project `materials.toml` overlay and its errors), project format, part header rules, stream-json parsing, CLI detection (missing / signed out / API key stripped), control channel, kernel worker (errors and crash recovery), project service | Python |
| geometry | golden volume, area, bbox and topology counts of `examples/demo_bracket`; STEP and BREP round-trips | Python |
| provenance | `python -m gusset.validate examples/* --build` is clean (with each part's DFM counts); every item of `tests/fixtures/bad_project` is rejected | Python |
| dfm | every DFM rule has a passing and a firing fixture (`tests/dfm/cases.py`) built through the kernel; findings reference real faces/edges; sheet flat-pattern length vs hand-computed bend allowance (90°, 45°, 120°, U channel, radius and K from the OSH Cut gauge) and the DXF/bend table; tube developed length and volume vs hand calculation (3D centreline, square tube through an out-of-plane bend); each process's exports (STEP, DXF, bend table, setup sheet, tube LRA bend table, SVG drawing, 3MF/STL in print orientation); the system prompt's builder examples build with no DFM errors or warnings; a made part's result must come from its process's builder; `demo_bracket` has no DFM errors and `dfm_violations` fires every rule | Python |
| render | offscreen OCCT snapshots (iso/front/top/right and each part); `--gpu` adds a check that the renderer is a hardware GPU | OpenGL |
| ui | pytest-qt: layout A regions, provenance tags and DFM counts in the tree, the DFM panel by severity, clicking a finding highlights its faces/edges (sheet, machined edges, tube), the sheet metal flat-pattern toggle, face/body/edge selection, Ctrl+click multi-select, chips, part errors shown, CLI missing / signed out messages | OpenGL |
| agent | mock CLI (`tests/fake_claude.py`) drives the real MCP server through the window: "make a 60×40×5 machined plate" appears with MACHINED; the sheet metal L-bracket scenario sees DFM errors, calls `dfm`, fixes the part and exports the DXF; selection reaches the agent, sessions resume, parts without provenance are rejected; standalone MCP server with `dfm`, `export` and `materials` | OpenGL |
| live | real turns over the user's Claude Code subscription: the machined plate, and "make a 2 mm 5052 sheet metal L-bracket, 40 mm flanges, two Ø5.5 holes on each flange", which must be DFM clean with a DXF flat pattern, and a 1" x 0.065" 4130 tube U handle, which must be DFM clean on OSH Cut's stock and tooling with a STEP and bend table (opt-in, `--live`) | signed-in `claude`, OpenGL |

## Output

`.gusset-verify/<timestamp>/` (ignored by git): `report.md`, `report.json`, `junit-<step>.xml`,
`pytest-<step>.log`, `provenance.json`, `gl-info.json`, `dfm-rule-cases.json`, `dfm-violations.json`,
`flat-pattern-check.json`, `exports/` (every export kind) and PNG evidence (`render-*.png`, `part-*.png`,
`ui-layout.png`, `ui-face-selection.png`, `ui-dfm-highlight.png`, `ui-dfm-highlight-edges.png`,
`ui-dfm-highlight-tube.png`,
`ui-flat-pattern.png`, `agent-mock-plate.png`, `agent-mock-bracket.png`, `agent-live-plate.png`,
`agent-live-bracket.png`, `agent-live-bracket-flat.png`, `agent-live-tube.png`). Exit code 1 if
any step failed. When you report results, name the commit from the report, which steps ran where (CI vs.
workstation GPU), and attach the screenshots.

## Rules

- Never set `ANTHROPIC_API_KEY`; the live step uses the signed-in `claude` CLI only.
- Never fetch mcmaster.com in tests or fixtures.
- After an intended geometry change, regenerate the goldens with
  `GUSSET_UPDATE_GOLDEN=1 uv run pytest tests/geometry` and say so in the PR.
- A new DFM rule needs a passing and a firing fixture in `tests/dfm/cases.py` (the dfm step fails
  otherwise) and must fire in `examples/dfm_violations`.
- Later milestones add steps here (joints/DOF in M3, bridge in M4, catalog in M5, installers in M6).
  Keep the step table above current.

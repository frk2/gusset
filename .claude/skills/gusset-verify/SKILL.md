---
name: gusset-verify
description: Verify Gusset end to end and write an evidence report. Use before opening or updating a pull request, after changing the kernel, viewer, project format, provenance, agent loop or MCP tools, and whenever someone asks to "verify", "run the checks" or "prove it works". Runs unit tests, geometry goldens, provenance validation, offscreen render snapshots, pytest-qt UI smoke tests and scripted agent scenarios (mock CLI; real subscription with --live).
---

# gusset-verify (v1, milestone M1)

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
| unit | provenance schema, project format, part header rules, stream-json parsing, CLI detection (missing / signed out / API key stripped), control channel, kernel worker (errors and crash recovery), project service | Python |
| geometry | golden volume, area, bbox and topology counts of `examples/demo_bracket`; STEP and BREP round-trips | Python |
| provenance | `python -m gusset.validate examples/* --build` is clean; every item of `tests/fixtures/bad_project` is rejected | Python |
| render | offscreen OCCT snapshots (iso/front/top/right and each part); `--gpu` adds a check that the renderer is a hardware GPU | OpenGL |
| ui | pytest-qt: layout A regions, provenance tags in the tree, face/body/edge selection, Ctrl+click multi-select, chips, part errors shown, CLI missing / signed out messages | OpenGL |
| agent | mock CLI (`tests/fake_claude.py`) drives the real MCP server through the window: "make a 60×40×5 machined plate" appears with MACHINED, selection reaches the agent, sessions resume, parts without provenance are rejected; standalone MCP server | OpenGL |
| live | one real turn over the user's Claude Code subscription creating the plate (opt-in, `--live`) | signed-in `claude`, OpenGL |

## Output

`.gusset-verify/<timestamp>/` (ignored by git): `report.md`, `report.json`, `junit-<step>.xml`,
`pytest-<step>.log`, `provenance.json`, `gl-info.json` and PNG evidence (`render-*.png`, `part-*.png`,
`ui-layout.png`, `ui-face-selection.png`, `agent-mock-plate.png`, `agent-live-plate.png`). Exit code 1 if
any step failed. When you report results, name the commit from the report, which steps ran where (CI vs.
workstation GPU), and attach the screenshots.

## Rules

- Never set `ANTHROPIC_API_KEY`; the live step uses the signed-in `claude` CLI only.
- Never fetch mcmaster.com in tests or fixtures.
- After an intended geometry change, regenerate the goldens with
  `GUSSET_UPDATE_GOLDEN=1 uv run pytest tests/geometry` and say so in the PR.
- Later milestones add steps here (process DFM rules in M2, joints/DOF in M3, bridge in M4, catalog in M5,
  installers in M6). Keep the step table above current.

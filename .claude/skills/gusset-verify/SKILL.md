---
name: gusset-verify
description: Verify Gusset end to end and write an evidence report. Use before opening or updating a pull request, after changing the kernel, viewer, project format, provenance, agent loop or MCP tools, and whenever someone asks to "verify", "run the checks" or "prove it works". Runs unit tests, geometry goldens, provenance validation, offscreen render snapshots, pytest-qt UI smoke tests and scripted agent scenarios (mock CLI; real subscription with --live).
---

# gusset-verify (v5, milestone M5)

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
| assembly | pose math for all five joints vs hand-computed transforms and build123d's `connect_to` (random frames, flips, offsets, either direction, loop closure); frames from planar/cylindrical/spherical faces and circle/line edges, re-finding by signature (renumbered, moved, lost) and the screw seat; DOF counts of the demo (1) and the joints zoo (1+1+2+3); a passing and a firing fixture for every assembly check (`tests/assembly/cases.py`: ground, source, joint target, frame lost/moved, limits, floating, loop, interference, motion interference); `assembly_problems` fires every check; library (bearing, screw) and part `FRAMES`; the assembly tools (add, mate, fasten, edit, set value, remove, undo on a broken file, components-only refusal); BOM contents (quantities per instance, provenance, McMaster order reference) | Python |
| bridge | bridge context for `examples/bridge_demo` (roles, gap 58 mm, the lever's keep-out swept over its swing, default process sheet metal, CLS-M4-2 PEM nuts for the 2 mm plate, default load); every template (sheet Z-bracket, machined block, printed tower, tube strut) builds in staging and is DFM clean with mass, FE flex, no interference, nothing floating and 0 DOF added; staging never touches the project; ghosts (part, screws, new holes); the FE stiffness against hand-computed cantilevers PL³/3EI within 10 % (bar, sheet strip, PETG beam) and the load cases (down, +X, +Y on one mesh; a tall column whose sideways bending dominates; the weakest horizontal direction); apply then undo restores every file byte-for-byte, the undone proposal applies again, redo puts it back; apply adds a made part with provenance, rigid joints to both components, screws and PEM nuts in the BOM; a failed apply rolls the whole step back; a stale proposal is refused; a bridge on a non-component (a source name, a part not in the assembly, one component) is rejected; a variant never modifies a bought component; custom part code with a stated load; a screw in a tapped hole is thread engagement, not interference | Python |
| catalog | every catalog family builds at a representative size (bd_warehouse: bearings, screws, nuts, washers, inserts, O-rings, retaining rings, keys, gears, sprockets, couplings, collars, bushings, pipe, flanges, threads, V-slot; Gusset: NEMA 17/23, round and D shafts, rigid couplings, PEM, T-slot) with valid provenance, its frames and the per-project cache; `data/catalog_index.json` is current; search ranks the expected entry first for 21 queries ("deep groove bearing 10 mm bore sealed" → 6000-2RS, "M4 x 12 socket head", "nema 17" …) and marks what it lacks; drop in onto a selected face is one history step with the suggested joint (bearing rigid in a bore, screw fastened, NEMA 17 on a face with its pilot on the hole, coupling onto the shaft tip), undo restores every file; STEP import in mm and inches (same size), two solids as one component, healing, frames and spec proposed and stored, McMaster part number and product URL from the file name; frame and spec edits survive rebuilds; My library refuses a McMaster download, takes own and other vendors' parts and copies them into another project; a guard fails any lookup of mcmaster.com while search, drop in, import and library run, and a grep finds no network client near McMaster code and no McMaster URL outside the two templates in `data/catalog.toml` | Python |
| render | offscreen OCCT snapshots (iso/front/top/right and each part), the assembly as posed, and a joint posed at two values (`render_view(joints=...)`); `--gpu` adds a check that the renderer is a hardware GPU | OpenGL |
| ui | pytest-qt: the Components panel (Ctrl+Shift+K, search, results with specs and choices, the order term, Drop in onto the selected bore / plate face / shaft with the suggested joint, one undo), "Search McMaster for this" opening the user's browser at a search URL with no request from Gusset, the STEP drop zone and the import dialog prefilled from a McMaster file name (part number required), Add to My library refused for a McMaster download with the reason, an own part added and dropped in from My library, the opt-in Downloads offer of a new STEP; undo/redo refreshes every panel (Mate, part edit, slider, a new part removed from the DFM panel and the selection; bridge cards appliable again after undo); Markdown tables as a no-wrap table or a list by width; Bridge in the selection bar (bearing body + plate top face, "2 selected · Bridge · Mate · Ask…"), the mock agent's three variant cards (process, mass, flex), each card's ghost on hover and pinned on click, Apply (new part in the DFM panel, Assembly checks ✓, joints and screws in the tree, a History step), Ctrl+Z restoring every file byte-for-byte and Ctrl+Shift+Z; parts not in the assembly hidden from the view and listed under "Not in assembly" (opening one shows it; it cannot be bridged); the tree's instances and joints (type, A ↔ B, value), joint glyphs, the Mate flow (two faces → suggested type → joint added → checks run → highlight), joint sliders (live pose, value written on release), Animate, assembly checks that highlight faces/bodies and pose a motion collision; layout A regions, provenance tags and DFM counts in the tree, the DFM panel by severity, clicking a finding highlights its faces/edges (sheet, machined edges, tube), the sheet metal flat-pattern toggle, face/body/edge selection, Ctrl+click multi-select, chips, part errors shown, CLI missing / signed out messages | OpenGL |
| agent | mock CLI catalog scenarios: "put a 6000 bearing in this bore" (catalog_search, place on the selected bore, rigid, nothing floating), "add a NEMA 17 to this plate face and a 5 mm shaft coupler on its shaft" (two places, revolute coupling, 1 DOF), a 6205-2RS not in the catalog (the McMaster search term, no fetch); standalone MCP server with the bridge tools (bridge_context, propose_bridge, render_view(ghost=...), apply_bridge, history, undo); mock CLI (`tests/fake_claude.py`) drives the real MCP server through the window: "mount the bearing in the base plate's bore and put the shaft through it so it can spin" builds the assembly with the assembly tools (rigid bearing, revolute shaft, 1 DOF, no interference); standalone MCP server with the assembly tools; "make a 60×40×5 machined plate" appears with MACHINED; the sheet metal L-bracket scenario sees DFM errors, calls `dfm`, fixes the part and exports the DXF; selection reaches the agent, sessions resume, parts without provenance are rejected; standalone MCP server with `dfm`, `export` and `materials` | OpenGL |
| live | real turns over the user's Claude Code subscription: the machined plate, and "make a 2 mm 5052 sheet metal L-bracket, 40 mm flanges, two Ø5.5 holes on each flange", which must be DFM clean with a DXF flat pattern, and a 1" x 0.065" 4130 tube U handle, which must be DFM clean on OSH Cut's stock and tooling with a STEP and bend table, and "mount the bearing in the base plate's bore and put the shaft through it so it can spin", which must come out with a revolute joint, 1 DOF and no interference over the full turn, and on `bridge_demo` with the bearing and the plate's top selected, Bridge with "hold this bearing 58 mm above the plate; it has to be stiff": at least 2 variants on different processes with mass and flex; applying one gives a made part with provenance, rigid joints to both components, screws in the BOM, nothing floating, no interference and the catalog scenarios: "put a 6000 bearing in this bore" with the bore selected (catalog_search, place, a rigid joint, nothing floating), "add a NEMA 17 to this plate face and a 5 mm shaft coupler on its shaft" (both placed and mated, no interference), a 6205-2RS the catalog lacks (a McMaster search term and a request to download and drop the STEP, nothing fetched) (opt-in, `--live`) | signed-in `claude`, OpenGL |

## Output

`.gusset-verify/<timestamp>/` (ignored by git): `report.md`, `report.json`, `junit-<step>.xml`,
`pytest-<step>.log`, `provenance.json`, `gl-info.json`, `dfm-rule-cases.json`, `dfm-violations.json`,
`flat-pattern-check.json`, `exports/` (every export kind), `assembly-check-cases.json`,
`assembly-problems.json`, `bom-demo.csv`, `bom-demo.md` and PNG evidence (`render-*.png`, `part-*.png`,
`ui-layout.png`, `ui-face-selection.png`, `ui-dfm-highlight.png`, `ui-dfm-highlight-edges.png`,
`ui-dfm-highlight-tube.png`,
`ui-flat-pattern.png`, `agent-mock-plate.png`, `agent-mock-bracket.png`, `agent-live-plate.png`,
`agent-live-bracket.png`, `agent-live-bracket-flat.png`, `catalog-generators.json`, `catalog-search.json`, `catalog-drop-in.json`, `catalog-step-import.json`, `catalog-my-library.json`, `bridge-stiffness-load-cases.json`, `ui-undo-refresh.png`, `ui-bridge-undo-reapply.png`, `ui-agent-table-narrow.png`, `ui-agent-table-wide.png`, `ui-components-panel.png`, `ui-components-drop-in.png`, `ui-components-mcmaster.png`, `ui-components-stepper.png`, `ui-import-dialog.png`, `ui-library-refused.png`, `ui-my-library.png`, `ui-downloads-offer.png`, `agent-mock-catalog-bearing.png`, `agent-mock-catalog-stepper.png`, `agent-live-catalog-*.png`/`.txt`, `agent-live-tube.png`, `render-assembly-iso.png`,
`render-zoo-arm-0.png`, `render-zoo-arm-90.png`, `ui-assembly.png`, `ui-joint-slider-90.png`, `ui-animate-zoo.png`,
`ui-mate-bar.png`, `ui-mate-interference.png`, `ui-mate-done.png`, `ui-motion-interference.png`,
`ui-assembly-checks.png`, `agent-mock-assembly.png`, `agent-live-assembly.png`, `bridge-context.json`, `bridge-variants.json`, `bridge-apply.json`, `bridge-undo.json`,
`bridge-tube-strut.json`, `bridge-stiffness-cantilever.json`, `ui-bridge-selection.png`, `ui-bridge-cards.png`,
`ui-bridge-ghost-A.png`/`-B`/`-C`, `ui-bridge-applied.png`, `ui-bridge-undo.png`, `ui-not-in-assembly.png`,
`agent-mcp-bridge-ghost.png`, `agent-mcp-bridge.json`, `agent-live-bridge-cards.png`, `agent-live-bridge-ghost.png`,
`agent-live-bridge-applied.png`, `agent-live-bridge-*.json`). Exit code 1 if
any step failed. When you report results, name the commit from the report, which steps ran where (CI vs.
workstation GPU), and attach the screenshots.

## Rules

- Never set `ANTHROPIC_API_KEY`; the live step uses the signed-in `claude` CLI only.
- Never fetch mcmaster.com in tests or fixtures.
- After an intended geometry change, regenerate the goldens with
  `GUSSET_UPDATE_GOLDEN=1 uv run pytest tests/geometry` and say so in the PR.
- A new DFM rule needs a passing and a firing fixture in `tests/dfm/cases.py` (the dfm step fails
  otherwise) and must fire in `examples/dfm_violations`.
- A new assembly check needs a passing and a firing case in `tests/assembly/cases.py` and must fire in
  `examples/assembly_problems`.
- Later milestones add steps here (installers in M6).
- Never commit McMaster CAD; STEP fixtures are generated (`tests/fixtures/step_fixtures.py`).
- After a bd_warehouse upgrade or a change to its catalog families, rerun `scripts/catalog_index.py`.
  Keep the step table above current.

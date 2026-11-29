# Gusset design

Gusset is an agent-first CAD for functional mechanisms, built on build123d.
The user describes what a mechanism must do; the agent builds parts, places
bought components, connects components with joints, and designs every made part
for its manufacturing process from the start. The user points the agent at
geometry by selecting bodies, faces and edges, and can select several bodies and
ask the agent to bridge them with a new part.

Decided with Faraz on 2026-11-28. The visual mockups are in the Toastty
workspace Scratchpad "Gusset — design & mockups".

## Decisions

| Topic | Decision |
|---|---|
| App stack | Python. PySide6 (Qt 6) desktop app. OCCT's native V3d/AIS viewer (OpenGL, hardware accelerated) embedded in a Qt widget, picking exact B-rep faces/edges/bodies. build123d + OCP run in a separate kernel worker process. Native on Ubuntu and Windows. |
| Agent | The user's own **Claude Code subscription**: Gusset drives the installed, signed-in `claude` CLI headless (directly, or through the Python `claude-agent-sdk`, which launches that CLI). Gusset never sets or asks for `ANTHROPIC_API_KEY`. Gusset's tools are an MCP server the CLI loads; the same server also lets an interactive Claude Code session drive Gusset. |
| Layout | Layout A: model tree left, viewport center, process/DFM panel under the viewport, agent panel docked right with selection chips. |
| Source of truth | A project is a folder. Each made part is a build123d Python file with a declared process header. Git-friendly and diffable. |
| Provenance | **Every part and component carries metadata saying where it comes from** (see below). A part without valid provenance is an error. |
| Catalog | Built-in parametric library (bd_warehouse, Apache-2.0) plus McMaster parts the user downloads themselves. The agent never fetches McMaster pages. See "McMaster-Carr rules". |
| Verification | A `gusset-verify` skill in the repo, growing every milestone. |

## Project folder

```
my-mechanism/
  gusset.toml            # project name, units, default materials
  assembly.py            # components, placements and joints
  parts/<name>.py        # made parts: provenance header + build123d code
  components/<name>/     # bought parts: component.toml + model.step (+ specs)
  exports/               # STEP, DXF flat patterns, 3MF, drawings
  .gusset/               # history, caches (local only)
```

## Provenance metadata (required on every part)

Every component in an assembly is either **made** or **bought**.

Made parts declare the process in the part file, before any geometry:

```python
from gusset import made, SheetMetal
PART = made(
    process=SheetMetal(material="5052-H32", thickness=1.5, bend_radius=1.5),
)
```

`process` is one of `SheetMetal`, `Machined`, `Turned`, `Printed`. Each carries
its own parameters (material, stock, machine/axes, smallest tool, printer
technology, layer height and so on) and selects the builder and DFM rules for
that part.

Bought parts carry a `component.toml`:

```toml
[source]
kind = "bought"
vendor = "mcmaster"          # "mcmaster", another vendor name, or "library"
part_number = "…"            # vendor part number when known
url = "…"                    # product page, when known
description = "Deep groove ball bearing, 10 mm bore, sealed"
cad_origin = "user_download" # user_download | parametric | user_step
retrieved = "2026-11-28"

[library]                    # only for vendor = "library"
generator = "bd_warehouse.bearing.SingleRowDeepGrooveBallBearing"
size = "M10-26-8"
order_as = { vendor = "mcmaster", search = "6000-2RS" }
```

The model tree, the BOM export and the agent all show provenance: process tag
(SHEET / MACHINED / TURNED / PRINTED) for made parts, vendor and part number for
bought parts.

## Processes

| | Sheet metal | Machined | Turned | 3D printed |
|---|---|---|---|---|
| Builder | Flat blank + bends, flanges, tabs, PEM hardware | Stock block minus operations from named setups | Revolved profile on one axis + cross holes, flats, threads | Free solid + print orientation + settings |
| Hard rules | Uniform thickness, bend radius ≥ t, bend relief, hole-to-bend ≥ 2.5t | Tool reach per setup, internal radius ≥ tool radius, min wall, tap depth | Max diameter ≤ bar stock, min groove width, undercut access | Overhang ≤ 45° or support, min wall, bridging span, hole compensation |
| Outputs | STEP, flat-pattern DXF, bend table | STEP, setup sheet | STEP, turned-profile drawing | 3MF/STL in orientation |
| Outside checks | OSH Cut / RMFG DFM and quote | later | later | slicer preview |

## Process builders and DFM (M2)

Every made part is built with its declared process's builder. A part file creates
it from its header, `b = PART.builder()`, and assigns `result = b.part()` (or the
builder). Plain build123d stays available for inputs: sketches, profiles, a
printed part's solid. The kernel rejects a made part whose `result` does not come
from a builder, or from a builder of another process or other parameters, with
`error_kind = "builder"`. Code: `src/gusset/processes/`.

| | Builder | Exports |
|---|---|---|
| Sheet metal | `base_flange(profile)`, `edge_flange(on, side, length=, angle=, inside_radius=, direction=, width=/inset=, relief=)`, `tab`, `cutout`, `hole`, `pem("CLS-M4-1", ...)`. A tree of flats joined by bends; the folded solid (bends are cylindrical shells r .. r + t) and the flat pattern (each bend becomes a strip one bend allowance long, `BA = angle (r + K t)`) both come from that construction. Flange `length` is the outside dimension from the parent's outer mold line. | `step`, `dxf` (CUT and dashed BEND layers), `bend_table` (CSV + Markdown) |
| Machined | `stock()`, `setup(name, approach)` with a work plane on the stock face the tool sees, then `face`, `pocket`, `profile`, `bore`, `drill`, `tap`, `chamfer`, `fillet`, `cut(solid)`. The part is the stock minus the operations; each operation keeps its setup. | `step`, `setup_sheet` (Markdown + JSON) |
| Turned | Half-section in (r, z) about Z: `profile`/`steps`, `groove`, `bore`, `internal_groove`, `chamfer_end`, `thread` (metadata); then `cross_hole` and `flat` cut from the revolution. | `step`, `drawing` (SVG), `dxf` |
| Printed | `solid(shape)`, `orient(build_direction)`, `settings(supports=, printer=, nozzle=)`. | `3mf`, `stl` (both in print orientation, on the bed), `step` |

DFM runs on every regeneration. A finding has a rule id, severity
(error/warning/info), message, measured value, limit and the faces/edges involved
as selection references (the same `component/topology/index` the viewer uses).
The rules (`processes/rules.py`):

- **Sheet**: uniform thickness (ray-cast through every flat face), stock gauge,
  inside bend radius ≥ material minimum (≥ t by default), relief where a bend ends
  inside the sheet, hole/cut-out to bend line ≥ 2.5 t, hole to edge ≥ t, flange
  length ≥ 4 t + r, hole diameter ≥ t, PEM sheet thickness and edge distance,
  flat pattern does not overlap itself (its size and bend deductions are a note).
- **Machined**: internal corners along a tool axis ≥ smallest tool radius, every
  machined face reachable from a declared setup (faces the tool and nothing in
  the way), minimum wall and floor, depth / tool diameter, tap drill and blind tap
  depth, standard drill sizes.
- **Turned**: largest diameter ≤ bar, stocked bar size, length ≤ `max_length`,
  length/diameter (tailstock, steady rest), groove width ≥ insert, internal
  features open to an end (enclosed cavity = error, undercut behind a bore =
  warning), thread spec on its diameter.
- **Printed**: overhang beyond the technology limit from the build direction
  without supports, minimum wall, bridging span, build volume, hole compensation
  note.
- **All**: the material is in the data (else generic limits, warning).

Limits come from data files in `src/gusset/data/`: `materials.toml` (families,
aliases), `sheet_metal.toml` (K-factor, stock gauges with minimum inside radius
and flange per material and thickness, factors), `pem.toml`, `machining.toml`
(walls, floors, depth ratios, end mills, drill series, tapping), `threads.toml`,
`turning.toml` (bar sizes, slenderness, groove insert), `printing.toml`
(per-technology limits, printers' build volumes).

The UI's DFM panel (under the viewport) lists the active part's results by
severity with measured value and limit; clicking one highlights its faces and
edges on top of the scene. The tree shows each part's error and warning counts.
Sheet metal parts can switch to their flat pattern (blank plus dashed bend
lines). The agent gets `dfm(part)` and `export(part, kind)`; `new_part`,
`edit_part` and `regen` return the DFM summary; the system prompt carries the
builder APIs and every rule, and tells the agent to settle the process before
geometry and to fix DFM errors before reporting done.

`examples/demo_bracket` is DFM clean (no errors). `examples/dfm_violations`
fires every rule at least once.

## Joints

All five build123d joints: `RigidJoint`, `RevoluteJoint`, `LinearJoint`,
`CylindricalJoint`, `BallJoint`. Joints connect **components only**, never bare
bodies. The agent infers joint locations from selected faces/edges (an axis from
a cylindrical face, a plane from a planar face).

## Bridge

Select two or more bodies/faces, choose Bridge. The agent proposes 2–3 variants
on different processes (default process from the parts being joined), previews
each as a ghost with mass and stiffness, and on apply adds the new made part,
rigid joints, fasteners from the catalog, then runs DFM, interference and DOF
checks. One undoable history step.

## McMaster-Carr rules

Researched 2026-11-28 (https://www.mcmaster.com/termsandconditions,
https://www.mcmaster.com/help/api/):

- No scraping, mirroring, retaining copies or redistributing site content.
  `robots.txt` disallows ClaudeBot and other AI agents.
- CAD models are for deciding whether to purchase; no redistributing or making
  them available to third parties; no AI training on them.
- The official API is for approved customers with a client certificate; data is
  for use within the customer's company only; sharing needs written consent.

Therefore: Gusset ships no McMaster data or CAD and keeps no shared cache. The
user opens McMaster in their own browser and downloads a STEP; Gusset imports it
into that one project's `components/` with provenance `vendor = "mcmaster"`.
The agent never fetches McMaster pages. Library parts may carry a McMaster
search term or part number as plain text for ordering.

## Architecture

- **UI process**: PySide6 window, panels, agent chat, OCCT viewer.
- **Kernel worker** (separate process): runs part scripts with build123d,
  process builders and DFM, joints, interference, DOF, mass/stiffness. Sends
  shapes to the UI as BREP.
- **Agent**: the user's `claude` CLI, headless, with Gusset's MCP server
  (tools such as list_project, get_selection, new_part, edit_part, regen,
  add_joint, bridge, catalog_search, place, verify, render_view). Each user
  message carries the current selection as structured references.

## Milestones

Each is its own task and pull request.

1. **M1** Window (layout A), OCCT viewer with selection, kernel worker,
   project folder + provenance schema, agent loop over the Claude Code
   subscription, `gusset-verify` v1, CI on Ubuntu and Windows.
2. **M2** The four process builders and their DFM rules (see "Process builders and DFM").
3. **M3** Components and joints, kinematic preview.
4. **M4** Bridge.
5. **M5** Catalog: bd_warehouse library, McMaster user-download import, own STEP library.
6. **M6** Windows packaging and installers; release CI.

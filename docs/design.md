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
  materials.toml         # optional: the project's own materials, sheet gauges, tubes, bars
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
    process=SheetMetal(material="5052-H32", thickness=1.6),
)
```

`process` is one of `SheetMetal`, `Tube`, `Machined`, `Turned`, `Printed`. Every
process names its `material` (required). Each carries its own parameters (sheet
thickness, tube profile/size/wall, stock, machine/axes, smallest tool, printer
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
(SHEET / TUBE / MACHINED / TURNED / PRINTED) for made parts, vendor and part number for
bought parts.

## Processes

| | Sheet metal | Tube | Machined | Turned | 3D printed |
|---|---|---|---|---|---|
| Builder | Flat blank + bends, flanges, tabs, PEM hardware | Round/square/rectangular/custom section along straights and bends (LRA) + laser cuts | Stock block minus operations from named setups | Revolved profile on one axis + cross holes, flats, threads | Free solid + print orientation + settings |
| Hard rules | Uniform thickness, gauge's bend radius, bend relief, hole-to-bend ≥ 2.5t | Bend tooling radius, straight between bends, stick length, cuts ≥ 1 D from bends | Tool reach per setup, internal radius ≥ tool radius, min wall, tap depth | Max diameter ≤ bar stock, min groove width, undercut access | Overhang ≤ 45° or support, min wall, bridging span, hole compensation |
| Outputs | STEP, flat-pattern DXF, bend table | STEP, LRA bend table + cut length | STEP, setup sheet | STEP, turned-profile drawing | 3MF/STL in orientation |
| Outside checks | OSH Cut / RMFG DFM and quote | OSH Cut tube laser + bender | later | later | slicer preview |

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
| Tube | `straight(L)`, `bend(angle, rotate=, radius=)` (LRA: feed, rotation of the bend plane from the previous bend, angle; a rotary-draw bender's program) or `centerline(points, radius=)`; `place(loc)`. Laser cuts: `hole(d, at=, angle=, through=)`, `slot`, `cope(end, diameter, angle=, rotate=, offset=)` (fishmouth), `miter(end, angle)`, `cut(solid)`. Straights are extrusions and bends revolutions of the section in a material frame that the bend rotates, so square tube stays square through out-of-plane bends. `profile="custom"` takes `section(sketch)`. | `step`, `bends` (LRA CSV + Markdown with stock, cut length, cuts, corner points) |
| Machined | `stock()`, `setup(name, approach)` with a work plane on the stock face the tool sees, then `face`, `pocket`, `profile`, `bore`, `drill`, `tap`, `chamfer`, `fillet`, `cut(solid)`. The part is the stock minus the operations; each operation keeps its setup. | `step`, `setup_sheet` (Markdown + JSON) |
| Turned | Half-section in (r, z) about Z: `profile`/`steps`, `groove`, `bore`, `internal_groove`, `chamfer_end`, `thread` (metadata); then `cross_hole` and `flat` cut from the revolution. | `step`, `drawing` (SVG), `dxf` |
| Printed | `solid(shape)`, `orient(build_direction)`, `settings(supports=, printer=, nozzle=)`. | `3mf`, `stl` (both in print orientation, on the bed), `step` |

DFM runs on every regeneration. A finding has a rule id, severity
(error/warning/info), message, measured value, limit and the faces/edges involved
as selection references (the same `component/topology/index` the viewer uses).
The rules (`processes/rules.py`):

- **Sheet**: uniform thickness (ray-cast through every flat face), stock gauge
  (within the gauge's tolerance), gauge can be bent (OSH Cut does not bend every
  gauge), inside bend radius ≥ the gauge's tooling radius (≥ t without gauge data),
  relief where a bend ends inside the sheet, hole/cut-out to bend line ≥ 2.5 t,
  hole to edge ≥ t, flange length ≥ the gauge's minimum flange (≥ 4 t + r without
  data; longer past 90°), hole diameter ≥ the gauge's laser minimum (warning below
  the recommended size), PEM sheet thickness and edge distance, flat pattern does
  not overlap itself (its size and bend deductions are a note).
- **Tube**: stock tube (profile, size and wall; a custom section is a note), bend
  tooling (each bend's centreline radius has rotary-draw tooling for that stock;
  only round tube has any), straight between bends and at the ends ≥ the tooling's
  minimum (1.5 D without data), developed cut length ≤ the stick, laser-cut holes
  and slots ≥ 1 D from every bend's tangent line, cut size ≥ the wall.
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
aliases, links to vendor stock), `stock_oshcut.toml` (below), `sheet_metal.toml`
(K-factor and factors for thicknesses without gauge data), `tube.toml` (factors
for tubes without stock data), `pem.toml`, `machining.toml`
(walls, floors, depth ratios, end mills, drill series, tapping), `threads.toml`,
`turning.toml` (bar sizes, slenderness, groove insert), `printing.toml`
(per-technology limits, printers' build volumes).

### Materials and stock

Every process names a material, and any material, sheet thickness or tube profile
is allowed. Stock comes from three layers, merged by `processes/data.py`:

1. `materials.toml`: Gusset's materials (family, aliases, processes) and `stock`
   links to vendor materials, so `"5052-H32"` gets every OSH Cut 5052 gauge and
   `"304 stainless"` the #2B, #4, #1, #8, mechanical and ornamental stock.
2. `stock_oshcut.toml`: everything OSH Cut offers today (52 materials, 289 sheet
   gauges, 354 round/square/rectangular tubes and pipes), generated by
   `scripts/oshcut_stock.py` from OSH Cut's public material list and converted to
   mm. A sheet row has the thickness and tolerance, whether the press brake bends
   it, the inside radius and K-factor its tooling makes, minimum flanges and holes
   and the largest blank; a tube row has the profile, size, wall, stick length,
   weld seam and its bend tooling (centreline radius and minimum straight). Every
   vendor material is also a material by its own name, code or unique alloy.
   Tests and the app never fetch; rerun the script when the catalog changes.
3. The project's `materials.toml` (same schema: `[material."<name>"]` with
   `family`, `aliases`, `processes`, `sheet = [...]`, `tube = [...]`, `bars = [...]`).
   A new name adds a material; an existing name or alias extends it. The kernel
   reads it before building (`data.set_project`); an invalid file is an error on
   every part. The agent's `define_material` tool writes it, and `materials(query,
   process)` lists materials with their stock.

A thickness, tube or bar that no layer lists is allowed but gets the process's
stock warning (`sheet.gauge`, `tube.stock`, `turned.bar_size`); a material no layer
knows gets `common.material` and the generic factors.

The UI's DFM panel (under the viewport) lists the active part's results by
severity with measured value and limit; clicking one highlights its faces and
edges on top of the scene. The tree shows each part's error and warning counts.
Sheet metal parts can switch to their flat pattern (blank plus dashed bend
lines). The agent gets `dfm(part)`, `export(part, kind)`, `materials(query,
process)` and `define_material(...)`; `new_part`,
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

## Assemblies and joints (M3)

A project is an assembly of **components**: instances of made parts and bought
components. `assembly.py` declares them, one statement each, so it diffs well and
tools can find, change and remove a statement by its name (`gusset.assembly.source`
edits the text with `ast` and keeps everything else as written). It runs in the
kernel worker like the part files. Code: `src/gusset/assembly/`.

```python
from gusset.assembly import *

ASSEMBLY = Assembly("Demo bracket")
ASSEMBLY.add("base_plate", ground=True)          # instance name = source name
ASSEMBLY.add("bearing", "bearing_6000")          # instance "bearing" of components/bearing_6000
ASSEMBLY.add("screw_1", "screw_m5x12")           # a source may be instanced any number of times

ASSEMBLY.rigid("bearing_in_bore", face("base_plate", 13, type="cylinder", radius=13, center=(0, 0, 5)),
               frame("bearing", "outer"))
ASSEMBLY.revolute("shaft_spin", frame("bearing", "bore"),
                  face("shaft", 8, type="cylinder", radius=5, center=(0, 0, 17.2495), at=(0, 0, 0)),
                  angle=0, limits=(0, 360), offset=-2)
ASSEMBLY.fasten("screw_1", hole=face("bracket", 10, type="cylinder", radius=2.75, center=(10, -20, 0.8)))
```

- **Instances.** One component is grounded (`ground=True`; none = the first is held fixed with
  a warning; more than one is an error). `at`/`rotate` place a grounded or floating instance;
  every other instance takes its placement from its joint. Provenance flows from the source
  to each instance, the tree and the BOM.
- **Joint sides** are refs on component instances only: `origin(inst)`, `frame(inst, name)`,
  `face(inst, index, signature...)`, `edge(inst, index, signature...)`. Anything else (a
  bare location, a part that is not instanced, both sides on one component) is an
  `assembly.joint_target` error; the tools refuse it up front.
- **Frames** (origin, z, x in the component's own coordinates) are inferred: a planar face
  gives a plane frame at its centroid with z out of the material; a cylindrical or conical
  face, circular edge or line edge gives an axis (z signed toward +Z, else +Y, else +X) with
  its origin at the face's `start` (default), `mid`, `end` or the projection of a point `at`;
  a spherical face gives its centre. x is build123d's default x for that z (`Plane(z_dir=z)`).
  Part files may name frames with `FRAMES = {"hinge": Axis(...), "seat": Location(...), ...}`;
  library components get them from their generator (bearing: `bore`, `outer`, `top`,
  `bottom`; screws: `axis`, `head`, `tip`; plus their build123d joints `a`, `b`).
- **Re-finding.** A face or edge ref keeps the index and the geometric signature from
  `topology.py`. After a rebuild the index is checked against the signature; a face whose
  index changed is re-found by its signature (info), the only face of the same type and size
  somewhere else is re-found with a warning (`assembly.frame_moved`), and otherwise the joint
  is reported with the nearest candidates (`assembly.frame_lost`).
- **Pose** (`assembly/pose.py`, OCP only, so the UI poses the viewport for sliders without the
  kernel): side b's frame is put on side a's, then moved by the joint:
  `P_b L_b F = P_a L_a O M(value)`, with offset `O`, flip `F` (half turn about x; automatic
  when both frames are planes, so the faces touch) and motion `M`: rigid none, revolute
  rotation about z, linear translation along z, cylindrical both, ball intrinsic XYZ
  rotation. This is build123d's `connect_to` (tests compare against it); build123d's
  `LinearJoint` keeps the moving part's orientation, here the frames also align.
- **Solving.** A breadth-first walk from the grounded component places every component
  reached through valid joints (a joint is traversed from either side). Values outside
  their limits are errors and are clamped. Defaults: revolute 0..360°, linear 0..100 mm,
  cylindrical both, ball ±45° per axis.
- **Loops.** No general loop solver in M3: a joint whose two components are already placed
  closes a loop; the motion it would need is compared with what the joint allows, and a
  mismatch is an `assembly.loop` error with its size in mm and degrees (consistent loops are
  info, with the joint value that closes them).
- **DOF.** Rigid 0, revolute 1, linear 1, cylindrical 2, ball 3 per joint; the total is the
  tree's sum minus `6 - f` per consistent loop. A component not connected to the grounded
  one is `assembly.floating` (6 free DOF, reported apart).
- **Interference** at the current pose: every pair of placed components whose boxes
  overlap is intersected (`BRepAlgoAPI_Common`); more than 0.01 mm³ is an error with the
  faces of both (exact fits such as a shaft in a bearing bore give zero). **Over motion**:
  for each moving joint, its subtree is posed at samples over its limits (revolute 12 per
  full turn or 13 over a partial range, linear 9, cylindrical 5 × 8, ball 5 per axis) and
  checked against the rest; each colliding pair is one `assembly.motion_interference`
  finding with the joint values where it hits and the worst pose.
- **fasten(screw, hole, seat=None, depth=0)**: a rigid joint from the hole's axis where it
  pierces the seat face (default: the planar face around the hole at its +z end) to the
  screw's `head` frame (underside of the head), so the screw's axis lies on the hole's and
  the head sits on the face.
- **BOM** (`assembly/bom.py`): one line per source, quantity = instances; made parts with
  process, material and stock; bought parts with vendor, part number or library generator
  and size, and the order reference (`order_as`, e.g. a McMaster part number as text).
  `exports/bom.csv` and `exports/bom.md`.

The UI's tree lists the instances (tag, source, grounded/floating) and a Joints section
(type, component A ↔ B, value). Selecting faces or edges on two components shows a **Mate**
bar that suggests the joint type (two round faces: revolute; two planes: rigid; two spheres:
ball; two lines: linear; a library screw and a hole: fasten) and adds it. The bottom area
has tabs: Process / DFM, **Assembly checks** (DOF and every check's findings; clicking one
highlights its faces or components, and a motion collision poses the joint where it hits)
and **Joints** (a slider per joint value that poses the viewport at once and writes the
value into `assembly.py` on release, and an Animate toggle that sweeps the joint over its
limits). The viewer draws each joint's axis or frame as a glyph.

Agent tools: `list_assembly`, `joint_frames(component)`, `add_component`, `add_joint`,
`edit_joint`, `set_joint_value`, `remove`, `fasten`, `check_assembly` and `export_bom`;
`render_view` renders the assembly as posed and takes `joints={name: value}`. Each edit
keeps the previous file in `.gusset/history`, and an edit that makes `assembly.py` fail to
run is undone. `examples/demo_bracket` is an assembly (1 DOF, no interference over the full
turn), `examples/joints_zoo` uses all five joints (7 DOF) and `examples/assembly_problems`
fires every check.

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
2. **M2** The process builders (sheet metal, tube, machined, turned, printed), their DFM rules
   and the OSH Cut stock catalog (see "Process builders and DFM").
3. **M3** Components and joints, kinematic preview (see "Assemblies and joints").
4. **M4** Bridge.
5. **M5** Catalog: bd_warehouse library, McMaster user-download import, own STEP library.
6. **M6** Windows packaging and installers; release CI.

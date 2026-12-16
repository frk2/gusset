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
| Agent | The user's own **Claude Code subscription** by default: Gusset drives the installed, signed-in `claude` CLI headless (directly, or through the Python `claude-agent-sdk`, which launches that CLI). The user may pick **Codex** (their ChatGPT plan) or **Antigravity** (their Google account) instead ("Agent CLIs", decided 2026-12-11). Gusset never sets or asks for an API key (`ANTHROPIC_API_KEY`, `OPENAI_API_KEY`, `GEMINI_API_KEY`…) and strips them from every CLI. Gusset's tools are an MCP server the CLI loads; the same server also lets an interactive Claude Code session drive Gusset. |
| Layout | Layout A: model tree left, viewport center, process/DFM panel under the viewport, Agent, Tasks and Components docked right. The project name and path live in the window title. Menus and the main toolbar use icons, with the Gusset mark beside the wordmark. |
| Viewport look | Bodies look like what they are made of, and their form and edges read at a glance as in other CAD: physically based (PBR) shading lit by a smooth studio Gusset makes itself (a bright sky overhead falling off to a mid-grey floor, a little brighter to the front left; image-based lighting baked once per view; the background stays the plain gradient), plus a camera-relative key light, 8x MSAA. A metal shades by what it reflects, so the top, front and side of a box read as three tones and a tube shades light to dark across its diameter; the studio has no softboxes or walls, so a turning part shows no hard light and dark bands. Metals are a little rough (bare steel 0.44). Every body traces its edges in 1.6 px lines of the theme's edge colour (a lighter one on a near-black finish such as black oxide) and, on a GPU, its outline (OCCT's silhouette pass; not on a see-through mock). The dark theme's viewport is a mid-dark grey (not near black), so black parts stand out from it. On a hardware GPU (the "high" tier, `look.quality`) an overhead light casts shadow maps onto a ground disc under the scene that fades into the background, with a grid on it drawn by its own shader (lines every 10^n mm: the finest level shown has cells of at least 9 px and fades in as it grows, so the spacing follows the zoom without a jump; the lines fade out before the disc does and towards the back of the floor, which gives the orthographic view depth), and curved faces mesh finer; software OpenGL (llvmpipe: CI, virtual displays, VMs) gets the "low" tier, the same lighting and edges without ground, grid, shadow, outline or the finer mesh, at its old frame rate. `GUSSET_VIEW_QUALITY=high|low` overrides. A made part takes the finish of its material's family (aluminium, stainless, steel, brass, plastic …), a bought part the finish of its catalog family (black oxide screws, polished bearing steel, anodized extrusion, a painted motor can); finishes live in `data/appearance.toml`. Process stays visible as the tag in the tree; a bridge ghost keeps its process colour. Drivers without PBR fall back to Phong with the same finishes. |
| Viewport hover | Hover highlights for bodies, faces and edges use the scene's depth, so opaque geometry in front hides the covered portions. Datums, references, dimensions, constraints and joint glyphs, drawn over the parts, take the hover and the click before the part behind them. Every hover, snap and pick keeps the colour of what it lights, a little brighter, never a colour of its own: a part's finish lifted toward white (a small step under the cursor, a larger one selected); a datum's, reference's, dimension's, constraint's or joint glyph's lines and tag a step away from the viewport (toward white on the dark theme, toward black on the light one), and a little wider; the Dimension, Measure, Point, Axis, Plane and Line tools' snaps and picks in the colour of the part (or datum) they are on. Findings, Show me and diffs keep their own colours, which say what they mean. The amounts live in `app/theme.py` (`HOVER_LIFT`, `PICK_LIFT`, `SNAP_LIFT`, ...). Asked for by Faraz on 2026-12-08 ("the yellow is too much"). |
| Selecting design intent | A datum, reference, dimension, constraint or joint is selected like a part: a click on it in the viewport or on its model tree row draws it in the pick colour, selects its row, and puts it in the agent's selection (a chip; `topology` datum, reference, dimension, constraint or joint). Hovering it in the viewport draws it in the hover colour, as a part. Asked for by Faraz on 2026-12-07; see "Datums, dimensions and constraints". |
| Sketch on a picked plane | With Point, Axis or Line the first click picks a primary plane and locks it: the other primary planes hide (their traces stay, dotted), the view glides square to it (for Axis, to the iso view, so an axis square to the plane shows as a line), and every click after adds on it (Point and Axis one at each click, at once, unnamed; Line its chain), snapped to what crosses the plane, the origin included, and held coincident with it. The three tools share the plane; Esc ends a chain, then leaves the plane (the view glides back), then ends the tool; the bar's plane chip leaves too. Plane picks its plane and hides the others but keeps the 3D view. Requested by Faraz on 2026-12-08 (Scratchpad mockup "Sketch on a picked plane", all four answers A); see "Reference geometry". |
| Sketch on any face | Point, Axis, Plane and Line pick any flat thing as their plane, not only Top, Front and Right: a part's flat face, a reference plane, a part's plane datum (the nearest under the cursor; a face lights in its part's colour a step brighter, a round face or an edge does not light). The reference is held on that plane and follows it when the part changes or moves (`on=face("bracket", 7, ...)`); a face a rebuild loses is an error, the reference keeping the plane the face had. A plane parallel to Top, Front or Right takes its axes; a slanted one has U along its longest straight edge and V across it. Locked on a face, all three primary planes hide (their traces on it stay) and the view looks square at it (Axis: the same three-quarter view of it as iso is of Top). Requested by Faraz on 2026-12-08 (Scratchpad mockup "Sketch on any face", all four answers A); see "Reference geometry". |
| Axis from geometry | Axis makes an axis from what is clicked, with the constraints that hold it: a round face (coaxial, at once), a straight edge (Add: along it), two parallel edges (midway), two circles or two points (through both), a point and an edge or axis (parallel) or a flat face or plane (square to it). No mode: a flat face or plane with nothing held locks a sketch plane as before. The axis lies on no plane (4 free) and its constraints hold it at 0 DOF. Requested by Faraz on 2026-12-08 (Scratchpad mockup "Axis from geometry", Q5 and Q6 both A); see "Reference geometry". |
| Constraining two references | The Origin, the primary planes and a line's ends are selected like references; with one selected, a plain click on another reference, datum, plane or the Origin adds it, and the selection bar offers that pair's CAD constraints (Coincident, On line, Midpoint, Parallel, Perpendicular, Concentric, Collinear, In plane, Equal length) and a distance or angle, added directly and solved. **Symmetric** takes three: two of one kind and the plane, axis or line they mirror about (the pair's ⇋ Symmetric…, then a click on the mirror). Decided with Faraz on 2026-12-07 and 2026-12-08; see "Reference geometry". |
| Constraining any two | A part's faces, edges and vertices pair too, with each other and with reference geometry: with one face, edge, vertex or reference selected, a plain click on another adds it, and the selection bar under the view bar's pills offers every constraint of the pair and a distance or angle, in place of Bridge, Mate, Mock and Ask (the Mate chip still offers a joint). Vertices are picked with the view bar's **Vertices** pill (off by default). A straight edge is a line (Midpoint, Collinear, Equal length), a round face or edge its axis. Between two fixed things (a component with freedom left is not fixed: "Constraints move components") a constraint that holds now adds directly; one that does not is dashed with ↗, and its click is a UI shortcut: the agent adds it and changes the model so it holds. Decided with Faraz on 2026-12-08 (Scratchpad mockup "Constrain any two": Q1 A, Q2 A, Q3 A, Q4 B); see "Reference geometry". |
| Constraints move components | A driving dimension or constraint moves a component within its degrees of freedom, as it moves a reference: a floating component (no joint to the grounded one) in all six, a jointed one only through the free values of the joints between it and the grounded one (what hangs on it moves too); a floating group (joined to each other, not to the grounded one) hangs on its root and moves as one, so what a child's own joints cannot reach moves the root; the grounded component and a fixed one never move. Parts follow the layout: a part moves before it turns, and a reference moves only for what no part can take. Direct and live: the constraint is one undoable step, the part glides to where the solver puts it and the status bar says how far, and assembly.py keeps where it starts. A joint its constraints hold has its slider locked. Decided with Faraz on 2026-12-08 (Scratchpad mockup "Constraints move components", all three answers A); see "Constraints move components". |
| Constraints and dimensions apart | The model tree lists REFERENCES (datums and reference geometry), DIMENSIONS and CONSTRAINTS as three sections. In the viewport a constraint is a badge just beside what it relates, with no leader; one nobody named (`parallel_2`, `constraint_4`) shows its symbol alone. A click on a constraint (its badge or its row) lights the elements it relates. Reference lines are solid, never dotted, whether they float or not. Asked for by Faraz on 2026-12-08. |
| What relates to a component | A component selected (a click on its model tree row, or on it in the viewport: a face, edge or vertex of it counts) lights what relates to it: its datums, the references placed on its faces, every dimension and constraint with an end on it (or on a reference placed on it), and what those tie it to at their other end (a reference, another part's datum, a primary plane, the Origin). In the viewport each is drawn one step stronger, as under the cursor (its own colour, never one of its own); in the tree its row is tinted light blue with a light blue bar (cyan-leaning in the classic family, whose accent is blue). They are only lit: none joins the agent's selection, and picking anything else or a click on empty space clears them. Asked for by Faraz on 2026-12-08 (Scratchpad mockup "Related items for a clicked component": Q1 B, Q2 A in light blue, Q3 A). |
| Hide anything | Every model tree row (each part, joint, datum, reference, dimension and constraint, and the Origin and the three primary planes, now rows at the top of REFERENCES) has an eye: a click hides or shows it in the viewport. A right-click in the viewport hides what is under it: a part (**Hide**, **Isolate**: the other parts hide; then **Unisolate** brings them back; the same in a diff), a joint's glyph, a datum, reference, dimension or constraint (**Hide** above its menu), the Origin or a primary plane (**Hide** alone); on nothing, **Show all hidden (N)**. **H** hides the selection. A section's eye is its view-bar pill, the big switch (JOINTS: Joint axes; REFERENCES: Reference; DIMENSIONS and CONSTRAINTS: Dimensions; PARTS has none, so its eye hides every part): off, its rows' eyes grey out, each keeping its own state, and those hidden stay hidden when it comes back. Hiding is a view setting, kept in the project's `.gusset/view.json` (no undo step, nothing for the agent). Asked for by Faraz on 2026-12-08 (Scratchpad mockup "Hide anything": Q1 C, Q3 A, Q4 A named Isolate; the pill is the big switch); see "Hiding one thing at a time". |
| Viewport highlights | A highlighted body (a joint's two components, an assembly check's, a task's or a view's parts) is tinted in the scene's depth, so nearer parts still cover it; a finding's faces and edges draw over everything, since they can sit inside a part or behind another. A click in the scene (a pick or empty space, not the view cube), another row in the tree, or Clear dismisses a highlight; an empty click also deselects the tree, so the same joint can be clicked again. |
| UI look | On Linux the Ubuntu theme (Yaru-like: orange `#E95420` accent, neutral greys, Ubuntu Sans), elsewhere the classic blue on warm grey. Both come dark (the default: near-black panels, a charcoal viewport, a floor, edge lines and view cube to match) or light; Settings ▸ Dark mode switches from the next start. `GUSSET_THEME` overrides family, mode or both (`ubuntu`, `light`, `classic-dark`). All colours come from `app/theme.py`. View changes glide (eased camera), bars and tabs fade in; `GUSSET_REDUCED_MOTION=1` makes them instant. |
| Interface size | Start at the desktop font size. On Hyprland with unscaled XWayland, use the monitor scales unless Qt scaling is overridden. Omarchy’s shell text size fills in for the default xcb font. Settings ▸ Interface size or Ctrl++ (also Ctrl+=) and Ctrl+− change the interface by 10% steps, from 80% to 200%. The percentage is saved across projects. Ctrl+0 clears it. These keys leave the camera alone. |
| Source of truth | A project is a folder. Each made part is a build123d Python file with a declared process header. Git-friendly and diffable. |
| Provenance | **Every part and component carries metadata saying where it comes from** (see below). A part without valid provenance is an error. |
| Manufacturers | Every made part names its maker, `made(by="oshcut", process=...)`: OSH Cut, RMFG, SendCutSend, JLCCNC, Arthan, JLC3DP, Fabworks, Digital Metal or Homegrown (the user's own shop), plus `gusset.makers` addons. The maker's stock, tooling and limits are the part's DFM. Decided with Faraz on 2026-11-29; see "Manufacturers". |
| No manual edits | Gusset has no manual edits as traditional CAD has them. Every change to a part or the assembly is an agent **task** the user reviews and approves. The quick buttons that change parts or the assembly (Mate, Use on a bridge card, Keep pose, Lock down to a bought component, Use <maker>) are **UI shortcuts**: each sends the agent the change the user chose, with the selection, and the agent stages it in a task. Drop in, bought STEP import, Undo/Redo, Revert to and settings stay direct. Made STEP import goes to the agent. Decided with Faraz on 2026-11-30; see "UI shortcuts". Dimensions and constraints the user adds with the Dimension tool are direct too (they never change geometry); only a driving dimension's new value goes to the agent (decided with Faraz on 2026-12-05, "Dimensions by hand"). A Ctrl-drag of a component through its degrees of freedom is direct too: release writes where it left it (decided with Faraz on 2026-12-08, Q3 B of "Component DOF and Ctrl-drag"; see "Ctrl-drag"). |
| Diff and Show me's | Every agent conversation shows its work in the viewport. A task agent's **Diff** is what it staged, coloured as a diff (green added, red removed, orange changed) as it stages; the main agent's is the project. The agent explains it with **Show me's**: blue pills that glide the camera there, turn the other parts see-through and draw its notes and Gusset's measured dimensions on the geometry. Every Show me in the app looks and behaves the same. Decided with Faraz on 2026-12-07 (replacing the 2026-12-04 proposals); on 2026-12-09 the app named a task's the **Diff**, a toggle on its conversation's review bar beside Approve and Reject, and Preview went; on 2026-12-11 the agent's tool and skill dropped the old name scratchpad too; see "Diff and Show me's" and "Show me". |
| Mock parts | A part whose vendor or maker is not decided yet is a **mock**, `PART = mock("what it is", becomes=...)`: modelled from scratch by the agent around at least one attach point, no maker, DFM or quote until it is locked down to a bought component or a made part. Decided with Faraz on 2026-11-30; see "Mock parts". |
| Modified bought parts | A bought part a maker then machines or turns to fit (`PART = modified("<component>", by=..., process=Machined(...)\|Turned(...), changes=[...])`) is a made part whose stock is the bought part. It costs a purchase plus a machining job, so it is never the agent's default: it changes the made parts first and modifies a bought part only when the user allows it (a card, or their own **Modify…**). The tree shows **BOUGHT** and a **✎ MACHINED** pill; the process panel the bought part and the numbered changes with what Gusset measures. Decided with Faraz on 2026-12-09 (Scratchpad "Modified bought parts": Q1 B, Q2 A, Q3 A, Q4 A); see "Modified bought parts". |
| Catalog | Catalogs, all searched at once and grouped in the Components panel: the built-in parametric library (bd_warehouse, Apache-2.0, plus Gusset's own generators), My library, McMaster-Carr (a vendor catalog: McMaster's own search through mcmaster-cli, on Enter) and the user's own catalogs, which the agent adds and customizes in the user's folder (decided 2026-11-30). Vendor addons (`gusset.vendors`): McMaster-Carr's search, prices and STEP files through mcmaster-cli, no browser and no account (decided 2026-12-09). See "Catalogs", "Vendors" and "McMaster-Carr rules". |
| Datums, dimensions, constraints | Design intent is drawn in the viewport at all times: **datums** (a part's `DATUMS`, a component's `[datums]`: a swing arm's pivot and axle axes) as cyan chain lines, dashed planes and crosses with name tags; **dimensions** and **constraints** (`ASSEMBLY.dimension`, `ASSEMBLY.constrain` in assembly.py) as drawing-style dimension lines and ∥ ⊥ ◎ ≡ badges, measured by the kernel on every solve. A target or constraint that no longer holds is an error (`assembly.constraint`) that blocks a task. The agent adds them (`add_dimension`, `add_constraint`, `component_frames(datums=)`) when it creates or imports a part, only the fewest that define the model (the kernel lists any that define nothing the rest does not as `redundant`, and the agent removes its own), named for the part's intent once the user confirms it (three guesses), generic (axis_1) until then. Drawn by OCCT in the scene (not a Qt overlay), so render_view and report pictures match the screen. The user adds reference points, axes, planes and lines with the toolbar's **Point**, **Axis**, **Plane** and **Line**, each placed on a primary plane (Top, Front, Right, drawn small and dimmed at the origin, which is drawn and picked as a point too) and left floating until driving dimensions place it (the kernel solves them on every change), also in an empty project before any part; the view bar's **Reference** toggle shows or hides all reference geometry. The user adds dimensions too, with the **Dimension** tool: hover snaps to vertices, midpoints, centres and axes; a dimension is **driving** (a target every model change must keep) or **variable** (display only). Decided with Faraz on 2026-12-05, 2026-12-06 and 2026-12-07; see "Datums, dimensions and constraints", "Dimensions by hand" and "Reference geometry". |
| Verification | A `gusset-verify` skill in the repo, growing every milestone. |
| License | GPL-3.0-or-later (decided 2026-11-29 with the gmsh question): releases bundle gmsh (GPL-2.0-or-later) and carry their source. See `docs/licenses.md`. |

## Project folder

```
my-mechanism/
  gusset.toml            # project name, units, default materials
  materials.toml         # optional: the project's own materials, sheet gauges, tubes, bars
  assembly.py            # components, placements and joints
  parts/<name>.py        # made parts: provenance header + build123d code
  components/<name>/     # bought parts: component.toml + model.step (+ specs)
  tasks/T-<n>/           # the agent's tasks: task.json, the report's pictures, markup and diff shapes
  exports/               # STEP, DXF flat patterns, 3MF, drawings
  .gusset/               # history, caches, task sandboxes (local only)
```

The task records are part of the project: they go with it into git, a copy or an archive, so whoever opens it
sees how it got here. Gusset writes them (`tasks.py`); they are not project files a task changes, and undo does not
touch them. Decided with Faraz on 2026-12-02; records from before then move from `.gusset/tasks/` when the
project opens.

## Provenance metadata (required on every part)

Every component in an assembly is either **made** or **bought**, or a **mock** standing in for
one of them until its source is decided (see "Mock parts").

Made parts declare the process in the part file, before any geometry:

```python
from gusset import made, SheetMetal
PART = made(
    by="oshcut", process=SheetMetal(material="5052-H32", thickness=1.6),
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
(SHEET / TUBE / MACHINED / TURNED / PRINTED) and maker for made parts, vendor and part number for
bought parts, MOCK and "undecided" for mock parts.

- **Part thumbnails** (`part_thumbnails.py`, `app/tree_thumbs.py`; asked for by Faraz on 2026-12-11). Each part's
  and component's row in the model tree starts with a tiny image of it (30 px, `data/appearance.toml
  [tree_thumbnail]`), in the finish the viewer gives it, beside its name; an outlined slot until it is in, none for a
  part that does not build; a hidden part's is dimmed with its name. Drawn in the kernel worker (op
  `part_thumbnail`) from the BREP the kernel already wrote for the viewer, by the catalog's rasterizer
  (`catalog/thumbnail.py`, its look from `data/catalog.toml [thumbnail]`; a rod or rail laid along the diagonal, a
  flat or bent part seen from higher when that shows it bigger, a thin body drawn at least `min_width` wide so it is
  never a hairline), and kept as a PNG in the project's
  `shared_cache_dir` (`thumbnails/`, the 2000 most recently used): a vendor's CAD, and its picture, never leaves its
  project. A PNG is named by the BREP's content hash, the finish and the look, so a part drawn once is read again on
  every open, and a changed part or finish gets a new one. The tree asks for them after it is shown, on one
  background thread, cached files first (decoded on the UI thread); a render waits for the kernel like any request,
  so opening a project is not slower and a build waits for at most one render. It is background work: the busy gear
  and the Status tab's top line do not show it (`worker.BACKGROUND_OPS`).

## Processes

| | Sheet metal | Tube | Machined | Turned | 3D printed | Cast (investment) |
|---|---|---|---|---|---|---|
| Builder | Flat blank + bends, flanges, tabs, PEM hardware | Round/square/rectangular/custom section along straights and bends (LRA) + laser cuts | Stock block minus operations from named setups | Revolved profile on one axis + cross holes, flats, threads | Free solid + print orientation + settings | Free solid at its finished size (no draft; the maker adds shrink) |
| Hard rules | Uniform thickness, gauge's bend radius, bend relief, hole-to-bend ≥ 2.5t | Bend tooling radius, straight between bends, stick length, cuts ≥ 1 D from bends | Tool reach per setup, internal radius ≥ tool radius, min wall, tap depth | Max diameter ≤ bar stock, min groove width, undercut access | Overhang ≤ 45° or support, min wall, bridging span, hole compensation | Walls 2–8 mm, internal fillets, cast holes ≥ 3 mm and blind ≤ 2 × width, no sealed void, L/W ≤ 8 |
| Outputs | STEP, flat-pattern DXF, bend table | STEP, LRA bend table + cut length | STEP, setup sheet | STEP, turned-profile drawing | 3MF/STL in orientation | STEP |
| Outside checks | OSH Cut / RMFG DFM and quote | OSH Cut tube laser + bender | later | later | slicer preview | Digital Metal quote on its site |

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
| Cast | `solid(shape)`: any solid at its finished size. Investment casting needs no draft; the maker scales the pattern for shrink and cuts off the gates. Bores, fits and threads are machined after casting. | `step` |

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
- **Cast** (investment): wall at least the minimum (ray through the material), thick section over the
  maximum wall (the ray's midpoint's distance to the surface, so a plate's edge does not count as a thick
  wall; warning), sharp internal corners and internal fillets below the minimum radius (concave edges and
  concave cylinders sweeping less than 175°), holes (concave cylinders sweeping round, grouped by axis):
  narrower than cast reliably (warning: drilled after casting) and blind deeper than the ratio (error above
  2 x, warning above 1.5 x), a void sealed inside (a second shell), length / width of the part's box, and a
  note on how the holes come out as cast (tolerance per 10 mm, Ra, shrink). The agent's builder notes and
  these rules are in the gusset:gusset-casting skill rather than the system prompt (Windows' command line
  limit).
- **All**: the material is in the data (else generic limits, warning).

Limits come from data files in `src/gusset/data/`: `materials.toml` (families,
aliases, links to vendor stock), the makers' stock files (below; downloaded on the user's
machine, never shipped), `sheet_metal.toml`
(K-factor and factors for thicknesses without gauge data), `tube.toml` (factors
for tubes without stock data), `pem.toml`, `machining.toml`
(walls, floors, depth ratios, end mills, drill series, tapping), `threads.toml`,
`turning.toml` (bar sizes, slenderness, groove insert), `printing.toml`
(per-technology limits, printers' build volumes), `casting.toml` (generic investment casting limits,
replaced by a maker's `[maker.<id>.cast]`).

### Materials and stock

Every process names a material, and any material, sheet thickness or tube profile
is allowed. Stock comes from three layers, merged by `processes/data.py`:

1. `materials.toml`: Gusset's materials (family, aliases, processes) and `stock`
   links to vendor materials, so `"5052-H32"` gets every OSH Cut 5052 gauge and
   `"304 stainless"` the #2B, #4, #1, #8, mechanical and ornamental stock.
2. The makers' stock files, `stock_<maker>.toml` in the maker data folder: for OSH Cut
   everything it offers (52 materials, 289 sheet gauges, 354 round/square/rectangular
   tubes and pipes on 2026-11-29), converted to mm from its public material list by
   `makers/stock/oshcut.py`; RMFG's, SendCutSend's the same way (see "Maker stock").
   A sheet row has the thickness and tolerance, whether the press brake bends
   it, the inside radius and K-factor its tooling makes, minimum flanges and holes
   and the largest blank; a tube row has the profile, size, wall, stick length,
   weld seam and its bend tooling (centreline radius and minimum straight). Every
   vendor material is also a material by its own name, code or unique alloy.
   Tests read the snapshots in `tests/fixtures/stock/` and never fetch.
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

ASSEMBLY.rigid("bearing_in_bore", face("base_plate", 12, type="cylinder", radius=13, center=(0, 0, 5)),
               frame("bearing", "outer"), join=pressed())
ASSEMBLY.revolute("shaft_spin", frame("bearing", "bore"),
                  face("shaft", 11, type="cylinder", radius=5, center=(0, 0, 17.25), at=(0, 0, 0)),
                  angle=0, limits=(0, 360), offset=-2)
ASSEMBLY.rigid("bracket_on_plate", face("base_plate", 13, type="cylinder", radius=2.1, center=(-30, 20, 4), at="end"),
               face("bracket", 11, type="cylinder", radius=2.75, center=(10, 20, 0.8)),
               join=fastened("screw_1", "screw_2"))
ASSEMBLY.fasten("screw_1", hole=face("bracket", 10, type="cylinder", radius=2.75, center=(10, -20, 0.8)))
```

- **Instances.** One component is grounded (`ground=True`; none = the first is held fixed with
  a warning; more than one is an error). `at`/`rotate` place the grounded instance; every other
  instance takes its placement from its joint. Provenance flows from the source to each instance,
  the tree and the BOM.
- **Joints, not positions.** The agent places every component but the grounded one by a joint. A
  position is the exception and needs the user's explicit yes (decided with Faraz on 2026-12-07,
  Scratchpad mockup "Explicit placement: ask first, anchor what is fixed"):
  - `add_component` and `place` refuse `at`/`rotate` for a component that is not grounded, and
    `add_joint`/`edit_joint` refuse a rigid joint from one component's origin to another's with only an
    offset (a position dressed as a joint). Gusset's own drops are not refused: `place` without a target
    beside the assembly, and STEP imports at the file's placement (both float until joined).
  - When nothing in the design can hold a component yet, the agent adds it without a position and calls
    `ask_position(component, at, rotate, why)`: a card in the task's conversation, **Use a joint instead**
    or **Allow: fix in place**, and the agent ends its turn. Only the user's click answers it (the task
    record's `cards.positions`); there is no agent tool that does. Allow is a shortcut, `fix_position(component,
    at, rotate)` at the numbers the card showed; Use a joint sends the agent a message to join it.
  - `fix_position` writes `ASSEMBLY.add(name, source, at=..., rotate=..., fixed=True)` only at a position the
    user allowed in that task (else refused); `release=True` takes it away. The standalone MCP server has no
    card: its agent asks in chat, and `fix_position` takes its word.
  - A fixed instance is placed at its position like the grounded one: 0 DOF, not floating (an info finding under
    `assembly.floating` says it is fixed and allowed), its joints are loops the tree must close.
  - **The anchor.** What is held at a position shows ⚓: the model tree's row (`⚓ grounded`, `⚓ fixed by
    position`) and a tag over the component in the viewport (`⚓ name · grounded` / `· fixed`, drawn with the
    dimensions from the kernel's `annotations.anchors`, hidden by the Dimensions toggle and in a diff). Reference
    geometry keeps `· fixed` when its dimensions fix it: dimensions place it, not a position.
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
  reached through valid joints (a joint is traversed from either side). Then each group of
  components joined to each other but not to the grounded one is walked the same way from its
  root (the first of them in assembly.py), which stays where assembly.py puts it: the group is
  posed through its joints and moves as one (decided with Faraz on 2026-12-08). Values outside
  their limits are errors and are clamped. Defaults: revolute 0..360°, linear 0..100 mm,
  cylindrical both, ball ±45° per axis.
- **Loops.** No general loop solver in M3: a joint whose two components are already placed
  closes a loop; the motion it would need is compared with what the joint allows, and a
  mismatch is an `assembly.loop` error with its size in mm and degrees (consistent loops are
  info, with the joint value that closes them).
- **DOF.** Rigid 0, revolute 1, linear 1, cylindrical 2, ball 3 per joint; the total is the
  tree's sum minus `6 - f` per consistent loop. A component not connected to the grounded
  one is `assembly.floating`, reported apart: a lone one or a group's root 6 free DOF, a
  component on a floating group its joint's. Its message, the Checks panel and the status bar use the tree's words
  (`assembly/holds.py`; decided with Faraz on 2026-12-09): "floating" only for a component nothing holds (`loose is
  floating: nothing holds it`), else what holds it and its DOF (`block is constrained · 3 DOF`, `wheel is on floating
  cart · 7 DOF`, `seated is fully constrained`); the Checks header counts only what nothing holds (`2 floating`), and
  the status bar after a drop in or a bridge says `floating: loose, cart; block constrained · 3 DOF`.
- **Interference** at the current pose: every pair of placed components whose boxes
  overlap is intersected with `BRepAlgoAPI_Common` (in OCCT's parallel mode, which gives the
  same result as the serial Boolean in about half the time) and adaptive volume integration.
  Before it, a pair whose faces' boxes (OCCT's `BRepBndLib.Add`, each holding its whole face) never meet, and
  where no solid of one is inside a solid of the other (OCCT's solid classifier on one vertex), shares no volume:
  it is not intersected (`interference.apart`). That skips only Commons that would find nothing, so the results
  are the same; on a swing arm it skipped 8 of a 1800-face motor's 14 Commons (about 1 s each).
  A pair that is not apart gives Common only the solids of each that are not apart from the other
  (`interference.near`): a screw against a 19-solid motor intersects the motor's housing, not all its faces (about
  1 s to 0.3 s a pair), and finds the same volume and faces (numbered in the whole shape). A pair whose near faces
  make Common expensive (`MESH_MIN_COST`, faces of one times faces of the other) is also tried on coarse meshes
  (`interference.meshes_apart`): no triangle of one within twice both meshes' deflection of the other
  (`BRepExtrema_ShapeProximity`) and neither inside the other (one point of each solid, OCCT's classifier built once
  per solid) is apart too (a motor's hub in a tire's ring: 3.3 s to 1 s). Like `apart`, it only skips a Common that
  would find nothing.
  **Pair workers** (decided with Faraz on 2026-12-11, option D of "how far to speed up the checks"). OCP holds
  Python's lock while OCCT works, so the kernel cannot run two Commons at once; a solve with `pairpool.MIN_PAIRS` or
  more pairs not known yet (a first open, a changed part) collects them first (`PairResults.prefetch`) and hands them
  to a few worker processes (`kernel/pairpool.py`, `python -m gusset.kernel.pairpool`; `GUSSET_PAIR_WORKERS`,
  default 3, fewer on a machine with fewer cores, 0 for none), the slowest first. Each gets both shapes as OCCT
  binary BREPs (every bit kept) and the pair's key, runs the same check, and sends back the result with its common
  shape, so the solve then reads every pair as before and finds the same results. The first look at a build starts
  the workers when pairs wait, so they are ready for the full solve; they stop after two idle minutes or with the
  kernel, and a worker that fails leaves its pairs to the kernel. On the swing arm (98 pairs, none known): the full
  solve's interference 20.5 s before, 13.5 s with the near solids and meshes alone, about 7 s with three workers;
  on a loaded machine the whole cold solve went from 45–57 s to 11 s.
  More than 0.01 mm³ is an error with the faces of both; flush faces and exact fits
  (a shaft in a bore) have no volume. The limits live in `data/interference.toml`.
  Gusset ships OCCT 8.0.1 with two Boolean fixes (frk2/OCCT 62897471d2, the wheels
  on that fork's releases, the diff in `packaging/source/`). PyPI's build drops a
  section curve that ends on a face boundary within the edge's tolerance, and does
  not split a section curve where it leaves an edge lying on both faces, so Common
  of a ruled spline tube cope against a cylinder could come back empty, also for a
  rebuilt cope whose bore edge lies exactly on the cross tube's OD
  (`tests/geometry/test_rebuild_cope.py`). Linux x86_64, Windows and Intel macOS
  use it; Apple silicon keeps PyPI's build until an arm64 wheel exists.
  Each pair's result is kept for the same two built shapes at the same relative pose: in memory while the
  kernel holds the builds, and on disk in `.gusset/cache/interference/` (`assembly/interference.py`
  `PairStore`), keyed by both BREP files' content hashes, where the second sits in the first's coordinates
  (rounded to 1e-9 mm and 1e-12 in the rotation), the OCCT build and the limits, so an open of an unchanged
  project does not intersect every pair again (17 s of a 30 s open on a swing arm with a motor). The check always
  runs with the first shape in its own coordinates and the second at the rounded key, so one key always gets the
  same Boolean; parts that move together (a swing arm's subtree after a Ctrl-drag) keep their results, and only
  the pairs whose relative pose changed are intersected again (the solve after a 15° drag of that swing arm's
  wheel: 42 s to 1.5 s). Each build records its BREP's content hash (`brep_hash`); a shape's metrics (volume, area, box,
  validity: seconds for a big STEP component) are kept per hash in `.gusset/cache/metrics/`
  (`kernel/diskcache.py`). Both are only caches: a missing or broken file is computed again, and the least
  recently used files go past a limit. A library or STEP component's first build uses the shape read back from
  its cache BREP, as later builds do, so its hash is the same on every build.
  These caches, and the STEP reads, library builds and rebuild comparisons, are named by what they were made
  from, so a task's sandbox, a scratch copy or a bridge overlay inside the project uses the project's folder
  (`project.shared_cache_dir`): a task that rebuilds every source reads them instead of computing them again
  (55 s → 6 s for a new task on the swing arm). Files named after a part or component (its BREP, its weld beads)
  stay in each copy's own cache.
  **The first look at a build.** Opening a project, and building a task's sandbox when its task is first shown,
  solve first with only the pairs already known (`solve(known_only=True)`): the assembly carries `pending` (how
  many pairs wait) and leaves out what they could change (interference now and over motion, and
  `assembly.rigid_join`, whose screws' engagement is an overlap). The model and the other checks show at once and
  the checks panel says "checking interference of N pairs…"; the full solve follows in the same call
  (`ProjectService.regen(early=True)`), and only it reaches the agent's tools. With every pair known, the first
  solve is the full one.
  **A part's last build, reused** (`kernel/partcache.py`). Opening a project ran every part script again: a mock
  tire with a 60-cut tread was 18 s of the swing arm's 26 s first look, the same tire every time. Each successful
  build of a part is kept in the project's shared cache folder (`parts/`: its record, its BREP as the viewer reads
  it, and a BREP its build wrote such as a sheet part's flat pattern), and a later build reads it back instead of
  running the script when its key is the same: the part's name and source, Gusset's own code and data (each
  package file's size and time), the OCCT build, the maker data on this machine (downloaded stock, added makers,
  the Homegrown machines), `gusset.toml` and `materials.toml`, and the project's other files a part can read
  without importing them (beside `assembly.py` and under `parts/`, not Python). What a build loaded is recorded and
  checked on reuse: the project's own Python modules (a helper it imports) and a modified bought part's component.
  Only a whole project's build reuses (opening it, a rebuild of everything): a part named to build (an edit, a
  rebuild of that part) always runs its script, and so does every part while the Status tab's Verbose is on.
  The kernel then measures and solves against the BREP read back without the viewer's triangles; its content hash
  is the build's, so the pair and metrics caches still find it. The Status tab says "cached". On the swing arm
  (measured on a loaded machine, main and this change in turn) a reopen's first look went from 35–40 s to 3–4 s.
  **The model while a slow part builds.** The app's builds (`regen_async`: opening a project, a whole rebuild)
  ask the kernel for `progress`: the sources that were quick last time build first (each source's last build time
  is kept in the project's cache folder, `build_seconds.json`, only a hint), and before one that took a second or
  more last time, or after three seconds of quicker builds, the kernel sends what is built so far with the assembly
  solved from it (`runner._send_progress`: no motion, only the pairs already known, no weld beads). A component
  joined to the grounded one only through a source not built yet has no placement in it, so it never shows at a
  wrong place first. Only the viewport shows it (`MainWindow._show_partial`, the status bar names what still
  builds); the tree, the checks, the BOM and the agent's tools wait for the whole build, and the camera glides out
  when it adds parts. The project itself opens once the window is on screen (`turns.after_shown`), so the
  desktop shows Gusset before the project's files and the kernel worker start (asked for by Faraz on 2026-12-09).
  **Over motion**:
  for each moving joint, its subtree is posed at samples over its limits (revolute 12 per
  full turn or 13 over a partial range, linear 9, cylindrical 5 × 8, ball 5 per axis) and
  checked the same way against the rest. Each colliding pair is one
  `assembly.motion_interference` finding with the joint values where it hits and the
  worst pose. Unchanged source shapes reuse a pair's whole result when both are at the
  same exact placements again, as in a re-check after another part changed.
- **fasten(screw, hole, seat=None, depth=0)**: a rigid joint from the hole's axis where it
  pierces the seat face (default: the planar face around the hole at its +z end) to the
  screw's `head` frame (underside of the head), so the screw's axis lies on the hole's and
  the head sits on the face.
- **How a rigid joint is held** (`join=`, checked by `assembly.rigid_join`, an error). Every
  rigid joint names its join; a rigid joint without one is not allowed:
  - `fastened("screw_1", ...)`: screws placed with `fasten` in a hole of one of the two
    components, each ending in a nut (a catalog nut, insert or PEM joined to the screw or threaded
    by it, or a PEM nut a sheet part's process records) or a tapped thread in the other component
    (the screw's shank runs along a hole narrower than its thread, or its thread overlaps the hole's
    wall). A screw that is not a library screw with a metric size cannot be checked (warning).
  - `clamped("clamp", ...)`: the component instance(s) that clamp the two together (a clamp, its
    halves and their screws, a set screw), joined to the assembly. A coupler or collar clamps
    itself and may be one of the two sides; any other clamp is a third component.
  - `welded(edge(inst, n, ...))`: an edge of one of the two components that lies along the other
    one at the solved pose (sampled along its length, within `data/joins.toml` `max_gap`). The fit-up
    is a warning, never an error: an edge that strays farther still holds the joint, with a warning
    on the joint and in the checks (the measured gap, the edge highlighted). An optional
    `process="mig"` or `"tig"` says how the viewer draws the bead (see "Cosmetics"); by default the two
    parts' materials choose it.
  - `pressed(fit=None)`: a press fit; one side must be a press-in part (bearing, bushing, PEM, insert, or a mock
    that becomes one). Its two sides may overlap as the fit; `fit="H7/s7"` names the ISO 286 classes (see "Press
    fits and tolerances").
  The categories (hardware, nuts, self-clamping, press-in) are data in `data/joins.toml`, matched
  against a library component's catalog category. A rigid joint with hardware on a side (a nut on
  a screw, a washer, a set screw in its hole) or a mock part needs no join, and `fasten` joints are
  the screws themselves. Gusset's tools refuse to write a new rigid joint without a join
  (`add_joint`, `edit_joint`, Mate's "Held by" choice); `fasten` adds its screw to the fastened
  rigid joint it holds (`holds=`, or the only one on the hole's component, or the one whose other
  side the screw threads into); catalog `place`, bridge variants and lock-down write or ask for
  the join. A file that still has a rigid joint without one loads and solves, with this error on
  the joint until it says how it is held.
- **BOM** (`assembly/bom.py`): one line per source, quantity = instances; made parts with
  process, material and stock; bought parts with vendor, part number or library generator
  and size, and the order reference (`order_as`, e.g. a McMaster part number as text).
  `exports/bom.csv` and `exports/bom.md`.
- **BOM tab** (`app/bom_panel.py`, decided with Faraz on 2026-12-09, Scratchpad mockup "BOM tab mockup"): a tab of
  the right dock beside Components, for its height. Every BOM line grouped by who it is ordered from: a maker for made
  parts (the PEM hardware it presses in goes with it), a vendor for bought ones (a library part's `order_as` vendor),
  "No vendor" for the user's own STEP parts, "To be decided" for mocks (last, in italics). Each group's line has its
  piece count, lead time (the maker's `lead_time`, or a live quote's days) and the total of the prices Gusset has;
  each part's line its quantity and total, with what it is and its unit price under its name. Total means cost:
  the known prices add up, and the total says how many lines it leaves out ("+ N without a price"); "—" where Gusset
  has no number. Prices come only from what Gusset already holds: a made part's cached live quote (OSH Cut, RMFG;
  its Standard lead time) and a bought part's looked-up price (`vendor_lookup`'s project cache; whole packs at the
  price break). A quote for another quantity is scaled and, like one from before the part changed, shown as an
  estimate (≈, amber). Opening the tab reaches nothing; Get prices (the user's click) looks up each bought part that
  has a vendor part number (a part ordered by search term has none, so no price). Double-click selects the line's
  component; Copy CSV copies `bom.csv`'s columns. The view is `ProjectService.bom_view`, built while the tab shows.

The UI's tree has **Parts** and **Joints**. Parts lists placed instances (tag, source,
what holds it and the DOF it has left, and the source part's DFM badge) without a second row for each source.
Each row's mark (the kernel's `hold`; decided with Faraz on 2026-12-09, Scratchpad mockup "DOF on every held
component's row"): `⚓ grounded` (green), `⚓ fixed by position`; `⚠ floating` (red) only for a component nothing
holds; a component a joint with freedom places, its joint's type and DOF (`revolute · 1 DOF`, the type in the accent,
the DOF dull yellow); one rigid on a moving one `on arm · 1 DOF`; one its dimensions and constraints hold in part
`constrained · 3 DOF` (dull yellow); `✓ fully constrained` (green) when they hold the last of its freedom; one joined to
a floating one `⚠ on floating cart · 7 DOF` (what a Ctrl-drag moves: its joints' and the root's pose). A component
that rigid joints alone hold has no mark.
Each copy of a repeated part is independently selectable. Joints lists the type, component
A ↔ B and value. Selecting faces or edges on two components ends the selection bar with a **Mate**
chip that says the suggested joint type ("Mate: Rigid ▾"; two round faces: revolute; two planes: rigid; two
spheres: ball; two lines: linear; a library screw and a hole: fasten). Its click drops the Mate card down over the
model (a popup, so the viewport never resizes; Esc or a click elsewhere closes it): why that type, the joint type,
how a rigid joint is held, and Mate, a shortcut that asks the agent to add it (see "UI shortcuts"). The bottom area
has tabs: Process / DFM, **Assembly checks** (DOF and every check's findings; clicking one
highlights its faces or components, and a motion collision poses the joint where it hits)
and **Joints** (a slider per joint value that poses the viewport at once, and an Animate toggle that sweeps
the joint over its limits). A slider only poses the view: a joint shown away from its value in `assembly.py`
gets **Keep pose** (a shortcut: the agent sets the value in a task) and **Reset**. The **Joint axes**
toggle is off when the app opens. Turn it on to draw each joint's axis or frame as a glyph.

The last bottom tab, **Status** (`app/status_panel.py`), is a running log of what Gusset is doing and every error.
Its top line says what runs now and for how long ("Build demo_bracket › part bracket: DFM rules · 1.4 s"), or Idle.
Below it is one row per event: time, level (debug, info, ok, warn, error), source (app, kernel, occt, build123d,
gmsh, part, agent) and message. The rows cover:

- each kernel request, with its time;
- each part, component and assembly solve inside a build: its time, process and maker, DFM or check counts, or
  its error with the part file's traceback, and what the part printed;
- the worker's console output, which is OCCT's and gmsh's messages;
- Python warnings and log records in the worker (build123d's logger);
- a worker that starts, times out or crashes;
- each agent tool call (a refused call is a warning, a failure an error);
- every error the app reports.

Selecting a row shows its detail (a traceback, printed output, the worker's last lines) under the list. The level
menu shows Info (the default), Errors and warnings, or Verbose. Verbose adds each step's phases and asks the
kernel for build123d's debug records and every library's info records. Copy and Save… write out the rows shown,
with their details. An error that arrives while another tab is in front is counted on the Status tab until the
tab is opened, and the tab does not take focus. The log lives in memory only: the last 5,000 rows.

Logging never makes the UI thread wait. `gusset.activity` is a lock-guarded deque that any thread appends to. The
worker sends its events as JSON lines on the protocol stream beside the responses (`kernel/events.py`), and the
client's reader threads add them. Its stderr (native output) gets the same treatment. The tab takes the new rows
in one batch on a 200 ms timer into a table model, whose view paints only the rows on screen.

The viewport shows the same at a glance (`app/busy_gear.py`). While the kernel runs a request, an orange gear
turns in the viewport's bottom-right corner, captioned with the request's innermost step in words ("Building
bracket"); while any agent's turn runs, a smaller blue gear turns, captioned "Agent working" when the kernel is idle.
With both busy the two gears mesh and turn together. A gear shows after 0.3 s of work, so a quick rebuild never
flickers, and goes 0.25 s after its side is idle. The gears are drawn by OCCT in its immediate top layer, fixed to
the view's corner, so each frame redraws only that layer over the last frame of the model; they are never pickable,
and Gusset's own renders and captures leave them out. Their colours are the theme's `gear` pair.

- **Cosmetics** (`assembly/welds.py` in the kernel, `app/cosmetics.py` in the viewer, `data/welds.toml`).
  The viewer draws things that are not parts. These are only drawn. They are never part of a part's
  B-rep, DFM, mass, interference, BOM or STEP export, and a cosmetic that cannot be built is left out
  rather than reported as an error. The first cosmetic is the weld bead. Each rigid joint held by
  `welded(edge(...))` that holds at the solved pose gets a fillet-weld mesh, built in the kernel after
  the solve. So does a weldment not yet joined to the grounded component: the solver poses a floating group through its
  joints from its root, so its parts sit where their welds join them (a slip-fit boss on its hole's axis, its
  clearance round it), wherever their own `at=` puts them. The bead bridges a gap up to its `reach` in
  `welds.toml`; one it cannot build is left out, and the result's cosmetic entry says why:
  - The bead follows the smooth run of the weld edge's component edges along the other component (both
    halves of a cope). When that edge is a bore's (a tube coped to the other's inside), the weld moves to
    the outer loop of the same cut faces.
  - It sweeps a convex section from a toe on each part, with crescent ripples and a heat-affected zone
    (temper colours) that lies on each part and fades into the part's finish. Across a gap between the parts
    (a slip fit's clearance) the bead bridges it, from a toe up one part to a toe out on the other.
  - The process and its tint come from the join or from the materials: TIG for aluminium, stainless and
    4130, otherwise MIG. The leg comes from the thinner part's tube wall or sheet thickness.
  - The mesh is in its component's coordinates. It is cached in the project's cache folder, keyed by the
    two parts' geometry, their relative pose and the settings, and the assembly result lists it in
    `cosmetics`.

  The viewer draws each weld as three vertex-coloured meshes: the bead with its own roughness, and each
  zone with its part's finish. They are not pickable, they move with their component, and they are hidden
  in a flat pattern and while **Cosmetics** in the view bar is off (Ctrl+Shift+W). Cosmetics are on by
  default, and the app remembers the setting. `python -m gusset.render --no-cosmetics` leaves them out.
  `render_view` shows the viewport as it is.

  Diffs keep solved weld meshes with their builds, separate from the BREPs and measurements. A task diff shows
  welds at their saved assembly placements for the instances involved in the change. A part diff shows the
  welds of one instance, placed relative to that part even in side-by-side mode and in standalone report
  pictures. Diffs draw only the bead so the heat-affected zones do not cover the red and green faces.
  Before and After use their own welds. Overlay shows the after beads in their normal finish and
  a translucent red bead for a weld that disappeared. Zoomed option pictures use the welds solved against
  that option's geometry. Saved comparisons from before weld snapshots were recorded have no historical
  welds to draw.

  The second cosmetic is the thread (`threads.py` in the kernel, `app/cosmetics.py` in the viewer, `[thread]` in
  `data/appearance.toml`). A thread is data, not geometry: a machined `tap()` drills the tap drill, a turned
  `thread()` records its spec on a plain diameter, and a catalog screw or nut is built plain (bd_warehouse's
  simple fasteners: the screw's threaded length at its minor diameter, the nut's bore at its major). The kernel
  finds each thread's cylinder in the B-rep and lists it in the part's or component's build result as
  `threads` (spec, start on the axis, axis, length, the surface's radius, pitch, internal or external, hand):
  - A tapped hole's thread runs from where its tap-drill bore starts, for the tap's depth.
  - A turned thread runs from `z0` to `z1` on its diameter.
  - A bd_warehouse screw's thread is its minor-diameter cylinder (the threaded length), a nut's its bore. A Gusset
    generator names its threads (PEM nuts, studs and standoffs; a stepper's tapped mounting holes). The library
    cache keeps them with the component.

  The viewer draws each as one mesh of helical ridges at the thread's pitch and hand, with ISO 68-1 depth,
  flat crests and roots, and ends that run out. The mesh is in the part's own finish, with darker roots. It
  stands on the surface's free side, out of a screw and into a hole, so the part never hides it. A screw in a
  tapped hole hides the parts of both meshes that overlap. Threads follow their body, are never pickable, and
  are hidden in a flat pattern, in a diff and while **Cosmetics** is off. Identical threads share one
  triangulation. A long thread gets fewer rows per turn (`max_vertices`). A STEP import's threads, modelled
  or not, are not found: only what Gusset's builders and generators record is drawn.

Agent tools: `list_assembly`, `joint_frames(component)`, `add_component`, `add_joint`,
`edit_joint`, `set_joint_value`, `remove`, `fasten`, `check_assembly` and `export_bom`;
`render_view` renders the assembly as posed and takes `joints={name: value}`. It renders offscreen: the
user's viewport never shows the agent's named view, joint values, ghost or diff, and its camera and scene come
back as they were. Each edit is
a history step (M4), and an edit that makes `assembly.py` fail to run is rolled back. `examples/demo_bracket` is an assembly (1 DOF, no interference over the full
turn), `examples/joints_zoo` uses all five joints (7 DOF) and `examples/assembly_problems`
fires every check.

## Press fits and tolerances

Decided with Faraz on 2026-12-10 (Scratchpad mockup "Interference fits": 1A, 2A, 3B). A press fit is marked on its
joint, never allowed as an exception, and Gusset advises how the made side holds it.

- **Marking.** A rigid joint held by `pressed(fit=...)` is a press fit. The kernel (`assembly/fitcheck.py`) finds its
  seat: a pair of coaxial cylinders, an outer one on one side and an inner one on the other, of nearly the same size
  (`data/fits.toml` `[seat]`). Their overlap, up to the ring between the two sizes over the seat's length (plus
  `volume_slack`), is the fit: an info line under `assembly.interference`, no error, so no `ask_interference` card
  and nothing that blocks a task. A bigger overlap of the same pair (a flange cut into the housing) or one with no
  seat is still an error. A mock that becomes a bought part and names a press-in category ("flanged sleeve
  bearing") may be pressed.
- **The bought side's tolerance** (`gusset.fits.bought_tolerance`): its vendor's data first, the component's `[spec]`
  (`od_tolerance` / `bore_tolerance`: an ISO class or `[lower, upper]` mm; a shaft's `tolerance`) or a mock's
  `mock(spec=...)`; then its catalog family or category in `fits.toml` `[bought]` (sintered bushings OD s7 by ISO
  2795, rolling bearings by ISO 492 Normal, the catalog's h6 shafts). The joint's `fit` gives the made side's class,
  else the category's `housing` / `shaft` class (H7, k6).
- **The made side's plan** (`gusset.fits.plan`): the operation that makes the seat (a tube's ID as drawn, a laser
  hole, a drilled, milled, bored or turned diameter, a print) and what its maker holds: the maker's own tolerance
  (`makers.toml` `[maker.<id>.tolerance]`, read from each maker's pages; a Homegrown shop's machines, each machine's
  `tolerance` or `fits.toml` `[homegrown]`), else the generic number in `fits.toml` `[process]`. Makers' tolerances
  are tiers: the standard one, then tighter `options` that may cost extra (JLCCNC ±0.05 and ±0.02 mm). The plan, in
  order: the maker's tighter option (the feature asks for it with `tol="H7"`), or a second operation, a ream from a
  pilot (the reaming allowance in `fits.toml`) or a single-point bore; a tube whose ID as drawn leaves a reamer no
  stock gets "bore", or a thicker stock wall that does.
- **Second operations** (`ProcessBuilder.add_second_op`): `tb.ream(d, "H7", end=, depth=)`, `tb.bore(...)`,
  `tb.hole(d, ..., ream="H7")`, `sm.hole(d, ..., ream="H7")`, `setup.ream(d, "H7", ...)`; toleranced features
  `tol="H7"` on `sm.hole`, `tb.hole`, `setup.drill`, `setup.bore`, `t.bore`. By default the part's maker does a second
  operation when it offers it (`tolerance.second_ops`), else Homegrown; `by=` names another. DFM: `second_op.maker`,
  `second_op.stock` (a ream's pilot leaves its allowance; a bore's start is no larger than the class allows) and
  `tolerance.maker` (a `tol=` the maker cannot hold, or holds only with a tighter option, which costs extra).
- **Where it shows.** `assembly.fit`: one finding per pressed joint, info when the seat is held, a warning with the
  plan when not (never an error: advice). The solve's `fits` list feeds the Process tab's **Tolerances** lines (the
  seat's class and range, the fit, the bought part's tolerance and where it came from, ✓ how it is held or ⚠ and
  the plans) and its **Second operations**; the BOM line's process says "then bore 2 × Ø32 H7 (Homegrown)". The
  agent marks press fits with `pressed` and follows the plan in the part file (the gusset-task skill).

## Datums, dimensions and constraints

A design's important elements and numbers are part of the model, not notes beside it, and the viewport shows them
at all times (the view bar's **Dimensions** toggle, Ctrl+Shift+D, hides dimensions and constraints; **Reference**,
Ctrl+Shift+R, hides datums and all reference geometry; both remembered).

- **Datums** are named elements of a part or component: an axis (`Axis`), a plane (`Plane`) or a point
  (`Vector`/`Location`), in its own coordinates. A made part names them beside its frames,
  `DATUMS = {"pivot": Axis((0, 0, 450), (1, 0, 0)), "axle": Axis(...), "centre_plane": Plane(...)}`; a bought
  component in `[datums.<name>]` tables of its component.toml (written by `component_frames(datums=...)`, which
  takes `"face/<n>[@start|mid|end]"` or `"edge/<n>"`). A datum is also a joint frame: `datum("swingarm", "pivot")`
  in assembly.py, `"swingarm/datum/pivot"` in tools. A name may not be both a frame and a datum.
- **Dimensions** live in assembly.py, under `# dimensions and constraints`:
  `ASSEMBLY.dimension(name, a, b=None, kind=None, value=None, tol=None)`. Two refs give a distance (point, axis or
  plane to any of them; two parallel axes or planes their spacing), one round face or edge its diameter (or
  radius), `kind="angle"` the angle between two directions. With `value` it is a target held to `tol` (default
  from `data/annotations.toml`); without, a reference dimension, drawn in brackets.
- **Constraints**: `ASSEMBLY.constrain(name, "parallel"|"perpendicular"|"coaxial"|"coincident", a, b, tol=None)`
  (between reference geometry also `"midpoint"`, `"equal"`, and `"symmetric"` with `about=`, see "Reference
  geometry");
  between reference geometry also `"midpoint"` (a point at a reference line's middle) and `"equal"` (two reference
  lines of one length).
- The kernel measures both on every solve (`assembly/annotations.py`) at the solved pose and returns
  `annotations` = {datums, dimensions, constraints} with each value, status (reference, ok, off, error) and anchor
  points in the components' own coordinates, so the viewer carries them along with a joint slider. A missed target,
  a broken constraint or a ref that is gone is an error, `assembly.constraint`, that blocks a task; the info line
  says how many hold.
- The viewer (`app/annotations.py`) draws them with OCCT on the topmost layer, never pickable by OCCT: datums in the datum
  colour with their name on a tag; a distance as extension lines, a dimension line with filled zoom-persistent
  arrowheads and a tag that breaks the line with its value over its name (every dimension's tag names it); a
  diameter across its circle; an angle as an arc; a constraint as a badge just beside the two things it relates, with no leader (one nobody named, `parallel_2` or `constraint_4`, shows its symbol alone; selected, it lights the two), green while it holds and red when not. A second dimension or
  badge on the same things moves out so tags never stack. Colours come from the theme's `annotation` table. A diff
  hides them; `render_view` and `gusset.render` draw them (`--no-annotations` leaves them out). The model tree's
  REFERENCES section lists datums and references, DIMENSIONS the dimensions with their values and CONSTRAINTS the
  constraints with whether they hold (each section hidden while empty).
- **Selected like parts.** The viewer finds a datum, reference, dimension or constraint (its tag, or within a few
  pixels of one of its lines) and a joint glyph (`ViewerCore.mark_at`) on the screen before any part, since they are
  drawn over the parts: the one under the cursor is drawn in the hover colour (the part behind it does not light up),
  and a click selects it, drawn in the pick colour (a joint glyph thicker), with its model tree row; Ctrl adds it to
  the selection or takes it out. A click on its tree row does the same; a joint's row or glyph also shows its two
  components (Show me: the rest see-through, what it joins on the model; the joint stays selected) and its slider.
  Selected, it is in the agent's selection as a chip and in the
  `<gusset-selection>` block: `{"topology": "dimension", "name", "text", "value", "status", "refs", ...}`, a
  constraint's and a reference's by name, a datum's with its component and `ref` (`swingarm/datum/pivot`), a
  joint's with its type and sides. Bridge and Mock take only the components in the selection.
- Agent tools: `add_dimension`, `add_constraint` (the same name replaces; one that cannot be measured is refused
  and undone), `remove` (removing an instance removes what references it), `component_frames(datums=...)`;
  `list_assembly` and `check_assembly` list them. The whole-task diff lists each dimension or constraint added,
  removed or given a new target, matched to the agent's notes like any assembly change.
- The agent adds functional datums when it creates a part and, without being asked, when it imports or rebuilds a
  STEP, with reference dimensions between them (the gusset-task skill's "Datums, dimensions and constraints").
  What it adds on its own is the **fewest that define the model** (decided with Faraz on 2026-12-07): a datum only
  where a joint, dimension or constraint uses it, one dimension per independent number, and no constraint the
  geometry already holds. The kernel lists the ones that define nothing the rest does not as `annotations.redundant`
  (`assembly/annotations.py`, `redundant`; `list_assembly` and `check_assembly` give it as `redundant`, each with
  why): a datum nothing uses or that is the same axis, plane or point as another of its part; a dimension that
  measures what another does (the same refs, or a diameter and a radius of one round face); a constraint between
  two elements of one component (its own geometry holds it) or between the two frames of a holding joint that
  holds that relation (rigid: any; revolute, linear, cylindrical: parallel and coaxial; ball: coincident). It is
  information for the agent, never a finding: before proposing it removes the redundant ones it added in the task
  and never the user's own, so the model stays fully defined (every datum a joint uses, every driving dimension
  and constraint the user asked for).
  Names follow the part's mechanical intent (a swing arm's pivot and axle, a gearbox's input and output shafts),
  which the user confirms: unless the user already said what the part is, the agent uses generic names (axis_1,
  plane_1, distance_1) and asks what the part is for with three guesses of its own, each with the names it
  implies; the user's answer renames the datums and everything that uses them, and without one the generic names
  stay. Decided with Faraz on 2026-12-05.

### Dimensions by hand

The user adds dimensions and constraints in the viewport (`app/dimension_tool.py`). Decided with Faraz on
2026-12-05 (Scratchpad mockup "Manual dimensions and constraints"): adding, removing, renaming and Driving ↔
Variable act directly, and only a driving dimension's new value goes to the agent; "maintained by model changes"
means a driving dimension is a locked target. (Since 2026-12-08 the solver also moves a component that has freedom left
to hold one: "Constraints move components".)

- **The tool.** The main toolbar's **Dimension** (D) turns it on: a tool that adds to
  the model sits with the toolbar's actions, not in the view bar, which only changes what is shown. Turning it on
  shows the Dimensions display if it was off (a dimension added with it off would be saved but never drawn); a line
  in the viewport's bottom-left corner says what to pick and what to do next (no bar opens over the viewport, so it
  keeps its size); D ends the tool. Faces and edges are pickable and the cursor snaps, with a marker and the
  face or edge it is on outlined in the part's own colour a little brighter, to what it is near on the face or edge under it: a **vertex** (a square), an edge's
  **midpoint** (a triangle), a circle's or arc's **centre** (a circle with a cross), a cylinder's or circle's
  **axis** (a chain line along it), else the face or edge itself; an axis or point **datum** near the cursor wins
  over a plain face or edge, and a row of the model tree's DIMENSIONS section picks any datum (planes too). Markers
  keep their size on screen and sit on the topmost layer, never pickable.
- **Picks.** The first pick stays, brighter still and wider, its face or edge outlined. One round face or edge offers its **diameter**; two picks
  offer a **distance** (point, axis or plane to any; parallel axes and planes their spacing) or, for axes and
  planes that are not parallel, an **angle** (`assembly/measure.py`, the kernel's own math, so the bar's value is the
  one the kernel will measure). A third pick starts over.
- **Placing, as in SolidWorks or Fusion** (requested by Faraz on 2026-12-08; Scratchpad mockup "Dimensions in the
  viewport", answers A, B, A, then ISO 2768 for the tolerances). The picks' dimension is drawn at once as it will be
  saved, its value and name (`distance_1`, `angle_1`, `diameter_1`) on its tag, and follows the cursor: a distance's
  line on the plane through what it measures that faces the screen, a diameter's circle sliding along its axis, an
  angle's arc at the cursor's distance. A click, or a press, drag and release (the camera stays), places it; its value
  is then typed on its tag (the measured value selected, so the first digit replaces it; a digit typed while it still
  follows the cursor places it there). **Enter** adds it; Esc cancels. Driving by default, holding what it measures.
  A right-click gives **Name…** (the only way to name it), **Tolerance** (the default, ±0.01 from
  `data/annotations.toml`, and the four ISO 2768-1 general tolerance classes f, m, c and v at its size: a length by
  its value, an angle by its shorter leg; the number is written, never the class) and **Driving** / **Variable
  (display only)**. Where it was placed is saved, `ASSEMBLY.dimension(..., at=(x, y, z))` in its first ref's
  component's coordinates (world for the assembly's references), so it moves with that component; one without `at`
  (the agent's) keeps Gusset's own place. A value typed that is not the measured one is its new value: on the
  assembly's own reference geometry it is saved as typed (the solver moves the reference); on parts the dimension is
  added holding what it measures and the new value goes to the agent, as **Edit value…** does. Constraints are not
  offered here: two selected things show theirs in the bar under the pills.
- **Saved dimensions.** Outside the tools a dimension's tag is dragged to move it (`place_dimension`, one undoable
  step, nothing it measures changes) and double-clicked, or its menu's **Edit value…**, to type its value on its tag:
  Enter sets it as Edit value does, Esc leaves it.
- **Refs.** A vertex is `vertex("arm", 7, center=(...))` (`"arm/vertex/7"`), a point on an edge
  `point(edge("arm", 5, ...), "mid")` (`"arm/edge/5/mid"`: `start`, `mid`, `end` or `center`), both points;
  a face or edge as before. Each carries its signature, so a rebuild that renumbers the shape re-finds it; when
  the face or edge moved (the change the dimension asked for) or a cut shifted its centre, it is the one alike in
  type and size, or the nearest of several by a wide margin (`frames.NEAREST_RATIO`: a tube's straights share one
  bore), else it is lost and the dimension is an error.
- **Direct.** Enter calls `add_dimension` in the user's project, one undoable step, no agent.
  A right-click on a dimension's tag in the viewport, or on its row in the model tree, opens its menu: **Make
  driving (hold <measured>)**, **Make variable (display only)** (`set_dimension`), **Rename…**
  (`rename_annotation`), **Delete** (`remove`); on a constraint Rename and Delete. A click on a dimension or
  constraint (its tag or a line), or its tree row, selects it (drawn in the pick colour, in the agent's selection), and
  **Delete** (or Backspace) deletes it: the user's and the agent's alike, one undoable step. A datum is its part's code: right-click (its row, or
  on it in the viewport) offers **Rename…** and **Delete** when no joint, dimension or constraint uses it, each a UI
  shortcut (`rename_datum(part, name, new_name)`, `remove_datum(part, name)`: its `DATUMS` entry, or a component's
  `[datums]`, edited and the part rebuilt); one in use says what uses it and offers neither. A
  variable dimension is drawn in brackets and listed as "variable". Esc in the viewport clears the picks (it leaves
  a diff or the Show me's first).
- **Edit value…** of a driving dimension is a UI shortcut (`set_dimension(name, value)`): the new value is an
  `assembly.constraint` error until the model holds it, so the agent changes the parts or joints that set it in
  the same task, which the user reviews.
- **Maintained.** A driving dimension is a target: it re-attaches to its faces, edges, vertices and points as parts
  rebuild, every solve measures it, and a change that breaks it blocks its task (`assembly.constraint`). The
  gusset-task skill tells the agent to keep every driving dimension when it changes the model, and never to make one
  variable or change its value unless asked.
- **Measure.** The main toolbar's **Measure** (R, a ruler; M is Mark up's), beside Dimension, measures without
  saving anything (requested by Faraz on 2026-12-05). It picks exactly as the Dimension tool does (the same snaps,
  outlines, a third pick starting over, Esc clearing the picks) and shows the result in the **Measure bar**, at the
  Dimension bar's height: a distance with its ΔX, ΔY and ΔZ, an angle, or one round face's or edge's diameter and
  radius, with **Copy** (the number alone); a distance is also drawn as the dashed line with its value. It writes
  no file and adds no undo step, leaves the Dimensions display as it was, and needs no assembly: it measures
  whatever the viewport shows. Dimension, Measure and Mark up take turns: turning one on turns the others off.

### Reference geometry

The user adds the assembly's own **reference points, axes, planes and lines** with the main toolbar's **Point**,
**Axis**, **Plane** and **Line** (`app/reference_tool.py`). Decided with Faraz on 2026-12-06
(Scratchpad mockup "Reference points, axes and planes"): reference geometry is the assembly's, in world coordinates,
added directly (one undoable step, no agent, like a dimension), and always placed on a primary plane. Changed with
Faraz the same day (Scratchpad mockup "Floating references", all four answers A): a reference is never created at an
offset and locked in place. Its plane holds it, the rest **floats**, and driving dimensions place it: the kernel
solves them on every change.

- **Primary planes.** Top (XY, normal +Z), Front (XZ, normal −Y: the front view looks along +Y) and Right (YZ,
  normal +X) are drawn at the origin, small (an eighth of the model's size, at least 10 mm half size) and dimmed,
  behind the parts, each with its name (`assembly/references.py`). The app's viewport draws them; `render_view` and
  `gusset.render` do not. `reference("top")` (`"ref:top"` in tools) names one in a dimension or constraint.
- **The origin.** The point where the primary planes meet, drawn with them as a small dim cross named **Origin**, is a
  built-in reference too (requested by Faraz on 2026-12-07): fixed, picked by the Dimension tool like a reference
  point, `reference("origin")` (`"ref:origin"`). `top`, `front`, `right` and `origin` are the built-in names; no
  reference of the assembly's own may take one.
- **An empty project.** References and dimensions need no part (requested by Faraz on 2026-12-07): in a new project,
  before any part or `assembly.py`, the viewport shows the primary planes and the origin (the scene is then what the
  references span, at least 200 mm, so the planes are 25 mm half size), and Point, Axis, Plane, Line, Dimension and
  Measure all work. The first reference or dimension added writes `assembly.py` (an assembly with no components);
  only an `assembly.py` that does not run stops the tools.
- **Any face** (requested by Faraz on 2026-12-08; Scratchpad mockup "Sketch on any face", all four answers A). A
  reference's plane, its **sketch plane** (`references.basis`), is a primary plane or any other flat thing: a part's
  flat face (`ASSEMBLY.point("p", face("bracket", 7, type="plane", ...), near=(10, 5))`, the tools' `"bracket/face/7"`),
  a part's plane datum (`datum("arm", "centre_plane")`, `"arm/datum/centre_plane"`) or a reference plane defined above
  it (`reference("plane_1")`, `"ref:plane_1"`). It follows that plane: the kernel finds the face (by its signature,
  as a dimension's) at the solved pose on every solve, so the reference moves with the part; one on a reference plane
  moves with it (the solver places the plane first). A face a rebuild loses, or one no longer flat, is an
  `assembly.constraint` error and the reference keeps the plane the face had (its signature's centre and normal). A
  round face, an edge or an axis datum is not a plane and is refused. A sketch plane parallel to a primary plane takes
  its axes (a face parallel to Top: X and Y, `near` measured from the world origin's foot on it, so it reads as world X
  and Y); a slanted one has `u` along its longest straight edge (a datum's or reference plane's own x) and `v` across
  it, which `along` and `about` name. A reference plane on such a plane is drawn over the model (its square centred
  where the model's middle meets it), not over the world origin. Removing the part removes what is on its faces;
  removing or renaming a reference plane takes what is on it along.
- **Axis from geometry** (requested by Faraz on 2026-12-08; Scratchpad mockup "Axis from geometry", Q5 and Q6 both
  A). Axis also makes an axis straight from what is clicked, with the constraints that hold it, written in the same
  undoable step; no mode: what is clicked says what is meant (`reference_tool.geo_axis`). A round face adds one on its
  axis at once (coaxial). A straight edge or a circle edge is held: the bar's Add takes it alone (along the edge,
  coincident; on the circle's axis, coaxial), a second edge parallel to it makes one midway between them (parallel to
  the first, symmetric about the axis between the two), a second circle one through both centres (coincident with
  each). A point (a vertex, a circle's centre, a reference point, a datum, the origin) is held: a second point makes
  one through both, an edge or axis one through the point parallel to it, a flat face or plane one through the point
  square to it (coincident, then parallel or perpendicular). A small hole's rim snaps to its centre, so two holes
  give the axis through their centres either way. A flat face or plane with nothing held still locks it as the sketch
  plane. Such an axis lies on no plane: `ASSEMBLY.axis("axis_1", near=((x, y, z), (dx, dy, dz)))`, 4 free (moved
  across itself and turned, from where it starts), held at 0 DOF by its constraints; the model tree says "from
  geometry". Esc lets go of what is held.
- **What holds it.** A **point** lies on its plane (2 free: its position on it). An **axis** is square to the plane,
  or lies in it starting along one of its axes (2 free either way: a position, or an offset and an angle). A
  **plane** is parallel to it (1 free: its offset), or tilts about one of its axes (2 free: offset and angle). A
  **line** is a segment on the plane (4 free: each end's position); a dimension on the line alone is its **length**,
  and its `start`, `mid` and `end` are points a dimension can pick (`reference("line_1", "end")`,
  `"ref:line_1/end"`).
- **The tools.** Each starts with a plane: a primary plane, or a part's flat face, a reference plane or a plane datum,
  the nearest along the line of sight (`reference_tool.plane_pick`); a round face or an edge picks nothing. Hovering
  one lights it (a primary plane, a reference plane or a datum in its own colour a little stronger, a face in its
  part's colour a step brighter, filled and outlined), and the first click picks it (a step stronger again) and
  **locks** it, as a sketch plane (requested by Faraz on 2026-12-08;
  Scratchpad mockup "Sketch on a picked plane", all four answers A). The other primary planes hide (on a face all
  three), leaving only their traces on it, dotted and named; with Point and Line the view glides square to the plane
  (Top looks down −Z, Front along +Y, Right along −X; a face against its normal, its `v` up) and fits the model; with
  Axis it glides to the iso view (on a face, the same three-quarter view of it, along `n + u − v`) and fits the model, so an
  axis square to the plane shows as a line rather than a dot (Faraz, 2026-12-08). From then on every click lands on that plane, wherever the
  cursor is: **Point** and **Axis** add one at each click, at once (one undoable step each, unnamed, `add_reference`
  with `joins`), where the cursor snaps (below), previewed dashed under the cursor; the bar offers Axis's hold
  (Square to / In the plane along X or Y) for the next clicks. **Line** draws a chain (below). Point, Axis and Line
  share the locked plane: switching between them keeps it, and the view turns to the new tool's (Axis iso, Point
  and Line square-on). **Esc** steps back: it ends a Line chain, then leaves the
  plane (the planes come back and the view glides back to where it was), then ends the tool; the bar's **plane chip**
  (`Top (XY) ✕`) leaves it too, and the bar's ✕ ends the tool. **Plane** picks its plane and hides the others but
  keeps the 3D view (a parallel plane seen square-on would lie over its own): the **Reference bar** shows how it holds
  the plane (Parallel to / Tilts about X or Y), **N DOF free: dimensions place it**, and the name, and **Add** (or
  Enter) writes it, a round distance off. Nothing else is typed: no position, offset or tilt. One tool at a time with
  Dimension, Measure and Mark up.
- **Snaps on the locked plane** (Point, Axis and Line alike, `line_chain.find_snap`), nearest first: a vertex on the
  plane (the origin, a reference point, a reference line's start, middle or end, a part's vertex or point datum), an
  axis that pierces it (a part's axis datum, a reference axis or line), a part's straight edge or round face that
  crosses it, a **plane that cuts it** (a reference plane, or a hidden primary plane: its trace; the point slides along
  it), else a part's flat face that cuts it; else the cursor's spot in whole millimetres. A point is held coincident
  with what it snapped to. An axis is held only where one constraint says it: through a point (coincident), along an
  axis square to its plane (collinear), or, square to its plane, in a plane square to it; at a slanted axis's pierce
  point it starts there, unheld, and the bar says so.
- **Line draws a chain**, as a SolidWorks sketch does (requested by Faraz on 2026-12-08; Scratchpad mockup "Polyline
  Line tool", all three answers A; `app/line_chain.py`). The first click picks the plane (on a primary plane's square,
  or on a reference point or a reference line's end drawn anywhere) and locks it; the next places the first point;
  each click after it adds a point and the line to it, and the next line follows the cursor, dashed. Every point stays on that plane,
  whatever is under the cursor. A **double-click** ends the chain at its last point; so does Esc (a second Esc leaves
  the plane, a third ends the tool), the bar's ✕, or a click on the chain's own first point, which closes it. While placing a point the
  cursor snaps, nearest first, to a **vertex on the plane** (the origin, a reference point, a reference line's start,
  middle or end, a part's vertex or point datum lying on the plane), an **axis that crosses it** (a part's axis datum,
  a reference axis or line: where it pierces the plane), a part's **straight edge** that crosses it (where it
  pierces it), a **plane that cuts it** (a reference plane or a hidden primary plane, on its trace), or a part's
  **face** that crosses it (a round face's axis where it pierces the plane; a flat face on the line where it cuts the
  plane), as "Snaps on the locked plane" orders them. One lying in the plane gives its nearest point instead, and the point slides
  along it. What it snaps to lights up (the part's colour a little brighter), with a marker at the point; the bar says **≡ coincident
  with** it, and the click holds the point **coincident** with it. A curved edge is not offered (a circle edge is
  measured as its axis). When the chain ends it is written at once as one undoable step (`add_polyline`; no Add, no
  names to type): one reference line per segment (`line_1`, `line_2`...), each end coincident with the next line's
  start (`coincident_1`...), and a coincident constraint for each point that joined something. Each line floats on
  its plane as before, but for where it is joined.
- **The solver** (`assembly/refsolve.py`, run by `assembly/annotations.py` before anything is measured). Each
  reference's free values are unknowns that start where it was clicked (`near`); each driving dimension (a value) and
  each constraint that touches a reference is an equation, built from `measure.py`'s math so the solver holds
  exactly what the kernel measures (a relation that takes several degrees of freedom, such as a point on a point or
  two parallel directions, as a vector). Damped Gauss–Newton with least-norm steps: a reference moves the least it
  can, and what no dimension fixes stays where it started. Equations are added in the file's order; one that cannot
  hold with those before it **over-defines** the reference: it is left out and is an `assembly.constraint` error, and
  a tool call or Add that would write one is refused and undone. The Jacobian's null space gives each reference's
  remaining degrees of freedom. A variable dimension never drives. Components with freedom left move too ("Constraints
  move components" below); a dimension between parts that cannot move stays a target the model must keep. OCCT has no 3D constraint solver, and OCP cannot
  pass Python equations to OCCT's `math_NewtonFunctionSetRoot` (its classes cannot be subclassed from Python), so
  the solver is Gusset's own, in numpy (Q1 of "Floating references").
- **Maintained.** Every solve re-solves the references, so when a part changes a reference follows it and its
  dimensions keep holding.
- **Constraints move components** (decided with Faraz on 2026-12-08, Scratchpad mockup "Constraints move
  components", all three answers A; `assembly/layout.py`). A driving dimension or constraint on a component's face,
  edge, vertex, frame or datum moves the component within its degrees of freedom, solved with the references:
  - **Its freedom comes from its joints.** The grounded component and one held by its position (`fixed=True`) never
    move. A floating component (no joint to the grounded one) moves in all six: three translations and three
    rotations about its own centre (its bounding box's, where it starts). A component on the joint tree moves only
    through the free values of the joints between it and the grounded one (a revolute's angle, a linear's position,
    a cylindrical's two, a ball's three; rigid none), and what hangs on it moves with it.
  - **A floating group moves as one** (decided with Faraz on 2026-12-08). Components joined to each other but not
    to the grounded one hang on the group's root (the first of them in assembly.py) as on the grounded tree, and the
    root floats. One of them moves through the joints between it and the root first, then the root's pose: what a
    child's own joints cannot reach moves the whole group, and it is not a target. A child they hold fully places
    the root (`placed_by: "constraints"`), and the group is no longer floating.
  - **Parts follow the layout.** Each unknown has a tier: a component's translations and joint values, then a
    floating group root's translations, then a floating component's rotations, then a group root's, then the
    references. A step uses a costlier tier only for what the cheaper ones
    cannot do, so a part moves before it turns, and a reference moves only for what no part can take (a grounded
    part's face). A reference on a part therefore still follows a grounded part.
  - **A reference sketched on a moved part rides with it.** When the solver moves a part that a reference is
    sketched on (its face or plane datum), the references are solved again (`annotations.solve_references`' second
    pass): every part stays where it ended up, and each such reference's sketch plane is the one where its part
    started, carried by the part's move with its own axes, so `near` keeps its place on the face (a point on the
    block's top face slides and turns with the block, not left on the plane where it was). The references'
    dimensions and constraints are solved there. A reference never moves a part: what the first pass gave the parts
    stays, and an equation between such a reference and a part that cannot hold once the part is placed is a
    conflict (follow-up from #135, 2026-12-08).
  - **Any turn** (bug "Solver can't rotate a floating component", 2026-12-08). Where two directions are square the
    solver's residuals are flat, so it could not start a turn (a shaft at 90° to the axis it must be coaxial with) and
    called that over-defining the axis. Now, when an equation does not hold from where the parts are, or holds only by
    moving a reference, it tries again from other starts: a floating component turned a quarter turn either way or a
    half turn about each world axis, a joint's angle a quarter or half turn on; it keeps the result that moves the
    references least, then turns least, then moves least. One that still does not hold **over-defines** only where
    nothing left free changes it (the parts moved within what the other equations leave them, it stays as far off);
    otherwise it is not reached ("the solver found no pose of motor (6 degrees of freedom free) where it holds"): a
    target, as for a joint that cannot reach, which the user's own add refuses and the agent's keeps.
  - **Direct and live.** As a reference keeps `near`, assembly.py keeps where a component starts (`at=`, `rotate=`,
    a joint's `angle=` or `position=`): every solve starts there and moves it so its dimensions and constraints hold.
    The user's add (the selection bar, the Dimension bar) is one undoable step with no agent; the component glides to
    its new place and the status bar says how far it moved and turned (Undo puts it back). The kernel gives each
    instance `moved` (mm and degrees from where it starts), `free` (the DOF it has left) and `placed_by:
    "constraints"` for a floating one they hold fully (an info, not the floating warning); `annotations.moving` lists
    the components with freedom left, which the selection bar treats like references (every constraint offered,
    added directly). A joint's `held` and `held_by` say what its constraints take: a joint held fully has its
    slider locked ("held by …") and no motion sweep, and the DOF count drops by what they hold. A solved angle
    outside a joint's limits is an `assembly.limits` error.
  - **What cannot reach.** One that only components could move for, and whose joints cannot reach it (on the grounded
    tree: a floating group's root moves for it), is a target
    (`unreached`, an `assembly.constraint` error until the model holds it): the agent's add keeps it and changes the
    parts or joints, while the user's own add is refused and undone. One that over-defines a reference is refused as
    before. The whole-task diff shows a component a constraint moved as moved.
- **Ctrl-drag** (decided with Faraz on 2026-12-08, Scratchpad mockup "Component DOF and Ctrl-drag": Q1 the tree's
  labels as they are, Q2 A, Q3 B; `assembly/drag.py`, `app/part_drag.py`). A Ctrl-press on a component grabs the point
  under the cursor, and dragging pulls that point: the component follows the cursor at once (no mass, no coasting) as
  far as its freedom lets it, through the same unknowns a constraint moves (`layout.movers`: the free joints between it
  and the grounded component, then its floating root's pose), with every driving dimension and constraint that held
  still holding. The pull is the grabbed point's offset from the cursor's line of sight, square to it, so a free part
  slides in the view plane; a part moves before it turns (the solver's tiers), so a revolute swings, a part on an axis
  slides along it and turns about it, and what a child's joints cannot reach moves its floating root. A joint stops at
  its limits; references never move: they stay where the last solve put them (not at their `near`), so a dimension or
  constraint through reference geometry holds during the drag too. A component the dimensions and constraints hold
  fully is not dragged: the status bar says so and names them (`tire has no freedom to move: it is fully constrained
  (coaxial_3)`). A build that lands during a drag (the open's interference check, an earlier release's solve) leaves
  the dragged parts where the drag has them. The viewport draws where it started (a dashed, see-through ghost) and the pull (a
  dashed accent band from the grabbed point to the cursor); the status bar says `Dragging motor · 3 DOF · moved 42
  mm`. Release writes it into assembly.py (a floating root's `at=` and `rotate=`, a joint's `angle=` or `position=`) as
  one undoable step, without the agent, and the status bar says how far it moved (Undo puts it back); Esc puts it back
  and writes nothing. A Ctrl-click without a drag still toggles the selection. The kernel keeps each project's last
  solve (`runner._SOLVED`) and one drag at a time (`drag_start`, `drag_move`, `drag_end`); the window sends one call at
  a time, only the latest cursor while one runs. In the model tree a component's mark (`constrained · 4 DOF`)
  has the row's second line to itself when the name's column is too narrow to show it after the name, and its DOF the
  third line too when narrower still, so the DOF is never cut off.
- **assembly.py.** Under `# reference geometry: points, axes, planes and lines placed from the primary planes`, before
  the dimensions: `ASSEMBLY.point("point_1", "top", near=(40, 10))`, `ASSEMBLY.axis("axis_1", "top", near=(40, 10))`
  (`along="x"` lies in the plane), `ASSEMBLY.plane("plane_1", "front", near=12)` (`about="x"`, `near=(12, 0)`, tilts),
  `ASSEMBLY.line("line_1", "top", near=((0, 0), (60, 20)))`. `near` is only where it starts. A file written before
  references floated (`at=`, `offset=`, `tilt=`) reads as the same start (Q4); a point's, axis's or line's `offset`
  moves the plane that holds it. Names `point_1`, `axis_1`, `plane_1`, `line_1`; `top`, `front` and `right` are the
  primary planes'. A joint never uses one: joints connect components only.
- **Use.** Drawn like a datum, in world coordinates where the solver put it, in its own line style whether it floats or
  dimensions fix it (a line solid, never dotted; the tag and the tree say how free it is). A point, a line's ends and a part's point datum are dots (the same size on screen
  at any zoom), the Origin a ringed dot. Only a named reference has a tag (`· N DOF` while it floats, `· fixed`): one
  left unnamed (the Reference bar's name box starts empty; Add gives it an id of its kind, `point_3`, which
  `references.named` reads as unnamed) shows none, and its tree row says its kind (**Name…** in its menu names it).
  Lines joined end to end by coincident constraints (a chain the Line tool drew; the kernel lists each line's `chain`)
  are one line: one tree row (`REFERENCE · N SEGMENTS`), one tag if named, a click on any segment lights and selects
  the whole chain (`reference:<first line>`; its ends are still points of their own), Delete deletes it whole in one
  step (`remove` takes several names), and the coincident constraints that join it (`joins_chain`) are neither drawn
  nor listed while they hold (decided with Faraz on 2026-12-08, Scratchpad mockup "References: dots, one-line
  chains, no auto names"). Listed in the model tree's REFERENCES section (REFERENCE · KIND, how its plane holds it,
  `N DOF free` or `fixed by` its dimensions). The Dimension tool
  picks a reference axis, line, a line's ends and middle, or a point near the cursor, and a reference or primary
  plane where the cursor is on no part (or any of them from the tree); one line alone offers its length. A driving
  dimension's value typed in the Dimension bar places the reference at Add; **Edit value…** on a dimension that places
  a reference acts directly (the reference moves, no part changes, no agent). A right-click on its tag or row:
  **Rename…** (its dimensions and constraints follow) and **Delete** (with what measures to it); a click on its tag
  or row selects it (the pick colour) and the Delete key deletes it, as for a dimension. The agent has
  `add_reference(name, kind, on, near, along, about, joins)` (`joins` holds it coincident with each ref, in the same
  step) and `add_polyline(on, points, joins, names)` (the Line tool's
  chain: `joins` hold a vertex coincident with a ref, or with the chain's own vertex `{"vertex": j}`, `0` closing it;
  while drawing, the chain's own points snap: its first closes the chain, another joins it there and the chain goes
  on); `list_assembly` says how many degrees of freedom each has left;
  the whole-task diff lists references added, removed or moved.
- **Two references selected** (decided with Faraz on 2026-12-07, Scratchpad mockup "Constrain two references", all
  three answers A; `app/constrain.py`). The primary planes (their name or outline), the Origin (its ringed dot or name) and
  a line's start or end (`reference:line_1/end`) are selected like a reference (a chain of several lines is not one of
  a pair: its ends or the Dimension tool's picks relate it); none is renamed or deleted. With one
  reference, datum, plane or the Origin selected, a plain click on another adds it (Ctrl still adds or takes away; a
  third click starts a new pair; empty space or Esc clears). For reference geometry the selection bar offers, in
  place of Bridge, Mate and Mock, what a CAD sketch offers for the pair (`measure.pair_offer`): point ↔ point
  **Coincident**; point ↔ axis **On axis**; point ↔ line **On line**, **Midpoint**; point ↔ plane **On plane**;
  two axes **Parallel**, **Perpendicular**, **Concentric** (`coaxial`); lines **Parallel**, **Perpendicular**,
  **Collinear** (`coincident`), two lines **Equal length**; axis or line ↔ plane **Parallel**, **Perpendicular**,
  **In plane**; two planes **Parallel**, **Perpendicular**, **Coincident**; and **Distance…** (where there is one)
  and **Angle…** (two directions), whose typed value is a driving dimension. A tick marks one that holds now, and one
  already in assembly.py shows as added. Every one is offered when the solver can move a side (the assembly's own
  reference); between two fixed things (the Origin, the primary planes, parts' datums) only what holds now. A click
  adds it directly (`add_constraint`, one undoable step, no agent); the solver moves the reference so it holds, and
  one that over-defines it is refused and undone. The Dimension bar offers the same constraints for two reference
  picks.
- **Any two** (decided with Faraz on 2026-12-08, Scratchpad mockup "Constrain any two": Q1 A, Q2 A, Q3 A, Q4 B).
  A part's faces, edges and vertices of the assembly's instances pair as references do: with one face, edge, vertex
  or reference selected, a plain click on another face, edge, vertex or reference adds it (Ctrl still adds or takes
  away; a body's click still replaces; a third click starts a new pair). The view bar's **Vertices** pill (off by
  default, beside Bodies, Faces and Edges) makes vertices pickable. A plane face is a plane, a round face or edge
  its axis, a straight edge a line with its two ends (so On line, Midpoint, Collinear and Equal length apply, and the
  kernel measures it the same way), a vertex a point; a free-form face relates nothing and keeps the usual bar. The
  bar then shows only the pair's constraints and its Distance… or Angle… (no Bridge, Mock or Ask; the Mate chip
  still offers a joint for faces or edges of two components). Between two fixed things (parts' faces, edges, vertices and datums) every
  constraint of the pair is offered: one that holds now adds directly (a target the parts must keep), one that does
  not is dashed with ↗ and its click is a UI shortcut, `add_constraint` sent to the agent, which adds it and changes
  the parts or joints so it holds, in a task the user reviews (as Edit value… does); a Distance… or Angle… typed with
  a new value goes to the agent the same way (`add_dimension`). Between the Origin and the primary planes alone
  (nothing can change them) only what holds now.
- **Symmetric** (decided with Faraz on 2026-12-08, Scratchpad mockup "Symmetric constraint", both answers A;
  `measure.symmetry`). Two of one kind, two points (a line's start or end, the Origin, a point datum), two axes or
  lines, or two planes, are mirror images **about** a plane, or about an axis or line: a half turn about it, which is
  a sketch's centreline mirror when all three lie in one plane. Two lines mirror end to end (the nearer way round).
  `ASSEMBLY.constrain("symmetric_1", "symmetric", a, b, about=reference("right"))`; the agent's `add_constraint`
  takes `about`. The solver's equation is a vector per point (`b` less `a` mirrored), so it moves the references the
  least (the mirror too, when it floats: two part datums about a floating plane put the plane in the middle). A pair
  of one kind offers **⇋ Symmetric…** in the selection bar: the bar then asks for the mirror, and the next click on a
  plane, axis or line (a primary plane, a reference, a datum) adds it at once, the three staying selected (Esc, or a
  click on anything else, cancels; a plain third click otherwise still starts a new pair). Three selected with Ctrl
  (two of one kind and a plane, axis or line) offer **⇋ Symmetric** about the one that can mirror. The Dimension
  bar's **⇋ Symmetric…** chip makes the third pick the mirror (a pick that cannot mirror is dropped and it asks
  again). Among three fixed things it is added only when it holds now. Drawn as a ⇋ badge on the mirror between
  the two, with no leaders (selected, it lights the two and the mirror).
- **Reference** (the view bar, Ctrl+Shift+R, remembered) shows or hides all reference geometry: the parts' datums,
  the assembly's points, axes, planes and lines and the primary planes. Its **▾** menu shows or hides each kind on
  its own (each remembered): **Primary planes** (Top, Front, Right and the Origin), **Planes**, **Axes**, **Points
  and lines** (the user's own) and **Part datums**; the menu stays open for several clicks, and its items grey out
  while Reference is off, keeping their own state. A hidden kind is not picked either. **Dimensions** shows or
  hides dimensions and constraints. Turning on Point, Axis, Plane or Line turns Reference on, with the primary
  planes and the kind it adds. Every view bar pill has a line icon beside its name, in the accent colour while it
  is on; when the viewport is too narrow for every name, pills show only their icon (named in the tooltip), the
  least used first (Clear, Flat pattern, Joint axes, Cosmetics, Edges, Faces, Bodies), so the bar never holds the
  window wider than the screen (decided with Faraz on 2026-12-08).
- **Hiding one thing at a time** (`app/visibility.py`; requested by Faraz on 2026-12-08). Each model tree row has an
  eye: crossed out in the accent colour when the row is hidden (its label dimmed), greyed when a view-bar pill or a
  Reference ▾ kind hides its whole kind (the tooltip says which); a click hides or shows it and never selects the row.
  Right-click in the viewport: on a part, **Hide** and **Isolate** (every other part hides) and **Show all hidden
  (N)**. On the isolated part, **Unisolate** replaces **Isolate**. Click it or the isolation icon beside the tree
  row's eye to restore what Isolate hid. Other scene menus offer **Unisolate** with the part's name first.
  On a joint's glyph, **Hide**; on a datum, reference, dimension or constraint, **Hide** above its menu; on the
  Origin, a primary plane or a line's end, **Hide** alone (a line's end hides its line); on nothing, **Show all hidden
  (N)** when something is. A part's or joint's tree row has the same menu. **H** (in the viewport or the tree) hides
  the selection. A view-bar pill is the big switch for its kind: off, everything of the kind hides; on, what was
  hidden one at a time stays hidden. A section's eye *is* that pill (JOINTS: Joint axes, REFERENCES: Reference,
  DIMENSIONS and CONSTRAINTS: Dimensions); PARTS has no pill, so its eye hides every part the same way. What is drawn
  is the pill on, its kind on, not hidden by the user and not hidden by a tool: a tool (a locked sketch plane) only
  ever hides more, never shows what the user hid. A hidden thing is not drawn, hovered, picked or snapped to (the
  Dimension, Measure, Point, Axis, Plane and Line tools skip it; a hidden primary plane is never a tool's plane); a
  hidden part leaves the scene, with its datums, threads, weld beads and the dimensions and glyphs drawn on it, and
  Fit fits what shows. A diff (a part's or a whole task's) hides parts on its own, the same way: it opens with every
  part shown, the model's hidden ones too; right-click → Hide, Isolate and Unisolate, **H** and the tree's eyes hide
  and show its parts (a changed part's build too, and a change about only hidden parts loses its bubble); when it ends,
  the model's hidden parts are back and the diff's are gone (requested by Faraz on 2026-12-09). Hiding is a view
  setting: kept in the project's local `.gusset/view.json` (git-ignored, never a project file or an undo step,
  nothing sent to the agent; a diff's own hidden parts are not kept), read when the project opens; **Show all
  hidden** clears it.
- **Focusing a part.** Double-clicking a part or instance in the tree and isolating it both limit the viewport to
  the annotations that a single click highlights. These include the part's datums, references placed on it,
  dimensions and constraints touching it or those references, and their other endpoints. A relation across parts
  keeps its measurement even when Isolate removes the other body and its datums. The filter respects the eyes and
  view-bar switches and leaves their settings alone. It ends with the double-click fly-in's focus (next click or
  Esc) or with isolation.

`examples/swingarm` is a bent-tube swing arm with pivot, axle and centre-plane datums, a 420 ±0.5 mm
pivot-to-axle dimension and the axle held parallel and coaxial; `examples/assembly_problems` fires
`assembly.constraint`.

## Bridge

Select two or more bodies/faces, choose Bridge. The agent proposes 2–3 variants
on different processes (default process from the parts being joined), previews
each as a ghost with mass and stiffness. **Use** on a card is a shortcut: the agent applies that
variant in a task (the new made part, rigid joints, fasteners from the catalog, then DFM,
interference and DOF checks), and the user's Approve makes it one undoable history step.

## Bridge and history (M4)

Code: `src/gusset/bridge/` (context, templates, stiffness, the service's tools) and
`src/gusset/history.py`. `examples/bridge_demo` is a grounded 5052 sheet plate, a 6000 bearing
floating 58 mm above it and a printed lever that swings ±40° beside it.

- **Selection.** Two or more components, or faces/edges/frames of components. Anything else (a
  part that is not instanced, a flat-pattern view, one component) is refused, as with joints.
  The selection bar over the viewport ("2 selected · Bridge · Mock… · Ask…") enables Bridge for
  such a selection; it sends the selection chips and what the user typed as `Bridge: …`.
- **Context** (`bridge_context`, computed by Gusset, not by the agent): each component's role
  (the *support* is connected to ground; the *supported* one is floating, or selected second),
  its attachment (a selected face's frame; for a body its natural mounting: a bearing is seated
  on its outer ring with frame `outer`, the inner ring kept clear; other bodies give their
  largest planar face toward the other component), the gap along the support face's normal,
  the straight-line span and clear distance, the *bridge frame* (origin on the support face under
  the supported attachment, z out of the face), keep-out boxes of every other component swept
  over each joint's range of motion (the motion check's samples), the default process from the
  parts joined (`data/bridge.toml`: sheet metal → sheet metal into PEM nuts; tube → tube or
  clamp; machined → machined into tapped holes; bought only → machined), fasteners that fit
  (library screws; PEM CLS nuts whose minimum sheet the support meets; tapped holes), the default
  load and the templates that apply.
- **Templates** (`bridge/templates.py`) write ordinary part files in bridge coordinates through
  the normal builders: `sheet_z_bracket` (foot, web, top flange the bearing sits on over a hole
  that clears its inner ring), `machined_block` (column on a foot, bored seat, foot holes drilled
  from a −Z setup), `printed_tower` (round tower on a foot, seat pocket, printed upright without
  supports), `tube_strut` (round tube welded square between two made metal faces). Footprints
  turn away from keep-out volumes (the Z's web side, the foot's axis).
- **Variants** (`propose_bridge`): each is staged in `.gusset/staging/<id>/<letter>/`, an
  overlay of the project (`load_project(root, overlay)`: its `parts/`, `components/` and
  `assembly.py` stand in for the project's) and built and solved in the kernel against its own
  build cache, never in `parts/`. Gusset adds: the support's mounting features before the
  part's `result` (`sm.pem("CLS-M4-2", at=…)` in sheet metal, a `tap` setup in a machined part);
  `FRAMES` `mount` and `seat` computed from the solved poses so the two rigid joints keep the
  supported component exactly where it is (`flip=False`); a library screw component per hole
  size and length (`components/screw_m4x8/`, grip + engagement rounded up to a stock length) and
  `fasten` per hole; the supported instance loses its floating `at=`. Each variant reports
  process and material, mass (volume × density from `data/mechanics.toml`; printed parts scaled
  by infill), stiffness, DFM, interference with the keep-out (current pose and over motion),
  DOF before and after, floating, fasteners, changes to bridged parts and its ghost. A variant
  never changes a bought component (edits to one are refused).
- **Stiffness** (`bridge/stiffness.py`, kernel op `stiffness`): linear-elastic FE, gmsh P2
  tetrahedra and scikit-fem. Facets that touch the support are fixed; the load is spread over
  the facets that push against the supported component. Default load: the supported side's
  weight (it and everything floating with it) × 20, at least 5 N, along −Z (`data/bridge.toml`);
  the user or agent can state a load. The load is applied along each load case in `data/bridge.toml`
  (down −Z, sideways +X and +Y; a stated direction is the one case): the part is meshed and its
  stiffness factorized once, each case is one more solve, and the X and Y cases also give the weakest
  horizontal direction (the 2×2 compliance's largest eigenvalue). Reported per case as the mean
  deflection of the loaded facets, an estimate; the card shows the worst ("flexes 0.19 mm sideways")
  and lists every case in its tooltip. Checked against PL³/3EI cantilevers (bar, sheet strip, PETG
  beam) within 10 % (measured 0.3–2.5 %), and a tall column whose sideways bending (PL³/3EI) is the
  worst case while its axial shortening (PL/EA) is tiny.
- **Ghosts**: hovering a variant card draws its part translucent in its process colour, its
  screws grey and the bridged parts' new holes orange; clicking pins it; `render_view(ghost="A")`
  renders it.
- **Use** on a card sends the agent a shortcut for `apply_bridge(letter, bridge)`. The agent's call opens a
  task (or joins the open one); a task's sandbox takes a copy of the proposals made on the project
  (`adopt_bridge_proposals`), so a variant proposed before the task opened applies there. While the agent works
  the cards' Use is off.
- **Apply** (`apply_bridge`): checks that the touched files did not change since the proposal,
  writes the new part, the bridged parts' changes, new screw components and `assembly.py` in one
  history transaction, rebuilds, and rolls everything back if any file fails to run. Then it
  reports DFM of the new and changed parts, the assembly checks (interference now and over
  motion, DOF, floating) and the BOM; the process panel shows the new part and the Assembly
  checks tab its result. The BOM lists PEM hardware pressed into made parts as its own lines.
- **Thread engagement**: a fastened library screw whose overlap with another component is a ring
  inside its major diameter (a tapped hole) is reported as info, not interference.
- **Undo and the UI**: which variant of a proposal is applied is read from the history (the apply
  step records the proposal's id; a task step lists the variants its sandbox applied in `info.bridges`), so
  undoing it makes every card usable again and redo marks it applied. Rejecting the task does the same. After any rebuild the DFM panel shows the current build of its part or clears, and the
  selection forgets components that no longer exist.
- **History** (`history.py`): every change is one step of `.gusset/history/log.json` with each
  file's bytes before and after (`blobs/<sha256>`); a step can span several files (a bridge
  touches four). Undo restores every file byte-for-byte (removing files and folders the step
  created) and rebuilds; redo replays; a new step after undo drops the redo steps; undo refuses
  when a file changed since the step (unless forced). Part edits, assembly edits and material
  definitions are steps too. The toolbar has compact Undo and Redo buttons, and Edit ▸ Undo/Redo
  names the next step (Ctrl+Z / Ctrl+Shift+Z). The Tasks tab lists agent tasks (and each Revert to, as its own
  row), not direct edits or bridge steps; Revert to on a task goes back to just after it. The full step log
  remains available through the `history` tool.
- **Not in assembly**: with a solved assembly, parts and components that are not instanced are
  hidden from the assembly view and marked "Not in assembly" under Parts. Opening one
  there (or the part the agent just built) shows it beside the assembly.

## Catalog (M5)

Code: `src/gusset/catalog/`, data `data/catalog.toml` and `data/catalog_index.json`, UI
`app/components_panel.py`. `examples/catalog_demo` is a NEMA 17 on a sheet bracket on a 2020 rail, a
coupling on its shaft, an 8 mm shaft in two 608 bearings in a machined block, screws, and an imported
STEP end cap: everything bought comes from the catalog (1 DOF, no interference, DFM clean).

- **Built-in library.** A family per generator in `data/catalog.toml`: bd_warehouse (Apache-2.0)
  bearings (deep groove with 2RS/2Z/open, angular contact, cylindrical and tapered roller), ISO
  screws (socket head, button, countersunk, hex, pan, set, shoulder), nuts, washers, heat-set
  inserts, O-rings, retaining rings, shaft keys, spur gears, sprockets, OpenBuilds couplings, collars,
  eccentric bushings and V-slot, pipe, flanges and ISO threads; and Gusset's own generators
  (`catalog/generators.py`) for ISO 15 deep groove bearings (6xx, 60xx, 62xx, 63xx, 68xx, 69xx to a 50 mm
  bore; open, 2Z, 2RS; the table `[bearing_iso15]` replaces bd_warehouse's same designations in search,
  which stay resolvable for existing components), NEMA 17/23 steppers, round and D-profile shafts, rigid couplings,
  PEM-style hardware (from `data/pem.toml`) and T-slot 2020–4040. bd_warehouse's sizes and specs come
  from its own tables (`scripts/catalog_index.py` → `catalog_index.json`); Gusset's dimension tables
  are in `catalog.toml`. Each entry has a family, size, choices (a screw's length, a bearing's seals),
  a description, keywords, specs (bore, OD, width, thread, length, load ratings, torque) and an
  `order_as` McMaster search term written by us from the designation. A bearing designation names its
  type in search (`[ranking] designations`): "6205" is a deep groove bearing, "7201" an angular contact one.
- **Components.** A catalog component is `component.toml` with `vendor = "library"`, `cad_origin =
  "parametric"` and `[library]` (generator, size, params, family, options, order_as) plus a `[spec]`
  table. The kernel builds it (`catalog/build.py`, the family's call convention) and caches the BREP
  and its frames per project in `.gusset/cache/library/`.
- **Frames** come from the family's category (`assembly/library.py`): bearings `bore`, `outer`,
  `top`, `bottom`; screws `axis`, `head`, `tip`; nuts, washers, inserts, rings `axis`, `top`, `bottom`;
  couplings, collars, gears, sprockets `bore_a` (z into the part), `bore_b`, `center`; extrusions,
  pipe, shafts `axis`, `end_a`, `end_b`, `tip`, `side_px/nx/py/ny`; Gusset's generators name their own:
  a stepper's `face`, `shaft`, `shaft_tip`, `pilot`, `back`, `hole_1..4`; a T-slot's `slot_<side>_<n>`.
  `[frames]` in `component.toml` add to or override them.
- **Search** (`catalog/search.py`, offline): the query is read for a thread (`M4`), a length (`x 12`),
  `10 mm bore`, `26 mm OD`, `NEMA 17`, `5 mm shaft`, a designation (`6000-2RS`, `608`, `CLS-M4-1`,
  `2020`), seal words and category nouns; every entry is scored on them and on keywords, with the
  common series first. A result that misses what was asked is marked `unmatched`; a stated size the
  catalog has nothing near (more than 15 % and 2 mm away, e.g. a 75 mm bore when ISO 15 stops at 50) ranks
  the nearest size first and is marked `far`, and the panel then says "Not in the built-in catalog: search
  McMaster in Gusset" and puts the vendor sections first. Agent tool
  `catalog_search`; the Components panel.
- **Drop in** (`place`): the component (a catalog entry, a My library entry `lib:<name>` or a
  component the project has; an identical catalog component is reused), an instance and, with a
  target (a face, edge or frame of another component), the joint of the family's mounting rule: a
  bearing in a bore is rigid with its `outer` frame on the bore's axis; a screw in a hole is
  fastened; a motor on a flat face sits face to face with its pilot centred on the round hole in that
  face that fits it; a coupling, collar, gear or sprocket slides onto a shaft from its tip (a
  stepper's `shaft_tip`, or the face's +z end) by its bore depth; an extrusion or shaft stands on a
  face with its `end_a`. The rules are `suggest_drop` next to the Mate suggestion
  (`assembly/suggest.py`). All of it is one history step, rolled back if `assembly.py` fails to run.
  Without a target the component floats beside the assembly.
- **One STEP import.** The main toolbar's **Import STEP**, the Components file picker, file drops and Downloads
  offers use the same dialog. Its file picker always opens in the project's root folder, never the last folder
  used. Gusset has no Insert menu (removed 2026-12-08: every item in it was on the toolbar or in the Components
  panel). A local STEP starts with a choice, **Bought** or **Made**. Recognized restricted vendor
  CAD stays on the bought path. Downloads watching is opt-in, only offers new
  files and asks first.
- **Bought STEP** (`import_step`, kernel op `inspect_step`): Gusset asks for the vendor, part
  number and description (prefilled from the file name `<part number>_<description>.STEP`) and stores `components/<name>/model.step` and
  `component.toml` (`vendor = "mcmaster"`, `cad_origin` = `user_download` for a dropped file,
  `vendor_api` fetched from the vendor by Gusset (McMaster: mcmaster-cli; older projects may say
  `in_app_download`, from the in-app browser Gusset had until 2026-12-09), the part number, the
  product page URL as text and the retrieved date; an own part `vendor = "own"`, `user_step`). Import and
  drop in are one history step. A vendor whose CAD may not be redistributed gets
  `/components/<name>/model.step` in the project's `.gitignore` in the same step. Reading converts
  the file's unit to mm, makes several solids one component, heals it (`ShapeFix_Shape`) and caches
  the BREP with its triangulation under `.gusset/cache/step/`. Gusset proposes frames from the
  geometry (`catalog/stepfile.py`: the main axis's smallest bore and largest outer cylinder, the flat
  ends across it; for a prismatic part the mounting face, the opposite face and the holes through it)
  and a spec card (bore, OD, width, bounding box, holes and the thread whose tap drill or clearance
  they match), stored as `[frames]` and `[spec]`; `component_frames` refines them (a frame from a face,
  a frame by numbers, spec keys) and they survive rebuilds. The file stays in the project.
- **Made STEP** (`inspect_step_parts`, `import_step_parts` in `part_import.py`): Send to agent hands the
  selected local file to the agent. The dialog does not ask for manufacturing details. The agent verifies the
  relevant dimensions in mm, then chooses a process, material and maker. The batch requires one plan per solid
  and stages all parts in one transaction. It preserves source geometry and relative pose, placing the group
  beside the existing assembly without guessing joints. If a required dimension cannot be established or the
  STEP cannot be staged, the agent says why. After staging the source as a baseline, the agent can make any
  change it recommends, including rebuilding a part, without waiting for an option click.
- **Made STEP cards.** The import is a task with its own task agent. The agent stages every solid with
  `import_step_parts`, checks DFM and the assembly and calls `propose_task` even with blockers, with a note and a
  why per part, and points to its cards in a short reply. For each part that cannot be made as drawn it stages the
  change it recommends (geometry, material, maker or process) and shows one **part card**
  (`show_part_options(part, options, problem)`): the problem and every option the agent offers, each a whole part
  file that Gusset builds in an overlay of the task's sandbox and checks for DFM. Each option diffs against
  the geometry it edits: the existing build when it uses the same source, the original STEP for a new STEP
  edit (from the sandbox's import history), or the accepted reconstruction before the edit. A disabled or
  rejected rebuild still edits the STEP. Gusset renders the diff as one
  picture: the part after the change with the added material green and the removed red, drawn on top, zoomed so
  the change spans at least half the picture (`zoom_fill` in `[diff]` of `data/appearance.toml`; the camera fits
  the change's projected mesh, `ViewerCore.fit_change`). Changes far apart get a picture each, at most
  `zoom_pictures`, and equal changes far apart ("in 4 places") are shown by one (`partdiff.focus`); an option
  with the same shape shows the whole part. Decided with Faraz on 2026-12-04: side-by-side before and after
  thumbnails were too small to see a change. Part cards are width-capped, with tinted headers, heavier
  outlines and an offset edge so neighboring cards read as separate surfaces.
  A single close-up sits beside its option details when there is room, and close-ups wrap on narrow docks.
  The card marks the staged option. **View diff** opens that option's diff in the viewport like a
  task diff; **Use A** is a shortcut
  for `use_part_option(part, option)`. For sharp machined corners `repair_options(part)` gives Gusset's verified
  fillet (with an extra setup when one is needed) as an option's code. The agent tries code it is unsure of with
  the read-only `try_part(part, code)` (built in a scratch overlay: the build error, DFM and size; nothing staged)
  and never stages an edit only to test an idea or explore an API: every `edit_part` is a step the user reviews.
  Staging the recommendation never replaces the options card. A geometry repair is one possible choice.
  The card includes viable choices that do not change the shape, such as another maker, material, process
  or setup. When a shape change is offered, the card also shows **Keep as drawn** with its original code
  and says whether it leaves any blockers.
  Decided with Faraz on 2026-12-03, after a live swingarm import showed three probing edits and an undo. The parts that need no change share one
  **ready card** (`show_ready_parts(parts)`): each part's render, process, maker, stock row and the materials its
  maker offers for that process that fit it (the same gauge or tube section, a bar big enough;
  `import_review.material_choices`), from Gusset's data. A material chip is a shortcut for
  `set_material(part, material)`, which rewrites only the process's `material=` in the part file. Material
  choices consider the intended joints and, for a weld, the mating metals and weld procedure. DOM describes the
  tubing process, not the grade. Standalone MCP imports have no cards. Decided with Faraz on 2026-12-03 (this
  replaced the task card's review options and material choices).
- **Made STEP geometry** (`import_part_step` for a single solid, `PART.imported` and
  `processes/imported.py`): Gusset writes a `parts/<name>.step` per part (byte for byte for a single-solid
  source) and `parts/<name>.py` with the provenance header and `result = PART.imported("<name>.step").part()`.
  `PART.imported` returns the process's builder with the solid as its geometry, so the provenance, maker,
  DFM, exports, compare_makers, set_maker and quotes work as for a designed part. For a geometry change,
  `PART.imported(path, modify=fn)` passes the original solid in STEP coordinates to a build123d function
  that returns one edited solid. Gusset checks and exports that result. The agent can also replace the part
  code with a new model from its process builder. The saved STEP remains unchanged in either case.
  On a new import the staged part diff compares the edit against the source the kernel used (STEP or
  accepted rebuild), before the edit. The whole-task diff still treats the import as a new body.
- **Rebuild from first principles** (`PART.imported(path, rebuild=fn)`, `processes/rebuild.py`,
  `data/rebuild.toml`): a STEP from another CAD program often holds spline faces where Gusset would make
  planes, cylinders and tori, which makes measurements, DFM and Booleans less exact. So the import task's agent
  rebuilds every made part from first principles. A rebuild does not make every Boolean reliable: a cope whose
  bore edge lies exactly on the mating tube's OD can still defeat OCCT's Common, and the interference check then
  misses it (`tests/geometry/test_rebuild_cope.py`, a known OCCT miss). The agent works from `step_faces(part)`,
  which lists each face's exact surface, and `rebuild()` makes the same solid in the STEP's coordinates with analytic faces, edges from their intersections and a spline only where no standard
  surface fits (a tube cope cut square to the wall: a ruled face through exact points on both edges, extended
  past the wall). On every build the kernel compares the rebuild with the STEP: points from a surface mesh
  of every face of each solid (shared out by area, a minimum per face), measured exactly to the other solid's
  faces both ways, and the two exact volumes. Within `max_deviation` (0.02 mm) and `volume_rel` (0.1 %) the part
  uses the rebuild for the view, assembly checks, DFM, exports and quotes; otherwise, or when `rebuild()` fails,
  it uses the STEP and records why (the farthest point and its distance). Comparisons are cached by the
  two solids' content. `use="step"` keeps the STEP with the rebuild still in the file. The builder's
  `summary()["imported"]["geometry"]` holds the record and the provenance says `geometry = "rebuild"` or
  `"step"`. The process panel shows "Rebuilt · max 0.006 mm from the STEP · 1 spline face (the STEP has 2) ·
  Use STEP", or "STEP" with the reason and Rebuild again; the tree says "· rebuilt" or "· STEP"; the ready
  card shows the same line with a Use STEP / Use rebuild button. Use STEP and Use rebuild are shortcuts that
  send the agent `set_part_geometry(part, "step"|"rebuild")`, one undoable step; Rebuild again asks the
  agent to rebuild the part. A bought STEP component can carry the same rebuild:
  `components/<name>/rebuild.py` defines `rebuild()` returning the same solids as `model.step`
  (`component_rebuild`, one undoable step), checked the same way on every build, and component.toml's
  `[geometry] use = "step"` keeps the STEP. The Import STEP dialog has a **Rebuild from first principles**
  box (it remembers the user's last choice; it needs the agent). For Made it tells the import task's agent to
  rebuild each part (unticked: keep the STEP geometry). For Bought the app starts, after the import, a task
  whose agent rebuilds the component, without moving the user's view. A catalog component is Gusset's
  geometry already. DFM runs on the geometry,
  since the file has no operations:
  sheet metal sorts the faces into the two skins (the ray-cast thickness is the sheet's), the cut edges
  (strips no wider than t) and the rest (`sheet.uniform_thickness`); bends are coaxial cylinder pairs
  (r, r + t) and sharp concave edges between the skins (inside radius 0); holes are full cylinders through
  the sheet. Gauge, bendable, bend radius, angle and length, hole diameter, hole to bend and hole to edge
  run on those. A flat part's blank is its largest skin face, also its DXF; a bent part is not unfolded
  (`sheet.flat_pattern` notes that the maker unfolds the STEP; there is no DXF).
  Tube: straight round, square and rectangular stock and analytic round bends. Inspect groups split
  cylindrical and toroidal skins to measure the outside section, round bore and wall even with
  holes, slots, miters and copes. For bends it measures the radii and angles and adds the lengths
  of the analytic arcs and remaining straight axial spans to get the uncut blank length. Removed
  material does not shorten that measurement the way volume divided by section area would. If a
  cut obscures the round end section, Gusset checks the wall and bore at four repeatable, randomly
  distributed transverse sections along the tube. Cut
  hints guide maker choice. A tube plan can declare profile, outside size and wall in mm, but the
  geometry must still establish a stock section and the declared values must agree with it.
  DFM checks stock, measured
  tube length against the stick and detected bend radii against the tooling. It lists checks that
  cannot be made without the original operations as not checked. Imported tubes export STEP only,
  since there is no verified bend program. Machined: the stock is the
  bounding box (or `Machined(stock=...)` around it); internal radii, reach, walls and floors run as for a
  designed part on the given setups, and holes are checked against standard drills. Turned: the axis is
  that of the coaxial cylinders with the most area; the part is moved so it is Z from z = 0, its
  non-revolved faces (cross holes, flats) are removed with OCCT's defeaturing and the half-section is cut
  from that, so bar, length, slenderness and internal access and the drawing run as for a designed part.
  Printed: the file's solid; orientation and settings as usual. Rules that need the part's operations
  (bend relief, flange length, PEM; depth ratios, taps; grooves, threads) are "not checked" in `dfm` and
  the DFM panel. The tree shows "… · from <file>".
- **My library** (`catalog/library.py`): Linux `$XDG_DATA_HOME/gusset/library`, Windows
  `%APPDATA%\Gusset\library` (`GUSSET_LIBRARY` overrides). An entry is a component folder with
  `vendor` = the vendor or "own" and `cad_origin = "user_step"`. Adding a component whose vendor's policy
  says `may_add_to_library = false` (McMaster) is refused with the vendor's reason; a catalog component
  needs no entry. Drop in copies the entry into the
  project.
- **Components panel** (Ctrl+Shift+K; docked with the agent panel): the search
  box, one group per catalog in the catalogs' order (see "Catalogs" below): BD_WAREHOUSE · BUILT-IN ·
  PARAMETRIC · OFFLINE (rows with specs, a choice and Drop in, the top result's order term), MY LIBRARY ·
  OFFLINE, MCMASTER-CARR · PRESS ENTER (rows with part number, McMaster's price basis and specs, Drop in and
  Open ↗ in the user's own browser; a broad search shows McMaster's product families as chips and a chip shows
  that family's parts; spec filter chips narrow a family's rows; Get STEP by part number) and the user's catalogs; then a section per addon vendor that
  no vendor catalog covers (its API status with Settings…, Get STEP by part number, its own search results;
  notices to re-fetch a missing vendor model or release an API subscription), STEP FILES (the drop zone, Choose STEP file…, the Downloads opt-in), IN THIS PROJECT (imported
  STEP components: Drop in, Add to library) and MY LIBRARY. Drop in mates with the selected face. The
  tree shows each component's source ("catalog · 6000-2RS · order: McMaster …", "McMaster 91290A115 ·
  your download, this project only", "own part · STEP"); the BOM lists the generator, vendor and part
  number and the order reference.
- **Spec filter chips** (decided 2026-12-09, Scratchpad mockup "McMaster spec filter chips": layout A, filtered in
  memory, empty values hidden). McMaster lists a family's rows in its own order, not by the size typed, so a vendor
  family's rows come with a row of value chips per spec column (`catalog/spec_filters.py`): the columns with two or
  more values among the rows, in McMaster's column order, the first three shown and the rest under "More filters";
  values sorted by size (M2, M2.5, M3 … M10; 1/4", 5/16"), each with how many parts it leaves given the other
  picks, a value that would leave none hidden, a column's first eight values then "+N". A click picks a value (one
  per column, columns combined), a second click clears it, "Clear filters" clears all; the status line says "N of
  M parts". The picks narrow the rows McMaster already sent (it answers with the family's whole table; the panel
  keeps up to `filter_rows` of them in memory, for the search's cache time, never on disk), so a click asks McMaster
  nothing. A new search or another family starts without picks. The agent narrows with
  `catalog_search(filters=...)` instead and never gets the kept rows.
- **Agent**: `catalog_search` (with each vendor's search term, what it can do now, an API search's
  results, the user's local catalogs' hits and how to run each agentic catalog; `catalog=<id>` searches one
  catalog, running an agentic one), `catalogs`, `catalog_save`, `catalog_remove`, `place`, `import_step`, `import_part_step`, `component_frames`, `my_library`, `vendor_lookup`,
  `vendor_fetch_cad`. The prompt says bought parts come from the catalog (never model
  one), that a part the user designed elsewhere is `import_part_step` (ask how it is made), how drop in mates, and the vendor rules: never fetch a vendor's site outside `catalog_search(catalog=...)`; McMaster-Carr
  is searched with `catalog_search(catalog="mcmaster")` (`family=` for one product family), a part number's
  details with vendor_lookup and its STEP with vendor_fetch_cad. The CLI runs with no built-in tools
  (`--tools ""`), so it cannot fetch a page at all; an agentic catalog's search is a separate agent turn
  with only its own tools (below).
- **Catalogs** (`catalog/sources.py`, decided 2026-11-30). A catalog is data, never code: Gusset's in
  `data/catalogs/*.toml` (`builtin`: the parametric library; `library`: My library; `mcmaster`), the user's in
  `<config>/catalogs/<id>.toml`, so an update never overwrites them. The agent adds one or customizes one when
  the user asks (`catalog_save`): for a built-in id the user's file holds only the changes, laid over Gusset's
  definition (`enabled = false` hides it; `catalog_remove` restores it); any other id is a new catalog. Kinds:
  `local` (a `[[part]]` list searched offline as the user types; a part drops in from a built-in catalog entry
  (`component`, `size`, `choices`) or a STEP file next to it (`step`), or is only opened (`url`)) and `agentic`
  (a search prompt for an agent: runs on Enter). Every hit carries its exact product page (`url`) and how it drops
  in: a catalog or My library entry, a STEP import with the page kept as `[source] url`, or the vendor's API
  (`vendor_fetch_cad`, which keeps it too); a hit that cannot drop in shows Open ↗, which opens the page in
  Gusset's browser for a vendor it has (the STEP the user downloads there comes in with that page), else in the
  user's browser. The panel reloads the catalogs when the user's folder changes. A broken user file shows its
  error in `catalogs` and never hides a built-in catalog.
- **Agentic catalogs** (`catalog/agentic.py`). Enter runs every agentic catalog at once, each on a thread: one
  headless turn of the user's `claude` CLI (`-p`, stream-json, `--strict-mcp-config`, `--no-session-persistence`,
  `--permission-mode dontAsk`, no `ANTHROPIC_API_KEY`) whose only tools are the catalog's. The group shows what
  the agent reads, the seconds, Stop, then the parts or why there are none (the agent's last line and the tools'
  refusals). A new search stops the one before it; results stay in memory for `cache_minutes` (never on disk).
  Two ways to search (`search`), with defaults and caps in `data/catalog.toml [agentic]`:
  - `browser`: Gusset's background browser (`catalog/browser_server.py`, an MCP server with an offscreen Qt
    WebEngine page and an off-the-record profile): `open_page` (title, text and the site's links), `page_text`,
    `report_results`. It opens only the catalog's `hosts`, at most `max_pages` pages, never downloads, keeps
    the page on the site (main-frame navigation elsewhere is refused), says who it is (`GussetBot/<version>`
    added to the user agent) and keeps to the site's robots.txt for GussetBot (`catalog/robots.py`, RFC 9309:
    longest match, `*` and `$`; Python's `urllib.robotparser` reads `Disallow: /?` as `Disallow: /`). An empty page
    is reported at once: some sites send robots nothing.
  - `web`: the CLI's WebSearch limited to the catalog's site, plus `report_results`; no browser starts and the
    agent never loads the site's pages. For a site that serves robots nothing.
  Reported parts must be on the catalog's hosts (a part number alone becomes the vendor's product page).
- **Result images** (`catalog/images.py`, `catalog/thumbnail.py`, decided 2026-12-01). Every row in the
  Components panel starts with the part's image (56 px), filled in on background threads (`ThumbLoader`) so the
  panel stays live; until then, and for a part without one, an outlined placeholder:
  - the built-in catalog: rendered in the kernel worker (kernel op `catalog_thumbnail`) from the generated model
    by a small numpy rasterizer (no OpenGL: headless, never the viewer's context), in the finish the viewer gives
    the family (`appearance.toml`), with outline and feature edges on transparency; a long rail, shaft or screw
    is drawn as a stub. Cached as a PNG in the user's cache folder (`$XDG_CACHE_HOME/gusset/thumbnails`,
    `%LOCALAPPDATA%\Gusset\Cache`, `~/Library/Caches/Gusset`; `GUSSET_CACHE`) per generator, size, params and
    look (`data/catalog.toml [thumbnail]`). Gusset's own parts, so a global cache is fine;
  - a local catalog: a part's optional `image`, a PNG, JPEG, GIF or WebP file next to the catalog file or an https
    URL (fetched as below, from that URL's host, kept in memory);
  - an agentic catalog with `search = "browser"`: `open_page` lists the page's images (on the catalog's hosts)
    with the link each sits in; the agent reports a part's `image`; `report_results` fetches each once
    (`images.fetch`, the only image download: the catalog's hosts only, also across redirects; robots.txt for
    GussetBot; GussetBot's user agent; at most `image_max_kb`; a real PNG, JPEG, GIF or WebP by its bytes, not the
    server's word) and hands the bytes to Gusset, which keeps them in memory only, never on disk, whatever the
    vendor's `may_cache_globally`;
  - McMaster-Carr (a vendor catalog): none. McMaster's policy (`product_images = false`) refuses its hosts
    everywhere: a placeholder.

  The agent's replies about
  bridge variants give the recommendation and reasons (the cards are the comparison), and the agent
  panel renders a Markdown table as a no-wrap table when it fits, or a list when the panel is narrow.

## Vendors

Code: `src/gusset/vendors/` (`base.py` the interface, `registry.py`, `settings.py`, `mcmaster.py` (mcmaster-cli),
`mcmaster_session.py` (its session from Qt WebEngine), `tools.py` the service operations), data
`data/vendors.toml`, the vendor catalog's search `catalog/vendor_search.py`, UI `app/vendor_settings.py` and the
Components panel.

- **Interface.** A vendor is a `Vendor` subclass: `id`, `name`, `homepage`; `capabilities` (search,
  lookup, cad, price) and `needs_settings` (the ones that need its settings); a `policy`
  (`cad_redistributable`, `may_add_to_library`, `may_cache_globally`, `agent_may_fetch`, `product_images`, and a
  line on its terms); `settings_schema()` for Settings → Vendors (secret fields go to the OS keyring through
  `keyring`, never into a project, a log or the settings file); `product_url(pn)`
  and `part_number_from(url, filename)` for a part's page and a dropped file; `search(query, limit)`,
  `search_page(query, limit, family, filters, every_row)` (rows, total and product families; `every_row`: a vendor
  whose answer holds the family's whole table returns every row with its spec `columns`, for the panel's filters), `lookup(pn)`, `price(pn)`, `fetch_cad(pn, dest)` (a file in the project's
  staging, then the shared import path) and `forget(pn)` (release what the vendor keeps for a part).
  The built-ins plus every `gusset.vendors` entry point are registered; a broken addon is skipped
  and listed. Provenance: `vendor = <id>`, `cad_origin` (`user_download`, `vendor_api`;
  `in_app_download` in older projects), part number, product URL, retrieved date. `tests/fixtures/fake_vendor` is a second
  vendor installed only through its entry point; it searches, looks up and fetches CAD end to end
  with no change to Gusset's core.
- **Policy, applied by Gusset's core.** `may_add_to_library = false`: My library refuses the component
  with the vendor's reason. `cad_redistributable = false`: the model is git-ignored
  (`/components/<name>/model.step`; `component.toml` stays committed), and a project opened without it
  (a clone) offers a re-fetch by part number through the vendor's CAD download (McMaster: mcmaster-cli), else
  the product page in the user's own browser (the download goes back into the same component, frames and spec
  unchanged). Until then the component is a state, not an error: "model not downloaded" in amber in the
  tree, the DFM panel and IN THIS PROJECT; its instance is placed from its `[frames]` (joints and DOF
  count) and left out of the interference checks. `may_cache_globally = false`: nothing outside the project (API data in
  `.gusset/vendors/<id>/`, the STEP cache in `.gusset/cache/`). `agent_may_fetch = false`: the agent's
  vendor_lookup/vendor_fetch_cad are refused (the user's own Get STEP is not). `product_images = false`
  (McMaster): no image of the vendor's is ever fetched for the Components panel (`catalog/images.py` refuses its
  hosts, a catalog may not name one) and its rows show a placeholder.
- **No in-app browser** (removed 2026-12-09): a vendor's page opens in the user's own browser (Open ↗).

## McMaster-Carr rules

Researched 2026-11-29 (https://www.mcmaster.com/help/api/, updated 11/13/25, and the terms):

- The terms bar scrapers, robots and "automatic devices" (except a bot that identifies itself and
  is not building a competing database), and `robots.txt` disallows ClaudeBot and other AI agents.
- CAD models are for deciding whether to purchase: they may not be redistributed or made available
  to third parties.
- The official Product Information API (`api.mcmaster.com`) is for approved customers: a client
  certificate and password from McMaster; `POST /v1/login` (UserName, Password → AuthToken, 24 h);
  `PUT /v1/products {"URL": "https://mcmaster.com/<pn>"}` subscribes to a product, `DELETE
  /v1/products` unsubscribes; `GET /v1/products/<pn>` (specs, Links including "3-D STEP"),
  `GET /v1/products/<pn>/price`, `GET /v1/cad/<path>`, `POST /v1/logout`. There is no search
  endpoint: lookup is by part number only. Subscriptions and CAD downloads are rate-limited, with
  daily add caps per user. API data is for use within the customer's company only.

Re-checked 2026-11-30 (robots.txt and the terms): the robots.txt opens "McMaster-Carr content may not be used to
train or fine-tune artificial intelligence" and bars only training crawlers (ClaudeBot, GPTBot, Google-Extended …);
other robots may read search and product pages (`*` keeps them off orders, account, `/catalog/`, query URLs and
PDFs). The terms (Prohibited Uses (iii)) allow a robot "identified as a 'robot' or 'bot' in the user agent name"
that does not reproduce or commercially exploit the content, build a competing database or compare prices with
competitors, and limit use to deciding whether to buy from McMaster; (iv) bars AI training with the content. But
mcmaster.com answers a browser that says it is GussetBot with HTTP 200 and an empty page, and Gusset never hides
that it is a robot.

Until 2026-12-09 McMaster was reached three ways: an in-app browser the user drove, the Product Information API
for approved accounts, and an agentic catalog that found part numbers by a web search of mcmaster.com.

**Decided 2026-12-09 (the user): McMaster-Carr through mcmaster-cli** (github.com/frk2/mcmaster-cli, MIT, the
user's own; the `mcmaster` package). The in-app browser and the Product Information API are removed. mcmaster-cli
uses the JSON endpoints mcmaster.com's own pages call, with a browser session's cookies:

1. **Search** (`catalog_search(catalog="mcmaster")`, Enter in the Components panel): McMaster's own search, rows
   with the part number, McMaster's price basis and specs; a broad search lists McMaster's product families and
   a family (`family=`, a chip in the panel) shows its parts. Results stay in memory for `cache_minutes`.
2. **Lookup and price** (`vendor_lookup`): one part's full specs, price breaks and CAD formats.
3. **STEP** (`vendor_fetch_cad`, Drop in, Get STEP): the part's STEP straight into the project
   (`cad_origin = "vendor_api"`). A STEP the user downloaded with their own browser and dropped is
   `user_download`.

Rules that hold:

- **Only on request.** Gusset reaches McMaster only when the user presses Enter (or Search, a family chip, Drop
  in, Get STEP, a re-fetch, the BOM tab's Get prices) or the agent calls `catalog_search(catalog="mcmaster")`, `vendor_lookup` or
  `vendor_fetch_cad`; typing searches nothing. There is no request-rate limit of Gusset's own
  (`[mcmaster.client] min_interval_s = 0`, the user's decision); mcmaster-cli's error on a refusal is shown.
- **The session.** mcmaster-cli opens its session with a real browser; Gusset gives it one from Qt WebEngine
  instead of Playwright and Chrome (`vendors/mcmaster_session.py`): a child process (`runtime.module_command`)
  loads McMaster's home page once in an off-the-record profile with Qt's own user agent, unchanged, waits for
  the session cookies (`[mcmaster.session] cookies`), reads the page's version tag and writes mcmaster-cli's
  session file to the user's cache folder (owner-only), renewed after `max_age_h`. The page is never scripted.
- **No credentials.** mcmaster-cli needs no account, certificate or password, so Gusset asks for none.
- **CAD stays in its project**: git-ignored, never in My library or a cache outside the project (the download
  goes through the project's staging and is removed after the import). Product images are never fetched.
- **One place reaches McMaster**: `vendors/mcmaster.py` (mcmaster-cli) and its session page; McMaster's URLs are
  data (`data/vendors.toml`). The agentic catalogs' background browser keeps McMaster's hosts out of an image
  fetch. Tests use a stand-in for mcmaster-cli's client (`GUSSET_MCMASTER_STANDIN`, made-up parts and a synthetic
  STEP), `GUSSET_NO_NETWORK` refuses the real client, and a guard fails any lookup of mcmaster.com. Library parts
  may carry a McMaster search term or part number as plain text for ordering.

## Installers and releases (M6)

Details, sizes and the Windows hand checks: `docs/packaging.md`; licenses: `docs/licenses.md`.

- **Frozen app.** PyInstaller onedir (`packaging/gusset.spec`, `packaging/build.py`): PyInstaller has maintained
  hooks for PySide6 and Qt WebEngine (the `QtWebEngineProcess` helper, resources, locales) and builds both
  platforms from the same spec; Nuitka would compile 1 GB of extension-heavy dependencies for little gain and
  Briefcase does not handle the native OCCT/gmsh libraries. One executable runs the app and, with `-m MODULE`, the
  kernel worker, offscreen renders and the MCP server (`gusset.runtime.module_command`; Windows adds a console
  `gusset-cli.exe` beside the windowed `Gusset.exe`). The agent's MCP config names that command.
- **Version** in one place, `gusset.__version__` (pyproject reads it): About, the window title, the installers'
  names and version resources, release tags (`v<version>`). `CHANGELOG.md` per milestone.
- **Windows**: Inno Setup, per user, no admin; Start menu, "Open in Gusset" on folders, Open with for `.toml`;
  the uninstaller keeps projects, My library and settings and says so. Authenticode signing when CI secrets
  exist, else unsigned (SmartScreen warning documented).
- **Ubuntu**: a `.deb` for 24.04+ (`/opt/gusset`, launcher entry, icons, the `gusset.toml` MIME type, Depends
  computed from the bundle; no system library is bundled), an AppArmor profile so Qt WebEngine keeps
  Chromium's namespace sandbox, and an AppImage.
- **First run without Claude Code**: the agent panel shows how to install and sign in, with the links as text
  that open in the user's browser, and Check again; Help ▸ Set up Claude Code. Never an API key. The rest of the
  app works without it. File ▸ Open example copies a bundled example to Documents/Gusset/examples.
- **No maker's stock ships** (installed or checkout): every maker's stock is downloaded on the user's machine
  (see "Maker stock" under Manufacturers); `packaging/check_bundle.py` fails a build that contains a
  `stock_*.toml`.
- **Release CI** (`.github/workflows/release.yml`): builds affected installers on `main` and both on a release
  tag or manual dispatch. It installs each on a fresh runner, smoke-tests the
  installed app (`gusset/smoke.py`: catalog_demo builds in the worker, an offscreen render, Qt WebEngine on a
  local page, the MCP server's tools, every maker's first stock download from a local stand-in of
  the makers' sources, `tests/fixtures/stock_server.py`), uninstalls, and attaches the
  installers with checksums to a draft release only for a tag or a requested manual draft. Pull requests use
  focused checkout checks and build a wheel only when dependency inputs change. Only tagged releases and
  manual builds assert that Chromium's namespace sandbox is active in the installed `.deb`.
  `gusset-verify --package` runs the smoke test and the bundle check on the local build.

## Manufacturers (M7)

Researched and decided with Faraz on 2026-11-29 (the Scratchpad "Gusset manufacturers — design" has
the research table and the mockups). Code: `src/gusset/makers/` (`base.py` the interface,
`registry.py`, `homegrown.py`, `added.py` (makers the user had the agent add), `compare.py`, `stock/` the stock downloaders, `live.py` with `oshcut_api.py` and
`rmfg_api.py` the live checks, `tools.py` the service operations,
`__main__.py` the CLI), data `data/makers.toml`, `data/machines.toml`, `data/jlccnc.toml`, UI
`app/maker_dialog.py` (the Manufacturers tab, `MakersPanel`, and Settings -> Manufacturers).

- **The maker controls the part.** `made(by=...)` is required (D1): a part without it, with an
  unknown maker or with a maker that does not make its process is a provenance error, and the static
  header check refuses a header without `by=`. The maker's stock (sheet gauges, tubes, the materials
  it machines or prints), its tooling (inside bend radius and K-factor per gauge, minimum flange,
  hole-to-bend distance, tube bend tooling) and its limits (largest blank, bend angle and length,
  machine envelope and axes, print technologies and volumes, smallest part) are the part's DFM. A
  builder made from a bare process (tests) has no maker and keeps OSH Cut's stock, as before.
- **Makers.** Built in (`data/makers.toml`):

  | | makes | data | price |
  |---|---|---|---|
  | `oshcut` OSH Cut (US) | sheet, tube (round tube bending) | downloaded: its public MCP's `list_materials` (`makers/stock/oshcut.py`); each row's `id` is OSH Cut's material_sheet_id / material_tube_id | live API |
  | `rmfg` RMFG (Fort Worth, US) | sheet, straight tube | downloaded: its public manufacturing rules (`makers/stock/rmfg.py`): per gauge radius, K, flange, hole-to-bend (2 t + r from the tangent), max angle (120 deg, 95 deg from 2.54 mm), max bend length (tonnage); blank 1524 x 1206.5; each row's `id` is RMFG's catalog id | live API |
  | `sendcutsend` SendCutSend (US, ships US/CA) | sheet and plate (metals and non-metals), 6061 billet machining (7 x 7 x 12 in, curated) | downloaded sheet stock: its agent JSON (`makers/stock/sendcutsend.py`) | upload on its site |
  | `jlccnc` JLCCNC (China) | machined, turned, sheet | curated by Gusset, no download: `data/jlccnc.toml`, numeric limits restated from its public guidelines (11 thicknesses, flange and hole-to-bend per thickness, 800 mm parts); machining envelope 1100 x 600 x 500, 5 axes, walls 0.8 metal / 1.5 plastic, its material list (makers.toml) | upload on its site; account needed |
  | `jlc3dp` JLC3DP (China) | printed: SLA, MJF, SLS, FDM | curated: build volume, wall and hole minimums and materials per technology (makers.toml) | upload on its site; account needed |
  | `fabworks` Fabworks (Ventura, US, ships US/CA) | sheet and straight tube | downloaded: public catalog and specs JSON (`makers/stock/fabworks.py`) | upload on its site |
  | `traceframe` TraceFrame | composite wet layup (reference only, no Gusset builder) | curated cloth and resin list in `makers.toml`; no stock download | quote on its site |
  | `digitalmetal` Digital Metal (San Francisco and Austin, US) | cast (investment) | curated: alloys, envelope, walls, fillets, holes, tolerance (makers.toml `[maker.digitalmetal.cast]`) | upload on its site (its API needs an account's key) |
  | `homegrown` Homegrown | every process, by machine | the user's shop | none |

  See [maker sources](maker-sources.md) for source dates and coverage.
  A reference-only entry appears in the Manufacturers overview, Settings and `makers()`, but cannot
  be assigned to a part or provide DFM limits for another process.

  Each has its location, ships-to countries, lead time, services, terms and, for JLC, the published
  US import duty per process and material family (35-90 %), shown as a note on landed cost.
- **Stock per maker** (`processes/data.py`): every stock row carries its maker; a stock file's
  `link` attaches its rows to a Gusset material (so "5052-H32" has OSH Cut's, RMFG's, JLCCNC's and
  SendCutSend's 5052, each row with its maker), and linked vendor-named materials are not listed on
  their own. `sheet_limits(material, t, maker)` and `tube_stock(..., maker)` use only that maker's rows
  (and the project's rows that name no maker, or it). The project's `materials.toml` rows may name a
  `maker`.
  SendCutSend uses `SheetMetal` for uniform-thickness stock even when it is not metal. Its laser, waterjet,
  and CNC router cut flat profiles through the stock. Each SKU keeps its cutting method and bend availability,
  so a flat-only material can be cut and exported but a flange fails the bendability check.
- **Strict stock (D2).** At a vendor a gauge, tube or material it does not stock is an error
  (`sheet.gauge`, `tube.stock`, `maker.capability`), with the makers that do stock it; Homegrown and
  parts without a maker warn. A maker whose stock is not downloaded yet: a finding that says "catalog not
  downloaded", with Refresh in the Process / DFM panel.
- **Rules.** New: `maker.capability` (the maker has the process, print technology, axes and material;
  a Homegrown shop has a machine for it: a mill, lathe, printer, brake or cutter, tube bender),
  `maker.size` (fits the maker's envelope or a shop machine, not below its smallest part),
  `sheet.bend_angle`, `sheet.bend_length`, `sheet.blank_size`. Changed: `sheet.hole_to_bend` and
  `sheet.hole_to_edge` take the maker's distance per gauge, `tube.bend_tooling` knows RMFG bends no tube
  and a Homegrown bender's dies, the machined wall minimum and a print technology's wall minimum come
  from a vendor, and a printed part prints on the maker's printer for its technology. Each fires in
  `examples/dfm_violations` (`maker_block`, `sheet_rmfg_channel`, `sheet_jlccnc_panel`).
- **Homegrown (D3)** is the user's own shop: machines from templates in `data/machines.toml`
  (Bridgeport Series I, Tormach PCNC 1100 / 1500MX, JET 13 x 40 and 9 x 20 lathes, Voron 2.4 and Trident,
  Bambu X1, Prusa MK4, Form 3, a box brake, a plasma table, a manual tube bender) with any value
  overridden. Per user in `<config>/homegrown.toml` (Settings -> Manufacturers -> Homegrown;
  `GUSSET_HOMEGROWN` overrides), and a project's `gusset.toml` may carry its own
  `[[homegrown.machine]]` list, which replaces the user's for that project (the examples do, so they
  build the same everywhere). No price or lead time.
- **Maker stock (D6, runtime stock, 2026-11-29).** No maker's stock ships with Gusset, in a checkout or an
  installed build: Faraz asked that it always be recent. `gusset.makers.stock` has one downloader per maker
  (`StockSource`: `fetch(http) -> TOML text | None`), each reading
  only the public, documented source its maker publishes for tools and agents (makers.toml's `stock_url`):
  OSH Cut's public MCP `list_materials`, RMFG's `manufacturing-rules.txt`, SendCutSend's
  `sendcutsend-catalog.json` and `-specs.json` (a second apart, as its llms.txt asks), and Fabworks'
  `llms/catalog.json` and `llms/specs.json`. One HTTP client
  (`stock/http.py`): `User-Agent: Gusset/<version>`, no account, cookies or user data, conditional requests
  where the source supports them (SendCutSend's Last-Modified; RMFG sends no validators and OSH Cut's endpoint
  is a POST, so an unchanged source is recognised by its content), `GUSSET_NO_NETWORK` and the tests' origin
  (`GUSSET_STOCK_ORIGIN`). The converted file goes to `<config>/makers/stock_<maker>.toml` (`GUSSET_MAKER_DATA`
  overrides), written atomically after it parses and has stock; `stock_<maker>.meta.json` beside it keeps when it
  was last checked, the validators, the converter version and the last failure. An older converter version
  makes the copy due when age-based refresh is enabled and bypasses validators on the next refresh.
  A parser fails loudly on a changed layout and a failed
  or offline refresh keeps the last good copy; nothing retries in a loop.
  - **When:** on start, in the background, every maker not downloaded or older than the setting (7 days;
    Settings ▸ Manufacturers ▸ Stock, `python -m gusset.makers stock --max-age N`, 0 = only missing; a failed
    refresh is tried again at the next start when the copy is stale), Settings ▸ Refresh all maker stock, each
    maker's Refresh in Settings ▸ Manufacturers ▸ Stock (source URL, last updated with date and age, state: up to
    date, stale, not downloaded, failed with the reason, curated), the panel's Refresh on a "catalog not
    downloaded" finding, `python -m gusset.makers refresh [maker]`, and the agent's `maker_stock` tool, which
    reports every maker's stock and refreshes only when the user asked (`user_asked`) or stock is missing.
  - **After a refresh** that changed a maker's stock, the open project rebuilds when its parts use that maker (so
    the first download fixes a part built with generic limits: catalog_demo's bracket no longer moves 0.08 mm),
    and a part whose gauge or tube wall changed (OSH Cut's 0.080" from 2.032 to 2.0 mm) says so in the status bar
    and the Process / DFM panel ("stock changed: ...").
  - **Curated, not downloaded (decided with Faraz 2026-11-29):** JLCCNC's sheet stock (`data/jlccnc.toml`), the
    machining envelopes (JLCCNC, SendCutSend) and JLC3DP's print limits (makers.toml) are Gusset's own numeric
    facts restated from the makers' pages: JLCPCB's terms allow its pages for personal, noncommercial use only,
    no maker publishes these limits machine-readably, and JLCCNC's flange table is an image (docs/licenses.md).
    Settings shows them as "curated by Gusset, <date>, no download" with the source link.
  - Tests read the snapshots in `tests/fixtures/stock/` (a scratch copy as the maker data folder) and the
    downloader tests serve saved copies of each source from `tests/fixtures/stock_server.py` on 127.0.0.1;
    SendCutSend and Fabworks tests use synthetic fixtures, not the real catalogs.
    `scripts/stock_snapshot.py` refreshes the test snapshots by hand.
- **Project settings.** `gusset.toml [makers]`: `allowed` (the makers the project may use), `default`
  (a maker, or a table process -> maker, which tools use when none is named) and `ship_to` (an ISO
  country; shipping and duty notes). Validated on load.
- **Choosing (D7).** `compare_makers(process, material, thickness | profile/size/wall | technology)`
  before geometry reads each maker's stock and tooling; `compare_makers(part=...)` also builds the part
  at every maker in `.gusset/staging/makers/<maker>/` (an overlay; `parts/` never changes) and adds its
  real DFM. Rows have a verdict (ok, check, no), stock, tooling, DFM, price mode, lead time, shipping,
  duty and notes, best first. The agent settles the maker with the process, before geometry, in this
  order: can make it -> ships to the user -> landed cost -> lead time -> fewer makers per assembly; it
  never changes a part's maker without asking. `set_maker(part, maker)` rewrites `by=` as one history
  step and rebuilds (DFM before and after). Bridge templates write the project's default maker for the
  process, else the first maker that makes it in that material.
- **UI.** The tree shows "OSH Cut · 5052-H32 · 1.6 mm"; the process panel shows the maker as a plain chip and
  "Compare makers →", which opens the **Manufacturers tab** beside Process / DFM in the bottom panel (decided
  with Faraz 2026-11-30, replacing the "OSH Cut ▾" chip's pop-up dialog; the Scratchpad "Gusset Manufacturers
  tab — mockup"). For the selected made part it has a row per maker with verdict, DFM there, stock, tooling or
  machines, price mode and lead time, built at each maker when the tab is shown and kept per part until the part
  changes (↻ Compare again); the selected maker's notes, live result and Check live / Prepare cart / Get quote ↗
  go below the table. "Use <maker>" is a shortcut (the agent calls `set_maker` in a task), off for the current
  maker and for one at which the part has DFM errors, so a maker change never brings errors. With no made part
  selected the tab lists the makers the project can use and the parts each makes. Selecting another part keeps
  the tab. Settings -> Manufacturers lists the makers with their data, each maker's stock (Stock tab), removes a
  maker the user added and edits the Homegrown shop. The BOM has a maker column, groups made parts by maker and
  names the maker that presses PEM hardware.
- **Added makers (2026-11-30).** The user can have the agent add a manufacturer: "+ Add manufacturer…" in the
  Manufacturers tab asks only for a name or website (the agent works out the rest; it never asks what the maker
  makes), or they ask in chat. The agent finds the site (`WebSearch`, the one built-in tool it has besides
  Skill), reads the maker's public pages with `maker_page(url)` (`makers/added.py`: http(s), robots.txt
  honoured, a vendor's site refused, the stock client's User-Agent and `GUSSET_NO_NETWORK`) and calls
  `add_maker(id, maker)`: makers.toml's schema plus `sources` (required), the stock file's `limits` and its stock
  rows per Gusset material (`material."5052-H32".sheet = [...]`). An added maker is a strict vendor that quotes
  on its site (`upload`) or not at all (never live), and its id is not a built-in's or an addon's. In the app
  the call stages the maker in the task's sandbox (`.gusset/added_makers.toml`, not a project file); the task's
  card shows it with its sources, and only the user's Approve saves it, **for the user, not the project**
  (Faraz: a maker is reused across projects): `added.toml` in the maker data folder (`data.added_path()`),
  read by the registry (origin `added`) and by the stock data (each added maker with rows is a virtual
  `stock_<id>`), in the app and the kernel alike. Applying writes no history step (unless the task also changed
  files); Settings -> Manufacturers removes it. A part can use it (`set_maker`) only after the approval, in a new
  task. Without the app (the standalone MCP server) `add_maker` saves at once.
- **Agent tools**: `makers`, `compare_makers`, `set_maker`, `maker_stock(action, maker, user_asked)`,
  `maker_quote`, `maker_step`, `maker_upload`, `record_quote`, `materials(query, process, maker=)`, `maker_page(url)`
  and `add_maker(id, maker)`.
- **Live checks and quotes (D4, PR 2).** OSH Cut, RMFG and Arthan (`quote = "live"`, their `api_url` in
  makers.toml) check and price a built part themselves. `maker_quote(part, maker=None, quantity=1,
  refresh=False)` exports the part's STEP into `.gusset/makers/<maker>/upload/` and sends it:
  - **Opt-in.** Nothing leaves the machine until the user allows that maker for the project, asked the
    first time it is needed: the app's question ("Send geometry to OSH Cut?", Allow for this project /
    Not now), from the Manufacturers tab's Check live or when the agent's `maker_quote` needs it (the
    controller asks on the main thread and waits). The answer lives in the project's git-ignored
    `.gusset/makers/consent.json` (consent is the user's, not the repository's); the agent cannot set it
    (`set_live_consent` is not an agent tool). "Not now" is remembered, so the agent is told and nothing
    asks again until the user clicks Check live; the tab can turn it off.
  - **OSH Cut** (its public MCP endpoint, JSON-RPC over HTTP, no account): a sheet part is checked with
    `check_manufacturability` in its OSH Cut sheet (no save); OSH Cut prices only carts, so Gusset keeps
    one quote cart per project (a draft nobody checks out), puts only the part in it and reads
    `quote_cart`: a total per lead time with ship dates. A tube's findings come from the cart. DFM errors
    stop before pricing.
  - **RMFG** (its public REST API): a temporary project per Gusset project (no signup, seven days; its key
    only in the OS keyring, `gusset/maker/rmfg`; a 410 starts a new one), `POST /v1/analyze` (polled),
    `POST /v1/quotes` in the stock row's catalog id. Every finding is reported (blocking as errors);
    Gusset never accepts a risk or substitutes a material.
  - **Arthan** (3-axis CNC milling of 6061-T6 in the Bay Area; its REST API, `/api/v1`, decided 2026-12-11): on the
    user's own Arthan account, so it uses the sign-in the user made with Arthan's `arthan-quote` skill
    (`~/.config/arthan/token.json`); Gusset adds no sign-in, dialog or key of its own and only says how to sign in
    with the skill when there is none or Arthan rejects it. `POST /uploads/presign`, the STEP PUT to the signed URL
    (no token), `finalize`, `status` polled, `POST /quotes` in its material code (`material_codes`). Decline reasons
    are errors, review causes warnings, advisories info. A part a machinist must price (`IN_REVIEW`, within one
    business day) is never uploaded again: the part hash's upload id is kept in `.gusset/makers/arthan/state.json`.
    The quote's `payUrl` never reaches the agent; "Prepare cart" (the user's click) gives a checkout link per part.
    The built-in DFM has Arthan's hard limits (material, 3 axes, envelope, Ø3 cutter, wall) as errors and its
    instant-quote limits (`[maker.arthan.machined.review]`: pocket and drill depth ratios, drill sizes, setups,
    stock weight) as warnings that a machinist reviews the part first.
  - **REST or MCP (decided 2026-12-11).** RMFG and Arthan also publish MCP servers for agents; OSH Cut's takes a
    file only inline in a tool call, so it stays on REST. The user picks per maker (`connections` in makers.toml, the pick in the
    maker data folder's `connections.json`, every project): a Reached by choice in the Manufacturers tab's list of
    makers and in Settings -> Manufacturers (OSH Cut's is fixed at REST API and says why; an MCP server not set up in
    any agent CLI reads "MCP server · not set up"), and beside Check live for the selected maker. By MCP, Gusset finds the maker's server by URL in the user's agent
    CLI configs (Claude Code's `~/.claude.json`, Codex's `config.toml`, Antigravity's `mcp_config.json`; names and
    URLs only) and passes it to its task agents under the user's own name, so the CLI signs in as it does for the
    user (Claude Code: `--mcp-config` plus `--allowedTools`, `--disallowedTools` for the maker's `deny`; Codex: `-c
    mcp_servers.<name>.url`, `disabled_tools`; Antigravity: an http server in `session/new`, its permission asks
    allowed for that server). The agent calls `maker_step` (the STEP exported, its name, size, SHA-256 and the
    maker's material code), the maker's upload tool, `maker_upload` (Gusset PUTs the bytes to the https link the
    maker returned, never with a token), the maker's check and quote, then `record_quote`, which keeps the result as
    a REST check is kept (a task's copy also goes to the project when the part is the same). When the server is not
    set up in the agent's CLI, `maker_step` and Check live send the user to the maker's setup page.
  - **Cache.** `.gusset/makers/<maker>/<part>.json` keeps the last result with the part's hash (its
    source, built provenance and the maker's stock row) and quantity. The same part and quantity is not
    sent again; a changed part keeps its result marked `stale` (the tab's Price column, the
    compare_makers row's `live`, `live_results`).
  - **Prepare cart, the user's click only** (`prepare_cart` is not an agent tool): the Manufacturers tab's
    "Prepare <maker> cart…" lists the maker's parts with their assembly quantities, puts them in a cart
    and opens its page in the user's browser. OSH Cut: one cart per project; Gusset replaces the parts it
    put there and keeps what the user added on the site. RMFG: `POST /v1/carts`, with its $32 minimum
    shown. Gusset never checks out, pays (RMFG's `/pay`), places an order, connects an account or
    accepts terms.
  - **Get quote ↗ (D5)** for SendCutSend, JLCCNC, JLC3DP, Fabworks and Digital Metal: `quote_files` exports
    the files the maker takes (`upload_files` per process in makers.toml: SendCutSend STEP and flat DXF, JLCCNC
    STEP, JLC3DP STL and STEP, Digital Metal STEP) into `exports/<maker>/` and the app opens that folder and the maker's upload page.
    Gusset sends nothing to them.
  - `live.request()` is the only code that reaches a live maker; with `GUSSET_NO_NETWORK` (tests, CI) it
    refuses every host but the loopback. Tests run against `tests/fixtures/mock_makers.py` (shapes from
    OSH Cut's real answers for a synthetic plate and RMFG's OpenAPI schema).

## Mock parts

Decided with Faraz on 2026-11-30 (the Scratchpad "Gusset Mock parts — design" has the mockups). Code:
`provenance.py` (`mock()`, `MockPart`), `kernel/runner.py` (the build), `mocks.py` (`new_mock`, `mocks`,
`lock_mock`), `assembly/solve.py` (`assembly.mock_unattached`), `app/mock_dialog.py`. `examples/mock_demo` is a
gear pump not chosen yet, on the 2020 rail and driven by the NEMA 17 through the coupler.

- **What it is.** A part whose vendor or maker is not decided yet: the pump, sensor, motor or bracket the user
  wants in the mechanism before choosing it. A part file in `parts/` whose header is
  `PART = mock("what it is: role, rough size, interfaces", becomes=..., mass=None)`; `becomes` is `"bought"`, a
  process (`"sheet_metal"` …) or `"either"` (not sure, the default); `mass` (kg) is optional. The agent models it
  from scratch in plain build123d (no builder): real interfaces (mounting face and holes, a shaft, ports), a
  simple envelope for the rest.
- **Attach points.** A mock names at least one in `FRAMES`: the static check refuses a mock file without
  `FRAMES`, the kernel one whose `FRAMES` is empty (`error_kind = "mock"`). Each attach point is joined to the
  assembly by an ordinary joint: the first places the mock, each further one closes a loop that `assembly.loop`
  verifies. A mock instance that no joint uses is `assembly.mock_unattached` (error).
- **Provenance and makers (D1).** A mock is the one part without `made(by=...)`: it is not a made part yet.
  Its provenance (`kind = "mock"`, tag MOCK) says the source is undecided. No process DFM runs: its build
  reports one warning, `mock.undecided` (not a process rule). `set_maker`, `maker_quote`, `quote_files`,
  `prepare_cart`, `live_results` and `compare_makers(part=...)` refuse it with "lock it down first";
  `compare_makers(process=..., material=...)` still helps choose a maker before it is locked down. It exports
  only its STEP. Nothing about a mock is sent to a maker.
- **Assembly, bridge, BOM.** It is posed, checked for interference and motion and can be bridged to, never
  edited by a bridge; its stated mass (else volume × the bought density) sets the default load. The BOM lists
  mocks last, "to be decided: bought part / made (<process>)", with their size and mass, and says how many are
  not decided. `python -m gusset.validate` lists mocks as warnings; `--strict` fails on any (a release check).
- **Look.** Tag MOCK in slate; in the viewport a matte, see-through slate finish (`appearance.toml`'s `mock`),
  so a render never passes it off as the real part. The tree's assembly header counts the mocks.
- **Creating one.** The selection bar's **Mock…** (enabled when the selection is on components of the
  assembly) asks what goes there, what it becomes (Bought part, Made part + process, Not sure) and its mass,
  and sends the agent "Mock: …" with the selection as its attach points. The agent's `new_mock(name, code,
  attach=[{frame, to, type, offset, …}])` writes the part, its instance and a joint per attach point as one
  history step, builds and solves it, and rolls everything back if it does not build or the assembly fails.
- **Locking down.** The process panel shows a mock's description, attach points, "Undecided ▾", **Lock down…**
  and **Ask agent to revise**.
  - *Bought*: Lock down lists the project's bought components with their size against the mock's (largest side
    to largest side) and maps each attach point to a frame of the chosen one (same names preselected); "Find a
    part…" opens Components searched for the description (drop it in or import its STEP, then Lock down again).
    The dialog's choice is a shortcut: the agent calls `lock_mock(part, component, frame_map, comes_from)` in a
    task (`comes_from`: the way the bought part flies into the mock's place, the agent's to work out), which
    makes every instance of the mock an instance of the component, renames the frames in its joints, removes
    the mock's file and reports each instance's size change; approved, it is one history step (undo brings the
    mock back). Joints on a mock's faces or edges, not its named frames, are
    refused. A rigid joint the mock did not have to say how it is held must say it once the part is bought: that
    is an error the lock down adds, so the agent fixes it in the task (`edit_joint(join=...)`) or, when how it
    is held is the user's call, asks before the task can be approved ("No change with errors").
  - *Made*: the agent compares makers for the process, the user picks, and the agent rewrites the file as
    `made(by=..., process=...)` through the builder with the same `FRAMES`, so the joints hold; from then on it
    is an ordinary made part with its maker's DFM and quotes.

## Modified bought parts

Decided with Faraz on 2026-12-09 (Scratchpad "Modified bought parts": Q1 B, Q2 A, Q3 A, Q4 A). Code: `provenance.py`
(`modified()`, `ModifiedPart`), `processes/modified.py` (the builder), `kernel/runner.py` (the bought part's solid),
`modify.py` (`modify_bought`, the guard), `tasks.py` (`modify_card`, `answer_modify`, `grant_modify`),
`app/panels.py` (badges, panel), `app/modify_dialog.py`, `app/task_report.py` (the card), `assembly/bom.py`; the agent's
skill is `gusset:gusset-modified-bought`.

- **What it is.** A bought component (a T-slot rail, a shaft, a McMaster part) a maker then machines or turns to fit:
  cut to length, drilled, tapped, a flat milled, turned down. A part file in `parts/`:
  `PART = modified("rail_2020", by="homegrown", process=Machined(material="6061-T6"), changes=["Cut to 280 mm", ...],
  why="...")`, then `result = PART.builder(modify=fn).part()`. `fn` takes the bought part's solid in the component's
  own coordinates and returns it with the changes. Only **Machined** and **Turned** (Q4 A): a modification only
  removes material; material added, or no change at all, is a build error.
- **The bought part stays.** `components/<component>/` is unchanged: it is the stock. The kernel loads its solid (its
  catalog generator or its STEP and rebuild), its frames and datums carry over (moved with a turned part's lathe pose),
  so joints on frames hold when `modify_bought` swaps the instances; the part's own `FRAMES` override a frame a cut
  moved. Its cosmetic threads carry over too. The tree lists the bought component as "Bought as stock for <part>",
  not "Not in assembly", and the part looks like what it is bought as (its finish).
- **DFM on the changes only.** The process's rules run on the finished part, and a finding stays only when it names
  no face or edge (material, maker, size) or one of its faces is new, or one of its edges borders a new face (a face
  whose sample points do not lie on the bought solid's boundary). The bought part's own shape is the vendor's, not
  the maker's job. A turned part's stocked bar size is not checked: its stock is the bought part.
- **What changed.** Gusset measures the part against the bought solid (`partdiff`: regions removed, holes added) and
  matches the agent's `changes` to them one by one; a change it measures that no listed one explains is "not in the
  list" (amber).
- **Look (Q1 B, Q2 A).** The tree row shows **BOUGHT** and a pill **✎ MACHINED** (or **✎ TURNED**) in the process's
  colour, then "McMaster 47065T101 · machined by Homegrown · 2 changes"; its tooltip lists the changes. The process
  panel adds BOUGHT PART (what it is, Product page, Show the bought part) and CHANGES (numbered, the agent's words
  with Gusset's measurement), why no made part could, and how many faces DFM checked.
- **Only by the user's choice (Q3 A).** It costs a purchase plus a machining job, so the agent changes the made parts
  first (a bracket, an adapter, another catalog size). When none can do it, it asks with
  `ask_modify_bought(component, changes, why, tried)`: a card in the task's conversation with **Find another way**
  and **Allow: modify it**; the task waits, unproposed, until the user answers. The user can also start one: a bought
  component's process panel offers **Modify…** ("Only when no made part can do it"), a dialog for the changes and
  the process, sent to a task's agent and counted as the user's Allow (`grant_modify`). Until then `modify_bought`,
  `new_part` and `edit_part` refuse a file that modifies that component (editing a part that already modifies the
  same component is allowed). The MCP server alone (no app) has no card: the agent asks in chat.
- **BOM.** The modified part is a made line under its maker ("bought: <component>" as its stock, the changes in its
  description), followed by the bought part's own line, "buy first", ordered from its vendor and shipped to the
  maker.

## Agent tasks (M8)

Every agent request that changes the project is a **task**, reviewed like a pull request. The agent
stages its changes and Gusset reports them graphically in the chat. Nothing reaches the project's files
until the user approves.

### Task agents and the main agent

Every agent conversation belongs to a task. Decided with Faraz on 2026-12-03.

- **The main agent** (the dispatcher) is the Agent panel's first conversation. It is a Claude session with the
  read-only tools and `start_task(title, brief)`, `message_task(task, message)` and `list_tasks`
  (`DISPATCHER_TOOLS` in `agent/mcp_server.py`, its own system prompt `DISPATCHER_PROMPT`, no WebSearch). It
  answers questions itself and never changes files: the app refuses its mutating calls. A request that would
  change the project starts a task; a message that belongs to an open task (each message lists them in
  `<gusset-open-tasks>`) goes to that task's agent. Above its conversation the panel lists the open tasks and
  what each agent is doing; a click opens one.
- **A task agent** is a Claude session of its own (`AgentSession(agent="T-n")`, its MCP config passes
  `GUSSET_AGENT=T-n`, and the app routes each of its calls to its task's sandbox). Its first message is the
  user's message with their selection and the main agent's brief (`<gusset-brief>`); it starts as soon as
  `start_task` (or `message_task`) returns, while the main agent finishes its turn. It can stage anything at any time, also while its task is in review: geometry, material,
  maker, process or assembly, even with new errors. `preview_staged()` switches the viewport from the project,
  another task or a diff to this task's staged model without proposing or applying it. Its conversation
  (`tasks/T-n/chat.json`) and Claude session
  (`session_id` in the task's record) survive a restart; a closed (applied or rejected) task takes no more
  changes.
- **Starting fast.** Measured on 2026-12-06 (Linux, Opus 5.5): a new request took ~10 s before its task agent
  began designing, a follow-up in a task ~1.8 s. The difference is the main agent's routing (~4.3 s) and two CLI
  starts (~1.2 s each: the CLI and Gusset's MCP server; Gusset's MCP server alone takes 1.0–2.3 s on Windows). Decided
  with Faraz the same day:
  - Each agent's `claude -p` reads its messages as stream-json lines, so it can start before its first message. A
    turn ends at the CLI's `result` event.
  - **Keep agents ready** (Settings, on by default; `agent/ready`): the main agent's process starts when the project
    opens and stays between turns, and one spare task agent is started ahead of the next new task (about 300 MB each).
    A new task takes the spare (its MCP server is named `spare-n`; the app routes its calls to the task:
    `AppController.agent_alias`) and another spare starts. A task agent's process exits after its turn; its next turn
    resumes its Claude session. Old tasks are not kept warm. A model or effort change, a new chat or another project
    restarts the idle processes.
  - **Quick main agent** (Settings, on by default; `agent/quick_dispatch`): the main agent runs at low effort on the
    user's model (when the CLI reports that the model takes it); task agents keep the user's model and effort. A
    smaller model was not faster: its brief is as long.
- **Several tasks at once.** Each open task has its own sandbox and agent, and their turns may run together.
  The viewport previews one of them. Apply refuses a task when a file it touches changed in the project since it
  opened (another task applied first): the user rejects it and asks again.
- **Shortcuts go straight to a task agent**: the shown conversation's open task, else the previewed one, else a
  new task titled after the shortcut. So do Send to agent for a made STEP import, Bridge, Mock…, Lock down… and
  + Add manufacturer…; Mark up on a task's conversation goes to the task's agent.
- **The conversation.** A task's conversation opens with its brief task card, which scrolls with it (not pinned,
  so the conversation keeps the panel's height; only the review bar with Approve, Reject and Diff is pinned), then the agent's messages, part cards and ready card. The main
  agent's conversation opens with the list of open tasks. The message box is one line (it grows as you type, up
  to six) with the model button and Send beside it. The model button toggles the Agent, Model and Effort row.
  Esc or a click outside the row closes it. The click still acts on what was clicked. Opening a task's conversation (its row, the banner's
  Review) previews it; previewing a task shows its conversation. ‹ Main agent goes back and shows the project.
- **While the agent works.** The open conversation's header shows Working… with three animated dots and goes
  back to Claude Code status when the turn ends, including after Stop. Hidden conversations do not animate.
  With reduced motion on, Working… stays visible with still dots.

- **Changes as they land: the guided assembly** (asked for by Faraz on 2026-12-09; decided the same day, Scratchpad
  mockup "Guided assembly — mockup", answers A, A, A; `app/incoming.py`; it replaces the Incoming row of #163). While
  the viewport previews an open task, its agent's parts join by purpose (2026-12-12). The agent plans each step
  before adding parts. Every placing call requires a short `intent`. For all parts with that purpose mated to a
  shared host or each other, repeat the intent and `together` (all moving instance names) on every add and mate.
  Four screws securing a plate go together, a bearing supporting a shaft on the same plate goes separately, and
  a bolt with its washer and nut forms one group. The agent judges purpose. Gusset checks the list, intent and
  mates and keeps them in the task's `groups.json`. A proposal waits for outstanding mates.
  For a hardware replacement the task agent calls `collect_group` once with all the chosen mock sources.
  A pivot stack includes both ends, even when the bearings and clamp attach to different supports.
  Additional stock parts (such as a head spacer) can join the same group as `extras`, each with its
  own instance name, target, local frame and rigid join. A later joint adjustment retains the group.
  Gusset expands sources to moving instances, holds the downloaded models off screen and returns their
  seats, frames and existing joints. A failed download leaves the mocks seated. Retry with the corrected
  list to reuse the project’s successful imports. One `place_group` supplies any frame and joint edits
  and one world direction per instance. The replacement solves in one sandbox transaction. An ordinary
  `lock_mock` on repeated instances also needs a direction for each instance.
  For individual calls each mate still solves in the sandbox. The live view collects the parts off screen, then frames all paths and
  targets from the first member's side. Each member uses its own `comes_from` on the same clock.
  Equal travel keeps same-side parts in order. The caption wraps the whole purpose and counted list. The group lands
  and pulses together. One lower-left balloon shows the purpose and lists the parts by size, counting repeated
  instances of each source. With reduced motion they appear together in place. The same group becomes one Diff
  row and a task Show me naming a member frames the group, keeping its notes and measurements.
  A lone part the agent adds that nothing holds yet (no joint, fixed position, dimension or constraint), or a new part no instance
  uses, drops in beside the assembly (to the screen's right, 1.2 s, the camera taking both in) and hovers there, bobbing
  gently for 15 s, in a **bubble**: a strip that stays still in the viewport's lower left, as tall as the busy gears
  in its lower right and level with them (asked for by Faraz on 2026-12-11, so it hides little of the view), whatever
  the part and camera do (asked for on 2026-12-10: a bubble beside the part bounced around, and its leader overlapped
  the part; there is no leader), the camera panned the least it takes so the hovering part is never under it. Its
  first line has its step number, its plain-English name (the tool's `title`) with its
  sizes (asked for the same day: a catalog part's own label, "M12 × 30", "12 mm × 400", a bearing's bore × OD × width
  too; a vendor's M-thread and length; a STEP's box; a made part's stock, "1.6 mm sheet", "Ø25.4 × 3.175 tube") and
  who makes or sells it (a maker and material, "OSH Cut · 6063-T52"; a vendor and part number; a catalog part and who
  it is ordered from); its second "Waits for its joint" (or where it goes) and what it does (its `use`), each line cut
  short with "…" when it does not fit. When a joint, a constraint or an allowed
  position places a new part (also one placed as it is added, `place(target=...)`), its turn plays: the camera zooms in
  where it goes (1.4 s), the part hovers just off its place on the side it comes in from (0.8 s), slides slowly into place (2.4 s, slow in and out), lands with an accent outline and "✓ Joined to <part>"
  (0.8 s), then the bubble goes and the view zooms out to the whole assembly (1.4 s) before the next part's turn. The
  bubble says "→ onto <part>" (the joint's other side, by its title) while it joins. **The way in is the agent's to
  say** (asked for by Faraz on 2026-12-10: "a bolt should never be driven head first", then "ask the agent to
  understand the part and give you this direction instead of codifying it"): every tool that places or moves a part
  (`add_joint`, `edit_joint`, `fasten`, `place`, `fix_position`, `add_constraint`, `new_mock` and `lock_mock`, whose bought part
  flies into the mock's place: decided by Faraz on 2026-12-11) takes `comes_from`, a world direction
  from its place toward where it comes from ([x, y, z], or "+x", "-y", "above", "below"), which the `gusset:gusset-task`
  skill has the agent work out from the part as a fitter would (a screw from its head's side so its tip leads, a nut
  from the screw's tip, a part on a face from outside it). It is required in a task (decided by Faraz the same day):
  such a call without it is refused and the agent calls again with it, a UI shortcut's call too (the agent adds it);
  not a release, a `place` that floats the part beside the assembly, or a constraint between two references. It is
  kept with the task by the joint it makes (a lock-down's: the joints that place the mock's instances, now the bought
  part's; else the part) in `tasks/T-n/ways.json`. The controller saves the direction before it shows the tool's
  solved scenes, so the first frame uses it even when the save is slow. A turn with none (a part a joint of an earlier
  task places) comes along the joint's axis from the side away from the assembly, or, without a joint, from where it
  was. **Re-arranging plays too** (asked for the same day: "any time the agent calls joint or
  constrain, not just for new parts"): a part already in the assembly that a new or changed joint, a constraint or a
  position puts somewhere new (more than 0.1 mm or 0.1°) takes the same turn, flying from where it was ("→ moves onto
  <part>", "✓ Moved onto <part>"), and the parts that hang
  on it and keep their place on it move with it. A joint's value alone (a hinge turned), a part that moved because one
  it joins changed shape, and the ground do not take a turn. While it joins (asked for by Faraz on
  2026-12-10; the zoom every fly-in shares, see "Fly-in") the camera looks at the face it joins isometrically: the face's normal (the side the part comes from) 54.7°
  from the line of sight, as a cube's face in an iso view, turned to the camera's side with the world's up up (a level
  face keeps the camera's heading), and the view zooms out from there. It is centred on the joint (its origin, else
  its target) and zoomed in as close as leaves 80 % of the part, once it is in, in the view (asked for by Faraz on
  2026-12-11: "at least 50% visible", then 80 %; measured by the part's box on screen), so the part may come in from past the
  view's edge. The bodies in its way, where a line of sight
  from the part (at its place or just off it) or from the joint's origin to the eye passes through them, fade to a
  see-through grey during the zoom (80 %; every shown body when that cannot be worked out) and get their finish back as
  the view zooms out; with reduced motion they are see-through for the 3 s its bubble shows. A part added while another's turn
  plays waits its turn, not shown. `new_part`, `place`, `add_component`, `new_mock` and `import_part_step` refuse a task
  agent's call without `title` and `use`. They are kept with the task in `tasks/T-n/incoming.json`, never in the project's
  files. A rebuild pulses the other bodies it changed for 0.7 s, and a line in the viewport's top-left corner says what
  the agent did ("T-3 rigid joint mount: stepper/frame/pilot → plate/face/4"; the last three, each for 6 s). All of it
  is drawn only: assembly.py keeps where a part floats, a Ctrl-drag does not grab a part in play, and a diff, the
  project view and another task have no guide and no ticker. A press or a scroll in the viewport takes the camera: the
  turn playing moves no more. With reduced motion nothing moves: a part shows at its spot with its bubble, and a joined
  one in place with its bubble for 3 s. The bubble and the ticker are drawn by OCCT (TopOSD), so window captures and
  the agent's renders of the live view show them.

The Agent chat groups all tool calls in a turn under one collapsed row at the first call.
The row counts the calls and flags any failures. Click it to see each call's status, arguments
and result preview, or click again to collapse it. Messages and review cards stay visible.

### Agent CLIs

Decided 2026-12-11: the agent is the user's own CLI, signed in with their own plan, and the user picks which one in the
Agent panel's options row (the model button): **Agent** (Claude Code, Codex, Antigravity) before Model and Effort.
Claude Code stays the default and runs exactly as before. The pick is saved (`agent/cli`) and is the CLI of the main
agent and of every new task; the main agent's conversation starts again in the new CLI (a conversation cannot move
between CLIs); a task keeps the CLI it began in for its whole conversation (its stored session id says which:
`codex:<thread>`, `antigravity:<session>`, Claude's as before). Each CLI's model and effort are saved apart. The list
says when a CLI is not installed or not signed in; picking it shows its setup card (how to install and sign in, which is
the user's step). `agent/backends.py` starts each CLI and gives it a driver that turns its output into the same events,
so the panel, tasks, cards and Show me's are the same for every CLI.

- **Codex** (`agent/codex.py`): each turn is one `codex exec --json` process (`exec resume <thread>` after the first),
  its message on stdin. Only Gusset's MCP server: no shell (`--disable shell_tool`), a read-only sandbox, no approvals,
  none of the user's `config.toml`; web search for a task agent only. Gusset's prompt is the thread's developer
  instructions (in the first message on Windows, whose command line is too short for it). The control token reaches
  the MCP server by name (`env_vars`), never on the command line. Its text arrives a message at a time.
- **Antigravity** (`agent/antigravity.py`): `agy acp`, the Agent Client Protocol: Gusset is its client. `session/new`
  (or `session/load` to resume) carries Gusset's MCP server and appends Gusset's prompt to Antigravity's; one
  `session/prompt` per message; the process stays between turns like Claude Code's. Antigravity asks its client before
  every command, edit or MCP call: Gusset allows only `call_mcp_tool` on its own server (and a task agent's web
  search) and refuses the rest; it offers no file system or terminal. Its working folder is a scratch folder in
  `.gusset/agents/`, never the project.
- **Skills**: only Claude Code loads Gusset's plugin. The other CLIs read the same skills through Gusset's `skills`
  tool (`skills(name)`), as their prompt's last section says.
- An agentic catalog's search (`catalog/agentic.py`) still runs in Claude Code.

### Diff and Show me's

Everything an agent shows the user is shown in a viewport, so the user decides from the model. Decided with Faraz on
2026-12-07 (Toastty Scratchpad mockup "One scratchpad: staged changes + Show me"), replacing the 2026-12-04 design
whose scratchpad was a separate model with proposals built on scratch copies: there is one place an agent puts
things, and it is what it stages. The app calls it a task's **Diff** (2026-12-09), and on 2026-12-11 the agent's tool
and skill dropped the old name too (`show_me`, `gusset:gusset-show-me`): no skill, prompt or tool the agents get says
scratchpad, so an agent never names something the user cannot find. Only the code keeps the name
(`src/gusset/scratchpad.py`, `Scratchpads`, the records' `scratchpad.json`).

- **One per conversation** (`src/gusset/scratchpad.py`). A task agent's Diff **is its staged model**, shown
  as a diff against the project by the diff's rules (`TaskManager.scratch_spec`): green added, red removed, orange
  changed or moved, numbered in the change list beside the viewport. It updates as the agent stages with its
  ordinary tools, before it proposes (rev 0: Gusset compares the staged files as `propose_task` would and numbers
  every change, a new part as "New part <name>") and after (the proposed revision, with the agent's notes). The
  agent may stage anything that helps it show an idea (a mock, a part not joined yet); Approve still holds the
  task to Gusset's rules. The main agent never stages: its Show me's are on the project as applied, with no diff
  colours. There are no proposals: the agent stages the option it recommends and compares the
  others in its reply and with Show me's.
- **`show_me(title, views)`** is a read-only tool (it never opens a task) that gives the conversation's
  Show me's a title, replacing the last ones. The `gusset:gusset-show-me` skill says when and
  how. Each view is a **Show me**: `parts`, `refs` (faces, edges, bodies by index, or by `near: [x, y, z]` in the
  part's coordinates, pinned to an index when written) or a point and size; `text` (a sentence or two); up to six
  `notes` `{text, at}` and six `dimensions` `{between: [a, b]}` or `{of: ref}` with an optional label; a direction.
  **Gusset measures every dimension** (`showme_geometry.measure`: the shortest distance between two refs or points,
  a circle's or cylinder's diameter, a straight edge's length) when the Show me's are written and again on the
  geometry shown; the agent never writes a number, and the tool returns the measured values for its reply. A ref
  not in the model, or a dimension Gusset cannot measure, fails the call with the reason.
- **Diff.** The app calls a task's staged model its **Diff**, since that is what it is (the user's request,
  2026-12-09). It never opens by itself: each update
  leaves a "Diff updated" card with Show diff › and its Show me pills in the agent's conversation, and the task's
  pinned review bar has **Diff**, a toggle: while the diff shows it reads Hide diff and a click hides it (Esc too).
  The conversation's header has no button for it. Shown, the bar above the viewport has the blue Diff
  tag, its title, the diff's modes (Overlay, Before, After) and Hide diff (Esc); the list beside it groups the staged changes by purpose.
  A group’s Show me explanation appears with that purpose. Independent views keep their own links. Hide, or previewing another task, puts back what the viewport showed.
  A shown diff refreshes in place when its agent stages more, proposes or writes it again. The main agent's has no
  review bar: its card reads "Show me's updated" with Show ›. It has nothing to compare, so no bar above the viewport
  either (asked for by Faraz on 2026-12-11: "remove the big show me's bar from the top and move its Hide into the
  diff list"): the list beside the viewport, the diff's own, has its title over its Show me's and Hide ✕ in its head;
  Hide ✕ or Esc hides it.
- **Lifetime.** A task's Show me record is saved in `tasks/T-n/scratchpad.json` and survives a restart; Approve,
  Reject (or a discarded task) releases it and a shown one closes. The main agent's is in
  `.gusset/scratchpad/main.json` until it writes another or the user presses New chat.
- **Older links keep working** (asked for by Faraz on 2026-12-09: "after a change, older show me links stop working").
  A write replaces the Show me's, but the record keeps the ones it dropped (`earlier`), and Approve or Reject moves a
  task's into `tasks/T-n/showme.json`, so a link in an older reply still finds its Show me: on the model it shows,
  or a released task's on the project. Every face and edge a Show me names remembers a point on it and its kind of
  surface or curve (`was`), so when a rebuild renumbers the part's faces and edges the link finds the same one again
  (`refresh_view`). The point is on the face itself (`showme_geometry.anchor`): a face's middle in its parameters,
  or, when that is in a hole (an axle's end with a centre hole), the face's point nearest to it; a record written
  when it was the middle in the hole still finds its face (2026-12-11: such a Show me was refused as gone). A Show me
  whose parts, faces or edges are gone, or whose dimension cannot be measured, no longer applies: its pill is gray (the theme's `border` and `mute`), and a click says why in the status bar. The shown
  conversation's links are checked again after each change.
- An applied or rejected task's diff, and ⇄ Versions, are **Changes**: the same view without the Diff tag; the
  closed task's review bar's Changes toggles it the same way.
- Without the app (the standalone MCP server) there are no Diffs or Show me's (`show_me` refuses).

### Show me

One look and one behaviour for every "show me" in the app (2026-12-07): the agent's Show me's (in its replies, its
"Diff updated" or "Show me's updated" card and the list beside the viewport), the change list's rows, a task card's part, the DFM findings and the
assembly checks. The pill is `app/showme.py`: the Show me blue (`theme.show`, its own colour in both themes, apart
from the Ubuntu-orange accent and the orange of "changed"), a crosshair and a short label; in rich text it is the
same pill drawn as an image (`pill_html`). A click (`MainWindow.show_me`, `ViewerCore.show_me`):

- glides the camera to frame what it names (and its notes and dimensions); an agent's Show me flies in as a diff's
  change does (see "Fly-in"): what it marks (its faces, edges, notes and dimensions; at least 15 % of its parts' size)
  framed, iso to a face of its parts, only what is in its way see-through. The view's `direction` is no longer used
  (2026-12-11: "this should be identical to diffs");
- turns every other part see-through (`SHOW_ME_FADE`) in its own look: a whole part is never tinted, and a staged
  change keeps its green, red or orange;
- draws the faces and edges it names on top of everything (the Topmost layer) in the Show me blue, or a finding's
  severity colour;
- puts its notes as balloons with leaders and its dimensions (measured on the shown geometry, through the
  Dimensions' drawing) on the model, and its text in the status bar.

Esc, or the next Show me, puts every part's look back; the camera stays. A change in the list shows its own note
as its balloon. The markup and see-through are only for a Show me: the Diff and the Changes view otherwise
show the diff as it is.

### Fly-in

One zoom for every fly-in onto one thing (asked for by Faraz on 2026-12-10: "make this a common zoom method in gusset
so all zooms/fly in work the same way"; `app/flyin.py`): a part joining in the guided assembly, a double-click on a
model tree row (`MainWindow.focus_row`), a click on one change of a diff, its row or its Show me pill
(`MainWindow.focus_change`), and an agent's Show me (`MainWindow.focus_view`: what it marks, its parts choosing the
face). Each:

- frames the thing as close as a join does: its box with 35 % of its size around it (`ROOM`), and what else it frames
  (a joining part's target face and its place just off it), 8 % of the view to spare; the room never reaches past
  the whole model, so a part that is most of the model is framed as the model is, never smaller; a join instead
  centres its joint and zooms in as close as leaves 80 % of the part in view once it is in (2026-12-11; see the guided
  assembly);
- looks at a face of it isometrically (`iso_view`): the face's normal 54.7° from the line of sight, as a cube's face in
  an iso view, turned to the camera's side with the world's up up. The face (`face_for`): the face of the joint that
  places it (a joint's row: that joint), from the side its part comes in from, as it joined; else (a grounded part,
  one held by `at=`) its largest flat face, from the side the camera is on; else across its thinnest extent. A datum,
  dimension or constraint: the face of the parts it is on. A change: the face of the instances it is about, or of the
  parts its material is in. The status bar says which ("seen iso to its joint").
- turns the shown bodies in its way from there (a line of sight from it to the eye passes through them) see-through
  grey (`SEE_THROUGH`, 80 %; every shown body when that cannot be worked out) while the camera flies; what it is about
  is never in its own way. In a diff they are never less see-through than its slider draws them, and stay so when the
  slider moves.

A join gets their finish back once the part is in; a tree row's at the next click in the viewport or the tree, or
Esc; a change's when another change or every change is shown. The camera stays where it flew.

### UI shortcuts (no manual edits)

Gusset has no manual edits as traditional CAD has them. Every change to a part or the assembly is a task,
and the user's quick buttons are shortcuts to the agent, not edits of their own. Decided with Faraz on
2026-11-30.

| Button | Shortcut message | The agent's call |
|---|---|---|
| Mate (the Mate card, from the selection bar's Mate chip) | "Mate: rigid joint shaft · face 2 ↔ knob · face 28" + the two picks | `add_joint(type, a, b)`, or `fasten(screw, hole)` |
| Use on a bridge variant card | "Use bridge variant B: …" | `apply_bridge(variant, bridge)` |
| Keep pose (Joints tab) | "Keep pose: shaft_spin at angle 90°" | `set_joint_value(name, …)` |
| Lock down… → bought component | "Lock down the mock pump to gear_pump" | `lock_mock(part, component, frame_map)` + the agent's `comes_from` |
| Use <maker> (Manufacturers tab) | "Make bracket with RMFG" | `set_maker(part, maker)` |
| Use on a part card's option | "Use option A for frame: Round the sharp corners" | `use_part_option(part, option)` |
| A material chip on the ready card | "Make cut_plate from 6061-T6" | `set_material(part, material)` |
| Edit value… on a driving dimension (model tree) | "Set pivot_to_axle to 430 mm: change the model so it holds" | `set_dimension(name, value)`, then the model change that holds it |
| Rename… or Delete on a datum nothing uses (right-click) | "Rename datum centre_plane of swingarm to mid_plane" | `rename_datum(part, name, new_name)`, `remove_datum(part, name)` |
| Allow on a position card (agent panel) | "Allow: fix spare in place at (0, 0, 120)" | `fix_position(component, at, rotate)` |

- **The message** (`compose_shortcut` in `agent/prompt.py`): the first line says what the user chose and
  titles the task; a `<gusset-shortcut>` block gives the exact call, `{"shortcut", "tool", "args"}`; then the
  open task's note and the selection, as in any request. The system prompt and the `gusset:gusset-task` skill
  tell the agent to make exactly that call, run the check that fits (`check_assembly`, or `dfm` after a maker
  change), propose the task with one note and reply in one line, without exploring or adding changes beyond what
  the call needs. When the check shows an error the call caused (a DFM error under the new maker's limits, an
  interference), the agent can stage a fix in the same task with a note of its own, including a geometry fix
  on an imported part. It checks again and proposes the staged result, blocked if new errors remain.
- **Review.** A shortcut task is reviewed like any task: Approve or Reject, or the auto-apply switch.
  With the shown or previewed task open, the shortcut joins it and its agent proposes it again.
- **No agent.** Without a signed-in `claude` CLI, or while the target task's agent is in a turn, the shortcut buttons (and
  Bridge, Mock… and Send to agent for Made STEP imports) are off, with the reason shown. Nothing falls back
  to writing files directly.
- **Stays direct.** Drop in (catalog, this project, My library), bought STEP import (a file, a vendor download,
  Fetch, Re-fetch), Undo, Redo, Revert to and the settings (maker consent, Homegrown machines, Vendors, stock,
  auto-apply) act at once, as one history step where they change files. Moving a joint slider or animating
  it changes nothing. A Ctrl-drag of a component writes where it is left as one step (decided with Faraz on
  2026-12-08, "Ctrl-drag").
- Without the app (the standalone MCP server) there is no UI and no tasks: an external agent's tools apply
  directly, as before.

- **Opening** (`src/gusset/tasks.py`). The main agent's `start_task` (or a shortcut) opens task `T-<n>`; without
  task agents (a call with no agent named) the first tool call of a turn that would change the project opens it,
  titled after the user's request. Every agent tool except the read-only ones,
  exports and `maker_stock` counts as such a change (`is_mutating`). Opening writes the task's record in
  `tasks/T-<n>/` and copies the project's files, not `.gusset/`, `exports/` or `tasks/`, into its *sandbox* `.gusset/staging/tasks/T-<n>/` and records each file's
  sha256 as the task's base. The sandbox is an ordinary project with its own `ProjectService`. Its kernel
  build cache is seeded from the project's (`seed` op), so it builds only what the task changes: a changed part
  file rebuilds that part, a changed file in `components/<name>/` that component, and any other file (the
  materials, `gusset.toml`) everything; its content caches are the project's (`project.shared_cache_dir`). Its
  history starts from the project's log and shares its content-addressed blobs, so the agent's `undo`
  inside a task also reaches applied steps. It gets the user's maker consent. While a task is open,
  every agent tool works on the sandbox (`AppController.call_tool`). A task stays open across turns
  and restarts until it is applied or rejected. Gusset replaces `task.json` atomically. On Windows it briefly
  retries a denied read or replace in case another handle is still open.
- **Proposing** (`propose_task(title, summary, changes)`). This makes what is staged the task's next
  revision. The revision records:
  - the changed files (added, modified, deleted) and the parts, components and assembly they touch;
  - before and after for each part: tag, maker, material, volume, mass (`mechanics.toml`), size and DFM
    counts;
  - the assembly's DOF, errors and floating parts;
  - the agent's notes `{part, what, why, mark}`;
  - Gusset's checks of those notes: a changed part with no note, a note on a part that did not change,
    and a mark of the user's that no note answers.
  
  The app renders each changed part alone, before and after, from one camera in a hidden OCCT view
  (`app/task_report.py`). A new part has just one picture in its normal finish. Its note describes the whole
  part, so its existing holes and other features don't get unexplained-change markers.
  A turn that ends with unproposed or changed staging is proposed by Gusset, keeping the latest attempted
  proposal's title, summary and notes if available. The card says "the agent did not describe these changes"
  when there are no notes. A task agent's task with nothing staged stays open (its conversation goes on); without
  task agents a task with nothing staged is forgotten.
- **No change with errors** (`added_errors` in `tasks.py`). Neither the agent nor the user can push a change that
  adds errors to the project: a changed or added part or component that does not build, a DFM error its project
  build did not have (counted per rule), an assembly that stops building, or an assembly check error it did not
  have. Errors the project already had before the task do not count. A proposal with new errors produces a
  **Blocked** revision with the agent's title, summary and notes, and lists each new error on the affected
  part or the assembly. It has Reject but no Approve, auto-apply skips it, and `apply` refuses it.
  The agent may fix authorized changes or offer options and wait for the user's choice. A blocked card does
  not require a second, empty proposal at the end of the turn.
- **An interference the user allows** (decided with Faraz on 2026-12-09, Scratchpad mockup "Allowing an
  interference", option A). An overlap the design means (a crush rib, a part the user asked to overlap another)
  gets past the check only with the user's explicit yes, never on the agent's word. A press fit is not one of
  these since 2026-12-10: its joint is marked `pressed(...)` and its seat's overlap is the fit (see "Press fits and
  tolerances"), so `ask_interference` is never needed for it (the pair has no interference error):
  - The task agent calls `ask_interference(a, b, why)` for a pair the staged `check_assembly` says overlaps (now
    or over motion; refused for a pair with no interference error, or without a why) and ends its turn. A card in
    the task's conversation asks "Allow a and b to overlap?" with the overlap's volume (the pair's worst, now and
    over motion), what Gusset found and the agent's why, and **Fix the overlap** or **Allow this overlap**. While
    it is open, `propose_task` refuses and the end of the turn proposes nothing, as for a position card.
  - Only the user's click answers it (the task record's `cards.interferences`, `answer_interference`); there is no
    agent tool that does. Allow tells the agent to propose; Fix tells it to fix the geometry or the joints.
  - Allowed, the pair's `assembly.interference` and `assembly.motion_interference` errors up to the volume the
    card showed (1% more for a rebuild's noise, `allowed_slack` in `data/interference.toml`) do not count in
    `added_errors`, in that task only. The revision lists them (`allowed`) and its card says "⚠ Overlap of a and
    b allowed by you (V mm³)". A bigger overlap, another pair, or a later task's own interference still blocks;
    asking again for the pair takes the answer back, and `apply` refuses a revision whose allowed overlap the user
    no longer allows. Once applied the overlap is the project's, like any error it already had: the checks panel
    still shows it, and later tasks are not blocked by it.
  - The standalone MCP server has no tasks and nothing blocks there: its `ask_interference` says to ask in chat.
- **No part without an explanation** (`unexplained_parts` in `tasks.py`). Every part and component a task adds,
  removes or changes needs a note: its own, or another note that names it (an assembly note "Added 4 × shcs_m3x5
  (motor_screw_1, …)" explains the component shcs_m3x5; a note naming the component wins over one that only uses
  an instance's name). One added or removed (a part, a component, or a component or screw the assembly gains or
  loses) needs a note with a `why`. `propose_task` refuses a revision that leaves one unexplained and lists each; a
  revision Gusset proposes at the end of a turn is exempt and its card warns instead. The card shows the note that
  explains a component under it too. Decided with Faraz on 2026-12-02, after a NEMA 17 mount's screws were noted
  on the assembly but its card said the new screw component was "not described".
- **The task card** is brief and at the top of the task's conversation: per part a picture, its process,
  material and maker and the one-line why from its note; how the task's parts are joined (`joins_of`: each joint
  and how a rigid one is held, or "not joined yet"); one line when Approve is blocked (the first error) or a
  change has no note; no buttons; a part's Show me pill opens the task's Diff at that part's change. **Approve**,
  **Reject** and **Diff** (**Changes** once the task is closed) are on the review bar pinned under the
  conversation's header, beside the task's status, so they stay in reach however far the conversation scrolls (the
  user asked for this, 2026-12-05; Reject moved there and Preview was removed, 2026-12-09). Approve and Reject wait until the task agent's turn
  ends. There is no Change button (removed at the user's request, 2026-12-05): to ask for changes the user replies
  to the task's agent or uses the toolbar's Mark up, which goes to the shown task. The DFM fixes, their options and material choices are
  not on it: they are the agent's part cards and ready card in the conversation. The Tasks tab shows the card's
  contents with the request and earlier revisions, leaving the title and status to the task row.
- **Preview.** While a task's conversation is shown, the viewport shows that task's sandbox builds; ‹ Main agent
  shows the project again. A banner says "Previewing T-n … not applied" (and how many more tasks are open) and has
  Review; there is no Preview button (removed at the user's request, 2026-12-09). The UI's direct actions (Drop in,
  bought STEP import) act on the shown project, so one made while previewing joins the task.
- **Apply.** Only the user's click applies a task, or the auto-apply switch (off by default). Apply
  first checks that no file the task touches changed in the project since it opened. It then writes the
  staged files as one history step (`kind="task"`, titled `T-n: <title>`), rebuilds, and rolls back if
  something that built in the sandbox fails in the project. It copies the task's exports to `exports/`
  and removes the sandbox. A successful Approve closes the task conversation and returns to the main agent's
  conversation (the user asked for this, 2026-12-06; it returned to Tasks before). A failed
  Approve leaves it open. Undo and redo of that step mark the task Undone and Applied again
  (`sync_history`). **Reject** removes the sandbox, and the project is unchanged.
- **Markup** (`app/markup.py`). Mark up is a pen in the viewport itself: no dialog and no frozen copy of the view.
  The main toolbar's **Mark up** (M) turns it on; on a task's conversation (which previews the task) it marks up
  for that task, and a report picture or a task's diff turns it on for that task and shows its conversation. A left drag then draws freehand over the live view: a thin line of solid magenta
  ink with round ends and joins, like a pen on paper (the user asked for a pen instead of the first version's
  see-through yellow highlighter, 2026-12-05). OCCT draws the lines in its 2D overlay layer, as it draws the diff's
  callouts, since Qt cannot paint over the OCCT window. Each line is a region, numbered 1, 2, … in drawing order at
  its start, and nothing lights up under the cursor. A line is kind `pen`; one that closes on itself around an area
  (it ends near where it started, or crosses back over its start) is a `loop`, drawn around what it marks. Once
  there is a region the view holds still (drags, the wheel, Fit and the agent's camera moves wait), so the regions
  stay over what they mark. Mark up opens no bar or panel (the user asked to remove the one that opened beside the
  viewport, 2026-12-09): the status bar says what to do and who the regions go to. **Esc** undoes the last region,
  in the viewport or in the chat's message box; with no region left the view can move again, and Esc then leaves
  Mark up (as do the toolbar's Mark up and the pill's ✕). What to change is
  written in the agent chat: while there are regions, a pill in its message box names them ("Markup regions 1, 2";
  its ✕ leaves Mark up), and the message names them by number (the user asked for the pill instead of a note field
  on the bar, 2026-12-06). The chat's Send then picks what lies under each line in that same view
  (`ViewerCore.pick_refs`): faces as selection references, with a world point; for a loop, what lies inside it
  comes first, nearest its middle first. It also renders the view with the regions for the picture, then leaves
  Mark up. The regions go where the chat goes: an open task's conversation revises that task, and the main agent's
  starts a new request. The regions, the message and the PNG are kept on the revision and sent to the agent as
  `<gusset-markup>` ("Region 1 (loop) -> faces"); the transcript shows the message with the pill. `view_markup`
  returns the picture and `get_task` returns the record. The agent revises the same task, and `mark` on each note
  links a change to the region it answers. The Dimension tool and Mark up take turns with the viewport's clicks.
- **Tasks tab.** It sits next to Agent and is the project's history: every task, newest first, one row each
  at the Model tree's text size. A row shows the task's number and title (wrapped to the panel), its status
  (Staging, Proposed, Blocked, Changes requested, Applied, Undone, Reverted, Rejected or Failed), when it started
  ("Today 1:55 PM", "Nov 28, 9:14 AM") and the parts it touched. Clicking a row highlights every part, component
  and instance the task touched in the viewport and expands or collapses its record directly below the row.
  One record is open at a time. It shows the request, revisions, pictures, user feedback, links and any available
  actions, including **Diff** (an open task) or **Changes** (the whole-task diff of a closed one),
  **Conversation** and **Revert to…**. Double-clicking a task
  row opens its conversation even when it is collapsed. The auto-apply switch is here too.
- **Revert to.** On an applied (or reverted) task, when the project is not as it was right after it: it puts
  the project back to just after that task, keeping the task's own change. After a confirmation that names
  the later tasks and steps it takes back and the files it writes (and any changed outside Gusset since,
  which it overwrites), it writes those files back as one new history step (`kind="revert"`,
  `info = {revert_to, step}`, `History.revert_plan`, `ProjectService.revert_to`) and rebuilds. Nothing is
  deleted: the later tasks stay in the list marked Reverted (`History.live_steps`, `sync_history`), the
  revert gets a row of its own, and Ctrl+Z takes the revert back. It is disabled while the agent works or a
  task waits for review, and only the user's click reverts (`TaskManager.revert_to` is not an agent tool).
- **The skill.** Gusset ships a Claude Code plugin (`src/gusset/agent/plugin/`) with the skill
  `gusset:gusset-task` and loads it on every turn with `--plugin-dir`, with `--tools Skill`. It tells
  the agent to plan one task, stage and check (`regen`, `dfm`, `check_assembly`), propose once with one
  concrete note per change, reply in a few lines like a reviewer's note, and revise the same task on
  requested changes using the marks' faces. The system prompt tells the agent to use only Gusset's
  skills and the user's own (below), and that Gusset's win.
- **The user's skills (2026-12-09, `skills.py`).** The user can have the agent add, change or remove their own
  skills: how they like things done, in every project ("chamfer outside edges 0.5 mm", "my shop's fasteners").
  Each is `<config>/skills/<name>/SKILL.md` (Claude Code's format; Gusset writes the frontmatter), the user's and
  not a project's, loaded as the plugin `user` (`user:<name>`). Decided with Faraz (the Scratchpad "Gusset-wide
  skills — mockup"): the agent's change is a task like an added maker (`skill_save(name, description, body)`,
  `skill_remove(name)` stage it in the sandbox's `.gusset/skills.json`; the card shows the instructions in full,
  or a change's lines out and in; only Approve writes the folder, with no history step), the namespace is `user:`,
  and there is no editor: Settings → Skills… lists the user's skills above Gusset's (read-only), shows each one's
  text, opens the folder and removes one. **Built-in skills take precedence:** `skill_save` refuses a built-in's
  name; a folder with one (made by hand, or a built-in added later) is not loaded and Settings → Skills shows it in
  the warning colour with the reason; the prompts tell the agent that Gusset's skills win where the user's
  disagree. `skills(name=None)` is a read tool (the dispatcher's too). The command line is near Windows' limit,
  so the CLI still gets one `--plugin-dir`: Gusset's plugin, or with user skills a folder of both plugins in
  Gusset's cache folder named by its contents' hash (`agent_plugin_dir`), so a running agent's copy never
  changes; agents started after an approval load the new skill. Without the app the tools write at once.
- Without the app (the standalone MCP server) there are no tasks: each change is applied directly as
  one undoable step.
- **Part versions** (`versions.py`). After a build gives a part a source or a shape it has not had, the
  project's service saves its BREP as the part's next version (`.gusset/versions/<part>/v<n>.brep`) and links
  it to the history step that wrote that source: a task (`T-n`), a bridge or an edit; the first build records
  the part as the project opened. Building an earlier source again (an undo) makes that version current again;
  a version whose step was undone stays in the timeline, marked undone. A task's sandbox keeps no versions; an
  applied task records `versions: {part: [before, after]}`, and an apply that rolls back forgets the versions
  its rebuild made. `versions(part)` and `part_diff(part, a, b)` are read-only agent tools.
- **The part diff** (`partdiff.py`, the kernel's `diff` op). Two BREPs of one part are cut both ways
  (`after − before` is added material, `before − after` removed). The boolean cuts use the `[diff]` tolerance in
  `appearance.toml` for coincident geometry. Every positive-volume solid they return is shown, regardless
  of size. Full cylinders are round features (holes and bosses; a bend
  or a fillet is not one), matched by axis and position into changed diameters, moves, and features added or
  removed, equal changes grouped (`hole Ø3.4 → Ø5.1 ×4`). A *change group* is a feature change with the regions
  it sits on, or equal regions together. `propose_task` diffs every changed part (project build against staged
  build, both kept with the task) and matches the agent's notes to the groups: by `where` (a point in the part's
  coordinates or `face/<n>` of the staged part; between groups it is as near, the one whose feature sits nearest,
  so a note at a filled-in hole takes that hole), then by the sizes named in `what`, then the largest group left;
  a feature no note took whose sizes a note names ("Ø8.5 removed for the Ø22.5 pilot") takes that note's number
  too. A group no note matches is **Unexplained**; a located note with no change near it is flagged. The note
  numbers are the pins: the report's pictures are the part alone, before (removed material red) and after
  (added green) from one camera, with the numbered pins (`?` for an unexplained change); each note shows
  Gusset's measurement under it. `part_diff(part)` in a task shows the agent the same diff before it proposes,
  and `render_view(diff=part)` draws it.
- **Diff mode in the viewer** (`app/diff_view.py`, `ViewerCore.set_diff`). From a report's View diff, a Tasks
  tab version link, or **Versions** on the main toolbar (the selected part): the part where the assembly puts it,
  the rest of the assembly one see-through grey and not pickable (the Assembly slider, 15 % by default), and
  the change balloons. Overlay (after, added green, removed red and see-through), Side by side, Before
  and After (Space flips them; Esc exits). In Versions, pick any two versions in the top bar. Versions
  and task diffs share the same viewport and opaque callouts. A version comparison shows one
  measured caption per change group. A task shows the full text of each report note, or `?` and the measured
  change when no note matches. Captions for the same part share one wrapping balloon. Balloons move away from
  crowded points with arrows back to each changed feature, including every hole in a repeated pattern.
  Mark up works on the diff: marks pick faces of the part's shown build. Clicking a report picture
  opens that part's diff straight into markup.
- **Reasons** (2026-12-16). Each staging tool takes a nonblank `reason` in the same call. A task agent
  repeats that explanation across edits, additions, removals and corrections for the same purpose.
  A missing reason fails before staging. Direct edits use the purpose of the chosen UI command. Sandbox
  history keeps the purpose per file and named assembly statement, including through undo and redo.
  A revision keeps these reasons, the before and after values, part details and thumbnail keys. Older
  records use available notes and group intents, and identify missing explanations. A group starts with
  its purpose and a numbered Show me control. The changed, added and removed parts beneath have separate
  fly-ins, including the saved before geometry of a removal. Report notes keep their own numbering.
- **The change list** (`taskdiff.change_items`, `app/diff_view.py` `DiffList`, 2026-12-06). In the app a diff
  (a task's, one part's of a task, or ⇄ Versions) does not write its notes on the model: a light list beside the
  viewport has one row per report note, numbered as the report numbers it (one `?` row per change no note
  explains), each with a bubble in its kind's colour: green added, red removed, amber changed or moved (a resized
  or moved feature, a moved instance, a change of both kinds; apart from the orange accent), grey unexplained. A
  new joint, constraint or dimension is an addition. The viewport first shows every change, each as a small
  numbered bubble just off its point with a short leader, and every change's colour. Clicking a row or its Show me
  pill (↑ ↓ step) shows that change alone, as a Show me (see "Show me"): the camera glides to frame it (its points and changed regions, the instances it
  added, removed or moved, or a margin the size of the smaller instance a joint, constraint or dimension
  involves), the bubbles go, and only that change is coloured: its added and removed material, the instances it
  is about tinted by its kind (a joint's, constraint's or dimension's smaller instances, never the frame it is set
  in), the rest in its own finish and the assembly dimmed by the slider. The camera flies in as every fly-in does
  (see "Fly-in", 2026-12-10): as close as a joining part's, iso to the face of what it is about, and the parts in
  its way turn see-through grey, never hidden (80 %), so a change inside the assembly (a shaft's groove in its
  bearing and plate) shows through them; the part the change is in and the instances it is about stay solid. (It
  replaced the 50 % see-through of every part around the change, option A decided with Faraz on 2026-12-09.) Every
  part in its way, a part the diff shows as much as the rest of the assembly, wears the same see-through grey (`CONTEXT_FINISH`: dark, rough, not
  metallic), never its own finish: OCCT's PBR adds a metal's reflections of the studio at full strength whatever
  its transparency, so a steel tube round a bearing hid it as if solid (2026-12-09). The opened row shows its whole note;
  All changes or Esc goes back, Esc again leaves the diff. The diff's view is an ordinary viewport: each build
  the diff shows of an instance takes that instance's place in the scene (`ViewerCore._swap_in`), so selection,
  Mark up, the Dimension and Measure tools and the Point, Axis and Plane tools pick it as that instance, and the
  dimmed rest of the assembly stays pickable; only what is not in the model (a removed instance, a moved one's
  old place, the before copy side by side) is drawn and not picked. The agent's `render_view(diff=...)` and the
  report's pictures keep the captions and number pins above.
- **The whole-task diff** (`taskdiff.py`, `ViewerCore.set_diff` with `bodies`). `propose_task` also compares the
  assembly before and after the task (the solver's results): joints and fasteners added, removed or changed (a
  joint's moved values name what moves with it, "shaft_spin: angle 0 → 90° (moves shaft, knob)"), instances
  added or removed (a fastener's screw goes with its fastener; a new part's instance is its own entry), and
  instances that moved for another reason. Their BREPs are kept with the task, and the revision records where the
  assembly put each instance before and after (`scene`). Notes with `part: "assembly"` (or naming an instance)
  are numbered after the parts' notes, as the card numbers them; a change takes the number of the note that names
  it most plainly (its joint; then the screw or component it is about, or that one's source; then another instance
  it involves, so a note naming only the plate does not take the screws in it; on a tie, the note naming more of
  them), then the notes left in order, else "?" (Unexplained when the agent wrote
  assembly notes). Components are diffed like parts. **Diff** or **Changes** (the review bar or the Tasks tab) shows every
  part the task touched where the assembly puts it, with its own diff colouring, the instances added (green),
  removed (red) or moved (amber, in place; Before shows where they were, the overlay a see-through red where a
  move is far), the change list's numbered bubbles, and the rest of the assembly dimmed (the Assembly slider);
  `render_view(diff="T-n")` draws a dashed outline naming each part (its versions once applied) and numbered
  callouts with arrows to every matching assembly change and every instance of a new part instead. Overlay, Before and
  After (Space); side by side is for one part. The viewer has no inner sidebar or part navigation.
  Open a specific part's diff from its View diff link in the report. For a new part, View part opens its
  single build. A closed review that only adds parts, including a Made STEP import, offers View additions instead of
  Changes and has no comparison modes. In the app the new bodies are green with their numbered bubbles; `render_view` points colored name balloons at them.
  Both views keep assembly context and markup.
  Marks pick the shown parts' faces.
  `render_view(diff="T-n")` draws it in the app and the standalone server (`python -m gusset.render PROJECT --task T-n`).
- **Later.** A feature list from the builders themselves (sheet flanges, machined setups) could name more changes
  than round holes and bosses.

## Architecture

- **UI process**: PySide6 window, panels, agent chat, OCCT viewer.
- **Kernel worker** (separate process): runs part scripts with build123d,
  process builders and DFM, joints, interference, DOF, mass/stiffness. Sends
  shapes to the UI as BREP.
- **Agent**: the user's `claude` CLI, headless, with Gusset's MCP server
  (tools such as list_project, get_selection, new_part, edit_part, regen,
  add_joint, bridge, catalog_search, place, verify, render_view). Each user
  message carries the current selection as structured references.
  The Agent composer saves the user's Model and Effort choices in app settings.
  After sign-in the CLI's stream-json initialization reports the available models
  and each model's effort levels, without sending a prompt. Default leaves the
  corresponding CLI setting alone. Changing a choice applies on the next turn
  without clearing the chat (the main agent routes at low effort while Quick main agent is on). An effort that the new model does not support resets
  to Default. If the CLI does not report choices, the agent still runs with its defaults.
- **The UI thread never waits for an agent's work.** Agent tool calls run on the control server's threads and
  slow task work (building a task's sandbox, proposing, wrapping up a turn, applying) on the thread pool, holding the
  task manager's lock for seconds on a big project. The UI thread takes no lock that work holds: a turn's start and a
  built sandbox take none, a new task waits only while the project's files change, and recording a turn's session
  and saving marked-up feedback go to the pool. Otherwise the window stops answering (Linux desktops then say
  Gusset is not responding: a 4.75 s freeze each time a task agent started on a welded swing arm, 2026-12-06).
  `GUSSET_STALL_LOG=<file>` logs each time the UI thread stalls longer than `GUSSET_STALL_MS` (500 ms), with
  its stack (`app/stall.py`), and each full garbage collection longer than `GUSSET_GC_MS` (20 ms), for a report of
  the app not responding.
- **Full garbage collections are short.** Once the window is built, before the first project opens, the app
  freezes every object then alive (`gc.freeze`, `app/heap.py`): the imports' and the window's objects, which live as
  long as the app. A full collection, which holds the GIL and so stalls the UI thread, then walks only later objects:
  3-5 ms on the user's swing arm instead of 40 ms over 265,000 objects that it never freed (2026-12-06). A project's
  objects stay collectable: freezing after the first build too left 1,200 objects of the old project uncollectable
  after one reopen.
- **A build shows in one pass.** The viewport shows a build with one call (`set_scene`): its bodies, joint glyphs,
  cosmetics and annotations are each drawn once and the view redrawn once (one call each redrew the swing arm four
  times, 0.8 s, and its first view took 1.5 s). The thread that reads a build's shapes also loads their finishes and
  builds its threads' and weld beads' triangle meshes (`scene.prepare_scene`, kept by content in `app/cosmetics.py`),
  so the UI thread only wraps them. A BREP file's shape is read once per content (`scene.read_shape`, keyed by its
  bytes), and a body whose shape is the one shown keeps its presentation: a rebuild that leaves a part as it was, or
  a task's sandbox copy of it, costs the UI thread nothing for that part. Only short OCP calls go to threads in the
  app's process: OCP holds the GIL, so a long one (meshing a whole part) stalls the UI thread as much as running it
  there. So the kernel meshes: it writes each part's and component's BREP with the viewer's triangles
  (`geometry.view_meshed`, to the finest tier's deviation in `VIEW_DEVIATION`; BREP files keep a triangulation), and the
  viewer, finding a mesh no coarser than its own, only presents it. The kernel meshes a copy of the shape's topology,
  so the shape its DFM rules measure carries no triangles (build123d's bounding box would read them). The bodies'
  finishes are worked out once per build on the reading thread (`look.forget_finishes`; each asked the maker data
  files on disk again), and their selection (what hover and picks find: a sensitive copy of every face's triangles)
  is made in the next turn of the event loop, or at once when something hovers or picks (reading what is selected
  does not need it). The model tree's rows and text come
  with the build; their labels go into the tree in the next turns of the event loop, 20 ms at a time (65 rows took
  50 ms in the first view's turn).
- **The window opens in steps.** It goes on screen first and opens the project in the event loop's first turn. The
  viewport's view starts at its first paint, one step per turn: the shared OpenGL driver, the view, its first frame
  (`app/turns.py`: a 1 ms timer, since Qt 6 runs a zero-delay single shot as a posted event ahead of input and paints).
  Only the viewport and its ancestors get native windows (`AA_DontCreateNativeWidgetSiblings`): every other widget
  getting its own cost 10-25 ms each as the window mapped. The Components panel reads the OS keyring and the
  Manufacturers refresh reads the makers' stock ages on threads, started once the window is open (the view's first
  frame, or 3 s): started as the window was made, they held the GIL and Python's import lock beside its build and the
  project's opening (the keyring's first use imports its backends, which run ldconfig and gcc to find libraries). A
  panel in a dock behind another tab (Tasks, Components) does its work when its tab shows: Qt keeps such a dock
  "visible", only moved off screen, so the window passes on its dock's `visibilityChanged`. The Tasks tab builds its
  rows then, or when something reads them (17 tasks' rows took 55 ms of opening the project). The studio and ground
  textures are kept in Gusset's cache folder (made once, with numpy), and the viewer imports numpy only for a weld bead
  or thread to draw. On the
  user's GPU with the swing arm (2026-12-06) the longest stall while the window opened fell from 0.87-0.94 s to
  0.26-0.34 s (Qt mapping and painting the window), the view's three steps take about a tenth of a second each, and
  the first view fell from 0.40-0.42 s to 0.35-0.36 s; with the kernel's meshing, the finishes once per build and the
  selection a turn later it fell again, from 0.36-0.37 s to 0.23 s.

## Milestones

Each is its own task and pull request.

1. **M1** Window (layout A), OCCT viewer with selection, kernel worker,
   project folder + provenance schema, agent loop over the Claude Code
   subscription, `gusset-verify` v1, CI on Ubuntu and Windows.
2. **M2** The process builders (sheet metal, tube, machined, turned, printed), their DFM rules
   and the OSH Cut stock catalog (see "Process builders and DFM").
3. **M3** Components and joints, kinematic preview (see "Assemblies and joints").
4. **M4** Bridge.
5. **M5** Catalog: bd_warehouse library and Gusset's generators (ISO 15 bearings), vendor addons
   (McMaster-Carr through mcmaster-cli since 2026-12-09), STEP import, own STEP library.
6. **M6** Windows packaging and installers; release CI.
7. **M7** Manufacturers: `made(by=...)`, maker data and DFM, Homegrown, compare and set maker (PR 1);
   live checks, quotes and carts with OSH Cut and RMFG, Get quote for the others (PR 2, done).
8. **M8** Agent tasks (see "Agent tasks"): staged tasks, the report card, markup, the Tasks tab and the
   gusset-task skill (PR 1, done); part versions and the annotated part diff (PR 2, done); the whole-task
   diff (PR 3).
8. **Mock parts**: `mock()`, the agent's `new_mock` / `lock_mock`, Mock… and Lock down… in the app.

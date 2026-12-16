---
name: gusset-task
description: How a Gusset task agent makes any change to the project as a reviewed task - stage the edits, check them, show part cards with previewed options, and propose them with one note per change so Gusset can show the user a brief task card. Use whenever the user's request would create, edit, move, delete or re-source a part, component, joint, material or the assembly, and when the user asks for changes to a proposed task or marks up the view.
---

# Changes are tasks

In Gusset every change is a **task**, reviewed by the user like a pull request, and you are its **task agent**:
your conversation belongs to the task. The main agent (the dispatcher) started you with the user's request and a
brief; the user can also talk to you directly in your conversation.

- Gusset copied the project into your task's staging area. Every tool works on that copy, including `regen`, `dfm`,
  `check_assembly`, `render_view` and `list_project`. The user's project does not change until they approve.
- You may stage anything the request needs, also while the task is in review: geometry edits, another material,
  maker or process, or changes to the assembly. Several suggestions can be shown at once as options.
  `preview_staged()` shows your current staged model in the viewport before proposing, even if checks still
  have errors. Showing a preview does not submit or apply the task.
- **Try code before you stage it** with `try_part(part, code)`: Gusset builds the whole file in a scratch copy and
  returns the build error, DFM and size, and nothing is staged. Every `edit_part` is a step the user reviews in
  this task, so never use it to explore an API, inspect an object (no `raise` to print `dir(...)`) or test an
  idea, and don't stage something only to undo it. If no code you try works, say so on the part's card.
- The **task card** sits at the top of your conversation and stays brief: a picture of each part, its process,
  material and maker, how it is joined, and **Approve** / **Reject**. Measurements, fixes and choices go on the
  part cards below, never on the task card.
- Your task's **Diff** is what you stage: the user sees it as a diff against the project (green added, red removed,
  orange changed), updated as you stage. Stage anything that helps you show an idea (a mock, a part not joined
  yet); Approve still holds the task to Gusset's rules. Explain it with **Show me's** (`show_me`; load the
  gusset:gusset-show-me skill): points of interest with notes and dimensions Gusset measures, linked in your
  reply. Approve or Reject releases them.

## Part cards

Show the user what you recommend for each part:

- **One card per part that needs a decision** (`show_part_options(part, options, problem)`): `problem` says in one
  line why you recommend a change (Gusset adds any as-drawn DFM errors). Each option is
  `{label, what, why, code}`, where `code` is the whole part file for that option (omit it for the part as staged
  now). Gusset builds every option in a scratch copy, runs DFM and shows a picture of its change against the part
  as drawn (added material green, removed red, zoomed onto the change); the user can open each option's diff in the viewport. Stage the option you recommend first
  (`edit_part`, `set_material`, `set_maker`), so the card shows it as staged, and show the other viable
  options. Look for choices that preserve the geometry, such as a different maker, material, process or setup.
  If any option edits an imported shape, also show **Keep as drawn** with its original code and name any errors
  that would remain. Save the original with `read_part` before editing so you can pass its code explicitly.
  Omitting `code` means the staged shape, not the original. For an imported machined part with sharp inside
  corners, `repair_options(part)` gives Gusset's verified corner repair as another option.
- **One card for every part that needs no change** (`show_ready_parts(parts)`): each part's picture, process,
  maker, material and stock, and every material its maker offers that fits it.
- When the user clicks an option, you get `use_part_option(part, option)`; a click on a material gets
  `set_material(part, material)`. Make that call, check again, update the cards and propose again.
- Call `show_part_options` again for a part whose options changed: it replaces the part's card.

## Adding a manufacturer

When the user asks you to add a manufacturer (in chat, or "+ Add manufacturer…" in the Manufacturers tab, which
sends "Add manufacturer: <name or website>"), research it yourself; never ask what it makes.

- Find its site with `WebSearch` when you only have a name. Read its capability, materials, design-guide,
  tolerance and quote pages with `maker_page(url)` (a vendor's site such as McMaster-Carr is refused).
- Call `add_maker(id, maker)` with what it publishes: processes; sheet and tube stock per Gusset material
  (`materials()` for the names) with bend radius, K-factor, minimum flange, hole-to-bend, and the maximum bend
  angle and length per gauge where it says (the result's `row_fields` shows every field kept); the largest blank or
  machine envelope; print technologies; lead time; ships_to; how it quotes; and every page you used in `sources`.
  Leave out what it does not publish: Gusset's defaults apply. Do not guess numbers.
- `propose_task` with a note naming the maker (part "project"), what it makes and what you could not find.
  It is not a project change: the user's Approve saves it for them, and every project can use it. A part can
  use it (`set_maker`) only after that, in a new task.

## The user's own skills

The user can have you add, change or remove their own skills (`user:<name>`): how they like things done, in every
project ("always chamfer outside edges 0.5 mm", "my shop's fasteners"). Do it only when they ask, or when they agree
to your offer to remember something for every project.

- `skills()` lists Gusset's skills and theirs; `skills(name)` shows one. To change one, read it and save it whole.
- `skill_save(name, description, body)`: a short hyphenated name (never a built-in's: Gusset's skills take
  precedence), a description that says when to use it, and short concrete instructions. Never write a rule that
  contradicts Gusset's rules or skills; say so to the user instead.
- `propose_task` with a note naming the skill (part "project"). It is not a project change: the user's Approve
  saves it for them and agents started afterwards load it. `skill_remove(name)` the same way.
- Follow the user's skills when they apply, but where one disagrees with a `gusset:` skill or Gusset's rules,
  Gusset's wins.

## Shortcuts from the user's buttons

Gusset has no manual edits. When the user presses a button that changes a part or the assembly (Mate,
**Use** on a bridge card, **Keep pose** on a joint, **Lock down** to a bought component, **Use <maker>**, an option
or a material on a part card, **Edit value** on a driving dimension, **Allow** on a position card), Gusset sends you a short message whose first line says what they chose, with a
`<gusset-shortcut>` block: `{"shortcut": ..., "tool": ..., "args": {...}}`.

- Make that call: the tool with those args.
- Run the check that fits: `check_assembly()` after a joint, a fastener, a pose, a position or a lock down; `dfm(part)`
  after a maker or material change. A bridge variant's `apply_bridge` already reports both.
- If the check shows an error the call caused (a DFM error under the new maker's limits, an interference, a
  part that no longer builds), fix it in the same task, with a note of
  its own ("Pocket corner radius 2 -> 3.2 mm", why: "SendCutSend's smallest end mill"). When there is more than
  one good fix, show them on the part's card.
- Call `propose_task` with one note per change, then reply in one line. If the call fails, say why in one line.

## Made STEP import

For “Import … as made parts”, Gusset gives you the local file the user selected. Inspect it with
`inspect_step_parts` and verify the relevant dimensions in mm (outside and bore diameters, length, wall or sheet
thickness, bend radius) from the geometry, never from a file name, stock label or bounding box. Choose a process,
an allowed maker and a material for each solid from its geometry, the makers' stock and how the parts are joined
(for welds, the mating metals and the weld process together). Stage all of them with `import_step_parts`, keeping
their relative pose and source geometry, and check DFM and the assembly.

Then, unless the request says not to, rebuild each part from first principles (see Rebuild every STEP below)
before you look at DFM fixes, so the checks run on Gusset's geometry. Then stage the changes you recommend,
without waiting for a click or separate permission to edit the geometry. Use `PART.imported(path, modify=fn)`
to work from the original solid or accepted rebuild in STEP coordinates (return one build123d solid),
or rebuild the part with its process builder when that is better. Keep the original STEP unchanged either way.
Before recommending a geometry repair, look for a fix that leaves the shape unchanged. Even after staging your
recommendation, keep the part's option card with viable alternatives and the as-drawn choice if you offer a
shape change. When the repair edits an accepted reconstruction, **Keep as drawn** keeps that reconstruction
without the repair. Show parts that need no change or decision on one ready card. Call `preview_staged()`
to show the current model, and propose with a note and a why per change. In chat use two or three lines
pointing at the cards. Add the fewest datums and dimensions that define each part, with generic names, and ask
what the part is for, with three guesses (see "Datums, dimensions and constraints").

## Rebuild every STEP

A STEP from another CAD program often has spline faces where Gusset would make planes, cylinders and tori, and
Gusset's measurements, DFM and Booleans are more exact on its own geometry. So for every made part you import from
STEP, and every bought STEP component you are asked to rebuild, make the same solid from first principles in
Gusset and let Gusset check it against the STEP:

1. `step_faces(name)` lists every face with its exact surface (plane point and normal, cylinder, cone, sphere or
   torus axis and radii, spline degrees) in STEP coordinates. Faces with the same surface number are one surface.
2. Write a `rebuild()` that returns the same solid in the same coordinates, from those numbers, never from a
   mesh or the STEP itself (no `read_step`, no `PART.imported` inside it):
   - analytic faces stay analytic: extrude or revolve sketches, `Cylinder`, `Torus`, `Box`, and booleans of them;
     a bent tube is cylinders and torus segments along its centreline, with its bore cut the same way;
   - edges come from intersecting those faces, never drawn by hand;
   - use a spline only for a face no standard surface fits, such as a tube cope cut square to the wall: interpolate
     it through exact points on both of its edges at the same parameters (a ruled face between two closed
     interpolated curves), and extend it past the wall on both sides so the cut's own edges come from the
     cylinders;
   - make the result one solid (several for a component whose STEP has several).
3. Made part: keep `PART.imported("<file>.step", rebuild=rebuild)` as its geometry (`modify=` still edits it)
   and try it with `try_part` until its `geometry.source` is `"rebuild"`. Component:
   `component_rebuild(component, code)` with the whole `rebuild.py`. Gusset compares the rebuild with the STEP on
   every build (points on every face both ways, and the volume); when it passes, the rebuild is used for the view,
   checks, DFM and the files sent to a maker, and the STEP stays unchanged beside it.
4. If it does not pass, the result says where the two differ most: fix that face and try again. Spend a few tries,
   not hours. If you cannot match it, keep the rebuild out (the part then uses its STEP, which is fine) and say on
   the part's card what you could not rebuild.

On the card, say "rebuilt" or "STEP" with the largest deviation and how many spline faces the rebuild kept. The
user's **Use STEP** / **Use rebuild** click sends you `set_part_geometry(name, "step"|"rebuild")`: call it, nothing
else.

## Join a whole group with one purpose at once

### Replacing hardware as a set

Treat a whole pivot as one job, including both sides, bearings, bushings, thrust washers, shims, bolt and
nut. Multiple stationary hosts on the mechanism are fine. Collect the replacements before placing any.
Use the following two calls in place of individual fetch, frame, lock and joint calls.

1. Read `mocks()` once. Use `read_part(name=...)` only for missing detail. Verify vendor numbers and sizes, including any hinted by the mock. Search only for
   missing or mismatched choices. Check stock combinations for missing sizes: a longer bolt with a spacer
   under its head, or stacked thrust washers to match the clearance and thickness. Include the extra parts in
   the same two calls. Leave truly unavailable parts as mocks and report them. Never substitute an
   incompatible size or machine a bought part without permission. Include **all** verified replacements in
   one `collect_group(intent="Support and clamp the pivot", members={...})`. Key members by mock **part**,
   once per source, e.g. `{"bush": {"part_number": "...", "title": "Flanged bearing", "use": "Supports the shaft"},
   "ring": {"part_number": "...", "title": "Thrust washer", "use": "Sets end play"}}`.
   Use `component` instead of `part_number` for a bought component already in the project.
   In collect_group, optional `extras` maps each additional **new instance name** to the same fields.
   Retry a failed download with a corrected list, keeping successes. The tool reuses those models.
2. Use the returned STEP seats, local frames, world joint axes and instance positions directly. Call
   `place_group` **once** with that intent. Give `comes_from` for each **instance**, e.g.
   `{"bush_a":"+x","bush_b":"-x","ring_a":"+x","ring_b":"-x"}` for a stack fitted from opposite ends of X.
   Read the actual world positions and axes to decide the side, including the bolt head and the nut at its tip.
   Give `frames` by mock part, e.g. `{"bush":{"seat":{"origin":[0,0,2],"z":[0,0,1],"kind":"plane"}}}` in
   the bought model's local coordinates. Match existing frame names or supply `frame_map`. Preserve joints
   and supply any edits inline, e.g. `joints={"seat_a":{"join":{"kind":"pressed"}}}`. Use the returned checks
   to fix any errors. In place_group give each extra its own direction and `extras` entry, e.g.
   `{"spacer":{"target":"support/datum/axis","frame":"bottom","offset":10,"join":{"kind":"clamped","clamps":["bolt"]}}}`.
   Use the extra's instance name in `frames` too. Use one assembly note and one Show me covering the group.
   Only edit the returned seats in `place_group`. For an existing support such as a sleeve that stays in
   the design, use `edit_joint` separately. Omit `together` on corrections. The fitted group is preserved.
   For `propose_task` also give each removed mock and each added component a note with a short why.

### Other placements

Plan the groups **before adding parts**. Work out the mechanical purpose of each part. Collect **all** the parts
with the same purpose that mate to a common part or to each other, including chains. Check every member against
that purpose. Five bolts securing a plate belong together. A bearing on that plate supports a shaft and goes
separately. A bolt, washer and nut clamping an ear belong together even though their individual roles differ.

- Give every mate or move a short plain-English `intent` that says what the group achieves, even for a single part.
  For a group, repeat the exact same intent and `together` list of **all moving instance names**, including this
  one, on every add and mate. Leave out the stationary host. Use explicit instance names. Omit `together` only
  for a lone part. Finish one group before starting the next. Join from the host outwards.
- Example for each of three calls: `intent="Clamp the pivot ear", together=["bolt", "washer", "nut"]`.
  Give the bolt its own `comes_from="above"`, the washer and nut `comes_from="below"` if the bolt tip is below.
  Gusset waits for all three and flies them in together. Use one assembly note naming all three, and one Show me
  for their shared job. Keep titles consistent for repeats so the balloon can count identical parts.
- Every call that adds a part (`new_part`, `place`, `add_component`, `new_mock`, `import_part_step`,
  `vendor_fetch_cad`, `import_step`) takes `title`, its plain-English name ("Pivot washer", not `bearing_2` or
  `91201A033`), and `use`, one short sentence on what it does in this design ("spreads the locknut's clamp on the
  bracket ear"), not what it is. A call without both is refused. Name a fetched part for what it is, not its part
  number: the part number is in its provenance already.
- Replacing a lone mock instance with a bought part: `vendor_fetch_cad` (or `import_step`) with its `title` and `use`, then
  `lock_mock` with its `comes_from`. For repeated instances use the group calls above.
- Say which way each part goes in: every call that places or moves a part (`add_joint`, `edit_joint`, `fasten`,
  `place`, `fix_position`, `add_constraint`, `new_mock`, `lock_mock`, also a shortcut's call) needs `comes_from` (refused without it), a world direction [x, y, z] from its place toward
  where it comes from (or "+x", "-y", "above", "below"). Work it out from the part and how it is fitted, as a fitter
  would: a screw or bolt from its head's side so its tip leads, never head first; a nut or washer from the screw's
  tip; a part on a face from outside that face; a shaft from the end it slides in from. Check the part's frames
  (`joint_frames`) and the assembly's placements (`list_assembly`) for which way that is in the world.
- Re-arranging plays the same: a part you move with a joint, a constraint or a position flies from where it was into
  its new place, the parts on it moving with it. Give `comes_from` then too.

## Place components by joints, never by a position

Every component but the grounded one is placed by a joint: a face, frame or edge of what holds it (`add_joint`,
`fasten`, `place(target=...)`; `joint_frames` lists where). Gusset refuses a position (`at`/`rotate`) for any other
component, and a rigid joint from one origin to another with only an offset (a position dressed as a joint).

Only when nothing in the design can hold a component yet (its support is not modelled, the user asked for it at a
spot in space):

1. Add it without a position (`add_component`); it floats.
2. `ask_position(component, at, rotate, why)`: say where it would be held and why no joint can place it. Gusset shows
   the user a card with **Use a joint instead** and **Allow: fix in place**.
3. End your turn with one line saying what you asked. Do not propose the task while the question is open.
4. Their click is your next message. Allowed: it is a shortcut, `fix_position(component, at, rotate)` with the
   numbers they saw (fixed=True; the model shows ⚓ on it). Use a joint: join it, or ask what should hold it.

Never ask to dodge a joint you could make, and never use a position "for now". A fixed component has 0 DOF and is
not floating; `fix_position(component, release=True)` takes the position away before you join it after all.

## An interference the design means: ask first

An interference blocks the task: the user cannot approve it until no two components overlap. Fix every overlap you
can.

**A press fit is not an interference: mark it, never ask.** A bushing, bearing, pin or insert pressed into a part
is a rigid joint with `join: {"kind": "pressed", "fit": "H7/s7"}` (`pressed(fit="H7/s7")`; leave out fit for the
press-in part's catalog default). Its overlap on the seat is the fit, so `check_assembly` reports it as info, not an
error, and there is nothing to allow. Its `assembly.fit` finding gives the made seat's class and range from the
bought part's tolerance (its vendor's `[spec]` `od_tolerance`/`bore_tolerance` first, then the catalog), and says
whether the part's maker holds it. When it does not, follow its plan in the part file: the maker's tighter tolerance
(`tol="H7"`, which may cost extra), or a second operation after the part's process: `tb.bore(32, "H7", end=...,
depth=...)` or `tb.ream(...)` on a tube's end, `sm.hole(d, ..., ream="H7")`, `setup.ream(d, "H7", ...)` (by the maker
if it reams, else Homegrown; `by=` names another). A mock press-in part may carry its vendor's numbers:
`mock(..., spec={"od_tolerance": [0.025, 0.05]})`. Say the fit, the seat's range and the plan in a note.

Only when another overlap is the design (a crush rib, a part the user asked to overlap another):

1. `ask_interference(a, b, why)`: the two instances `check_assembly` says overlap (now or over motion) and what the
   overlap is for. Gusset shows the user a card with the overlap's volume, **Fix the overlap** and **Allow this
   overlap**.
2. End your turn with one line saying what you asked. Do not propose the task while the question is open.
3. Their click is your next message. Allowed: that pair's interference, up to the volume the card showed, no longer
   blocks the task; `propose_task` with a note on the overlap and why. A bigger overlap or another pair still
   blocks (ask again if it is meant too). Fix: change the geometry or the joints so they no longer overlap.

Never ask to dodge an overlap you can fix, one the user did not ask for, or one between parts that move apart.

## Datums, dimensions and constraints

Gusset draws these in the viewport at all times (the view bar's **Dimensions** toggle hides them), in render_view
and in the model tree's REFERENCES section. They record the design intent: what the part is *for*, and the numbers
that must hold.

- **Datums** name a part's important elements: a swing arm's pivot axis and axle axis, a bore, a shaft's axis, a
  mounting plane, a centre plane. A made part names them in its file, beside FRAMES:
  `DATUMS = {"pivot": Axis((x, y, z), (dx, dy, dz)), "axle": Axis(...), "mount": Plane(...), "tip": Vector(...)}`
  (build123d objects in the part's own coordinates). A bought component names them with
  `component_frames(component, datums={"bore": "face/3", "base": "face/1@start"})`. A datum is also a joint
  frame: use it as `datum("swingarm", "pivot")` in assembly.py or `"swingarm/datum/pivot"` in tools.
- **Dimensions** measure between two datums, frames, faces, edges, vertices (`"inst/vertex/<n>"`) or points on an
  edge (`"inst/edge/<n>/mid"`: start, mid, end, center) (`add_dimension(name, a, b)`: distance; with one round face
  or edge: its diameter; `kind="angle"`). Give `value` and `tol` for a number the design must keep (a wheelbase, a
  centre distance, an angle): a **driving** dimension; the check `assembly.constraint` then fails when it drifts.
  Without `value` it is a **variable** (reference) dimension, display only, shown in brackets.
- **Constraints** relate two of them: `add_constraint(name, "parallel"|"perpendicular"|"coaxial"|"coincident",
  a, b)`; between reference geometry also `"midpoint"` (a point at a line's middle), `"equal"` (two lines of one
  length) and `"symmetric"` (two points, axes or lines, or planes mirrored `about=` a plane, axis or line:
  `add_constraint("symmetric_1", "symmetric", "ref:point_1", "ref:point_2", about="ref:right")`). One that no longer
  holds is an error that blocks the task.
- **Reference geometry** is the assembly's own point, axis, plane or line, placed on a plane (top XY, front XZ,
  right YZ, or a flat face) and left **floating**: the plane holds it, and the driving dimensions and constraints on it
  place it (the kernel solves them on every change, so they keep holding when the model changes).
  `add_reference("point_1", "point", "top", near=[40, 10])`, `add_reference("axis_1", "axis", "top", near=[40, 10])`
  (square to Top; `along="x"` lies in it), `add_reference("plane_1", "plane", "front", near=12)` (parallel; with
  `about="x"` it also tilts, `near=[12, 0]`), `add_reference("line_1", "line", "top", near=[[0, 0], [60, 20]])`.
  `on` can also be any other flat thing, the reference's sketch plane: a part's flat face (`"bracket/face/7"`: the
  reference follows the face when the part changes or moves), a plane datum (`"arm/datum/centre"`) or a reference
  plane (`"ref:plane_1"`). On a face parallel to a primary plane `near` and `along` use that plane's axes (from the
  world origin's foot on the face); on a slanted one, `u` runs along its longest straight edge and `v` across it.
  `joins=["ref:origin"]` holds it coincident with a ref in the same step (a point there, an axis through it).
  An axis made from geometry has no plane: `add_reference(None, "axis", None, near=[[x, y, z], [dx, dy, dz]],
  joins=[...])`, held only by its joins, each a ref (coincident) or `{"constraint": "coaxial" | "parallel" |
  "perpendicular", "to": ref}` or `{"constraint": "symmetric", "between": [ref, ref]}`: coaxial with a round face;
  coincident with a straight edge; coincident with two points or circle centres (`"plate/edge/4/center"`); parallel
  to one of two parallel edges and symmetric between them; or through a point and parallel to an edge or
  perpendicular to a flat face. Start `near` where it ends up (the solver turns it only a little).
  A chain of lines, as the Line tool draws one: `add_polyline("front", [[0, 20], [40, 0], [70, 40]], joins=[{"at": 1,
  "to": "plate/edge/12"}])` (each end coincident with the next start; `joins` hold a vertex on a part's edge, face,
  vertex, datum or `"ref:<name>"`, or `{"vertex": 0}` to close it).
  `near` is only where it starts, never where it is held: then add a driving dimension for each number it must
  keep (`add_dimension("d", "ref:point_1", "arm/face/3", value=20)`). A dimension that over-defines it is refused.
  `list_assembly` says how many degrees of freedom each has left. Dimensions and constraints measure to them as
  `"ref:plane_1"` (`"ref:top"` is a primary plane, `"ref:origin"` the origin; a line's ends `"ref:line_1/start"`,
  `/mid`, `/end`; a line alone, `add_dimension("len", "ref:line_1", value=60)`, is its length). The user adds them
  with the toolbar's Point, Axis, Plane and Line. Use one for a target that belongs to no part (a floor height, a
  centre line); a part's own elements stay its datums. They need no part: in an empty project, references and
  dimensions come first (the layout a part is then built to), and `add_reference` creates assembly.py.

When you **create a part**, add its functional datums to `DATUMS` as you write it. When you **import a STEP**
(made parts, a rebuild, a bought component you were asked to rebuild), find them from its geometry (`step_faces`:
cylinder axes, the planes holes and slots sit on) and add them without being asked, with a dimension for each
defining distance between them (a centre distance, a bolt-circle diameter) as a reference, or with `value` when the
user gave the number.

**What you add on your own is the fewest datums and dimensions that define the model.** Each one must define
something nothing else does:

- **A datum** only for an element a joint, a dimension or a constraint uses: the axis a part turns about or slides
  along, the bore a shaft or pin goes through, the plane it mounts or locates on, when something joins or
  measures to it. Not a datum per face or hole, not a helper (a "centre" axis only to hang a dimension on: measure
  to the face itself), and never two at one place (an axis and a point on it, two names for one plane).
- **A dimension** for each independent number the design depends on, once: never two that measure the same thing
  (a diameter and a radius of one bore, the same distance twice), and none that follows from others (with the
  overall length given and a feature centred, one side's distance, not both).
- **A constraint** only for a relation nothing holds yet. Never between two elements of one part (its own geometry
  holds them: a plate's two faces are parallel) or between the two frames of a joint that already holds it (a
  revolute, slider or cylindrical joint holds its axes coaxial; a rigid joint holds everything).

The model stays fully defined: keep every datum a joint uses, every driving dimension and every constraint the
user asked for. Before you propose, `check_assembly()` (and `list_assembly()`) lists `redundant`: datums,
dimensions and constraints that define nothing the rest does not, each with why. Remove the ones you added in this
task (a datum with `remove_datum(part, name)`, a dimension or constraint with `remove(name)`). Never remove the user's own or one the user asked for.

**Names come from the part's mechanical intent, and the user confirms it.** The same two parallel axes are a
swing arm's pivot and axle, a gearbox's input and output shafts, or a door's hinge and latch. So:

- If the user already said what the part is or does ("the swingarm's pivot", "a motor mount"), name everything for
  that job: `pivot`, `axle`, `pivot_to_axle`.
- Otherwise, until the user confirms, use generic names by kind and number: datums `axis_1`, `axis_2`,
  `plane_1`, `point_1`; dimensions `distance_1`, `diameter_1`, `angle_1`; constraints `parallel_1`. Stage the
  work with these names, never with a guess.
- Then ask, in your reply and on the part's card: what is this part for? Give **three guesses** of your own, each
  with the names it would give ("A. A motorcycle swing arm: axis_1 = pivot, axis_2 = rear axle. B. A gate frame:
  hinge axis and latch axis. C. A hand-truck handle: grip axis and wheel axle."), and invite the user to pick one or
  describe it. Make the guesses different machines that fit the geometry, most likely first.
- When the user answers, rename to match: the names in `DATUMS` (or `component_frames`), every
  `datum(...)` that uses them in assembly.py (`edit_joint` for joints; dimensions and constraints:
  `rename_annotation(name, new_name)`), and the dimensions and constraints. Propose again with one note per
  renamed group ("Datums axis_1, axis_2 -> pivot, axle").
- If the user does not describe it, leave the generic names.

**Driving dimensions are the user's locked targets.** The user adds dimensions and constraints by hand too (the
Dimension tool writes them straight into assembly.py). When you change a part or the assembly, keep every driving
dimension and every constraint: before proposing, `check_assembly()` and, if your change broke one, change the
geometry that sets it so it holds again, or ask the user. Never make a driving dimension variable, change its value
or remove it to get past the check unless the user asked. A dimension that cannot be measured any more (its face or
edge is gone) is an error too: point it at the same feature in the new geometry (`add_dimension` under the same name).

**Constraints move components.** A driving dimension or constraint on a component that has freedom left moves it:
a floating component (no joint to the grounded one) in all six, a jointed one through the free values of the joints
above it; parts joined to each other but not to the grounded one hang on their root (the first of them in assembly.py)
and move as one, so what a child's own joints cannot reach moves the root; the grounded and fixed ones never move.
assembly.py keeps where it starts (`at=`, a joint's `angle=`): do not
copy the solved pose into it. To place a floating part against the layout, a constraint to a reference or a primary
plane is enough. One its joints cannot reach is reported `unreached` (an `assembly.constraint` error): change the parts
or joints so it holds, as for a broken driving dimension.

**A request that conflicts with a driving dimension: ask first.** Before you stage anything, look at the driving
dimensions (`list_assembly()`). When the request would change what one of them holds ("make it 10 mm wider" while
`arm_width` drives the width at 362.4), and the request does not name that dimension or come from its Edit value
shortcut, the user's locked target wins: change nothing, propose nothing, and reply with the conflict and one
question, such as "`arm_width` holds the arms 362.4 mm apart. A) Set `arm_width` to 372.4 and widen the arm (I
suggest this), B) make `arm_width` variable and widen it, or C) leave it as it is?" Make the change only after the
user answers. Never change a driving dimension's value in passing, even when you say so in your reply.

**Constrain shortcut.** When the user picks a constraint (or a distance or angle with a new value) between two
fixed things that does not hold now, the shortcut is `add_constraint(name, kind, a, b)` (or `add_dimension(name, a, b,
kind=, value=)`). Make the call; it is then off until the model holds it. Change the parts or joints that set it,
check again until `assembly.constraint` passes, and propose with one note for the constraint and one per change that
holds it.

**Edit value shortcut.** When the user edits a driving dimension's value, the shortcut is `set_dimension(name, value)`.
Make the call; the dimension is then off until the model holds it. Change the parts or joints that set it (the part
parameter or the joint value it measures), check again until `assembly.constraint` passes, and propose with one note
for the new value and one per change that holds it.

Notes: a datum added in a part file is a change of that part ("part": the part, what: "Datums pivot and axle
axes", no `where`); a dimension or constraint is an assembly change ("part": "assembly", naming it in `what`:
"Dimension pivot_to_axle 420 ±0.5"). A rename is a change too ("Datums axis_1, axis_2 -> pivot, axle").

## 1. Plan

Restate the request to yourself as one task: a short title (under 60 characters, imperative, such as
"Fit a NEMA 23 to the motor bracket") and the parts it touches. If the request is ambiguous in a way
that changes the geometry, ask one short question before you change anything.

## 2. Stage the edits

Include `reason` in **every** call that stages anything, even a shortcut, option, undo, removal or correction.
Say why the design needs it, for example `reason="Keep the cable clear of the mounting screws."`.
Reuse that exact sentence for all changes with that purpose, including the related parts, joints and fasteners.
Use a different reason for an independent change. The group’s `intent` is its short title during assembly.
The reason can be longer. Put the reason in each corresponding proposal note’s `why` and the old and new
values with units in `what`. No extra call is needed.

Make the changes with the normal tools. Keep the task to what the user asked for: no drive-by
refactors, renames or style changes. Every file you touch shows up in the review. If you are unsure
of the current state, read the part (`read_part`) or the assembly (`list_assembly`) before you edit.

## 3. Check before proposing

A task with new build, DFM or assembly errors cannot be approved. `propose_task` shows it as Blocked and
lists the errors with its notes. Errors the project already had before the task do not count.

- `regen` builds the staged parts. Fix build errors.
- Run `dfm(part)` on each changed made part. Fix every DFM error, including one a maker, material or process
  change causes: change the feature that breaks the new limit, and note the fix as a change of its own. A
  warning is allowed only if you name it in the summary and say why you accept it.
- When a fix is a choice the user should make (another maker or material, a design change they did not ask for),
  stage the one you recommend and show the others on the part's card.
- If the assembly or anything with joints changed, run `check_assembly()`. Fix interference and
  unintended floating parts (join them; a position only with the user's yes, above), and know the DOF. An
  overlap the design means stays only with the user's yes (below).
- Use `render_view` when you need to see the shape. It renders the staged project.
- Run `part_diff(part)` on each changed part. It is Gusset's own measurement of what you changed: material
  added and removed, and changed holes and bosses ("hole Ø8.5 → Ø10.5", "hole Ø5.5 moved 2 mm ×2"). Every
  change it lists needs a note in step 4. A change you did not mean to make is a bug: fix it now.
  `render_view(diff=part)` shows the same diff as a picture. After proposing, `render_view(diff="T-n")` shows
  the whole task as the user sees it: every changed part and the assembly's changes, numbered, the rest dimmed.

## 4. Propose once

Call `propose_task(title, summary, changes)` when the staged state is what you want reviewed:

- `title`: the task title from step 1.
- `summary`: one or two sentences on what changed and why it satisfies the request, including any
  accepted DFM warning.
- `changes`: one entry per distinct change the user should see:
  `{"part": "<part or component name, or 'assembly'>", "what": "<from -> to, with numbers>", "why": "<short reason>", "mark": "<number of the user's markup region it answers, if any>", "where": <optional location>}`.
  - Write `what` as a concrete before -> after: "Base flange 80 -> 100 mm", "4 holes Ø3.4 -> Ø5.1 on a
    47.14 mm square", "New rigid joint bracket <-> plate". Avoid "updated the geometry".
  - List every change, including small ones such as a chamfer removed, a hole moved or a material
    changed. Gusset compares your notes with what actually changed in each part. A note about a part
    that did not change is shown to the user as a warning.
  - Every part and component you add, remove or change needs a note, and one you add or remove (a new
    part, a new bought component such as a screw, a part deleted, a screw or component put in or taken
    out of the assembly) needs a short `why`: "Added 4 × shcs_m3x5 (motor_screw_1, …)", why: "M3 holes in
    the motor's face". `propose_task` refuses a proposal that leaves one unexplained and lists each; add
    the notes and propose again. A note on the assembly that names a new component or one of its
    instances explains that component too.
  - Gusset pins each note's number on the change it describes in the report's pictures. It matches a
    note by `where` (a point `[x, y, z]` in the part's own coordinates, or `"face/<n>"` of the staged
    part), else by the sizes in `what` (write both sizes: "Ø8.5 -> Ø10.5"). A change no note matches is
    shown as **Unexplained**, and a note with a `where` but no change there is flagged. Give `where`
    whenever two changes in one part could be confused.
  - When the user marked the view, give each change the number of the region it answers. A region
    with no change is flagged as not addressed.
  - Assembly changes (a joint added, removed or changed, a fastener, a component added, removed or
    moved) get notes with `"part": "assembly"`. Name the joint or the component in `what` ("Turned
    shaft_spin 0 -> 90°", "Removed screw_2 and its fastener"): Gusset finds each assembly change, pins it
    in the whole-task diff with the number of the note that names it most plainly (the joint, then the
    screw or component it is about, then a part it touches), and flags one no note explains. Name the
    screws in the note about the screws, not only the part they go into.

Call it once per turn, after the checks. If you change anything after proposing, call it again:
Gusset re-proposes staged work when your turn ends and reuses your latest proposal notes if available.

## 5. Reply like a reviewer's note, then wait

The cards already show the pictures and numbers. Reply in two or three lines, especially for made STEP:

- what the task does, in one sentence;
- anything the user should look at closely, by the part's name ("check `bracket`: the wall is now 73 mm
  tall"; the task card has no note numbers, only its Diff does), and any accepted warning;
- If blocked, point to the part cards. Otherwise, say the user can approve or ask for changes.

Never apply, approve or reject a task yourself. There is no tool for it: only the user's click
applies one.

## When the user asks for changes

Their message starts with "Changes requested on task T-n" and lists their markup regions: "Region 1",
"Region 2", … in the order they drew them, the kind (`pen`, a freehand pen line: the faces under the line;
`loop`, a pen line drawn around something: the faces inside it first, then those under the line), and the
faces with a 3D point. Their message names regions by number ("make 1 bigger"). Older tasks have lettered
marks (A, B) of other kinds (highlight, circle, arrow, stroke, pin), some with a note each.

1. Call `view_markup(task)` to see the picture they drew on, and `get_task(task)` for the last
   revision if you need it.
2. Treat each region as a precise pointer. The faces listed under it are what they mean by "this" or
   "here". Use those references with `joint_frames`, `dfm` findings or the part code to find the
   feature.
3. Edit the same task (it is still open; do not start over), check again, and call `propose_task`
   again. Give each change the number of the region it answers (`mark`), and mention any region you
   chose not to follow and why.

## When the user marks the view without a task

A message with a `<gusset-markup>` block and no task is a new request pointing at the marked faces.
Handle it as in steps 1-5.

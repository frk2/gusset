---
name: gusset-task
description: How to make any change to a Gusset project as a reviewed task - stage the edits, check them, and propose them with one note per change so Gusset can show the user a graphical before/after report. Use whenever the user's request would create, edit, move, delete or re-source a part, component, joint, material or the assembly, and when the user asks for changes to a proposed task or marks up the view.
---

# Changes are tasks

In Gusset every change you make is staged as a **task** and reviewed by the user, like a pull request.

- Your first tool call that changes the project opens the task (for example `edit_part`, `new_part`,
  `place`, `add_joint`, `fasten`, `set_maker`, `apply_bridge`, `new_mock` or `undo`). Gusset copies
  the project into the task's staging area.
- From then on, every tool works on that copy, including `regen`, `dfm`, `check_assembly`, `render_view`
  and `list_project`. The user's project does not change until they approve.
- The user sees a card in the chat with before/after pictures of each changed part. It shows your
  numbered notes, the changes in mass, size, DFM and the assembly, and Gusset's own checks of your
  notes. The user then chooses **Approve & apply**, **Request changes…** or **Reject**.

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

## Shortcuts from the user's buttons

Gusset has no manual edits. When the user presses a button that changes a part or the assembly (Mate,
**Use** on a bridge card, **Keep pose** on a joint, **Lock down** to a bought component, **Use <maker>**),
Gusset sends you a short message whose first line says what they chose, with a `<gusset-shortcut>` block:
`{"shortcut": ..., "tool": ..., "args": {...}}`.

- Make exactly that call: the tool with those args. Do not plan, explore or add changes beyond what the
  call needs.
- Run the one check that fits: `check_assembly()` after a joint, a fastener, a pose or a lock down; `dfm(part)`
  after a maker change. A bridge variant's `apply_bridge` already reports both.
- If the check shows an error the call caused (a DFM error under the new maker's limits, an interference, a
  part that no longer builds), fix it in the same task as step 3 says: the smallest change that clears it, with
  a note of its own ("Pocket corner radius 2 -> 3.2 mm", why: "SendCutSend's smallest end mill"). Check again.
  If no fix keeps what the user chose, or it needs their decision, do not propose: say in a few lines which
  error the shortcut causes and the change you suggest, and ask.
- Call `propose_task` with the message's first line as the title and one note per change, then reply in one
  line. If the call fails, say why in one line and stop: the user picks again.
- With a task already open, the shortcut joins it: propose it again with the new note added.

## Made STEP import

For “Import … as made parts”, Gusset gives you the local file the user selected. Inspect it with
`inspect_step_parts`. Choose a manufacturing process and allowed maker for each solid from its geometry and
stock. All Gusset manufacturing processes are eligible, but the chosen process must fit the part.
First verify the relevant dimensions in mm, such as outside and bore diameters, length, wall or sheet
thickness and bend radius. Do not substitute a file name, stock label or bounding box dimension for a
measurement of the feature. If a required dimension cannot be verified, ask for it instead of guessing.
Use a confirmed material valid for the process and maker, or suggest one for each solid. Geometry
does not prove material. Check stock and how the parts will be joined, using the user's requirements and the
assembly's join data. For welding, assess the mating metals together with the intended weld process. Do not
suggest incompatible substitutions or infer a weld from touching geometry. If the join or an alloy is unknown,
state that assumption in the reason and leave the material suggested. Consider the join in every alternative,
including alternatives for other parts in the same assembly.

Use `import_step_parts` with a plan for every solid, keeping their relative pose and source geometry. For stock
tube, use its measured profile, outside size and wall to look up stock. If you give those values in the plan, they
must match the STEP. Use the cut and bend hints to choose a maker that can cut, cope or bend it as needed.
Check DFM and the assembly without inventing joints or changing geometry to make checks pass.

Always call `propose_task` after staging, even when blockers remain. Put the review on the card:
- Give every part a note with `import_review: {reason, material_status, alternatives}`. Use one line of
  reasoning for the process, stock and material, including any joining assumption. Set `material_status` to
  `suggested` or `confirmed`. List valid alternatives as `{maker, material, tradeoff}`. Gusset supplies measured
  dimensions, process, maker, material, matched stock, DFM and skipped checks from the staged build.
- Give `fix_options` as a top-level list of `{part, rule, label, what, why, refs, edits_geometry}`, each attached
  to the relevant part or assembly finding. Use the exact `blocker_message` when a rule fires more than once.
  Use IDs from DFM or assembly refs and describe one concrete action per option. Re-export requires a
  replacement STEP, and leave-as-is preserves the blocker and does not permit approval. Gusset offers verified
  local repairs alongside these options, with a preview.
- In chat use two or three lines pointing at the card. Do not repeat the measurements or options there.

On a `task_review` shortcut, call `task_review_choice` with the exact arguments. It stages a selected material or
verified repair, or returns a fix's scope. For the latter do only the chosen work. If `edits_geometry` is true,
the user authorized only that geometry edit. If you cannot make it, keep the source and explain the reason on the
card. Never substitute a simplified model. Recheck DFM and the assembly, then propose the same task again
with a note on the choice. Do not make unselected downstream fixes.

## 1. Plan

Restate the request to yourself as one task: a short title (under 60 characters, imperative, such as
"Fit a NEMA 23 to the motor bracket") and the parts it touches. If the request is ambiguous in a way
that changes the geometry, ask one short question before you change anything.

## 2. Stage the edits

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
- When a fix needs the user's decision (another maker or material, or a design change they did not ask for),
  propose a blocked card with the choices and wait for the user. Never change imported geometry unasked.
- If the assembly or anything with joints changed, run `check_assembly()`. Fix interference and
  unintended floating parts, and know the DOF.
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
  `{"part": "<part or component name, or 'assembly'>", "what": "<from -> to, with numbers>", "why": "<short reason>", "mark": "<letter of the user's mark it answers, if any>", "where": <optional location>}`.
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
  - When the user marked the view, give each change the letter of the mark it answers. A mark with
    no change is flagged as not addressed.
  - Assembly changes (a joint added, removed or changed, a fastener, a component added, removed or
    moved) get notes with `"part": "assembly"`. Name the joint or the component in `what` ("Turned
    shaft_spin 0 -> 90°", "Removed screw_2 and its fastener"): Gusset finds each assembly change, pins it
    in the whole-task diff with the number of the note that names it most plainly (the joint, then the
    screw or component it is about, then a part it touches), and flags one no note explains. Name the
    screws in the note about the screws, not only the part they go into.

Call it once per turn, after the checks. If you change anything after proposing, call it again:
Gusset re-proposes staged work when your turn ends and reuses your latest proposal notes if available.

## 5. Reply like a scratchpad note, then wait

The card already shows the pictures and numbers. Reply in two or three lines, especially for made STEP:

- what the task does, in one sentence;
- anything the user should look at closely, by its note number ("check ② - the wall is now 73 mm
  tall"), and any accepted warning;
- If blocked, point to the card options. Otherwise, say the user can approve or request changes.

Never apply, approve or reject a task yourself. There is no tool for it: only the user's click
applies one.

## When the user asks for changes

Their message starts with "Changes requested on task T-n" and lists their marks: a letter, the kind
(circle, arrow, stroke, pin), their note, and the faces under it with a 3D point.

1. Call `view_markup(task)` to see the picture they drew on, and `get_task(task)` for the last
   revision if you need it.
2. Treat each mark as a precise pointer. The faces listed under it are what they mean by "this" or
   "here". Use those references with `joint_frames`, `dfm` findings or the part code to find the
   feature.
3. Edit the same task (it is still open; do not start over), check again, and call `propose_task`
   again. Give each change the letter of the mark it answers, and mention any mark you chose not to
   follow and why.

## When the user marks the view without a task

A message with a `<gusset-markup>` block and no task is a new request pointing at the marked faces.
Handle it as in steps 1-5.

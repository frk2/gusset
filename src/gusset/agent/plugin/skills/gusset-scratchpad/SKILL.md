---
name: gusset-scratchpad
description: How a Gusset agent shows the user research, proposals, comparisons or anything else that fits nowhere else - its conversation's scratchpad, a 3D model beside a brief HTML page whose links move the camera. Use whenever you would otherwise describe options, a design idea, research findings or a comparison only in words, and before asking the user to choose between options.
---

# The scratchpad

Every agent conversation in Gusset has at most one **scratchpad**: the 3D model on the left of Gusset's centre and
your page on the right. `scratchpad(title, html, model, views, proposals)` writes it, and a new call replaces it.
The user opens it with **Show scratchpad** in your conversation; it never opens by itself. A task's scratchpad is
released when the user approves or rejects the task; the main agent's when it writes another or the user starts a
new chat. The user decides from what they see, so show it in the model, don't only describe it.

## When

- Options for the user to choose between (two hole sizes, a rib or a flange, three makers' prices).
- Research: what you found about a bought part, a maker or a load case, next to the part it is for.
- A proposal you are not staging yet, or a change you want to explain before you stage it.

Don't use it for what has its own place: a staged change is the task card (`propose_task`), a part's DFM fixes are
its part card (`show_part_options`), a bridge is `propose_bridge`.

## The model

Every scratchpad shows a model; pick the one the page is about with `model`:

- `"staged"`: your task's staged model (a task agent's default); `"project"`: the project as applied (the main
  agent's default).
- `{"diff": "<part>"}` or `{"diff": "T-n"}`: a part's diff, or a proposed task's whole diff.
- A **proposal's id**. A proposal is `{id, label, calls: [{tool, args}]}`: the tool calls that would make it
  (`new_part`, `edit_part`, `set_maker`, `set_material`, `add_component`, `place`, `add_joint`, `edit_joint`,
  `set_joint_value`, `fasten`, `remove`). Gusset runs them on a scratch copy of your model, never on the project or
  your task, and checks it as Approve would: each part it adds or changes is a made part with a process, maker and
  material (`PART = made(by=..., process=...(material=...))`) that builds without new DFM or assembly errors, and
  each part or component it adds is in the assembly and joined (a rigid joint says how it is held). Mocks are not
  proposals. A call that fails or a broken rule fails the whole `scratchpad` call with the reason: fix it and call
  again. Up to 4 proposals; the result gives each one's parts (process, maker, material, mass, DFM) and joins.
  Try uncertain code with `try_part` first. Put Gusset's measured numbers on the page, never "see the results":
  measure first (`try_part`, `dfm`), or call `scratchpad` again with the numbers its first result gave.

When the user picks a proposal, stage the same calls in your task (the main agent: `start_task` with them in the
brief) and propose it as usual.

## The page

Brief and visual, as a reviewer's sketch: a heading, two to five short lines or a small table, what you recommend
and why. Inline HTML, CSS and SVG (inline JavaScript works too, for a small chart); nothing loads from the network,
so inline any image as a `data:` URI. Under 1 MB. Keep numbers you measured with Gusset's tools (`dfm`, `regen`,
`maker_quote`, `bridge_context`), and say which are estimates.

**Link the model.** Define points of interest in `views` and link them from the text: clicking one glides the
camera there and highlights it.

- `{id, label, parts: [...]}`: parts, components or assembly instances; or `refs: [{component, topology:
  face|edge|body, index}]` (as `get_selection` gives them); or `point: [x, y, z]` with `size` (mm, world
  coordinates).
- `direction`: `iso`, `front`, `back`, `top`, `bottom`, `left`, `right` or `[dx, dy, dz]` toward the eye.
- `model`: the model the view is in (a proposal's id, `staged` or `project`); the link switches to it first.
- `highlight: false` moves the camera without highlighting.

Link with `<a href="gusset:view/<id>">the bend line</a>`, and to a whole model with
`<a href="gusset:model/<id>">option B</a>`. Every `gusset:` link must name a view or model you defined; other
links open nothing.

Then tell the user in one line what is in the scratchpad, such as "I compared a rib and a return flange in the
scratchpad; I'd pick B."

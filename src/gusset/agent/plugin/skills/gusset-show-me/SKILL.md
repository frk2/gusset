---
name: gusset-show-me
description: How a Gusset agent shows the user what it staged or found - a task's Diff (its staged changes shown as a diff in the viewport) and the Show me's that explain it with text and measured dimensions on the real geometry. Use whenever you would otherwise describe a change, an option, research findings or a comparison only in words, and before asking the user to choose.
---

# Show me's and the Diff

Every agent conversation in Gusset can show the user its work in the viewport.

- **A task agent's Diff is what it staged.** Gusset shows your task's staged model as a diff against the
  project: **green** added, **red** removed, **orange** changed or moved, each change numbered in a list beside
  the viewport. It updates as you stage with your ordinary tools (`new_part`, `edit_part`, `place`, `add_joint`...),
  before you propose and after. Stage anything that helps you show an idea: a mock, a part that is not joined yet,
  an option you want the user to see. Approve still holds the task to Gusset's rules, so tidy it before you
  propose.
- **The main agent's Show me's are on the project as applied.** The main agent never stages: it points at things
  for research or questions, and anything to change is a task.

`show_me(title, views)` gives your conversation a title and your **Show me's**, and a new call replaces them. The
user opens a task's Diff with **Diff** on its conversation's review bar, the main agent's Show me's with **Show ›**
on the "Show me's updated" card in your conversation; neither opens by itself. Approve or Reject releases a task's;
the main agent's go when it writes others or the user starts a new chat.

## Show me's

Give the design reason when staging each change. Repeat it across the whole group.
A view is optional for a task that only needs its reason and measured changes. Use it to illustrate
something extra, such as a clearance. Use one view per assembly group. Give its shared intent as the label and list the members in `parts`.
A task view naming one member also frames the rest of its group. Keep unrelated jobs in separate views.

A Show me is a point of interest that explains one thing. Each one is a blue **Show me** pill in your conversation
and in the list beside the viewport. A click flies the camera in to it as to one change of a diff (close, iso to a
face of what it names; Gusset picks the view), turns the parts in its way see-through (a staged change keeps its
green, red or orange), draws the faces and edges it names on top of everything, and puts its notes and dimensions
on the geometry until Esc. Never ask the user to look for something: give a Show me.

```json
{"id": "rib", "label": "Why a rib", "text": "The 3 mm rib cuts the plate's deflection 4x for +38 g.",
 "parts": ["bracket"],
 "refs": [{"component": "bracket", "topology": "face", "index": 14}],
 "notes": [{"text": "Welded along this face (6 mm fillet)", "at": {"component": "bracket", "topology": "face", "index": 14}}],
 "dimensions": [{"between": [{"component": "bracket", "topology": "face", "index": 3},
                             {"component": "bracket", "topology": "face", "index": 9}], "label": "rib height"},
                {"of": {"component": "bracket", "topology": "edge", "index": 22}}]}
```

- What it is about: `parts` (parts, components or assembly instances), `refs` (`{component, topology:
  face|edge|body, index}`, as `get_selection` gives them), or `point: [x, y, z]` with `size` (mm, world
  coordinates). Everything a note or dimension names stays solid too.
- `text`: one or two sentences, shown in the list when the Show me is open.
- `notes`: up to 6 `{text, at}` balloons with a leader to `at` (a ref or a point). Short: a few words each.
- `dimensions`: up to 6. **Gusset measures every one; you never write the number.** `{"between": [a, b]}` is the
  shortest distance between two refs or points; `{"of": ref}` is a circular edge's or a cylinder's diameter, or a
  straight edge's length. Add a `label` ("clearance", "rib height") when it helps. The result gives each
  measured value: use those numbers in your reply.
- Up to 24 Show me's. A ref that is not in the model, or a dimension Gusset cannot measure, fails the call with
  the reason: fix it and call again.

The staged changes in the list are Show me's of their own: each one frames its change and writes its note (your
`propose_task` note, else Gusset's measurement) beside it. Add your own for the why: the load path, a clearance,
the option you did not pick.

## Options

To compare options, stage the one you recommend and explain the others with Show me's and the numbers that
decide (`try_part` checks an option's code without staging it). When the user picks another, stage that instead.
A part's DFM fixes are its part card (`show_part_options`), a bridge is `propose_bridge`.

## Your reply

In your final reply of the turn, explain what you show briefly, as a reviewer's note: what you staged, the
numbers that decide it (Gusset's measured ones: the dimensions above, `dfm`, `regen`, `maker_quote`,
`bridge_context`; say which are estimates), what you recommend and why. Link each Show me where you talk about it:
`[why a rib](gusset:view/rib)` shows as a pill. Every link must name a Show me you defined.

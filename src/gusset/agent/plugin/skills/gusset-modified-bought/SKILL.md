---
name: gusset-modified-bought
description: How to make a modified bought part in Gusset - a catalog or vendor part a maker then machines or turns to fit (cut to length, drilled, tapped, a flat milled, turned down). Load it only after the user allowed modifying that bought part (their Allow on ask_modify_bought's card, or their Modify… request). Never the default: it costs a purchase plus a machining job, and changing the made parts always comes first.
---

# Modified bought parts

A modified bought part is a bought component (a T-slot rail, a shaft, a catalog bracket) that a maker then machines
or turns to fit. It costs **a purchase plus a machining job**, and the bought part often has to be shipped to the
maker first. So it is the **last resort**, and **only the user chooses it**.

For ordinary hardware replacements follow the group instructions in `gusset:gusset-task`. Collect the
whole stack with `collect_group`, then use `place_group` with one direction per instance. A vendor swap
alone needs no machining. The permission rules below still apply to any modification.

## Never by default

1. **Change the made parts first.** A bracket, adapter, spacer, clamp or plate you design can almost always take the
   hole, the cut or the flat instead. Another catalog size (a shorter rail, a longer shaft, a different bearing) is
   next. Modifying a bought part is the answer only when none of these can do it.
2. **Ask before you modify.** When nothing else works, call
   `ask_modify_bought(component, changes=[...], why="...", tried=[...], process="machined"|"turned", maker=...)`:
   what the maker would do (one change per item, in words a machinist reads), why no made part can, and what you
   tried. Gusset shows the user a card with **Find another way** and **Allow: modify it**. End your turn with one
   line saying what you asked. Do not propose the task while the question is open.
3. **Their click is your next message.** Allowed: make it (below). Find another way: keep the bought part as it is
   and change the made parts, or ask the user what they want.
4. The user can also choose it themselves: **Modify…** on a bought part's process panel sends you "Modify the
   bought part <component> (...): <what>" and allows it in that task. Do what they asked; do not ask again.

Gusset refuses `modify_bought`, `new_part` and `edit_part` on a file that modifies a bought component the user has
not allowed in this task. Never work around it (no copy of the bought part as a made part, no STEP of it imported as
a made part, no mock in its place): that is the same purchase and machining job without the user's yes.

## Making it

```python
from build123d import *
from gusset import Machined, modified

PART = modified("rail_2020x300", by="homegrown", process=Machined(material="6061-T6"),
                changes=["Two Ø5.5 holes through, 40 mm and 260 mm from the end", "Cut to 290 mm"],
                why="the motor plate must bolt through the rail; a clamp bracket hits the carriage")


def machine(rail):                 # the bought part's solid, in the component's own coordinates
    holes = [Pos(0, 0, z) * Rot(0, 90, 0) * Cylinder(2.75, 40) for z in (40, 260)]
    end = Pos(0, 0, 295) * Box(40, 40, 10)
    return rail - holes - end      # material removed only


result = PART.builder(modify=machine, setups=["+Z", "-Z", "+X"]).part()   # +X reaches the holes
FRAMES = {"end_b": Plane(origin=(0, 0, 290), z_dir=(0, 0, 1))}   # only frames the cuts moved
```

Then `modify_bought(component, name, code)` writes `parts/<name>.py` and makes every instance of the component an
instance of the new part (`instances=[...]` for only some), as one undoable step.

- `process` is `Machined(...)` (cut, drill, tap, mill) or `Turned(...)` (turn down, groove, bore; `bar_diameter` is
  the bought part's diameter). The material is the bought part's: a 2020 rail is 6063-T5 or 6061-T6, a shaft its
  steel. Pick the maker as for any made part (`compare_makers(process=..., material=...)`); Homegrown when the user
  has a shop.
- A machined part's `setups` (default `["+Z", "-Z"]`, in the component's coordinates) name the directions the
  maker works from: add the one that reaches each change, or DFM says the tool cannot reach it.
- `changes` lists every change, one per item. Gusset measures each against the bought solid and shows both on the
  part's panel; a change it measures that the list does not name is flagged "not in the list": add it.
- `why` says in one sentence why no made part could do it. The panel shows it.
- **Only remove material.** Material added is an error: a tab, a boss or a weld is a separate made part.
- **Frames carry over.** The part has the component's frames and datums, so joints on frames hold. A cut that moves
  a face a frame sits on (an end cut to length) needs that frame again in `FRAMES`, which overrides the
  component's. Joints on the instance's faces or edges come back as `check_joints`: check them with `joint_frames`.
- **DFM checks only the faces the changes made.** The bought part's own shape (a T-slot's sharp corners, its
  centre bore) is the vendor's, not the maker's job. Fix every error on the changes before you propose.
- The bought component stays in `components/` unchanged: it is the stock. The BOM lists it as "buy first", shipped
  to the maker, and the modified part under its maker.

## On the part's card and in your reply

Say in one or two sentences what you tried with the made parts and why they could not do it, what the maker does to
the bought part, and that it costs a purchase plus a machining job.

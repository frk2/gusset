---
name: gusset-casting
description: How to design, import and check an investment-cast part in Gusset - Cast(material), its builder, the casting DFM rules and limits, Digital Metal's alloys and envelope, and when casting is the right process. Use before writing, editing or importing any part with process=Cast(...), and when you weigh casting against machining, sheet metal or printing for a metal part.
---

# Investment-cast parts

`Cast(material)` is investment casting: metal poured into a ceramic shell built around a 3D-printed pattern. It
needs no draft and no parting line, so a cast part can be any 3D shape. The maker scales the pattern for the
alloy's shrink and cuts off the gates: **draw the part at its finished size.**

## When to cast

- Cast a complex 3D metal part (a knuckle, clevis, manifold, housing, organic bracket) where machining would
  waste most of the block or need many setups, from 1 to a few hundred pieces. There is no tooling charge.
- A flat or bent part is cheaper as sheet metal, a prismatic block with pockets as machined, a shaft as
  turned, and a plastic part as printed. Say why you chose casting in one sentence.

## Maker: Digital Metal (`digitalmetal`)

Investment casting in San Francisco and Austin, US. Instant quotes on its site, from one piece, typically 5-7
business days. Gusset's limits (from its public pages, `makers.toml`):

- Alloys (Gusset names): `A356` (aluminum), `316 stainless` (316L), `304 stainless`, `17-4 PH stainless`,
  `4140 steel`. Its pages disagree on which it offers today. Its quote page decides, so mention it when the
  user picks one other than A356 or 316L.
- Envelope 300 x 195 x 290 mm; longest side at least 30 mm; length at most 8 x width.
- Walls 2-8 mm; internal fillets at least R0.8; through holes cast from 3 mm (1.5-3 mm is unreliable, below
  1.5 mm drilled); blind holes at most 2 x their width deep (1.5 x recommended); no sealed voids (a hollow
  needs two drain holes of at least Ø6 mm).
- As cast: ±0.1 mm per 10 mm, Ra 3.2 µm, 1.5-2.5 % shrink allowed for on the pattern. It also offers
  post-machining, heat treatment, bead blast, polishing, powder coat, plating and passivation.

## Building it

```python
from build123d import *
from gusset import made, Cast
PART = made(by="digitalmetal", process=Cast(material="A356"))
with BuildPart() as body:         # any build123d solid, at its finished size
    Box(60, 40, 5, align=(Align.CENTER, Align.CENTER, Align.MIN))
    with Locations((0, 0, 5)):
        Cylinder(9, 12, align=(Align.CENTER, Align.CENTER, Align.MIN))
    fillet(body.edges().filter_by(GeomType.CIRCLE).group_by(Axis.Z)[0], 2)  # internal corners R >= 0.8
    fillet(body.edges().filter_by(Axis.Z), 4)
    Hole(4)                       # Ø8 bore, 5 mm walls; reamed after casting for a fit
    with Locations((-22, -12), (22, 12), (-22, 12), (22, -12)):
        Hole(2.75)                # Ø5.5 clearance holes cast (>= 3 mm)
c = PART.builder()
c.solid(body.part)
result = c.part()
```

- `c.solid(shape)` takes any build123d Part, Solid or BuildPart. That is the whole builder; exports: `step`.
- Fillet internal corners as you model: fillet each concave edge right after the feature that makes it (a
  fillet often fails once later features cut across the edge). Keep walls even and core out thick bosses.
- Bores, fits and threads are reamed, drilled or tapped after casting. Model them at their finished size,
  and say in the part's docstring which features are machined.
- A STEP file: `result = PART.imported("housing.step").part()` (the part at its finished size). Every
  casting rule runs on the file's geometry.

## DFM rules

- cast.min_wall (error): walls are at least the maker's minimum (Digital Metal 2 mm), or the metal does not
  fill them.
- cast.max_wall (warning): no section is thicker than the maker's maximum wall (Digital Metal 8 mm). A thick
  section shrinks and leaves porosity: core it out or blend it into thinner walls.
- cast.fillet (error): internal corners have a fillet of at least the maker's minimum radius (Digital Metal
  0.8 mm). A sharp internal corner cracks or tears as the metal cools.
- cast.hole (error): through holes are at least the width cast reliably (3 mm; a narrower one warns and is
  drilled after casting), and blind holes are at most 2 x their width deep (a warning above 1.5 x).
- cast.enclosed_void (error): the part has no void sealed inside it, because the shell and core cannot be
  removed from one.
- cast.aspect (warning): the part's length is at most 8 x its width; a long thin casting warps.
- cast.tolerance (info): how the part's holes come out as cast (±0.1 mm per 10 mm, Ra 3.2 µm, the shrink the
  maker allows for). Ream bores and fits and tap threads after casting.

Fix errors before you propose the part. Report a warning to the user with the trade-off it names.

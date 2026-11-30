"""Sheet metal that breaks the bend and hole rules.

Fires: sheet.gauge (1.85 mm is between the 0.063" and 0.080" gauges), sheet.bend_radius
(r 0.5 < 1.85), sheet.bend_relief (a narrow flange without relief), sheet.flange_length (6 mm
flange), sheet.hole_to_bend, sheet.hole_to_edge, sheet.hole_diameter (Ø1 in 1.85 mm sheet),
sheet.pem (a CLS-M6-2 needs 2.3 mm sheet and 8.6 mm to the edge; an unknown part number),
sheet.flat_pattern (info).
"""

from build123d import *
from gusset import SheetMetal, made

PART = made(by="oshcut", process=SheetMetal(material="5052-H32", thickness=1.85, bend_radius=2.0))

sm = PART.builder()
base = sm.base_flange(Rectangle(80, 50))
tight = sm.edge_flange(base, "+x", length=20, inside_radius=0.5)  # radius below the minimum
narrow = sm.edge_flange(base, "-x", length=20, width=24, relief="none")  # ends inside the sheet, no relief
stub = sm.edge_flange(base, "+y", length=6, width=40)  # too short for the press brake
sm.hole(5.5, at=(33, 0), on=base)  # about 1 mm from the +x bend line (needs 4.6)
sm.hole(4, at=(0, -22.5), on=base)  # 0.5 mm from the -y edge
sm.hole(1.0, at=(0, 0), on=base)  # smaller than the thickness
sm.pem("CLS-M6-2", at=(-30, -19), on=base)  # needs 2.3 mm sheet; 6 mm from the edge (needs 8.6)
sm.pem("CLS-M9-9", at=(15, 10), on=base)  # not in pem.toml
sm.hole(4.5, at=(0, 12), on=tight)  # fine

result = sm.part()

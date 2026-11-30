"""A machined-looking plate passed off as sheet metal.

Fires: sheet.uniform_thickness (a 3 mm boss on 2 mm sheet), common.material (titanium is not
in the material data).
"""

from build123d import *
from gusset import SheetMetal, made

PART = made(by="oshcut", process=SheetMetal(material="Titanium Gr2", thickness=2.0, bend_radius=2.0))

plate = Box(60, 40, 2, align=(Align.CENTER, Align.CENTER, Align.MIN))
plate += Pos(0, 0, 2) * Box(16, 16, 1, align=(Align.CENTER, Align.CENTER, Align.MIN))

sm = PART.builder()
base = sm.base_flange(plate)  # a 3D plate: DFM measures its thickness
sm.edge_flange(base, "+x", length=20)

result = sm.part()

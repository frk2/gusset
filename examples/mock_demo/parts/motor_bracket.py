"""NEMA 17 motor bracket: the base bolts to the 2020 rail with two M5 screws, the wall carries the
motor on its pilot hole and four M3 screws."""

from build123d import *
from gusset import SheetMetal, made

PART = made(
    by="oshcut", process=SheetMetal(material="5052-H32", thickness=2.0),
    description="NEMA 17 bracket on a 2020 rail, one 90 degree bend",
)

W, BASE, HEIGHT = 50, 40, 56
AXIS = 30  # motor axis above the base's underside

sm = PART.builder()
base = sm.base_flange(Rectangle(BASE, W, align=(Align.MIN, Align.CENTER)))  # +X from the bend
wall = sm.edge_flange(base, "-x", length=HEIGHT)  # up at x = 0, outside face at x = 0
sm.hole(5.5, at=[(12, 0), (30, 0)], on=base)  # M5 clearance over the rail's slot
sm.hole(22.5, at=(0, AXIS), on=wall)  # NEMA 17 pilot (22 mm boss)
sm.hole(3.4, at=[(-15.5, AXIS - 15.5), (15.5, AXIS - 15.5), (-15.5, AXIS + 15.5), (15.5, AXIS + 15.5)], on=wall)

result = sm.part()

# the base's underside, where it sits on the rail
FRAMES = {"foot": Plane(origin=(0, 0, 0), x_dir=(1, 0, 0), z_dir=(0, 0, -1))}

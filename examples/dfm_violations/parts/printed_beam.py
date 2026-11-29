"""A long printed beam that breaks the printing rules.

Fires: printed.overhang (a 70 degree underside), printed.min_wall (a 0.5 mm fin),
printed.bridge (a 16 mm tunnel roof), printed.build_volume (300 mm on a 250 mm bed),
printed.hole_compensation (vertical holes).
"""

from build123d import *
from gusset import Printed, made

PART = made(process=Printed(material="PETG", technology="FDM", layer_height=0.2, infill=0.3))

with BuildPart() as beam:
    Box(300, 24, 20, align=(Align.CENTER, Align.CENTER, Align.MIN))
    Box(280, 16, 12, align=(Align.CENTER, Align.CENTER, Align.MIN), mode=Mode.SUBTRACT)  # tunnel, 16 mm roof
    with Locations((0, 0, 20)):
        Box(20, 0.5, 10, align=(Align.CENTER, Align.CENTER, Align.MIN))  # a 0.5 mm fin
    with BuildSketch(Plane.YZ.offset(120)) as wedge:  # a ledge whose underside is 70 deg from vertical
        Polygon((12, 14), (12, 20), (30, 20), align=None)
    extrude(amount=20)
    with Locations((-120, 0, 12), (120, 0, 12)):
        Cylinder(2.5, 8, align=(Align.CENTER, Align.CENTER, Align.MIN), mode=Mode.SUBTRACT)

p = PART.builder()
p.solid(beam.part)
p.orient("+Z")
p.settings(supports=False, printer="generic_fdm")

result = p.part()

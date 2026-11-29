"""Printed knob that presses onto the 8 mm shaft end."""

from build123d import *
from gusset import Printed, made

PART = made(process=Printed(material="PETG", technology="FDM", layer_height=0.2, infill=0.4))

with BuildPart() as knob:
    Cylinder(15, 12, align=(Align.CENTER, Align.CENTER, Align.MIN))
    fillet(knob.edges().group_by(Axis.Z)[-1], radius=3)
    Cylinder(4.1, 10, align=(Align.CENTER, Align.CENTER, Align.MIN), mode=Mode.SUBTRACT)
    with PolarLocations(15, 12):
        Cylinder(1.5, 12, align=(Align.CENTER, Align.CENTER, Align.MIN), mode=Mode.SUBTRACT)

p = PART.builder()
p.solid(knob.part)
p.orient("+Z")  # printed flat face down, the shaft bore opening on the bed
p.settings(supports=False, printer="generic_fdm")

result = p.part()

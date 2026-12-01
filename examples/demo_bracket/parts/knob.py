"""Printed knob on the 8 mm shaft end, clamped by an M3 set screw on the shaft's D-flat."""

from build123d import *
from gusset import Printed, made

PART = made(by="homegrown", process=Printed(material="PETG", technology="FDM", layer_height=0.2, infill=0.4))

with BuildPart() as knob:
    Cylinder(15, 12, align=(Align.CENTER, Align.CENTER, Align.MIN))
    fillet(knob.edges().group_by(Axis.Z)[-1], radius=3)
    Cylinder(4.1, 10, align=(Align.CENTER, Align.CENTER, Align.MIN), mode=Mode.SUBTRACT)
    with PolarLocations(15, 12):
        Cylinder(1.5, 12, align=(Align.CENTER, Align.CENTER, Align.MIN), mode=Mode.SUBTRACT)
    with Locations(Location((0, 0, 5), (0, 90, 0))):  # the set screw's hole along +X: M3 tap drill, self-tapped
        Cylinder(1.25, 16, align=(Align.CENTER, Align.CENTER, Align.MIN), mode=Mode.SUBTRACT)

p = PART.builder()
p.solid(knob.part)
p.orient("+Z")  # printed flat face down, the shaft bore opening on the bed
p.settings(supports=False)

result = p.part()

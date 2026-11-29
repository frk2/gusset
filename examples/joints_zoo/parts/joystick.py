"""Joystick: an 16 mm ball on a 6 mm stick, printed with supports under the ball."""

from build123d import *
from gusset import Printed, made

PART = made(process=Printed(material="PETG", technology="FDM", layer_height=0.2, infill=0.4))

with BuildPart() as stick:
    Sphere(8)
    Cylinder(3, 40, align=(Align.CENTER, Align.CENTER, Align.MIN))

p = PART.builder()
p.solid(stick.part)
p.orient("+Z")
p.settings(supports=True, printer="generic_fdm")

result = p.part()

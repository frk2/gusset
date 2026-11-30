"""A lever that swings +-40 degrees on a pivot in the base plate, beside the bearing."""

from build123d import *
from gusset import Printed, made

PART = made(by="homegrown", process=Printed(material="PETG", technology="FDM"), description="Lever, 30 mm between centres")

ARM, WIDTH, T = 30, 12, 5

with BuildPart() as body:  # the pivot hole on the origin, the arm along +X
    Box(ARM, WIDTH, T, align=(Align.MIN, Align.CENTER, Align.MIN))
    for x in (0, ARM):
        with Locations((x, 0, 0)):
            Cylinder(WIDTH / 2, T, align=(Align.CENTER, Align.CENTER, Align.MIN))
    Hole(2.75)  # pivot, M5 clearance

p = PART.builder()
p.solid(body.part)
p.orient("+Z")
p.settings(supports=False)

result = p.part()

"""Investment-cast clevis for a pivot pin: two 5 mm ears 22 mm apart on a 5 mm foot, every internal corner filleted.

Cast rather than machined: the U shape would waste most of a 50 x 32 x 30 block. A356 aluminum from
Digital Metal (from one piece, no tooling). The Ø8 pin bore and the Ø5.5 screw holes are cast and the pin
bore is reamed after casting for its fit.
"""

from build123d import *
from gusset import Cast, made

PART = made(by="digitalmetal", process=Cast(material="A356"))

with BuildPart() as clevis:
    Box(50, 32, 5, align=(Align.CENTER, Align.CENTER, Align.MIN))  # the foot
    with Locations((0, -13.5, 5), (0, 13.5, 5)):
        Box(50, 5, 25, align=(Align.CENTER, Align.CENTER, Align.MIN))  # the ears, flush with the foot
    inner = clevis.edges().filter_by(Axis.X).filter_by_position(Axis.Z, 5, 5).filter_by_position(Axis.Y, -11.5, 11.5)
    fillet(inner, 2)  # the ears into the foot: R2 internal corners
    sides = clevis.edges().filter_by(Axis.Z).group_by(Axis.Y)
    fillet(sides[0] + sides[-1], 3)  # the four outside corners
    with Locations(Location((0, 0, 21), (90, 0, 0))):
        Cylinder(4, 40, mode=Mode.SUBTRACT)  # Ø8 pin bore through both ears
    with Locations((-19, 0), (19, 0)):
        Hole(2.75)  # Ø5.5 holes for M5 screws

c = PART.builder()
c.solid(clevis.part)

result = c.part()

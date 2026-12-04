"""A long investment-cast lever that breaks the casting rules (Digital Metal's limits).

Fires: cast.min_wall (a 1.5 mm fin), cast.max_wall (a solid 16 mm boss), cast.fillet (the boss and fin
meet the bar in sharp corners), cast.hole (a Ø2 hole, and a blind Ø3 hole 8 mm deep), cast.enclosed_void (a
pocket sealed inside the boss), cast.aspect (250 mm long, 28 mm wide), cast.tolerance (its holes).
"""

from build123d import *
from gusset import Cast, made

PART = made(by="digitalmetal", process=Cast(material="A356"))

with BuildPart() as lever:
    Box(250, 28, 4, align=(Align.CENTER, Align.CENTER, Align.MIN))
    with Locations((100, 0, 4)):
        Box(16, 16, 16, align=(Align.CENTER, Align.CENTER, Align.MIN))  # a solid boss, too thick to feed
    with Locations((-60, 0, 4)):
        Box(40, 1.5, 8, align=(Align.CENTER, Align.CENTER, Align.MIN))  # a 1.5 mm fin
    with Locations((100, 0, 7)):
        Box(6, 6, 4, align=(Align.CENTER, Align.CENTER, Align.MIN), mode=Mode.SUBTRACT)  # sealed inside the boss
    with Locations((-110, 0, 0)):
        Cylinder(1, 4, align=(Align.CENTER, Align.CENTER, Align.MIN), mode=Mode.SUBTRACT)  # Ø2 through
    with Locations((100, 5, 12)):
        Cylinder(1.5, 8, align=(Align.CENTER, Align.CENTER, Align.MIN), mode=Mode.SUBTRACT)  # Ø3, 8 deep, blind

c = PART.builder()
c.solid(lever.part)

result = c.part()

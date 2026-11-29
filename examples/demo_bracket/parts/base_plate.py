"""Base plate: carries the bearing and bolts down with four M5 screws."""

from build123d import *
from gusset import Machined, made

PART = made(
    process=Machined(material="6061-T6", stock=(85, 65, 10), axes=3, min_tool_diameter=6),
    description="Base plate with a bearing pocket",
)

L, W, T = 80, 60, 8
BEARING_OD, BEARING_W = 26, 8

with BuildPart() as plate:
    Box(L, W, T, align=(Align.CENTER, Align.CENTER, Align.MIN))
    with Locations((0, 0, T)):
        # bearing pocket from the top, with a through hole for the shaft
        Cylinder(BEARING_OD / 2, 6, align=(Align.CENTER, Align.CENTER, Align.MAX), mode=Mode.SUBTRACT)
    Cylinder(7, T, align=(Align.CENTER, Align.CENTER, Align.MIN), mode=Mode.SUBTRACT)
    with Locations(*[(x, y) for x in (-30, 30) for y in (-20, 20)]):
        Cylinder(2.75, T, align=(Align.CENTER, Align.CENTER, Align.MIN), mode=Mode.SUBTRACT)
    fillet(plate.edges().filter_by(Axis.Z).group_by(Axis.X)[0] + plate.edges().filter_by(Axis.Z).group_by(Axis.X)[-1], radius=4)

result = plate.part

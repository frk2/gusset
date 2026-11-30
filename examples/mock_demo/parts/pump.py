"""A gear pump the stepper drives through the coupler. Its vendor is not chosen yet, so it is a
mock: an envelope with its real interfaces (the 8 mm shaft, two M4 feet on the rail's slot, the
inlet and outlet ports), placed from its attach points."""

from build123d import *
from gusset import mock

PART = mock(
    "Gear pump, about 52 x 40 x 54 mm on two M4 feet, 8 mm drive shaft, two 1/4 in ports; vendor not chosen",
    becomes="bought",
    mass=0.35,
)

AXIS_Z = 30.0  # shaft axis above the feet's underside
SHAFT_TIP = -43.5  # where the shaft ends, 12 mm inside the coupler's 8 mm bore
ENGAGE = 12.0  # how far the shaft goes into the coupler

feet = Box(52, 40, 4, align=(Align.CENTER, Align.CENTER, Align.MIN))
body = Pos(0, 0, 4) * Box(36, 40, 46, align=(Align.CENTER, Align.CENTER, Align.MIN))
boss = Pos(-18, 0, AXIS_Z) * Rot(0, -90, 0) * Cylinder(11, 3, align=(Align.CENTER, Align.CENTER, Align.MIN))
shaft = Pos(-21, 0, AXIS_Z) * Rot(0, -90, 0) * Cylinder(4, -SHAFT_TIP - 21, align=(Align.CENTER, Align.CENTER, Align.MIN))
ports = [Pos(0, y, 50) * Cylinder(6, 8, align=(Align.CENTER, Align.CENTER, Align.MIN)) for y in (-10, 10)]
pump = feet + body + boss + shaft + ports
pump -= [Pos(x, 0, 0) * Cylinder(2.25, 4, align=(Align.CENTER, Align.CENTER, Align.MIN)) for x in (-22, 22)]

result = pump

# attach points: the feet's underside on the rail, and the shaft where it enters the coupler
# (z along the shaft toward its tip, like the coupler's bore_b)
FRAMES = {
    "mount": Plane(origin=(0, 0, 0), x_dir=(1, 0, 0), z_dir=(0, 0, -1)),
    "shaft": Axis((SHAFT_TIP + ENGAGE, 0, AXIS_Z), (-1, 0, 0)),
}

"""Base plate carrying one mechanism per joint type. Its named frames (FRAMES) are where the
hinge, the rail and the ball socket sit."""

from build123d import *
from gusset import Machined, made

PART = made(by="jlccnc", process=Machined(material="6061-T6", stock=(165, 105, 12), min_tool_diameter=6),
            description="Base plate with a plunger bore and named joint frames")

m = PART.builder()
m.stock()
top = m.setup("top", "+Z")
top.face(depth=2)  # 10 mm plate
top.profile(Rectangle(160, 100), corner_radius=5)
top.drill(10, through=True, at=(30, -25))  # the plunger's bore

result = m.part()

FRAMES = {
    "hinge": Axis((-55, 25, 10), (0, 0, 1)),  # the arm turns about this
    "rail": Axis((-60, -30, 10), (1, 0, 0)),  # the slider runs along +X from here
    "socket": Location((40, 30, 18)),  # the joystick ball's centre, 8 mm above the top face
}

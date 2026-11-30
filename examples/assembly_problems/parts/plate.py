"""Plate with a hinge for the arm and a post in the arm's way."""

from build123d import *
from gusset import Machined, made

PART = made(by="jlccnc", process=Machined(material="6061-T6", stock=(125, 85, 12), min_tool_diameter=6))

m = PART.builder()
m.stock()
top = m.setup("top", "+Z")
top.face(depth=2)
top.profile(Rectangle(120, 80), corner_radius=5)

result = m.part()

FRAMES = {
    "hinge": Axis((-30, 0, 10), (0, 0, 1)),
    "post_seat": Location((-30, 32, 10)),  # 32 mm from the hinge: inside the arm's swing
    "block_seat": Location((30, -20, 10)),
}

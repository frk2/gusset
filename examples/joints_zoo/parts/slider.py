"""Slider block that runs along the base's rail."""

from build123d import *
from gusset import Machined, made

PART = made(by="jlccnc", process=Machined(material="Delrin", stock=(22, 22, 16), min_tool_diameter=6))

m = PART.builder()
m.stock()
top = m.setup("top", "+Z")
top.face(depth=1)
top.profile(Rectangle(20, 20), corner_radius=3)

result = m.part()

FRAMES = {"carriage": Axis((0, 0, 0), (1, 0, 0))}  # bottom centre, running along +X

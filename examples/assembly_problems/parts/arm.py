"""Hinged arm: a 50 x 10 x 5 bar with a pivot hole at one end."""

from build123d import *
from gusset import Machined, made

PART = made(by="jlccnc", process=Machined(material="6061-T6", stock=(52, 12, 6), min_tool_diameter=3))

m = PART.builder()
m.stock()
top = m.setup("top", "+Z")
top.face(depth=1)
top.profile(Rectangle(50, 10), corner_radius=2)
top.drill(6, through=True, at=(-20, 0))  # pivot

result = m.part()

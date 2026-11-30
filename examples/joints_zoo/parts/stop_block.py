"""Stop block welded flat on the base (the rigid joint, welded along one bottom edge)."""

from build123d import *
from gusset import Machined, made

PART = made(by="jlccnc", process=Machined(material="6061-T6", stock=(22, 12, 11), min_tool_diameter=6))

m = PART.builder()
m.stock()
top = m.setup("top", "+Z")
top.face(depth=1)
top.profile(Rectangle(20, 10), corner_radius=3)

result = m.part()

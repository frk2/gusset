"""A housing for a press-fit bushing: its Ø10 seat reamed to H7 after machining (a second operation)."""

from build123d import *
from gusset import Machined, made

PART = made(by="jlccnc", process=Machined(material="6061-T6", stock=(30, 30, 12), min_tool_diameter=6))

m = PART.builder()
m.stock()
top = m.setup("top", "+Z")
top.ream(10, "H7", through=True)  # drilled Ø9.8, reamed to Ø10 H7 (Homegrown)

result = m.part()

FRAMES = {"seat": Location((0, 0, result.bounding_box().max.Z))}  # the seat's mouth on the top face

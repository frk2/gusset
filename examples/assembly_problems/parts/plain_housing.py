"""A housing for a press-fit bushing whose Ø10 seat is only milled: the maker's general tolerance cannot hold H7."""

from build123d import *
from gusset import Machined, made

PART = made(by="jlccnc", process=Machined(material="6061-T6", stock=(30, 30, 12), min_tool_diameter=6))

m = PART.builder()
m.stock()
top = m.setup("top", "+Z")
top.bore(10, through=True)

result = m.part()

FRAMES = {"seat": Location((0, 0, result.bounding_box().max.Z))}  # the seat's mouth on the top face

"""A block that breaks the milling rules.

Fires: machined.internal_radius (r1 pocket corners with a Ø6 smallest tool, a sharp square
pocket, a Ø4 bore), machined.reach (an enclosed slot no setup can reach), machined.min_wall
(0.5 mm wall), machined.min_floor (0.4 mm floor), machined.depth_ratio (a 26 mm deep pocket
cut with a Ø6 tool), machined.tap (wrong tap drill, blind drill too shallow), machined.drill_size
(Ø5.37), tolerance.maker (a Ø8 H7 bore: JLCCNC holds ±0.02 at best), second_op.maker (a ream by OSH Cut, which
does not ream).
"""

from build123d import *
from gusset import Machined, made

PART = made(by="jlccnc", process=Machined(material="6061-T6", stock=(90, 60, 30), min_tool_diameter=6))

m = PART.builder()
m.stock()
top = m.setup("top", "+Z")
top.pocket(Rectangle(24, 16), depth=29.6, at=(-22, 0), corner_radius=1)  # thin floor, small corners
top.pocket(Rectangle(10, 10), depth=10, at=(39.5, 0), corner_radius=0)  # sharp corners, 0.5 mm wall
top.pocket(Rectangle(12, 12), depth=26, at=(10, -15), corner_radius=3)  # 26 / 6 = 4.3 x D
top.bore(4, depth=5, at=(10, 20))  # smaller than the smallest end mill
top.tap("M5", depth=10, at=(25, 20), drill_diameter=4.5, drill_depth=11)  # wrong drill, too shallow
top.drill(5.37, depth=12, at=(-5, 22))  # not a standard drill
top.bore(8, depth=10, at=(-38, -22), tol="H7")  # tighter than JLCCNC holds: ream it
top.ream(6, "H7", depth=10, at=(28, -22), by="oshcut")  # OSH Cut does not ream
top.cut(Pos(10, 12, 12) * Box(14, 4, 3), note="enclosed slot")  # nothing can reach it

result = m.part()

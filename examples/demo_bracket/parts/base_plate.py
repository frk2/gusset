"""Base plate: carries the bearing, bolts down with two M5 screws and takes the bracket's two M5
screws in tapped holes."""

from build123d import *
from gusset import Machined, made

PART = made(
    by="jlccnc", process=Machined(material="6061-T6", stock=(85, 65, 10), axes=3, min_tool_diameter=6),
    description="Base plate with a bearing pocket",
)

L, W, T = 80, 60, 8
BEARING_OD, BEARING_W = 26, 8

m = PART.builder()
m.stock()  # 85 x 65 x 10 block, centred on X/Y, bottom on Z = 0
top = m.setup("top", "+Z")
top.face(depth=10 - T)  # face the top down to the 8 mm plate; depths below count from here
top.profile(Rectangle(L, W), corner_radius=4)  # outside contour, through, r4 corners
top.bore(BEARING_OD, depth=6, finish="bore")  # bearing pocket, bored to H7 after milling (2 mm proud)
top.drill(14, through=True)  # shaft clearance
top.drill(5.5, through=True, at=[(30, y) for y in (-20, 20)])  # M5 clearance: bolts down
top.tap("M5", depth=8, through=True, at=[(-30, y) for y in (-20, 20)])  # the bracket's screws
top.chamfer(m.part().edges().group_by(Axis.Z)[-1].filter_by(GeomType.LINE), 0.5, note="top outer edges")

result = m.part()

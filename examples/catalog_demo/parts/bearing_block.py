"""Bearing block: two 608 bearings, one at each face, carry the 8 mm output shaft on the rail. Two
ears along the rail bolt it down with M5 screws into T-nuts in the rail's slot."""

from build123d import *
from gusset import Machined, made

PART = made(
    by="jlccnc", process=Machined(material="6061-T6", stock=(40, 46, 40), min_tool_diameter=6),
    description="Bearing block for two 608 bearings, 30 mm above the rail, bolted down by two ears",
)

BORE_Y = 7  # the bore's centre: 30 mm above the foot (y = -23)
EAR = 6  # the ears' thickness above the foot

m = PART.builder()
m.stock()  # 40 x 46 x 40, centred on X/Y, bottom on Z = 0
top = m.setup("top", "+Z")
top.bore(22, through=True, at=(0, BORE_Y), finish="bore")  # 608: 22 mm OD H7, a bearing pressed in from each face
back = m.setup("back", "+Y")  # work plane on y = 23: x along -X, y along +Z (from the block's middle, z = 20)
back.pocket(Rectangle(60, 14), depth=46 - EAR, at=[(0, -17), (0, 17)], corner_radius=6)  # ears: z 0..10, 30..40
front = m.setup("front", "-Y")  # the foot: x along +X, y along +Z (from z = 20)
front.drill(5.5, depth=EAR + 1, at=[(0, -15), (0, 15)])  # M5 clearance up through each ear, over the rail's slot

result = m.part()

FRAMES = {
    "foot": Plane(origin=(0, -23, 20), x_dir=(0, 0, 1), z_dir=(0, -1, 0)),  # on the rail
    "seat_a": Axis((0, BORE_Y, 10), (0, 0, 1)),  # bearing seats at each face of the body, z into the block
    "seat_b": Axis((0, BORE_Y, 30), (0, 0, -1)),
}

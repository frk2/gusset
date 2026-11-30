"""Bearing block: two 608 bearings, one at each face, carry the 8 mm output shaft on the rail."""

from build123d import *
from gusset import Machined, made

PART = made(
    by="jlccnc", process=Machined(material="6061-T6", stock=(40, 46, 20), min_tool_diameter=6),
    description="Bearing block for two 608 bearings, 30 mm above the rail",
)

BORE_Y = 7  # the bore's centre: 30 mm above the foot (y = -23)

m = PART.builder()
m.stock()  # 40 x 46 x 20, centred on X/Y, bottom on Z = 0
top = m.setup("top", "+Z")
top.bore(22, through=True, at=(0, BORE_Y))  # 608: 22 mm OD, a bearing pressed in from each face

result = m.part()

FRAMES = {
    "foot": Plane(origin=(0, -23, 10), x_dir=(0, 0, 1), z_dir=(0, -1, 0)),  # on the rail
    "seat_a": Axis((0, BORE_Y, 0), (0, 0, 1)),  # bearing seats at each face, z into the block
    "seat_b": Axis((0, BORE_Y, 20), (0, 0, -1)),
}

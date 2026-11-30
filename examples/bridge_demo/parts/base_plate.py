"""Base plate: 5052 sheet, 200 x 140, four corner mounting holes and the lever's pivot hole."""

from build123d import *
from gusset import SheetMetal, made

PART = made(
    by="oshcut", process=SheetMetal(material="5052-H32", thickness=2.032),  # 0.080" gauge
    description="Base plate, 200 x 140 x 2 mm 5052, grounded",
)

sm = PART.builder()
plate = sm.base_flange(Rectangle(200, 140))  # centred on the origin, top face at z = 2.032
sm.hole(5.5, at=[(x, y) for x in (-90, 90) for y in (-60, 60)], on=plate)  # M5 mounting holes
sm.hole(5.5, at=(-55, 0), on=plate)  # the lever's pivot

result = sm.part()

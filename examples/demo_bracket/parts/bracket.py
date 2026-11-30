"""Bent L bracket, bolted to the plate's -X edge with two M5 screws."""

from build123d import *
from gusset import SheetMetal, made

PART = made(
    by="oshcut", process=SheetMetal(material="5052-H32", thickness=1.6),  # 0.063" gauge; R1.6 and K 0.4 from stock
    description="L bracket, one 90 degree bend, bolts down on two M5 screws",
)

W, BASE, HEIGHT = 56, 24, 30

sm = PART.builder()
# base flange: 24 x 56 in XY, the bend edge on -X at x = 0 (outside mold line)
base = sm.base_flange(Rectangle(BASE, W, align=(Align.MIN, Align.CENTER)))
wall = sm.edge_flange(base, "-x", length=HEIGHT)  # 30 mm tall outside, 90 degrees up, r = 1.6
sm.hole(5.5, at=[(10, -20), (10, 20)], on=base)  # M5 clearance, on the plate's 40 mm hole pitch
sm.hole(8.5, at=(0, 18), on=wall)  # cable pass-through in the wall, 18 mm above the base

result = sm.part()

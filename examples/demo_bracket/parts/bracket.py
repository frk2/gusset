"""Bent L bracket that holds the knob shaft upright."""

from build123d import *
from gusset import SheetMetal, made

PART = made(
    process=SheetMetal(material="5052-H32", thickness=1.6),  # 0.063" gauge; R1.6 and K 0.4 from stock
    description="L bracket, one 90 degree bend",
)

W, BASE, HEIGHT = 30, 40, 30

sm = PART.builder()
# base flange: 40 x 30 in XY, the bend edge on +X at x = 0 (outside mold line)
base = sm.base_flange(Rectangle(BASE, W, align=(Align.MAX, Align.CENTER)))
wall = sm.edge_flange(base, "+x", length=HEIGHT)  # 30 mm tall outside, 90 degrees up, r = 1.6
sm.hole(5.5, at=[(-28, -8), (-28, 8)], on=base)  # two M5 clearance holes in the base
sm.hole(8.5, at=(0, 18), on=wall)  # shaft clearance in the wall, 18 mm above the base

result = sm.part()

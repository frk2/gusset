"""Bent tube handle: a U of 1" x 0.125" 6063 aluminum tube with two mounting holes."""

from build123d import *
from gusset import Tube, made

PART = made(
    by="oshcut", process=Tube(material="6063-T52", profile="round", size=25.4, wall=3.175),
    description="U handle, two 90 degree bends at the stock tooling radius (R76.2)",
)

LEG, SPAN = 80, 150

tb = PART.builder()
tb.straight(LEG)
tb.bend(90)  # toward +X at the stock's tooling radius
tb.straight(SPAN)
tb.bend(90)  # same plane: a U
tb.straight(LEG)
tb.hole(6.5, at=[30, tb.length - 30], angle=90)  # M6 clearance through both walls, 30 mm from each end

result = tb.part()

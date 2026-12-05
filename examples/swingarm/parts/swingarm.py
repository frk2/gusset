"""Bent-tube swing arm: a U of 1" x 0.125" 6063 tube. The bend between the arms is the pivot tube; the axle runs
through a hole near the end of each arm. Its datums name the two axes the mechanism is about."""

from build123d import *
from gusset import Tube, made

PART = made(
    by="oshcut", process=Tube(material="6063-T52", profile="round", size=25.4, wall=3.175),
    description="Swing arm: pivot tube between two arms, axle holes 420 mm from the pivot",
)

ARM, SPAN, AXLE_FROM_END = 373.8, 200, 30  # pivot (the cross tube's axis) to axle = ARM + R76.2 - 30 = 420

tb = PART.builder()
tb.straight(ARM)
tb.bend(90)  # toward +X at the stock's tooling radius (R76.2)
tb.straight(SPAN)
tb.bend(90)  # same plane: a U
tb.straight(ARM)
tb.hole(12.5, at=[AXLE_FROM_END, tb.length - AXLE_FROM_END], angle=0)  # the axle, through both walls of each arm

result = tb.part()

R = 76.2
PIVOT_Z = ARM + R  # the cross tube's centreline
WIDTH = 2 * R + SPAN  # arm to arm, centreline to centreline
DATUMS = {
    "pivot": Axis((WIDTH / 2, 0, PIVOT_Z), (1, 0, 0)),  # the swing arm turns about the cross tube's axis
    "axle": Axis((WIDTH / 2, 0, AXLE_FROM_END), (1, 0, 0)),  # the rear axle, through both arms' holes
    "centre_plane": Plane(origin=(WIDTH / 2, 0, 0), x_dir=(0, 0, 1), z_dir=(1, 0, 0)),  # the wheel's mid plane
}

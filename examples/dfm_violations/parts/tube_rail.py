"""A 4130 chromoly rail whose bends crowd each other and its holes.

Stock 1" x 0.065" 4130 bends at R76.2 and needs 57.15 mm of straight between bends and at the
ends.

Fires: tube.bend_spacing (40 mm at the start, 30 mm between bend 1 and bend 2),
tube.bend_tooling (bend 3 at R60 has no tooling), tube.hole_to_bend (a hole on bend 2),
tube.hole_size (a Ø1 hole in 1.651 mm wall), second_op.stock (a reamer cannot take the ID as drawn, Ø22.1 +0/-0.127,
to Ø22.2: it leaves 0.1 mm, not the 0.2–0.3 a reamer takes).
"""

from build123d import *
from gusset import Tube, made

PART = made(by="oshcut", process=Tube(material="4130 steel", profile="round", size=25.4, wall=1.651))

tb = PART.builder()
tb.straight(40)  # the clamp needs 57.15
tb.bend(90)
tb.straight(30)  # too short between bends
tb.bend(90, rotate=90)  # out of plane
on_bend = tb.length - 40  # inside bend 2's arc
tb.straight(200)
tb.bend(45, radius=60)  # no R60 tooling
tb.straight(150)
tb.hole(8, at=on_bend)
tb.hole(1.0, at=tb.length - 50, angle=90)
tb.ream(22.2, "H7", end="end", depth=15)  # bore it instead

result = tb.part()

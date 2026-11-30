"""A 1" square A500 frame member, bent, with a cope and a miter.

Fires: tube.stock (1" x 1" x 0.065" is not stock A500), tube.bend_tooling (square tube is not
bent).
"""

from build123d import *
from gusset import Tube, made

PART = made(by="oshcut", process=Tube(material="A500 steel", profile="square", size=25.4, wall=1.651))

tb = PART.builder()
tb.straight(200)
tb.bend(30, radius=80)
tb.straight(200)
tb.cope("end", 38.1)  # saddles onto a 1.5" round tube
tb.miter("start", 45)

result = tb.part()

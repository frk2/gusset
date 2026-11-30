"""A 7 m bent 6061 tube: longer than the stick, and OSH Cut has no bend tooling for it.

Fires: tube.length (7 m > the 5969 mm stick), tube.bend_tooling (1" x 0.062" 6061 is cut, not bent).
"""

from build123d import *
from gusset import Tube, made

PART = made(by="oshcut", process=Tube(material="6061-T6", profile="round", size=25.4, wall=1.5748, bend_radius=76.2))

tb = PART.builder()
tb.straight(4000)
tb.bend(90)
tb.straight(2900)

result = tb.part()

"""A shaft that breaks the turning rules.

Fires: turned.bar_stock (Ø14 from Ø13 bar), turned.bar_size (Ø13 is not stocked),
turned.length (80 mm on a 60 mm lathe), turned.slenderness (L/D 5.7), turned.groove_width
(0.6 mm groove), turned.internal_access (an undercut behind a Ø4 bore), turned.thread (M10 on Ø8).
"""

from build123d import *
from gusset import Turned, made

PART = made(by="homegrown", process=Turned(material="303 stainless", bar_diameter=13, max_length=60))

t = PART.builder()
t.profile([(0, 0), (7, 0), (7, 10), (4, 10), (4, 80), (0, 80)])
t.groove(z=50, width=0.6, depth=0.5)
t.bore(4, depth=30, end="start")
t.internal_groove(z=20, width=3, diameter=6)
t.thread("M10", 60, 70)

result = t.part()

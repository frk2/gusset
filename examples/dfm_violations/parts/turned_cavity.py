"""A turned part with a cavity that opens to neither end.

Fires: turned.internal_access (enclosed cavity).
"""

from build123d import *
from gusset import Turned, made

PART = made(by="homegrown", process=Turned(material="6061-T6", bar_diameter=12))

t = PART.builder()
t.profile(Polygon((0, 0), (6, 0), (6, 30), (0, 30), align=None) - Pos(1.5, 15) * Rectangle(3, 6))

result = t.part()

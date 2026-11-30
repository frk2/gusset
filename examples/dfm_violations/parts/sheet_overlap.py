"""An L-shaped blank whose two inner flanges fold into the same notch.

Fires: sheet.flat_pattern (the flat pattern overlaps itself, so it cannot be cut from one blank).
"""

from build123d import *
from gusset import SheetMetal, made

PART = made(by="oshcut", process=SheetMetal(material="5052-H32", thickness=1.5))

sm = PART.builder()
blank = Rectangle(60, 60) - Pos(15, 15) * Rectangle(30, 30)  # an L: the +x/+y quadrant is cut away
base = sm.base_flange(blank)
sm.edge_flange(base, ((0, 0), (0, 30)), length=25)  # inner edge facing +x
sm.edge_flange(base, ((0, 0), (30, 0)), length=25)  # inner edge facing +y

result = sm.part()

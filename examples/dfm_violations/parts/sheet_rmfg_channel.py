"""A long, overbent 0.135" steel angle for RMFG.

Fires: sheet.bend_angle (100 deg; RMFG bends at most 95 deg from 2.54 mm), sheet.bend_length (a
1230 mm bend line; RMFG's press bends at most 1222 mm of 3.43 mm cold rolled steel).
"""

from build123d import *
from gusset import SheetMetal, made

PART = made(by="rmfg", process=SheetMetal(material="1008 CRS", thickness=3.429))

sm = PART.builder()
base = sm.base_flange(Rectangle(1230, 60, align=(Align.CENTER, Align.MAX)))
sm.edge_flange(base, "+y", length=40, angle=100)

result = sm.part()

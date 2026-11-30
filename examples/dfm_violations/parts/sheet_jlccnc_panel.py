"""A flat 900 mm panel for JLCCNC.

Fires: sheet.blank_size (JLCCNC's sheet parts are at most 800 mm long).
"""

from build123d import *
from gusset import SheetMetal, made

PART = made(by="jlccnc", process=SheetMetal(material="5052-H32", thickness=2.0))

sm = PART.builder()
panel = sm.base_flange(Rectangle(900, 300))
sm.hole(6, at=[(-420, -120), (420, -120), (-420, 120), (420, 120)], on=panel)

result = sm.part()

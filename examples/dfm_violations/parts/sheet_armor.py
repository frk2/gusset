"""Armor plate with a flange: OSH Cut cuts 1/4" AR500 but does not bend it.

Fires: sheet.bendable.
"""

from build123d import *
from gusset import SheetMetal, made

PART = made(by="oshcut", process=SheetMetal(material="Steel, AR500", thickness=6.35))

sm = PART.builder()
base = sm.base_flange(Rectangle(120, 80))
sm.edge_flange(base, "+x", length=50)  # AR500 1/4" is not bendable

result = sm.part()

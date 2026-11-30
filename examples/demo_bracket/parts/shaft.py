"""Stepped shaft: 10 mm journal in the bearing, 8 mm end for the knob."""

from build123d import *
from gusset import Turned, made

PART = made(by="homegrown", process=Turned(material="303 stainless", bar_diameter=12, max_length=60))

t = PART.builder()
t.steps([(10, 40), (8, 12)])  # (diameter, length) along +Z from z = 0
t.chamfer_end("start", 0.5)
t.chamfer_end("end", 0.5)
t.groove(z=34, width=1.1, depth=0.6)  # retaining-ring groove above the bearing
t.flat(43, 52, depth=0.8)  # D-flat for the knob's set screw

result = t.part()

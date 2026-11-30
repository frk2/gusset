"""Plunger: a 10 mm shank that slides and turns in the base's bore, under a 16 mm head."""

from build123d import *
from gusset import Turned, made

PART = made(by="homegrown", process=Turned(material="303 stainless", bar_diameter=16, max_length=40))

t = PART.builder()
t.steps([(10, 30), (16, 5)])
t.chamfer_end("start", 0.5)
t.chamfer_end("end", 0.5)

result = t.part()

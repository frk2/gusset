"""A 10 mm post."""

from build123d import *
from gusset import Turned, made

PART = made(by="homegrown", process=Turned(material="303 stainless", bar_diameter=12, max_length=40))

t = PART.builder()
t.steps([(10, 20)])
t.chamfer_end("end", 0.5)

result = t.part()

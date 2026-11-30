"""A machined block that JLCCNC cannot make.

Fires: maker.capability (JLCCNC machines no 303 stainless), maker.size (1200 mm of stock is past
JLCCNC's 1100 x 600 x 500 mm envelope).
"""

from build123d import *
from gusset import Machined, made

PART = made(by="jlccnc", process=Machined(material="303 stainless", stock=(1200, 40, 20), min_tool_diameter=6))

m = PART.builder()
m.stock()
top = m.setup("top", "+Z")
top.drill(6, at=[(-500, 0), (500, 0)], through=True)

result = m.part()

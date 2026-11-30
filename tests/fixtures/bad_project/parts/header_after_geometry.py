from build123d import *
from gusset import Machined, made

body = Box(10, 10, 10)
PART = made(by="jlccnc", process=Machined(material="6061-T6"))
result = body

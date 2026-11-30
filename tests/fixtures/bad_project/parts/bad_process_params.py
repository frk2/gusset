from build123d import *
from gusset import SheetMetal, made

PART = made(by="oshcut", process=SheetMetal(material="5052-H32", thickness=-1))
result = Box(10, 10, 1)

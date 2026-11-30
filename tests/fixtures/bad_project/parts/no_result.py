from build123d import *
from gusset import Printed, made

PART = made(by="homegrown", process=Printed(material="PLA"))
shape = Box(10, 10, 10)

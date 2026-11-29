from build123d import *
from gusset import Printed, made

PART = made(process=Printed(material="PLA"))
shape = Box(10, 10, 10)

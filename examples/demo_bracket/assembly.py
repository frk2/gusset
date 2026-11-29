"""Demo bracket assembly: a knob on a shaft that spins in a bearing in the base plate, and an
L bracket bolted to the plate's -X edge."""

from gusset.assembly import *

ASSEMBLY = Assembly("Demo bracket")

# components: instances of parts/ and components/ (provenance comes from the source)
ASSEMBLY.add("base_plate", ground=True)
ASSEMBLY.add("bearing", "bearing_6000")
ASSEMBLY.add("shaft")
ASSEMBLY.add("knob")
ASSEMBLY.add("bracket")
ASSEMBLY.add("screw_1", "screw_m5x12")
ASSEMBLY.add("screw_2", "screw_m5x12")

# joints: side a (nearer the ground) <-> side b
ASSEMBLY.rigid("bearing_in_bore", face("base_plate", 13, type="cylinder", radius=13, center=(0, 0, 5)),
               frame("bearing", "outer"))
ASSEMBLY.revolute("shaft_spin", frame("bearing", "bore"),
                  face("shaft", 8, type="cylinder", radius=5, center=(0, 0, 17.2495), at=(0, 0, 0)),
                  angle=0, limits=(0, 360), offset=-2)
ASSEMBLY.rigid("knob_on_shaft", face("shaft", 2, type="cylinder", radius=4, center=(0, 0, 45.7505), at=(0, 0, 52)),
               face("knob", 28, type="cylinder", radius=4.1, center=(0, 0, 5), at="end"))
ASSEMBLY.rigid("bracket_on_plate", face("base_plate", 12, type="cylinder", radius=2.75, center=(-30, 20, 4), at="end"),
               face("bracket", 11, type="cylinder", radius=2.75, center=(10, 20, 0.8)))
ASSEMBLY.fasten("screw_1", hole=face("bracket", 10, type="cylinder", radius=2.75, center=(10, -20, 0.8)))
ASSEMBLY.fasten("screw_2", hole=face("bracket", 11, type="cylinder", radius=2.75, center=(10, 20, 0.8)))

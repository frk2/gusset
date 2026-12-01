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
ASSEMBLY.add("knob_set_screw", "set_screw_m3x4")

# joints: side a (nearer the ground) <-> side b
ASSEMBLY.rigid("bearing_in_bore", face("base_plate", 12, type="cylinder", radius=13, center=(0, 0, 5)),
               frame("bearing", "outer"), join=pressed())
ASSEMBLY.revolute("shaft_spin", frame("bearing", "bore"),
                  face("shaft", 11, type="cylinder", radius=5, center=(0, 0, 17.25), at=(0, 0, 0)),
                  angle=0, limits=(0, 360), offset=-2)
ASSEMBLY.rigid("knob_on_shaft", face("shaft", 4, type="cylinder", radius=4, center=(-0.665, 0, 45.483), at=(0, 0, 52)),
               face("knob", 28, type="cylinder", radius=4.1, center=(-0.08, 0, 5), at="end"), join=clamped("knob_set_screw"))
ASSEMBLY.rigid("knob_set_screw_in_knob", face("knob", 29, type="cylinder", radius=1.25, center=(8.91, 0, 5), at=(3.2, 0, 5)),
               frame("knob_set_screw", "axis"))
ASSEMBLY.rigid("bracket_on_plate", face("base_plate", 13, type="cylinder", radius=2.1, center=(-30, 20, 4), at="end"),
               face("bracket", 11, type="cylinder", radius=2.75, center=(10, 20, 0.8)),
               join=fastened("screw_1", "screw_2"))
ASSEMBLY.fasten("screw_1", hole=face("bracket", 10, type="cylinder", radius=2.75, center=(10, -20, 0.8)))
ASSEMBLY.fasten("screw_2", hole=face("bracket", 11, type="cylinder", radius=2.75, center=(10, 20, 0.8)))

"""Bridge demo: a 6000 bearing that has to be held 58 mm above a sheet metal base plate, beside
a lever that swings on the plate. The bearing is floating: select it and the plate's top face
and choose Bridge."""

from gusset.assembly import *

ASSEMBLY = Assembly("Bridge demo")

# components: instances of parts/ and components/ (provenance comes from the source)
ASSEMBLY.add("base_plate", ground=True)
ASSEMBLY.add("lever")
ASSEMBLY.add("bearing", "bearing_6000", at=(0, 0, 60.032))  # where it has to be: bottom face 58 mm above the plate (z = 2.032)

# joints: side a (nearer the ground) <-> side b
ASSEMBLY.revolute("lever_pivot",
                  face("base_plate", 7, type="cylinder", radius=2.75, center=(-55, 0, 1.016), axis=(0, 0, -1), at="end"),
                  face("lever", 7, type="cylinder", radius=2.75, center=(0, 0, 2.5), axis=(0, 0, -1), at="start"),
                  angle=0, limits=(-40, 40))

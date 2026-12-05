"""Swingarm assembly: a bent-tube swing arm and its axle, with the datums, dimensions and constraints that
define it (drawn in the viewport, checked on every solve)."""

from gusset.assembly import *

ASSEMBLY = Assembly("Swingarm")

# components: instances of parts/ and components/ (provenance comes from the source)
ASSEMBLY.add("swingarm", ground=True, rotate=(0, -90, 90))  # arms along -X, pivot across (Y)
ASSEMBLY.add("axle", "axle_12x400")

# joints: side a (nearer the ground) <-> side b
ASSEMBLY.revolute("axle_spin", datum("swingarm", "axle"), frame("axle", "axis"), angle=0, limits=(0, 360), offset=-200)

# dimensions and constraints
ASSEMBLY.dimension("pivot_to_axle", datum("swingarm", "pivot"), datum("swingarm", "axle"), value=420, tol=0.5)
ASSEMBLY.constrain("axle_parallel", "parallel", datum("swingarm", "axle"), datum("swingarm", "pivot"))
ASSEMBLY.constrain("axle_on_axis", "coaxial", datum("swingarm", "axle"), frame("axle", "axis"))

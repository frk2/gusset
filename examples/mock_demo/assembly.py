from gusset.assembly import *

ASSEMBLY = Assembly("Mock demo")
ASSEMBLY.add("rail", "rail_2020x300", ground=True, rotate=(0, 90, 0))
ASSEMBLY.add("motor_bracket")
ASSEMBLY.add("stepper", "stepper_nema_17x48")
ASSEMBLY.add("coupler", "coupler_5x8")
ASSEMBLY.rigid("bracket_on_rail", frame("rail", "side_nx"), frame("motor_bracket", "foot"), offset=(-90, 0, 0))
ASSEMBLY.rigid("stepper_on_motor_bracket", face("motor_bracket", 3, type="plane", center=(0, 0, 30.0802), normal=(-1, 0, 0), at=(0, 0, 30)), frame("stepper", "face"))
ASSEMBLY.revolute("coupler_on_stepper", frame("stepper", "shaft_tip"), frame("coupler", "bore_a"), offset=-12.5)
ASSEMBLY.add("pump")
ASSEMBLY.rigid("pump_on_rail", frame("rail", "side_nx"), frame("pump", "mount"), offset=(-22, 0, 0))
ASSEMBLY.revolute("pump_drive", frame("coupler", "bore_b"), frame("pump", "shaft"))

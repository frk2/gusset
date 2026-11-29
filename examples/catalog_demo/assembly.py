"""Catalog demo assembly: component instances and the joints between them."""

from gusset.assembly import *

ASSEMBLY = Assembly("Catalog demo")

# components: instances of parts/ and components/ (provenance comes from the source)
ASSEMBLY.add("rail", "rail_2020x300", ground=True, rotate=(0, 90, 0))
ASSEMBLY.add("motor_bracket")
ASSEMBLY.add("stepper", "stepper_nema_17x48")
ASSEMBLY.add("motor_screw_1", "shcs_m3x6")
ASSEMBLY.add("motor_screw_2", "shcs_m3x6")
ASSEMBLY.add("motor_screw_3", "shcs_m3x6")
ASSEMBLY.add("motor_screw_4", "shcs_m3x6")
ASSEMBLY.add("coupler", "coupler_5x8")
ASSEMBLY.add("shaft", "shaft_8x80")
ASSEMBLY.add("bearing_block")
ASSEMBLY.add("bearing_a", "bearing_608_2rs")
ASSEMBLY.add("bearing_b", "bearing_608_2rs")
ASSEMBLY.add("base_screw_1", "shcs_m5x8")
ASSEMBLY.add("base_screw_2", "shcs_m5x8")
ASSEMBLY.add("end_cap")

# joints: side a (nearer the ground) <-> side b
ASSEMBLY.rigid("bracket_on_rail", frame("rail", "side_nx"), frame("motor_bracket", "foot"), offset=(-90, 0, 0))
ASSEMBLY.rigid("stepper_on_motor_bracket", face("motor_bracket", 3, type="plane", center=(0, 0, 30.0802), normal=(-1, 0, 0), at=(0, 0, 30)), frame("stepper", "face"))
ASSEMBLY.fasten("motor_screw_1", hole=face("motor_bracket", 8, type="cylinder", radius=1.7, center=(1, -15.5, 14.5), axis=(-1, 0, 0)), name="motor_screw_1_in_motor_bracket")
ASSEMBLY.fasten("motor_screw_2", hole=face("motor_bracket", 9, type="cylinder", radius=1.7, center=(1, 15.5, 14.5), axis=(-1, 0, 0)), name="motor_screw_2_in_motor_bracket")
ASSEMBLY.fasten("motor_screw_3", hole=face("motor_bracket", 10, type="cylinder", radius=1.7, center=(1, -15.5, 45.5), axis=(-1, 0, 0)), name="motor_screw_3_in_motor_bracket")
ASSEMBLY.fasten("motor_screw_4", hole=face("motor_bracket", 12, type="cylinder", radius=1.7, center=(1, 15.5, 45.5), axis=(-1, 0, 0)), name="motor_screw_4_in_motor_bracket")
ASSEMBLY.revolute("coupler_on_stepper", frame("stepper", "shaft_tip"), frame("coupler", "bore_a"), offset=-12.5)
ASSEMBLY.rigid("shaft_on_coupler", frame("coupler", "bore_b"), frame("shaft", "axis"), offset=12, flip=True)
ASSEMBLY.rigid("block_on_rail", frame("rail", "side_nx"), frame("bearing_block", "foot"), offset=(-20, 0, 0))
ASSEMBLY.rigid("bearing_a_in_bearing_block", frame("bearing_block", "seat_a"), frame("bearing_a", "outer"))
ASSEMBLY.rigid("bearing_b_in_bearing_block", frame("bearing_block", "seat_b"), frame("bearing_b", "outer"))
ASSEMBLY.fasten("base_screw_1", hole=face("motor_bracket", 14, type="cylinder", radius=2.75, center=(12, 0, 1), axis=(0, 0, -1)), name="base_screw_1_in_motor_bracket")
ASSEMBLY.fasten("base_screw_2", hole=face("motor_bracket", 15, type="cylinder", radius=2.75, center=(30, 0, 1), axis=(0, 0, -1)), name="base_screw_2_in_motor_bracket")
ASSEMBLY.rigid("end_cap_on_rail", frame("rail", "end_b"), frame("end_cap", "bottom"))

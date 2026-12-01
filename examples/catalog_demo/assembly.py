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
ASSEMBLY.add("base_nut_1", "hex_thin_nut_m5")
ASSEMBLY.add("base_nut_2", "hex_thin_nut_m5")
ASSEMBLY.add("block_screw_1", "shcs_m5x12")
ASSEMBLY.add("block_screw_2", "shcs_m5x12")
ASSEMBLY.add("block_nut_1", "hex_thin_nut_m5")
ASSEMBLY.add("block_nut_2", "hex_thin_nut_m5")
ASSEMBLY.add("end_cap")
ASSEMBLY.add("end_cap_screw", "shcs_m5x8")

# joints: side a (nearer the ground) <-> side b
ASSEMBLY.rigid("bracket_on_rail", frame("rail", "side_nx"), frame("motor_bracket", "foot"), offset=(-90, 0, 0),
               join=fastened("base_screw_1", "base_screw_2"))
ASSEMBLY.rigid("stepper_on_motor_bracket", face("motor_bracket", 3, type="plane", center=(0, 0, 30.0802), normal=(-1, 0, 0), at=(0, 0, 30)), frame("stepper", "face"),
               join=fastened("motor_screw_1", "motor_screw_2", "motor_screw_3", "motor_screw_4"))
ASSEMBLY.fasten("motor_screw_1", hole=face("motor_bracket", 8, type="cylinder", radius=1.7, center=(1, -15.5, 14.5), axis=(-1, 0, 0)), name="motor_screw_1_in_motor_bracket")
ASSEMBLY.fasten("motor_screw_2", hole=face("motor_bracket", 9, type="cylinder", radius=1.7, center=(1, 15.5, 14.5), axis=(-1, 0, 0)), name="motor_screw_2_in_motor_bracket")
ASSEMBLY.fasten("motor_screw_3", hole=face("motor_bracket", 10, type="cylinder", radius=1.7, center=(1, -15.5, 45.5), axis=(-1, 0, 0)), name="motor_screw_3_in_motor_bracket")
ASSEMBLY.fasten("motor_screw_4", hole=face("motor_bracket", 12, type="cylinder", radius=1.7, center=(1, 15.5, 45.5), axis=(-1, 0, 0)), name="motor_screw_4_in_motor_bracket")
ASSEMBLY.revolute("coupler_on_stepper", frame("stepper", "shaft_tip"), frame("coupler", "bore_a"), offset=-12.5)
ASSEMBLY.rigid("shaft_on_coupler", frame("coupler", "bore_b"), frame("shaft", "axis"), offset=12, flip=True,
               join=clamped("coupler"))
ASSEMBLY.rigid("block_on_rail", frame("rail", "side_nx"), frame("bearing_block", "foot"), offset=(-20, 0, 0),
               join=fastened("block_screw_1", "block_screw_2"))
ASSEMBLY.rigid("bearing_a_in_bearing_block", frame("bearing_block", "seat_a"), frame("bearing_a", "outer"),
               join=pressed())
ASSEMBLY.rigid("bearing_b_in_bearing_block", frame("bearing_block", "seat_b"), frame("bearing_b", "outer"),
               join=pressed())
ASSEMBLY.fasten("base_screw_1", hole=face("motor_bracket", 14, type="cylinder", radius=2.75, center=(12, 0, 1), axis=(0, 0, -1)), name="base_screw_1_in_motor_bracket")
ASSEMBLY.fasten("base_screw_2", hole=face("motor_bracket", 15, type="cylinder", radius=2.75, center=(30, 0, 1), axis=(0, 0, -1)), name="base_screw_2_in_motor_bracket")
# T-nuts: thin hex nuts in the rail's slot, against the inside of its 1.8 mm lip
ASSEMBLY.rigid("base_nut_1_on_base_screw_1", frame("base_screw_1", "head"), frame("base_nut_1", "axis"), offset=3.8)
ASSEMBLY.rigid("base_nut_2_on_base_screw_2", frame("base_screw_2", "head"), frame("base_nut_2", "axis"), offset=3.8)
ASSEMBLY.fasten("block_screw_1", hole=face("bearing_block", 16, type="cylinder", radius=2.75, center=(0, -20, 5), axis=(0, 1, 0)), name="block_screw_1_in_bearing_block")
ASSEMBLY.fasten("block_screw_2", hole=face("bearing_block", 13, type="cylinder", radius=2.75, center=(0, -20, 35), axis=(0, 1, 0)), name="block_screw_2_in_bearing_block")
ASSEMBLY.rigid("block_nut_1_on_block_screw_1", frame("block_screw_1", "head"), frame("block_nut_1", "axis"), offset=7.8)
ASSEMBLY.rigid("block_nut_2_on_block_screw_2", frame("block_screw_2", "head"), frame("block_nut_2", "axis"), offset=7.8)
ASSEMBLY.rigid("end_cap_on_rail", frame("rail", "end_b"), frame("end_cap", "bottom"), join=fastened("end_cap_screw"))
ASSEMBLY.fasten("end_cap_screw", hole=face("end_cap", 11, type="cylinder", radius=2.75, center=(0, 0, 2), axis=(0, 0, 1)), name="end_cap_screw_in_end_cap")

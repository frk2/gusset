"""Joints zoo: one mechanism per build123d joint type on a grounded base plate.

- stop_block   rigid        face to face on the base's top, welded along its bottom edge (0 DOF)
- arm          revolute     about the base's "hinge" frame, 0..90 deg (1 DOF)
- slider       linear       along the base's "rail" frame, 0..40 mm (1 DOF)
- plunger      cylindrical  in the base's bore: turns 0..360 deg and lifts 0..15 mm (2 DOF)
- joystick     ball         its ball's centre in the base's "socket" frame, +-30 deg each way (3 DOF)
"""

from gusset.assembly import *

ASSEMBLY = Assembly("Joints zoo")

# components
ASSEMBLY.add("base", ground=True)
ASSEMBLY.add("stop_block")
ASSEMBLY.add("arm")
ASSEMBLY.add("slider")
ASSEMBLY.add("plunger")
ASSEMBLY.add("joystick")

# joints
ASSEMBLY.rigid("block_on_base", face("base", 1, type="plane", center=(-0.1482, 0.1235, 10), normal=(0, 0, 1)),
               face("stop_block", 10, type="plane", center=(0, 0, 0), normal=(0, 0, -1)),
               join=welded(edge("stop_block", 24, type="line", center=(0, -5, 0))))
ASSEMBLY.revolute("arm_hinge", frame("base", "hinge"),
                  face("arm", 10, type="cylinder", radius=3, center=(-20, 0, 2.5)),
                  angle=30, limits=(0, 90))
ASSEMBLY.linear("slider_rail", frame("base", "rail"), frame("slider", "carriage"), position=10, limits=(0, 40))
ASSEMBLY.cylindrical("plunger_bore", face("base", 10, type="cylinder", radius=5, center=(30, -25, 5), at="end"),
                     face("plunger", 5, type="cylinder", radius=5, center=(0, 0, 15.2495), at=(0, 0, 30)),
                     angle=0, position=5, angle_limits=(0, 360), position_limits=(0, 15))
ASSEMBLY.ball("joystick_ball", frame("base", "socket"),
              face("joystick", 2, type="sphere", center=(0, 0, -0.2919)),
              angles=(10, -15, 0), limits=((-30, 30), (-30, 30), (-30, 30)))

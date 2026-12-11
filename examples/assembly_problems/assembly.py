"""Every assembly check fires here (examples/assembly_problems):

- assembly.ground                two components grounded
- assembly.joint_target          a joint to a bare point, and one to a part that is not instanced
- assembly.frame_lost            a joint on a face that is not there
- assembly.limits                a revolute joint posed past its limits
- assembly.floating              a block that nothing connects
- assembly.loop                  a block placed twice, 5 mm apart
- assembly.interference          a block sunk 3 mm into the plate
- assembly.motion_interference   the arm's swing hits the post
- assembly.mock_unattached       a mock sensor that no joint attaches
- assembly.rigid_join            the post stands on the plate, but nothing says how it is held
- assembly.constraint            the hinge-to-seat dimension misses its 60 mm target (it is 63.25)
- assembly.fit                   a bushing pressed into a housing whose milled seat cannot hold H7
"""

from gusset.assembly import *

ASSEMBLY = Assembly("Assembly problems")

ASSEMBLY.add("plate", ground=True)
ASSEMBLY.add("arm")
ASSEMBLY.add("post")
ASSEMBLY.add("sunk_block", "stop_block")
ASSEMBLY.add("loop_block", "stop_block")
ASSEMBLY.add("lost_block", "stop_block", at=(0, 60, 0))
ASSEMBLY.add("spare_block", "stop_block", at=(80, 0, 0))
ASSEMBLY.add("second_ground", "stop_block", ground=True, at=(0, -70, 0))
ASSEMBLY.add("loose_sensor", "sensor_mock", at=(-40, -60, 0))
ASSEMBLY.add("housing", "plain_housing", fixed=True, at=(0, 90, 0))
ASSEMBLY.add("bushing", "bushing_mock")

# the arm swings 0..120 deg and meets the post on the way; posed at 150, outside its limits
ASSEMBLY.revolute("arm_hinge", frame("plate", "hinge"), face("arm", 10, type="cylinder", radius=3, center=(-20, 0, 2.5)),
                  angle=150, limits=(0, 120))
# the post: a rigid joint with no join (fastened, clamped, welded or pressed)
ASSEMBLY.rigid("post_seat", frame("plate", "post_seat"), origin("post"))
# sunk 3 mm into the plate: interference at the current pose
ASSEMBLY.rigid("sunk", frame("plate", "block_seat"), origin("sunk_block"), offset=-3,
               join=welded(edge("sunk_block", 24, type="line", center=(0, -5, 0))))
# placed on the plate, then a second joint that wants it 5 mm further along x: the loop does not close
ASSEMBLY.rigid("loop_a", origin("plate"), origin("loop_block"), offset=(30, 20, 10),
               join=welded(edge("loop_block", 24, type="line", center=(0, -5, 0))))
ASSEMBLY.rigid("loop_b", origin("plate"), origin("loop_block"), offset=(35, 20, 10),
               join=welded(edge("loop_block", 24, type="line", center=(0, -5, 0))))
# a face that does not exist on the plate
ASSEMBLY.rigid("lost", face("plate", 40, type="cylinder", radius=7.7, center=(1, 2, 3)), origin("lost_block"),
               join=welded(edge("lost_block", 24, type="line", center=(0, -5, 0))))
# joints connect components only
ASSEMBLY.rigid("to_a_point", origin("plate"), (10, 0, 0))
ASSEMBLY.rigid("to_a_part", origin("plate"), frame("bare_part"))

# a press fit: the bushing's overlap is its fit, but the housing's milled seat cannot hold H7 (ream or bore it)
ASSEMBLY.rigid("bushing_pressed", frame("housing", "seat"), frame("bushing", "seat"), join=pressed())

# dimensions and constraints
# the hinge axis is 63.25 mm from the block seat, not the 60 this dimension asks for
ASSEMBLY.dimension("hinge_to_seat", frame("plate", "hinge"), frame("plate", "block_seat"), value=60, tol=0.5)

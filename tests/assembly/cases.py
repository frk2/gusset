"""A passing and a firing assembly for every assembly check (on examples/assembly_problems' parts).

Each case is (rule, severity it fires with, passing assembly body, firing assembly body). The
bodies follow HEAD, which grounds the plate.
"""

HEAD = 'from gusset.assembly import *\n\nASSEMBLY = Assembly("case")\nASSEMBLY.add("plate", ground=True)\n'
BLOCK = 'ASSEMBLY.add("block", "stop_block")\n'
WELD = 'join=welded(edge("block", 24, type="line", center=(0, -5, 0)))'
ON_TOP = 'ASSEMBLY.rigid("seat", frame("plate", "block_seat"), origin("block"), ' + WELD + ')\n'
ARM = 'ASSEMBLY.add("arm")\nASSEMBLY.add("post")\n'
HINGE = ('ASSEMBLY.revolute("hinge", frame("plate", "hinge"), face("arm", 10, type="cylinder", radius=3, '
         'center=({x}, 0, 2.5)), angle={angle}, limits=(0, 120))\n')
POST = 'ASSEMBLY.rigid("post_seat", frame("plate", "post_seat"), origin("post"), offset={offset})\n'

CASES = [
    ("assembly.ground", "error",
     BLOCK + ON_TOP,
     BLOCK.replace(")\n", ", ground=True, at=(0, 60, 0))\n")),
    ("assembly.source", "error",
     BLOCK + ON_TOP,
     BLOCK + ON_TOP + 'ASSEMBLY.add("ghost", "no_such_part")\n'),
    ("assembly.joint_target", "error",
     BLOCK + ON_TOP,
     BLOCK + ON_TOP + 'ASSEMBLY.rigid("to_point", origin("plate"), (10, 0, 0))\n'),
    ("assembly.frame_lost", "error",
     BLOCK + ON_TOP,
     BLOCK + 'ASSEMBLY.rigid("seat", face("plate", 40, type="cylinder", radius=7.7, center=(1, 2, 3)), '
             'origin("block"), ' + WELD + ')\n'),
    ("assembly.frame_moved", "warning",
     ARM + HINGE.format(x=-20, angle=0) + POST.format(offset="(60, 0, 0)"),
     ARM + HINGE.format(x=-21, angle=0) + POST.format(offset="(60, 0, 0)")),
    ("assembly.limits", "error",
     ARM + HINGE.format(x=-20, angle=30) + POST.format(offset="(60, 0, 0)"),
     ARM + HINGE.format(x=-20, angle=150) + POST.format(offset="(60, 0, 0)")),
    ("assembly.floating", "warning",
     BLOCK + ON_TOP,
     BLOCK),
    ("assembly.loop", "error",
     BLOCK + ON_TOP + 'ASSEMBLY.rigid("again", frame("plate", "block_seat"), origin("block"), ' + WELD + ')\n',
     BLOCK + ON_TOP + 'ASSEMBLY.rigid("again", frame("plate", "block_seat"), origin("block"), offset=(5, 0, 0), '
     + WELD + ')\n'),
    ("assembly.interference", "error",
     BLOCK + ON_TOP,
     BLOCK + ON_TOP.replace('origin("block"), ', 'origin("block"), offset=-3, ')),
    ("assembly.mock_unattached", "error",
     'ASSEMBLY.add("sensor", "sensor_mock")\nASSEMBLY.rigid("sensor_seat", frame("plate", "block_seat"), '
     'frame("sensor", "mount"))\n',
     'ASSEMBLY.add("sensor", "sensor_mock", at=(0, 60, 20))\n'),
    ("assembly.rigid_join", "error",
     BLOCK + ON_TOP,
     BLOCK + ON_TOP.replace(", " + WELD, "")),
    ("assembly.motion_interference", "error",
     ARM + HINGE.format(x=-20, angle=0) + POST.format(offset="(60, 0, 0)"),
     ARM + HINGE.format(x=-20, angle=0) + POST.format(offset="(0, 0, 0)")),
]

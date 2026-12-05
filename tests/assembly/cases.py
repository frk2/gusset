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
    ("assembly.constraint", "error",  # the hinge axis is sqrt(60² + 20²) = 63.25 mm from the block's seat
     BLOCK + ON_TOP + 'ASSEMBLY.dimension("hinge_to_seat", frame("plate", "hinge"), frame("plate", "block_seat"), '
                      'value=63.25, tol=0.1)\n'
     'ASSEMBLY.constrain("seated", "coincident", frame("plate", "block_seat"), origin("block"))\n',
     BLOCK + ON_TOP + 'ASSEMBLY.dimension("hinge_to_seat", frame("plate", "hinge"), frame("plate", "block_seat"), '
                      'value=60, tol=0.1)\n'),
    ("assembly.motion_interference", "error",
     ARM + HINGE.format(x=-20, angle=0) + POST.format(offset="(60, 0, 0)"),
     ARM + HINGE.format(x=-20, angle=0) + POST.format(offset="(0, 0, 0)")),
]


# Solid pairs that exercise the mesh cross-check even on platforms where Common does not miss.
def coped_tube_pair():
    """A synthetic ruled spline cope meeting a raised cylindrical pivot, in mm."""
    from math import cos, pi, sin, sqrt

    from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeEdge
    from OCP.BRepFill import BRepFill
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeCylinder, BRepPrimAPI_MakePrism
    from OCP.collections import HArray1_gp_Pnt
    from OCP.GeomAPI import GeomAPI_Interpolate
    from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt, gp_Vec

    ax, az = 87.051, 199.696
    length = sqrt(0.3182**2 + 0.948**2)
    dx, dz = -0.3182 / length, -0.948 / length
    inner, outer = 12.827, 15.875
    pin, pout = [], []
    for k in range(180):
        angle = 2 * pi * k / 180
        x, y, z = dz * cos(angle), sin(angle), -dx * cos(angle)
        pivot_z = sqrt(outer**2 - (inner * y)**2)
        along = (pivot_z - az - inner * z) / dz
        for radius, points in ((inner, pin), (outer, pout)):
            points.append(gp_Pnt(ax + along * dx + radius * x, radius * y, az + along * dz + radius * z))

    def spline(points):
        arr = HArray1_gp_Pnt(1, len(points))
        for i, point in enumerate(points, 1):
            arr.SetValue(i, point)
        curve = GeomAPI_Interpolate(arr, True, 1e-9)
        curve.Perform()
        return BRepBuilderAPI_MakeEdge(curve.Curve()).Edge()

    cope = BRepFill.Face_s(spline(pin), spline(pout))
    stay = BRepPrimAPI_MakePrism(cope, gp_Vec(-60 * dx, 0, -60 * dz)).Shape()
    axis = gp_Ax2(gp_Pnt(0, 0, 2), gp_Dir(1, 0, 0))
    pivot = BRepAlgoAPI_Cut(BRepPrimAPI_MakeCylinder(axis, outer, 80).Shape(),
                           BRepPrimAPI_MakeCylinder(axis, inner, 80).Shape()).Shape()
    return stay, pivot


def flush_contact_pair():
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
    from OCP.gp import gp_Pnt

    return (BRepPrimAPI_MakeBox(3, 4, 5).Shape(),
            BRepPrimAPI_MakeBox(gp_Pnt(3, 0, 0), 3, 4, 5).Shape())


def rotated_exact_fit_pair(bore_radius=5.0):
    from math import radians

    from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut
    from OCP.BRepBuilderAPI import BRepBuilderAPI_Transform
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox, BRepPrimAPI_MakeCylinder
    from OCP.gp import gp_Ax1, gp_Ax2, gp_Dir, gp_Pnt, gp_Trsf

    def cylinder(z, length, radius=5.0):
        return BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(0, 0, z), gp_Dir(0, 0, 1)), radius, length).Shape()

    rotate = gp_Trsf()
    rotate.SetRotation(gp_Ax1(gp_Pnt(), gp_Dir(0, 0, 1)), radians(1.234))
    pin = BRepBuilderAPI_Transform(cylinder(-5, 30), rotate, True).Shape()
    block = BRepPrimAPI_MakeBox(gp_Pnt(-15, -15, 0), 30, 30, 20).Shape()
    bore = BRepAlgoAPI_Cut(block, cylinder(-1, 22, bore_radius)).Shape()
    return pin, bore

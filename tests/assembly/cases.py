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
PRESS = ('ASSEMBLY.add("housing", "{housing}", fixed=True, at=(0, 90, 0))\nASSEMBLY.add("bushing", "bushing_mock")\n'
         'ASSEMBLY.rigid("bushing_pressed", frame("housing", "seat"), frame("bushing", "seat"), join=pressed())\n')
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
    ("assembly.fit", "warning",  # a bushing pressed in: a reamed seat holds H7, a milled one (JLCCNC) does not
     PRESS.format(housing="reamed_housing"),
     PRESS.format(housing="plain_housing")),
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


def half_cope_and_cylinder(n: int = 51, drift: float = 1e-7):
    """OCCT's GTest geometry for the Boolean fix Gusset's OCCT build carries: half of a tube cope cut square to the
    wall (a ruled B-spline face, U = 0 outer to U = 1 inner, cubic along the cope over V) whose inner edge lies on a
    cylinder of the tube's OD, and that cylinder's half face. The inner edge's p-curve drifts from U = 1 by
    ``drift``, far inside the edge's tolerance; PyPI's OCCT 8.0.1 then drops the section curve ending on it."""
    from math import cos, pi, sin, sqrt

    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeEdge, BRepBuilderAPI_MakeFace, BRepBuilderAPI_MakeWire
    from OCP.BRepLib import BRepLib
    from OCP.collections import Array1_double, Array1_int, Array2_gp_Pnt, HArray1_double, HArray1_gp_Pnt
    from OCP.Geom import Geom_BSplineSurface
    from OCP.Geom2d import Geom2d_Line
    from OCP.GeomAPI import GeomAPI_Interpolate
    from OCP.gp import gp_Ax3, gp_Cylinder, gp_Dir, gp_Dir2d, gp_Pnt, gp_Pnt2d, gp_XYZ

    r_cyl, r_in, r_out = 15.875, 12.827, 15.875
    axis = gp_XYZ(0.3182, 0.0, -0.948)
    axis.Normalize()
    start, e2 = gp_XYZ(-25.0, 0.0, 100.0), gp_XYZ(0.0, 1.0, 0.0)
    e1 = e2.Crossed(axis)
    e1.Normalize()
    inner, outer, params = HArray1_gp_Pnt(1, n + 1), HArray1_gp_Pnt(1, n + 1), HArray1_double(1, n + 1)
    for k in range(n + 1):
        radial = e1.Multiplied(cos(pi * k / n)).Added(e2.Multiplied(sin(pi * k / n)))
        y = r_in * radial.Y()
        along = (sqrt(r_cyl**2 - y**2) - start.Z() - r_in * radial.Z()) / axis.Z()
        center = start.Added(axis.Multiplied(along))
        inner.SetValue(k + 1, gp_Pnt(center.Added(radial.Multiplied(r_in))))
        outer.SetValue(k + 1, gp_Pnt(center.Added(radial.Multiplied(r_out))))
        params.SetValue(k + 1, k / n)
    curves = []
    for points in (inner, outer):
        fit = GeomAPI_Interpolate(points, params, False, 1e-9)
        fit.Perform()
        curves.append(fit.Curve())
    c_in, c_out = curves
    poles = Array2_gp_Pnt(1, 2, 1, c_in.NbPoles())
    for j in range(1, c_in.NbPoles() + 1):
        poles.SetValue(1, j, c_out.Pole(j))
        poles.SetValue(2, j, c_in.Pole(j))
    u_knots, u_mults = Array1_double(1, 2), Array1_int(1, 2)
    u_knots.SetValue(1, 0.0)
    u_knots.SetValue(2, 1.0)
    u_mults.Init(2)
    surface = Geom_BSplineSurface(poles, u_knots, c_in.Knots(), u_mults, c_in.Multiplicities(), 1, c_in.Degree())
    corners = [gp_Pnt2d(0, 0), gp_Pnt2d(1, 0), gp_Pnt2d(1 - drift, 1), gp_Pnt2d(0, 1)]
    wire = BRepBuilderAPI_MakeWire()
    for a, b in zip(corners, corners[1:] + corners[:1], strict=True):
        line = Geom2d_Line(a, gp_Dir2d(b.X() - a.X(), b.Y() - a.Y()))
        wire.Add(BRepBuilderAPI_MakeEdge(line, surface, 0.0, a.Distance(b)).Edge())
    cope = BRepBuilderAPI_MakeFace(surface, wire.Wire(), True).Face()
    BRepLib.BuildCurves3d_s(cope)
    cylinder = gp_Cylinder(gp_Ax3(gp_Pnt(58, 0, 0), gp_Dir(-1, 0, 0), gp_Dir(0, 0, 1)), r_cyl)
    u0 = 0.0 if cylinder.Position().YDirection().Y() > 0 else pi
    return cope, BRepBuilderAPI_MakeFace(cylinder, u0, u0 + pi, 0.0, 116.0).Face()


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

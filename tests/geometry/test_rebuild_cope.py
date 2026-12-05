"""The skill's recipe for a coped tube (gusset:gusset-task, "Rebuild every STEP"), on synthetic geometry: a round
tube leaning 18.55° onto a cross tube, coped square to its wall with the bore edge on the cross tube's OD. The
"STEP" is that tube with every face a B-spline (as another CAD program may write it); the rebuild is two
cylinders cut by one ruled spline slab through exact points on both edges. It must pass the comparison with the
spline cope as its only spline face, and it must overlap the cross tube by the same volume as the source."""

from __future__ import annotations

import math
from importlib import metadata

import pytest
from build123d import Plane, Solid, Vector

from gusset.processes import rebuild

RO, RI, RP = 15.875, 12.827, 15.875
LEAN = math.radians(18.55)
D = Vector(-math.sin(LEAN), 0, -math.cos(LEAN))  # down the tube, towards the cross tube (axis X at the origin)
BASE = Vector(0, 0, 0) - D * 30.0  # a point on the tube's axis 30 mm above the cross tube's axis
# Gusset's OCCT build (pyproject.toml) finds the exact-contact overlap; PyPI's, which a Mac without a patched wheel
# keeps, does not.
PATCHED = "+frk2." in metadata.version("cadquery-ocp-novtk")


def _closed(points):
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeEdge
    from OCP.collections import HArray1_double, HArray1_gp_Pnt
    from OCP.GeomAPI import GeomAPI_Interpolate
    from OCP.gp import gp_Pnt

    n = len(points)
    pts, par = HArray1_gp_Pnt(1, n), HArray1_double(1, n + 1)
    for i, p in enumerate(points):
        pts.SetValue(i + 1, gp_Pnt(*p))
    for i in range(n + 1):
        par.SetValue(i + 1, 2 * math.pi * i / n)
    it = GeomAPI_Interpolate(pts, par, True, 1e-9)
    it.Perform()
    return BRepBuilderAPI_MakeEdge(it.Curve()).Edge()


def coped_tube(n: int = 180):
    """The tube, 150 mm along D from 120 mm above BASE, coped at the cross tube."""
    from OCP.BRepFill import BRepFill
    from OCP.BRepPrimAPI import BRepPrimAPI_MakePrism
    from OCP.gp import gp_Vec

    top = BASE - D * 120.0
    plane = Plane(origin=top, z_dir=D)
    tube = Solid.make_cylinder(RO, 160, plane) - Solid.make_cylinder(RI, 160, plane)
    e2 = Vector(0, 1, 0)
    e1 = e2.cross(D).normalized()
    inner, outer = [], []
    for k in range(n):
        f = 2 * math.pi * k / n
        rad = e1 * math.cos(f) + e2 * math.sin(f)
        y = RI * rad.Y
        z = math.sqrt(RP * RP - y * y)  # the bore edge rides on the cross tube's OD
        c = BASE + D * ((z - BASE.Z - RI * rad.Z) / D.Z)
        inner.append(tuple(c + rad * 11.0))
        outer.append(tuple(c + rad * 17.0))
    face = BRepFill.Face_s(_closed(inner), _closed(outer))
    slab = Solid(BRepPrimAPI_MakePrism(face, gp_Vec(*(D * 40))).Shape())
    return (tube - slab).solids().sort_by(lambda s: s.volume)[-1]


def all_splines(shape):
    from OCP.BRepBuilderAPI import BRepBuilderAPI_NurbsConvert

    return Solid(BRepBuilderAPI_NurbsConvert(shape.wrapped, True).Shape())


def test_the_cope_recipe_matches_an_all_spline_step():
    built = coped_tube()
    step = all_splines(built)
    out = rebuild.compare(built.wrapped, step.wrapped)
    assert out["passed"], out
    assert out["spline_faces_step"] == out["faces_step"] and out["spline_faces_rebuild"] == 1
    assert out["face_kinds_rebuild"].get("Cylinder", 0) >= 2


def test_the_rebuilt_cope_is_a_sound_boolean_operand():
    """Off exact contact the Boolean finds the cope's real overlap with a hollow cross tube, for any number of cope
    points. Exact contact (the bore edge on the OD, as designed) is the interference check's test below."""
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Common

    def overlap(n, dz):
        plane = Plane(origin=(-100, 0, dz), z_dir=(1, 0, 0))
        cross = Solid.make_cylinder(RP, 200, plane) - Solid.make_cylinder(RI, 200, plane)
        op = BRepAlgoAPI_Common(coped_tube(n).wrapped, cross.wrapped)
        op.Build()
        return rebuild._volume(op.Shape(), 1e-6)

    for n in (90, 180):
        assert overlap(n, -0.05) > overlap(n, -0.2) > 1.0  # mm³, and less as the cross tube moves away


@pytest.mark.xfail(not PATCHED, strict=True, reason="PyPI's OCCT 8.0.1 misses this overlap: its Common is empty")
def test_the_interference_check_catches_the_exact_contact_overlap():
    """At exact contact (the bore edge on the cross tube's OD) the cope overlaps the cross tube by about 17.1 mm³.
    PyPI's OCCT does not split the section curve where it leaves the bore edge, which lies on both tubes, and its
    Common is empty; Gusset's build (frk2/OCCT 62897471d2) finds it, with the faces of both."""
    from gusset.assembly.solve import overlap

    plane = Plane(origin=(-100, 0, 0), z_dir=(1, 0, 0))
    cross = Solid.make_cylinder(RP, 200, plane) - Solid.make_cylinder(RI, 200, plane)
    tube = coped_tube()
    found = overlap(tube.wrapped, cross.wrapped)
    assert found is not None and found["volume"] == pytest.approx(17.0992, abs=1e-3)
    assert found["faces_a"] and found["faces_b"]

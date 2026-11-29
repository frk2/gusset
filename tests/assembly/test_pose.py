"""Pose math for every joint type: hand-computed transforms, build123d's connect_to, flips,
offsets, either direction through the tree and loop closure."""

import random

import pytest

from gusset.assembly import pose
from gusset.assembly.frames import make_frame


def pt(t, xyz):
    from OCP.gp import gp_Pnt

    p = gp_Pnt(*xyz).Transformed(t)
    return (p.X(), p.Y(), p.Z())


def close(a, b, tol=1e-6):
    return all(abs(x - y) <= tol for x, y in zip(a, b, strict=True))


def joint(type_, fa, fb, values=None, offset=(0, 0, 0), offset_rotate=(0, 0, 0), flipped=False):
    return {"type": type_, "frame_a": fa, "frame_b": fb, "values": values or {}, "offset": list(offset),
            "offset_rotate": list(offset_rotate), "flipped": flipped}


Z = make_frame((0, 0, 0), (0, 0, 1), "axis")


# ------------------------------------------------------------------ hand-computed transforms


def test_rigid_puts_b_frame_on_a_frame():
    fa = make_frame((10, 0, 5), (0, 0, 1), "plane")
    fb = make_frame((1, 2, 3), (0, 0, 1), "plane")
    t = pose.child_placement(pose.identity(), joint("rigid", fa, fb))
    assert close(pt(t, (1, 2, 3)), (10, 0, 5))  # b's frame origin lands on a's
    assert close(pt(t, (0, 0, 0)), (9, -2, 2))  # pure translation by (9, -2, 2)


def test_revolute_turns_about_a_axis():
    fa = make_frame((5, 5, 0), (0, 0, 1), "axis")
    t = pose.child_placement(pose.identity(), joint("revolute", fa, Z, {"angle": 90}))
    # b's point (1, 0, 0) is 1 mm along a's x; a quarter turn about z puts it 1 mm along y
    assert close(pt(t, (1, 0, 0)), (5, 6, 0))
    assert close(pt(t, (0, 0, 7)), (5, 5, 7))


def test_revolute_about_a_tilted_axis():
    fa = make_frame((0, 0, 0), (1, 0, 0), "axis")  # axis along +X; build123d's default x is +Z
    assert close(fa["x"], (0, 0, 1))
    t = pose.child_placement(pose.identity(), joint("revolute", fa, Z, {"angle": 90}))
    # b's z (0, 0, 1) maps to a's z = +X; b's x maps to a's x (+Z) turned 90 deg about +X = -Y
    assert close(pt(t, (0, 0, 1)), (1, 0, 0))
    assert close(pt(t, (1, 0, 0)), (0, -1, 0))


def test_linear_slides_along_a_axis():
    fa = make_frame((-60, -30, 10), (1, 0, 0), "axis")
    fb = make_frame((0, 0, 0), (1, 0, 0), "axis")
    t = pose.child_placement(pose.identity(), joint("linear", fa, fb, {"position": 12.5}))
    assert close(pt(t, (0, 0, 0)), (-47.5, -30, 10))
    assert close(pt(t, (0, 0, 1)), (-47.5, -30, 11))  # same frames: no rotation


def test_cylindrical_turns_and_slides():
    fa = make_frame((30, -25, 10), (0, 0, 1), "axis")
    fb = make_frame((0, 0, 30), (0, 0, 1), "axis")
    t = pose.child_placement(pose.identity(), joint("cylindrical", fa, fb, {"angle": 180, "position": 5}))
    assert close(pt(t, (0, 0, 30)), (30, -25, 15))
    assert close(pt(t, (1, 0, 30)), (29, -25, 15))


def test_ball_rotates_intrinsic_xyz_about_a_point():
    fa = make_frame((40, 30, 18), (0, 0, 1), "point", x=(1, 0, 0))
    fb = make_frame((0, 0, 0), (0, 0, 1), "point", x=(1, 0, 0))
    t = pose.child_placement(pose.identity(), joint("ball", fa, fb, {"rx": 90, "ry": 0, "rz": 0}))
    assert close(pt(t, (0, 0, 0)), (40, 30, 18))
    assert close(pt(t, (0, 0, 10)), (40, 20, 18))  # stick along +Z tips to -Y about +X
    t = pose.child_placement(pose.identity(), joint("ball", fa, fb, {"rx": 90, "ry": 90, "rz": 0}))
    # intrinsic: about X, then about the turned Y (= global Z): +Z -> -Y stays -Y... point (10,0,0) -> ?
    rx = pose.rotation_xyz(90, 0, 0)
    ry = pose.rotation_xyz(0, 90, 0)
    assert close(pt(t, (10, 0, 0)), pt(pose.mul(pose.translation(40, 30, 18), rx, ry), (10, 0, 0)))


def test_flip_opposes_z_axes():
    top = make_frame((0, 0, 8), (0, 0, 1), "plane")
    bottom = make_frame((0, 0, 0), (0, 0, -1), "plane")
    t = pose.child_placement(pose.identity(), joint("rigid", top, bottom, flipped=True))
    assert close(pt(t, (0, 0, 0)), (0, 0, 8))
    assert close(pt(t, (0, 0, 5)), (0, 0, 13))  # b sits on top, not hanging below


def test_offset_moves_along_a_frame():
    fa = make_frame((0, 0, 2), (0, 0, 1), "axis")
    t = pose.child_placement(pose.identity(), joint("rigid", fa, Z, offset=(0, 0, -2)))
    assert close(pt(t, (0, 0, 0)), (0, 0, 0))
    t = pose.child_placement(pose.identity(), joint("rigid", fa, Z, offset_rotate=(0, 0, 90)))
    assert close(pt(t, (1, 0, 0)), (0, 1, 2))


def test_inverse_direction_is_consistent():
    rnd = random.Random(3)
    for type_, values in (("rigid", {}), ("revolute", {"angle": 33}), ("linear", {"position": 7}),
                          ("cylindrical", {"angle": 200, "position": -3}), ("ball", {"rx": 10, "ry": -20, "rz": 5})):
        fa = make_frame([rnd.uniform(-9, 9) for _ in range(3)], [rnd.uniform(-1, 1) for _ in range(3)], "axis")
        fb = make_frame([rnd.uniform(-9, 9) for _ in range(3)], [rnd.uniform(-1, 1) for _ in range(3)], "axis")
        j = joint(type_, fa, fb, values, offset=(1, 2, 3), flipped=True)
        pa = pose.placement((5, -4, 2), (10, 20, 30))
        pb = pose.child_placement(pa, j)
        back = pose.child_placement(pb, j, inverse=True)
        for p in ((0, 0, 0), (10, 0, 0), (0, 3, 7)):
            assert close(pt(back, p), pt(pa, p), 1e-6), type_


def test_closure_measures_a_loop():
    rel = pose.mul(pose.translation(0, 0, 4), pose.rotation_z(30))
    c = pose.closure("cylindrical", rel)
    assert c["closes"] and c["values"]["position"] == pytest.approx(4) and c["values"]["angle"] == pytest.approx(30)
    c = pose.closure("revolute", rel)
    assert not c["closes"] and c["distance"] == pytest.approx(4)
    c = pose.closure("rigid", pose.translation(3, 4, 0))
    assert c["distance"] == pytest.approx(5) and not c["closes"]


def test_matrix_round_trip():
    t = pose.placement((1, 2, 3), (10, 20, 30))
    assert close(pose.to_list(pose.from_list(pose.to_list(t))), pose.to_list(t), 1e-8)
    d = pose.describe(t)
    assert d["position"] == [1, 2, 3] and close(d["rotation"], (10, 20, 30), 1e-4)


# ------------------------------------------------------------- against build123d connect_to


def _b3d_location(t):
    from build123d import Location
    from OCP.TopLoc import TopLoc_Location

    return Location(TopLoc_Location(t))


def _same(loc, t):
    a = [loc.wrapped.Transformation().Value(r, c) for r in (1, 2, 3) for c in (1, 2, 3, 4)]
    return close(a, pose.to_list(t), 1e-6)


@pytest.mark.parametrize("seed", range(6))
def test_matches_build123d_connect_to(seed):
    from build123d import (
        Axis,
        BallJoint,
        Box,
        CylindricalJoint,
        LinearJoint,
        Location,
        Plane,
        RevoluteJoint,
        RigidJoint,
        Rotation,
    )

    rnd = random.Random(seed)

    def rnd_frame(kind="axis"):
        return make_frame([rnd.uniform(-20, 20) for _ in range(3)], [rnd.uniform(-1, 1) for _ in range(3)], kind)

    fa, fb = rnd_frame(), rnd_frame()
    pa = pose.placement([rnd.uniform(-50, 50) for _ in range(3)], [rnd.uniform(-90, 90) for _ in range(3)])
    lb = _b3d_location(pose.frame_trsf(fb))

    def parts():
        a, b = Box(1, 1, 1), Box(1, 1, 1)
        a.locate(_b3d_location(pa))
        return a, b

    loc_a = _b3d_location(pose.mul(pa, pose.frame_trsf(fa)))
    pl = Plane(loc_a)
    axis = Axis(pl.origin, pl.z_dir)

    # rigid
    a, b = parts()
    RigidJoint("j", a, loc_a).connect_to(RigidJoint("k", b, lb))
    assert _same(b.location, pose.child_placement(pa, joint("rigid", fa, fb)))
    # revolute (no angle_reference: x from the plane, as Gusset's frames)
    ang = rnd.uniform(1, 359)
    a, b = parts()
    RevoluteJoint("j", a, axis=axis, angular_range=(0, 360)).connect_to(RigidJoint("k", b, lb), angle=ang)
    assert _same(b.location, pose.child_placement(pa, joint("revolute", fa, fb, {"angle": ang})))
    # cylindrical: build123d takes its angle reference from the axis as given, so it agrees with its own
    # revolute joint only while the parent is not rotated; compare there
    pos = rnd.uniform(-10, 10)
    a, b = Box(1, 1, 1), Box(1, 1, 1)
    la = _b3d_location(pose.frame_trsf(fa))
    CylindricalJoint("j", a, axis=Axis(Plane(la).origin, Plane(la).z_dir), linear_range=(-50, 50),
                     angular_range=(0, 360)).connect_to(RigidJoint("k", b, lb), position=pos, angle=ang)
    assert _same(b.location, pose.child_placement(pose.identity(), joint("cylindrical", fa, fb,
                                                                         {"angle": ang, "position": pos})))
    # ball
    angles = tuple(rnd.uniform(-60, 60) for _ in range(3))
    a, b = parts()
    BallJoint("j", a, loc_a, angular_range=((-180, 180),) * 3).connect_to(RigidJoint("k", b, lb),
                                                                          angles=Rotation(*angles))
    assert _same(b.location, pose.child_placement(pa, joint("ball", fa, fb, dict(zip(("rx", "ry", "rz"), angles, strict=False)))))
    # linear: build123d keeps b's orientation; equal when a's frame is the identity orientation (axis along z)
    fz = make_frame(fa["origin"], (0, 0, 1), "axis")
    a, b = Box(1, 1, 1), Box(1, 1, 1)
    LinearJoint("j", a, axis=Axis(fz["origin"], (0, 0, 1)), linear_range=(-50, 50)).connect_to(
        RigidJoint("k", b, Location(fb["origin"])), position=pos)
    fb0 = make_frame(fb["origin"], (0, 0, 1), "axis")
    assert _same(b.location, pose.child_placement(pose.identity(), joint("linear", fz, fb0, {"position": pos})))

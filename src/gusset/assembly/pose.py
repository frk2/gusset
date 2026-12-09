"""Pose math for joints, with build123d ``connect_to`` semantics. Needs only OCP.

A joint puts side b's frame onto side a's frame and applies the joint's motion in a's frame::

    P_b * L_b * F = P_a * L_a * O * M(value)

``P`` are the components' placements, ``L`` the joint frames in each component's own
coordinates, ``O`` the joint's offset, ``F`` a half turn about x when the frames are flipped
(faces touching: z axes opposed) and ``M`` the motion:

* rigid        identity
* revolute     rotation about z by ``angle`` (deg)
* linear       translation along z by ``position`` (mm)
* cylindrical  translation along z by ``position``, then rotation about z by ``angle``
* ball         rotation by (rx, ry, rz) deg, intrinsic XYZ (build123d ``Rotation``)

This is build123d's ``connect_to`` (``RigidJoint``, ``RevoluteJoint`` without an
``angle_reference``, ``CylindricalJoint``, ``BallJoint``) when a frame's x axis is the default
x of a plane with that z (``gp_Ax3``), which is how Gusset infers frames. build123d's
``LinearJoint`` keeps the moving part's orientation; here the frames also align, so a linear
joint between two axes along z is the same and others line b's frame up with the axis.

Placements and frames travel as 12 floats (the 3x4 matrix, row major) or as frame dicts
``{"origin": [x, y, z], "z": [...], "x": [...]}``.
"""

from __future__ import annotations

import math
from typing import Any

from OCP.gp import gp_Ax1, gp_Ax3, gp_Dir, gp_EulerSequence, gp_Pnt, gp_Quaternion, gp_Trsf, gp_Vec

TOL_LENGTH = 1e-3  # mm: a loop that closes within this is consistent
TOL_ANGLE = 0.01  # degrees


# --------------------------------------------------------------------------- conversions


def identity() -> gp_Trsf:
    return gp_Trsf()


def to_list(t: gp_Trsf) -> list[float]:
    return [round(t.Value(r, c), 9) for r in (1, 2, 3) for c in (1, 2, 3, 4)]


def from_list(values: list[float]) -> gp_Trsf:
    t = gp_Trsf()
    v = [float(x) for x in values]
    t.SetValues(v[0], v[1], v[2], v[3], v[4], v[5], v[6], v[7], v[8], v[9], v[10], v[11])
    return t


def mul(*ts: gp_Trsf) -> gp_Trsf:
    out = gp_Trsf()
    for t in ts:
        out = out.Multiplied(t)
    return out


def inv(t: gp_Trsf) -> gp_Trsf:
    return t.Inverted()


def translation(x: float, y: float, z: float) -> gp_Trsf:
    t = gp_Trsf()
    t.SetTranslation(gp_Vec(x, y, z))
    return t


def rotation_xyz(rx: float, ry: float, rz: float) -> gp_Trsf:
    """build123d ``Rotation(rx, ry, rz)``: Euler angles in degrees, intrinsic XYZ."""
    q = gp_Quaternion()
    q.SetEulerAngles(gp_EulerSequence.gp_Intrinsic_XYZ, math.radians(rx), math.radians(ry), math.radians(rz))
    t = gp_Trsf()
    t.SetRotation(q)
    return t


def rotation_z(deg: float) -> gp_Trsf:
    t = gp_Trsf()
    t.SetRotation(gp_Ax1(gp_Pnt(0, 0, 0), gp_Dir(0, 0, 1)), math.radians(deg))
    return t


def placement(at=(0.0, 0.0, 0.0), rotate=(0.0, 0.0, 0.0)) -> gp_Trsf:
    """build123d ``Location(at, rotate)``."""
    return mul(translation(*at), rotation_xyz(*rotate))


def default_x(z) -> list[float]:
    """The x axis build123d's ``Plane(origin, z_dir=z)`` picks (``gp_Ax3``)."""
    d = gp_Ax3(gp_Pnt(0, 0, 0), gp_Dir(*z)).XDirection()
    return [d.X(), d.Y(), d.Z()]


def frame_trsf(frame: dict[str, Any]) -> gp_Trsf:
    """Frame (origin, z, x) in a component's coordinates -> its local-to-component transform."""
    z = frame["z"]
    x = frame.get("x") or default_x(z)
    ax3 = gp_Ax3(gp_Pnt(*frame["origin"]), gp_Dir(*z), gp_Dir(*x))
    t = gp_Trsf()
    t.SetTransformation(ax3)  # component -> frame coordinates
    return t.Inverted()


def trsf_frame(t: gp_Trsf, kind: str = "frame") -> dict[str, Any]:
    o = gp_Pnt(0, 0, 0).Transformed(t)
    z = gp_Dir(0, 0, 1).Transformed(t)
    x = gp_Dir(1, 0, 0).Transformed(t)
    return {"origin": [round(o.X(), 6), round(o.Y(), 6), round(o.Z(), 6)],
            "z": [round(z.X(), 9), round(z.Y(), 9), round(z.Z(), 9)],
            "x": [round(x.X(), 9), round(x.Y(), 9), round(x.Z(), 9)], "kind": kind}


def flip_trsf() -> gp_Trsf:
    t = gp_Trsf()
    t.SetRotation(gp_Ax1(gp_Pnt(0, 0, 0), gp_Dir(1, 0, 0)), math.pi)
    return t


# ------------------------------------------------------------------------------- joints


def motion(joint_type: str, values: dict[str, float]) -> gp_Trsf:
    if joint_type == "rigid":
        return identity()
    if joint_type == "revolute":
        return rotation_z(values.get("angle", 0.0))
    if joint_type == "linear":
        return translation(0, 0, values.get("position", 0.0))
    if joint_type == "cylindrical":
        return mul(translation(0, 0, values.get("position", 0.0)), rotation_z(values.get("angle", 0.0)))
    if joint_type == "ball":
        return rotation_xyz(values.get("rx", 0.0), values.get("ry", 0.0), values.get("rz", 0.0))
    raise ValueError(f"unknown joint type {joint_type!r}")


def joint_parts(j: dict[str, Any]) -> tuple[gp_Trsf, gp_Trsf]:
    """(L_a * O, L_b * F) of a solved joint dict (frames in each component's coordinates)."""
    la = mul(frame_trsf(j["frame_a"]), translation(*j.get("offset", (0, 0, 0))),
             rotation_xyz(*j.get("offset_rotate", (0, 0, 0))))
    lb = frame_trsf(j["frame_b"])
    if j.get("flipped"):
        lb = mul(lb, flip_trsf())
    return la, lb


def child_placement(parent: gp_Trsf, j: dict[str, Any], values: dict[str, float] | None = None,
                    inverse: bool = False) -> gp_Trsf:
    """Placement of the component the joint moves, from the placement of the one it hangs on.

    ``inverse=False``: parent is side a, the result is b. ``inverse=True``: parent is b and
    the result is a (the joint tree may reach a joint from either side)."""
    la, lb = joint_parts(j)
    m = motion(j["type"], values if values is not None else j.get("values", {}))
    if not inverse:
        return mul(parent, la, m, inv(lb))
    return mul(parent, lb, inv(m), inv(la))


def repose(solved: dict[str, Any], overrides: dict[str, dict[str, float]] | None = None) -> dict[str, gp_Trsf]:
    """Placements of every instance of a solved assembly with some joint values changed.

    ``solved`` is the kernel's assembly result (``tree`` lists the joints in solve order);
    ``overrides`` maps joint name -> values. Instances not on the tree keep their placement.
    Loop-closing joints are not re-solved (no loop solver in M3)."""
    overrides = overrides or {}
    joints = {j["name"]: j for j in solved.get("joints", [])}
    out = {i["name"]: from_list(i["placement"]) for i in solved.get("instances", []) if i.get("placement")}
    for step in solved.get("tree", []):
        j = joints[step["joint"]]
        values = dict(j.get("values", {}))
        values.update(overrides.get(j["name"], {}))
        parent = out.get(step["parent"])
        if parent is None:
            continue
        out[step["child"]] = child_placement(parent, j, values, inverse=step.get("inverse", False))
    return out


def values_for(joint: dict[str, Any], value: Any) -> dict[str, float]:
    """Joint values from what a caller passes: a number for a 1-DOF joint, (angle, position)
    for cylindrical, (rx, ry, rz) for ball, or a dict of keys."""
    t = joint["type"]
    if isinstance(value, dict):
        return {k: float(v) for k, v in value.items()}
    if t == "revolute":
        return {"angle": float(value)}
    if t == "linear":
        return {"position": float(value)}
    if t == "cylindrical":
        a, p = value
        return {"angle": float(a), "position": float(p)}
    if t == "ball":
        return dict(zip(("rx", "ry", "rz"), (float(v) for v in value), strict=True))
    return {}


def between(a: gp_Trsf, b: gp_Trsf, t: float) -> gp_Trsf:
    """The placement a fraction ``t`` of the way from ``a`` to ``b``: its translation straight, its rotation the
    shorter way round (the viewer's glide when a constraint moves a component)."""
    from OCP.gp import gp_QuaternionSLerp

    q = gp_QuaternionSLerp.Interpolate_s(a.GetRotation(), b.GetRotation(), t)
    ta, tb = a.TranslationPart(), b.TranslationPart()
    out = gp_Trsf()
    out.SetRotation(q)
    out.SetTranslationPart(gp_Vec(ta.X() + (tb.X() - ta.X()) * t, ta.Y() + (tb.Y() - ta.Y()) * t,
                                  ta.Z() + (tb.Z() - ta.Z()) * t))
    return out


# ------------------------------------------------------------------------ loop closure


def _angle_of(t: gp_Trsf) -> float:
    q = t.GetRotation()
    w = max(-1.0, min(1.0, abs(q.W())))
    return math.degrees(2 * math.acos(w))


def closure(joint_type: str, rel: gp_Trsf) -> dict[str, Any]:
    """How far ``rel`` (= (P_a L_a O)^-1 P_b L_b F, the motion a loop needs) is from a motion
    the joint allows: the joint value that comes closest and the mismatch in mm and degrees."""
    tr = rel.TranslationPart()
    tx, ty, tz = tr.X(), tr.Y(), tr.Z()
    z = gp_Dir(0, 0, 1).Transformed(rel)
    tilt = math.degrees(math.acos(max(-1.0, min(1.0, z.Z()))))
    x = gp_Dir(1, 0, 0).Transformed(rel)
    spin = math.degrees(math.atan2(x.Y(), x.X()))
    turn = _angle_of(rel)
    if joint_type == "rigid":
        dist, ang, values = math.sqrt(tx * tx + ty * ty + tz * tz), turn, {}
    elif joint_type == "revolute":
        dist, ang, values = math.sqrt(tx * tx + ty * ty + tz * tz), tilt, {"angle": spin % 360}
    elif joint_type == "linear":
        dist, ang, values = math.hypot(tx, ty), turn, {"position": tz}
    elif joint_type == "cylindrical":
        dist, ang, values = math.hypot(tx, ty), tilt, {"angle": spin % 360, "position": tz}
    elif joint_type == "ball":
        q = rel.GetRotation()
        rx, ry, rz = q.GetEulerAngles(gp_EulerSequence.gp_Intrinsic_XYZ)
        dist, ang = math.sqrt(tx * tx + ty * ty + tz * tz), 0.0
        values = {"rx": math.degrees(rx), "ry": math.degrees(ry), "rz": math.degrees(rz)}
    else:
        raise ValueError(joint_type)
    return {"distance": round(dist, 6), "angle": round(ang, 4), "values": {k: round(v, 4) for k, v in values.items()},
            "closes": dist <= TOL_LENGTH and ang <= TOL_ANGLE}


def describe(t: gp_Trsf) -> dict[str, Any]:
    """Human-readable placement: position (mm) and intrinsic XYZ rotation (deg)."""
    tr = t.TranslationPart()
    rx, ry, rz = t.GetRotation().GetEulerAngles(gp_EulerSequence.gp_Intrinsic_XYZ)

    def clean(v: float) -> float:
        v = round(v, 4)
        return 0.0 if v == 0 else v

    return {"position": [clean(tr.X()), clean(tr.Y()), clean(tr.Z())],
            "rotation": [clean(math.degrees(rx)), clean(math.degrees(ry)), clean(math.degrees(rz))]}

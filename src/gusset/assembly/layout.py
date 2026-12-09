"""How a constraint moves a component: within its degrees of freedom. Needs only OCP (pose math).

Decided with Faraz on 2026-12-08 (Scratchpad mockup "Constraints move components", all three answers A):

* **Its freedom comes from its joints.** The grounded component and one ``fixed=True`` never move. A **floating**
  component (no joint to the grounded one) moves in all six: three translations and three rotations about its own
  centre (its bounding box's, where it starts). A component on the joint tree moves only through the free values of
  the joints between it and the grounded one (a revolute's angle, a linear's position, a cylindrical's two, a ball's
  three; a rigid joint none), and what hangs on it moves with it.
* **A floating group moves as one** (decided with Faraz on 2026-12-08): components joined to each other but not to
  the grounded one hang on the group's root (the first of them in assembly.py) as on the grounded tree, and the root
  floats. One of them moves through the joints between it and the root, then the root's pose: what its own joints
  cannot reach moves the whole group (the root's tiers come after the joints').
* **Parts follow the layout.** The solver (``refsolve.py``) moves a part before it turns it, and moves a reference only
  for what no part can take (the tiers of ``refsolve``).
* **Direct and live.** Like a reference's ``near``, assembly.py keeps where a component starts (``at=``, ``rotate=``,
  a joint's ``angle=``): every solve starts there and moves it so the driving dimensions and constraints hold.

Each moving thing is an unknown of the solver: ``@<instance>`` a floating component's pose (x, y, z in mm, then a
rotation vector in degrees), ``~<joint>`` a joint's free values. ``derive`` turns them into every instance's placement
(``PLACEMENTS``), re-walking the joint tree below what moved.

Each also names other starts for the solver (``refsolve``'s seeds), so a part turns as far as it must: a floating
pose turned a quarter turn either way, or a half turn, about each world axis through its centre; a joint's angle a
quarter turn either way, or a half turn, on.
"""

from __future__ import annotations

import math
from typing import Any

import numpy as np
from OCP.gp import gp_Ax1, gp_Dir, gp_Pnt, gp_Trsf

from . import pose

PLACEMENTS = "@placements"  # the derived frames' key: instance -> its placement (gp_Trsf)
JOINT_KEYS = {"revolute": ("angle",), "linear": ("position",), "cylindrical": ("angle", "position"),
              "ball": ("rx", "ry", "rz")}
TURNS = [(axis, deg) for deg in (90.0, -90.0, 180.0) for axis in range(3)]  # the seeds' turns (see the text)


def pose_name(instance: str) -> str:
    return f"@{instance}"


def joint_name(joint: str) -> str:
    return f"~{joint}"


def words(name: str) -> str:
    """An unknown's name in words: the component, or the joint."""
    if name.startswith("@"):
        return name[1:]
    if name.startswith("~"):
        return f"joint {name[1:]}"
    return name


def rotation_about(centre, w) -> gp_Trsf:
    """A turn by the rotation vector ``w`` (degrees) about an axis through ``centre``."""
    t = gp_Trsf()
    angle = math.sqrt(sum(v * v for v in w))
    if angle > 1e-15:
        t.SetRotation(gp_Ax1(gp_Pnt(*centre), gp_Dir(*w)), math.radians(angle))
    return t


class Layout:
    """The components that can move, and how: built from the joint tree the kernel solved (``solve.solve``)."""

    def __init__(self, joints: dict[str, dict[str, Any]], tree: list[dict[str, Any]], placements: dict[str, Any],
                 floating: list[str], centres: dict[str, list[float]]):
        """``floating``: the components whose own pose moves (a lone floating one, or a floating group's root)."""
        self.joints = joints
        self.tree = tree
        self.base = dict(placements)
        self.floating = [n for n in floating if n in placements]
        self.centres = centres
        self.parent_step = {s["child"]: s for s in tree}
        self.groups = {s["parent"] for s in tree} & set(self.floating)  # the roots with components on them

    def movers(self, instance: str) -> list[str]:
        """The unknowns that move ``instance``: the free joints between it and the grounded component or its floating
        root, then that root's pose (none: it stays)."""
        out, seen, cur = [], set(), instance
        while cur in self.parent_step and cur not in seen:
            seen.add(cur)
            step = self.parent_step[cur]
            jd = self.joints[step["joint"]]
            if jd.get("dof") and jd["type"] in JOINT_KEYS:
                out.append(joint_name(step["joint"]))
            cur = step["parent"]
        if cur in self.floating:
            out.append(pose_name(cur))
        return out

    def unknowns(self, names: set[str]):
        """The solver's unknowns for these names (``movers``' names)."""
        from .refsolve import Unknown

        out = []
        for n in sorted(names):
            if n.startswith("@"):
                # a group's root moves for what the joints on it cannot do, and turns after a lone part turns
                tiers = [0.5] * 3 + [1.5] * 3 if n[1:] in self.groups else [0] * 3 + [1] * 3
                out.append(Unknown(n, [0.0] * 6, _pose_values, tiers=tiers, label=words(n), seeds=_pose_seeds))
            elif n.startswith("~"):
                jd = self.joints[n[1:]]
                keys = JOINT_KEYS[jd["type"]]
                out.append(Unknown(n, [float(jd["values"].get(k, 0.0)) for k in keys],
                                   lambda x, keys=keys: dict(zip(keys, x, strict=True)), tiers=[0] * len(keys),
                                   label=words(n), seeds=_angle_seeds if keys[0] == "angle" else None))
        return out

    def placement(self, instance: str, x: list[float]) -> gp_Trsf:
        """A floating component's placement at its pose values (from where it starts)."""
        centre = self.centres.get(instance) or [0.0, 0.0, 0.0]
        return pose.mul(pose.translation(*x[:3]), rotation_about(centre, x[3:6]), self.base[instance])

    def derive(self, frames: dict[str, Any]) -> dict[str, Any]:
        """Every instance's placement at the unknowns' values (``frames``)."""
        out = dict(self.base)
        changed: set[str] = set()
        for n in self.floating:
            f = frames.get(pose_name(n))
            if f is not None:
                out[n] = self.placement(n, f["x"])
                changed.add(n)
        for step in self.tree:
            name = joint_name(step["joint"])
            if step["parent"] not in changed and name not in frames:
                continue
            jd = self.joints[step["joint"]]
            values = {**jd["values"], **(frames.get(name) or {})}
            out[step["child"]] = pose.child_placement(out[step["parent"]], jd, values,
                                                      inverse=step.get("inverse", False))
            changed.add(step["child"])
        return {PLACEMENTS: out}


def _pose_values(x: list[float]) -> dict[str, Any]:
    return {"x": list(x)}


def _matrix(w) -> np.ndarray:
    """The rotation matrix of the rotation vector ``w`` (degrees)."""
    w = np.radians(np.asarray(w, dtype=float))
    angle = float(np.linalg.norm(w))
    if angle < 1e-15:
        return np.eye(3)
    k = w / angle
    kx = np.array([[0.0, -k[2], k[1]], [k[2], 0.0, -k[0]], [-k[1], k[0], 0.0]])
    return np.eye(3) + math.sin(angle) * kx + (1 - math.cos(angle)) * kx @ kx


def _vector(m: np.ndarray) -> list[float]:
    """The rotation vector (degrees, at most a half turn) of the rotation matrix ``m``."""
    angle = math.acos(max(-1.0, min(1.0, (float(np.trace(m)) - 1) / 2)))
    if angle < 1e-12:
        return [0.0, 0.0, 0.0]
    if math.pi - angle < 1e-6:  # a half turn: the axis from m + I
        b = (m + np.eye(3)) / 2
        k = b[:, int(np.argmax(np.diag(b)))]
    else:
        k = np.array([m[2, 1] - m[1, 2], m[0, 2] - m[2, 0], m[1, 0] - m[0, 1]])
    k = k / np.linalg.norm(k)
    return [float(v) for v in k * math.degrees(angle)]


def _pose_seeds(x: list[float]) -> list[list[float]]:
    """A floating pose's other starts: turned by each of ``TURNS`` about a world axis through its centre."""
    now = _matrix(x[3:6])
    out = []
    for axis, deg in TURNS:
        w = [0.0, 0.0, 0.0]
        w[axis] = deg
        out.append(list(x[:3]) + _vector(_matrix(w) @ now))
    return out


def _angle_seeds(x: list[float]) -> list[list[float]]:
    """A joint's other starts: its angle a quarter turn either way, or a half turn, on (a position stays)."""
    return [[x[0] + deg, *x[1:]] for deg in (90.0, -90.0, 180.0)]


def moved(before: gp_Trsf, after: gp_Trsf, centre) -> dict[str, float]:
    """How far a component moved: its centre's distance (mm) and the turn (degrees)."""
    a = gp_Pnt(*centre).Transformed(before.Inverted()).Transformed(after) if centre else None
    dist = math.dist(centre, [a.X(), a.Y(), a.Z()]) if a is not None else 0.0
    rel = pose.mul(after, before.Inverted())
    q = rel.GetRotation()
    turn = math.degrees(2 * math.acos(max(-1.0, min(1.0, abs(q.W())))))
    return {"mm": round(dist, 6), "deg": round(turn, 6)}

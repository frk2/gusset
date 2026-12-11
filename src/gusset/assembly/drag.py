"""Ctrl-drag: the user pulls a component with the mouse and it moves through its degrees of freedom. Kernel only.

Decided with Faraz on 2026-12-08 (Scratchpad mockup "Component DOF and Ctrl-drag", Q2 A and Q3 B): a Ctrl-press on a
component grabs the point under the cursor, and as the mouse moves the cursor pulls that point. The component follows
directly (no mass, no coasting), as far as its freedom lets it: the solver's unknowns are the ones that move it
(``layout.Layout.movers``: the free values of the joints between it and the grounded component, then its floating
root's pose), and every driving dimension and constraint that held keeps holding. Parts follow the layout as in a
solve: a part moves before it turns (``refsolve``'s tiers), so a free part slides in the view plane, a revolute swings
and a part on an axis slides along it and turns about it. References never move here: they stay where the last solve
put them (not at their ``near``), so a dimension or constraint through one holds too, and a component they hold fully
cannot be dragged (the error names them). On release the window writes where the drag left it into assembly.py
(``at=``, ``rotate=``, a joint's values) as one undoable step (``AssemblyToolsMixin.drag_component``).

The pull: the grabbed point ``g`` (in the component's own coordinates) and the line of sight under the cursor (a point
``o`` and a direction ``d``). Its residual is ``g``'s offset from that line, square to it, so a pull never moves a part
nearer or farther from the eye for its own sake. Each step is Gauss-Newton in the null space of the held equations'
Jacobian, the cheapest tier first (``_pull``), then the held equations made to hold again (``_settle``); a step that
does not bring the point nearer the line is halved.
"""

from __future__ import annotations

from typing import Any

import numpy as np

from . import layout as lay_mod
from . import pose

STEP = 1e-6  # the finite-difference step (mm or degrees)
HOLDS = 1e-6  # a held equation holds within this (mm or degrees)
ITERATIONS = 24  # Gauss-Newton steps per pull
MAX_TURN = 20.0  # the most a step turns (degrees): a pull far from where a part can go still turns it smoothly
CUTOFF = 1e-7  # a singular value under this (relative) is noise: a step through it would fling a value round


class DragError(ValueError):
    """A component that cannot be dragged (it has no freedom, or the assembly is not solved)."""


def centres(asm: Any, sources: dict[str, Any], placements: dict[str, Any], floating: list[str]) -> dict[str, list[float]]:
    """What each floating root turns about: its bounding box's centre where it is (its placement's origin without a
    shape)."""
    from .solve import _bbox, _located

    out: dict[str, list[float]] = {}
    for n in floating:
        shape = sources[asm.instances[n].source].shape
        if shape is not None:
            box = _bbox(_located(shape, placements[n]))
            if not box.IsVoid():
                lo, hi = box.CornerMin(), box.CornerMax()
                out[n] = [(lo.X() + hi.X()) / 2, (lo.Y() + hi.Y()) / 2, (lo.Z() + hi.Z()) / 2]
                continue
        out[n] = pose.trsf_frame(placements[n])["origin"]
    return out


class Drag:
    """One drag of ``instance``: built from the last solve's state (``solve.solve`` keeps it on ``asm.drag_state``),
    with the components where that solve put them."""

    def __init__(self, asm: Any, instance: str, grab: list[float]):
        from .annotations import _system, tolerances
        from .refsolve import REFERENCE_TIER, _System

        state = getattr(asm, "drag_state", None)
        if not state:
            raise DragError("the assembly is not solved")
        placements = state["placements"]
        if instance not in placements:
            raise DragError(f"{instance} is not placed in the assembly")
        joints, tree, floating = state["joints"], state["tree"], state["floating"]
        self.lay = lay_mod.Layout(joints, tree, placements, floating,
                                  centres(asm, state["sources"], placements, floating))
        self.instance = instance
        self.movers = self.lay.movers(instance)
        if not self.movers:
            raise DragError(f"{instance} has no freedom to move: "
                            + ("it is grounded" if asm.instances[instance].ground else
                               "it is fixed by its position" if getattr(asm.instances[instance], "fixed", False) else
                               "its joints hold it to the grounded component"))
        unknowns, equations, movers, _ = _system(asm, state["sources"], placements, tolerances(), self.lay)
        missing = set(self.movers) - movers
        unknowns += self.lay.unknowns(missing)
        self.system = _System(unknowns, self.lay.derive)
        self.x = np.array([v for u in unknowns for v in u.x0], dtype=float)
        for name, values in (state.get("references") or {}).items():  # where the solve put them, not their near
            s = self.system.slices.get(name)
            if s is not None and s.stop - s.start == len(values):
                self.x[s] = values
        self.start = self.x.copy()
        held = []
        for eq in equations:  # what held after the solve keeps holding; a conflict stays left out
            try:
                if float(np.max(np.abs(self.system.residuals(self.x, [eq])), initial=0.0)) <= 1e-4:
                    held.append(eq)
            except (ValueError, ArithmeticError):
                continue
        self.held = held
        # the values the drag may change: every component unknown's (a reference stays where the solve put it)
        self.cols = np.array([i for i, t in enumerate(self.system.tiers) if t < REFERENCE_TIER], dtype=int)
        self.tiers = np.array([self.system.tiers[i] for i in self.cols])
        self.limits = {}  # column -> (lo, hi): a joint value's limits
        for u in unknowns:
            if u.name.startswith("~"):
                jd = joints[u.name[1:]]
                for k, key in enumerate(lay_mod.JOINT_KEYS[jd["type"]]):
                    lim = (jd.get("limits") or {}).get(key)
                    if lim:
                        self.limits[self.system.slices[u.name].start + k] = (float(lim[0]), float(lim[1]))
        self.turns = {i for u in unknowns if u.name.startswith("@")
                      for i in range(self.system.slices[u.name].start + 3, self.system.slices[u.name].stop)}
        self.turns |= {self.system.slices[u.name].start + k for u in unknowns if u.name.startswith("~")
                       for k, key in enumerate(lay_mod.JOINT_KEYS[joints[u.name[1:]]["type"]]) if key != "position"}
        where = self._placement(self.x)
        p = gp_point(grab)
        local = p.Transformed(where.Inverted())
        self.grab = [local.X(), local.Y(), local.Z()]
        self.free = self._free()
        if not self.free:  # its joints could move it, but the dimensions and constraints that hold take it all
            holding = self._holding()
            raise DragError(f"{instance} has no freedom to move: it is fully constrained"
                            + (f" ({', '.join(holding)})" if holding else ""))

    # ------------------------------------------------------------------ geometry
    def _placement(self, x: np.ndarray):
        return self.system.frames(x)[lay_mod.PLACEMENTS][self.instance]

    def point(self, x: np.ndarray | None = None) -> list[float]:
        """Where the grabbed point is (world)."""
        p = gp_point(self.grab).Transformed(self._placement(self.x if x is None else x))
        return [p.X(), p.Y(), p.Z()]

    def _pull_residual(self, x: np.ndarray, o: np.ndarray, plane: np.ndarray) -> np.ndarray:
        """The grabbed point's offset from the line of sight through ``o``, on the two directions square to it
        (``plane``'s rows): along the line it is free."""
        return plane @ (np.array(self.point(x)) - o)

    def _jac(self, x: np.ndarray, fn) -> tuple[np.ndarray, np.ndarray]:
        r = fn(x)
        cols = []
        for j in self.cols:
            xj = x.copy()
            xj[j] += STEP
            cols.append((fn(xj) - r) / STEP)
        return r, (np.array(cols).T if cols else np.zeros((len(r), 0)))

    def _held(self, x: np.ndarray) -> np.ndarray:
        return self.system.residuals(x, self.held) if self.held else np.zeros(0)

    def _free(self, held: list[Any] | None = None) -> int:
        """The degrees of freedom the dragged component has left: the null space of the held equations (or of
        ``held``) on the values that move it."""
        held = self.held if held is None else held
        mine = [k for k, i in enumerate(self.cols) if any(
            self.system.slices[n].start <= i < self.system.slices[n].stop for n in self.movers)]
        if not held:
            return len(mine)
        _r, jac = self._jac(self.x, lambda v: self.system.residuals(v, held))
        null = _null(jac)
        block = null[mine, :]
        return int(np.linalg.matrix_rank(block, tol=1e-6)) if block.size else 0

    def _holding(self) -> list[str]:
        """The held dimensions and constraints without which the component could move (all that touch what moves
        it, when none does alone)."""
        touching = [eq for eq in self.held if set(eq.names) & set(self.movers)]
        alone = [eq for eq in touching if self._free([e for e in self.held if e is not eq])]
        return sorted(eq.key.split(":", 1)[-1] for eq in alone or touching)

    # ------------------------------------------------------------------ the pull
    def pull(self, origin: list[float], direction: list[float]) -> dict[str, Any]:
        """Move the component so the grabbed point comes as near as it can to the line of sight through ``origin``
        along ``direction``; the held equations keep holding. Returns ``result()``."""
        o = np.asarray(origin, dtype=float)
        d = np.asarray(direction, dtype=float)
        d = d / (np.linalg.norm(d) or 1.0)
        u = np.cross(d, [1.0, 0.0, 0.0] if abs(d[0]) < 0.9 else [0.0, 1.0, 0.0])
        u /= np.linalg.norm(u)
        plane = np.array([u, np.cross(d, u)])
        x = self.x.copy()
        for _ in range(ITERATIONS):
            r, jd = self._jac(x, lambda v: self._pull_residual(v, o, plane))
            if float(np.linalg.norm(r)) < 1e-4:
                break
            hr, hj = self._jac(x, self._held) if self.held else (np.zeros(0), np.zeros((0, len(self.cols))))
            dx = _pull(jd, r, hj, self.tiers)
            if not np.any(dx):
                break
            big = max((abs(dx[k]) for k, i in enumerate(self.cols) if i in self.turns), default=0.0)
            if big > MAX_TURN:
                dx = dx * (MAX_TURN / big)
            norm, alpha, moved = float(r @ r), 1.0, False
            while alpha >= 1.0 / 64:
                trial = x.copy()
                trial[self.cols] += alpha * dx
                trial = self._clamp(trial)
                try:
                    trial = self._settle(trial)
                    rt = self._pull_residual(trial, o, plane)
                except (ValueError, ArithmeticError):
                    alpha /= 2
                    continue
                if float(rt @ rt) < norm - 1e-12:
                    x, moved = trial, True
                    break
                alpha /= 2
            if not moved:
                break
        self.x = x
        return self.result()

    def _clamp(self, x: np.ndarray) -> np.ndarray:
        for i, (lo, hi) in self.limits.items():
            x[i] = min(hi, max(lo, x[i]))
        return x

    def _settle(self, x: np.ndarray) -> np.ndarray:
        """The held equations made to hold again after a step (least-norm Gauss-Newton on the component values)."""
        if not self.held:
            return x
        for _ in range(12):
            r, jac = self._jac(x, self._held)
            if float(np.max(np.abs(r), initial=0.0)) <= HOLDS * 1e-2:
                return x
            dx = _lsq(jac, -r)
            if not np.any(dx):
                break
            x = x.copy()
            x[self.cols] += dx
            x = self._clamp(x)
        if float(np.max(np.abs(self._held(x)), initial=0.0)) > HOLDS * 10:
            raise ArithmeticError("the held equations do not hold there")
        return x

    # ------------------------------------------------------------------ results
    def placements(self) -> dict[str, Any]:
        return self.system.frames(self.x)[lay_mod.PLACEMENTS]

    def result(self) -> dict[str, Any]:
        """Every component the drag moved (its placement list), the grabbed point, and how far it moved and turned."""
        now = self.placements()
        base = self.lay.base
        moved = {n: pose.to_list(t) for n, t in now.items()
                 if n in base and any(abs(a - b) > 1e-9 for a, b in zip(pose.to_list(t), pose.to_list(base[n]),
                                                                          strict=True))}
        way = lay_mod.moved(base[self.instance], now[self.instance], self.point(self.start))
        return {"instance": self.instance, "placements": moved, "point": self.point(), "free": self.free,
                "moved": way}

    def changes(self) -> dict[str, Any]:
        """What the drag changes in assembly.py: each floating root's new ``at`` and ``rotate`` (where it is now:
        the next solve starts there and its constraints already hold), and each joint's new values."""
        poses: dict[str, Any] = {}
        joints: dict[str, Any] = {}
        now = self.placements()
        for u in self.system.unknowns:
            s = self.system.slices[u.name]
            if not np.any(np.abs(self.x[s] - self.start[s]) > 1e-9):
                continue
            if u.name.startswith("@"):
                where = pose.describe(now[u.name[1:]])
                poses[u.name[1:]] = {"at": where["position"], "rotate": where["rotation"]}
            elif u.name.startswith("~"):
                keys = lay_mod.JOINT_KEYS[self.lay.joints[u.name[1:]]["type"]]
                joints[u.name[1:]] = {k: round(float(v), 4) + 0.0 for k, v in zip(keys, self.x[s], strict=True)}
        return {"poses": poses, "joints": joints}


def gp_point(p):
    from OCP.gp import gp_Pnt

    return gp_Pnt(float(p[0]), float(p[1]), float(p[2]))


def _null(jac: np.ndarray) -> np.ndarray:
    """An orthonormal basis of the null space of ``jac`` (its columns)."""
    n = jac.shape[1]
    if not jac.size:
        return np.eye(n)
    _u, s, vt = np.linalg.svd(jac)
    tol = 1e-6 * max(1.0, float(s[0]) if len(s) else 0.0)
    rank = int(np.sum(s > tol))
    return vt[rank:].T


def _lsq(m: np.ndarray, b: np.ndarray) -> np.ndarray:
    if not m.size:
        return np.zeros(m.shape[1])
    u, s, vt = np.linalg.svd(m, full_matrices=False)
    keep = s > CUTOFF * max(1.0, float(s[0]) if len(s) else 0.0)
    return vt[keep].T @ ((u[:, keep].T @ b) / s[keep])


def _pull(jd: np.ndarray, r: np.ndarray, hj: np.ndarray, tiers: np.ndarray) -> np.ndarray:
    """The step that brings the pull's residual ``r`` nearest zero while the held equations (Jacobian ``hj``) stay as
    they are: in their null space, each tier taking only what the cheaper ones cannot (a part moves before it
    turns), the least it can."""
    n = jd.shape[1]
    dx = np.zeros(n)
    target = -r
    taken = np.zeros((len(r), 0))  # what the cheaper tiers can do (an orthonormal basis of their pull)
    for level in sorted(set(tiers.tolist())):
        off = np.flatnonzero(tiers > level)
        rows = [hj] if hj.size else []
        if len(off):
            sel = np.zeros((len(off), n))
            sel[np.arange(len(off)), off] = 1.0
            rows.append(sel)
        basis = _null(np.vstack(rows)) if rows else np.eye(n)
        if not basis.size:
            continue
        a = jd @ basis
        rest = target - jd @ dx
        if taken.size:
            rest = rest - taken @ (taken.T @ rest)
        step = basis @ _lsq(a, rest)
        dx += step
        u, s, _vt = np.linalg.svd(a, full_matrices=False)
        taken = u[:, s > CUTOFF * max(1.0, float(s[0]) if len(s) else 0.0)]
    return dx


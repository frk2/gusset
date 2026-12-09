"""The solver that places floating reference geometry, and moves components within their freedom: Gauss-Newton with
minimum-norm steps. Pure Python and numpy.

Each reference (``references.py``) has a few free values (its unknowns, in mm and degrees) and starts where the user
put it (``near``). Each driving dimension or constraint that touches one is an equation: residuals that are zero when
it holds (``annotations.py`` builds them from ``measure.py``'s math, so the solver holds exactly what the kernel
measures). The solver adds the equations one at a time, in the file's order: an equation that cannot hold with the
ones before it is left out and reported as a conflict, so the last dimension added is the one that is refused, as in
a sketch. Each step is the least-squares step of least norm, so a reference moves the least it can, and the values
no equation fixes stay where they started. At the solution, the Jacobian's null space says how many degrees of freedom
each reference has left.

Components move too (decided with Faraz on 2026-12-08, Scratchpad mockup "Constraints move components", all three
answers A): a floating component's pose and the free values of the joints that hang a component on the grounded one
are unknowns as well (``layout.py``). Each value has a **tier**: a component's translations and joint values (0), a
floating group root's translations (0.5: after the joints on it), a floating component's rotations (1), a group
root's (1.5), the references (2). A step is the least-squares step that uses the costlier tiers
only for what the cheaper ones cannot do (each the least it can): parts move before they turn, and references are the
layout, moved only for what no part can take.

A part may have to turn far (decided 2026-12-08 for "Solver can't rotate a floating component"): where two directions
are square, a cross product is at its largest and a dot product at zero, flat in every direction a turn can take, so
Gauss-Newton from there cannot start turning a part (a shaft at 90° to the axis it must be coaxial with). An unknown
may name other starts (``seeds``: a floating pose turned a quarter or half turn about each axis, a joint's angle a
quarter or half turn on): when an equation does not hold from where the parts are, or holds only by moving a
reference, the solver tries again from each, and keeps the result that moves the references least, then turns the
parts least, then moves them least. An equation that still does not hold is over-defined only where nothing left
free can change it (``_fixed_for``: the parts it moves, moved within what the other equations leave them, leave it
the same); where a part's freedom does change it, the solver only did not reach it, and says so, naming the part
(``Result.unreached``).

OCCT has no general 3D constraint solver, and OCP cannot pass Python equations to OCCT's ``math_NewtonFunctionSetRoot``
(its classes cannot be subclassed from Python): decided with Faraz on 2026-12-06 (Q1 of "Floating references").
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import numpy as np

STEP = 1e-6  # the finite-difference step (mm or degrees)
HOLDS = 1e-6  # an equation holds when every residual is within this (mm or degrees)
ITERATIONS = 60


@dataclass
class Unknown:
    """A reference's free values: ``x0`` where it starts; ``place(x)`` its world frame at ``x``. One placed on another
    (a point on a reference plane) names it ``host``, listed before it, and is placed ``place(x, host_frame)``: it moves
    with its plane."""

    name: str
    x0: list[float]
    place: Callable[..., dict[str, Any]]
    host: str | None = None  # the frame it is placed on (another unknown's, or ``derive``'s), passed to ``place``
    tiers: list[int] | None = None  # each value's tier (see the module's text); None: a reference's (2)
    label: str = ""  # in words, for a conflict's message (its name when blank)
    seeds: Callable[[list[float]], list[list[float]]] | None = None  # other starts from these values (see the text)


@dataclass
class Equation:
    """A driving dimension or constraint: ``residual(frames)`` (the references' world frames by name) is zero where
    it holds. Raises ``ValueError`` (or an ``ArithmeticError``) where it cannot be measured (planes that cross)."""

    key: str
    names: tuple[str, ...]
    residual: Callable[[dict[str, dict[str, Any]]], list[float]]


@dataclass
class Result:
    frames: dict[str, dict[str, Any]]
    values: dict[str, list[float]]
    free: dict[str, int]  # degrees of freedom each reference has left
    held: list[str] = field(default_factory=list)  # the equations that hold
    conflicts: dict[str, str] = field(default_factory=dict)  # the equations left out, and why
    errors: dict[str, str] = field(default_factory=dict)  # equations that cannot be measured at the start
    group_free: dict[str, int] = field(default_factory=dict)  # the freedom left to each group's references together
    derived: dict[str, Any] = field(default_factory=dict)  # what ``derive`` gave at the solution
    unreached: dict[str, str] = field(default_factory=dict)  # of the conflicts, those a part with freedom left did not
    # reach (the solver found no place for it where the equation holds): not over-defined


REFERENCE_TIER = 2


class _System:
    def __init__(self, unknowns: list[Unknown], derive: Callable[[dict[str, Any]], dict[str, Any]] | None = None):
        self.unknowns = unknowns
        self.derive = derive
        self.slices: dict[str, slice] = {}
        self.tiers: list[int] = []
        i = 0
        for u in unknowns:
            self.slices[u.name] = slice(i, i + len(u.x0))
            self.tiers += list(u.tiers) if u.tiers is not None else [REFERENCE_TIER] * len(u.x0)
            i += len(u.x0)
        self.size = i

    def frames(self, x: np.ndarray) -> dict[str, dict[str, Any]]:
        out: dict[str, Any] = {}
        later = []
        for u in self.unknowns:
            vals = list(x[self.slices[u.name]])
            if u.host is None:
                out[u.name] = u.place(vals)
            elif u.host in out:
                out[u.name] = u.place(vals, out[u.host])
            else:
                later.append((u, vals))
        if self.derive is not None:
            out.update(self.derive(out))
        while later:  # placed on what derive gives (a part's face), or on one of those
            left = [(u, vals) for u, vals in later if u.host not in out]
            for u, vals in later:
                if u.host in out:
                    out[u.name] = u.place(vals, out[u.host])
            if len(left) == len(later):
                raise ValueError(f"{left[0][0].name}: its plane {left[0][0].host!r} is not placed")
            later = left
        return out

    def residuals(self, x: np.ndarray, equations: list[Equation]) -> np.ndarray:
        frames = self.frames(x)
        out: list[float] = []
        for eq in equations:
            out += [float(r) for r in eq.residual(frames)]
        return np.array(out, dtype=float)

    def jacobian(self, x: np.ndarray, equations: list[Equation], r: np.ndarray) -> np.ndarray:
        cols = []
        for j in range(self.size):
            xj = x.copy()
            xj[j] += STEP
            cols.append((self.residuals(xj, equations) - r) / STEP)
        return np.array(cols).T if cols else np.zeros((len(r), 0))


def _newton(system: _System, x: np.ndarray, equations: list[Equation]) -> tuple[np.ndarray, np.ndarray]:
    """Damped Gauss-Newton from ``x``: the residuals' least squares, each step the least-norm one."""
    r = system.residuals(x, equations)
    for _ in range(ITERATIONS):
        if not len(r) or np.max(np.abs(r)) <= HOLDS * 1e-3:
            break
        try:
            jac = system.jacobian(x, equations, r)
        except (ValueError, ArithmeticError):  # at the edge of where an equation can be measured: stop here
            break
        dx = _step(jac, r, system.tiers)
        if not np.all(np.isfinite(dx)):
            break
        norm = float(r @ r)
        alpha, moved = 1.0, False
        while alpha >= 1.0 / 1024:
            trial = x + alpha * dx
            try:
                rt = system.residuals(trial, equations)
            except (ValueError, ArithmeticError):  # a step that makes an equation unmeasurable: a shorter one
                alpha /= 2
                continue
            if float(rt @ rt) < norm:
                x, r, moved = trial, rt, True
                break
            alpha /= 2
        if not moved or float(np.max(np.abs(alpha * dx))) < 1e-12:
            break
    return x, r


def _lsq(m: np.ndarray, b: np.ndarray, cutoff: float) -> np.ndarray:
    """The least-norm least-squares solution of ``m @ x = b``, singular values under ``cutoff`` (absolute) dropped."""
    if not m.size:
        return np.zeros(m.shape[1])
    u, s, vt = np.linalg.svd(m, full_matrices=False)
    keep = s > cutoff
    return vt[keep].T @ ((u[:, keep].T @ b) / s[keep])


def _step(jac: np.ndarray, r: np.ndarray, tiers: list[int]) -> np.ndarray:
    """The least-squares step for ``jac @ dx = -r`` in which each tier, costliest first, takes only what the cheaper
    tiers together cannot, the least it can (one tier: the plain least-norm step)."""
    levels = sorted(set(tiers))
    # absolute: what a cheaper tier took leaves only noise, and so does a value where the residual is flat (a turn at
    # 90°: its finite difference is noise, and a step through it would fling the value round)
    cutoff = 1e-7 * max(1.0, float(np.abs(jac).max())) if jac.size else 0.0
    if len(levels) <= 1:
        return _lsq(jac, -r, cutoff)
    tiers_a = np.array(tiers)
    target = -r
    dx = np.zeros(jac.shape[1])
    for k in range(len(levels) - 1, -1, -1):
        idx = np.flatnonzero(tiers_a == levels[k])
        cheaper = np.flatnonzero(tiers_a < levels[k])
        jk = jac[:, idx]
        if len(cheaper):
            a = jac[:, cheaper]
            u, s, _vt = np.linalg.svd(a, full_matrices=False)
            basis = u[:, s > cutoff]
            proj = np.eye(len(r)) - basis @ basis.T  # square to what the cheaper tiers can do
            dk = _lsq(proj @ jk, proj @ target, cutoff)
        else:
            dk = _lsq(jk, target, cutoff)
        dx[idx] = dk
        target = target - jk @ dk
    return dx


def _free(system: _System, x: np.ndarray, equations: list[Equation],
          groups: dict[str, list[str]] | None = None) -> tuple[dict[str, int], dict[str, int]]:
    """The degrees of freedom each reference has left (the rank of the Jacobian's null space on its own values), and
    each group's (on all its references' values together: a chain of lines joined end to end moves as one)."""
    groups = {k: [n for n in v if n in system.slices] for k, v in (groups or {}).items()}
    if not equations:
        own = {u.name: len(u.x0) for u in system.unknowns}
        return own, {k: sum(own[n] for n in v) for k, v in groups.items()}
    try:
        r = system.residuals(x, equations)
        jac = system.jacobian(x, equations, r)
    except (ValueError, ArithmeticError):
        own = {u.name: len(u.x0) for u in system.unknowns}
        return own, {k: sum(own[n] for n in v) for k, v in groups.items()}
    _, s, vt = np.linalg.svd(jac) if jac.size else (None, np.zeros(0), np.eye(system.size))
    tol = 1e-6 * max(1.0, float(s[0]) if len(s) else 0.0)
    rank = int(np.sum(s > tol))
    null = vt[rank:].T  # (size, size - rank)

    def left(names: list[str]) -> int:
        rows = [i for n in names for i in range(system.size)[system.slices[n]]]
        block = null[rows, :]
        return int(np.linalg.matrix_rank(block, tol=1e-6)) if block.size else 0

    return {u.name: left([u.name]) for u in system.unknowns}, {k: left(v) for k, v in groups.items()}


def _holds(r: np.ndarray) -> bool:
    return not len(r) or float(np.max(np.abs(r))) <= HOLDS


def _cost(system: _System, x0: np.ndarray, x: np.ndarray) -> tuple[float, ...]:
    """How far a solution moved from ``x0``, costliest tier first (the references, the turns, the moves)."""
    tiers = np.array(system.tiers)
    d = x - x0
    return tuple(round(float(np.linalg.norm(d[tiers == k])), 6) for k in sorted(set(system.tiers), reverse=True))


def _reach(system: _System, x: np.ndarray, equations: list[Equation], eq: Equation) -> tuple[np.ndarray, np.ndarray]:
    """``_newton`` for ``equations`` (the last ``eq``, the one added) from ``x``, and where it does not hold, or holds
    only by moving a reference, again from each seed of the unknowns ``eq`` moves (see the module's text)."""
    trial, r = _newton(system, x, equations)
    seeded = [u for u in system.unknowns if u.seeds is not None and u.name in eq.names]
    tiers = np.array(system.tiers)
    if not seeded or (_holds(r) and not np.any(np.abs((trial - x)[tiers == REFERENCE_TIER]) > 1e-9)):
        return trial, r
    found = [(trial, r)] if _holds(r) else []
    for u in seeded:
        sl = system.slices[u.name]
        for values in u.seeds(list(x[sl])):
            start = x.copy()
            start[sl] = values
            try:
                t, rt = _newton(system, start, equations)
            except (ValueError, ArithmeticError):
                continue
            if _holds(rt):
                found.append((t, rt))
    return min(found, key=lambda f: _cost(system, x, f[0])) if found else (trial, r)


PROBE = 10.0  # mm or degrees: how far ``_fixed_for`` moves a part's value to see whether an equation follows


def _fixed_for(system: _System, x: np.ndarray, held: list[Equation], eq: Equation, names: list[str]) -> bool:
    """Whether ``eq`` is the same wherever the parts ``names`` go while ``held`` hold: each moved to its seeds and
    ``PROBE`` either way in each value, then put back on ``held``. Then the freedom they have left cannot serve it,
    and it over-defines them; else the solver only did not reach it."""
    try:
        r0 = system.residuals(x, [eq])
    except (ValueError, ArithmeticError):
        return True
    starts = []
    for n in names:
        u = next(u for u in system.unknowns if u.name == n)
        sl = system.slices[n]
        for values in (u.seeds(list(x[sl])) if u.seeds else []):
            start = x.copy()
            start[sl] = values
            starts.append(start)
        for i in range(sl.start, sl.stop):
            for d in (PROBE, -PROBE):
                start = x.copy()
                start[i] += d
                starts.append(start)
    for start in starts:
        try:
            t, r = _newton(system, start, held)
            # by how far it is off (a part turned over flips a distance's sign, not how far it is)
            if _holds(r) and abs(float(np.linalg.norm(system.residuals(t, [eq]))) - float(np.linalg.norm(r0))) > 1e-4:
                return False
        except (ValueError, ArithmeticError):
            continue
    return True


def solve(unknowns: list[Unknown], equations: list[Equation], groups: dict[str, list[str]] | None = None,
          derive: Callable[[dict[str, Any]], dict[str, Any]] | None = None) -> Result:
    """Place the references (and move the components) so the equations hold, adding them one at a time (see the
    module's text). ``groups``: references whose freedom is also counted together (``Result.group_free``).
    ``derive(frames)``: more entries for the frames the equations read, from the unknowns' own (the components'
    placements from their poses and joint values)."""
    system = _System(unknowns, derive)
    labels = {u.name: u.label or u.name for u in unknowns}
    parts = {u.name for u in unknowns if u.tiers is not None and REFERENCE_TIER not in u.tiers}
    x = np.array([v for u in unknowns for v in u.x0], dtype=float)
    held: list[Equation] = []
    conflicts: dict[str, str] = {}
    unreached: dict[str, str] = {}
    errors: dict[str, str] = {}
    for eq in equations:
        try:
            system.residuals(x, [eq])
        except (ValueError, ArithmeticError) as exc:
            errors[eq.key] = str(exc)
            continue
        trial, r = _reach(system, x, [*held, eq], eq)
        if not _holds(r):
            free, _ = _free(system, x, held)
            loose = sorted(n for n in eq.names if n in parts and free.get(n, 0))
            if loose and not _fixed_for(system, x, held, eq, loose):  # a part that can still move did not get there: not reached, not over-defined
                turns = [n for n in loose  # a floating pose: it turns (a lone part's tier 1, a group root's 1.5)
                         if any(0 < t < REFERENCE_TIER for t in next(u for u in unknowns if u.name == n).tiers or [])]
                unreached[eq.key] = conflicts[eq.key] = (
                    "the solver found no pose of " + ", ".join(f"{labels[n]} ({free[n]} degrees of freedom free)"
                                                               for n in turns) + " where it holds" if turns
                    else f"{', '.join(labels[n] for n in loose)} cannot move so it holds")
                continue
            names = sorted(labels.get(n, n) for n in {n for e in held for n in e.names} & set(eq.names))
            with_ = [e.key.split(":", 1)[-1] for e in held if set(e.names) & set(eq.names)]
            conflicts[eq.key] = (f"it cannot hold with {', '.join(with_)} ({', '.join(names)} has no freedom left "
                                 "for it)" if with_ else "it cannot hold: what it moves cannot reach it")
            continue
        x = trial
        held.append(eq)
    free, group_free = _free(system, x, held, groups)
    frames = system.frames(x)
    return Result(frames={k: v for k, v in frames.items() if k in system.slices},
                  values={u.name: [round(float(v), 9) + 0.0 for v in x[system.slices[u.name]]] for u in unknowns},
                  free=free, held=[e.key for e in held], conflicts=conflicts, errors=errors, group_free=group_free,
                  derived={k: v for k, v in frames.items() if k not in system.slices}, unreached=unreached)

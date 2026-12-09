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
    if len(levels) <= 1:
        return np.linalg.lstsq(jac, -r, rcond=1e-10)[0]
    tiers_a = np.array(tiers)
    cutoff = 1e-7 * max(1.0, float(np.abs(jac).max()))  # absolute: what a cheaper tier took leaves only noise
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


def solve(unknowns: list[Unknown], equations: list[Equation], groups: dict[str, list[str]] | None = None,
          derive: Callable[[dict[str, Any]], dict[str, Any]] | None = None) -> Result:
    """Place the references (and move the components) so the equations hold, adding them one at a time (see the
    module's text). ``groups``: references whose freedom is also counted together (``Result.group_free``).
    ``derive(frames)``: more entries for the frames the equations read, from the unknowns' own (the components'
    placements from their poses and joint values)."""
    system = _System(unknowns, derive)
    labels = {u.name: u.label or u.name for u in unknowns}
    x = np.array([v for u in unknowns for v in u.x0], dtype=float)
    held: list[Equation] = []
    conflicts: dict[str, str] = {}
    errors: dict[str, str] = {}
    for eq in equations:
        try:
            system.residuals(x, [eq])
        except (ValueError, ArithmeticError) as exc:
            errors[eq.key] = str(exc)
            continue
        trial, r = _newton(system, x, [*held, eq])
        if len(r) and float(np.max(np.abs(r))) > HOLDS:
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
                  derived={k: v for k, v in frames.items() if k not in system.slices})

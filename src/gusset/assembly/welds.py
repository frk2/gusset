"""Weld beads to draw: a cosmetic mesh along each welded joint. Runs in the kernel worker.

A rigid joint held by ``welded(edge(...))`` names an edge of one of its two components (A) that lies along the
other (B). ``build`` follows that edge round the joint (the smooth chain of A's edges near B: both halves of a
tube's cope), moves to the outside when the edge is a bore's (a weld sits outside the tube), and sweeps a
fillet weld's section between a toe on each part, with crescent ripples and a heat-affected zone that lies on
both parts. The mesh is in A's own coordinates, so the viewer moves it with A. It is a cosmetic: it is never
part of a part's B-rep, DFM, mass or STEP export, and a weld that cannot be built is left out, never an error.

Each mesh is cached in the project's cache folder (``weld-<key>.npz``), keyed by both parts' geometry, the
edge, their relative pose and the weld's settings (``data/welds.toml``).
"""

from __future__ import annotations

import functools
import hashlib
import json
import math
import time
from pathlib import Path
from typing import Any

import numpy as np
from OCP.Bnd import Bnd_Box
from OCP.BRep import BRep_Tool
from OCP.BRepAdaptor import BRepAdaptor_Curve
from OCP.BRepBndLib import BRepBndLib
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeVertex
from OCP.BRepClass import BRepClass_FaceClassifier
from OCP.BRepExtrema import BRepExtrema_DistShapeShape
from OCP.BRepGProp import BRepGProp_Face
from OCP.collections import (
    IndexedDataMap_TopoDS_Shape_List_TopoDS_Shape_TopTools_ShapeMapHasher as TopTools_IndexedDataMapOfShapeListOfShape,
)
from OCP.GCPnts import GCPnts_AbscissaPoint, GCPnts_UniformAbscissa
from OCP.gp import gp_Dir, gp_Lin, gp_Pnt, gp_Pnt2d, gp_Vec
from OCP.IntCurvesFace import IntCurvesFace_ShapeIntersector
from OCP.ShapeAnalysis import ShapeAnalysis_Surface
from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE, TopAbs_IN, TopAbs_ON
from OCP.TopExp import TopExp, TopExp_Explorer
from OCP.TopLoc import TopLoc_Location
from OCP.TopoDS import TopoDS

from ..processes import data
from . import pose

VERSION = 2  # bump when the mesh changes for the same inputs (invalidates cached meshes)
KEEP_FILES = 64  # weld meshes kept in a project's cache folder besides the ones in use
_TOL = 1e-3  # mm: edge ends closer than this meet


class WeldError(Exception):
    """A weld bead that cannot be built (the joint is still fine: the bead is only drawn)."""


# ------------------------------------------------------------------------------ settings
def settings() -> dict[str, Any]:
    return data.load("welds")


def processes() -> tuple[str, ...]:
    return tuple(settings()["process"])


def _family(prov: dict[str, Any]) -> tuple[str | None, str | None]:
    mat = prov.get("material")
    if not mat:
        return None, None
    canonical, info = data.material(str(mat))
    return canonical, info.get("family")


def choose_process(prov_a: dict[str, Any], prov_b: dict[str, Any]) -> str:
    """The weld process for two parts when the join does not name one (``[choose]``)."""
    choose = settings()["choose"]
    for prov in (prov_a, prov_b):
        canonical, fam = _family(prov or {})
        if fam in choose.get("tig_families", []) or canonical in choose.get("tig_materials", []):
            return "tig"
    return choose["default"]


def _thickness(prov: dict[str, Any]) -> float | None:
    for key in ("wall", "thickness"):
        v = (prov or {}).get(key)
        if isinstance(v, (int, float)) and v > 0:
            return float(v)
    return None


def leg_for(process: str, prov_a: dict[str, Any], prov_b: dict[str, Any]) -> float:
    """The fillet's leg: from the thinner part's tube wall or sheet thickness, else the process's default."""
    p = settings()["process"][process]
    thick = [t for t in (_thickness(prov_a), _thickness(prov_b)) if t]
    if not thick:
        return float(p["leg"])
    return float(min(max(p["leg_per_thickness"] * min(thick), p["leg_min"]), p["leg_max"]))


def tint_for(process: str, prov_edge: dict[str, Any]) -> str:
    tints = settings()["tint"]
    _canonical, fam = _family(prov_edge or {})
    return f"{process}_{fam}" if f"{process}_{fam}" in tints else process


# --------------------------------------------------------------------------- geometry
def _pnt(p) -> np.ndarray:
    return np.array([p.X(), p.Y(), p.Z()])


def _faces(shape) -> list:
    out = []
    ex = TopExp_Explorer(shape, TopAbs_FACE)
    while ex.More():
        out.append(TopoDS.Face(ex.Current()))
        ex.Next()
    return out


def _bbox(shape, gap: float = 0.0) -> Bnd_Box:
    box = Bnd_Box()
    BRepBndLib.Add_s(shape, box)
    if gap:
        box.Enlarge(gap)
    return box


@functools.lru_cache(maxsize=512)
def _surface(face) -> ShapeAnalysis_Surface:
    return ShapeAnalysis_Surface(BRep_Tool.Surface_s(face))


def _normal(face, p: gp_Pnt) -> tuple[np.ndarray, gp_Pnt2d]:
    """The face's outward normal at (the projection of) ``p``, and its uv there."""
    uv = _surface(face).ValueOfUV(p, 1e-7)
    pnt, vec = gp_Pnt(), gp_Vec()
    BRepGProp_Face(face).Normal(uv.X(), uv.Y(), pnt, vec)
    n = np.array([vec.X(), vec.Y(), vec.Z()])
    length = np.linalg.norm(n)
    return (n / length if length > 1e-12 else n), uv


class _Near:
    """The faces of B near the weld, for closest points."""

    def __init__(self, shape_b, box: Bnd_Box):
        self.faces = [f for f in _faces(shape_b) if not _bbox(f).IsOut(box)] or _faces(shape_b)

    def closest(self, p: np.ndarray) -> tuple[np.ndarray, np.ndarray, Any, float]:
        v = BRepBuilderAPI_MakeVertex(gp_Pnt(*p)).Vertex()
        best = None
        for face in self.faces:
            d = BRepExtrema_DistShapeShape(v, face)
            d.Perform()
            if d.IsDone() and d.NbSolution() and (best is None or d.Value() < best[0] - 1e-9):
                best = (d.Value(), face, d.PointOnShape2(1))
        if best is None:
            raise WeldError("no closest point on the other part")
        dist, face, q = best
        n, _uv = _normal(face, q)
        return _pnt(q), n, face, float(dist)


class _Edge:
    def __init__(self, edge):
        self.edge = edge
        self.curve = BRepAdaptor_Curve(edge)
        u0, u1 = self.curve.FirstParameter(), self.curve.LastParameter()
        reverse = edge.Orientation().name == "TopAbs_REVERSED"
        if reverse:  # follow the edge's own direction
            u0, u1 = u1, u0
        self.u0, self.u1 = u0, u1
        self.length = GCPnts_AbscissaPoint.Length_s(self.curve)
        p, v = gp_Pnt(), gp_Vec()
        self.curve.D1(u0, p, v)
        self.p0, self.t0 = _pnt(p), _unit(np.array([v.X(), v.Y(), v.Z()]) * (-1 if reverse else 1))
        self.curve.D1(u1, p, v)
        self.p1, self.t1 = _pnt(p), _unit(np.array([v.X(), v.Y(), v.Z()]) * (-1 if reverse else 1))


def _unit(v: np.ndarray) -> np.ndarray:
    n = np.linalg.norm(v)
    return v / n if n > 1e-12 else v


def reach_for(leg: float, mesh: dict[str, Any]) -> float:
    """How far from the other part a weld edge may stray and still carry the weld: the widest gap it bridges."""
    return max(float(mesh["reach"]) * leg, 1.0)


def meets(edge, shape_b, reach: float, samples: int = 12) -> float | None:
    """The widest gap between ``edge`` and ``shape_b`` (in the same coordinates) along the edge, or None when some
    of the edge strays farther than ``reach`` from it (the parts do not meet there)."""
    e = _Edge(edge)
    widest = 0.0
    box = _bbox(shape_b, reach)
    if _bbox(edge).IsOut(box):
        return None
    for k in range(samples + 1):
        u = e.u0 + (e.u1 - e.u0) * k / samples
        d = BRepExtrema_DistShapeShape(BRepBuilderAPI_MakeVertex(e.curve.Value(u)).Vertex(), shape_b)
        d.Perform()
        if not d.IsDone() or d.Value() > reach:
            return None
        widest = max(widest, d.Value())
    return widest


def _edges_near(shape_a, shape_b, reach: float) -> list[_Edge]:
    """A's edges (longer than a speck) that lie within ``reach`` of B along their length."""
    box_b = _bbox(shape_b, reach)
    out = []
    ex = TopExp_Explorer(shape_a, TopAbs_EDGE)
    seen = []
    while ex.More():
        edge = TopoDS.Edge(ex.Current())
        ex.Next()
        if BRep_Tool.Degenerated_s(edge) or any(edge.IsSame(s) for s in seen):
            continue
        seen.append(edge)
        if _bbox(edge).IsOut(box_b):
            continue
        e = _Edge(edge)
        if e.length < _TOL:
            continue
        ok = True
        for t in (0.0, 0.5, 1.0):
            u = e.u0 + (e.u1 - e.u0) * t
            d = BRepExtrema_DistShapeShape(BRepBuilderAPI_MakeVertex(e.curve.Value(u)).Vertex(), shape_b)
            d.Perform()
            if not d.IsDone() or d.Value() > reach:
                ok = False
                break
        if ok:
            out.append(e)
    return out


def _chain(start: _Edge, near: list[_Edge], smooth_deg: float) -> tuple[list[tuple[_Edge, bool]], bool]:
    """The smooth run of edges through ``start``: [(edge, forward)] in order, and whether it closes."""
    limit = math.cos(math.radians(smooth_deg))
    used = {id(start)}

    def grow(point: np.ndarray, direction: np.ndarray) -> list[tuple[_Edge, bool]]:
        out = []
        while True:
            best = None
            for e in near:
                if id(e) in used:
                    continue
                for forward, at, leave, end, arrive in ((True, e.p0, e.t0, e.p1, e.t1),
                                                        (False, e.p1, -e.t1, e.p0, -e.t0)):
                    if np.linalg.norm(at - point) < _TOL:
                        c = float(direction @ leave)
                        if c >= limit and (best is None or c > best[0]):
                            best = (c, e, forward, end, arrive)
            if best is None:
                return out
            _c, e, forward, point, direction = best
            used.add(id(e))
            out.append((e, forward))

    ahead = grow(start.p1, start.t1)
    end = (ahead[-1][0].p1 if ahead[-1][1] else ahead[-1][0].p0) if ahead else start.p1
    closed = np.linalg.norm(end - start.p0) < _TOL
    behind = [] if closed else grow(start.p0, -start.t0)
    chain = [(e, not fwd) for e, fwd in reversed(behind)] + [(start, True)] + ahead
    if not closed and behind:
        first = chain[0][0].p0 if chain[0][1] else chain[0][0].p1
        closed = np.linalg.norm(end - first) < _TOL
    return chain, closed


def _sample(chain: list[tuple[_Edge, bool]], closed: bool, step: float) -> tuple[np.ndarray, np.ndarray]:
    """Points along the chain about ``step`` apart, and the chain index of each."""
    pts, owner = [], []
    for i, (e, forward) in enumerate(chain):
        n = max(2, math.ceil(e.length / step) + 1)
        ua = GCPnts_UniformAbscissa(e.curve, n, min(e.u0, e.u1), max(e.u0, e.u1))
        params = [ua.Parameter(k) for k in range(1, ua.NbPoints() + 1)] if ua.IsDone() else \
            list(np.linspace(min(e.u0, e.u1), max(e.u0, e.u1), n))
        if (e.u0 > e.u1) == forward:  # walk the edge the way the chain runs
            params = params[::-1]
        if pts:
            params = params[1:]
        for u in params:
            pts.append(_pnt(e.curve.Value(u)))
            owner.append(i)
    P = np.array(pts)
    if closed and len(P) > 2 and np.linalg.norm(P[-1] - P[0]) < _TOL * 10:
        P, owner = P[:-1], owner[:-1]
    return P, np.array(owner)


def _arclength(P: np.ndarray, closed: bool) -> tuple[np.ndarray, float]:
    seg = np.linalg.norm(np.diff(P, axis=0), axis=1)
    s = np.concatenate([[0.0], np.cumsum(seg)])
    total = s[-1] + (np.linalg.norm(P[0] - P[-1]) if closed else 0.0)
    return s, float(total)


def _interp(s_fine: np.ndarray, s_coarse: np.ndarray, values: np.ndarray, closed: bool, length: float,
            unit: bool = False) -> np.ndarray:
    """``values`` (one row per coarse sample, any trailing shape) at the fine samples, linearly along s."""
    flat = values.reshape(len(values), -1)
    xs = s_coarse
    if closed:
        xs = np.concatenate([xs, [length]])
        flat = np.concatenate([flat, flat[:1]])
    out = np.stack([np.interp(s_fine, xs, flat[:, k]) for k in range(flat.shape[1])], axis=1)
    out = out.reshape((len(s_fine),) + values.shape[1:])
    if unit:
        out = out / np.maximum(np.linalg.norm(out, axis=-1, keepdims=True), 1e-12)
    return out


def _ripple(phase: np.ndarray) -> np.ndarray:
    """One ripple per unit phase, -0.5..0.5: a steep front where the puddle froze, a long smooth tail."""
    f = np.mod(phase, 1.0)
    return np.where(f < 0.3, np.sin(0.5 * math.pi * f / 0.3) ** 2,
                    np.cos(0.5 * math.pi * (f - 0.3) / 0.7) ** 2) - 0.5


def _signs(dots: np.ndarray) -> np.ndarray:
    """+1/-1 per sample from ``dots``, carrying the last clear sign over samples where it is unclear."""
    out = np.sign(dots)
    clear = np.abs(dots) > 0.05
    if not clear.any():
        return np.where(out == 0, 1.0, out)
    idx = np.where(clear, np.arange(len(dots)), -1)
    idx = np.maximum.accumulate(idx)
    first = int(np.argmax(clear))
    idx[idx < 0] = first
    return out[idx]


class _Weld:
    """One weld's geometry in A's coordinates."""

    def __init__(self, shape_a, edge, shape_b, *, leg: float, params: dict[str, Any], mesh: dict[str, Any],
                 lift: float):
        self.a, self.b = shape_a, shape_b
        self.leg, self.params, self.mesh, self.lift = leg, params, mesh, lift
        self.reach = reach_for(leg, mesh)
        self.a_faces = TopTools_IndexedDataMapOfShapeListOfShape()
        TopExp.MapShapesAndAncestors_s(shape_a, TopAbs_EDGE, TopAbs_FACE, self.a_faces)
        self.near = _edges_near(shape_a, shape_b, self.reach)
        start = next((e for e in self.near if e.edge.IsSame(edge)), None)
        if start is None:
            start = _Edge(edge)
            if start.length < _TOL:
                raise WeldError("the weld edge has no length")
            self.near.append(start)
        self.chain, self.closed = _chain(start, self.near, float(mesh["smooth"]))
        box = Bnd_Box()
        for e, _f in self.chain:
            BRepBndLib.Add_s(e.edge, box)
        box.Enlarge(self.reach + float(params["haz"]) * leg * 2)
        self.b_near = _Near(shape_b, box)
        self.switched = False
        self._walls: dict[int, Any] = {}

    # The side wall of A along chain edge ``i``: of the faces round the edge, the one that rises from B. A step
    # into each face, across the edge, stays against B on the end face (it lies along B) and leaves B on the wall.
    def _wall_face(self, i: int):
        if i in self._walls:
            return self._walls[i]
        e = self.chain[i][0]
        faces = [TopoDS.Face(f) for f in self.a_faces.FindFromKey(e.edge)] if self.a_faces.Contains(e.edge) else []
        if not faces:
            raise WeldError("the weld edge has no faces")
        step = max(0.5, 0.3 * self.leg)
        best = None
        for face in faces:
            rise = []
            for frac in (0.2, 0.5, 0.8):
                pnt, vec = gp_Pnt(), gp_Vec()
                e.curve.D1(e.u0 + (e.u1 - e.u0) * frac, pnt, vec)
                p, t = _pnt(pnt), _unit(np.array([vec.X(), vec.Y(), vec.Z()]))
                try:
                    n, _uv = _normal(face, pnt)
                except Exception:  # noqa: BLE001 - a point this face does not project onto
                    continue
                d = _unit(np.cross(n, t))
                sa = _surface(face)
                for sign in (1.0, -1.0):
                    uv = sa.ValueOfUV(gp_Pnt(*(p + sign * step * d)), 1e-7)
                    if BRepClass_FaceClassifier(face, uv, 1e-6).State() == TopAbs_IN:
                        rise.append(self.b_near.closest(_pnt(sa.Value(uv)))[3])
                        break
            if rise:
                score = float(np.mean(rise))
                if best is None or score > best[0]:
                    best = (score, face)
        face = best[1] if best else faces[0]
        self._walls[i] = face
        return face

    def _wall(self, i: int, p: np.ndarray) -> tuple[np.ndarray, Any]:
        face = self._wall_face(i)
        return _normal(face, gp_Pnt(*p))[0], face

    def _faces_into_cavity(self, P: np.ndarray, NA: np.ndarray, NB: np.ndarray) -> bool:
        """True when the wall the chain runs along faces into A (a bore): a ray off the wall, a leg's length up
        it from the other part, hits A again (the bore's far side)."""
        span = float(np.linalg.norm(P.max(axis=0) - P.min(axis=0))) or 1.0
        ray = IntCurvesFace_ShapeIntersector()
        ray.Load(self.a, 1e-6)
        hits, tried = 0, 0
        for k in sorted({0, len(P) // 5, (2 * len(P)) // 5, (3 * len(P)) // 5, (4 * len(P)) // 5}):
            up = NB[k] - (NB[k] @ NA[k]) * NA[k]  # along the wall, away from the other part
            if np.linalg.norm(up) < 1e-6:
                continue
            tried += 1
            origin = P[k] + _unit(up) * self.leg + NA[k] * 1e-3
            ray.Perform(gp_Lin(gp_Pnt(*origin), gp_Dir(*NA[k])), 0.0, 2.0 * span)
            hits += bool(ray.IsDone() and ray.NbPnt() > 0)
        return tried > 0 and hits * 2 > tried

    def _outer(self, walls: list) -> bool:
        """Move to the outer edges of the cut faces round the chain (a bore's weld goes outside)."""
        chain_edges = [e.edge for e, _f in self.chain]
        cut_faces = []
        for e in chain_edges:
            if self.a_faces.Contains(e):
                for f in self.a_faces.FindFromKey(e):
                    face = TopoDS.Face(f)
                    if not any(face.IsSame(w) for w in walls) and not any(face.IsSame(c) for c in cut_faces):
                        cut_faces.append(face)
        candidates = []
        for face in cut_faces:
            ex = TopExp_Explorer(face, TopAbs_EDGE)
            while ex.More():
                edge = TopoDS.Edge(ex.Current())
                ex.Next()
                if any(edge.IsSame(c) for c in chain_edges):
                    continue
                found = next((n for n in self.near if n.edge.IsSame(edge)), None)
                if found is not None and found not in candidates:
                    candidates.append(found)
        if not candidates:
            return False
        inner = sum(e.length for e, _f in self.chain)
        best = max(candidates, key=lambda c: c.length)
        chain, closed = _chain(best, self.near, float(self.mesh["smooth"]))
        if sum(e.length for e, _f in chain) < 0.5 * inner:
            return False
        self.chain, self.closed, self.switched, self._walls = chain, closed, True, {}
        return True

    def build(self) -> dict[str, Any]:
        mesh, params, leg = self.mesh, self.params, self.leg
        length0 = sum(e.length for e, _f in self.chain)
        step = max(float(mesh["step"]), length0 / int(mesh["max_sections"]))
        for attempt in (0, 1):
            P, owner = _sample(self.chain, self.closed, step)
            if len(P) < 3:
                raise WeldError("the weld edge is too short to draw")
            s, length = _arclength(P, self.closed)
            every = max(1, round(float(mesh["coarse"]) / step))
            ci = np.arange(0, len(P), every)
            if not self.closed and ci[-1] != len(P) - 1:
                ci = np.append(ci, len(P) - 1)
            Q, NB, NA, FB, FA, GAP = [], [], [], [], [], []
            for k in ci:
                q, nb, fb, gap = self.b_near.closest(P[k])
                na, fa = self._wall(int(owner[k]), P[k])
                Q.append(q), NB.append(nb), NA.append(na), FB.append(fb), FA.append(fa), GAP.append(gap)
            NA_c = np.array(NA)
            if attempt == 0 and self._faces_into_cavity(P[ci], NA_c, np.array(NB)):
                if self._outer(FA):
                    continue
            break
        Q_c, NB_c, gap_c = np.array(Q), np.array(NB), np.array(GAP)
        sc = s[ci]
        Qf = _interp(s, sc, Q_c, self.closed, length)
        NBf = _interp(s, sc, NB_c, self.closed, length, unit=True)
        NAf = _interp(s, sc, NA_c, self.closed, length, unit=True)
        gap = _interp(s, sc, gap_c, self.closed, length)
        T = _tangents(P, self.closed)
        # directions in the section plane: up A's wall (away from B), and along B (outside A)
        dA = np.cross(NAf, T)
        dA *= _signs(np.einsum("ij,ij->i", dA, NBf))[:, None]
        dB = np.cross(NBf, T)
        dB *= _signs(np.einsum("ij,ij->i", dB, NAf))[:, None]
        dA /= np.maximum(np.linalg.norm(dA, axis=1, keepdims=True), 1e-12)
        dB /= np.maximum(np.linalg.norm(dB, axis=1, keepdims=True), 1e-12)

        # a hand-laid bead wanders a little; an open weld tapers into its ends
        rng = np.random.default_rng(int(length * 1000) % (2 ** 32))

        def period(p: float) -> float:  # a closed weld fits whole periods round its loop: no seam where it meets
            return length / max(1, round(length / p)) if self.closed else p

        wobble = (1.0 + 0.06 * np.sin(2 * math.pi * s / period(23.0) + rng.uniform(0, 6))
                  + 0.04 * np.sin(2 * math.pi * s / period(9.0) + rng.uniform(0, 6)))
        if self.closed:
            taper = np.ones_like(s)
        else:
            x = np.clip(np.minimum(s, length - s) / (1.2 * leg), 0.0, 1.0)
            taper = x * x * (3 - 2 * x)
        legs = (leg * wobble * (0.12 + 0.88 * taper))[:, None]
        toe_a = P + dA * legs
        toe_b = Qf + dB * (legs + 0.3 * gap[:, None])
        corner = Qf
        ctrl = corner + float(params["crown"]) * (toe_a + toe_b - 2 * corner)
        ring = int(mesh["ring"])
        u = np.linspace(0.0, 1.0, ring)
        U = u[None, :, None]
        bead = (1 - U) ** 2 * toe_b[:, None, :] + 2 * (1 - U) * U * ctrl[:, None, :] + U ** 2 * toe_a[:, None, :]
        dV = 2 * (1 - U) * (ctrl - toe_b)[:, None, :] + 2 * U * (toe_a - ctrl)[:, None, :]
        out = np.cross(dV, T[:, None, :])
        mid = 0.5 * (toe_a + toe_b)
        out *= _signs(np.einsum("ij,ij->i", out[:, ring // 2, :], mid - corner))[:, None, None]
        out /= np.maximum(np.linalg.norm(out, axis=2, keepdims=True), 1e-12)
        across = 4 * u * (1 - u)
        pitch = period(float(params["pitch"]))
        phase = (s[:, None] + 0.55 * pitch * across[None, :]) / pitch  # crescents: the middle leads
        height = float(params["ripple"]) * leg * _ripple(phase) * across[None, :] ** 0.6 * taper[:, None]
        sink = -0.08 * (1 - across[None, :]) ** 4  # the toes dip into the parts: no seam shows
        bead = bead + out * (height + sink)[:, :, None]

        # the heat-affected zone on each part, from its toe outward, lying on that part's face
        K = int(mesh["haz_rings"])
        width = float(params["haz"]) * leg
        haz_b, nrm_b = self._zone(toe_b[ci], dB[ci], FB, width * (0.5 + 0.5 * taper[ci]), K)
        haz_a, nrm_a = self._zone(toe_a[ci], dA[ci], FA, width * (0.5 + 0.5 * taper[ci]), K)
        haz_b = _interp(s, sc, haz_b, self.closed, length)[:, ::-1]  # far .. near B's toe
        nrm_b = _interp(s, sc, nrm_b, self.closed, length, unit=True)[:, ::-1]
        haz_a = _interp(s, sc, haz_a, self.closed, length)
        nrm_a = _interp(s, sc, nrm_a, self.closed, length, unit=True)

        V = np.concatenate([haz_b, bead, haz_a], axis=1)
        N = _grid_normals(bead, self.closed)
        N[np.einsum("ijk,ijk->ij", N, out).sum(axis=1) < 0] *= -1  # outward, like the bead's offsets
        N = np.concatenate([nrm_b, N, nrm_a], axis=1)
        k = np.arange(1, K + 1) / K
        w = np.concatenate([-k[::-1], u, 1 + k])
        return {"V": V.astype(np.float32), "N": N.astype(np.float32), "w": w.astype(np.float32),
                "toe_n_b": _interp(s, sc, NB_c, self.closed, length, unit=True).astype(np.float32),
                "toe_n_a": NAf.astype(np.float32), "closed": self.closed, "K": K, "ring": ring,
                "length": length, "gap": float(gap.max()), "outer": self.switched}

    def _zone(self, toe: np.ndarray, d: np.ndarray, faces: list, width: np.ndarray, K: int):
        """Points and normals of a heat-affected zone at the coarse samples: K rings from the toe, on the part."""
        pts = np.zeros((len(toe), K, 3))
        nrm = np.zeros((len(toe), K, 3))
        for i, face in enumerate(faces):
            prev_p, prev_n = toe[i], None
            for k in range(1, K + 1):
                target = toe[i] + d[i] * (width[i] * k / K)
                sa = _surface(face)
                uv = sa.ValueOfUV(gp_Pnt(*target), 1e-7)
                if BRepClass_FaceClassifier(face, uv, 1e-6).State() in (TopAbs_IN, TopAbs_ON):
                    on = _pnt(sa.Value(uv))
                    n, _uv = _normal(face, gp_Pnt(*on))
                    # off the part to stay in front of it, down to it at the outer edge (no visible gap)
                    p = on + self.lift * (1 - (k / K) ** 2) * n
                else:  # past the face's edge (a tube's end): stop the zone here
                    p, n = prev_p, prev_n if prev_n is not None else _normal(face, gp_Pnt(*toe[i]))[0]
                pts[i, k - 1], nrm[i, k - 1] = p, n
                prev_p, prev_n = p, n
        return pts, nrm


def _tangents(P: np.ndarray, closed: bool) -> np.ndarray:
    T = np.roll(P, -1, axis=0) - np.roll(P, 1, axis=0) if closed else np.gradient(P, axis=0)
    return T / np.maximum(np.linalg.norm(T, axis=1, keepdims=True), 1e-12)


def _grid_normals(V: np.ndarray, closed: bool) -> np.ndarray:
    if closed:
        di = np.roll(V, -1, 0) - np.roll(V, 1, 0)
    else:
        di = np.gradient(V, axis=0)
    dj = np.gradient(V, axis=1)
    N = np.cross(di, dj)
    return N / np.maximum(np.linalg.norm(N, axis=2, keepdims=True), 1e-12)


def mesh_for(shape_a, edge, shape_b, *, process: str, leg: float, lift: float | None = None) -> dict[str, Any]:
    """The weld bead along ``edge`` of ``shape_a`` against ``shape_b`` (both in A's coordinates), as arrays:
    V and N (sections x columns x 3), w (the across coordinate of each column, see welds.toml), K and ring
    (the heat-affected zone's and the bead's columns), closed, length, gap and outer (moved off a bore)."""
    cfg = settings()
    mesh = cfg["mesh"]
    weld = _Weld(shape_a, edge, shape_b, leg=leg, params=cfg["process"][process], mesh=mesh,
                 lift=float(mesh["lift"]) if lift is None else lift)
    return weld.build()


# ------------------------------------------------------------------------------ assembly
@functools.lru_cache(maxsize=256)
def _file_hash(path: str, mtime_ns: int, size: int) -> str:
    h = hashlib.sha1()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _hash_of(path: str | None) -> str | None:
    if not path:
        return None
    st = Path(path).stat()
    return _file_hash(str(path), st.st_mtime_ns, st.st_size)


def holds(jd: dict[str, Any], instances: dict[str, dict[str, Any]]) -> bool:
    """Whether a rigid joint holds at its components' placements. A joint between two floating components (a
    weldment not yet joined to the ground, status "unreached") is not solved: each sits at its own ``at``, and
    its weld is drawn only when they already sit where the joint puts them, as a consistent loop does."""
    a, b = jd["a"]["instance"], jd["b"]["instance"]
    la, lb = pose.joint_parts(jd)
    rel = pose.mul(pose.inv(pose.mul(pose.from_list(instances[a]["placement"]), la)),
                   pose.from_list(instances[b]["placement"]), lb)
    return bool(pose.closure("rigid", rel)["closes"])


def build(result: dict[str, Any], asm, sources: dict[str, Any], cache_dir: Path) -> list[dict[str, Any]]:
    """A weld for each welded rigid joint that holds (``result`` is ``solve``'s), also between two floating
    components that already sit where the joint puts them (``holds``) or whose weld edge meets the other part
    across a gap the weld bridges (``meets``: a slip-fit boss turned in its hole): {"kind": "weld", "joint",
    "instance" (the weld edge's component: the mesh is in its coordinates), "other", "process", "label",
    "tint", "roughness", "leg", "length", "closed", "mesh" (the .npz), "seconds"}, or {"kind": "weld",
    "joint", "error"} when its bead cannot be built."""
    from .frames import find

    instances = {i["name"]: i for i in result.get("instances", [])}
    cfg = settings()
    out: list[dict[str, Any]] = []
    cache_dir = Path(cache_dir)
    layer = 0
    for jd in result.get("joints", []):
        join = jd.get("join") or {}
        if jd.get("type") != "rigid" or join.get("kind") != "welded" or not jd.get("join_ok"):
            continue
        if jd.get("status") not in ("ok", "loop_ok", "unreached"):
            continue
        t0 = time.perf_counter()
        edge_ref = join.get("edge") or {}
        a = edge_ref.get("instance")
        b = jd["b"]["instance"] if jd["a"]["instance"] == a else jd["a"]["instance"]
        entry: dict[str, Any] = {"kind": "weld", "joint": jd["name"], "instance": a, "other": b}
        try:
            ia, ib = instances.get(a), instances.get(b)
            if not ia or not ib or "placement" not in ia or "placement" not in ib:
                raise WeldError("not placed")
            src_a, src_b = sources[asm.instances[a].source], sources[asm.instances[b].source]
            if src_a.shape is None or src_b.shape is None:
                raise WeldError("a model is not downloaded")
            prov_a, prov_b = ia.get("provenance") or {}, ib.get("provenance") or {}
            process = join.get("process") or choose_process(prov_a, prov_b)
            params = cfg["process"][process]
            leg = leg_for(process, prov_a, prov_b)
            lift = float(cfg["mesh"]["lift"]) * (1 + layer % 3)  # overlapping zones of two welds do not fight
            layer += 1
            rel = pose.mul(pose.inv(pose.from_list(ia["placement"])), pose.from_list(ib["placement"]))
            rel_list = [round(v, 6) for v in pose.to_list(rel)]
            key = json.dumps({"v": VERSION, "a": _hash_of(src_a.item.get("brep")), "b": _hash_of(src_b.item.get("brep")),
                              "edge": [edge_ref.get("index"), edge_ref.get("signature")], "rel": rel_list,
                              "process": params, "leg": leg, "mesh": cfg["mesh"], "lift": lift}, sort_keys=True,
                             default=str)
            path = cache_dir / f"weld-{hashlib.sha1(key.encode()).hexdigest()[:20]}.npz"
            if path.is_file():
                with np.load(path) as cached:
                    info = {k: cached[k].item() for k in ("closed", "length")}
            else:
                found = find(src_a.shape, "edge", int(edge_ref.get("index", 0)), edge_ref.get("signature") or {})
                if found.get("shape") is None:
                    raise WeldError("the weld edge is lost")
                edge = TopoDS.Edge(found["shape"])
                shape_b = src_b.shape.Moved(TopLoc_Location(rel))
                # Floating parts (the joint is not solved) get a bead where they sit, when that is where the weld
                # joins them, or when the weld edge meets the other part across a gap the weld bridges: a slip-fit
                # boss turned in its hole, or off its joint's frame by its clearance
                if jd["status"] == "unreached" and not holds(jd, instances) and \
                        meets(edge, shape_b, reach_for(leg, cfg["mesh"])) is None:
                    raise WeldError("both parts are floating and do not sit where the weld joins them")
                arrays = mesh_for(src_a.shape, edge, shape_b, process=process, leg=leg, lift=lift)
                cache_dir.mkdir(parents=True, exist_ok=True)
                tmp = path.with_suffix(".tmp.npz")
                np.savez_compressed(tmp, **{k: np.asarray(v) for k, v in arrays.items()})
                tmp.replace(path)
                info = {"closed": arrays["closed"], "length": arrays["length"]}
            entry.update(process=process, label=params.get("label", process.upper()), tint=tint_for(process, prov_a),
                         roughness=float(params["roughness"]), leg=round(leg, 3), length=round(float(info["length"]), 2),
                         closed=bool(info["closed"]), mesh=str(path), layer=layer - 1)
        except WeldError as exc:
            entry["error"] = str(exc)
        except Exception as exc:  # noqa: BLE001 - a cosmetic must never break the build
            entry["error"] = f"{type(exc).__name__}: {exc}"
        entry["seconds"] = round(time.perf_counter() - t0, 3)
        out.append(entry)
    _prune(cache_dir, {e.get("mesh") for e in out})
    return out


def _prune(cache_dir: Path, keep: set) -> None:
    """Drop old weld meshes no build uses now, beyond the newest ``KEEP_FILES``."""
    try:
        files = sorted(cache_dir.glob("weld-*.npz"), key=lambda p: p.stat().st_mtime, reverse=True)
    except OSError:
        return
    spare = [p for p in files if str(p) not in keep]
    for p in spare[KEEP_FILES:]:
        try:
            p.unlink()
        except OSError:
            pass

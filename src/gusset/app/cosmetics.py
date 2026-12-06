"""Cosmetics: what the viewer draws that is not a part (weld beads, threads). OCP and numpy only, no kernel code.

The kernel builds each weld's mesh (``assembly/welds.py``) and the assembly result lists them in
``cosmetics``. Here each becomes three coloured triangle meshes in its component's coordinates: the bead, with
its own roughness, and a heat-affected zone on each part, with that part's finish so its outer edge disappears
into the part. They are never pickable and follow their component when it moves. The view bar's Cosmetics
button hides live and diff welds alike.

A thread (``gusset/threads.py``'s descriptor, in its part's coordinates) becomes one mesh of helical ridges at its
pitch, standing on the surface's free side (out of a screw, into a hole) in the part's finish, with darker roots.

Building a weld's triangle meshes takes a while (a call per point), so they are kept (``MESH_CACHE``, keyed by the
mesh file's content name and the colours) and built ahead on the thread that reads a build's shapes (``prepare``):
the UI thread only wraps them in presentations.
"""

from __future__ import annotations

import functools
import json
import math
import threading
from collections import OrderedDict
from pathlib import Path
from typing import Any

import numpy as np

from ..processes import data
from . import look


def ramp(w: np.ndarray, stops: list, base_b, base_a) -> np.ndarray:
    """Linear RGB at each across-coordinate ``w`` from a tint's stops; "base" is the part on that side's finish
    colour (``base_b`` below the bead's middle, ``base_a`` above)."""
    ws = np.array([float(s[0]) for s in stops])
    cs = np.array([(base_b if s[0] < 0.5 else base_a) if s[1] == "base" else s[1] for s in stops], float)
    return np.stack([np.interp(w, ws, cs[:, k]) for k in range(3)], axis=-1)


def _packed(rgb: np.ndarray) -> np.ndarray:
    """Colours as OCCT's signed 32-bit ABGR integers (it reads the bytes as linear RGB)."""
    c8 = np.clip(np.round(rgb * 255), 0, 255).astype(np.int64)
    v = (255 << 24) | (c8[..., 2] << 16) | (c8[..., 1] << 8) | c8[..., 0]
    return (v - (1 << 32)).astype(np.int64)


def triangulation(V: np.ndarray, N: np.ndarray, closed: bool):
    """A Poly_Triangulation of a grid of points (sections x columns), its rows joined round when ``closed``."""
    from OCP.gp import gp_Dir, gp_Pnt
    from OCP.Poly import Poly_Triangle, Poly_Triangulation

    n, m, _ = V.shape
    rows = n if closed else n - 1
    tri = Poly_Triangulation(n * m, 2 * rows * (m - 1), False, True)
    flat_v = V.reshape(-1, 3).astype(float).tolist()
    flat_n = N.reshape(-1, 3).astype(float)
    flat_n /= np.maximum(np.linalg.norm(flat_n, axis=1, keepdims=True), 1e-12)
    for k, ((x, y, z), (nx, ny, nz)) in enumerate(zip(flat_v, flat_n.tolist(), strict=True), start=1):
        tri.SetNode(k, gp_Pnt(x, y, z))
        tri.SetNormal(k, gp_Dir(nx, ny, nz))
    k = 1
    for i in range(rows):
        i2 = (i + 1) % n
        for j in range(m - 1):
            a, b, c, d = i * m + j + 1, i2 * m + j + 1, i2 * m + j + 2, i * m + j + 2
            tri.SetTriangle(k, Poly_Triangle(a, b, c))
            tri.SetTriangle(k + 1, Poly_Triangle(a, c, d))
            k += 2
    return tri


def mesh(V: np.ndarray, N: np.ndarray, rgb: np.ndarray, closed: bool, finish: dict[str, Any]) -> tuple:
    """One coloured triangle mesh of a grid: (its Poly_Triangulation, its colours, ``finish``). OCP objects nothing
    displays, so any thread may build them and several presentations may share them."""
    from OCP.collections import HArray1_int

    tri = triangulation(V, N, closed)
    packed = _packed(rgb).reshape(-1).tolist()
    cols = HArray1_int(1, len(packed))
    for k, v in enumerate(packed, start=1):
        cols.SetValue(k, int(v))
    return tri, cols, finish


def colored(V: np.ndarray, N: np.ndarray, rgb: np.ndarray, closed: bool, finish: dict[str, Any], layer: int):
    """An AIS_Triangulation of the grid with a colour per point and a white material of ``finish``'s
    metallic and roughness (the colours are the vertex colours)."""
    return presentation(mesh(V, N, rgb, closed, finish), layer)


def presentation(built: tuple, layer: int):
    """A presentation of a ``mesh``: quick, on the thread that displays it."""
    from OCP.AIS import AIS_Triangulation
    from OCP.Aspect import Aspect_POM_Fill

    tri, cols, finish = built
    ais = AIS_Triangulation(tri)
    ais.SetColors(cols)
    ais.SetMaterial(look.material({"color": [1.0, 1.0, 1.0], "metallic": float(finish.get("metallic", 1.0)),
                                   "roughness": float(finish.get("roughness", 0.4))}))
    # in front of the part's faces it lies on; two welds' overlapping zones at different depths
    ais.SetPolygonOffsets(Aspect_POM_Fill, -1.0, -2.0 - 2.0 * layer)
    return ais


MESH_CACHE = 128  # welds' built meshes kept (a weld's colours with its mesh file's content name)
_built: OrderedDict[tuple, list[tuple]] = OrderedDict()
_built_lock = threading.Lock()


def weld_presentations(spec: dict[str, Any], prov_a: dict[str, Any], prov_b: dict[str, Any], *,
                       zones: bool = True, ghost_color: tuple[float, float, float] | None = None) -> list:
    """The bead and both heat-affected zones of a weld (``assembly.welds.build``'s entry): AIS objects in the
    weld edge component's coordinates. ``prov_a`` is that component's provenance, ``prov_b`` the other's.
    Diffs omit the zones so their red and green faces remain readable. A removed weld in an overlay
    is colored like other removals."""
    layer = int(spec.get("layer", 0))
    return [presentation(b, layer) for b in weld_meshes(spec, prov_a, prov_b, zones=zones, ghost_color=ghost_color)]


def weld_meshes(spec: dict[str, Any], prov_a: dict[str, Any], prov_b: dict[str, Any], *,
                zones: bool = True, ghost_color: tuple[float, float, float] | None = None) -> list[tuple]:
    """A weld's built meshes (``mesh``), from the cache when they were built before. Any thread."""
    key = (Path(spec["mesh"]).name, spec.get("tint"), spec.get("process"), spec.get("roughness"),
           look.finish_name(prov_a), look.finish_name(prov_b), zones, None if ghost_color is None else tuple(ghost_color))
    with _built_lock:
        hit = _built.get(key)
        if hit is not None:
            _built.move_to_end(key)
            return hit
    out = _build(spec, prov_a, prov_b, zones=zones, ghost_color=ghost_color)
    with _built_lock:
        _built[key] = out
        while len(_built) > MESH_CACHE:
            _built.popitem(last=False)
    return out


def prepare(cosmetics: list[dict[str, Any]] | None, provenance: dict[str, dict[str, Any]]) -> None:
    """Build the meshes of an assembly's welds ahead (``provenance``: each instance's), off the UI thread. A weld
    that cannot be built is left for the viewer, which skips it."""
    for spec in welds(cosmetics):
        a, b = provenance.get(spec["instance"]), provenance.get(spec.get("other", ""))
        if a is None or b is None:
            continue
        try:
            weld_meshes(spec, a, b)
        except Exception:  # noqa: BLE001 - a mesh file gone or unreadable: the viewer skips it too
            continue


def _build(spec: dict[str, Any], prov_a: dict[str, Any], prov_b: dict[str, Any], *,
           zones: bool = True, ghost_color: tuple[float, float, float] | None = None) -> list[tuple]:
    with np.load(Path(spec["mesh"])) as d:
        V, N, w = d["V"].astype(float), d["N"].astype(float), d["w"].astype(float)
        closed, K, ring = bool(d["closed"]), int(d["K"]), int(d["ring"])
        toe_b, toe_a = d["toe_n_b"].astype(float), d["toe_n_a"].astype(float)
    bead = slice(K, K + ring)
    if ghost_color is not None:
        rgb = np.broadcast_to(ghost_color, V[:, bead].shape)
        return [mesh(V[:, bead], N[:, bead], rgb, closed, {"metallic": 0.0, "roughness": 0.4})]
    cfg = data.load("welds")
    finish_a, finish_b = look.finish(prov_a), look.finish(prov_b)
    stops = cfg["tint"].get(spec.get("tint") or "", cfg["tint"][spec.get("process", "mig")])["stops"]
    rgb = ramp(w, stops, finish_b["color"], finish_a["color"])[None, :, :].repeat(len(V), 0)
    out = [mesh(V[:, bead], N[:, bead], rgb[:, bead], closed, {"metallic": 1.0, "roughness": spec.get("roughness", 0.4)})]
    if not zones or not K:
        return out
    # each zone runs from the bead's toe, where it takes the part's normal, out onto the part
    nb = np.concatenate([N[:, :K], toe_b[:, None, :]], axis=1)
    na = np.concatenate([toe_a[:, None, :], N[:, K + ring:]], axis=1)
    out.append(mesh(V[:, :K + 1], nb, rgb[:, :K + 1], closed, finish_b))
    out.append(mesh(V[:, K + ring - 1:], na, rgb[:, K + ring - 1:], closed, finish_a))
    return out


def welds(cosmetics: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    """The welds an assembly result's ``cosmetics`` can draw (built, with a mesh file)."""
    return [c for c in cosmetics or [] if c.get("kind") == "weld" and c.get("mesh") and not c.get("error")]


# ------------------------------------------------------------------------------ threads
def _profile(u: np.ndarray, crest: float, root: float) -> np.ndarray:
    """The thread's height (0 at the root, 1 at the crest) at the phase ``u`` (0..1, the crest at 0) of a turn:
    a flat root and crest joined by straight flanks."""
    d = np.abs(np.mod(u, 1.0) - 0.5) * 2.0  # 0 at the root's middle, 1 at the crest's
    lo, hi = root, 1.0 - crest
    return np.clip((d - lo) / max(hi - lo, 1e-9), 0.0, 1.0)


def thread_mesh(spec: dict[str, Any], cfg: dict[str, Any] | None = None):
    """(V, N, height) of a thread's ridges: a grid of points (rows along the helix x columns round it), their
    normals, and each point's profile height (0 at a root, 1 at a crest), in the part's coordinates."""
    cfg = cfg or data.load("appearance")["thread"]
    pitch, length, r0 = float(spec["pitch"]), float(spec["length"]), float(spec["radius"])
    free = -1.0 if spec.get("internal") else 1.0  # the ridges stand into a hole, out of a screw
    depth = float(cfg["depth"]) * pitch
    w = np.asarray(spec["axis"], float)
    w /= np.linalg.norm(w)
    u = np.cross(w, (1.0, 0.0, 0.0) if abs(w[0]) < 0.9 else (0.0, 1.0, 0.0))
    u /= np.linalg.norm(u)
    v = np.cross(w, u)
    if spec.get("hand") == "left":
        v = -v  # the helix turns the other way
    o = np.asarray(spec["origin"], float)
    m = int(np.clip(math.ceil(2 * math.pi * (r0 + depth) / float(cfg["segment"])), cfg["min_columns"],
                    cfg["max_columns"]))
    turns = length / pitch
    k = int(cfg["rows_per_pitch"])
    while k > 4 and (turns + 2) * k * (m + 1) > cfg["max_vertices"]:
        k -= 1  # a long thread: fewer rows per turn, then fewer columns
    while m > cfg["min_columns"] and (turns + 2) * k * (m + 1) > cfg["max_vertices"]:
        m -= 4
    n = int(math.ceil((turns + 1) * k)) + 2
    taper = max(float(cfg["taper"]) * pitch, 1e-6)

    def at(i: np.ndarray, j: np.ndarray) -> np.ndarray:
        theta = 2 * math.pi * j / m
        a = pitch * (i / k + j / m - 1.0)  # rows follow the helix: one pitch along per turn
        env = np.clip(np.minimum(a, length - a) / taper, 0.0, 1.0)  # ridges run out at both ends
        h = env * _profile(i / k, float(cfg["crest"]), float(cfg["root"]))
        r = r0 + free * depth * h
        z = np.clip(a, 0.0, length)
        radial = np.cos(theta)[..., None] * u + np.sin(theta)[..., None] * v
        return o + r[..., None] * radial + z[..., None] * w, h, radial

    i, j = np.meshgrid(np.arange(n, dtype=float), np.arange(m + 1, dtype=float), indexing="ij")
    V, h, radial = at(i, j)
    e = 0.5
    du = at(i, j + e)[0] - at(i, j - e)[0]
    di = at(i + e, j)[0] - at(i - e, j)[0]
    N = np.cross(du, di)
    out = free * radial
    N = np.where((np.sum(N * out, axis=-1) < 0)[..., None], -N, N)
    small = np.linalg.norm(N, axis=-1) < 1e-12
    N[small] = out[small]  # rows squeezed onto an end circle
    return V, N, h


@functools.lru_cache(maxsize=256)
def _thread_arrays(spec_json: str, finish_json: str):
    """A thread's triangulation and its vertex colours, shared by every body that draws the same thread in the
    same finish (filling them is the slow part)."""
    from OCP.collections import HArray1_int

    spec, finish = json.loads(spec_json), json.loads(finish_json)
    cfg = data.load("appearance")["thread"]
    V, N, h = thread_mesh(spec, cfg)
    shade = 1.0 - float(cfg["root_shade"]) * (1.0 - h)
    rgb = np.asarray(finish["color"], float)[None, None, :] * shade[..., None]
    packed = _packed(rgb).reshape(-1).tolist()
    cols = HArray1_int(1, len(packed))
    for k, v in enumerate(packed, start=1):
        cols.SetValue(k, int(v))
    return triangulation(V, N, False), cols


def thread_arrays(spec: dict[str, Any], provenance: dict[str, Any]):
    """A thread's triangulation and vertex colours in its part's finish (kept: ``_thread_arrays``). Any thread: the
    thread that reads a build's shapes builds them ahead (``scene.prepare_scene``)."""
    return _thread_arrays(json.dumps(spec, sort_keys=True), json.dumps(look.finish(provenance), sort_keys=True))


def thread_presentation(spec: dict[str, Any], provenance: dict[str, Any]):
    """A thread's ridges (``thread_mesh``) as an AIS object in its part's finish, roots shaded darker. Never
    pickable: display it without a selection mode."""
    from OCP.AIS import AIS_Triangulation
    from OCP.Aspect import Aspect_POM_Fill

    finish = look.finish(provenance)
    tri, cols = thread_arrays(spec, provenance)
    ais = AIS_Triangulation(tri)
    ais.SetColors(cols)
    ais.SetMaterial(look.material({"color": [1.0, 1.0, 1.0], "metallic": float(finish.get("metallic", 1.0)),
                                   "roughness": float(finish.get("roughness", 0.4))}))
    ais.SetPolygonOffsets(Aspect_POM_Fill, -1.0, -2.0)  # the roots lie on the part's surface: in front of it
    return ais

"""A built-in catalog entry's image for the Components panel, rendered in the kernel worker (kernel op
``catalog_thumbnail``): the generator's model, tessellated and drawn by a small software rasterizer (numpy, no
OpenGL, so it runs headless and never competes with the viewer's context), shaded in the finish the viewer gives
the family (``data/appearance.toml``), with its outline and feature edges, on a transparent background. Settings:
``data/catalog.toml [thumbnail]``. The PNG is cached in the user's cache folder (``images.thumbnail_path``)."""

from __future__ import annotations

import math
import struct
import zlib
from pathlib import Path
from typing import Any

import numpy as np


# ---------------------------------------------------------------------- the model
def _finish(entry) -> dict[str, Any]:
    from ..processes import data

    look = data.load("appearance")
    by_catalog = look.get("catalog", {})
    name = next((by_catalog[k] for k in (entry.family, entry.category) if k in by_catalog), look["default"])
    return look["finish"][name]


def _mesh(shape) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """(vertices (N, 3), triangles (M, 3), face index per triangle) of a TopoDS shape."""
    from OCP.Bnd import Bnd_Box
    from OCP.BRep import BRep_Tool
    from OCP.BRepBndLib import BRepBndLib
    from OCP.BRepMesh import BRepMesh_IncrementalMesh
    from OCP.TopAbs import TopAbs_FACE, TopAbs_REVERSED
    from OCP.TopExp import TopExp_Explorer
    from OCP.TopLoc import TopLoc_Location
    from OCP.TopoDS import TopoDS

    box = Bnd_Box()
    BRepBndLib.Add_s(shape, box)
    lo, hi = box.CornerMin(), box.CornerMax()
    diag = math.dist((lo.X(), lo.Y(), lo.Z()), (hi.X(), hi.Y(), hi.Z())) or 1.0
    BRepMesh_IncrementalMesh(shape, diag * 0.004, False, 0.35, True)
    verts, tris, faces = [], [], []
    base = 0
    exp = TopExp_Explorer(shape, TopAbs_FACE)
    fid = 0
    while exp.More():
        face = TopoDS.Face(exp.Current())
        exp.Next()
        loc = TopLoc_Location()
        poly = BRep_Tool.Triangulation_s(face, loc)
        if poly is None:
            continue
        trsf = loc.Transformation()
        n = poly.NbNodes()
        pts = np.empty((n, 3))
        for i in range(n):
            p = poly.Node(i + 1).Transformed(trsf)
            pts[i] = (p.X(), p.Y(), p.Z())
        m = poly.NbTriangles()
        idx = np.empty((m, 3), dtype=np.int64)
        for i in range(m):
            a, b, c = poly.Triangle(i + 1).Get()
            idx[i] = (a - 1, b - 1, c - 1)
        if face.Orientation() == TopAbs_REVERSED:
            idx = idx[:, ::-1]
        verts.append(pts)
        tris.append(idx + base)
        faces.append(np.full(m, fid))
        base += n
        fid += 1
    if not tris:
        raise ValueError("the model has no faces to draw")
    return np.concatenate(verts), np.concatenate(tris), np.concatenate(faces)


# ---------------------------------------------------------------------- drawing
def _unit(v) -> np.ndarray:
    v = np.asarray(v, dtype=float)
    return v / (np.linalg.norm(v) or 1.0)


def _vertex_normals(verts: np.ndarray, tris: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """(per-triangle normals, per-vertex normals): a vertex belongs to one face, so creases between faces stay."""
    a, b, c = verts[tris[:, 0]], verts[tris[:, 1]], verts[tris[:, 2]]
    fn = np.cross(b - a, c - a)
    vn = np.zeros_like(verts)
    for k in range(3):
        np.add.at(vn, tris[:, k], fn)
    tn = fn / np.maximum(np.linalg.norm(fn, axis=1, keepdims=True), 1e-12)
    vn /= np.maximum(np.linalg.norm(vn, axis=1, keepdims=True), 1e-12)
    return tn, vn


def view_basis(view, roll: float = 0.0) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """(right, up, towards the eye) of an orthographic view from ``view``, Z up on the screen, the picture turned
    by ``roll`` radians (counter-clockwise)."""
    d = _unit(view)  # towards the eye
    up = np.array([0.0, 0.0, 1.0])
    if abs(d @ up) > 0.99:
        up = np.array([0.0, 1.0, 0.0])
    right = _unit(np.cross(up, d))
    upv = np.cross(d, right)
    if roll:
        c, s = math.cos(roll), math.sin(roll)
        right, upv = c * right - s * upv, s * right + c * upv
    return right, upv, d


def rasterize(verts: np.ndarray, tris: np.ndarray, faces: np.ndarray, size: int, view, margin: float = 0.06,
              roll: float = 0.0):
    """Draw the triangles in an orthographic view from ``view`` (turned by ``roll``): (mask, depth, normal, face)
    buffers of ``size`` × ``size`` (row 0 at the top). Vectorized over triangles of similar size (no per-pixel
    Python)."""
    right, upv, d = view_basis(view, roll)
    sx, sy, sz = verts @ right, verts @ upv, verts @ d
    lo_x, hi_x, lo_y, hi_y = sx.min(), sx.max(), sy.min(), sy.max()
    span = max(hi_x - lo_x, hi_y - lo_y) or 1.0
    scale = size * (1 - 2 * margin) / span
    px = (sx - (lo_x + hi_x) / 2) * scale + size / 2
    py = size / 2 - (sy - (lo_y + hi_y) / 2) * scale
    tn, vn = _vertex_normals(verts, tris)

    x = px[tris]  # (M, 3)
    y = py[tris]
    z = sz[tris]
    x0 = np.floor(x.min(1)).astype(int)
    y0 = np.floor(y.min(1)).astype(int)
    ext = np.maximum(np.ceil(x.max(1)).astype(int) - x0, np.ceil(y.max(1)).astype(int) - y0) + 1
    area = (x[:, 1] - x[:, 0]) * (y[:, 2] - y[:, 0]) - (x[:, 2] - x[:, 0]) * (y[:, 1] - y[:, 0])
    keep = np.abs(area) > 1e-12
    pix_all, depth_all, tri_all, w_all = [], [], [], []
    k = 1
    while True:
        sel = np.nonzero(keep & (ext <= k) & (ext > k // 2 if k > 1 else True))[0]
        if sel.size:
            oy, ox = np.mgrid[0:k, 0:k]
            ox = ox.ravel()
            oy = oy.ravel()
            step = max(1, 3_000_000 // (k * k))
            for s in range(0, sel.size, step):
                t = sel[s:s + step]
                cx = x0[t, None] + ox[None, :] + 0.5  # (T, k*k) pixel centres
                cy = y0[t, None] + oy[None, :] + 0.5
                xa, xb, xc = x[t, 0, None], x[t, 1, None], x[t, 2, None]
                ya, yb, yc = y[t, 0, None], y[t, 1, None], y[t, 2, None]
                ar = area[t, None]
                w0 = ((xb - cx) * (yc - cy) - (xc - cx) * (yb - cy)) / ar
                w1 = ((xc - cx) * (ya - cy) - (xa - cx) * (yc - cy)) / ar
                w2 = 1 - w0 - w1
                inside = (w0 >= -1e-9) & (w1 >= -1e-9) & (w2 >= -1e-9)
                inside &= (cx >= 0) & (cx < size) & (cy >= 0) & (cy < size)
                ti, pi = np.nonzero(inside)
                if not ti.size:
                    continue
                ws = np.stack([w0[ti, pi], w1[ti, pi], w2[ti, pi]], axis=1)
                tt = t[ti]
                pix_all.append(cy[ti, pi].astype(int) * size + cx[ti, pi].astype(int))
                depth_all.append((ws * z[tt]).sum(1))
                tri_all.append(tt)
                w_all.append(ws)
        if k > ext[keep].max(initial=0):
            break
        k *= 2
    mask = np.zeros(size * size, bool)
    depth = np.full(size * size, -np.inf)
    normal = np.zeros((size * size, 3))
    face = np.full(size * size, -1)
    if pix_all:
        pix = np.concatenate(pix_all)
        dep = np.concatenate(depth_all)
        tri = np.concatenate(tri_all)
        ws = np.concatenate(w_all)
        order = np.lexsort((dep, pix))  # by pixel, nearest last
        pix, dep, tri, ws = pix[order], dep[order], tri[order], ws[order]
        last = np.r_[pix[1:] != pix[:-1], True]
        pix, dep, tri, ws = pix[last], dep[last], tri[last], ws[last]
        n = (vn[tris[tri]] * ws[:, :, None]).sum(1)
        n /= np.maximum(np.linalg.norm(n, axis=1, keepdims=True), 1e-12)
        flat = tn[tri]
        n[np.einsum("ij,ij->i", n, flat) < 0.2] = flat[np.einsum("ij,ij->i", n, flat) < 0.2]  # thin faces: flat
        world = n @ np.stack([right, upv, d]).T  # into view space
        world[world[:, 2] < 0] *= -1  # two-sided: a face seen from behind is lit like its front
        mask[pix] = True
        depth[pix] = dep
        normal[pix] = world
        face[pix] = faces[tri]
    shape = (size, size)
    return mask.reshape(shape), depth.reshape(shape), normal.reshape(size, size, 3), face.reshape(shape), scale


def shade(mask, depth, normal, face, finish: dict[str, Any], cfg: dict[str, Any], scale: float) -> np.ndarray:
    """RGBA (0..1, straight alpha) of the buffers: the finish's colour lit from ``light`` (view space), a
    highlight for metal, the outline and the edges between faces that meet at an angle."""
    base = np.clip(np.array(finish.get("color", [0.6, 0.6, 0.6]), dtype=float), 0.07, 1.0)
    metallic = float(finish.get("metallic", 0.0))
    rough = float(finish.get("roughness", 0.5))
    light = _unit(cfg.get("light", [0.45, -0.75, 1.0]))
    light = np.array([light[0], light[2], -light[1]])  # (x right, z up, y away) → view space (right, up, eye)
    light = _unit(light + np.array([0.0, 0.0, 0.6]))
    ambient = float(cfg.get("ambient", 0.32))
    lam = np.clip(normal @ light, 0, 1)
    sky = 0.5 + 0.5 * normal[..., 1]  # a little light from above
    half = _unit(light + np.array([0.0, 0.0, 1.0]))
    spec = np.clip(normal @ half, 0, 1) ** (8 + 60 * (1 - rough)) * (0.15 + 0.45 * metallic)
    diffuse = ambient * (0.75 + 0.25 * sky) + (1 - ambient) * lam
    rgb = base[None, None, :] * diffuse[..., None] + spec[..., None]

    depth = np.where(mask, depth, 0.0)
    edges = np.zeros(mask.shape, bool)
    cos_crease = math.cos(math.radians(float(cfg.get("crease_deg", 35))))
    jump = 1.5 / scale * 4  # a depth step of a few pixels' worth: one surface in front of another
    for dy, dx in ((0, 1), (1, 0), (0, -1), (-1, 0)):
        nm = np.roll(np.roll(mask, dy, 0), dx, 1)
        nf = np.roll(np.roll(face, dy, 0), dx, 1)
        nn = np.roll(np.roll(normal, dy, 0), dx, 1)
        nd = np.roll(np.roll(depth, dy, 0), dx, 1)
        out = mask & ~nm  # the silhouette
        crease = mask & nm & (nf != face) & (np.einsum("ijk,ijk->ij", nn, normal) < cos_crease)
        step = mask & nm & (np.abs(nd - depth) > jump) & (nf != face)
        edges |= out | crease | step
    rgb[edges] *= 1 - float(cfg.get("edge", 0.55))
    srgb = np.where(rgb <= 0.0031308, rgb * 12.92, 1.055 * np.power(np.clip(rgb, 0, None), 1 / 2.4) - 0.055)
    return np.dstack([np.clip(srgb, 0, 1), mask.astype(float)])


def downsample(rgba: np.ndarray, factor: int) -> np.ndarray:
    """Average ``factor`` × ``factor`` blocks (premultiplied, so the edges blend into transparency)."""
    if factor <= 1:
        return rgba
    h, w = rgba.shape[0] // factor, rgba.shape[1] // factor
    a = rgba[..., 3:4]
    pre = np.concatenate([rgba[..., :3] * a, a], axis=2)
    pre = pre[:h * factor, :w * factor].reshape(h, factor, w, factor, 4).mean(axis=(1, 3))
    alpha = pre[..., 3:4]
    rgb = np.where(alpha > 0, pre[..., :3] / np.maximum(alpha, 1e-9), 0)
    return np.concatenate([rgb, alpha], axis=2)


def write_png(rgba: np.ndarray, path: Path) -> None:
    """An 8-bit RGBA PNG (no imaging library needed)."""
    img = (np.clip(rgba, 0, 1) * 255 + 0.5).astype(np.uint8)
    h, w = img.shape[:2]
    raw = b"".join(b"\x00" + img[r].tobytes() for r in range(h))

    def chunk(tag: bytes, body: bytes) -> bytes:
        return struct.pack(">I", len(body)) + tag + body + struct.pack(">I", zlib.crc32(tag + body) & 0xFFFFFFFF)

    png = (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0))
           + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b""))
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_bytes(png)
    tmp.replace(path)


def render_shape(shape, out: Path, finish: dict[str, Any], cfg: dict[str, Any]) -> dict[str, Any]:
    px = int(cfg.get("px", 112))
    ss = max(1, int(cfg.get("supersample", 3)))
    verts, tris, faces = _mesh(shape)
    mask, depth, normal, face, scale = rasterize(verts, tris, faces, px * ss, cfg.get("view", [1.0, -1.0, 0.8]))
    rgba = downsample(shade(mask, depth, normal, face, finish, cfg, scale), ss)
    write_png(rgba, out)
    return {"path": str(out), "px": px, "triangles": int(len(tris)), "coverage": round(float(mask.mean()), 3)}


def _stub_length(shape, length: float, max_aspect: float) -> float | None:
    """A shorter length for a model whose longest side is more than ``max_aspect`` times its next (or None)."""
    from ..geometry import bbox

    box = bbox(shape)
    sides = sorted((box["max"][i] - box["min"][i] for i in range(3)), reverse=True)
    if sides[1] <= 0 or sides[0] <= max_aspect * sides[1]:
        return None
    stub = round(max(sides[1] * max_aspect - (sides[0] - length), sides[1]), 1)
    return stub if stub < length else None


def render_entry(entry_id: str, choices: dict[str, Any] | None, out: str | Path) -> dict[str, Any]:
    """Render a built-in catalog entry (with ``choices``) to ``out`` (kernel worker only: runs the generator)."""
    from ..provenance import LibrarySpec
    from .build import generate
    from .images import thumbnail_settings
    from .index import entry

    e = entry(entry_id)
    params = e.generator_params(choices)
    lib = LibrarySpec(generator=e.generator, size=e.size, params=params, family=e.family)
    shape, _frames, _cached = generate(lib)
    if "length" in params:  # a long rail, shaft or screw: a stub shows what it is better than a sliver
        stub = _stub_length(shape, float(params["length"]), float(thumbnail_settings().get("max_aspect", 3.5)))
        if stub is not None:
            shape = generate(LibrarySpec(generator=e.generator, size=e.size, params={**params, "length": stub},
                                         family=e.family))[0]
    return {"entry": entry_id, **render_shape(shape, Path(out), _finish(e), thumbnail_settings())}

"""The model tree's tiny image of each part and component beside its name (design.md, "Part thumbnails").

A thumbnail is drawn from the BREP the kernel already wrote for the viewer (``runner._write_view``: meshed, so it is
only read), by the catalog's software rasterizer (``catalog/thumbnail.py``: numpy, no OpenGL), in the finish the viewer
gives the body (``app/look.py``), on a transparent background. Settings: ``data/appearance.toml [tree_thumbnail]``
over the catalog's look (``data/catalog.toml [thumbnail]``).

It is kept as a PNG in the project's content-addressed cache (``project.shared_cache_dir``: a vendor's CAD, and so its
picture, never leaves its project; a task's sandbox shares it), named by what it is drawn from: the BREP's content hash,
the finish and the settings. The same part on the next open is a file read, and a changed part, finish or look is a new
name. The app asks for them after the tree is shown (``app/tree_thumbs.py``), so they never hold up opening a project.

``thumbnail_path`` is pure (the app calls it); ``render`` runs in the kernel worker only (op ``part_thumbnail``)."""

from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path
from typing import Any

THUMB_VERSION = 1  # bump when the drawing changes: old thumbnails are not reused
FOLDER = "thumbnails"
LIMIT = 2000  # thumbnails kept in a project's cache (the most recently used)


def settings() -> dict[str, Any]:
    """The catalog's look (view, light, edges) with the tree's sizes over it."""
    from .catalog.images import thumbnail_settings
    from .processes import data

    return {**thumbnail_settings(), **(data.load("appearance").get("tree_thumbnail") or {})}


def thumbnail_key(brep_hash: str, finish: dict[str, Any], cfg: dict[str, Any] | None = None) -> str:
    cfg = settings() if cfg is None else cfg
    blob = json.dumps({"v": THUMB_VERSION, "brep": brep_hash, "finish": finish, "look": cfg}, sort_keys=True,
                      default=str)
    return hashlib.sha256(blob.encode()).hexdigest()[:24]


def thumbnail_path(cache_dir: str | Path, brep_hash: str, finish: dict[str, Any],
                   cfg: dict[str, Any] | None = None) -> Path:
    """Where the thumbnail of a BREP (its content hash) in ``finish`` is kept in a project's ``shared_cache_dir``."""
    return Path(cache_dir) / FOLDER / f"{thumbnail_key(brep_hash, finish, cfg)}.png"


def pose(verts, tris, cfg: dict[str, Any]) -> tuple[list[float], float]:
    """The view and roll that show a body biggest in the square: the catalog's view unless one of the views from the
    other corners and heights (``elevations``) covers ``better_view`` times as much (a flat or bent part seen
    nearer face-on), turned so a slender body's long axis (``slender`` times its width, on screen) runs along the
    diagonal. Covered is the triangles' projected area over the square the body is fitted in: cheap, no drawing."""
    import numpy as np

    from .catalog.thumbnail import view_basis

    base = [float(v) for v in cfg.get("view", [1.0, -1.0, 0.8])]
    views = [base] + [[sx, sy, float(e)] for e in cfg.get("elevations", [0.8]) for sx in (1.0, -1.0)
                      for sy in (-1.0, 1.0) if [sx, sy, float(e)] != base]
    a, b, c = verts[tris[:, 0]], verts[tris[:, 1]], verts[tris[:, 2]]

    def fit(view) -> tuple[float, float]:
        right, upv, _d = view_basis(view)
        x, y = verts @ right, verts @ upv
        roll = 0.0
        cov = np.cov(np.stack([x - x.mean(), y - y.mean()]))
        vals, vecs = np.linalg.eigh(cov)
        if vals[0] <= 0 or vals[1] / vals[0] > float(cfg.get("slender", 4)) ** 2:
            angle = math.atan2(vecs[1, 1], vecs[0, 1]) % math.pi  # the long axis, 0..180°
            roll = (math.pi / 4 - angle + math.pi / 2) % math.pi - math.pi / 2  # onto the 45° diagonal
        right, upv, _d = view_basis(view, roll)
        x, y = verts @ right, verts @ upv
        span = max(np.ptp(x), np.ptp(y)) or 1.0
        (ax, ay), (bx, by), (cx, cy) = ((p @ right, p @ upv) for p in (a, b, c))
        area = np.abs((bx - ax) * (cy - ay) - (cx - ax) * (by - ay)).sum() / 4  # front and back both project
        return area / span ** 2, roll

    first, roll = fit(base)
    best = (first * float(cfg.get("better_view", 1.3)), base, roll)
    for view in views[1:]:
        score, r = fit(view)
        if score > best[0]:
            best = (score, view, r)
    return best[1], best[2]


def thicken(mask, depth, normal, face, width_px: float, ss: int):
    """Grow a body drawn thinner than ``width_px`` (pixels of the rendered square) to about that width, each new pixel
    a copy of its neighbour (its depth, normal and face), so a rod or a thin tube is not a hairline. Its thickness is
    estimated as twice its area over its outline."""
    import numpy as np

    inside = mask.sum()
    if not inside:
        return mask, depth, normal, face
    edge = mask & ~(np.roll(mask, 1, 0) & np.roll(mask, -1, 0) & np.roll(mask, 1, 1) & np.roll(mask, -1, 1))
    thickness = 2 * inside / max(int(edge.sum()), 1) / ss
    grow = int(math.ceil((width_px - thickness) / 2 * ss))
    mask, depth, normal, face = mask.copy(), depth.copy(), normal.copy(), face.copy()
    for i in range(max(grow, 0)):
        steps = ((0, 1), (1, 0), (0, -1), (-1, 0)) + (((1, 1), (1, -1), (-1, 1), (-1, -1)) if i % 2 else ())
        for dy, dx in steps:
            src = np.roll(np.roll(mask, dy, 0), dx, 1)
            new = src & ~mask
            if not new.any():
                continue
            depth[new] = np.roll(np.roll(depth, dy, 0), dx, 1)[new]
            normal[new] = np.roll(np.roll(normal, dy, 0), dx, 1)[new]
            face[new] = np.roll(np.roll(face, dy, 0), dx, 1)[new]
            mask = mask | new
    return mask, depth, normal, face


def render(brep: str | Path, finish: dict[str, Any], out: str | Path) -> dict[str, Any]:
    """Draw ``brep`` in ``finish`` to the PNG ``out`` (kernel worker only), then drop the least recently used
    thumbnails past ``LIMIT``."""
    from .catalog.thumbnail import _mesh, downsample, rasterize, shade, write_png
    from .geometry import read_brep
    from .kernel.diskcache import prune

    out = Path(out)
    cfg = settings()
    px, ss = int(cfg.get("px", 72)), max(1, int(cfg.get("supersample", 3)))
    verts, tris, faces = _mesh(read_brep(str(brep)))
    view, roll = pose(verts, tris, cfg)
    mask, depth, normal, face, scale = rasterize(verts, tris, faces, px * ss, view, roll=roll)
    mask, depth, normal, face = thicken(mask, depth, normal, face, float(cfg.get("min_width", 0)), ss)
    write_png(downsample(shade(mask, depth, normal, face, finish, cfg, scale), ss), out)
    prune(out.parent, LIMIT)
    return {"path": str(out), "px": px, "triangles": int(len(tris)), "view": view, "roll": round(roll, 3)}

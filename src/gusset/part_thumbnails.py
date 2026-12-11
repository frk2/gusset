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


def render(brep: str | Path, finish: dict[str, Any], out: str | Path) -> dict[str, Any]:
    """Draw ``brep`` in ``finish`` to the PNG ``out`` (kernel worker only), then drop the least recently used
    thumbnails past ``LIMIT``."""
    from .catalog.thumbnail import render_shape
    from .geometry import read_brep
    from .kernel.diskcache import prune

    out = Path(out)
    result = render_shape(read_brep(str(brep)), out, finish, settings())
    prune(out.parent, LIMIT)
    return result

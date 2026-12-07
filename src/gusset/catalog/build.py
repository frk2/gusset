"""Build a library component in the kernel worker: call its generator and give its frames.

``[library] generator`` names a bd_warehouse class or a Gusset generator
(``gusset.catalog.generators``); the catalog family says how to call it (``call`` in
``data/catalog.toml``). The built BREP and its frames are cached per project under
``.gusset/cache/library/`` by generator, size and params, with its threads for the viewer
(``gusset/threads.py``), so a project rebuilds its library components without running the generators again.
"""

from __future__ import annotations

import hashlib
import importlib
import json
from pathlib import Path
from typing import Any

from ..provenance import LibrarySpec, ProvenanceError
from .index import families, family_for_generator

CACHE_VERSION = 2  # 2: the cache's JSON holds the component's threads


def _family(lib: LibrarySpec) -> dict[str, Any] | None:
    if lib.family and lib.family in families():
        return families()[lib.family]
    return family_for_generator(lib.generator, lib.params)


def call_generator(lib: LibrarySpec) -> Any:
    """The generator's object (a build123d Part or Compound) for a [library] table."""
    module_name, _, cls_name = lib.generator.rpartition(".")
    try:
        module = importlib.import_module(module_name)
    except ImportError as exc:
        raise ProvenanceError(f"[library] generator {lib.generator}: {exc}") from exc
    cls = getattr(module, cls_name, None)
    if cls is None:
        raise ProvenanceError(f"[library] generator {lib.generator} not found")
    fam = _family(lib) or {}
    call = fam.get("call", "size")
    params = dict(lib.params)
    if call == "size":
        return cls(size=lib.size, **params)
    if call.startswith("size_as:"):
        _, arg, *kind = call.split(":")
        value: Any = float(lib.size) if kind == ["float"] else lib.size
        return cls(**{arg: value}, **params)
    if call == "kwargs":
        if lib.generator.endswith("IsoThread"):
            params.setdefault("end_finishes", ("fade", "fade"))
        return cls(**params)
    if call == "pipe":
        # bd_warehouse's Pipe fails to name its material in this release; build the same tube from
        # its pipe table (OD and wall in inches)
        from build123d import Align, Cylinder

        length = float(params.pop("length", 200.0))
        table = module._read_pipe_data()
        key = f"{lib.size}{params.get('material', 'steel')}{params.get('identifier', '40')}"
        if key not in table:
            raise ProvenanceError(f"[library] {lib.generator}: no pipe data for NPS {lib.size}, "
                                  f"{params.get('material')} {params.get('identifier')}")
        od, wall = (v * 25.4 for v in table[key])
        a = (Align.CENTER, Align.CENTER, Align.MIN)
        return Cylinder(od / 2, length, align=a) - Cylinder(od / 2 - wall, length, align=a)
    raise ProvenanceError(f"[library] generator {lib.generator}: unknown call convention {call!r}")


def frames_of(obj: Any, lib: LibrarySpec) -> dict[str, dict[str, Any]]:
    from ..assembly.library import library_frames

    fam = _family(lib)
    return library_frames(obj, lib.generator, fam["category"] if fam else None)


def cache_key(lib: LibrarySpec) -> str:
    blob = json.dumps({"v": CACHE_VERSION, "generator": lib.generator, "size": lib.size, "params": lib.params},
                      sort_keys=True, default=str)
    return hashlib.sha256(blob.encode()).hexdigest()[:24]


def generate(lib: LibrarySpec, cache_dir: Path | None = None) -> tuple[Any, dict[str, dict[str, Any]], bool]:
    """(TopoDS shape, frames, from_cache) of a library component."""
    built = build(lib, cache_dir)
    return built["shape"], built["frames"], built["cached"]


def build(lib: LibrarySpec, cache_dir: Path | None = None) -> dict[str, Any]:
    """A library component: ``shape`` (TopoDS), ``frames``, ``threads`` (``gusset/threads.py`` descriptors) and
    ``cached`` (read from the project's cache)."""
    from ..geometry import read_brep, write_brep
    from ..kernel.runner import _to_topods
    from ..threads import of_library

    path = meta = None
    if cache_dir is not None:
        key = cache_key(lib)
        path = cache_dir / "library" / f"{key}.brep"
        meta = cache_dir / "library" / f"{key}.json"
        if path.is_file() and meta.is_file():
            try:
                info = json.loads(meta.read_text(encoding="utf-8"))
                return {"shape": read_brep(path), "frames": info["frames"], "threads": info.get("threads", []),
                        "cached": True}
            except Exception:  # noqa: BLE001 - a broken cache entry is rebuilt
                pass
    obj = call_generator(lib)
    shape = _to_topods(obj, f"[library] {lib.generator}")
    frames = frames_of(obj, lib)
    try:
        threads = of_library(obj, shape)
    except Exception:  # noqa: BLE001 - a thread is only drawn: one that cannot be found is left out
        threads = []
    if path is not None and meta is not None:
        write_brep(shape, path)
        meta.write_text(json.dumps({"generator": lib.generator, "size": lib.size, "params": lib.params,
                                    "frames": frames, "threads": threads}, default=str), encoding="utf-8")
        # the shape as every later build reads it (a text BREP does not keep every bit of a coordinate): the same
        # shape, so the same BREP and content hash, on the build that fills the cache (kernel/diskcache.py)
        shape = read_brep(path)
    return {"shape": shape, "frames": frames, "threads": threads, "cached": False}

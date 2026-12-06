"""Interference limits, and each pair's exact result kept for unchanged builds at the same placements: in memory
for the kernel's builds, and on disk in the project's cache (``PairStore``) for the same shapes in a later session.

The exact Boolean is OCCT's own Common (``solve._exact_common``). Gusset ships an OCCT build with the fix for
section curves that end on a face boundary within the edge's tolerance (``packaging/source/``), so Common no
longer comes back empty for a tube cope against a cylinder, and no mesh cross-check is needed."""

from __future__ import annotations

import functools
import hashlib
import tomllib
from collections import OrderedDict
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from functools import cached_property
from importlib.resources import files
from pathlib import Path
from typing import Any, TypeVar
from weakref import WeakKeyDictionary

from OCP.gp import gp_Trsf
from OCP.TopLoc import TopLoc_Location
from OCP.TopoDS import TopoDS_Shape

_DATA_TEXT = files("gusset.data").joinpath("interference.toml").read_text(encoding="utf-8")
_DATA = tomllib.loads(_DATA_TEXT)
INTERFERENCE_MIN = _DATA["min_volume"]
VOLUME_PRECISION = _DATA["volume_precision"]
_CACHE_SIZE = 256  # one ball joint's sweep (125 samples) plus other recent poses
_PoseKey = tuple[tuple[float, ...], ...]
_Result = TypeVar("_Result")


def _matrix(transform: gp_Trsf) -> _PoseKey:
    return tuple(tuple(transform.Value(row, col) for col in range(1, 5)) for row in range(1, 4))


@dataclass(eq=False)
class _Source:
    shape: TopoDS_Shape
    content: str | None = None  # its BREP file's content hash (kernel/diskcache.py): its results' key on disk

    @cached_property
    def results(self) -> WeakKeyDictionary[_Source, OrderedDict[tuple[_PoseKey, _PoseKey], object]]:
        return WeakKeyDictionary()


# The kernel keeps the original source wrappers for unchanged builds. Results leave this cache
# when the kernel drops or replaces a build. The cached source has a separate, unlocated wrapper.
_BUILT_SOURCES: WeakKeyDictionary[TopoDS_Shape, _Source] = WeakKeyDictionary()


class PairResults:
    """Reuse whole pair results for unchanged builds at the same two placements.

    ``shapes`` are the built shapes, each alone or with its BREP's content hash; with a ``store``, a pair of shapes
    that both have one also finds and keeps its results on disk."""

    def __init__(self, shapes: Iterable[TopoDS_Shape | tuple[TopoDS_Shape, str | None]] = (),
                 store: PairStore | None = None):
        self._sources: dict[int, list[_Source]] = {}
        self._store = store
        for entry in shapes:
            shape, content = entry if isinstance(entry, tuple) else (entry, None)
            if (source := _BUILT_SOURCES.get(shape)) is None:
                source = _Source(shape.Located(TopLoc_Location()))
                _BUILT_SOURCES[shape] = source
            source.content = content
            self._sources.setdefault(hash(source.shape), []).append(source)

    def _source(self, shape: TopoDS_Shape) -> _Source:
        local = shape.Located(TopLoc_Location())
        entries = self._sources.setdefault(hash(local), [])
        for source in entries:
            if local.IsEqual(source.shape):
                return source
        source = _Source(local)
        entries.append(source)
        return source

    def reuse(self, a: TopoDS_Shape, b: TopoDS_Shape, check: Callable[[], _Result]) -> _Result:
        """The pair's earlier result when both built shapes are unchanged and at the same placements.

        The key is both absolute placements, not the relative pose: OCCT's exact Boolean then sees
        identical inputs, so its answer, face history and common shape cannot differ. Rebuilding
        either source discards its results with its _Source; on disk, a rebuilt source has another
        content hash."""
        sa, sb = self._source(a), self._source(b)
        key = (_matrix(a.Location().Transformation()), _matrix(b.Location().Transformation()))
        if (results := sa.results.get(sb)) is None:
            results = sa.results[sb] = OrderedDict()
        if key in results:
            results.move_to_end(key)
            return results[key]
        stored = self._store is not None and sa.content is not None and sb.content is not None
        if stored and (found := self._store.get(sa.content, sb.content, key)) is not PairStore.MISSING:
            value = found
        else:
            value = check()
            if stored:
                self._store.put(sa.content, sb.content, key, value)
        results[key] = value
        if len(results) > _CACHE_SIZE:
            results.popitem(last=False)
        return value

    def save(self) -> None:
        """Write the results this solve computed to the store (once, after the solve)."""
        if self._store is not None:
            self._store.save()


STORE_DIR = "interference"
STORE_FORMAT = 1  # bump when what a pair's result holds, or how it is computed, changes
STORE_LIMIT = 4000  # pairs of built shapes kept on disk (each with up to _CACHE_SIZE placements)


@functools.cache
def _salt() -> str:
    """What a stored result also depends on: its format, the OCCT build and the limits it was computed with."""
    from ..kernel.diskcache import occt_version

    return f"{STORE_FORMAT}|{occt_version()}|{hashlib.blake2b(_DATA_TEXT.encode(), digest_size=8).hexdigest()}"


class PairStore:
    """Each ordered pair of built shapes' results on disk, in ``<cache>/interference/``: ``<a>-<b>.json`` holds up
    to ``_CACHE_SIZE`` placements' results (a result is None, or the overlap's volume and faces), and an overlap's
    common shape is a BREP beside it, ``<a>-<b>-<key>.brep``. ``a`` and ``b`` are the shapes' BREP content hashes,
    so a rebuilt part that comes out the same keeps its results, and one that changed gets new ones."""

    MISSING: Any = object()

    def __init__(self, cache_dir: str | Path):
        self.folder = Path(cache_dir) / STORE_DIR
        self._loaded: dict[str, dict[str, Any]] = {}  # pair stem -> {pose key: entry}
        self._new: dict[str, dict[str, Any]] = {}  # pair stem -> {pose key: entry} computed in this solve

    @staticmethod
    def _stem(a: str, b: str) -> str:
        return f"{a}-{b}"

    @staticmethod
    def _key(key: tuple[_PoseKey, _PoseKey]) -> str:
        return repr(key)  # floats' repr round-trips exactly

    def _entries(self, stem: str) -> dict[str, Any]:
        if stem not in self._loaded:
            from ..kernel.diskcache import read_json

            data = read_json(self.folder / f"{stem}.json")
            ok = isinstance(data, dict) and data.get("salt") == _salt() and isinstance(data.get("results"), dict)
            self._loaded[stem] = dict(data["results"]) if ok else {}
        return self._loaded[stem]

    def get(self, a: str, b: str, key: tuple[_PoseKey, _PoseKey]) -> Any:
        stem = self._stem(a, b)
        entry = self._entries(stem).get(self._key(key), PairStore.MISSING)
        if entry is PairStore.MISSING or entry is None:
            return entry
        try:
            from ..geometry import read_brep

            return {"volume": float(entry["volume"]), "faces_a": [int(i) for i in entry["faces_a"]],
                    "faces_b": [int(i) for i in entry["faces_b"]],
                    "shape": read_brep(self.folder / entry["shape"])}
        except Exception:  # noqa: BLE001 - a broken or removed file: compute it again
            return PairStore.MISSING

    def put(self, a: str, b: str, key: tuple[_PoseKey, _PoseKey], value: dict[str, Any] | None) -> None:
        stem = self._stem(a, b)
        k = self._key(key)
        if value is None:
            entry = None
        else:
            from ..geometry import write_brep

            name = f"{stem}-{hashlib.blake2b(k.encode(), digest_size=8).hexdigest()}.brep"
            try:
                write_brep(value["shape"], self.folder / name)
            except Exception:  # noqa: BLE001 - only a cache
                return
            entry = {"volume": value["volume"], "faces_a": list(value["faces_a"]),
                     "faces_b": list(value["faces_b"]), "shape": name}
        self._new.setdefault(stem, {})[k] = entry

    def save(self) -> None:
        from ..kernel.diskcache import prune, read_json, write_json

        for stem, new in self._new.items():
            path = self.folder / f"{stem}.json"
            data = read_json(path)  # another kernel (the MCP server's) may have added to it meanwhile
            old = data["results"] if isinstance(data, dict) and data.get("salt") == _salt() \
                and isinstance(data.get("results"), dict) else {}
            results = {k: v for k, v in old.items() if k not in new}
            results.update(new)
            dropped = list(results)[:-_CACHE_SIZE] if len(results) > _CACHE_SIZE else []
            for k in dropped:
                entry = results.pop(k)
                if isinstance(entry, dict) and entry.get("shape"):
                    try:
                        (self.folder / entry["shape"]).unlink(missing_ok=True)
                    except OSError:  # held open by another reader (Windows): pruned later
                        pass
            try:
                write_json(path, {"salt": _salt(), "results": results})
            except OSError:
                continue  # only a cache
            self._loaded[stem] = results
        if self._new:
            self._new = {}
            prune(self.folder, STORE_LIMIT, group=lambda name: name[:65])  # the pair's two hashes: "<32>-<32>"

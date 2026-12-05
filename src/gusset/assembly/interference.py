"""Interference limits, and each pair's exact result kept for unchanged builds at the same placements.

The exact Boolean is OCCT's own Common (``solve._exact_common``). Gusset ships an OCCT build with the fix for
section curves that end on a face boundary within the edge's tolerance (``packaging/source/``), so Common no
longer comes back empty for a tube cope against a cylinder, and no mesh cross-check is needed."""

from __future__ import annotations

import tomllib
from collections import OrderedDict
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from functools import cached_property
from importlib.resources import files
from typing import TypeVar
from weakref import WeakKeyDictionary

from OCP.gp import gp_Trsf
from OCP.TopLoc import TopLoc_Location
from OCP.TopoDS import TopoDS_Shape

_DATA = tomllib.loads(files("gusset.data").joinpath("interference.toml").read_text(encoding="utf-8"))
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

    @cached_property
    def results(self) -> WeakKeyDictionary[_Source, OrderedDict[tuple[_PoseKey, _PoseKey], object]]:
        return WeakKeyDictionary()


# The kernel keeps the original source wrappers for unchanged builds. Results leave this cache
# when the kernel drops or replaces a build. The cached source has a separate, unlocated wrapper.
_BUILT_SOURCES: WeakKeyDictionary[TopoDS_Shape, _Source] = WeakKeyDictionary()


class PairResults:
    """Reuse whole pair results for unchanged builds at the same two placements."""

    def __init__(self, shapes: Iterable[TopoDS_Shape] = ()):
        self._sources: dict[int, list[_Source]] = {}
        for shape in shapes:
            if (source := _BUILT_SOURCES.get(shape)) is None:
                source = _Source(shape.Located(TopLoc_Location()))
                _BUILT_SOURCES[shape] = source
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
        either source discards its results with its _Source."""
        sa, sb = self._source(a), self._source(b)
        key = (_matrix(a.Location().Transformation()), _matrix(b.Location().Transformation()))
        if (results := sa.results.get(sb)) is None:
            results = sa.results[sb] = OrderedDict()
        if key in results:
            results.move_to_end(key)
            return results[key]
        results[key] = value = check()
        if len(results) > _CACHE_SIZE:
            results.popitem(last=False)
        return value

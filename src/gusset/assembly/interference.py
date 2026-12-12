"""Interference limits, and each pair's exact result kept for unchanged builds at the same relative pose: in memory
for the kernel's builds, and on disk in the project's cache (``PairStore``) for the same shapes in a later session.
Two parts that move together (a swing arm's subtree dragged to a new angle) keep their results: only the pairs whose
relative pose changed are checked again.

The exact Boolean is OCCT's own Common (``solve._exact_common``). Gusset ships an OCCT build with the fix for
section curves that end on a face boundary within the edge's tolerance (``packaging/source/``), so Common no
longer comes back empty for a tube cope against a cylinder, and no mesh cross-check is needed.

Before it, ``apart`` settles the pairs that cannot overlap without it: when no face's box of one shape meets a face's
box of the other, and neither shape is inside the other, they share no volume, and Common would say so too. It
only ever skips a Common whose answer is "no overlap", so the results are the same; a motor with 1800 faces
then costs a Common only against the parts that come near it, not against all of them. For a pair that does come
near, ``near`` gives Common only the solids of each that are not apart from the other (a motor's housing, not its
19 solids), so a screw or a nut against the motor costs about 0.3 s instead of 1 s.

A solve with many pairs to check computes them in a few worker processes (``PairResults.prefetch``,
``kernel/pairpool.py``) before it reads them one by one: the same check on the same inputs, so the same results."""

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

import numpy as np
from OCP.gp import gp_Trsf
from OCP.TopLoc import TopLoc_Location
from OCP.TopoDS import TopoDS_Shape

_DATA_TEXT = files("gusset.data").joinpath("interference.toml").read_text(encoding="utf-8")
_DATA = tomllib.loads(_DATA_TEXT)
INTERFERENCE_MIN = _DATA["min_volume"]
VOLUME_PRECISION = _DATA["volume_precision"]
_CACHE_SIZE = 256  # one ball joint's sweep (125 samples) plus other recent poses
PENDING: Any = object()  # ``PairResults.reuse(known_only=True)``: the pair is not known yet
_PoseKey = tuple[tuple[float, ...], ...]
_Result = TypeVar("_Result")
_TURN_DIGITS, _MOVE_DIGITS = 12, 9  # a relative pose's key: its rotation's and its translation's (mm) rounding


def _relative(a: TopoDS_Shape, b: TopoDS_Shape) -> tuple[_PoseKey, gp_Trsf]:
    """Where ``b`` is in ``a``'s own coordinates: its key (rounded, so a pair moved together as one keeps its key
    whatever the float noise of the move) and the placement of that key, which is what the check is given."""
    rel = a.Location().Transformation().Inverted().Multiplied(b.Location().Transformation())
    key = tuple(tuple(round(rel.Value(row, col), _TURN_DIGITS if col < 4 else _MOVE_DIGITS) + 0.0
                      for col in range(1, 5)) for row in range(1, 4))
    placed = gp_Trsf()
    placed.SetValues(*key[0], *key[1], *key[2])
    return key, placed


def _placed(value: Any, where: gp_Trsf) -> Any:
    """A pair's result (kept in its first shape's coordinates) where that shape is: its common shape moved there."""
    if isinstance(value, dict) and value.get("shape") is not None:
        return {**value, "shape": value["shape"].Moved(TopLoc_Location(where))}
    return value


@dataclass(eq=False)
class _Source:
    shape: TopoDS_Shape
    content: str | None = None  # its BREP file's content hash (kernel/diskcache.py): its results' key on disk

    @cached_property
    def results(self) -> WeakKeyDictionary[_Source, OrderedDict[_PoseKey, object]]:
        return WeakKeyDictionary()


# The kernel keeps the original source wrappers for unchanged builds. Results leave this cache
# when the kernel drops or replaces a build. The cached source has a separate, unlocated wrapper.
_BUILT_SOURCES: WeakKeyDictionary[TopoDS_Shape, _Source] = WeakKeyDictionary()


class PairResults:
    """Reuse whole pair results for unchanged builds at the same relative pose.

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

    def reuse(self, a: TopoDS_Shape, b: TopoDS_Shape, check: Callable[[TopoDS_Shape, TopoDS_Shape], _Result], *,
              known_only: bool = False) -> _Result:
        """The pair's earlier result when both built shapes are unchanged and at the same relative pose.

        ``check(a, b)`` is always given ``a`` in its own coordinates and ``b`` where the key puts it there, so OCCT's
        exact Boolean sees identical inputs for one key, and its answer, face history and common shape cannot
        differ; a common shape is kept in ``a``'s coordinates and handed back where ``a`` is. Two parts moved
        together keep their key (``_relative`` rounds away the move's float noise). Rebuilding either source
        discards its results with its _Source; on disk, a rebuilt source has another content hash. With
        ``known_only``, a pair not known in memory or on disk is not checked: ``PENDING``."""
        sa, sb = self._source(a), self._source(b)
        key, rel = _relative(a, b)
        where = a.Location().Transformation()
        if (results := sa.results.get(sb)) is None:
            results = sa.results[sb] = OrderedDict()
        if key in results:
            results.move_to_end(key)
            return _placed(results[key], where)
        stored = self._stored(sa, sb)
        if stored and (found := self._store.get(sa.content, sb.content, key)) is not PairStore.MISSING:
            value = found
        elif known_only:
            return PENDING
        else:
            value = check(sa.shape, sb.shape.Located(TopLoc_Location(rel)))
            if stored:
                self._store.put(sa.content, sb.content, key, value)
        self._keep(results, key, value)
        return _placed(value, where)

    def _stored(self, sa: _Source, sb: _Source) -> bool:
        return self._store is not None and sa.content is not None and sb.content is not None

    @staticmethod
    def _keep(results: OrderedDict[_PoseKey, object], key: _PoseKey, value: object) -> None:
        results[key] = value
        if len(results) > _CACHE_SIZE:
            results.popitem(last=False)

    def prefetch(self, pairs: Iterable[tuple[TopoDS_Shape, TopoDS_Shape]], *, known_only: bool = False) -> int:
        """Check, in the pair workers (``kernel/pairpool.py``), the pairs ``reuse`` would have to check one by one:
        those not known in memory or on disk, when there are at least ``pairpool.MIN_PAIRS``. Each is the same
        check on the same inputs as ``reuse``'s (both shapes in binary BREP, which keeps every bit), so ``reuse``
        then reads the same result it would have computed; a pair a worker did not check is left to ``reuse``.
        With ``known_only`` nothing is checked: the workers start, so they are ready for the full solve that
        follows. How many pairs were not known."""
        from ..kernel import pairpool

        todo: dict[tuple[int, int, _PoseKey], tuple[_Source, _Source, _PoseKey]] = {}
        for a, b in pairs:
            sa, sb = self._source(a), self._source(b)
            key, _rel = _relative(a, b)
            results = sa.results.get(sb)
            if (results is not None and key in results) or (id(sa), id(sb), key) in todo:
                continue
            if self._stored(sa, sb) and (found := self._store.get(sa.content, sb.content, key)) \
                    is not PairStore.MISSING:
                self._keep(sa.results.setdefault(sb, OrderedDict()), key, found)
                continue
            todo[(id(sa), id(sb), key)] = (sa, sb, key)
        workers = pairpool.pool() if len(todo) >= pairpool.MIN_PAIRS else None
        if workers is None:
            return len(todo)
        if known_only:
            workers.start()
            return len(todo)
        tasks = list(todo.values())
        for (sa, sb, key), value in zip(tasks, workers.run([(sa.shape, sb.shape, key) for sa, sb, key in tasks]),
                                        strict=True):
            if value is pairpool.FAILED:
                continue
            if self._stored(sa, sb):
                self._store.put(sa.content, sb.content, key, value)
            self._keep(sa.results.setdefault(sb, OrderedDict()), key, value)
        return len(todo)

    def save(self) -> None:
        """Write the results this solve computed to the store (once, after the solve)."""
        if self._store is not None:
            self._store.save()


_FACE_BOXES: OrderedDict[int, list[tuple[TopoDS_Shape, np.ndarray, np.ndarray]]] = OrderedDict()
_FACE_BOX_SHAPES = 256  # shapes whose face boxes are kept (a motion sweep asks for the same ones at every sample;
# ``near`` asks for each solid of a many-solid component, such as a motor's 19 or a wheel's 37)


def _local_face_boxes(shape: TopoDS_Shape) -> tuple[np.ndarray, np.ndarray] | None:
    """Each face's box (OCCT's ``BRepBndLib.Add``: it holds the whole face, with its tolerance) in the shape's own
    coordinates, as two (n, 3) arrays; None when a face has no box (no geometry) or the shape has no faces. Kept
    for the last few shapes: the entry holds the shape, so another shape never finds it."""
    from OCP.Bnd import Bnd_Box
    from OCP.BRepBndLib import BRepBndLib
    from OCP.TopAbs import TopAbs_FACE

    from ..geometry import indexed_map

    local = shape.Located(TopLoc_Location())
    entries = _FACE_BOXES.get(hash(local), [])
    for kept, lo, hi in entries:
        if kept.IsSame(local):
            _FACE_BOXES.move_to_end(hash(local))
            return (lo, hi) if len(lo) else None
    faces = indexed_map(local, TopAbs_FACE)
    lo = np.empty((faces.Extent(), 3))
    hi = np.empty((faces.Extent(), 3))
    for i in range(faces.Extent()):
        box = Bnd_Box()
        BRepBndLib.Add_s(faces.FindKey(i + 1), box, False)
        if box.IsVoid():
            lo, hi = np.empty((0, 3)), np.empty((0, 3))
            break
        a, b = box.CornerMin(), box.CornerMax()
        lo[i] = (a.X(), a.Y(), a.Z())
        hi[i] = (b.X(), b.Y(), b.Z())
    _FACE_BOXES.setdefault(hash(local), []).append((local, lo, hi))
    _FACE_BOXES.move_to_end(hash(local))
    while len(_FACE_BOXES) > _FACE_BOX_SHAPES:
        _FACE_BOXES.popitem(last=False)
    return (lo, hi) if len(lo) else None


def _face_boxes(shape: TopoDS_Shape) -> tuple[np.ndarray, np.ndarray] | None:
    """The face boxes in the coordinates the located shape is in: each local box turned and moved, and grown to
    the axis-aligned box that holds it."""
    local = _local_face_boxes(shape)
    if local is None:
        return None
    lo, hi = local
    t = shape.Location().Transformation()
    rot = np.array([[t.Value(r, c) for c in range(1, 4)] for r in range(1, 4)])
    move = np.array([t.Value(r, 4) for r in range(1, 4)])
    center, half = (lo + hi) / 2, (hi - lo) / 2
    center = center @ rot.T + move
    half = half @ np.abs(rot).T
    return center - half, center + half


def _solids(shape: TopoDS_Shape) -> list[TopoDS_Shape]:
    from OCP.TopAbs import TopAbs_SOLID

    from ..geometry import indexed_map

    m = indexed_map(shape, TopAbs_SOLID)
    return [m.FindKey(i) for i in range(1, m.Extent() + 1)]


def _a_point(shape: TopoDS_Shape):
    """A point on the shape's boundary (its first vertex), or None."""
    from OCP.BRep import BRep_Tool
    from OCP.TopAbs import TopAbs_VERTEX
    from OCP.TopExp import TopExp_Explorer
    from OCP.TopoDS import TopoDS

    ex = TopExp_Explorer(shape, TopAbs_VERTEX)
    return BRep_Tool.Pnt_s(TopoDS.Vertex(ex.Current())) if ex.More() else None


def _classifier(solid: TopoDS_Shape):
    """OCCT's solid classifier for ``solid``: built once (its face structures are most of a point's cost on a solid
    of a thousand faces) and asked about each point."""
    from OCP.BRepClass3d import BRepClass3d_SolidClassifier

    return BRepClass3d_SolidClassifier(solid)


def _inside(point, classifier) -> bool:
    """Is ``point`` inside the classifier's solid (or on it)?"""
    from OCP.TopAbs import TopAbs_OUT

    classifier.Perform(point, 1e-7)
    return classifier.State() != TopAbs_OUT


def _one_inside(a: TopoDS_Shape, b: TopoDS_Shape, whole_a, whole_b) -> bool:
    """For two shapes whose boundaries do not touch: may a solid of one be inside a solid of the other? Each solid is
    then wholly inside or wholly outside each solid of the other shape, and one point of it says which. A single
    solid can only be inside a shape whose box (``whole_*``: (low, high) corners) holds its box. True also when it
    cannot tell (a shape with no solid, a solid with no vertex)."""
    solids_a, solids_b = _solids(a), _solids(b)
    if not solids_a or not solids_b:
        return True
    for inner, outer, inner_box, outer_box in ((solids_a, solids_b, whole_a, whole_b),
                                                (solids_b, solids_a, whole_b, whole_a)):
        if len(inner) == 1 and ((inner_box[0] < outer_box[0]).any() or (inner_box[1] > outer_box[1]).any()):
            continue  # it reaches outside the other shape's box: it is not inside it
        classifiers: dict[int, Any] = {}
        for solid in inner:
            point = _a_point(solid)
            if point is None:
                return True
            for i, other in enumerate(outer):
                if i not in classifiers:
                    classifiers[i] = _classifier(other)
                if _inside(point, classifiers[i]):
                    return True
    return False


def apart(a: TopoDS_Shape, b: TopoDS_Shape) -> bool:
    """True when the two located shapes certainly share no volume, so Common would find no overlap: no face box
    of one meets a face box of the other (their surfaces do not touch), and no solid of one has a point inside a
    solid of the other (neither is inside the other). False means "check": they may still be apart."""
    boxes_a, boxes_b = _face_boxes(a), _face_boxes(b)
    if boxes_a is None or boxes_b is None:
        return False
    (lo_a, hi_a), (lo_b, hi_b) = boxes_a, boxes_b
    for start in range(0, len(lo_a), 512):  # in slices: two 2000-face shapes stay a few MB
        la, ha = lo_a[start:start + 512, None, :], hi_a[start:start + 512, None, :]
        if ((la <= hi_b[None]) & (lo_b[None] <= ha)).all(axis=2).any():
            return False  # two faces' boxes meet: Common decides
    return not _one_inside(a, b, (lo_a.min(axis=0), hi_a.max(axis=0)), (lo_b.min(axis=0), hi_b.max(axis=0)))


# ---------------------------------------------------------------- apart by their meshes
MESH_DEFLECTION = 0.5  # mm: a coarse mesh is quick, and only widens the margin (fewer pairs found apart, none wrongly)
MESH_SAFETY = 2.0  # the margin is this many times both meshes' deflection: BRepMesh measures it at sample points
MESH_MIN_COST = 50_000  # faces of one times faces of the other below which Common is quicker than the meshes
_MESHES: OrderedDict[int, list[tuple[TopoDS_Shape, TopoDS_Shape, float | None]]] = OrderedDict()
_MESH_SHAPES = 32


def _meshed(shape: TopoDS_Shape) -> tuple[TopoDS_Shape, float | None]:
    """A meshed copy of ``shape`` (its topology, sharing its geometry: the shape itself stays without triangles)
    where ``shape`` is, and how far its triangles may be from its faces (the largest deflection BRepMesh reports,
    plus the faces' tolerance); None when a face has no triangles. Kept for the last few shapes."""
    from OCP.BRep import BRep_Tool
    from OCP.BRepBuilderAPI import BRepBuilderAPI_Copy
    from OCP.BRepMesh import BRepMesh_IncrementalMesh
    from OCP.TopAbs import TopAbs_FACE
    from OCP.TopoDS import TopoDS

    from ..geometry import indexed_map

    local = shape.Located(TopLoc_Location())
    for kept, copy, deflection in _MESHES.get(hash(local), []):
        if kept.IsSame(local):
            _MESHES.move_to_end(hash(local))
            return copy.Located(shape.Location()), deflection
    copy = BRepBuilderAPI_Copy(local, False, False).Shape()
    BRepMesh_IncrementalMesh(copy, MESH_DEFLECTION, False, 0.5, True)
    faces = indexed_map(copy, TopAbs_FACE)
    deflection: float | None = 0.0
    for i in range(1, faces.Extent() + 1):
        face = TopoDS.Face(faces.FindKey(i))
        tri = BRep_Tool.Triangulation_s(face, TopLoc_Location())
        if tri is None:
            deflection = None
            break
        deflection = max(deflection, tri.Deflection() + BRep_Tool.Tolerance_s(face))
    _MESHES.setdefault(hash(local), []).append((local, copy, deflection))
    _MESHES.move_to_end(hash(local))
    while len(_MESHES) > _MESH_SHAPES:
        _MESHES.popitem(last=False)
    return copy.Located(shape.Location()), deflection


def meshes_apart(a: TopoDS_Shape, b: TopoDS_Shape) -> bool:
    """True when the two located shapes certainly share no volume although their faces' boxes meet (a motor's hub
    inside a tire's ring): no triangle of one comes within ``MESH_SAFETY`` times both meshes' deflection of a
    triangle of the other (OCCT's ``BRepExtrema_ShapeProximity``), so their faces do not touch, and neither is inside
    the other. Like ``apart``, it only skips a Common that would find nothing."""
    from OCP.BRepExtrema import BRepExtrema_ShapeProximity

    (mesh_a, da), (mesh_b, db) = _meshed(a), _meshed(b)
    if da is None or db is None:
        return False
    proximity = BRepExtrema_ShapeProximity(MESH_SAFETY * (da + db) + 1e-3)
    if not (proximity.LoadShape1(mesh_a) and proximity.LoadShape2(mesh_b)):
        return False
    proximity.Perform()  # (its IsDone() is true only when it found faces that come near)
    if proximity.OverlapSubShapes1().Size() or proximity.OverlapSubShapes2().Size():
        return False
    boxes_a, boxes_b = _face_boxes(a), _face_boxes(b)
    if boxes_a is None or boxes_b is None:
        return False
    return not _one_inside(a, b, (boxes_a[0].min(axis=0), boxes_a[1].max(axis=0)),
                           (boxes_b[0].min(axis=0), boxes_b[1].max(axis=0)))


def near(a: TopoDS_Shape, b: TopoDS_Shape) -> TopoDS_Shape:
    """What of ``a`` can share volume with ``b``: ``a`` itself when it is one solid or every solid of it may, else a
    compound of only the solids of ``a`` that are not ``apart`` from ``b``. Common of the near solids finds the same
    overlap as Common of the whole shapes (a solid apart from ``b`` adds no volume and no face to it), and OCCT then
    intersects only them: a motor's one housing solid of 19 near a brake rotor, not every face of the motor (about
    1 s to 0.3 s a pair on a swing arm)."""
    from OCP.BRep import BRep_Builder
    from OCP.TopoDS import TopoDS_Compound

    solids = _solids(a)
    if len(solids) < 2:
        return a
    kept = [s for s in solids if not apart(s, b)]
    if len(kept) == len(solids) or not kept:  # (none: ``a`` was asked about only because it may share volume)
        return a
    compound = TopoDS_Compound()
    builder = BRep_Builder()
    builder.MakeCompound(compound)
    for solid in kept:
        builder.Add(compound, solid)
    return compound


STORE_DIR = "interference"
STORE_FORMAT = 2  # bump when what a pair's result holds, or how it is computed, changes
STORE_LIMIT = 4000  # pairs of built shapes kept on disk (each with up to _CACHE_SIZE placements)


@functools.cache
def _salt() -> str:
    """What a stored result also depends on: its format, the OCCT build and the limits it was computed with."""
    from ..kernel.diskcache import occt_version

    return f"{STORE_FORMAT}|{occt_version()}|{hashlib.blake2b(_DATA_TEXT.encode(), digest_size=8).hexdigest()}"


class PairStore:
    """Each ordered pair of built shapes' results on disk, in ``<cache>/interference/``: ``<a>-<b>.json`` holds up
    to ``_CACHE_SIZE`` relative poses' results (a result is None, or the overlap's volume and faces), and an
    overlap's common shape is a BREP beside it in ``a``'s coordinates, ``<a>-<b>-<key>.brep``. ``a`` and ``b`` are
    the shapes' BREP content hashes, so a rebuilt part that comes out the same keeps its results, and one that
    changed gets new ones."""

    MISSING: Any = object()

    def __init__(self, cache_dir: str | Path):
        self.folder = Path(cache_dir) / STORE_DIR
        self._loaded: dict[str, dict[str, Any]] = {}  # pair stem -> {pose key: entry}
        self._new: dict[str, dict[str, Any]] = {}  # pair stem -> {pose key: entry} computed in this solve

    @staticmethod
    def _stem(a: str, b: str) -> str:
        return f"{a}-{b}"

    @staticmethod
    def _key(key: _PoseKey) -> str:
        return repr(key)  # floats' repr round-trips exactly

    def _entries(self, stem: str) -> dict[str, Any]:
        if stem not in self._loaded:
            from ..kernel.diskcache import read_json

            data = read_json(self.folder / f"{stem}.json")
            ok = isinstance(data, dict) and data.get("salt") == _salt() and isinstance(data.get("results"), dict)
            self._loaded[stem] = dict(data["results"]) if ok else {}
        return self._loaded[stem]

    def get(self, a: str, b: str, key: _PoseKey) -> Any:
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

    def put(self, a: str, b: str, key: _PoseKey, value: dict[str, Any] | None) -> None:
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

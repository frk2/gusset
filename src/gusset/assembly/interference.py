"""Cross-check an empty exact Boolean with a mesh intersection and an exact interior witness."""

from __future__ import annotations

import time
import tomllib
from collections import OrderedDict
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from functools import cached_property
from importlib.resources import files
from typing import TypeVar
from weakref import WeakKeyDictionary

import numpy as np
from manifold3d import Error, Manifold, Mesh64, OpType
from OCP.Bnd import Bnd_Box
from OCP.BRep import BRep_Tool
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.BRepBndLib import BRepBndLib
from OCP.BRepBuilderAPI import BRepBuilderAPI_Copy, BRepBuilderAPI_MakeVertex
from OCP.BRepClass3d import BRepClass3d, BRepClass3d_SolidClassifier
from OCP.BRepExtrema import BRepExtrema_DistShapeShape
from OCP.BRepMesh import BRepMesh_IncrementalMesh
from OCP.GeomAbs import GeomAbs_Cone, GeomAbs_Cylinder, GeomAbs_Plane, GeomAbs_Sphere, GeomAbs_Torus
from OCP.gp import gp_Pnt, gp_Trsf
from OCP.IMeshTools import IMeshTools_Parameters
from OCP.Standard import Standard_Failure
from OCP.TopAbs import TopAbs_FACE, TopAbs_IN, TopAbs_REVERSED, TopAbs_SHELL, TopAbs_SOLID
from OCP.TopLoc import TopLoc_Location
from OCP.TopoDS import TopoDS, TopoDS_Shape, TopoDS_Solid

from ..geometry import indexed_map

_DATA = tomllib.loads(files("gusset.data").joinpath("interference.toml").read_text(encoding="utf-8"))
INTERFERENCE_MIN = _DATA["min_volume"]
VOLUME_PRECISION = _DATA["volume_precision"]
_ELEMENTARY = {GeomAbs_Plane, GeomAbs_Cylinder, GeomAbs_Cone, GeomAbs_Sphere, GeomAbs_Torus}
_POSE_CACHE_SIZE = 256  # one ball joint's sweep (125 samples) plus other recent poses
_PoseKey = tuple[tuple[float, ...], ...]
_MeshHit = tuple[float, float] | None
_Result = TypeVar("_Result")


def _matrix(transform: gp_Trsf) -> _PoseKey:
    return tuple(tuple(transform.Value(row, col) for col in range(1, 5)) for row in range(1, 4))


def _triangulate(solid: TopoDS_Solid, *, elementary: bool = False) -> Manifold | None:
    # Meshing changes the shape's face triangulations. Leave the part and viewer meshes alone.
    copy = BRepBuilderAPI_Copy(solid, False, False).Shape()
    if elementary:
        # A tight normal-angle budget over-refines small analytic fillets. Retain the
        # linear budget and have OCCT check surface deflection on every analytic face.
        params = IMeshTools_Parameters()
        params.Deflection = _DATA["mesh_deflection"]
        params.Angle = _DATA["elementary_mesh_angle"]
        params.InParallel = True
        params.EnableControlSurfaceDeflectionAllSurfaces = True
        mesher = BRepMesh_IncrementalMesh(copy, params)
    else:
        mesher = BRepMesh_IncrementalMesh(copy, _DATA["mesh_deflection"], False, _DATA["mesh_angle"], True)
    if not mesher.IsDone():
        return None
    vertices, triangles = [], []
    faces = indexed_map(copy, TopAbs_FACE)
    for i in range(1, faces.Extent() + 1):
        face = TopoDS.Face(faces.FindKey(i))
        location = TopLoc_Location()
        tri = BRep_Tool.Triangulation_s(face, location)
        if tri is None:
            return None
        transform = location.Transformation()
        start = len(vertices) - 1  # OCCT's indices start at one
        vertices.extend(tri.Node(k).Transformed(transform).Coord() for k in range(1, tri.NbNodes() + 1))
        reverse = face.Orientation() == TopAbs_REVERSED
        for k in range(1, tri.NbTriangles() + 1):
            a, b, c = tri.Triangle(k).Get()
            triangles.append((start + a, start + c, start + b) if reverse else (start + a, start + b, start + c))
    if not triangles:
        return None
    mesh = Mesh64(np.asarray(vertices, dtype=np.float64), np.asarray(triangles, dtype=np.uint64),
                  tolerance=_DATA["mesh_weld"])
    mesh.merge()
    result = Manifold(mesh)
    return result if result.status() == Error.NoError and result.volume() > 0 else None


@dataclass
class _Solid:
    shape: TopoDS_Solid
    _meshes: dict[bool, Manifold | None] = field(default_factory=dict, init=False, repr=False)

    @cached_property
    def bounds(self) -> Bnd_Box:
        box = Bnd_Box()
        BRepBndLib.AddOptimal_s(self.shape, box, False, True)
        return box

    @cached_property
    def elementary(self) -> bool:
        faces = indexed_map(self.shape, TopAbs_FACE)
        return all(BRepAdaptor_Surface(TopoDS.Face(faces.FindKey(i))).GetType() in _ELEMENTARY
                   for i in range(1, faces.Extent() + 1))

    def mesh(self, elementary: bool) -> Manifold | None:
        if elementary not in self._meshes:
            try:
                self._meshes[elementary] = _triangulate(self.shape, elementary=elementary)
            except Standard_Failure:
                self._meshes[elementary] = None  # no usable mesh is not evidence either way
        return self._meshes[elementary]

    @cached_property
    def classifier(self) -> BRepClass3d_SolidClassifier:
        return BRepClass3d_SolidClassifier(self.shape)

    @cached_property
    def shells(self) -> list[TopoDS_Shape]:
        outer = BRepClass3d.OuterShell_s(self.shape)
        shells = indexed_map(self.shape, TopAbs_SHELL)
        # A closed cavity is a boundary too. Checking only the outer shell overstates clearance.
        return ([outer] if not outer.IsNull() else []) + [
            shells.FindKey(i) for i in range(1, shells.Extent() + 1) if not shells.FindKey(i).IsSame(outer)
        ]

    def contains(self, point: gp_Pnt, tolerance: float) -> bool:
        self.classifier.Perform(point, tolerance)
        return self.classifier.State() == TopAbs_IN

    def clearance(self, point: gp_Pnt, tolerance: float) -> float:
        vertex = BRepBuilderAPI_MakeVertex(point).Vertex()
        depth = float("inf")
        for shell in self.shells:
            distance = BRepExtrema_DistShapeShape(vertex, shell)
            if not distance.IsDone() or distance.Value() <= tolerance:
                return 0.0
            depth = min(depth, distance.Value())
        return depth if self.shells else 0.0


@dataclass(eq=False)
class _Source:
    shape: TopoDS_Shape

    @cached_property
    def solids(self) -> list[_Solid]:
        indexed = indexed_map(self.shape, TopAbs_SOLID)
        return [_Solid(TopoDS.Solid(indexed.FindKey(i))) for i in range(1, indexed.Extent() + 1)]

    @cached_property
    def poses(self) -> WeakKeyDictionary[_Source, OrderedDict[_PoseKey, _MeshHit]]:
        return WeakKeyDictionary()

    @cached_property
    def results(self) -> WeakKeyDictionary[_Source, OrderedDict[tuple[_PoseKey, _PoseKey], object]]:
        return WeakKeyDictionary()


# The kernel keeps the original source wrappers for unchanged builds. Meshes leave this cache
# when the kernel drops or replaces a build. The cached source has a separate, unlocated wrapper.
_BUILT_SOURCES: WeakKeyDictionary[TopoDS_Shape, _Source] = WeakKeyDictionary()


def _box_span(a: Bnd_Box, b: Bnd_Box) -> float:
    return min(min(hi_a, hi_b) - max(lo_a, lo_b) for lo_a, hi_a, lo_b, hi_b in zip(
        a.CornerMin().Coord(), a.CornerMax().Coord(), b.CornerMin().Coord(), b.CornerMax().Coord(), strict=True))


def _outside_sphere(box: Bnd_Box, other: _Solid, to_other: gp_Trsf) -> bool:
    """Prove separation from a small solid using the sphere that encloses its bounds."""
    lo, hi = box.CornerMin(), box.CornerMax()
    center = gp_Pnt(*((a + b) / 2 for a, b in zip(lo.Coord(), hi.Coord(), strict=True))).Transformed(to_other)
    vertex = BRepBuilderAPI_MakeVertex(center).Vertex()
    distance = BRepExtrema_DistShapeShape(vertex, other.shape)
    return (distance.IsDone() and not distance.InnerSolution()
            and distance.Value() > lo.Distance(hi) / 2 + _DATA["min_depth"])


def _candidates(a: _Source, b: _Source, b_to_a: gp_Trsf, a_to_b: gp_Trsf) -> tuple[list[_Solid], list[_Solid]]:
    """Keep only solids that could contribute to a confirmed overlap."""
    candidates_a, candidates_b = set(), set()
    for j, sb in enumerate(b.solids):
        bounds_b = sb.bounds.Transformed(b_to_a)
        for i, sa in enumerate(a.solids):
            if sa.bounds.IsOut(bounds_b) or _box_span(sa.bounds, bounds_b) <= 2 * _DATA["min_depth"]:
                continue  # a witness must be a full clearance radius from the two boundaries
            # Compound hardware can contain many small solids (e.g. bearing rollers).
            if (len(a.solids) > 1 and _outside_sphere(sa.bounds, sb, a_to_b)
                    or len(b.solids) > 1 and _outside_sphere(sb.bounds, sa, b_to_a)):
                continue
            candidates_a.add(i)
            candidates_b.add(j)
    return ([a.solids[i] for i in sorted(candidates_a)], [b.solids[j] for j in sorted(candidates_b)])


def _mesh(solids: list[_Solid], elementary: bool) -> tuple[list[_Solid], Manifold]:
    usable = [(s, m) for s in solids if (m := s.mesh(elementary)) is not None]
    return [s for s, _ in usable], Manifold.batch_boolean([m for _, m in usable], OpType.Add)


def _witness_depth(common: Manifold, a: list[_Solid], b: list[_Solid], a_to_b: gp_Trsf) -> float | None:
    """Try interior points of the mesh overlap, then measure clearance on the exact solids."""
    tolerance = _DATA["min_depth"]
    mesh = common.to_mesh64()
    triangles = mesh.vert_properties[mesh.tri_verts, :3]
    centers = triangles.mean(axis=1)
    normals = np.cross(triangles[:, 1] - triangles[:, 0], triangles[:, 2] - triangles[:, 0])
    sizes = np.linalg.norm(normals, axis=1)
    x0, y0, z0, x1, y1, z1 = common.bounding_box()
    diagonal = np.linalg.norm([x1 - x0, y1 - y0, z1 - z0])
    # Intersection vertices usually lie on one input boundary. Instead take the midpoint of
    # the inward chord from a triangle's center to the next exiting face, largest faces first.
    for i in np.argsort(-sizes, kind="stable"):
        if not sizes[i]:
            break
        center, normal = centers[i], normals[i] / sizes[i]
        hits = common.ray_cast(center, center - normal * diagonal)
        exit_hit = next((h for h in hits if h.distance > 0 and np.dot(h.normal, normal) < 0), None)
        if exit_hit is None or exit_hit.distance * diagonal <= tolerance:
            continue
        p = gp_Pnt(*((center + exit_hit.position) / 2))
        q = p.Transformed(a_to_b)
        inside_a = [s for s in a if s.contains(p, tolerance)]
        if not inside_a:
            continue
        inside_b = [s for s in b if s.contains(q, tolerance)]
        if not inside_b:
            continue
        depth = min(max(s.clearance(p, tolerance) for s in inside_a),
                    max(s.clearance(q, tolerance) for s in inside_b))
        if depth > tolerance:
            return depth
    return None


def _check_pose(sa: _Source, sb: _Source, b_to_a: gp_Trsf, transform: _PoseKey) -> _MeshHit:
    a_to_b = b_to_a.Inverted()
    candidates_a, candidates_b = _candidates(sa, sb, b_to_a, a_to_b)
    if not candidates_a:
        return None
    # Keep the tighter angular budget on both operands if either has non-elementary
    # surfaces, including the spline/cylinder cases that motivated this cross-check.
    elementary = all(solid.elementary for solid in candidates_a + candidates_b)
    solids_a, mesh_a = _mesh(candidates_a, elementary)
    solids_b, mesh_b = _mesh(candidates_b, elementary)
    if elementary and (len(solids_a) != len(candidates_a) or len(solids_b) != len(candidates_b)):
        # An open or rejected elementary mesh is not evidence of separation.
        solids_a, mesh_a = _mesh(candidates_a, False)
        solids_b, mesh_b = _mesh(candidates_b, False)
    if not solids_a or not solids_b:
        return None
    common = mesh_a ^ mesh_b.transform(transform)
    volume = common.volume()
    if volume <= INTERFERENCE_MIN:
        return None
    depth = _witness_depth(common, solids_a, solids_b, a_to_b)
    return (volume, depth) if depth is not None else None


def _remember(cache: OrderedDict, key, value):
    cache[key] = value
    if len(cache) > _POSE_CACHE_SIZE:
        cache.popitem(last=False)
    return value


class MeshCrossCheck:
    """Reuse meshes, exact classifiers, checked relative poses and whole pair results for unchanged builds."""

    def __init__(self, shapes: Iterable[TopoDS_Shape] = ()):
        self._sources: dict[int, list[_Source]] = {}
        for shape in shapes:
            if (source := _BUILT_SOURCES.get(shape)) is None:
                source = _Source(shape.Located(TopLoc_Location()))
                _BUILT_SOURCES[shape] = source
            self._sources.setdefault(hash(source.shape), []).append(source)
        self.seconds = 0.0

    def _source(self, shape: TopoDS_Shape) -> _Source:
        local = shape.Located(TopLoc_Location())
        entries = self._sources.setdefault(hash(local), [])
        for source in entries:
            if local.IsEqual(source.shape):
                return source
        source = _Source(local)
        entries.append(source)
        return source

    def overlap(self, a: TopoDS_Shape, b: TopoDS_Shape) -> _MeshHit:
        started = time.perf_counter()
        try:
            sa, sb = self._source(a), self._source(b)
            # Intersect in A's source coordinates, so assemblies far from the origin
            # do not lose precision and neither source needs re-meshing at a new pose.
            b_to_a = a.Location().Transformation().Inverted().Multiplied(b.Location().Transformation())
            transform = _matrix(b_to_a)
            if (poses := sa.poses.get(sb)) is None:
                poses = sa.poses[sb] = OrderedDict()
            if transform in poses:
                poses.move_to_end(transform)
                return poses[transform]
            # No rounding: even a tiny shift is a different pose. Rebuilding either
            # source also invalidates the results by discarding its _Source.
            return _remember(poses, transform, _check_pose(sa, sb, b_to_a, transform))
        except Standard_Failure:
            return None  # a mesh hit that OCCT cannot confirm is not an interference finding
        finally:
            self.seconds += time.perf_counter() - started

    def reuse(self, a: TopoDS_Shape, b: TopoDS_Shape, check: Callable[[], _Result]) -> _Result:
        """The pair's earlier result when both built shapes are unchanged and at the same placements.

        The key is both absolute placements, not the relative pose: OCCT's exact Boolean then sees
        identical inputs, so its answer, face history and common shape cannot differ."""
        sa, sb = self._source(a), self._source(b)
        key = (_matrix(a.Location().Transformation()), _matrix(b.Location().Transformation()))
        if (results := sa.results.get(sb)) is None:
            results = sa.results[sb] = OrderedDict()
        if key in results:
            results.move_to_end(key)
            return results[key]
        return _remember(results, key, check())

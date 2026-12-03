"""Recognize stock tube in a STEP solid without reconstructing its toolpath."""

from __future__ import annotations

import math
from itertools import combinations
from typing import Any

from build123d import Plane, Shape
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.GeomAbs import GeomAbs_Plane, GeomAbs_Torus

from . import geom

# Geometric matching tolerance in mm, independent of any maker's stock tolerances.
_TOL = 1e-3


def _parallel(a, b) -> bool:
    return geom.norm(geom.cross(a, b)) < 1e-5


def _dims(profile, size, wall) -> dict[str, Any]:
    return {"profile": profile, "size": size, "wall": round(wall, 4)}


def _axial_bounds(shape, axis):
    box = Plane(origin=(0, 0, 0), z_dir=axis).to_local_coords(shape).bounding_box()
    return box.min.Z, box.max.Z


def _open_bore(shape, point, axis, lo, hi) -> bool:
    start = geom.add(point, geom.mul(axis, lo - geom.dot(point, axis) - 1))
    return not any(t <= hi - lo + 1 + _TOL for t in geom.ray_hits(shape, start, axis))


def _straight(shape, axis, center, skin, faces, dims):
    lo, hi = _axial_bounds(shape, axis)
    if not _open_bore(shape, center, axis, lo, hi):
        return None
    ops = {"cut"}
    for face in faces:
        if any(face.IsSame(side) for side in skin):
            continue
        ends = _axial_bounds(Shape.cast(face), axis)
        if min(ends[0] - lo, hi - ends[1]) > _TOL:
            continue
        surf = BRepAdaptor_Surface(face)
        if surf.GetType() == GeomAbs_Plane:
            if not _parallel(axis, geom.vec(surf.Plane().Axis().Direction())):
                ops.add("miter")
        elif (cyl := geom.cylinder(face)) and not _parallel(axis, cyl[2]):
            ops.add("cope")
        else:
            ops.add("contour")
    return {**dims, "cut_length": round(hi - lo, 4), "operations": sorted(ops), "bends": []}


def _round_straight(shape, faces, cylinders):
    for (f, c), (g, d) in combinations(cylinders, 2):
        r, point, axis = c
        s = d[0]
        if abs(r - s) <= _TOL or not geom.colinear(point, axis, d[1], d[2], _TOL):
            continue
        if s > r:
            r, s, f, g = s, r, g, f
        if not (_cylinder_normal(f) > 0 and _cylinder_normal(g) < 0):
            continue
        # An outer shoulder (e.g. a flanged bushing) is not straight stock tube.
        coaxial = [(face, rad) for face, (rad, p, a) in cylinders if geom.colinear(point, axis, p, a, _TOL)]
        if any(min(abs(rad - r), abs(rad - s)) > _TOL for _, rad in coaxial):
            continue
        if not all(_covers_turn([face for face, rad in coaxial if abs(rad - radius) < _TOL], point, axis)
                   for radius in (r, s)):
            continue
        out = _straight(shape, axis, point, [face for face, _ in coaxial], faces,
                        {**_dims("round", round(2 * r, 4), r - s), "inside_diameter": round(2 * s, 4)})
        if out is not None:
            return out
    return None


def _covers_turn(faces, point, axis) -> bool:
    """Both skins must wrap around the bore. A bent sheet or RHS corner is only a sector."""
    plane = Plane(origin=point, z_dir=axis)
    x, y = geom.vec(plane.x_dir), geom.vec(plane.y_dir)
    intervals = []
    for face in faces:
        surf = BRepAdaptor_Surface(face)
        lo, hi = surf.FirstUParameter(), surf.LastUParameter()
        if hi - lo >= math.tau - 1e-5:
            return True
        p = geom.sub(geom.vec(surf.Value((lo + hi) / 2, 0)), point)
        start = (math.atan2(geom.dot(p, y), geom.dot(p, x)) - (hi - lo) / 2) % math.tau
        end = start + hi - lo
        intervals.append((start, min(end, math.tau)))
        if end > math.tau:
            intervals.append((0, end - math.tau))
    reach = 0.0
    for start, end in sorted(intervals):
        if start > reach + 1e-5:
            return False
        reach = max(reach, end)
    return reach >= math.tau - 1e-5


def _cylinder_normal(face) -> float:
    _, point, axis = geom.cylinder(face)
    fp = geom.inside_point(face)
    if fp is None:
        return 0.0
    radial = geom.sub(fp.point, point)
    return geom.dot(fp.normal, geom.sub(radial, geom.mul(axis, geom.dot(radial, axis))))


def _walls(planes, axis):
    """Four signed planes of one pair of opposing walls, ordered from outside to inside and back."""
    offsets = []
    for face, point, normal in planes:
        if not _parallel(axis, normal):
            continue
        pos, sign = geom.dot(axis, point), math.copysign(1, geom.dot(axis, normal))
        if not any(abs(pos - p) < _TOL and sign == s for p, s, _ in offsets):
            offsets.append((pos, sign, face))
    offsets.sort(key=lambda item: item[0])
    if [s for _, s, _ in offsets] != [-1, 1, -1, 1]:
        return None
    a, b, c, d = [p for p, _, _ in offsets]
    if b - a <= _TOL or abs((b - a) - (d - c)) > _TOL:
        return None
    return (d - a, b - a, (a + d) / 2)


def _box_straight(shape, faces, cylinders):
    planes = []
    normals = []
    for face in faces:
        surf = BRepAdaptor_Surface(face)
        if surf.GetType() == GeomAbs_Plane and (fp := geom.inside_point(face)):
            planes.append((face, fp.point, fp.normal))
            if not any(_parallel(fp.normal, n) for n in normals):
                normals.append(fp.normal)
    wall_pairs = [(n, m) for n in normals if (m := _walls(planes, n))]
    for (x, (w, t, cx)), (y, (h, u, cy)) in combinations(wall_pairs, 2):
        if abs(geom.dot(x, y)) > 1e-5 or abs(t - u) > _TOL:
            continue
        axis = geom.unit(geom.cross(x, y))
        center = geom.add(geom.mul(x, cx), geom.mul(y, cy))
        skin = [f for f, _, n in planes if _parallel(x, n) or _parallel(y, n)]
        skin += [f for f, (_, _, a) in cylinders if _parallel(axis, a)]  # rounded corners
        profile = "square" if abs(w - h) < _TOL else "rectangular"
        size = round(w, 4) if profile == "square" else sorted([round(w, 4), round(h, 4)], reverse=True)
        out = _straight(shape, axis, center, skin, faces, _dims(profile, size, (t + u) / 2))
        if out is not None:
            return out
    return None


def _round_bends(shape, faces, cylinders):
    tori = []
    for face in faces:
        surf = BRepAdaptor_Surface(face)
        if surf.GetType() != GeomAbs_Torus:
            continue
        tor = surf.Torus()
        u, v = surf.LastUParameter() - surf.FirstUParameter(), surf.LastVParameter() - surf.FirstVParameter()
        if v < math.tau - 1e-4 or u >= math.tau - 1e-4:
            continue  # not a full annular wall sweeping less than one turn
        loc = geom.vec(tor.Location())
        axis = geom.vec(tor.Axis().Direction())
        p = geom.sub(geom.vec(surf.Value(surf.FirstUParameter() + u / 2, 0)), loc)
        radial = geom.unit(geom.sub(p, geom.mul(axis, geom.dot(p, axis))))
        fp = geom.inside_point(face)
        if fp is None:
            continue
        p = geom.sub(fp.point, loc)
        normal = geom.sub(p, geom.mul(geom.unit(geom.sub(p, geom.mul(axis, geom.dot(p, axis)))),
                                     tor.MajorRadius()))
        outer = geom.dot(fp.normal, normal) > 0
        tori.append((face, loc, axis, tor.MajorRadius(), tor.MinorRadius(), u, radial, outer))
    bends, sizes = [], []
    for (a, p, az, r, s, u, rad, outer), (b, q, bz, rr, ss, uu, brad, b_outer) in combinations(tori, 2):
        if (math.dist(p, q) > _TOL or not _parallel(az, bz) or abs(r - rr) > _TOL or
                abs(s - ss) <= _TOL or max(s, ss) >= r or abs(u - uu) > 1e-4 or math.dist(rad, brad) > 1e-4 or
                outer == b_outer or outer != (s > ss)):
            continue
        sizes.append((2 * max(s, ss), abs(s - ss)))
        bends.append({"radius": round(r, 4), "angle": round(math.degrees(u), 4),
                      "arc_length": round(r * u, 4), "faces": [a, b]})
    if not bends or any(math.dist(sizes[0], s) > _TOL for s in sizes):
        return None
    size, wall = sizes[0]
    r_out, r_in = size / 2, size / 2 - wall
    out = {**_dims("round", round(size, 4), wall), "inside_diameter": round(2 * r_in, 4),
           "operations": ["bend"], "bends": bends}

    # A perfect swept annulus has volume = section area × centreline length, even out of plane.
    # Use this only when all other surfaces are matching cylindrical skins and two square ends.
    sides = [f for bend in bends for f in bend["faces"]]
    sides += [f for f, (r, _, _) in cylinders
              if (abs(r - r_out) < _TOL and _cylinder_normal(f) > 0) or
              (abs(r - r_in) < _TOL and _cylinder_normal(f) < 0)]
    ends = [f for f in faces if not any(f.IsSame(side) for side in sides)]
    area = math.pi * (r_out * r_out - r_in * r_in)
    if len(ends) == 2 and all(BRepAdaptor_Surface(f).GetType() == GeomAbs_Plane
                              and math.isclose(geom.area(f), area, rel_tol=1e-6) for f in ends):
        out["centerline_length"] = round(shape.volume / area, 4)
    return out


def tube_features(shape) -> dict[str, Any] | None:
    """An analytic round bend, or straight round/square/rectangular stock with an open bore.

    The shape is never transformed except for measurement. No material, bend sequence or tooling
    is inferred. End-cut hints describe geometry, not the tool that created it.
    """
    faces = geom.faces(shape)
    cylinders = [(f, c) for f in faces if (c := geom.cylinder(f))]
    return (_round_bends(shape, faces, cylinders) or _round_straight(shape, faces, cylinders)
            or _box_straight(shape, faces, cylinders))


def tube_description(features: dict[str, Any]) -> dict[str, Any]:
    return {**features, "bends": [{k: v for k, v in b.items() if k != "faces"} for b in features["bends"]]}

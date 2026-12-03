"""Measure stock tube from its analytic skins, not from the volume left after cutting."""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass
from itertools import combinations
from random import Random
from typing import Any

from build123d import Plane, Shape
from OCP.BRepAdaptor import BRepAdaptor_Curve, BRepAdaptor_Surface
from OCP.BRepAlgoAPI import BRepAlgoAPI_Section
from OCP.GeomAbs import GeomAbs_Circle, GeomAbs_Plane, GeomAbs_Torus
from OCP.gp import gp_Dir, gp_Pln, gp_Pnt

from . import geom

# Geometric tolerances, independent of the maker's stock and tooling tolerances.
_TOL = 1e-3  # mm, for coincident axes and radii
_ANGLE_TOL = 1e-5  # radians


class TubeRecognitionError(ValueError):
    """The geometry did not establish a stock tube section."""


def _parallel(a, b) -> bool:
    return geom.norm(geom.cross(a, b)) < _ANGLE_TOL


def _dims(profile, size, wall) -> dict[str, Any]:
    return {"profile": profile, "size": size, "wall": round(wall, 4)}


def _axial_bounds(shape, axis):
    box = Plane(origin=(0, 0, 0), z_dir=axis).to_local_coords(shape).bounding_box()
    return box.min.Z, box.max.Z


def _open_bore(shape, point, axis, lo, hi) -> bool:
    start = geom.add(point, geom.mul(axis, lo - geom.dot(point, axis) - 1))
    return not any(t <= hi - lo + 1 + _TOL for t in geom.ray_hits(shape, start, axis))


def _on_axis(point, axis, p):
    return geom.add(point, geom.mul(axis, geom.dot(geom.sub(p, point), axis)))


def _axis_offset(point, axis, p):
    return math.dist(p, _on_axis(point, axis, p))


def _circle_angle(p, x, y):
    return math.atan2(geom.dot(p, y), geom.dot(p, x))


def _sweep_intervals(spans):
    """Union of circular spans, expressed in one frame even if faces have different seams."""
    intervals = []
    for mid, width in spans:
        if width >= math.tau - _ANGLE_TOL:
            return [(0.0, math.tau)]
        lo = (mid - width / 2) % math.tau
        hi = lo + width
        intervals.append((lo, min(hi, math.tau)))
        if hi > math.tau:
            intervals.append((0.0, hi - math.tau))
    merged = []
    for lo, hi in sorted(intervals):
        if merged and lo <= merged[-1][1] + _ANGLE_TOL:
            merged[-1] = (merged[-1][0], max(hi, merged[-1][1]))
        else:
            merged.append((lo, hi))
    return merged


def _coverage(spans):
    return sum(hi - lo for lo, hi in _sweep_intervals(spans))


def _cylinder_wrap(faces, point, axis):
    plane = Plane(origin=point, z_dir=axis)
    x, y = geom.vec(plane.x_dir), geom.vec(plane.y_dir)
    spans = []
    for face in faces:
        surf = BRepAdaptor_Surface(face)
        lo, hi = surf.FirstUParameter(), surf.LastUParameter()
        p = geom.sub(geom.vec(surf.Value((lo + hi) / 2, 0)), point)
        spans.append((_circle_angle(p, x, y), hi - lo))
    return _coverage(spans)


def _cylinder_normal(face, cyl):
    _, point, axis = cyl
    fp = geom.inside_point(face)
    return geom.dot(fp.normal, geom.sub(fp.point, _on_axis(point, axis, fp.point))) if fp else 0.0


def _axis_groups(cylinders):
    groups = []
    for face, c in cylinders:
        _, p, a = c
        for g in groups:
            _, (_, q, b) = g[0]
            if _parallel(a, b) and _axis_offset(q, b, p) <= _TOL:
                g.append((face, c))
                break
        else:
            groups.append([(face, c)])
    return groups


def _radius_groups(items):
    """Group (face, radius, outer) records on an already matched axis/spine."""
    groups = []
    for face, radius, outer in items:
        for r, is_outer, fs in groups:
            if outer == is_outer and abs(r - radius) <= _TOL:
                fs.append(face)
                break
        else:
            groups.append((radius, outer, [face]))
    return groups


def _round_pair(items, wrap: Callable, label):
    # Partial skins left by laser cuts are fine, but a pair of shallow sectors is just a
    # curved sheet or a rounded box corner, not evidence of an annular section.
    groups = [(r, outer, fs, wrap(fs)) for r, outer, fs in _radius_groups(items)]
    walls = [g for g in groups if g[3] > math.pi + _ANGLE_TOL]
    if len(walls) == 2:
        a, b = sorted(walls, key=lambda g: g[0], reverse=True)
        if a[1] and not b[1] and a[0] - b[0] > _TOL:
            return a[0], b[0], a[2] + b[2]
    radii = ", ".join(f"{'outer' if o else 'inner'} R{r:.5g} ({math.degrees(w):.3g}° wrap)"
                      for r, o, _, w in groups)
    if len(walls) > 2:
        raise TubeRecognitionError(f"{label} has varying wall or shoulders: {radii}")
    raise TubeRecognitionError(f"{label} needs coaxial outer/inner walls: {radii}")


@dataclass
class Straight:
    point: geom.Vec
    axis: geom.Vec
    lo: float
    hi: float

    def axial(self, point):
        return geom.dot(point, self.axis)

    def radius_at(self, point):
        return _axis_offset(self.point, self.axis, point)

    def accepts(self, point):
        return self.lo - _TOL <= self.axial(point) <= self.hi + _TOL

    def tips(self):
        along = self.axial(self.point)
        return [(geom.add(self.point, geom.mul(self.axis, end - along)), into)
                for end, into in ((self.lo, self.axis), (self.hi, geom.mul(self.axis, -1)))]

    def station(self, distance):
        return geom.add(self.tips()[0][0], geom.mul(self.axis, distance)), self.axis

    @property
    def length(self):
        return self.hi - self.lo


@dataclass
class Arc:
    center: geom.Vec
    normal: geom.Vec
    x: geom.Vec
    y: geom.Vec
    radius: float
    start: float
    angle: float

    def radius_at(self, point):
        v = geom.sub(point, self.center)
        z = geom.dot(v, self.normal)
        return math.hypot(geom.norm(geom.sub(v, geom.mul(self.normal, z))) - self.radius, z)

    def accepts(self, point):
        a = _circle_angle(geom.sub(point, self.center), self.x, self.y)
        return (a - self.start + _ANGLE_TOL) % math.tau <= self.angle + 2 * _ANGLE_TOL

    def tips(self):
        p, d = self.station(self.length)
        return [self.station(0), (p, geom.mul(d, -1))]

    def station(self, distance):
        a = self.start + distance / self.radius
        radial = geom.add(geom.mul(self.x, math.cos(a)), geom.mul(self.y, math.sin(a)))
        return geom.add(self.center, geom.mul(radial, self.radius)), geom.cross(self.normal, radial)

    @property
    def length(self):
        return self.radius * self.angle


def _torus_radial(p, normal):
    return geom.unit(geom.sub(p, geom.mul(normal, geom.dot(p, normal))))


def _arc_walls(faces):
    groups = []
    for face in faces:
        surf = BRepAdaptor_Surface(face)
        if surf.GetType() != GeomAbs_Torus:
            continue
        tor = surf.Torus()
        center = geom.vec(tor.Location())
        axis = geom.vec(tor.Axis().Direction())
        radius = tor.MajorRadius()
        for p, a, r, fs in groups:
            if math.dist(center, p) <= _TOL and _parallel(axis, a) and abs(radius - r) <= _TOL:
                fs.append(face)
                break
        else:
            groups.append((center, axis, radius, [face]))
    for center, axis, radius, fs in groups:
        frame = Plane(origin=center, z_dir=axis)
        x, y = geom.vec(frame.x_dir), geom.vec(frame.y_dir)
        major_spans, minor_spans, walls = {}, {}, []
        for face in fs:
            surf = BRepAdaptor_Surface(face)
            minor = surf.Torus().MinorRadius()
            if minor >= radius or not (fp := geom.inside_point(face)):
                continue
            u0, u1 = surf.FirstUParameter(), surf.LastUParameter()
            v0, v1 = surf.FirstVParameter(), surf.LastVParameter()
            u = (u0 + u1) / 2
            radial = _torus_radial(geom.sub(geom.vec(surf.Value(u, 0)), center), axis)
            major_spans[face] = (_circle_angle(radial, x, y), u1 - u0)
            v = geom.sub(geom.vec(surf.Value(u, (v0 + v1) / 2)), center)
            minor_spans[face] = (_circle_angle(geom.sub(v, geom.mul(radial, radius)), radial, axis), v1 - v0)
            p = geom.sub(fp.point, center)
            n = geom.sub(p, geom.mul(_torus_radial(p, axis), radius))
            walls.append((face, minor, geom.dot(fp.normal, n) > 0))
        try:
            outer, inner, skin = _round_pair(walls, lambda fs, spans=minor_spans: _coverage(spans[f] for f in fs),
                                             f"bend R{radius:.5g}")
        except TubeRecognitionError as exc:
            yield exc
            continue
        intervals = _sweep_intervals(major_spans[f] for f in skin)
        # The largest uncovered gap is outside the bend. Smaller gaps can be cut away.
        gaps = [(lo - hi, lo) for (_, hi), (lo, _) in zip(intervals, intervals[1:], strict=False)]
        gaps.append((intervals[0][0] + math.tau - intervals[-1][1], intervals[0][0]))
        gap, start = max(gaps)
        if gap <= _ANGLE_TOL:
            yield TubeRecognitionError(f"bend R{radius:.5g} wraps 360°; a tube needs an open centreline")
        else:
            yield Arc(center, axis, x, y, radius, start, math.tau - gap), outer, inner, skin


def _straight_walls(cylinders):
    for group in _axis_groups(cylinders):
        _, point, axis = group[0][1]
        walls = [(f, c[0], _cylinder_normal(f, c) > 0) for f, c in group]
        if not any(o for _, _, o in walls):
            continue  # a cross hole or cope is entirely concave
        try:
            outer, inner, skin = _round_pair(walls, lambda fs, p=point, a=axis: _cylinder_wrap(fs, p, a), "straight")
        except TubeRecognitionError as exc:
            yield exc
            continue
        bounds = [_axial_bounds(Shape.cast(f), axis) for f in skin]
        yield Straight(point, axis, min(lo for lo, _ in bounds), max(hi for _, hi in bounds)), outer, inner, skin


def _tips(segments):
    """An open, unbranched chain of tangent straights and circular arcs."""
    ends = [(i, p, axis) for i, s in enumerate(segments) for p, axis in s.tips()]
    neighbors: list[set[int]] = [set() for _ in segments]
    free = []
    for i, point, axis in ends:
        matches = [j for j, p, d in ends if i != j and math.dist(p, point) <= 2 * _TOL
                   and geom.dot(axis, d) < 0 and _parallel(axis, d)]
        if not matches:
            free.append((point, axis))
        elif len(matches) != 1:
            raise TubeRecognitionError(f"centreline branches near {tuple(round(v, 4) for v in point)} mm")
        else:
            neighbors[i].add(matches[0])
    seen, todo = set(), {0}
    while todo:
        i = todo.pop()
        seen.add(i)
        todo.update(neighbors[i] - seen)
    if len(free) != 2 or len(seen) != len(segments):
        raise TubeRecognitionError(f"centreline is not one tangent analytic path: {len(segments)} segments, "
                                   f"{len(free)} open ends (expected 2)")
    return free


def _cut_ops(faces, skin, tips, cylinders):
    """Read geometric cut hints; no laser operations or bend program are recreated."""
    cut = [f for f in faces if f not in skin]
    holes = set()
    for group in _axis_groups([(f, c) for f, c in cylinders if f in cut and _cylinder_normal(f, c) < 0]):
        _, p, a = group[0][1]
        for _, _, fs in _radius_groups((f, c[0], False) for f, c in group):
            if _cylinder_wrap(fs, p, a) >= math.tau - _ANGLE_TOL:
                holes.update(fs)

    ops = {"cut"} if cut else set()
    for f in cut:
        surf = BRepAdaptor_Surface(f)
        # Use the axial bounds of each terminal skin, not the world bounding box, for end cuts.
        end_axes = []
        for p, a in tips:
            lo, _ = _axial_bounds(Shape.cast(f), a)
            if abs(lo - geom.dot(p, a)) <= 2 * _TOL:
                end_axes.append(a)
        if f in holes and not end_axes:
            ops.add("hole")
        elif surf.GetType() == GeomAbs_Plane:
            n = geom.vec(surf.Plane().Axis().Direction())
            if any(_parallel(a, n) for a in end_axes):
                continue  # square end
            if any(_ANGLE_TOL < abs(geom.dot(a, n)) < 1 - _ANGLE_TOL for a in end_axes):
                ops.add("miter")
            elif any(abs(geom.dot(a, n)) <= _ANGLE_TOL for _, a in tips):
                ops.add("slot")
            else:
                ops.add("contour")
        elif (c := geom.cylinder(f)) and any(not _parallel(a, c[2]) for a in end_axes):
            ops.add("cope")
        else:
            ops.add("contour")
    return ops


def _section_radii(shape, point, tangent):
    """Read coaxial circular edges of a transverse section, including split or cut circles."""
    section = BRepAlgoAPI_Section(shape.wrapped, gp_Pln(gp_Pnt(*point), gp_Dir(*tangent)))
    if not section.IsDone():
        return []
    radii = []
    for e in geom.edges(section.Shape()):
        curve = BRepAdaptor_Curve(e)
        if curve.GetType() != GeomAbs_Circle:
            continue
        circle = curve.Circle()
        radius = circle.Radius()
        if math.dist(point, geom.vec(circle.Location())) <= _TOL and not any(
                abs(radius - r) <= _TOL for r in radii):
            radii.append(radius)
    return sorted(radii)


def _sectioned_round(shape, segments, outer, inner):
    """When a cut hides the end section, measure at four dispersed, repeatable random stations."""
    rng = Random(0)
    length = sum(s.length for s in segments)
    readings = []
    for band in range(4):
        walk = (band + rng.uniform(0.1, 0.9)) * length / 4
        for segment in segments:
            if walk <= segment.length:
                point, tangent = segment.station(walk)
                break
            walk -= segment.length
        radii = _section_radii(shape, point, tangent)
        if any(min(abs(r - inner), abs(r - outer)) > _TOL for r in radii):
            raise TubeRecognitionError(f"cross-section at {tuple(round(v, 3) for v in point)} mm measured "
                                       f"radii {[round(r, 4) for r in radii]} mm; "
                                       f"expected constant wall between R{inner:.5g} and R{outer:.5g} mm")
        if len(radii) == 2:
            readings.append(radii)
    # A section can land on a cut and lack one or both arcs. Use the paired analytic surfaces
    # when no sampled section shows both walls.
    if readings:
        inner, outer = (sum(rs) / len(readings) for rs in zip(*readings, strict=True))
    return outer, inner


def _round(shape, faces, cylinders):
    pairs, issues = [], []
    for candidate in (*_straight_walls(cylinders), *_arc_walls(faces)):
        if isinstance(candidate, TubeRecognitionError):
            issues.append(str(candidate))
        else:
            pairs.append(candidate)
    if not pairs:
        # Include numerical evidence when the bore exists but is off axis.
        skins = [(c, _cylinder_normal(f, c)) for f, c in sorted(cylinders, key=lambda item: -geom.area(item[0]))]
        for c, o in skins:
            if o <= 0:
                continue
            offsets = [(_axis_offset(c[1], c[2], d[1]), d[0]) for d, n in skins
                       if n < 0 and d[0] < c[0] and _parallel(c[2], d[2])]
            if offsets and (offset := min(offsets))[0] > _TOL:
                issues.insert(0, f"outer R{c[0]:.5g}, inner R{offset[1]:.5g}: axes offset {offset[0]:.5g} mm")
                break
        raise TubeRecognitionError(_diagnostics(issues) or "no coaxial cylindrical or toroidal walls")
    segments, skin = [], set()
    _, outer, inner, _ = pairs[0]
    for segment, r, s, fs in pairs:
        if max(abs(r - outer), abs(s - inner)) > _TOL:
            raise TubeRecognitionError(f"wall varies along centreline: OD {2 * outer:.5g}, wall {outer - inner:.5g} "
                                       f"vs OD {2 * r:.5g}, wall {r - s:.5g} mm")
        segments.append(segment)
        skin.update(fs)
    tips = _tips(segments)
    # A cut can remove stock, but cannot add material outside the OD or inside the bore.
    # Check the remaining faces against all in-span straight/arc sections.
    for f in faces:
        if f in skin:
            continue
        pts = geom.sample(f, 5) or [geom.inside_point(f)]
        for fp in pts:
            if fp is None:
                continue
            radii = [s.radius_at(fp.point) for s in segments if s.accepts(fp.point)]
            if not any(inner - _TOL <= r <= outer + _TOL for r in radii):
                measured = ", ".join(f"{r:.5g}" for r in radii) or "no analytic span here"
                kind = BRepAdaptor_Surface(f).GetType().name.removeprefix("GeomAbs_").lower()
                raise TubeRecognitionError(f"{kind} face doesn't fit the analytic tube wall "
                                           f"R{inner:.5g}–R{outer:.5g} mm (measured {measured})")
    ops = _cut_ops(faces, skin, tips, cylinders)
    if ops & {"contour", "cope", "miter", "slot"}:
        outer, inner = _sectioned_round(shape, segments, outer, inner)
    bends = [{"radius": round(s.radius, 4), "angle": round(math.degrees(s.angle), 4),
              "arc_length": round(s.length, 4), "faces": fs}
             for s, _, _, fs in pairs if isinstance(s, Arc)]
    out = {**_dims("round", round(2 * outer, 4), outer - inner), "inside_diameter": round(2 * inner, 4),
           "bends": bends}
    if bends:
        ops.add("bend")
        out["centerline_length"] = round(sum(s.length for s in segments), 4)
    else:
        [s] = segments
        if not _open_bore(shape, s.point, s.axis, s.lo, s.hi):
            raise TubeRecognitionError(f"bore Ø{2 * inner:.5g} mm is blocked over the {s.length:.5g} mm span")
        out["cut_length"] = round(s.length, 4)
    return {**out, "operations": sorted(ops)}


def _diagnostics(issues):
    distinct = list(dict.fromkeys(issues))
    return "; ".join(distinct[:3]) + (f"; {len(distinct) - 3} other wall candidates" if len(distinct) > 3 else "")


def _walls(planes, axis):
    """Candidate pairs of opposing walls; extra coplanar or parallel slot faces aren't skins."""
    offsets = []
    for face, point, normal in planes:
        if not _parallel(axis, normal):
            continue
        pos, sign = geom.dot(axis, point), math.copysign(1, geom.dot(axis, normal))
        for p, s, fs in offsets:
            if abs(pos - p) < _TOL and sign == s:
                fs.append(face)
                break
        else:
            offsets.append((pos, sign, [face]))
    offsets.sort(key=lambda item: item[0])
    if len(offsets) < 4 or offsets[0][1] != -1 or offsets[-1][1] != 1:
        return
    a, _, left = offsets[0]
    d, _, right = offsets[-1]
    for (b, sb, inner_left), (c, sc, inner_right) in combinations(offsets[1:-1], 2):
        if sb == 1 and sc == -1 and b - a > _TOL and d - c > _TOL and c - b > _TOL:
            yield a, b, c, d, left + inner_left + inner_right + right


def _box_corner(cyl, axis, x, y, offsets):
    r, p, u = cyl
    if not _parallel(axis, u):
        return False
    px, py = geom.dot(p, x), geom.dot(p, y)
    return any(abs(min(px - left, right - px) - r) <= _TOL and
               abs(min(py - back, front - py) - r) <= _TOL for left, right, back, front in offsets)


def _box_straight(shape, faces, cylinders):
    planes, normals = [], []
    for face in faces:
        if geom.surface_type(face) == "plane" and (fp := geom.inside_point(face)):
            planes.append((face, fp.point, fp.normal))
            if not any(_parallel(fp.normal, n) for n in normals):
                normals.append(fp.normal)
    issues = []
    for x, y in combinations(normals, 2):
        if abs(geom.dot(x, y)) > _ANGLE_TOL:
            continue
        axis = geom.unit(geom.cross(x, y))
        for a, b, c, d, x_skin in _walls(planes, x):
            for e, f, g, h, y_skin in _walls(planes, y):
                walls = (b - a, d - c, f - e, h - g)
                if max(walls) - min(walls) > _TOL:
                    issues.append(f"box wall thicknesses {', '.join(f'{w:.5g}' for w in walls)} mm")
                    continue
                w, v, t = d - a, h - e, sum(walls) / 4
                center = geom.add(geom.mul(x, (a + d) / 2), geom.mul(y, (e + h) / 2))
                lo, hi = _axial_bounds(shape, axis)
                if not _open_bore(shape, center, axis, lo, hi):
                    issues.append(f"box bore {c - b:.5g} × {g - f:.5g} mm is blocked")
                    continue
                skin = set(x_skin + y_skin)
                # Longitudinal cylinders at the corners of the box section.
                skin.update(fa for fa, cyl in cylinders
                            if _box_corner(cyl, axis, x, y, ((a, d, e, h), (b, c, f, g))))
                for face in faces:
                    for fp in geom.sample(face, 3):
                        px, py = geom.dot(fp.point, x), geom.dot(fp.point, y)
                        if not (a - _TOL <= px <= d + _TOL and e - _TOL <= py <= h + _TOL):
                            break
                    else:
                        continue
                    break
                else:
                    profile = "square" if abs(w - v) < _TOL else "rectangular"
                    size = round(w, 4) if profile == "square" else sorted([round(w, 4), round(v, 4)], reverse=True)
                    tips = Straight(center, axis, lo, hi).tips()
                    ops = _cut_ops(faces, skin, tips, cylinders)
                    return {**_dims(profile, size, t), "cut_length": round(hi - lo, 4),
                            "operations": sorted(ops), "bends": []}
                issues.append(f"faces extend beyond measured box section {w:.5g} × {v:.5g} mm")
    raise TubeRecognitionError(_diagnostics(issues) or
                               f"no two orthogonal pairs of opposing planar walls ({len(planes)} planar faces)")


def tube_features(shape) -> dict[str, Any]:
    """Identify straight stock or an analytic round bend. Never change the source geometry."""
    faces = geom.faces(shape)
    cylinders = [(f, c) for f in faces if (c := geom.cylinder(f))]
    try:
        return _round(shape, faces, cylinders)
    except TubeRecognitionError as round_error:
        try:
            return _box_straight(shape, faces, cylinders)
        except TubeRecognitionError as box_error:
            raise TubeRecognitionError(f"no recognizable stock tube profile. Round: {round_error}. "
                                       f"Square/rectangular: {box_error}.") from None


def tube_description(features: dict[str, Any]) -> dict[str, Any]:
    return {**features, "bends": [{k: v for k, v in b.items() if k != "faces"} for b in features["bends"]]}

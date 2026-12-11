"""Sheet metal builder: base flange, edge flanges, tabs, cut-outs, holes and PEM hardware.

The part is a tree of flats (*regions*) joined by bends. Each region is a 2D outline in its
own coordinates, extruded by the sheet thickness t. A bend joins a parent region's straight
edge to a child flange with an inside radius, an angle and a K-factor. From that one
construction the builder makes both:

* the **folded solid**: every region placed by its folded frame, plus each bend as a
  cylindrical shell of inside radius r and outside radius r + t, and
* the **flat pattern**: every region placed by its flat frame, each bend replaced by a flat
  strip one bend allowance long, ``BA = angle * (r + K t)``.

Region coordinates: the base flange uses the profile's own XY. An edge flange has x along
its bend line (centred on the flange) and y away from the bend, measured from the parent's
outer mold line, so the flange's free edge is at ``y = length`` (outside dimension) and its
flat starts at ``y = setback``. The material occupies local z in [0, t]; ``direction="up"``
bends towards +z (the parent's top side).
"""

from __future__ import annotations

import csv
import io
import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from build123d import (
    Circle,
    Edge,
    Face,
    Location,
    Part,
    Plane,
    Pos,
    Rectangle,
    Sketch,
    Solid,
    extrude,
)
from OCP.gp import gp_Ax1, gp_Dir, gp_Pnt, gp_Trsf

from ..provenance import SheetMetal
from . import data, geom
from .base import BuilderError, Finding, ProcessBuilder, fmt

EPS = 1e-6
OVERCUT = 0.05  # trims and reliefs extend this far past the outline so the cut is clean

SIDES = {
    "+x": (1.0, 0.0), "-x": (-1.0, 0.0), "+y": (0.0, 1.0), "-y": (0.0, -1.0),
    "right": (1.0, 0.0), "left": (-1.0, 0.0), "back": (0.0, 1.0), "front": (0.0, -1.0),
    "end": (0.0, 1.0),
}


def _v2(p) -> tuple[float, float]:
    if hasattr(p, "X"):
        return (float(p.X), float(p.Y))
    return (float(p[0]), float(p[1]))


def _loc2d(origin: tuple[float, float], xdir: tuple[float, float]) -> Location:
    return Location((origin[0], origin[1], 0.0), (0.0, 0.0, math.degrees(math.atan2(xdir[1], xdir[0]))))


def _to_sketch(profile, where: str) -> Sketch:
    if isinstance(profile, Sketch):
        return profile
    if isinstance(profile, Face):
        return Sketch(profile.wrapped)
    if hasattr(profile, "sketch"):  # a BuildSketch
        return profile.sketch
    raise BuilderError(f"{where} needs a 2D profile (a build123d Sketch or Face, e.g. Rectangle(40, 30)), "
                       f"got {type(profile).__name__}")


def _rect(x0: float, x1: float, y0: float, y1: float) -> Sketch:
    return Pos((x0 + x1) / 2, (y0 + y1) / 2) * Rectangle(abs(x1 - x0), abs(y1 - y0))


@dataclass
class Hole:
    center: tuple[float, float]
    diameter: float
    pem: str | None = None  # PEM part number when the hole carries hardware


@dataclass
class Region:
    """One flat of the part: the base flange or an edge flange."""

    sheet: SheetMetalBuilder
    name: str
    outline: Sketch  # nominal outline in local coordinates
    parent_bend: Bend | None = None
    base_part: Any = None  # a 3D plate given to base_flange(), kept as is
    tabs: list[Sketch] = field(default_factory=list)
    cutouts: list[Sketch] = field(default_factory=list)
    holes: list[Hole] = field(default_factory=list)
    bends: list[Bend] = field(default_factory=list)  # bends to child flanges
    folded: Location = field(default_factory=Location)
    flat: Location = field(default_factory=Location)

    def __repr__(self) -> str:
        return f"<sheet region {self.name}>"

    # 2D outlines ---------------------------------------------------------
    def nominal(self) -> Sketch:
        """Outline plus tabs minus cut-outs, before bend trims, reliefs and holes."""
        s = self.outline
        for tab in self.tabs:
            s = s + tab
        for cut in self.cutouts:
            s = s - cut
        return s

    def final(self) -> Sketch:
        s = self.nominal()
        for bend in self.bends:
            s = s - bend.trim()
            for relief in bend.relief_shapes():
                s = s - relief
        for hole in self.holes:
            if hole.diameter > EPS:
                s = s - Pos(*hole.center) * Circle(hole.diameter / 2)
        return s

    def solid(self) -> Part:
        t = self.sheet.t
        final = self.final()
        if self.base_part is not None:
            body = self.base_part
            for tab in self.tabs:
                body = body + extrude(tab, t, dir=(0, 0, 1))
            prism = Pos(0, 0, -1000) * extrude(final, 3000, dir=(0, 0, 1))
            body = body & prism
        else:
            body = extrude(final, t, dir=(0, 0, 1))
        return self.folded * body

    def to_world(self, x: float, y: float, z: float = 0.0) -> geom.Vec:
        v = self.folded * Pos(x, y, z)
        return geom.vec(v.position)

    def z_axis(self) -> geom.Vec:
        o = self.to_world(0, 0, 0)
        return geom.sub(self.to_world(0, 0, 1), o)

    def bend_lines(self) -> list[tuple[Bend, tuple[float, float], tuple[float, float]]]:
        """Every bend line on this flat (in local coordinates): where the flat meets a bend."""
        out = []
        if self.parent_bend is not None:
            b = self.parent_bend
            out.append((b, (-b.width / 2, b.setback), (b.width / 2, b.setback)))
        for b in self.bends:
            out.append((b, b.to_parent(-b.width / 2, b.setback), b.to_parent(b.width / 2, b.setback)))
        return out


@dataclass
class Bend:
    parent: Region
    child: Region | None
    name: str
    a: tuple[float, float]  # edge start (parent coords)
    b: tuple[float, float]  # edge end
    n: tuple[float, float]  # outward normal of the edge, in the parent's plane
    x0: float  # flange span along the child's x axis, relative to the edge centre
    x1: float
    length: float  # outside length of the flange
    angle: float  # degrees
    radius: float  # inside radius
    direction: str  # up | down
    k: float
    relief: str
    relief_width: float
    relief_depth: float
    ends: tuple[bool, bool] = (False, False)  # (low, high) end of the bend lies inside material

    @property
    def t(self) -> float:
        return self.parent.sheet.t

    @property
    def xdir(self) -> tuple[float, float]:
        return (self.n[1], -self.n[0])

    @property
    def width(self) -> float:
        return self.x1 - self.x0

    @property
    def mid(self) -> tuple[float, float]:
        cx, cy = (self.a[0] + self.b[0]) / 2, (self.a[1] + self.b[1]) / 2
        xm = (self.x0 + self.x1) / 2
        return (cx + self.xdir[0] * xm, cy + self.xdir[1] * xm)

    @property
    def theta(self) -> float:
        return math.radians(self.angle)

    @property
    def setback(self) -> float:
        """Outside setback: from the virtual sharp to the bend line on each flat."""
        return (self.radius + self.t) * math.tan(self.theta / 2)

    @property
    def allowance(self) -> float:
        return self.theta * (self.radius + self.k * self.t)

    @property
    def deduction(self) -> float:
        return 2 * self.setback - self.allowance

    # frames ---------------------------------------------------------------
    def frame(self) -> Location:
        """Child nice coordinates -> parent coordinates, before bending."""
        sb = self.setback
        o = (self.mid[0] - 2 * sb * self.n[0], self.mid[1] - 2 * sb * self.n[1])
        return _loc2d(o, self.xdir)

    def to_parent(self, x: float, y: float) -> tuple[float, float]:
        sb = self.setback
        m, xd, n = self.mid, self.xdir, self.n
        return (m[0] + xd[0] * x + n[0] * (y - 2 * sb), m[1] + xd[1] * x + n[1] * (y - 2 * sb))

    def axis_local(self) -> tuple[geom.Vec, geom.Vec]:
        """Bend axis in the parent's 3D coordinates: (point at the flange centre, direction)."""
        sb, t, r = self.setback, self.t, self.radius
        p2 = (self.mid[0] - sb * self.n[0], self.mid[1] - sb * self.n[1])
        z = t + r if self.direction == "up" else -r
        xd = (self.xdir[0], self.xdir[1], 0.0)
        a = xd if self.direction == "up" else geom.mul(xd, -1.0)
        return (p2[0], p2[1], z), a

    def rotation(self) -> Location:
        p, a = self.axis_local()
        trsf = gp_Trsf()
        trsf.SetRotation(gp_Ax1(gp_Pnt(*p), gp_Dir(*a)), self.theta)
        return Location(trsf)

    def child_folded(self) -> Location:
        return self.parent.folded * self.rotation() * self.frame()

    def child_flat(self) -> Location:
        return self.parent.flat * self.frame() * Pos(0, self.allowance, 0)

    def axis_world(self) -> tuple[geom.Vec, geom.Vec]:
        p, a = self.axis_local()
        pw = geom.vec((self.parent.folded * Pos(*p)).position)
        tip = geom.vec((self.parent.folded * Pos(*geom.add(p, a))).position)
        return pw, geom.unit(geom.sub(tip, pw))

    # 2D shapes in parent coordinates ----------------------------------------
    def trim(self) -> Sketch:
        sb = self.setback
        return self.frame() * _rect(self.x0 - (self.x0 + self.x1) / 2, self.x1 - (self.x0 + self.x1) / 2,
                                    sb, 2 * sb + OVERCUT)

    def relief_shapes(self) -> list[Sketch]:
        if self.relief == "none":
            return []
        out = []
        half = self.width / 2
        sb, w, depth = self.setback, self.relief_width, self.relief_depth
        y0 = 2 * sb - depth
        for interior, (xa, xb) in zip(self.ends, ((-half - w, -half), (half, half + w)), strict=True):
            if not interior:
                continue
            if self.relief == "obround":
                shape = _rect(xa, xb, y0 + w / 2, 2 * sb + OVERCUT) + Pos((xa + xb) / 2, y0 + w / 2) * Circle(w / 2)
            else:
                shape = _rect(xa, xb, y0, 2 * sb + OVERCUT)
            out.append(self.frame() * shape)
        return out

    def flat_strip(self) -> Sketch:
        half = self.width / 2
        return self.frame() * _rect(-half, half, self.setback, self.setback + self.allowance)

    def flat_line(self) -> tuple[tuple[float, float], tuple[float, float]]:
        """The bend centre line in the parent's flat coordinates."""
        half = self.width / 2
        y = self.setback + self.allowance / 2
        f = self.frame()
        p0 = geom.vec((f * Pos(-half, y, 0)).position)
        p1 = geom.vec((f * Pos(half, y, 0)).position)
        return (p0[0], p0[1]), (p1[0], p1[1])

    def solid(self) -> Part:
        t, r = self.t, self.radius
        (p, a) = self.axis_local()
        start = geom.sub(p, geom.mul(a, self.width / 2))
        radial = (0.0, 0.0, -1.0) if self.direction == "up" else (0.0, 0.0, 1.0)
        plane = Plane(origin=start, x_dir=radial, z_dir=a)
        shell = Solid.make_cylinder(r + t, self.width, plane, angle=self.angle)
        if r > EPS:
            shell = shell.cut(Solid.make_cylinder(r, self.width, plane, angle=self.angle))
        return self.parent.folded * shell

    def table_row(self) -> dict[str, Any]:
        (p0, p1) = self.flat_line()
        g = self.parent.flat
        q0 = geom.vec((g * Pos(p0[0], p0[1], 0)).position)
        q1 = geom.vec((g * Pos(p1[0], p1[1], 0)).position)
        return {
            "bend": self.name,
            "from": self.parent.name,
            "to": self.child.name if self.child else "",
            "angle": round(self.angle, 3),
            "direction": self.direction,
            "inside_radius": round(self.radius, 4),
            "k_factor": round(self.k, 4),
            "bend_allowance": round(self.allowance, 4),
            "bend_deduction": round(self.deduction, 4),
            "setback": round(self.setback, 4),
            "flange_length": round(self.length, 4),
            "width": round(self.width, 4),
            "line_start": [round(q0[0], 4), round(q0[1], 4)],
            "line_end": [round(q1[0], 4), round(q1[1], 4)],
        }


class SheetMetalBuilder(ProcessBuilder):
    """Builder for ``SheetMetal`` parts. Create it with ``PART.builder()``::

        sm = PART.builder()
        base = sm.base_flange(Rectangle(40, 30))
        wall = sm.edge_flange(base, "+x", length=40)
        sm.hole(5.5, at=[(-10, 0), (10, 0)], on=base)
        result = sm.part()
    """

    process_cls = SheetMetal
    name = "sheet metal"
    export_kinds = ("step", "dxf", "bend_table")

    def __init__(self, part):
        super().__init__(part)
        p: SheetMetal = self.process
        self.t = float(p.thickness)
        self.limits = data.sheet_limits(p.material, self.t, self.maker_id)
        self.k = float(p.k_factor) if p.k_factor is not None else float(self.limits["k_factor"])
        self.default_radius = float(p.bend_radius) if p.bend_radius is not None else float(self.limits["min_radius"])
        self.base: Region | None = None
        self.regions: list[Region] = []
        self.bends: list[Bend] = []

    # ------------------------------------------------------------ operations
    def base_flange(self, profile) -> Region:
        """The first flat, from a 2D profile in XY (Sketch/Face) extruded by t towards +Z.

        A 3D plate (a build123d Part sitting on Z = 0) is also accepted; its bottom face is
        the outline and DFM checks that it really is one uniform thickness.
        """
        if self.base is not None:
            raise BuilderError("base_flange() can be called once; add flanges with edge_flange()")
        base_part = None
        if isinstance(profile, Part) or (hasattr(profile, "part") and not hasattr(profile, "sketch")):
            base_part = profile if isinstance(profile, Part) else profile.part
            bottom = [f for f in base_part.faces() if abs(f.center().Z) < 1e-6 and f.normal_at().Z < -0.99]
            if not bottom:
                raise BuilderError("base_flange(): a 3D plate must have its bottom face on Z = 0")
            sketch = Sketch(Face(bottom[0].wrapped).wrapped)
        else:
            sketch = _to_sketch(profile, "base_flange()")
        if abs(sum(f.area for f in sketch.faces())) < EPS:
            raise BuilderError("base_flange(): the profile has no area")
        region = Region(self, "base", sketch, base_part=base_part)
        self.base = region
        self.regions.append(region)
        self._changed()
        return region

    def _region(self, on: Region | None) -> Region:
        if self.base is None:
            raise BuilderError("start with base_flange(profile)")
        region = on or self.base
        if not isinstance(region, Region) or region.sheet is not self:
            raise BuilderError("`on=` must be a region returned by base_flange() or edge_flange() of this builder")
        return region

    def _edge(self, region: Region, side) -> tuple[tuple[float, float], tuple[float, float], tuple[float, float]]:
        outline = region.nominal()
        face_list = outline.faces()
        if isinstance(side, str):
            key = side.strip().lower()
            if key not in SIDES:
                raise BuilderError(f"edge side must be one of {', '.join(SIDES)} or ((x0, y0), (x1, y1)); got {side!r}")
            want = SIDES[key]
            best = None
            for e in outline.edges():
                seg = self._segment(e, face_list)
                if seg is None:
                    continue
                a, b, n = seg
                if n[0] * want[0] + n[1] * want[1] < 0.9998:
                    continue
                mid = ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)
                reach = mid[0] * want[0] + mid[1] * want[1]
                length = math.dist(a, b)
                score = (round(reach, 6), length)
                if best is None or score > best[0]:
                    best = (score, (a, b, n))
            if best is None:
                raise BuilderError(f"{region.name} has no straight edge facing {side!r}")
            return best[1]
        try:
            a, b = _v2(side[0]), _v2(side[1])
        except (TypeError, IndexError) as exc:
            raise BuilderError("edge must be a side name or ((x0, y0), (x1, y1))") from exc
        seg = self._segment(Edge.make_line((*a, 0), (*b, 0)), face_list)
        if seg is None:
            raise BuilderError(f"edge {side!r} is not on the outline of {region.name}")
        return seg

    @staticmethod
    def _segment(edge, face_list):
        line = geom.edge_line(edge)
        if line is None:
            return None
        a, b = (line[0][0], line[0][1]), (line[1][0], line[1][1])
        length = math.dist(a, b)
        if length < 1e-6:
            return None
        d = ((b[0] - a[0]) / length, (b[1] - a[1]) / length)
        n = (d[1], -d[0])
        mid = ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)
        probe = 1e-3

        def inside(pt):
            return any(f.is_inside((pt[0], pt[1], 0)) for f in face_list)

        out_pos = inside((mid[0] + n[0] * probe, mid[1] + n[1] * probe))
        out_neg = inside((mid[0] - n[0] * probe, mid[1] - n[1] * probe))
        if out_pos == out_neg:
            return None  # not on the boundary
        if out_pos:
            n = (-n[0], -n[1])
        return a, b, n

    def edge_flange(self, on: Region, side="+x", *, length: float, angle: float = 90.0,
                    inside_radius: float | None = None, direction: str = "up", width: float | None = None,
                    inset: float | tuple[float, float] = 0.0, relief: str = "rect",
                    relief_width: float | None = None, relief_depth: float | None = None,
                    name: str | None = None) -> Region:
        """Bend a flange off a straight edge of ``on``.

        ``side`` is "+x", "-x", "+y", "-y" (the outermost straight edge facing that way; on a
        flange "+y"/"end" is its free edge) or an explicit edge ((x0, y0), (x1, y1)).
        ``length`` is the outside length from the parent's outer mold line to the free edge.
        ``width`` (default the whole edge) or ``inset`` (from each end) narrows the flange; a
        flange that ends inside the sheet gets a relief cut ("rect", "obround" or "none").
        """
        parent = self._region(on)
        if not (0 < angle < 180):
            raise BuilderError(f"edge_flange(): angle must be between 0 and 180 degrees, got {angle}")
        if direction not in ("up", "down"):
            raise BuilderError("edge_flange(): direction must be 'up' or 'down'")
        if relief not in ("rect", "obround", "none"):
            raise BuilderError("edge_flange(): relief must be 'rect', 'obround' or 'none'")
        a, b, n = self._edge(parent, side)
        edge_len = math.dist(a, b)
        xd = (n[1], -n[0])
        # child x of the edge ends, relative to the edge centre
        c = ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)
        xa = (a[0] - c[0]) * xd[0] + (a[1] - c[1]) * xd[1]
        lo, hi = sorted((xa, -xa))
        if isinstance(inset, (int, float)):
            ins = (float(inset), float(inset))
        else:
            ins = (float(inset[0]), float(inset[1]))
        x0, x1 = lo + ins[0], hi - ins[1]
        if width is not None:
            centre = (x0 + x1) / 2
            x0, x1 = centre - width / 2, centre + width / 2
        if x1 - x0 <= EPS or x0 < lo - 1e-6 or x1 > hi + 1e-6:
            raise BuilderError(f"edge_flange(): the flange must fit on its {edge_len:g} mm edge")
        radius = self.default_radius if inside_radius is None else float(inside_radius)
        if radius < 0:
            raise BuilderError("edge_flange(): inside_radius must be >= 0")
        rw = float(relief_width) if relief_width is not None else max(self.limits["relief_width_factor"] * self.t, 0.5)
        bend = Bend(parent=parent, child=None, name=name and f"bend_{name}" or f"bend{len(self.bends) + 1}",
                    a=a, b=b, n=n, x0=x0, x1=x1, length=float(length), angle=float(angle), radius=radius,
                    direction=direction, k=self.k, relief=relief, relief_width=rw, relief_depth=0.0)
        bend.relief_depth = float(relief_depth) if relief_depth is not None else bend.setback + rw
        if length - bend.setback <= EPS:
            raise BuilderError(f"edge_flange(): length {length:g} mm is shorter than the bend's setback "
                               f"{bend.setback:.2f} mm; the flange has no flat")
        # does each end of the bend run into material (and so need a relief)?
        nominal = parent.nominal().faces()
        ends = []
        for x_end, out in ((x0, -1.0), (x1, 1.0)):
            px, py = bend.to_parent(x_end + out * 0.05, 1.5 * bend.setback)
            ends.append(any(f.is_inside((px, py, 0)) for f in nominal))
        bend.ends = (ends[0], ends[1])
        for other in parent.bends:
            if math.dist(other.mid, bend.mid) < 1e-6 and other.n == bend.n:
                raise BuilderError(f"edge_flange(): that edge of {parent.name} already has a flange")
        w = x1 - x0
        sb = bend.setback
        outline = _rect(-w / 2, w / 2, sb, length)
        child = Region(self, name or f"flange{len(self.bends) + 1}", outline, parent_bend=bend)
        bend.child = child
        child.folded = bend.child_folded()
        child.flat = bend.child_flat()
        parent.bends.append(bend)
        self.bends.append(bend)
        self.regions.append(child)
        self._changed()
        return child

    def tab(self, profile, on: Region | None = None) -> Region:
        """Add material in the plane of a flat (a 2D profile in that region's coordinates)."""
        region = self._region(on)
        region.tabs.append(_to_sketch(profile, "tab()"))
        self._changed()
        return region

    def cutout(self, profile, on: Region | None = None) -> Region:
        """Cut a 2D profile (in the region's coordinates) through the sheet."""
        region = self._region(on)
        region.cutouts.append(_to_sketch(profile, "cutout()"))
        self._changed()
        return region

    def hole(self, diameter: float, at=((0.0, 0.0),), on: Region | None = None, *, tol: str | None = None,
             ream: str | None = None, by: str | None = None) -> Region:
        """Round holes through a flat at the given local (x, y) points. ``tol="H7"`` asks the maker to hold that
        class (its standard tolerance or a tighter option); ``ream="H7"`` laser-cuts a pilot and reams it to
        ``diameter`` after, by ``by`` (default: the maker if it reams, else Homegrown)."""
        region = self._region(on)
        if diameter <= 0:
            raise BuilderError("hole(): diameter must be positive")
        points = self._points(at)
        for p in points:
            region.holes.append(Hole(p, float(diameter)))
        label = f"Ø{float(diameter):g} hole" + ("s" if len(points) > 1 else "")
        if ream is not None:
            from ..fits import pilot

            self.add_second_op("ream", float(diameter), ream, by=by, count=len(points),
                               before=pilot(float(diameter)), feature=label, after="laser")
        elif tol is not None:
            self.add_toleranced("laser", float(diameter), tol, count=len(points), feature=label)
        self._changed()
        return region

    def pem(self, part_number: str, at=((0.0, 0.0),), on: Region | None = None) -> Region:
        """Self-clinching hardware (PEM CLS nuts, FH studs, SO standoffs) at local points.

        Cuts the mounting hole from pem.toml and records the hardware for the BOM and DFM.
        """
        region = self._region(on)
        row = data.pem(part_number)
        diameter = row[1]["hole"] if row else 0.0
        for p in self._points(at):
            region.holes.append(Hole(p, float(diameter), pem=part_number.strip().upper()))
        self._changed()
        return region

    @staticmethod
    def _points(at) -> list[tuple[float, float]]:
        pts = list(at)
        if pts and isinstance(pts[0], (int, float)):
            pts = [pts]
        return [_v2(p) for p in pts]

    # ------------------------------------------------------------------ build
    def _build(self):
        if self.base is None:
            raise BuilderError("the sheet metal part has no base_flange()")
        solids = [r.solid() for r in self.regions] + [b.solid() for b in self.bends]
        shape = solids[0]
        if len(solids) > 1:
            shape = shape.fuse(*solids[1:])
        return shape

    def flat_face(self) -> Sketch:
        """The flat pattern as one 2D face in XY (the base flange keeps its own coordinates)."""
        pieces = [r.flat * r.final() for r in self.regions] + [b.parent.flat * b.flat_strip() for b in self.bends]
        flat = pieces[0]
        for p in pieces[1:]:
            flat = flat + p
        return flat

    def flat_bend_lines(self) -> list[Edge]:
        out = []
        for b in self.bends:
            p0, p1 = b.flat_line()
            g = b.parent.flat
            q0 = geom.vec((g * Pos(p0[0], p0[1], 0)).position)
            q1 = geom.vec((g * Pos(p1[0], p1[1], 0)).position)
            out.append(Edge.make_line((q0[0], q0[1], 0), (q1[0], q1[1], 0)))
        return out

    def flat_size(self) -> tuple[float, float]:
        bb = self.flat_face().bounding_box()
        return (round(bb.size.X, 4), round(bb.size.Y, 4))

    def bend_table(self) -> list[dict[str, Any]]:
        return [b.table_row() for b in self.bends]

    def hardware(self) -> list[dict[str, Any]]:
        """PEM hardware by part number: quantity, regions, kind (nut, stud, standoff) and where each
        one sits (``at``: its hole's centre on the flat and the flat's normal, in part coordinates)."""
        out: dict[str, dict[str, Any]] = {}
        for r in self.regions:
            for h in r.holes:
                if h.pem:
                    row = data.pem(h.pem)
                    entry = out.setdefault(h.pem, {"part_number": h.pem, "quantity": 0, "regions": [],
                                                   "kind": row[1].get("kind") if row else None, "at": []})
                    entry["quantity"] += 1
                    if r.name not in entry["regions"]:
                        entry["regions"].append(r.name)
                    p0 = r.to_world(h.center[0], h.center[1], 0.0)
                    p1 = r.to_world(h.center[0], h.center[1], 1.0)
                    entry["at"].append({"point": [round(c, 4) for c in p0],
                                        "axis": [round(b - a, 6) for a, b in zip(p0, p1, strict=True)]})
        return list(out.values())

    def summary(self) -> dict[str, Any]:
        w, h = self.flat_size()
        return {
            "thickness": self.t,
            "k_factor": self.k,
            "default_inside_radius": self.default_radius,
            "gauge": (self.limits["gauge"] or {}).get("label"),
            "stock": (self.limits["gauge"] or {}).get("stock"),
            "maker": self.maker_id,
            "regions": [r.name for r in self.regions],
            "flat_size": [w, h],
            "bends": self.bend_table(),
            "hardware": self.hardware(),
        }

    def extras(self, cache_dir: Path, name: str) -> dict[str, Any]:
        from ..geometry import write_brep

        flat = self.flat_face()
        solid = extrude(flat, self.t, dir=(0, 0, 1))
        lines = self.flat_bend_lines()
        out: dict[str, Any] = {"flat": {"brep": str(write_brep(solid.wrapped, cache_dir / f"part-{name}-flat.brep")),
                                        "size": list(self.flat_size()), "bends": len(self.bends)}}
        if lines:
            from build123d import Compound

            comp = Compound(children=[Pos(0, 0, self.t + 0.01) * e for e in lines])
            out["flat"]["bend_lines"] = str(write_brep(comp.wrapped, cache_dir / f"part-{name}-bends.brep"))
        return out

    # ---------------------------------------------------------------- exports
    def _export(self, kind: str, out_dir: Path, name: str) -> list[Path]:
        if kind == "step":
            return self._export_step(out_dir, name)
        if kind == "dxf":
            return [self.write_dxf(out_dir / f"{name}-flat.dxf")]
        if kind == "bend_table":
            return self.write_bend_table(out_dir, name)
        raise BuilderError(f"unknown export {kind!r}")

    def write_dxf(self, path: Path) -> Path:
        from build123d import ExportDXF, LineType

        dxf = ExportDXF()
        dxf.add_layer("CUT")
        dxf.add_layer("BEND", line_type=LineType.DASHED)
        flat = self.flat_face()
        for f in flat.faces():
            dxf.add_shape(f.edges(), layer="CUT")
        lines = self.flat_bend_lines()
        if lines:
            dxf.add_shape(lines, layer="BEND")
        dxf.write(str(path))
        return path

    def write_bend_table(self, out_dir: Path, name: str) -> list[Path]:
        rows = self.bend_table()
        cols = ["bend", "from", "to", "angle", "direction", "inside_radius", "k_factor", "bend_allowance",
                "bend_deduction", "setback", "flange_length", "width"]
        buf = io.StringIO()
        writer = csv.writer(buf, lineterminator="\n")
        writer.writerow(cols)
        for r in rows:
            writer.writerow([r[c] for c in cols])
        csv_path = out_dir / f"{name}-bends.csv"
        csv_path.write_text(buf.getvalue(), encoding="utf-8")
        w, h = self.flat_size()
        p: SheetMetal = self.process
        md = [f"# Bend table: {name}", "",
              f"- material: {p.material}, thickness {fmt(self.t)} mm, K-factor {fmt(self.k)}",
              f"- flat blank: {fmt(w)} x {fmt(h)} mm, {len(rows)} bend(s)", ""]
        if self.hardware():
            md.append("- hardware: " + ", ".join(f"{hw['quantity']} x {hw['part_number']}" for hw in self.hardware()))
            md.append("")
        md += ["| bend | from | to | angle | dir | inside r | BA | BD | flange | line (flat) |",
               "|---|---|---|---|---|---|---|---|---|---|"]
        for r in rows:
            md.append(f"| {r['bend']} | {r['from']} | {r['to']} | {fmt(r['angle'])}° | {r['direction']} | "
                      f"{fmt(r['inside_radius'])} | {r['bend_allowance']:.3f} | {r['bend_deduction']:.3f} | "
                      f"{fmt(r['flange_length'])} | ({fmt(r['line_start'][0])}, {fmt(r['line_start'][1])}) → "
                      f"({fmt(r['line_end'][0])}, {fmt(r['line_end'][1])}) |")
        md_path = out_dir / f"{name}-bends.md"
        md_path.write_text("\n".join(md) + "\n", encoding="utf-8")
        return [csv_path, md_path]

    # -------------------------------------------------------------------- DFM
    def _bend_faces(self, bend: Bend) -> list:
        p, a = bend.axis_world()
        shape = self.part()
        return (geom.cylinder_faces(shape, bend.radius + self.t, p, a)
                + (geom.cylinder_faces(shape, bend.radius, p, a) if bend.radius > EPS else []))

    def _hole_faces(self, region: Region, hole: Hole) -> list:
        p = region.to_world(*hole.center, 0)
        return geom.cylinder_faces(self.part(), hole.diameter / 2, p, region.z_axis())

    def _skin_faces(self, region: Region) -> list:
        shape = self.part()
        z = geom.unit(region.z_axis())
        final = region.final().faces()
        out = []
        for f in geom.faces(shape):
            n = geom.plane_normal(f)
            if n is None or geom.norm(geom.cross(n, z)) > 1e-4:
                continue
            p = geom.inside_point(f)
            local = region.folded.inverse() * Pos(*p.point)
            lp = geom.vec(local.position)
            if lp[2] < -1e-4 or lp[2] > self.t + 1e-4:
                continue
            if any(face.is_inside((lp[0], lp[1], 0), tolerance=1e-4) for face in final):
                out.append(f)
        return out

    def _bend_widths(self) -> list[float]:
        """The length of each bend line (what the press brake must take)."""
        return [b.width for b in self.bends]

    def _shop_checks(self, maker) -> list[Finding]:
        out = super()._shop_checks(maker)
        widths = self._bend_widths()
        if out or not widths:
            return out
        brakes = maker.machines("brake")
        if not brakes:
            return [Finding("maker.capability", "error",
                            f"your Homegrown shop has no brake for this part's {len(widths)} bend(s); add one "
                            "in Settings -> Manufacturers -> Homegrown, make the part flat, or choose another maker",
                            measured="no brake", unit="")]
        longest = max(widths)
        if not any(float(b.get("width", 1e9)) >= longest - 1e-6 and float(b.get("max_thickness", 1e9)) >= self.t - 1e-6
                   for b in brakes):
            best = max(brakes, key=lambda b: float(b.get("width", 0)))
            out.append(Finding("maker.size", "error",
                               f"no brake in your shop bends {fmt(self.t)} mm over {fmt(round(longest, 1))} mm "
                               f"({best.get('name')}: {fmt(float(best.get('width', 0)))} mm, "
                               f"<= {fmt(float(best.get('max_thickness', 0)))} mm)",
                               measured=round(longest, 3), limit=float(best.get("width", 0))))
        return out

    def _gauge_findings(self) -> list[Finding]:
        """``sheet.gauge``: the thickness is a stock gauge of the material at the part's maker."""
        t = self.t
        lim = self.limits
        out: list[Finding] = []
        sev = self.stock_severity()
        at = f" at {self.maker.name}" if self.maker else ""
        if lim["gauges"] and lim["gauge"] is None:
            near = min(lim["gauge_rows"], key=lambda g: abs(g["t"] - t))
            label = f" ({near['label']})" if near.get("label") else ""
            out.append(Finding("sheet.gauge", sev,
                               f"{fmt(t)} mm is not a stock gauge of {lim['material']}{at}; nearest is "
                               f"{fmt(near['t'])} mm{label}", measured=t, limit=near["t"]))
        elif not lim["gauges"] and (lim["material"] or self.strict):
            where = (f"{self.maker.name} stocks no {lim['material'] or self.process.material} sheet"
                     if self.strict else
                     f"{lim['material']} has no sheet stock in Gusset's data{at} (the makers' stock and the "
                     "project's materials.toml); define the gauge in materials.toml if you can source it")
            if self.strict:
                others = sorted({m for m in data.material(self.process.material)[1].get("makers", [])
                                 if m != self.maker_id})
                where += f" (stocked by: {', '.join(others)})" if others else ""
            where = self.stock_missing() or where
            out.append(Finding("sheet.gauge", sev, where, measured=t, unit="mm", action=self.stock_action()))
        return out

    def _dfm(self) -> list[Finding]:
        t = self.t
        lim = self.limits
        shape = self.part()
        out: list[Finding] = []

        # uniform thickness: every face parallel to a flat, inside its footprint, is t from its opposite face
        bad: list = []
        worst = None
        for region in self.regions:
            z = geom.unit(region.z_axis())
            final = region.final().faces()
            for f in geom.faces(shape):
                n = geom.plane_normal(f)
                if n is None or geom.norm(geom.cross(n, z)) > 1e-4:
                    continue
                for fp in geom.sample(f, 3) or [geom.inside_point(f)]:
                    if fp is None:
                        continue
                    lp = geom.vec((region.folded.inverse() * Pos(*fp.point)).position)
                    if lp[2] < -1e-4:
                        continue
                    if not any(face.is_inside((lp[0], lp[1], 0), tolerance=1e-3) for face in final):
                        continue
                    if lp[2] > t + 1e-3 and region.base_part is None:
                        continue
                    thk = geom.thickness_at(shape, fp)
                    if lp[2] > t + 1e-3 or abs(thk - t) > 1e-3:
                        if not any(f.IsSame(b) for b in bad):
                            bad.append(f)
                        value = thk if math.isfinite(thk) else lp[2]
                        if worst is None or abs(value - t) > abs(worst - t):
                            worst = value
        if bad:
            out.append(Finding("sheet.uniform_thickness", "error",
                               f"{len(bad)} face(s) are not {fmt(t)} mm from the opposite side; a sheet metal part "
                               "is one uniform thickness", measured=worst, limit=t, faces=bad))

        out += self._gauge_findings()

        if self.bends and not lim["bendable"]:
            g = lim["gauge"]
            out.append(Finding("sheet.bendable", "error",
                               f"{g.get('label') or fmt(g['t']) + ' mm'} {g.get('stock', lim['material'])} is not bent "
                               f"on the press brake; make the part flat or choose a gauge that bends",
                               measured=t, limit="bendable", unit="mm",
                               faces=geom.unique([f for b in self.bends for f in self._bend_faces(b)])))

        min_r = float(lim["min_radius"])
        max_angle, max_len = lim.get("max_angle"), lim.get("max_bend_length")
        for bend in self.bends:
            faces = self._bend_faces(bend)
            if max_angle and bend.angle > float(max_angle) + 1.0:  # 1 deg for CAD noise, as RMFG allows
                out.append(Finding("sheet.bend_angle", "error",
                                   f"{bend.name}: {fmt(bend.angle)} deg is past {self.maker_label()}'s "
                                   f"{fmt(float(max_angle))} deg maximum for {fmt(t)} mm sheet",
                                   measured=bend.angle, limit=float(max_angle), unit="deg", faces=faces))
            if max_len and bend.width > float(max_len) + 1e-6:
                out.append(Finding("sheet.bend_length", "error",
                                   f"{bend.name}: the bend line is {fmt(round(bend.width, 2))} mm long; "
                                   f"{self.maker_label()} bends at most {fmt(float(max_len))} mm in {fmt(t)} mm sheet",
                                   measured=round(bend.width, 3), limit=float(max_len), faces=faces))
            if bend.radius < min_r - 1e-6:
                out.append(Finding("sheet.bend_radius", "error",
                                   f"{bend.name}: inside radius {fmt(bend.radius)} mm is below the {fmt(min_r)} mm "
                                   f"minimum for {fmt(t)} mm {lim['material'] or self.process.material}",
                                   measured=bend.radius, limit=min_r, faces=faces))
            # relief
            for interior, end in zip(bend.ends, ("start", "end"), strict=True):
                if not interior:
                    continue
                if bend.relief == "none":
                    out.append(Finding("sheet.bend_relief", "error",
                                       f"{bend.name}: the bend ends inside the sheet at its {end} with no relief cut; "
                                       "the corner will tear (use relief='rect' or a full-width flange)",
                                       measured="none", limit=f">= {fmt(lim['relief_width_factor'] * t)} wide",
                                       unit="", faces=faces))
                    continue
                need_w = lim["relief_width_factor"] * t
                if bend.relief_width < need_w - 1e-6:
                    out.append(Finding("sheet.bend_relief", "warning",
                                       f"{bend.name}: relief at its {end} is {fmt(bend.relief_width)} mm wide; use at "
                                       f"least {fmt(need_w)} mm (1 t)", measured=bend.relief_width, limit=need_w,
                                       faces=faces))
                if bend.relief_depth < bend.setback - 1e-6:
                    out.append(Finding("sheet.bend_relief", "error",
                                       f"{bend.name}: relief at its {end} is {fmt(bend.relief_depth)} mm deep and stops "
                                       f"before the bend line ({fmt(bend.setback)} mm from the edge)",
                                       measured=bend.relief_depth, limit=bend.setback, faces=faces))
            # flange length
            need = float(lim["min_flange"] if bend.angle <= 90 + 1e-6 else lim["min_flange_obtuse"])
            if bend.length < need - 1e-6 and bend.child is not None:
                out.append(Finding("sheet.flange_length", "error",
                                   f"{bend.child.name}: flange is {fmt(bend.length)} mm long; the press brake needs at "
                                   f"least {fmt(need)} mm for {fmt(t)} mm sheet",
                                   measured=bend.length, limit=need, faces=self._skin_faces(bend.child) + faces))

        # holes
        min_hole, min_hole_rec = float(lim["min_hole"]), float(lim["min_hole_rec"])
        h2b = float(lim["hole_to_bend"])
        h2b_why = (f"{self.maker_label()}'s minimum" if lim.get("hole_to_bend_from_data")
                   else f"{fmt(lim['hole_to_bend_factor'])} t")
        h2e = float(lim["hole_to_edge"])
        for region in self.regions:
            lines = region.bend_lines()
            final = region.final()
            outer_edges = []
            for f in final.faces():
                outer_edges += list(f.outer_wire().edges())
            for hole in region.holes:
                if hole.diameter <= EPS:
                    out += self._pem_findings(region, hole, outer_edges, [])
                    continue
                hole_faces = self._hole_faces(region, hole)
                circle = Pos(*hole.center) * Circle(max(hole.diameter, 1e-3) / 2)
                if hole.pem:
                    out += self._pem_findings(region, hole, outer_edges, hole_faces)
                if hole.diameter < min_hole - 1e-6:
                    out.append(Finding("sheet.hole_diameter", "error",
                                       f"{region.name}: Ø{fmt(hole.diameter)} hole is below the {fmt(min_hole)} mm "
                                       f"minimum for {fmt(t)} mm sheet; it cannot be cut cleanly",
                                       measured=hole.diameter, limit=min_hole, faces=hole_faces))
                elif hole.diameter < min_hole_rec - 1e-6:
                    out.append(Finding("sheet.hole_diameter", "warning",
                                       f"{region.name}: Ø{fmt(hole.diameter)} hole is below the recommended "
                                       f"{fmt(min_hole_rec)} mm for {fmt(t)} mm sheet",
                                       measured=hole.diameter, limit=min_hole_rec, faces=hole_faces))
                for bend, p0, p1 in lines:
                    line = Edge.make_line((*p0, 0), (*p1, 0))
                    dist = circle.distance_to(line)
                    if dist < h2b - 1e-6:
                        out.append(Finding("sheet.hole_to_bend", "error",
                                           f"{region.name}: Ø{fmt(hole.diameter)} hole is {fmt(dist)} mm from "
                                           f"{bend.name}'s bend line; keep {fmt(h2b)} mm ({h2b_why}) or it distorts",
                                           measured=dist, limit=h2b, faces=hole_faces + self._bend_faces(bend)))
                free = [e for e in outer_edges if not self._on_bend_line(e, lines)]
                if free:
                    dist = min(circle.distance_to(e) for e in free)
                    if dist < h2e - 1e-6:
                        out.append(Finding("sheet.hole_to_edge", "warning",
                                           f"{region.name}: Ø{fmt(hole.diameter)} hole is {fmt(dist)} mm from the edge; "
                                           f"keep at least {fmt(h2e)} mm", measured=dist, limit=h2e, faces=hole_faces))
            for cut in region.cutouts:
                for bend, p0, p1 in lines:
                    line = Edge.make_line((*p0, 0), (*p1, 0))
                    dist = cut.distance_to(line)
                    if dist < h2b - 1e-6:
                        out.append(Finding("sheet.hole_to_bend", "error",
                                           f"{region.name}: a cut-out is {fmt(dist)} mm from {bend.name}'s bend line; "
                                           f"keep {fmt(h2b)} mm ({h2b_why})", measured=dist, limit=h2b,
                                           faces=self._bend_faces(bend)))

        blank = lim.get("max_blank")
        if blank:
            fw, fh = self.flat_size()
            if not self._fits([fw, fh], list(blank)):
                out.append(Finding("sheet.blank_size", "error",
                                   f"the flat blank is {fmt(round(fw, 1))} x {fmt(round(fh, 1))} mm; "
                                   f"{self.maker_label()}'s largest {fmt(t)} mm sheet part is "
                                   f"{fmt(blank[0])} x {fmt(blank[1])} mm",
                                   measured=f"{fmt(round(fw, 1))} x {fmt(round(fh, 1))}",
                                   limit=f"{fmt(blank[0])} x {fmt(blank[1])}"))

        if self.bends:
            overlap = self.flat_overlap()
            w, h = self.flat_size()
            if overlap > 1e-3:
                out.append(Finding("sheet.flat_pattern", "error",
                                   f"the flat pattern overlaps itself by {fmt(round(overlap, 2))} mm²; it cannot be cut "
                                   "from one blank (shorten or move the flanges, or make it two parts)",
                                   measured=round(overlap, 3), limit=0.0, unit="mm²",
                                   faces=[f for b in self.bends for f in self._bend_faces(b)]))
            else:
                bd = ", ".join(f"{b.name} BD {b.deduction:.3f}" for b in self.bends)
                out.append(Finding("sheet.flat_pattern", "info",
                                   f"flat blank {fmt(w)} x {fmt(h)} mm, {len(self.bends)} bend(s), K {fmt(self.k)}; {bd}",
                                   measured=f"{fmt(w)} x {fmt(h)}", unit="mm"))
        return out

    def flat_overlap(self) -> float:
        """Area (mm²) where pieces of the flat pattern land on top of each other."""
        pieces = [r.flat * r.final() for r in self.regions] + [b.parent.flat * b.flat_strip() for b in self.bends]
        total = sum(p.area for p in pieces)
        return max(0.0, total - self.flat_face().area)

    @staticmethod
    def _on_bend_line(edge, lines) -> bool:
        seg = geom.edge_line(edge)
        if seg is None:
            return False
        a, b = seg
        for _bend, p0, p1 in lines:
            d = (p1[0] - p0[0], p1[1] - p0[1], 0.0)
            if geom.colinear((p0[0], p0[1], 0.0), d, a, geom.sub(b, a), 1e-4):
                return True
        return False

    def _pem_findings(self, region: Region, hole: Hole, outer_edges, hole_faces) -> list[Finding]:
        row = data.pem(hole.pem or "")
        if row is None:
            return [Finding("sheet.pem", "error", f"{region.name}: unknown PEM part number {hole.pem}; it is not in "
                            "pem.toml, so its hole size is unknown", measured=hole.pem, unit="")]
        key, info = row
        out = []
        if self.t < info["min_sheet"] - 1e-6:
            out.append(Finding("sheet.pem", "error",
                               f"{region.name}: {hole.pem} needs at least {fmt(info['min_sheet'])} mm sheet; this part "
                               f"is {fmt(self.t)} mm", measured=self.t, limit=info["min_sheet"], faces=hole_faces))
        center = Pos(*hole.center) * Circle(1e-3)
        dist = min((center.distance_to(e) for e in outer_edges), default=math.inf)
        for _bend, p0, p1 in region.bend_lines():
            dist = min(dist, center.distance_to(Edge.make_line((*p0, 0), (*p1, 0))))
        if dist < info["min_edge"] - 1e-6:
            out.append(Finding("sheet.pem", "error",
                               f"{region.name}: {hole.pem} centre is {fmt(dist)} mm from an edge or bend; it needs "
                               f"{fmt(info['min_edge'])} mm to clinch", measured=dist, limit=info["min_edge"],
                               faces=hole_faces))
        return out

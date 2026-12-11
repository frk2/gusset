"""Tube builder: bent and laser-cut tube (round, square, rectangular or any custom section).

The tube is a cross-section carried along a centreline of straights and bends, the way a
rotary-draw bender makes it: ``straight(length)`` feeds, ``bend(angle, rotate=...)`` bends
toward the current bend plane after rotating it (LRA / YBC: feed, rotation, angle). Laser cuts
go on top: holes and slots at a distance along the centreline and an angle around the tube,
copes (fishmouths) and miters at the ends, and any free cut.

The material frame starts at the origin with the tube along +Z and the bend plane toward +X
(``place()`` moves it). Lengths are mm along the centreline; the cut length is the developed
centreline length (straights plus bend arcs).
"""

from __future__ import annotations

import csv
import math
from dataclasses import dataclass, field
from functools import reduce
from pathlib import Path
from typing import Any

from build123d import (
    Align,
    Axis,
    Box,
    Circle,
    Cylinder,
    Location,
    Plane,
    Pos,
    Rectangle,
    RectangleRounded,
    Rot,
    Sketch,
    SlotOverall,
    Vector,
    extrude,
    revolve,
)

from ..provenance import Tube
from . import data, geom
from .base import BuilderError, Finding, ProcessBuilder, as_part, fmt

ENDS = ("start", "end")


@dataclass
class Segment:
    """A straight or a bend of the centreline, in the material frame where it starts."""

    kind: str  # "straight" | "bend"
    start: Location
    s0: float  # centreline distance from the tube's start
    length: float  # centreline length (a bend's arc length)
    name: str = ""
    angle: float = 0.0  # bend angle, degrees
    radius: float = 0.0  # centreline radius
    rotate: float = 0.0  # rotation of the bend plane from the previous bend's, degrees (LRA)
    phi: float = 0.0  # bend-plane direction in the material frame, degrees
    solid: Any = None

    @property
    def s1(self) -> float:
        return self.s0 + self.length

    def local(self, s: float) -> Location:
        """Material frame ``s`` mm into this segment, relative to its start frame."""
        if self.kind == "straight":
            return Pos(0, 0, s)
        theta = math.degrees(s / self.radius)
        return _bend_transform(self.phi, theta, self.radius)

    def frame(self, s: float) -> Location:
        return self.start * self.local(s)

    @property
    def end(self) -> Location:
        return self.frame(self.length)


def _bend_transform(phi: float, theta: float, radius: float) -> Location:
    """The frame change of bending ``theta`` degrees at centreline radius ``radius`` toward the
    in-plane direction ``phi`` (degrees from the frame's +x)."""
    c = (radius * math.cos(math.radians(phi)), radius * math.sin(math.radians(phi)), 0.0)
    return Pos(*c) * Rot(0, 0, phi) * Rot(0, theta, 0) * Rot(0, 0, -phi) * Pos(*(-v for v in c))


@dataclass
class Feature:
    """A laser cut: a hole, slot, cope, miter or free cut."""

    kind: str
    name: str
    at: float | str | None = None  # centreline distance, or "start"/"end"
    size: float = 0.0  # hole diameter, slot width, mating tube diameter, miter angle
    length: float = 0.0  # slot length
    angle: float = 0.0  # around the tube from the frame's +x, degrees (or cope angle)
    rotate: float = 0.0
    offset: float = 0.0
    through: bool = True
    along: bool = True
    shape: Any = None  # free cut, in world coordinates
    tool: Any = None  # the solid that was removed
    extra: dict[str, Any] = field(default_factory=dict)

    def span(self) -> tuple[float, float] | None:
        """The centreline interval the cut covers (holes and slots only)."""
        if self.kind == "hole":
            h = self.size / 2
        elif self.kind == "slot":
            h = (self.length if self.along else self.size) / 2
        else:
            return None
        return (float(self.at) - h, float(self.at) + h)


class TubeBuilder(ProcessBuilder):
    """Builder for ``Tube`` parts. Create it with ``PART.builder()``::

        tb = PART.builder()
        tb.straight(80)
        tb.bend(90)                          # toward +X, at the stock tooling's radius
        tb.straight(150)
        tb.bend(90)                          # same plane: a U
        tb.straight(80)
        tb.hole(6.5, at=[30, tb.length - 30], angle=90)
        result = tb.part()

    or from corner points: ``tb.centerline([(0, 0, 0), (0, 0, 120), (100, 0, 120)])``.
    """

    process_cls = Tube
    name = "tube"
    export_kinds = ("step", "bends")

    def __init__(self, part):
        super().__init__(part)
        p: Tube = self.process
        self.limits = data.tube_limits()
        if p.profile != "custom":
            self.stock = data.tube_stock(p.material, p.profile, p.size, p.wall, self.maker_id)
        else:
            self.stock = {"row": None, "rows": [], "all": [], "material": data.material(p.material)[0]}
        row = self.stock["row"] or {}
        self.tooling: list[dict[str, float]] = list(row.get("bends") or [])
        maker = self.maker
        self.no_bending = bool(maker is not None and maker.limits("tube").get("bending") is False)
        if self.no_bending:
            self.tooling = []
        elif maker is not None and maker.kind == "homegrown" and p.profile == "round":
            from ..makers.base import MakerError

            try:
                benders = maker.machines("tube_bender")
            except MakerError:
                benders = []
            for bender in benders:
                if float(bender.get("max_od", 0)) + 1e-6 >= float(p.size or 0):
                    self.tooling += [{"radius": float(r), "min_straight": float(bender.get("min_straight", 0) or 0)}
                                     for r in bender.get("radii", [])]
        self.origin = Location()
        self.segments: list[Segment] = []
        self.features: list[Feature] = []
        self._section: Sketch | None = None
        self._phi = 0.0
        self._bends = 0
        self._holes = 0
        self._end_bores: list[tuple[str, float, float]] = []  # (end, diameter, depth): reamed or bored seats

    # ------------------------------------------------------------ profile
    @property
    def corner_radius(self) -> float:
        p: Tube = self.process
        if p.corner_radius is not None:
            return float(p.corner_radius)
        row = self.stock["row"] or {}
        if row.get("corner_radius"):
            return float(row["corner_radius"])
        return self.limits["corner_radius_factor"] * float(p.wall or 0)

    @property
    def D(self) -> float:
        """Largest outside dimension of the section."""
        p: Tube = self.process
        if p.outer:
            return max(p.outer)
        if self._section is not None:
            bb = self._section.bounding_box()
            return max(bb.size.X, bb.size.Y)
        raise BuilderError("a custom tube needs section() before anything that depends on its size")

    @property
    def default_radius(self) -> float:
        p: Tube = self.process
        if p.bend_radius is not None:
            return float(p.bend_radius)
        if self.tooling:
            return float(self.tooling[0]["radius"])
        return round(self.limits["default_bend_radius_factor"] * self.D, 3)

    @property
    def label(self) -> str:
        p: Tube = self.process
        if p.profile == "custom":
            return "custom section" + (f" ({fmt(self.D)} mm)" if p.size or self._section is not None else "")
        return data.tube_label(p.profile, p.size, p.wall)

    def section(self, profile) -> TubeBuilder:
        """The cross-section of a ``profile="custom"`` tube: a build123d Sketch or Face in the XY
        plane, centred on the centreline (inner loops are the bore)."""
        if self.process.profile != "custom":
            raise BuilderError(f"section() is for profile='custom'; this tube is {self.process.profile}")
        if isinstance(profile, Sketch):
            sk = profile
        elif hasattr(profile, "faces") and profile.faces():
            sk = Sketch() + profile.faces()
        else:
            raise BuilderError("section() needs a build123d Sketch or Face")
        bb = sk.bounding_box()
        if abs(bb.min.Z) > 1e-6 or abs(bb.max.Z) > 1e-6:
            raise BuilderError("section(): draw the section in the XY plane (Z = 0)")
        self._section = sk
        self._changed()
        return self

    def _profile(self):
        p: Tube = self.process
        if p.profile == "custom":
            if self._section is None:
                raise BuilderError("a custom tube needs section(<sketch>) before part()")
            return self._section
        x, y = p.outer
        w = float(p.wall)
        if p.profile == "round":
            return Circle(x / 2) - Circle(x / 2 - w)
        r = min(self.corner_radius, min(x, y) / 2 - 1e-3)
        outer = RectangleRounded(x, y, r) if r > 1e-6 else Rectangle(x, y)
        ri = r - w
        inner = RectangleRounded(x - 2 * w, y - 2 * w, ri) if ri > 1e-6 else Rectangle(x - 2 * w, y - 2 * w)
        return outer - inner

    # ------------------------------------------------------------ centreline
    @property
    def frame(self) -> Location:
        """The material frame at the current end of the tube."""
        return self.segments[-1].end if self.segments else self.origin

    @property
    def length(self) -> float:
        """Developed centreline length so far (the cut length)."""
        return self.segments[-1].s1 if self.segments else 0.0

    def place(self, location) -> TubeBuilder:
        """Where the tube starts: a build123d Location or Plane (its z is the tube's direction
        and its x the first bend plane). Call before the first straight."""
        if self.segments:
            raise BuilderError("place() goes before the first straight() or bend()")
        self.origin = Location(location) if isinstance(location, Plane) else location
        self._changed()
        return self

    def straight(self, length: float) -> TubeBuilder:
        """Feed a straight of ``length`` mm."""
        if not (isinstance(length, (int, float)) and length > 0):
            raise BuilderError(f"straight() needs a positive length, got {length!r}")
        self.segments.append(Segment("straight", self.frame, self.length, float(length)))
        self._changed()
        return self

    def bend(self, angle: float, *, rotate: float = 0.0, radius: float | None = None,
             name: str | None = None) -> TubeBuilder:
        """Bend ``angle`` degrees. ``rotate`` turns the bend plane about the tube first, from the
        previous bend's plane (0 = same plane, 180 = back the other way). ``radius`` is the
        centreline radius; the default is the stock's bend tooling."""
        if not (isinstance(angle, (int, float)) and 0 < angle <= 180):
            raise BuilderError(f"bend() angle must be in (0, 180] degrees, got {angle!r}")
        r = float(radius) if radius is not None else self.default_radius
        if r <= self.D / 2 + 1e-6:
            raise BuilderError(f"bend() centreline radius {fmt(r)} must be more than half the tube ({fmt(self.D / 2)})")
        self._phi = (self._phi + float(rotate)) % 360.0
        self._bends += 1
        seg = Segment("bend", self.frame, self.length, r * math.radians(angle), name or f"bend {self._bends}",
                      angle=float(angle), radius=r, rotate=float(rotate), phi=self._phi)
        self.segments.append(seg)
        self._changed()
        return self

    def centerline(self, points, radius: float | None = None) -> TubeBuilder:
        """Build the whole centreline from corner points: straights between them and a bend at
        each inner corner (centreline ``radius``, default the stock tooling's)."""
        if self.segments:
            raise BuilderError("centerline() builds the whole tube; call it instead of straight()/bend()")
        pts = [geom.vec(Vector(*p) if not isinstance(p, Vector) else p) for p in points]
        if len(pts) < 2:
            raise BuilderError("centerline() needs at least two points")
        r = float(radius) if radius is not None else self.default_radius
        dirs = []
        for a, b in zip(pts, pts[1:], strict=False):
            d = geom.sub(b, a)
            if geom.norm(d) < 1e-9:
                raise BuilderError("centerline(): two consecutive points are the same")
            dirs.append(geom.unit(d))
        lengths = [geom.norm(geom.sub(b, a)) for a, b in zip(pts, pts[1:], strict=False)]
        corners = []
        for d0, d1 in zip(dirs, dirs[1:], strict=False):
            theta = math.degrees(math.acos(max(-1.0, min(1.0, geom.dot(d0, d1)))))
            if theta > 180 - 1e-6:
                raise BuilderError("centerline(): the path doubles back on itself")
            corners.append(theta)
        tangents = [r * math.tan(math.radians(t) / 2) if t > 1e-9 else 0.0 for t in corners]
        start_plane = Plane(origin=pts[0], z_dir=dirs[0])
        if corners and corners[0] > 1e-9:
            side = geom.sub(dirs[1], geom.mul(dirs[0], geom.dot(dirs[0], dirs[1])))
            start_plane = Plane(origin=pts[0], x_dir=geom.unit(side), z_dir=dirs[0])
        self.place(Location(start_plane))
        for i, L in enumerate(lengths):
            feed = L - (tangents[i - 1] if i > 0 else 0.0) - (tangents[i] if i < len(tangents) else 0.0)
            if feed < -1e-6:
                raise BuilderError(f"centerline(): segment {i + 1} ({fmt(L)} mm) is too short for R{fmt(r)} bends")
            if feed > 1e-6:
                self.straight(feed)
            if i < len(corners) and corners[i] > 1e-9:
                out = dirs[i + 1]
                inv = self.frame.inverse()
                o = geom.vec((inv * Pos(*out)).position - (inv * Pos(0, 0, 0)).position)
                phi = math.degrees(math.atan2(o[1], o[0]))
                rotate = (phi - self._phi + 180.0) % 360.0 - 180.0
                self.bend(corners[i], rotate=round(rotate, 9), radius=r)
        return self

    # ------------------------------------------------------------ laser cuts
    def _at_list(self, at) -> list[float]:
        vals = at if isinstance(at, (list, tuple)) else [at]
        out = []
        for v in vals:
            if not isinstance(v, (int, float)):
                raise BuilderError(f"at= must be a distance along the centreline (mm), got {v!r}")
            out.append(float(v))
        return out

    def hole(self, diameter: float, at, angle: float = 0.0, *, through: bool = True,
             name: str | None = None, tol: str | None = None, ream: str | None = None,
             by: str | None = None) -> TubeBuilder:
        """Laser-cut round hole(s) of ``diameter`` at centreline distance(s) ``at``, pointing
        ``angle`` degrees around the tube from the frame's +x. ``through`` cuts both walls.
        ``tol="H7"`` asks the maker to hold that class (its standard tolerance or a tighter option); ``ream="H7"``
        laser-cuts a pilot and reams it to ``diameter`` after, by ``by`` (default: the maker if it reams, else
        Homegrown)."""
        if not diameter > 0:
            raise BuilderError(f"hole() needs a positive diameter, got {diameter!r}")
        ats = self._at_list(at)
        for s in ats:
            self._holes += 1
            self.features.append(Feature("hole", name or f"hole {self._holes}", at=s, size=float(diameter),
                                         angle=float(angle), through=through))
        label = name or f"Ø{fmt(float(diameter))} hole"
        if ream is not None:
            from ..fits import pilot

            self.add_second_op("ream", float(diameter), ream, by=by, count=len(ats) * (2 if through else 1),
                               before=pilot(float(diameter)), feature=label, after="tube_laser")
        elif tol is not None:
            self.add_toleranced("tube_laser", float(diameter), tol, count=len(ats), feature=label)
        self._changed()
        return self

    def inside_diameter(self) -> float | None:
        """The tube's inside diameter as drawn (a round tube), or None."""
        p: Tube = self.process
        if p.profile != "round" or not p.size or not p.wall:
            return None
        return float(p.size) - 2 * float(p.wall)

    def _end_seat(self, kind: str, diameter: float, tol: str, end: str, depth: float, by: str | None,
                  name: str | None) -> TubeBuilder:
        if end not in ENDS:
            raise BuilderError(f"{kind}() end must be 'start' or 'end', got {end!r}")
        if not (diameter > 0 and depth > 0):
            raise BuilderError(f"{kind}() needs a positive diameter and depth")
        if self.process.profile != "round":
            raise BuilderError(f"{kind}() sizes a round tube's bore at an end; this tube is {self.process.profile}")
        if diameter >= float(self.process.size) - 0.5:
            raise BuilderError(f"{kind}(): Ø{fmt(diameter)} leaves no wall in a Ø{fmt(float(self.process.size))} tube")
        from .. import fits

        inside = self.inside_diameter()
        drawn = fits.tiers(self.maker_id, "tube", "tube_id")[0]["tolerance"]
        spread = drawn if isinstance(drawn, (list, tuple)) else [-float(drawn), float(drawn)]
        before = [inside + float(spread[0]), inside + float(spread[1])] if inside else None
        frame = self._end_frame(end)
        axes = [[[frame.position.X, frame.position.Y, frame.position.Z],
                 [-v for v in (frame.z_axis.direction.X, frame.z_axis.direction.Y, frame.z_axis.direction.Z)]]] \
            if hasattr(frame, "z_axis") else None
        self.add_second_op(kind, float(diameter), tol, by=by, before_range=before, depth=float(depth), axes=axes,
                           feature=name or f"{kind} Ø{fmt(float(diameter))} at the {end}", after="tube_id")
        self._end_bores.append((end, float(diameter), float(depth)))
        self._changed()
        return self

    def ream(self, diameter: float, tol: str = "H7", *, end: str, depth: float, by: str | None = None,
             name: str | None = None) -> TubeBuilder:
        """Ream the tube's bore at ``end`` ("start" or "end") to ``diameter`` ``tol`` (an ISO 286 hole class),
        ``depth`` mm deep: a second operation after the laser (a bushing's or bearing's seat), by ``by`` (default:
        the maker if it reams, else Homegrown). The tube's ID as drawn must leave the reamer's allowance
        (``second_op.stock``); else bore it."""
        return self._end_seat("ream", diameter, tol, end, depth, by, name)

    def bore(self, diameter: float, tol: str = "H7", *, end: str, depth: float, by: str | None = None,
             name: str | None = None) -> TubeBuilder:
        """Bore the tube's bore at ``end`` to ``diameter`` ``tol`` on a lathe or mill (single point: any stock),
        ``depth`` mm deep, by ``by`` (default: the maker if it bores, else Homegrown)."""
        return self._end_seat("bore", diameter, tol, end, depth, by, name)

    def slot(self, length: float, width: float, at, angle: float = 0.0, *, along: bool = True,
             through: bool = False, name: str | None = None) -> TubeBuilder:
        """Laser-cut slot(s), ``length`` overall by ``width``, along the tube (``along=True``) or
        around it, centred at centreline distance(s) ``at`` and ``angle`` around the tube."""
        if not (length > 0 and width > 0 and length >= width):
            raise BuilderError("slot() needs length >= width > 0")
        for s in self._at_list(at):
            self._holes += 1
            self.features.append(Feature("slot", name or f"slot {self._holes}", at=s, size=float(width),
                                         length=float(length), angle=float(angle), through=through, along=along))
        self._changed()
        return self

    def cope(self, end: str, diameter: float, *, angle: float = 90.0, rotate: float = 0.0,
             offset: float = 0.0, name: str | None = None) -> TubeBuilder:
        """Fishmouth the ``end`` ("start" or "end") to fit a round tube of ``diameter`` whose axis
        passes through the end of the centreline (moved ``offset`` mm outward) at ``angle``
        degrees to this tube, turned ``rotate`` degrees about this tube's axis."""
        if end not in ENDS:
            raise BuilderError(f"cope() end must be 'start' or 'end', got {end!r}")
        if not (diameter > 0 and 0 < angle <= 90):
            raise BuilderError("cope() needs diameter > 0 and 0 < angle <= 90")
        self.features.append(Feature("cope", name or f"cope at {end}", at=end, size=float(diameter),
                                     angle=float(angle), rotate=float(rotate), offset=float(offset)))
        self._changed()
        return self

    def miter(self, end: str, angle: float, *, rotate: float = 0.0, name: str | None = None) -> TubeBuilder:
        """Cut the ``end`` at ``angle`` degrees from square, tilted toward ``rotate`` degrees around
        the tube."""
        if end not in ENDS:
            raise BuilderError(f"miter() end must be 'start' or 'end', got {end!r}")
        if not 0 < angle < 80:
            raise BuilderError("miter() angle must be in (0, 80) degrees")
        self.features.append(Feature("miter", name or f"miter at {end}", at=end, size=float(angle),
                                     rotate=float(rotate)))
        self._changed()
        return self

    def cut(self, shape, name: str | None = None) -> TubeBuilder:
        """Remove any build123d solid (world coordinates): a notch, a pattern, a custom cope."""
        if not hasattr(shape, "wrapped"):
            raise BuilderError("cut() needs a build123d solid")
        self.features.append(Feature("cut", name or f"cut {len(self.features) + 1}", shape=shape))
        self._changed()
        return self

    # ------------------------------------------------------------ geometry
    def frame_at(self, s: float) -> Location:
        """The material frame at centreline distance ``s``."""
        if not self.segments:
            raise BuilderError("add a straight() first")
        if s < -1e-6 or s > self.length + 1e-6:
            raise BuilderError(f"{fmt(s)} mm is outside the tube (0 to {fmt(self.length)} mm)")
        for seg in self.segments:
            if s <= seg.s1 + 1e-9:
                return seg.frame(min(max(s - seg.s0, 0.0), seg.length))
        return self.segments[-1].end

    def _end_frame(self, end: str) -> Location:
        """Frame at an end with +z pointing out of the tube."""
        return self.frame_at(0.0) * Rot(180, 0, 0) if end == "start" else self.frame_at(self.length)

    def _tool(self, f: Feature):
        big = 4 * (self.D + max((x.size for x in self.features), default=0))
        if f.kind == "cut":
            return f.shape
        if f.kind in ("hole", "slot"):
            radial = Rot(0, 0, f.angle) * Rot(0, 90, 0)
            align = (Align.CENTER, Align.CENTER, Align.CENTER if f.through else Align.MIN)
            h = big if f.through else self.D
            if f.kind == "hole":
                tool = Cylinder(f.size / 2, h, align=align)
            else:
                sk = SlotOverall(f.length, f.size, rotation=0 if f.along else 90)
                tool = extrude(sk, amount=h / 2 if f.through else h, both=f.through, dir=(0, 0, 1))
            return self.frame_at(float(f.at)) * radial * tool
        frame = self._end_frame(str(f.at))
        if f.kind == "cope":
            return frame * Rot(0, 0, f.rotate) * Pos(0, 0, f.offset) * Rot(-f.angle, 0, 0) * Cylinder(f.size / 2, big)
        # miter
        return frame * Rot(0, 0, f.rotate) * Rot(0, f.size, 0) * Box(big, big, big, align=(Align.CENTER, Align.CENTER, Align.MIN))

    def _build(self):
        if not self.segments:
            raise BuilderError("a tube needs at least one straight() (or centerline()) before part()")
        face = self._profile()
        solids = []
        for seg in self.segments:
            if seg.kind == "straight":
                local = extrude(face, amount=seg.length, dir=(0, 0, 1))
            else:
                phi = math.radians(seg.phi)
                c = Vector(seg.radius * math.cos(phi), seg.radius * math.sin(phi), 0)
                axis = Axis(c, (-math.sin(phi), math.cos(phi), 0))
                local = revolve(face, axis=axis, revolution_arc=seg.angle)
            seg.solid = as_part(seg.start * local)
            solids.append(seg.solid)
        body = reduce(lambda a, b: a + b, solids)
        for f in self.features:
            if f.kind in ("hole", "slot"):
                if f.at < -1e-6 or f.at > self.length + 1e-6:
                    raise BuilderError(f"{f.name}: at={fmt(f.at)} is outside the tube (0 to {fmt(self.length)} mm)")
            f.tool = self._tool(f)
            body = body - f.tool
        for end, diameter, depth in self._end_bores:
            frame = self._end_frame(end)
            body = body - frame * Pos(0, 0, (1 - depth) / 2) * Cylinder(diameter / 2, depth + 1)
        return body

    # ------------------------------------------------------------ facts
    def bends(self) -> list[Segment]:
        return [s for s in self.segments if s.kind == "bend"]

    def runs(self) -> list[tuple[float, list[Segment]]]:
        """Straight runs: before the first bend, between bends, after the last (length, segments)."""
        out: list[tuple[float, list[Segment]]] = [(0.0, [])]
        for seg in self.segments:
            if seg.kind == "bend":
                out.append((0.0, []))
            else:
                L, segs = out[-1]
                out[-1] = (L + seg.length, [*segs, seg])
        return out

    def _tooling_for(self, radius: float) -> dict[str, float] | None:
        tol = self.limits["radius_tolerance"]
        return next((t for t in self.tooling if abs(t["radius"] - radius) <= tol), None)

    def _min_straight(self, bend: Segment) -> float:
        t = self._tooling_for(bend.radius)
        if t:
            return float(t["min_straight"])
        return round(self.limits["min_straight_factor"] * self.D, 3)

    def bend_table(self) -> list[dict[str, Any]]:
        """LRA rows (feed, rotation, angle) with the centreline radius and arc; the last row is
        the final feed."""
        rows = []
        runs = self.runs()
        for i, b in enumerate(self.bends()):
            rows.append({"bend": b.name, "feed": round(runs[i][0], 3), "rotate": round(b.rotate, 3),
                         "angle": round(b.angle, 3), "radius": round(b.radius, 3), "arc": round(b.length, 3),
                         "at": round(b.s0, 3)})
        rows.append({"bend": "end", "feed": round(runs[-1][0], 3), "rotate": "", "angle": "", "radius": "",
                     "arc": "", "at": round(self.length, 3)})
        return rows

    def centerline_points(self) -> list[tuple[float, float, float]]:
        """Corner (intersection) points of the centreline, in world coordinates."""
        pts = [geom.vec(self.frame_at(0.0).position)]
        for b in self.bends():
            t = b.radius * math.tan(math.radians(b.angle) / 2)
            pts.append(geom.vec((b.start * Pos(0, 0, t)).position))
        pts.append(geom.vec(self.frame_at(self.length).position))
        return [tuple(round(c, 4) for c in p) for p in pts]

    def summary(self) -> dict[str, Any]:
        row = self.stock["row"]
        return {
            "profile": self.process.profile,
            "label": self.label,
            "stock": row["label"] if row else None,
            "stock_source": row["stock"] if row else None,
            "cut_length": round(self.length, 3),
            "bends": self.bend_table()[:-1],
            "tooling": self.tooling,
            "features": [{"kind": f.kind, "name": f.name, "at": f.at if not isinstance(f.at, float) else round(f.at, 3),
                          "size": round(f.size, 3)} for f in self.features],
        }

    # ------------------------------------------------------------ exports
    def _export(self, kind: str, out_dir: Path, name: str) -> list[Path]:
        if kind == "step":
            return self._export_step(out_dir, name)
        return self.write_bend_table(out_dir, name)

    def write_bend_table(self, out_dir: Path, name: str) -> list[Path]:
        """``<name>-bends.csv`` (LRA rows) and ``<name>-bends.md`` (stock, cut length, bends,
        laser cuts and centreline points)."""
        rows = self.bend_table()
        cols = ["bend", "feed", "rotate", "angle", "radius", "arc", "at"]
        csv_path = out_dir / f"{name}-bends.csv"
        with csv_path.open("w", newline="", encoding="utf-8") as fh:
            w = csv.DictWriter(fh, fieldnames=cols)
            w.writeheader()
            w.writerows(rows)
        row = self.stock["row"]
        lines = [f"# {name}: tube bend table", "",
                 f"- Material: {self.stock['material'] or self.process.material}",
                 f"- Profile: {self.label}" + (f" (stock: {row['label']}, {row['stock']})" if row else " (not a stock tube)"),
                 f"- Cut length: {fmt(self.length)} mm (developed centreline)",
                 f"- Bends: {len(self.bends())}", "",
                 "| " + " | ".join(cols) + " |", "|" + "---|" * len(cols)]
        lines += ["| " + " | ".join(str(r[c]) for c in cols) + " |" for r in rows]
        if self.features:
            lines += ["", "## Laser cuts", "", "| cut | kind | at | size |", "|---|---|---|---|"]
            lines += [f"| {f.name} | {f.kind} | {fmt(f.at) if isinstance(f.at, float) else (f.at or '')} | "
                      f"{fmt(f.size) if f.size else ''} |" for f in self.features]
        lines += ["", "## Centreline corner points (mm)", ""]
        lines += [f"- ({', '.join(fmt(c) for c in p)})" for p in self.centerline_points()]
        md_path = out_dir / f"{name}-bends.md"
        md_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return [csv_path, md_path]

    # ------------------------------------------------------------ DFM
    def _faces_on(self, tool, shape=None) -> list:
        """Faces of the finished part whose inside point lies on ``tool``'s boundary."""
        from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeVertex
        from OCP.BRepExtrema import BRepExtrema_DistShapeShape
        from OCP.gp import gp_Pnt

        shape = shape if shape is not None else self.part()
        out = []
        target = tool.wrapped if hasattr(tool, "wrapped") else tool
        for f in geom.faces(shape):
            fp = geom.inside_point(f)
            if fp is None:
                continue
            v = BRepBuilderAPI_MakeVertex(gp_Pnt(*fp.point)).Vertex()
            dist = BRepExtrema_DistShapeShape(v, target)
            if dist.IsDone() and dist.Value() < 1e-4:
                out.append(f)
        return out

    def _seg_faces(self, segs: list[Segment]) -> list:
        out = []
        for s in segs:
            out += self._faces_on(s.solid)
        return geom.unique(out)

    def _stock_dfm(self) -> list[Finding]:
        p: Tube = self.process
        row = self.stock["row"]
        material = self.stock["material"] or p.material
        out: list[Finding] = []
        D = self.D
        if p.profile == "custom":
            out.append(Finding("tube.stock", "info",
                               f"custom section ({fmt(D)} mm): not checked against stock tube; confirm your "
                               "supplier makes it", measured="custom", unit=""))
        elif row is None:
            rows = self.stock["rows"]
            at = f" at {self.maker.name}" if self.maker else ""
            if not rows and self.strict:
                others = sorted({m for m in data.material(p.material)[1].get("makers", []) if m != self.maker_id})
                msg = (f"{self.maker.name} stocks no {material} {p.profile} tube"
                       + (f" (stocked by: {', '.join(others)})" if others else ""))
            elif not rows:
                msg = (f"{material} has no {p.profile} tube stock in Gusset's data{at} (the makers' stock and the "
                       "project's materials.toml); define it in materials.toml if you can source it")
            else:
                want = sorted(data._size_list(p.profile, p.size))

                def dist(r):
                    got = sorted(data._size_list(r["shape"], r["size"]))
                    return sum(abs(a - b) for a, b in zip(got, want, strict=False)) + 4 * abs(r["wall"] - p.wall)

                near = sorted(rows, key=dist)[:3]
                msg = (f"{self.label} is not a stock {material} {p.profile} tube{at}; nearest: "
                       + "; ".join(f"{data.tube_label(r['shape'], r['size'], r['wall'])} ({r['label']})" for r in near))
            missing = self.stock_missing() if not rows else None
            out.append(Finding("tube.stock", self.stock_severity(), missing or msg, measured=self.label, unit="",
                               action=self.stock_action() if missing else None))
        return out

    def _bend_tooling_dfm(self, name: str, radius: float, faces: list) -> list[Finding]:
        p: Tube = self.process
        row = self.stock["row"]
        out: list[Finding] = []
        if not self.tooling:
            if self.no_bending:
                why = f"{self.maker.name} cuts straight tube only and bends none"
            elif p.profile != "round":
                why = f"{p.profile} tube has no rotary-draw bend tooling (only round tube is bent)"
            elif row is None:
                why = f"{self.label} is not a stock tube, so there is no bend tooling for it"
            else:
                why = f"{row['label']} {row['stock']} has no bend tooling"
            out.append(Finding("tube.bend_tooling", "error", f"{name}: {why}; cut it straight and weld, or "
                               "pick a bendable stock tube", measured=radius, limit="tooling", faces=faces))
        elif self._tooling_for(radius) is None:
            radii = [t["radius"] for t in self.tooling]
            near = min(radii, key=lambda r: abs(r - radius))
            out.append(Finding("tube.bend_tooling", "error",
                               f"{name}: centreline radius R{fmt(radius)} has no tooling for {self.label}; "
                               f"the bender has R{', R'.join(fmt(r) for r in radii)}",
                               measured=radius, limit=near, faces=faces))
        return out

    def _length_dfm(self, length: float) -> list[Finding]:
        row = self.stock["row"]
        out: list[Finding] = []
        stick = float(row["max_length"]) if row and row.get("max_length") else float(self.limits["default_stick"])
        if length > stick + 1e-6:
            out.append(Finding("tube.length", "error",
                               f"cut length {fmt(length)} mm is longer than the {fmt(stick)} mm stock stick",
                               measured=length, limit=stick))
        return out

    def _dfm(self) -> list[Finding]:
        p: Tube = self.process
        lim = self.limits
        self.part()
        out = self._stock_dfm()
        D = self.D
        bends = self.bends()
        for b in bends:
            out.extend(self._bend_tooling_dfm(b.name, b.radius, self._seg_faces([b])))

        # straight between bends and at the ends
        if bends:
            runs = self.runs()
            for i, (L, segs) in enumerate(runs):
                adjacent = [bends[j] for j in (i - 1, i) if 0 <= j < len(bends)]
                need = max(self._min_straight(b) for b in adjacent)
                if L < need - 1e-6:
                    where = ("before " + bends[0].name if i == 0 else
                             "after " + bends[-1].name if i == len(runs) - 1 else
                             f"between {bends[i - 1].name} and {bends[i].name}")
                    kind = "the clamp needs" if i in (0, len(runs) - 1) else "the bender needs"
                    out.append(Finding("tube.bend_spacing", "error",
                                       f"straight {where} is {fmt(L)} mm; {kind} at least {fmt(need)} mm",
                                       measured=L, limit=need,
                                       faces=self._seg_faces(segs) if segs else self._seg_faces(adjacent)))

        out.extend(self._length_dfm(self.length))

        # laser cuts near bends, and their size
        gap = lim["feature_to_bend_factor"] * D
        for f in self.features:
            span = f.span()
            if span is None:
                continue
            faces = self._faces_on(f.tool)
            for b in bends:
                clearance = max(b.s0 - span[1], span[0] - b.s1)
                if clearance < gap - 1e-6:
                    where = "is on" if clearance < 0 else f"is {fmt(clearance)} mm from"
                    out.append(Finding("tube.hole_to_bend", "error",
                                       f"{f.name} {where} {b.name}; keep laser cuts at least {fmt(gap)} mm (1 D) from "
                                       "a bend or the bend distorts them", measured=max(clearance, 0.0), limit=gap,
                                       faces=faces + self._seg_faces([b])))
            if p.wall:
                need = lim["min_hole_factor"] * float(p.wall)
                if f.size < need - 1e-6:
                    out.append(Finding("tube.hole_size", "error",
                                       f"{f.name} is {fmt(f.size)} mm; laser-cut features in {fmt(p.wall)} mm wall "
                                       f"need at least {fmt(need)} mm", measured=f.size, limit=need, faces=faces))
        return out

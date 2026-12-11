"""Turned builder: a half-section profile revolved about Z, then secondary operations.

The half-section lives in the (r, z) plane: r >= 0 is the radius, z runs along the turning
axis (Z). Turning operations (grooves, bores, internal grooves, end chamfers) edit that
section; the solid is its revolution. Secondary operations (cross holes, milled flats) are
cut from the revolved solid. Threads are recorded as metadata on a diameter.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from build123d import Axis, Edge, Face, Location, Plane, Polygon, Pos, Rectangle, Sketch, Solid, revolve

from ..provenance import Turned
from . import data, geom
from .base import BuilderError, Finding, ProcessBuilder, fmt

EPS = 1e-6


def _rect(r0: float, r1: float, z0: float, z1: float) -> Sketch:
    return Pos((r0 + r1) / 2, (z0 + z1) / 2) * Rectangle(abs(r1 - r0), abs(z1 - z0))


@dataclass
class Groove:
    z: float
    width: float
    bottom_diameter: float
    internal: bool = False


@dataclass
class Thread:
    spec: str
    z0: float
    z1: float
    internal: bool
    diameter: float  # measured diameter it sits on


@dataclass
class CrossHole:
    diameter: float
    z: float
    angle: float
    through: bool
    depth: float | None


@dataclass
class Flat:
    z0: float
    z1: float
    depth: float
    angle: float


@dataclass
class Bore:
    diameter: float
    depth: float
    end: str


class TurnedBuilder(ProcessBuilder):
    """Builder for ``Turned`` parts. Create it with ``PART.builder()``::

        t = PART.builder()
        t.steps([(10, 40), (8, 12)])          # (diameter, length) from z = 0 along +Z
        t.chamfer_end("start", 0.5); t.chamfer_end("end", 0.5)
        t.groove(z=30, width=1.2, depth=0.6)
        t.cross_hole(3, z=46)
        result = t.part()
    """

    process_cls = Turned
    name = "turned"
    export_kinds = ("step", "drawing", "dxf")

    def __init__(self, part):
        super().__init__(part)
        self.section: Sketch | None = None
        self.grooves: list[Groove] = []
        self.threads: list[Thread] = []
        self.cross_holes: list[CrossHole] = []
        self.flats: list[Flat] = []
        self.bores: list[Bore] = []
        self.chamfers: list[tuple[str, float]] = []

    # ------------------------------------------------------------- profile
    def profile(self, points_or_sketch) -> TurnedBuilder:
        """The half-section: a closed polyline of (r, z) points, or a 2D sketch whose x is r and y is z."""
        if self.section is not None:
            raise BuilderError("the profile is already set; edit it with groove(), bore() and chamfer_end()")
        if isinstance(points_or_sketch, (Sketch, Face)) or hasattr(points_or_sketch, "sketch"):
            sk = points_or_sketch.sketch if hasattr(points_or_sketch, "sketch") else points_or_sketch
            sk = sk if isinstance(sk, Sketch) else Sketch(sk.wrapped)
        else:
            pts = [(float(r), float(z)) for r, z in points_or_sketch]
            if len(pts) < 3:
                raise BuilderError("profile(): give at least three (r, z) points")
            if min(r for r, _ in pts) < -EPS:
                raise BuilderError("profile(): radii must be >= 0 (the axis is r = 0)")
            sk = Sketch(Polygon(*pts, align=None).wrapped)
        bb = sk.bounding_box()
        if bb.min.X < -EPS:
            raise BuilderError("profile(): the half-section must lie at r >= 0")
        if sum(f.area for f in sk.faces()) < EPS:
            raise BuilderError("profile(): the half-section has no area")
        self.section = sk
        self._changed()
        return self

    def steps(self, steps, start: float = 0.0) -> TurnedBuilder:
        """A stepped shaft: ``[(diameter, length), ...]`` laid end to end from z = ``start``."""
        pts = [(0.0, start)]
        z = start
        for d, length in steps:
            if d <= 0 or length <= 0:
                raise BuilderError("steps(): diameters and lengths must be positive")
            pts.append((d / 2, z))
            z += length
            pts.append((d / 2, z))
        pts.append((0.0, z))
        clean = [pts[0]]
        for p in pts[1:]:
            if math.dist(p, clean[-1]) > EPS:
                clean.append(p)
        return self.profile(clean)

    def _need(self) -> Sketch:
        if self.section is None:
            raise BuilderError("start with profile([...]) or steps([...])")
        return self.section

    @property
    def z_range(self) -> tuple[float, float]:
        bb = self._need().bounding_box()
        return bb.min.Y, bb.max.Y

    @property
    def max_radius(self) -> float:
        return self._need().bounding_box().max.X

    def radius_at(self, z: float, inner: bool = False) -> float:
        """Outer (or inner) radius of the section at z."""
        segs = self.slices(z)
        if not segs:
            return 0.0
        return segs[0][0] if inner else segs[-1][1]

    def slices(self, z: float, section: Sketch | None = None) -> list[tuple[float, float]]:
        sk = section or self._need()
        line = Edge.make_line((-1.0, z, 0.0), (self.max_radius + 10.0, z, 0.0))
        out = []
        for face in sk.faces():
            try:
                common = face & line
            except Exception:
                continue
            if common is None:
                continue
            for e in common.edges() if hasattr(common, "edges") else []:
                a, b = sorted((e.start_point().X, e.end_point().X))
                if b - a > EPS:
                    out.append((max(a, 0.0), b))
        return sorted(out)

    # ---------------------------------------------------- turning operations
    def groove(self, z: float, width: float, depth: float | None = None,
               diameter: float | None = None) -> TurnedBuilder:
        """An external groove from z to z + width, ``depth`` deep (or down to ``diameter``)."""
        sk = self._need()
        outer = self.radius_at(z + width / 2)
        if diameter is None:
            if depth is None:
                raise BuilderError("groove(): give depth= or diameter=")
            diameter = 2 * (outer - depth)
        if diameter <= 0 or diameter / 2 >= outer:
            raise BuilderError(f"groove(): bottom diameter {fmt(diameter)} must be between 0 and Ø{fmt(2 * outer)}")
        self.section = sk - _rect(diameter / 2, self.max_radius + 1, z, z + width)
        self.grooves.append(Groove(float(z), float(width), float(diameter)))
        self._changed()
        return self

    def bore(self, diameter: float, depth: float, end: str = "start", *, tol: str | None = None) -> TurnedBuilder:
        """An axial bore from one end ("start" = lowest z, "end" = highest z). ``tol="H7"`` asks the maker to
        hold that class (its standard tolerance or a tighter option)."""
        if tol is not None:
            self.add_toleranced("bored", float(diameter), tol, feature=f"Ø{float(diameter):g} bore at the {end}")
        sk = self._need()
        z0, z1 = self.z_range
        if end not in ("start", "end"):
            raise BuilderError("bore(): end must be 'start' or 'end'")
        za, zb = (z0 - 1, z0 + depth) if end == "start" else (z1 - depth, z1 + 1)
        self.section = sk - _rect(-1, diameter / 2, za, zb)
        self.bores.append(Bore(float(diameter), float(depth), end))
        self._changed()
        return self

    def internal_groove(self, z: float, width: float, diameter: float) -> TurnedBuilder:
        """An internal groove (undercut) from z to z + width, out to ``diameter``."""
        sk = self._need()
        inner = self.radius_at(z + width / 2, inner=True)
        if diameter / 2 <= inner:
            raise BuilderError("internal_groove(): diameter must be larger than the bore there")
        self.section = sk - _rect(inner - 0.01, diameter / 2, z, z + width)
        self.grooves.append(Groove(float(z), float(width), float(diameter), internal=True))
        self._changed()
        return self

    def chamfer_end(self, end: str = "start", size: float = 0.5) -> TurnedBuilder:
        """A 45° chamfer on the outer corner of one end."""
        sk = self._need()
        z0, z1 = self.z_range
        z = z0 if end == "start" else z1
        r = self.radius_at(z + (size / 2 if end == "start" else -size / 2))
        s = 1 if end == "start" else -1
        tri = Sketch(Polygon((r - size, z - s * 0.001), (r + 0.001, z - s * 0.001), (r + 0.001, z + s * size),
                             align=None).wrapped)
        self.section = sk - tri
        self.chamfers.append((end, float(size)))
        self._changed()
        return self

    def thread(self, spec: str, z0: float, z1: float, internal: bool = False) -> TurnedBuilder:
        """Record a thread (cosmetic) on the diameter between z0 and z1."""
        zm = (z0 + z1) / 2
        d = 2 * self.radius_at(zm, inner=internal)
        self.threads.append(Thread(spec.strip(), float(z0), float(z1), internal, d))
        return self

    # --------------------------------------------------- secondary operations
    def cross_hole(self, diameter: float, z: float, angle: float = 0.0, through: bool = True,
                   depth: float | None = None) -> TurnedBuilder:
        """A radial hole at height z, along X rotated by ``angle`` degrees about Z."""
        self._need()
        if not through and depth is None:
            raise BuilderError("cross_hole(): a blind hole needs depth=")
        self.cross_holes.append(CrossHole(float(diameter), float(z), float(angle), through, depth))
        self._changed()
        return self

    def flat(self, z0: float, z1: float, depth: float, angle: float = 0.0) -> TurnedBuilder:
        """A milled flat between z0 and z1, ``depth`` below the outer diameter, facing +X rotated by angle."""
        self._need()
        self.flats.append(Flat(float(z0), float(z1), float(depth), float(angle)))
        self._changed()
        return self

    # ------------------------------------------------------------------ build
    def revolved(self):
        sk = self._need()
        face = Location(Plane.XZ) * sk
        return revolve(face.faces(), axis=Axis.Z)

    def _build(self):
        solid = self.revolved()
        R = self.max_radius
        for h in self.cross_holes:
            length = 2 * R + 2 if h.through else h.depth + 1
            start = -R - 1 if h.through else R - h.depth
            plane = Plane(origin=(start, 0, h.z), x_dir=(0, 1, 0), z_dir=(1, 0, 0))
            cyl = Solid.make_cylinder(h.diameter / 2, length if h.through else R + 1 - start, plane)
            solid = solid - (Location((0, 0, 0), (0, 0, h.angle)) * cyl)
        for f in self.flats:
            # depth below the outer diameter where the flat is (not the largest diameter of the part)
            r = max(self.radius_at(z) for z in (f.z0 + 1e-3, (f.z0 + f.z1) / 2, f.z1 - 1e-3))
            box = Solid.make_box(R + 1, 2 * R + 2, f.z1 - f.z0).moved(Location((r - f.depth, -R - 1, f.z0)))
            solid = solid - (Location((0, 0, 0), (0, 0, f.angle)) * box)
        return solid

    # --------------------------------------------------------------- outputs
    def summary(self) -> dict[str, Any]:
        z0, z1 = self.z_range
        return {
            "axis": "Z",
            "length": round(z1 - z0, 4),
            "max_diameter": round(2 * self.max_radius, 4),
            "bar_diameter": self.process.bar_diameter,
            "diameters": self.diameters(),
            "grooves": [g.__dict__ for g in self.grooves],
            "threads": [t.__dict__ for t in self.threads],
            "cross_holes": [h.__dict__ for h in self.cross_holes],
            "flats": [f.__dict__ for f in self.flats],
        }

    def cosmetic_threads(self) -> list[dict[str, Any]]:
        """Each recorded thread on its diameter about Z, from z0 to z1 (an unknown spec is left out)."""
        from .. import threads as th

        out = []
        for t in self.threads:
            spec = data.thread(t.spec)
            if spec is not None and t.z1 - t.z0 > 0:
                out.append(th.descriptor(spec["name"], (0, 0, t.z0), (0, 0, 1), t.z1 - t.z0, t.diameter / 2,
                                         spec["pitch"], t.internal))
        return out

    def diameters(self) -> list[dict[str, float]]:
        """The outer cylindrical steps: diameter and z range, from the section's vertical edges."""
        out = []
        for e in self._need().edges():
            line = geom.edge_line(e)
            if line is None:
                continue
            (x0, y0, _), (x1, y1, _) = line
            if abs(x0 - x1) < EPS and x0 > EPS and abs(y1 - y0) > EPS:
                za, zb = sorted((y0, y1))
                segs = self.slices((za + zb) / 2)
                if segs and abs(segs[-1][1] - x0) < 1e-6:
                    out.append({"diameter": round(2 * x0, 4), "z0": round(za, 4), "z1": round(zb, 4)})
        return sorted(out, key=lambda d: d["z0"])

    def _export(self, kind: str, out_dir: Path, name: str) -> list[Path]:
        if kind == "step":
            return self._export_step(out_dir, name)
        if kind == "drawing":
            return [self.write_svg(out_dir / f"{name}-profile.svg", name)]
        if kind == "dxf":
            return [self.write_dxf(out_dir / f"{name}-profile.dxf")]
        raise BuilderError(f"unknown export {kind!r}")

    def write_dxf(self, path: Path) -> Path:
        from build123d import ExportDXF, LineType

        dxf = ExportDXF()
        dxf.add_layer("PROFILE")
        dxf.add_layer("CENTER", line_type=LineType.CENTER)
        # drawing convention: the axis horizontal, z -> x, r -> y
        sk = self._need()
        upper = sk.mirror(Plane(origin=(0, 0, 0), x_dir=(0, 0, 1), z_dir=(1, -1, 0)))  # (r, z) -> (z, r)
        lower = upper.mirror(Plane.XZ)
        dxf.add_shape(upper.edges(), layer="PROFILE")
        dxf.add_shape(lower.edges(), layer="PROFILE")
        z0, z1 = self.z_range
        dxf.add_shape(Edge.make_line((z0 - 3, 0, 0), (z1 + 3, 0, 0)), layer="CENTER")
        dxf.write(str(path))
        return path

    def write_svg(self, path: Path, name: str) -> Path:
        """A turned-profile drawing: outline, hidden bores, centre line, diameters and length."""
        sk = self._need()
        z0, z1 = self.z_range
        R = self.max_radius
        length = z1 - z0
        scale = min(700 / max(length, 1), 260 / max(2 * R, 1))
        mx, my = 60, 70 + R * scale + 40
        W = int(length * scale + 2 * mx + 60)
        H = int(2 * R * scale + 260)

        def P(z, r):
            return (mx + (z - z0) * scale, my - r * scale)

        paths = []
        for e in sk.edges():
            pts = [e.position_at(i / 16) for i in range(17)] if geom.edge_line(e) is None else [e.start_point(), e.end_point()]
            for sign in (1, -1):
                xy = [P(p.Y, sign * p.X) for p in pts]
                d = "M " + " L ".join(f"{x:.2f},{y:.2f}" for x, y in xy)
                inner = all(p.X < self.radius_at(p.Y) - 1e-6 for p in pts) if pts else False
                paths.append((d, inner))
        out = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}" '
               'font-family="Helvetica, Arial, sans-serif" font-size="12">',
               '<rect width="100%" height="100%" fill="#ffffff"/>']
        cx0, cy = P(z0 - 4, 0)
        cx1, _ = P(z1 + 4, 0)
        out.append(f'<line x1="{cx0:.1f}" y1="{cy:.1f}" x2="{cx1:.1f}" y2="{cy:.1f}" stroke="#2f6fde" '
                   'stroke-width="0.8" stroke-dasharray="14 3 3 3"/>')
        for d, inner in paths:
            dash = ' stroke-dasharray="4 3"' if inner else ""
            out.append(f'<path d="{d}" fill="none" stroke="#1d1f24" stroke-width="1.4"{dash}/>')
        # diameters
        for i, step in enumerate(self.diameters()):
            zc = (step["z0"] + step["z1"]) / 2
            x, ytop = P(zc, step["diameter"] / 2)
            _, ybot = P(zc, -step["diameter"] / 2)
            out.append(f'<line x1="{x:.1f}" y1="{ytop:.1f}" x2="{x:.1f}" y2="{ybot:.1f}" stroke="#6c5a8a" '
                       'stroke-width="0.8" marker-start="url(#a)" marker-end="url(#a)"/>')
            out.append(f'<text x="{x + 4:.1f}" y="{ytop - 6 - (i % 2) * 14:.1f}" fill="#6c5a8a">'
                       f'Ø{fmt(step["diameter"])}</text>')
        # overall length
        xa, yb = P(z0, -R)
        xb, _ = P(z1, -R)
        yd = yb + 28
        out.append(f'<line x1="{xa:.1f}" y1="{yd:.1f}" x2="{xb:.1f}" y2="{yd:.1f}" stroke="#1d1f24" stroke-width="0.8"/>')
        for x in (xa, xb):
            out.append(f'<line x1="{x:.1f}" y1="{yb + 6:.1f}" x2="{x:.1f}" y2="{yd + 5:.1f}" stroke="#1d1f24" '
                       'stroke-width="0.6"/>')
        out.append(f'<text x="{(xa + xb) / 2:.1f}" y="{yd + 16:.1f}" text-anchor="middle">{fmt(length)}</text>')
        for g in self.grooves:
            x, y = P(g.z + g.width / 2, (-1 if not g.internal else 1) * g.bottom_diameter / 2)
            out.append(f'<text x="{x:.1f}" y="{y + 16:.1f}" fill="#3d7a6a" font-size="10" text-anchor="middle">'
                       f'groove {fmt(g.width)} x Ø{fmt(g.bottom_diameter)}</text>')
        for t in self.threads:
            x, y = P((t.z0 + t.z1) / 2, t.diameter / 2)
            out.append(f'<text x="{x:.1f}" y="{y - 22:.1f}" fill="#8a6a2e" font-size="11" text-anchor="middle">'
                       f'{t.spec}{" internal" if t.internal else ""}</text>')
        for h in self.cross_holes:
            x, y = P(h.z, 0)
            out.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="{h.diameter / 2 * scale:.1f}" fill="none" '
                       'stroke="#1d1f24" stroke-width="1"/>')
        p: Turned = self.process
        out.append(f'<text x="{mx}" y="28" font-size="15" font-weight="700">{name}</text>')
        out.append(f'<text x="{mx}" y="46" fill="#6b6860">TURNED · {p.material} · Ø{fmt(p.bar_diameter)} bar · '
                   f'length {fmt(length)} mm · axis Z</text>')
        out.insert(2, '<defs><marker id="a" viewBox="0 0 10 10" refX="5" refY="5" markerWidth="5" markerHeight="5" '
                      'orient="auto-start-reverse"><path d="M0,2 L5,5 L0,8" fill="none" stroke="#6c5a8a"/></marker></defs>')
        out.append("</svg>")
        path.write_text("\n".join(out), encoding="utf-8")
        return path

    # -------------------------------------------------------------------- DFM
    def _cyl_faces(self, radius: float) -> list:
        return geom.cylinder_faces(self.part(), radius, (0, 0, 0), (0, 0, 1))

    def _turned_size(self) -> tuple[float, float]:
        z0, z1 = self.z_range
        return 2 * self.max_radius, z1 - z0

    def _vendor_checks(self, maker) -> list[Finding]:
        lim = maker.limits("turned")
        dmax, length = self._turned_size()
        fam = data.family(self.process.material)
        out: list[Finding] = []
        dmin = lim.get("min_diameter")
        if isinstance(dmin, dict):
            dmin = dmin.get("plastic" if fam == "plastic" else "metal")
        if dmin and dmax < float(dmin) - 1e-6:
            out.append(Finding("maker.size", "error",
                               f"Ø{fmt(dmax)} is below {maker.name}'s smallest turned diameter Ø{fmt(float(dmin))}",
                               measured=dmax, limit=float(dmin)))
        if lim.get("min_length") and length < float(lim["min_length"]) - 1e-6:
            out.append(Finding("maker.size", "error",
                               f"the part is {fmt(length)} mm long; {maker.name} turns parts from "
                               f"{fmt(float(lim['min_length']))} mm", measured=length, limit=float(lim["min_length"])))
        if lim.get("max_diameter") and dmax > float(lim["max_diameter"]) + 1e-6:
            out.append(Finding("maker.size", "error", f"Ø{fmt(dmax)} is above {maker.name}'s largest Ø"
                               f"{fmt(float(lim['max_diameter']))}", measured=dmax, limit=float(lim["max_diameter"])))
        if lim.get("max_length") and length > float(lim["max_length"]) + 1e-6:
            out.append(Finding("maker.size", "error", f"{fmt(length)} mm is longer than {maker.name}'s "
                               f"{fmt(float(lim['max_length']))} mm", measured=length, limit=float(lim["max_length"])))
        return out

    def _shop_checks(self, maker) -> list[Finding]:
        out = super()._shop_checks(maker)
        if out:
            return out
        dmax, length = self._turned_size()
        lathes = maker.machines("lathe")
        fit = [m for m in lathes if float(m.get("swing", 1e9)) >= dmax - 1e-6
               and float(m.get("between_centers", 1e9)) >= length - 1e-6]
        if not fit:
            best = max(lathes, key=lambda m: (float(m.get("swing", 0)), float(m.get("between_centers", 0))))
            out.append(Finding("maker.size", "error",
                               f"Ø{fmt(dmax)} x {fmt(length)} mm fits no lathe in your shop ({best.get('name')}: "
                               f"Ø{fmt(float(best.get('swing', 0)))} swing, {fmt(float(best.get('between_centers', 0)))} "
                               "mm between centres)", measured=f"Ø{fmt(dmax)} x {fmt(length)}",
                               limit=f"Ø{fmt(float(best.get('swing', 0)))} x {fmt(float(best.get('between_centers', 0)))}"))
        elif not any(float(m.get("spindle_bore", 1e9)) >= self.process.bar_diameter - 1e-6 for m in fit):
            bore = max(float(m.get("spindle_bore", 0)) for m in fit)
            out.append(Finding("maker.size", "warning",
                               f"the Ø{fmt(self.process.bar_diameter)} bar does not pass the Ø{fmt(bore)} spindle bore; "
                               "cut blanks to length and chuck them", measured=self.process.bar_diameter, limit=bore))
        return out

    def _dfm(self) -> list[Finding]:
        p: Turned = self.process
        lim = data.turning()
        out: list[Finding] = []
        z0, z1 = self.z_range
        length = z1 - z0
        R = self.max_radius
        dmax = 2 * R
        if dmax > p.bar_diameter + lim["bar_tolerance"]:
            out.append(Finding("turned.bar_stock", "error",
                               f"largest diameter Ø{fmt(dmax)} does not fit the Ø{fmt(p.bar_diameter)} bar",
                               measured=dmax, limit=p.bar_diameter, faces=self._cyl_faces(R)))
        if not data.is_stock_bar(p.bar_diameter, p.material):
            bars = lim["bars"]
            up = [b for b in bars if b >= p.bar_diameter]
            out.append(Finding("turned.bar_size", "warning",
                               f"Ø{fmt(p.bar_diameter)} is not a stocked bar size"
                               + (f"; next size up is Ø{fmt(up[0])}" if up else ""),
                               measured=p.bar_diameter, limit=up[0] if up else None))
        if p.max_length is not None and length > p.max_length + 1e-6:
            out.append(Finding("turned.length", "error",
                               f"part is {fmt(length)} mm long; the lathe takes at most {fmt(p.max_length)} mm",
                               measured=length, limit=p.max_length))
        ratio = length / dmax if dmax > 0 else 0
        if ratio > lim["steady_rest_ratio"]:
            out.append(Finding("turned.slenderness", "warning",
                               f"length / diameter {ratio:.1f} needs a steady rest or a sliding-head lathe",
                               measured=round(ratio, 3), limit=lim["steady_rest_ratio"], unit="L/D"))
        elif ratio > lim["tailstock_ratio"]:
            out.append(Finding("turned.slenderness", "warning",
                               f"length / diameter {ratio:.1f}: support the free end with the tailstock",
                               measured=round(ratio, 3), limit=lim["tailstock_ratio"], unit="L/D"))
        for g in self.grooves:
            if g.width < lim["min_groove_width"] - 1e-6:
                faces = geom.plane_faces(self.part(), (0, 0, g.z), (0, 0, 1)) + \
                    geom.plane_faces(self.part(), (0, 0, g.z + g.width), (0, 0, 1)) + \
                    self._cyl_faces(g.bottom_diameter / 2)
                out.append(Finding("turned.groove_width", "error",
                                   f"{'internal ' if g.internal else ''}groove {fmt(g.width)} mm wide is narrower than "
                                   f"the {fmt(lim['min_groove_width'])} mm grooving insert",
                                   measured=g.width, limit=lim["min_groove_width"],
                                   faces=[f for f in faces if self._face_in_z(f, g.z, g.z + g.width)]))
        out += self._internal_access()
        for t in self.threads:
            spec = data.thread(t.spec)
            if spec is None:
                out.append(Finding("turned.thread", "error", f"unknown thread {t.spec}", measured=t.spec, unit=""))
                continue
            want = spec["tap_drill"] if t.internal else spec["major"]
            if abs(t.diameter - want) > lim["thread_tolerance"]:
                out.append(Finding("turned.thread", "error",
                                   f"{spec['name']} {'internal' if t.internal else 'external'} thread needs "
                                   f"Ø{fmt(want)}; the {'bore' if t.internal else 'diameter'} there is Ø{fmt(t.diameter)}",
                                   measured=t.diameter, limit=want, faces=self._cyl_faces(t.diameter / 2)))
        return out

    @staticmethod
    def _face_in_z(f, za: float, zb: float) -> bool:
        p = geom.inside_point(f)
        return p is not None and za - 1e-6 <= p.point[2] <= zb + 1e-6

    def _internal_access(self) -> list[Finding]:
        sk = self._need()
        z0, z1 = self.z_range
        R = self.max_radius
        box = _rect(0, R + 1, z0, z1)
        try:
            voids = box - sk
        except Exception:
            return []
        out = []
        for face in voids.faces():
            bb = face.bounding_box()
            if bb.max.X > R + 0.5:
                continue  # open to the outside: an external step or groove
            if bb.max.X - bb.min.X < 1e-4 or bb.max.Y - bb.min.Y < 1e-4:
                continue
            at_start = bb.min.Y <= z0 + 1e-6
            at_end = bb.max.Y >= z1 - 1e-6
            faces = [f for f in geom.faces(self.part())
                     if (geom.inside_point(f) is not None
                         and bb.min.Y - 1e-6 <= geom.inside_point(f).point[2] <= bb.max.Y + 1e-6
                         and math.hypot(*geom.inside_point(f).point[:2]) <= bb.max.X + 1e-6
                         and math.hypot(*geom.inside_point(f).point[:2]) >= bb.min.X - 1e-6)]
            if not (at_start or at_end):
                out.append(Finding("turned.internal_access", "error",
                                   f"enclosed cavity between z {fmt(bb.min.Y)} and {fmt(bb.max.Y)} does not open to "
                                   "either end; a lathe tool cannot reach it", measured="enclosed", unit="",
                                   faces=faces))
                continue
            undercut = None
            for start, sign in ((bb.min.Y, 1), (bb.max.Y, -1)):
                if (sign == 1 and not at_start) or (sign == -1 and not at_end):
                    continue
                throat = math.inf
                n = 40
                worst = None
                for i in range(n + 1):
                    z = start + sign * (bb.max.Y - bb.min.Y) * i / n
                    segs = self.slices(z, face)
                    if not segs:
                        continue
                    r = max(b for _, b in segs)
                    if r > throat + 1e-3:
                        worst = (z, r, throat)
                    throat = min(throat, r)
                if worst is None:
                    undercut = None
                    break
                undercut = worst
            if undercut:
                z, r, throat = undercut
                out.append(Finding("turned.internal_access", "warning",
                                   f"internal undercut Ø{fmt(2 * r)} at z {fmt(z)} sits behind a Ø{fmt(2 * throat)} bore; "
                                   "it needs an internal grooving tool", measured=2 * r, limit=2 * throat,
                                   faces=faces))
        return out

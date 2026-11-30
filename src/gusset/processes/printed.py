"""Printed builder: a free solid plus its build orientation and print settings.

The geometry is any build123d solid. The builder adds what printing needs: the build
direction (the part's own vector that points up on the printer), whether supports are
allowed, the printer (its build volume) and the nozzle. DFM runs in the print frame; the
3MF/STL exports are written in print orientation, sitting on the bed.
"""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any

from build123d import Location, Plane

from ..provenance import Printed
from . import data, geom
from .base import BuilderError, Finding, ProcessBuilder, as_part, fmt

DIRECTIONS = {"+Z": (0, 0, 1), "-Z": (0, 0, -1), "+X": (1, 0, 0), "-X": (-1, 0, 0), "+Y": (0, 1, 0), "-Y": (0, -1, 0)}


class PrintedBuilder(ProcessBuilder):
    """Builder for ``Printed`` parts. Create it with ``PART.builder()``::

        p = PART.builder()
        p.solid(knob)                         # any build123d solid
        p.orient("+Z")                        # build direction in the part's coordinates
        p.settings(supports=False, printer="generic_fdm")
        result = p.part()
    """

    process_cls = Printed
    name = "printed"
    export_kinds = ("3mf", "stl", "step")

    def __init__(self, part):
        super().__init__(part)
        self.limits = data.printing(self.process.technology)
        self._solid = None
        self.up: tuple[float, float, float] = (0.0, 0.0, 1.0)
        self.supports = False
        self.printer_id = self.limits["printer"]
        self.nozzle = 0.4
        self._apply_maker()

    def _maker_printers(self) -> list[dict[str, Any]]:
        m = self.maker
        if m is None:
            return []
        from ..makers.base import MakerError

        try:
            return m.printers()
        except MakerError:
            return []

    def _apply_maker(self) -> None:
        """A maker prints on its own printers: the default printer is its printer for the technology,
        and a vendor's wall minimum for the technology replaces Gusset's."""
        m = self.maker
        if m is None:
            return
        tech = self.process.technology
        mine = [pr for pr in self._maker_printers() if pr.get("technology") == tech]
        if mine:
            self.printer_id = mine[0]["id"]
        if m.kind != "homegrown":
            wall = m.technologies().get(tech, {}).get("min_wall")
            if wall:
                self.limits["min_wall"] = float(wall)

    def _printer(self) -> dict[str, Any] | None:
        for pr in self._maker_printers():
            if pr["id"] == self.printer_id:
                return pr
        return data.printer(self.printer_id)

    def _maker_materials(self) -> list[str] | None:
        m = self.maker
        if m is None or m.kind == "homegrown":
            return None
        tech = m.technologies().get(self.process.technology)
        return list(tech["materials"]) if tech and tech.get("materials") is not None else None

    def _vendor_checks(self, maker) -> list[Finding]:
        tech = self.process.technology
        out: list[Finding] = []
        if tech not in maker.technologies():
            return [Finding("maker.capability", "error",
                            f"{maker.name} does not print {tech}; it prints {', '.join(maker.technologies()) or 'nothing'}",
                            measured=tech, unit="")]
        if not any(pr["id"] == self.printer_id for pr in self._maker_printers()):
            out.append(Finding("maker.capability", "error",
                               f"printer {self.printer_id!r} is not {maker.name}'s; it prints on its own machines "
                               "(leave settings(printer=...) out)", measured=self.printer_id, unit=""))
        out += self._envelope_findings(maker, self._bbox_size(), None, maker.limits("printed").get("min_size"))
        return out

    def _shop_checks(self, maker) -> list[Finding]:
        out = super()._shop_checks(maker)
        if out:
            return out
        tech = self.process.technology
        mine = [pr for pr in self._maker_printers() if pr.get("technology") == tech]
        if not mine:
            have = sorted({pr.get("technology", "?") for pr in self._maker_printers()})
            return [Finding("maker.capability", "error",
                            f"your Homegrown shop has no {tech} printer (it has {', '.join(have)})",
                            measured=tech, unit="")]
        if not any(pr["id"] == self.printer_id for pr in self._maker_printers()):
            out.append(Finding("maker.capability", "error",
                               f"printer {self.printer_id!r} is not in your shop; shop printers: "
                               f"{', '.join(pr['id'] for pr in mine)}", measured=self.printer_id, unit=""))
        return out

    def solid(self, shape) -> PrintedBuilder:
        """The part's geometry (a build123d Part, Solid or BuildPart)."""
        if hasattr(shape, "part") and not hasattr(shape, "wrapped"):
            shape = shape.part
        if not hasattr(shape, "wrapped") or not shape.solids():
            raise BuilderError("solid() needs a build123d solid (a Part, Solid or BuildPart)")
        self._solid = as_part(shape)
        self._changed()
        return self

    def orient(self, build_direction="+Z") -> PrintedBuilder:
        """The part's direction that points up on the printer ("+Z", "-X", ... or a vector)."""
        if isinstance(build_direction, str):
            key = build_direction.strip().upper()
            if key not in DIRECTIONS:
                raise BuilderError(f"orient(): use one of {', '.join(DIRECTIONS)} or a vector")
            v = DIRECTIONS[key]
        else:
            v = geom.vec(build_direction)
        u = geom.unit(tuple(float(c) for c in v))
        if geom.norm(u) < 0.5:
            raise BuilderError("orient(): the build direction must be a non-zero vector")
        self.up = u
        self._changed()
        return self

    def settings(self, supports: bool | None = None, printer: str | None = None,
                 nozzle: float | None = None) -> PrintedBuilder:
        """Print settings: supports allowed, printer (printing.toml), nozzle diameter."""
        if supports is not None:
            self.supports = bool(supports)
        if printer is not None:
            mine = [pr["id"] for pr in self._maker_printers()]
            if printer not in mine and data.printer(printer) is None:
                raise BuilderError(f"settings(): unknown printer {printer!r}; known: "
                                   f"{', '.join(mine + data.printers())}")
            self.printer_id = printer
        if nozzle is not None:
            if nozzle <= 0:
                raise BuilderError("settings(): nozzle must be positive")
            self.nozzle = float(nozzle)
        self._changed()
        return self

    def _build(self):
        if self._solid is None:
            raise BuilderError("the printed part has no geometry; call p.solid(shape)")
        return self._solid

    # -------------------------------------------------------- print frame
    def print_location(self) -> Location:
        """Part coordinates -> printer coordinates (build direction up, sitting on the bed, centred)."""
        to_print = self._frame()
        moved = to_print * self.part()
        bb = moved.bounding_box(optimal=True)
        shift = Location((-(bb.min.X + bb.max.X) / 2, -(bb.min.Y + bb.max.Y) / 2, -bb.min.Z))
        return shift * to_print

    def _frame(self) -> Location:
        up = self.up
        x = geom.unit(geom.cross((0, 1, 0), up)) if abs(up[1]) < 0.99 else (1.0, 0.0, 0.0)
        return Location(Plane(origin=(0, 0, 0), x_dir=x, z_dir=up)).inverse()

    def _bed_height(self) -> float:
        """Lowest point of the part along the build direction (in part coordinates)."""
        return (self._frame() * self.part()).bounding_box(optimal=True).min.Z

    def printed_shape(self):
        return self.print_location() * self.part()

    def summary(self) -> dict[str, Any]:
        bb = self.printed_shape().bounding_box()
        printer = self._printer() or {}
        return {
            "technology": self.process.technology,
            "build_direction": [round(c, 6) for c in self.up],
            "supports": self.supports,
            "printer": printer.get("name", self.printer_id),
            "build_volume": printer.get("volume"),
            "print_size": [round(bb.size.X, 3), round(bb.size.Y, 3), round(bb.size.Z, 3)],
            "layer_height": self.process.layer_height,
            "infill": self.process.infill,
            "nozzle": self.nozzle,
        }

    def _export(self, kind: str, out_dir: Path, name: str) -> list[Path]:
        if kind == "step":
            return self._export_step(out_dir, name)
        shape = self.printed_shape()
        if kind == "stl":
            from build123d import export_stl

            path = out_dir / f"{name}.stl"
            export_stl(shape, str(path))
            return [path]
        if kind == "3mf":
            from build123d import Mesher

            path = out_dir / f"{name}.3mf"
            mesher = Mesher()
            mesher.add_shape(shape, part_number=name)
            mesher.add_meta_data("gusset", "build_direction", ",".join(fmt(c) for c in self.up), "xs:string", True)
            mesher.write(str(path))
            return [path]
        raise BuilderError(f"unknown export {kind!r}")

    # ---------------------------------------------------------------- DFM
    def _dfm(self) -> list[Finding]:
        shape = self.part()
        lim = self.limits
        up = self.up
        out: list[Finding] = []
        # height along the build direction; faces on the bed are not overhangs
        bed = self._bed_height()
        faces = geom.faces(shape)
        max_angle = lim["max_overhang"]
        overhang, roofs = [], []
        worst = 0.0
        holes_v, holes_h = [], []
        for f in faces:
            pts = geom.sample(f, 5)
            if not pts:
                continue
            cyl = geom.cylinder(f)
            if cyl is not None:
                r, p, a = cyl
                fp = pts[0]
                radial = geom.sub(fp.point, p)
                radial = geom.sub(radial, geom.mul(a, geom.dot(radial, a)))
                concave = geom.dot(radial, fp.normal) < 0
                if concave:
                    if abs(abs(geom.dot(a, up)) - 1) < 1e-6:
                        holes_v.append((f, 2 * r))
                    elif abs(geom.dot(a, up)) < 1e-6:
                        holes_h.append((f, 2 * r))
            plane_n = geom.plane_normal(f)
            if plane_n is not None and geom.dot(plane_n, up) < -1 + 1e-6:
                h = geom.dot(pts[0].point, up)
                if h > bed + 1e-6:
                    roofs.append(f)
                continue
            steepest = 0.0
            for fp in pts:
                if geom.dot(fp.point, up) <= bed + 1e-6:
                    continue
                down = -geom.dot(fp.normal, up)
                if down <= 0:
                    continue
                angle = math.degrees(math.asin(max(-1.0, min(1.0, down))))
                steepest = max(steepest, angle)
            if steepest > max_angle + 1e-6:
                if cyl is not None and any(f.IsSame(g) for g, d in holes_h if d <= lim["horizontal_hole_max"] + 1e-6):
                    continue  # small horizontal holes bridge their own roof
                overhang.append(f)
                worst = max(worst, steepest)
        if overhang:
            if self.supports:
                out.append(Finding("printed.overhang", "info",
                                   f"{len(overhang)} face(s) overhang more than {fmt(max_angle)}°; they print on supports",
                                   measured=round(worst, 2), limit=max_angle, unit="deg", faces=overhang))
            else:
                out.append(Finding("printed.overhang", "error",
                                   f"{len(overhang)} face(s) overhang up to {worst:.0f}° from the build direction; "
                                   f"{self.process.technology} needs support beyond {fmt(max_angle)}° (enable supports, "
                                   "chamfer the overhang to 45° or re-orient)",
                                   measured=round(worst, 2), limit=max_angle, unit="deg", faces=overhang))

        # bridges: horizontal roofs
        long_spans = []
        longest = 0.0
        for f in roofs:
            span = self._span(f)
            if span > lim["max_bridge"] + 1e-6:
                long_spans.append(f)
                longest = max(longest, span)
        if long_spans:
            sev = "info" if self.supports else "error"
            out.append(Finding("printed.bridge", sev,
                               f"{len(long_spans)} horizontal roof(s) span {fmt(round(longest, 2))} mm; "
                               f"{self.process.technology} bridges at most {fmt(lim['max_bridge'])} mm"
                               + (" (printed on supports)" if self.supports else " without support"),
                               measured=round(longest, 3), limit=lim["max_bridge"], faces=long_spans))

        # walls
        min_wall = lim["min_wall"]
        thin, thinnest = [], math.inf
        for f in faces:
            for fp in geom.sample(f, 3):
                thk = geom.thickness_at(shape, fp)
                if thk < min_wall - 1e-6:
                    thin.append(f)
                    thinnest = min(thinnest, thk)
        if thin:
            out.append(Finding("printed.min_wall", "error",
                               f"wall {fmt(round(thinnest, 3))} mm thick is below the {fmt(min_wall)} mm minimum for "
                               f"{self.process.technology}", measured=round(thinnest, 4), limit=min_wall,
                               faces=geom.unique(thin)))

        # build volume
        printer = self._printer() or {"volume": [0, 0, 0], "name": self.printer_id}
        size = self.summary()["print_size"]
        vol = printer["volume"]
        fits = all(s <= v + 1e-6 for s, v in zip(size, vol, strict=True))
        fits_rotated = size[0] <= vol[1] + 1e-6 and size[1] <= vol[0] + 1e-6 and size[2] <= vol[2] + 1e-6
        if not (fits or fits_rotated):
            out.append(Finding("printed.build_volume", "error",
                               f"{' x '.join(fmt(s) for s in size)} mm in print orientation does not fit the "
                               f"{printer['name']} build volume", measured=" x ".join(fmt(s) for s in size),
                               limit=" x ".join(fmt(v) for v in vol)))

        # holes
        if holes_v or holes_h:
            off = lim["vertical_hole_offset"]
            bits = []
            if holes_v:
                ds = sorted({round(d, 3) for _, d in holes_v})
                bits.append(f"{len(holes_v)} vertical hole(s) (Ø{', Ø'.join(fmt(d) for d in ds)}) print about "
                            f"{fmt(off)} mm undersize; model them +{fmt(off)} mm or ream")
            if holes_h:
                bits.append(f"{len(holes_h)} horizontal hole(s) print slightly oval; use a teardrop or drill to size")
            out.append(Finding("printed.hole_compensation", "info", "; ".join(bits),
                               faces=[f for f, _ in holes_v + holes_h]))
        return out

    def _span(self, face) -> float:
        """Smallest width of a horizontal face, over directions in the print plane (calipers)."""
        up = self.up
        x = geom.unit(geom.cross((0, 1, 0), up)) if abs(up[1]) < 0.99 else (1.0, 0.0, 0.0)
        y = geom.cross(up, x)
        pts = []
        from build123d import Face

        f = Face(face)
        for e in f.edges():
            for i in range(13):
                p = e.position_at(i / 12)
                pts.append((geom.dot((p.X, p.Y, p.Z), x), geom.dot((p.X, p.Y, p.Z), y)))
        best = math.inf
        for k in range(36):
            a = math.pi * k / 36
            d = (math.cos(a), math.sin(a))
            proj = [p[0] * d[0] + p[1] * d[1] for p in pts]
            best = min(best, max(proj) - min(proj))
        return best

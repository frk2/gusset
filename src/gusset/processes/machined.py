"""Machined builder: a stock block minus operations from named setups.

The stock is a block centred on X and Y with its bottom on Z = 0. A *setup* is one way the
part is held, named after the direction the tool approaches from ("+Z" = from above).
Each setup has a work plane on the stock face that the tool sees: x/y in that plane, depth
going into the material. Operations (face, pocket, profile, bore, drill, tap, chamfer,
fillet, cut) remove material and are recorded with their setup, so DFM can check tool
reach, corner radii, walls, floors, depth ratios and taps.
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from build123d import Face, Location, Plane, Pos, Rectangle, Sketch, Solid, extrude, fillet
from build123d import Vector as V

from ..provenance import Machined
from . import data, geom
from .base import BuilderError, Finding, ProcessBuilder, as_part, fmt

APPROACHES: dict[str, tuple[tuple[float, float, float], tuple[float, float, float]]] = {
    "+Z": ((0, 0, 1), (1, 0, 0)),
    "-Z": ((0, 0, -1), (1, 0, 0)),
    "+X": ((1, 0, 0), (0, 1, 0)),
    "-X": ((-1, 0, 0), (0, -1, 0)),
    "+Y": ((0, 1, 0), (-1, 0, 0)),
    "-Y": ((0, -1, 0), (1, 0, 0)),
}
ALIASES = {"top": "+Z", "bottom": "-Z", "right": "+X", "left": "-X", "back": "+Y", "front": "-Y"}
OVER = 1.0  # removal volumes start this far outside the stock so cuts are clean


@dataclass
class Operation:
    kind: str  # face | pocket | profile | bore | drill | tap | chamfer | fillet | cut
    setup: Setup
    points: list[tuple[float, float]] = field(default_factory=list)
    depth: float = 0.0
    from_depth: float = 0.0
    diameter: float | None = None
    corner_radius: float | None = None
    through: bool = False
    thread: str | None = None
    drill_depth: float | None = None
    drill_diameter: float | None = None
    size: float | None = None
    note: str = ""

    def tool_diameter(self, builder: MachinedBuilder) -> float | None:
        mills = data.endmills(builder.process.min_tool_diameter)
        if self.kind in ("pocket", "profile", "face"):
            if self.kind == "face" or self.corner_radius is None:
                return max(mills) if self.kind == "face" and mills else builder.process.min_tool_diameter
            fits = [d for d in mills if d / 2 <= self.corner_radius + 1e-9]
            return max(fits) if fits else builder.process.min_tool_diameter
        if self.kind == "bore":
            fits = [d for d in mills if d <= (self.diameter or 0) + 1e-9]
            return max(fits) if fits else None
        if self.kind in ("drill", "tap"):
            return self.drill_diameter or self.diameter
        return None

    def describe(self) -> str:
        at = ", ".join(f"({fmt(x)}, {fmt(y)})" for x, y in self.points)
        bits = {
            "face": f"face {fmt(self.depth)} mm",
            "pocket": f"pocket {fmt(self.depth)} deep, corner r{fmt(self.corner_radius or 0)}",
            "profile": f"profile {'through' if self.through else fmt(self.depth) + ' deep'}, "
                       f"corner r{fmt(self.corner_radius or 0)}",
            "bore": f"bore Ø{fmt(self.diameter or 0)} x {'through' if self.through else fmt(self.depth)}",
            "drill": f"drill Ø{fmt(self.diameter or 0)} x {'through' if self.through else fmt(self.depth)}",
            "tap": f"tap {self.thread} x {fmt(self.depth)} (drill Ø{fmt(self.drill_diameter or 0)} x "
                   f"{'through' if self.through else fmt(self.drill_depth or 0)})",
            "chamfer": f"chamfer {fmt(self.size or 0)} on {self.note}",
            "fillet": f"edge fillet r{fmt(self.size or 0)} on {self.note}",
            "cut": f"custom cut {self.note}".strip(),
        }[self.kind]
        if self.from_depth:
            bits += f", from {fmt(self.from_depth)} below the face"
        return bits + (f" at {at}" if at else "")


class Setup:
    """One fixturing of the part: the tool approaches along ``-axis`` from the ``axis`` side."""

    def __init__(self, builder: MachinedBuilder, name: str, approach):
        self.builder = builder
        self.name = name
        if isinstance(approach, str):
            key = ALIASES.get(approach.strip().lower(), approach.strip().upper())
            if key not in APPROACHES:
                raise BuilderError(f"setup approach must be one of {', '.join(APPROACHES)} (or top/bottom/left/right/"
                                   f"front/back), got {approach!r}")
            z, x = APPROACHES[key]
            self.label = key
        else:
            z = geom.unit(geom.vec(approach))
            x = geom.unit(geom.cross((0, 0, 1), z)) if abs(z[2]) < 0.99 else (1.0, 0.0, 0.0)
            self.label = "(" + ", ".join(fmt(c) for c in z) + ")"
        self.axis = geom.unit(tuple(float(c) for c in z))
        bb = builder.stock_box
        c = ((bb[0][0] + bb[1][0]) / 2, (bb[0][1] + bb[1][1]) / 2, (bb[0][2] + bb[1][2]) / 2)
        # the work plane sits on the stock face the tool sees
        half = max(abs(self.axis[i]) * (bb[1][i] - bb[0][i]) / 2 for i in range(3))
        origin = geom.add(c, geom.mul(self.axis, half))
        self.plane = Plane(origin=origin, x_dir=x, z_dir=self.axis)
        self.extent = 2 * half  # stock thickness along the axis
        self.ops: list[Operation] = []

    def __repr__(self) -> str:
        return f"<setup {self.name} {self.label}>"

    # ------------------------------------------------------------- helpers
    def _pts(self, at) -> list[tuple[float, float]]:
        pts = list(at)
        if pts and isinstance(pts[0], (int, float)):
            pts = [pts]
        return [(float(p[0]), float(p[1])) for p in pts]

    def _prism(self, sketch: Sketch, top: float, bottom: float):
        """Extrude a work-plane sketch between depths ``top`` and ``bottom`` (both >= 0, into the part)."""
        loc = Location(self.plane) * Pos(0, 0, -bottom)
        return loc * extrude(sketch, bottom - top, dir=(0, 0, 1))

    def _add(self, op: Operation, removal) -> Setup:
        self.ops.append(op)
        self.builder._remove(removal, op)
        return self

    def _sketch(self, profile, where: str) -> Sketch:
        if isinstance(profile, Sketch):
            return profile
        if isinstance(profile, Face):
            return Sketch(profile.wrapped)
        if hasattr(profile, "sketch"):
            return profile.sketch
        raise BuilderError(f"{where} needs a 2D profile in the setup's work plane (e.g. Rectangle(20, 10))")

    def _round(self, sketch: Sketch, radius: float, where: str) -> Sketch:
        if radius <= 0:
            return sketch
        corners = _corners(sketch)
        if not corners:
            return sketch
        try:
            return fillet(corners, radius)
        except Exception as exc:  # build123d raises several types for impossible fillets
            raise BuilderError(f"{where}: corner_radius {fmt(radius)} does not fit the profile ({exc})") from exc

    # ---------------------------------------------------------- operations
    def face(self, depth: float) -> Setup:
        """Face the whole stock face down by ``depth``. Later operations in this setup measure
        their depth from the faced surface."""
        bb = self.builder._plane_bounds(self)
        sk = _rect_sketch(bb)
        self._add(Operation("face", self, depth=float(depth)), self._prism(sk, -OVER, float(depth)))
        # later depths in this setup are measured from the faced surface
        self.plane = self.plane.offset(-float(depth))
        self.extent -= float(depth)
        return self

    def pocket(self, profile, depth: float, at=(0.0, 0.0), corner_radius: float | None = None,
               from_depth: float = 0.0) -> Setup:
        """Remove the inside of a 2D profile to ``depth`` below the work plane (or below ``from_depth``).

        Its corners are rounded to ``corner_radius`` (default: the smallest tool's radius).
        """
        r = self.builder.tool_radius if corner_radius is None else float(corner_radius)
        sk = self._round(self._sketch(profile, "pocket()"), r, "pocket()")
        removal = None
        pts = self._pts(at)
        for x, y in pts:
            part = self._prism(Pos(x, y) * sk, from_depth - (OVER if from_depth == 0 else 0), from_depth + depth)
            removal = part if removal is None else removal + part
        op = Operation("pocket", self, points=pts, depth=float(depth), from_depth=float(from_depth), corner_radius=r)
        return self._add(op, removal)

    def profile(self, profile, depth: float | None = None, at=(0.0, 0.0), corner_radius: float | None = None,
                from_depth: float = 0.0) -> Setup:
        """Cut around the outside of a 2D profile: everything outside it goes, to ``depth``
        (default through the stock)."""
        r = self.builder.tool_radius if corner_radius is None else float(corner_radius)
        sk = Pos(*self._pts(at)[0]) * self._round(self._sketch(profile, "profile()"), r, "profile()")
        through = depth is None
        d = self.extent + OVER if through else float(depth)
        outer = _rect_sketch(self.builder._plane_bounds(self, margin=5.0))
        removal = self._prism(outer - sk, from_depth - (OVER if from_depth == 0 else 0), from_depth + d)
        op = Operation("profile", self, points=self._pts(at), depth=d, from_depth=float(from_depth),
                       corner_radius=r, through=through)
        return self._add(op, removal)

    def _holes(self, diameter: float, depth: float, pts, tip: bool, from_depth: float = 0.0):
        removal = None
        for x, y in pts:
            cyl = self._prism(Pos(x, y) * _circle(diameter / 2), from_depth - OVER, from_depth + depth)
            if tip:
                h = (diameter / 2) / math.tan(math.radians(59))
                p = Plane(origin=self.plane.from_local_coords((x, y, -(from_depth + depth))),
                          x_dir=self.plane.x_dir, z_dir=-self.plane.z_dir)
                cyl = cyl + Solid.make_cone(diameter / 2, 0.0, h, p)
            removal = cyl if removal is None else removal + cyl
        return removal

    def _axes(self, pts) -> list:
        into = [-c for c in self.axis]
        return [[list(tuple(self.plane.from_local_coords((x, y, 0)))), into] for x, y in pts]

    def bore(self, diameter: float, depth: float | None = None, at=(0.0, 0.0), through: bool = False,
             from_depth: float = 0.0, *, tol: str | None = None, finish: str | None = None,
             by: str | None = None) -> Setup:
        """A flat-bottomed round hole milled with an end mill (or bored). ``tol="H7"`` asks the maker to hold
        that class (its standard tolerance or a tighter option it offers, perhaps for extra cost).
        ``finish="ream"`` or ``"bore"`` mills it under size and finishes it to ``tol`` (default H7) as a second
        operation by ``by`` (default: the maker if it does that, else Homegrown): a bearing's or bushing's seat."""
        through = through or depth is None
        d = self.extent + OVER if through else float(depth)
        pts = self._pts(at)
        if finish is not None:
            from ..fits import pilot

            cls = tol or "H7"
            self.builder.add_second_op(finish, float(diameter), cls, by=by, count=len(pts),
                                       before=pilot(float(diameter)), depth=None if through else d,
                                       axes=self._axes(pts),
                                       feature=f"Ø{float(diameter):g} {cls} {finish.rstrip('e')}ed seat in {self.name}",
                                       after="milled")
        elif tol is not None:
            self.builder.add_toleranced("milled", float(diameter), tol, count=len(pts), axes=self._axes(pts),
                                        feature=f"Ø{float(diameter):g} bore in {self.name}")
        removal = self._holes(float(diameter), d, pts, tip=False, from_depth=from_depth)
        return self._add(Operation("bore", self, points=pts, depth=d, diameter=float(diameter), through=through,
                                   from_depth=float(from_depth)), removal)

    def drill(self, diameter: float, depth: float | None = None, at=(0.0, 0.0), through: bool = False, *,
              tol: str | None = None) -> Setup:
        """Twist-drilled holes; blind holes get a 118° point. ``depth`` is the full-diameter depth. ``tol="H7"``
        asks the maker to hold that class."""
        through = through or depth is None
        d = self.extent + OVER if through else float(depth)
        pts = self._pts(at)
        if tol is not None:
            self.builder.add_toleranced("drilled", float(diameter), tol, count=len(pts), axes=self._axes(pts),
                                        feature=f"Ø{float(diameter):g} hole in {self.name}")
        removal = self._holes(float(diameter), d, pts, tip=not through)
        return self._add(Operation("drill", self, points=pts, depth=d, diameter=float(diameter), through=through,
                                   drill_diameter=float(diameter)), removal)

    def ream(self, diameter: float, tol: str = "H7", depth: float | None = None, at=(0.0, 0.0),
             through: bool = False, *, by: str | None = None) -> Setup:
        """Drill a pilot and ream it to ``diameter`` ``tol`` (an ISO 286 hole class): the hole a pin, bushing or
        bearing presses into. The ream is a second operation by ``by`` (default: the maker if it reams, else
        Homegrown); the pilot leaves the reamer's allowance (data/fits.toml)."""
        from ..fits import pilot

        through = through or depth is None
        d = self.extent + OVER if through else float(depth)
        pts = self._pts(at)
        before = pilot(float(diameter))
        self.builder.add_second_op("ream", float(diameter), tol, by=by, count=len(pts), before=before,
                                   depth=None if through else d, axes=self._axes(pts),
                                   feature=f"Ø{float(diameter):g} {tol} reamed hole in {self.name}", after="drilled")
        removal = self._holes(float(diameter), d, pts, tip=not through)
        return self._add(Operation("drill", self, points=pts, depth=d, diameter=float(diameter), through=through,
                                   drill_diameter=before), removal)

    def tap(self, thread: str, depth: float, at=(0.0, 0.0), through: bool = False,
            drill_depth: float | None = None, drill_diameter: float | None = None) -> Setup:
        """A tapped hole: ``thread`` like "M5", full thread ``depth``. Drills the tap drill from
        threads.toml (or ``drill_diameter``) to ``drill_depth`` (default thread depth + 4 pitches)."""
        spec = data.thread(thread)
        dd = float(drill_diameter) if drill_diameter is not None else (spec["tap_drill"] if spec else None)
        if dd is None:
            raise BuilderError(f"tap(): unknown thread {thread!r}; give drill_diameter= or use one of "
                               f"{', '.join(data.load('threads'))}")
        pitch = spec["pitch"] if spec else 1.0
        if through:
            ddepth = self.extent + OVER
        else:
            ddepth = float(drill_depth) if drill_depth is not None else float(depth) + 4 * pitch
        pts = self._pts(at)
        removal = self._holes(dd, ddepth, pts, tip=not through)
        op = Operation("tap", self, points=pts, depth=float(depth), diameter=spec["major"] if spec else None,
                       through=through, thread=spec["name"] if spec else thread, drill_depth=ddepth, drill_diameter=dd)
        return self._add(op, removal)

    def chamfer(self, edges, size: float, note: str = "edges") -> Setup:
        """Chamfer edges of the current part (select them from ``m.part().edges()``)."""
        edges = list(edges) if not hasattr(edges, "wrapped") else [edges]
        if not edges:
            raise BuilderError("chamfer(): no edges given")
        op = Operation("chamfer", self, size=float(size), note=f"{len(edges)} {note}")
        self.ops.append(op)
        self.builder._edge_op(op, edges)
        return self

    def fillet(self, edges, radius: float, note: str = "edges") -> Setup:
        """Round edges of the current part (an edge fillet / corner-rounding tool)."""
        edges = list(edges) if not hasattr(edges, "wrapped") else [edges]
        if not edges:
            raise BuilderError("fillet(): no edges given")
        op = Operation("fillet", self, size=float(radius), note=f"{len(edges)} {note}")
        self.ops.append(op)
        self.builder._edge_op(op, edges)
        return self

    def cut(self, shape, note: str = "") -> Setup:
        """Remove an arbitrary solid (a special cutter such as a T-slot or dovetail) in this setup.
        DFM checks that its faces are reachable from a declared setup."""
        if not hasattr(shape, "wrapped"):
            raise BuilderError("cut() needs a build123d solid")
        return self._add(Operation("cut", self, note=note), shape)


def _corners(sketch: Sketch) -> list:
    """Vertices of a 2D profile where two edges meet at an angle (tangent joins are skipped)."""
    out = []
    edges = sketch.edges()
    for v in sketch.vertices():
        p = V(v.X, v.Y, v.Z)
        touching = [e for e in edges if (e.start_point() - p).length < 1e-6 or (e.end_point() - p).length < 1e-6]
        if len(touching) != 2:
            continue
        dirs = []
        for e in touching:
            at_start = (e.start_point() - p).length < 1e-6
            t = e.tangent_at(0.0 if at_start else 1.0)
            dirs.append(t if at_start else -t)
        if abs(dirs[0].dot(dirs[1]) + 1) > 1e-4:  # not a smooth continuation
            out.append(v)
    return out


def _circle(r: float):
    from build123d import Circle

    return Circle(r)


def _rect_sketch(bounds) -> Sketch:
    (x0, y0), (x1, y1) = bounds
    return Pos((x0 + x1) / 2, (y0 + y1) / 2) * Rectangle(x1 - x0, y1 - y0)


class MachinedBuilder(ProcessBuilder):
    """Builder for ``Machined`` parts. Create it with ``PART.builder()``::

        m = PART.builder()
        m.stock()                       # Machined(stock=(x, y, z)), or m.stock((x, y, z))
        top = m.setup("top", "+Z")
        top.pocket(Rectangle(30, 20), depth=5)
        top.drill(5.5, through=True, at=[(-30, -20), (30, 20)])
        result = m.part()
    """

    process_cls = Machined
    name = "machined"
    export_kinds = ("step", "setup_sheet")

    def __init__(self, part):
        super().__init__(part)
        self.limits = data.machining_limits(self.process.material)
        self._apply_maker_limits()
        self.tool_radius = self.process.min_tool_diameter / 2
        self.stock_box: tuple[tuple[float, float, float], tuple[float, float, float]] | None = None
        self._solid = None
        self.setups: list[Setup] = []
        self.ops: list[Operation] = []

    # --------------------------------------------------------------- stock
    def stock(self, size=None) -> MachinedBuilder:
        """The stock block (x, y, z), centred on X/Y with its bottom on Z = 0."""
        if self.stock_box is not None:
            raise BuilderError("stock() can be called once")
        declared = self.process.stock
        if size is None:
            if declared is None:
                raise BuilderError("stock(): give the size, stock((x, y, z)), or declare Machined(stock=(x, y, z))")
            size = declared
        size = tuple(float(v) for v in size)
        if len(size) != 3 or min(size) <= 0:
            raise BuilderError("stock(): size must be three positive numbers (x, y, z)")
        if declared is not None and any(abs(a - b) > 1e-6 for a, b in zip(size, declared, strict=True)):
            raise BuilderError(f"stock(): {size} differs from the declared Machined(stock={tuple(declared)})")
        x, y, z = size
        self.stock_box = ((-x / 2, -y / 2, 0.0), (x / 2, y / 2, z))
        self._solid = Solid.make_box(x, y, z, Plane.XY.offset(0)).moved(Location((-x / 2, -y / 2, 0)))
        self._changed()
        return self

    def setup(self, name: str, approach="+Z") -> Setup:
        """Declare a setup; ``approach`` is the side the tool comes from ("+Z", "-Z", "+X", ... or a vector)."""
        if self.stock_box is None:
            self.stock()
        if any(s.name == name for s in self.setups):
            raise BuilderError(f"setup {name!r} already exists")
        s = Setup(self, name, approach)
        self.setups.append(s)
        return s

    def _plane_bounds(self, setup: Setup, margin: float = 0.0):
        lo, hi = self.stock_box
        xs, ys = [], []
        for cx in (lo[0], hi[0]):
            for cy in (lo[1], hi[1]):
                for cz in (lo[2], hi[2]):
                    p = setup.plane.to_local_coords(V(cx, cy, cz))
                    xs.append(p.X)
                    ys.append(p.Y)
        return ((min(xs) - margin - OVER, min(ys) - margin - OVER), (max(xs) + margin + OVER, max(ys) + margin + OVER))

    def _remove(self, removal, op: Operation) -> None:
        if self._solid is None:
            raise BuilderError("call stock() before operations")
        try:
            result = self._solid.cut(removal)
        except Exception as exc:
            raise BuilderError(f"{op.kind}: the cut failed ({exc})") from exc
        solids = result.solids()
        if not solids:
            raise BuilderError(f"{op.kind} removed the whole part")
        self._solid = result
        self.ops.append(op)
        self._changed()

    def _edge_op(self, op: Operation, edges) -> None:
        if self._solid is None:
            raise BuilderError("call stock() before operations")
        current = as_part(self._solid)
        mine = []
        for e in edges:
            match = [c for c in current.edges() if c.wrapped.IsSame(e.wrapped)]
            if not match:
                raise BuilderError(f"{op.kind}(): an edge is not on the current part; select edges from m.part() "
                                   "right before this operation")
            mine.append(match[0])
        try:
            if op.kind == "chamfer":
                self._solid = current.chamfer(op.size, None, mine)
            else:
                self._solid = current.fillet(op.size, mine)
        except Exception as exc:
            raise BuilderError(f"{op.kind}(): could not apply {fmt(op.size or 0)} mm to those edges ({exc})") from exc
        self.ops.append(op)
        self._changed()

    def _build(self):
        if self._solid is None:
            raise BuilderError("the machined part has no stock(); start with m.stock()")
        return self._solid

    # ------------------------------------------------------------- outputs
    def summary(self) -> dict[str, Any]:
        lo, hi = self.stock_box or ((0, 0, 0), (0, 0, 0))
        return {
            "stock": [round(h - lo_, 4) for lo_, h in zip(lo, hi, strict=True)],
            "min_tool_diameter": self.process.min_tool_diameter,
            "setups": [{"name": s.name, "approach": s.label,
                        "operations": [o.describe() for o in s.ops]} for s in self.setups],
            "tools": self.tools(),
        }

    def cosmetic_threads(self) -> list[dict[str, Any]]:
        """Each tapped hole's thread, on its tap drill's bore: from where the bore starts, for the thread depth."""
        from .. import threads as th

        shape = self.part()
        out: list[dict[str, Any]] = []
        for op in self.ops:
            spec = data.thread(op.thread or "") if op.kind == "tap" else None
            if spec is None or not op.drill_diameter:
                continue
            into = tuple(-c for c in op.setup.axis)
            for x, y in op.points:
                at = op.setup.plane.from_local_coords((x, y, 0))
                out += th.along(shape, spec["name"], (at.X, at.Y, at.Z), into, op.drill_diameter / 2, spec["pitch"],
                                True, length=op.depth)
        return out

    def tools(self) -> list[str]:
        out: list[str] = []
        for op in self.ops:
            d = op.tool_diameter(self)
            if op.kind in ("pocket", "profile", "face", "bore") and d:
                name = f"Ø{fmt(d)} flat end mill"
            elif op.kind == "drill":
                name = f"Ø{fmt(d or 0)} drill"
            elif op.kind == "tap":
                name = f"Ø{fmt(op.drill_diameter or 0)} drill + {op.thread} tap"
            elif op.kind == "chamfer":
                name = "90° chamfer mill"
            elif op.kind == "fillet":
                name = f"r{fmt(op.size or 0)} corner-rounding mill"
            else:
                continue
            if name not in out:
                out.append(name)
        return out

    def _export(self, kind: str, out_dir: Path, name: str) -> list[Path]:
        if kind == "step":
            return self._export_step(out_dir, name)
        if kind == "setup_sheet":
            return self.write_setup_sheet(out_dir, name)
        raise BuilderError(f"unknown export {kind!r}")

    def write_setup_sheet(self, out_dir: Path, name: str) -> list[Path]:
        s = self.summary()
        p: Machined = self.process
        lines = [f"# Setup sheet: {name}", "",
                 f"- material: {p.material}",
                 f"- stock: {' x '.join(fmt(v) for v in s['stock'])} mm (centred on X/Y, bottom on Z = 0)",
                 f"- machine: {p.axes}-axis, smallest tool Ø{fmt(p.min_tool_diameter)}", "",
                 "## Tools", ""] + [f"- {t}" for t in s["tools"]] + [""]
        for i, setup in enumerate(s["setups"], 1):
            lines += [f"## Setup {i}: {setup['name']} (tool from {setup['approach']})", ""]
            lines += [f"{j}. {op}" for j, op in enumerate(setup["operations"], 1)] + [""]
        md = out_dir / f"{name}-setup.md"
        md.write_text("\n".join(lines), encoding="utf-8")
        js = out_dir / f"{name}-setup.json"
        js.write_text(json.dumps({"part": name, "material": p.material, **s}, indent=1), encoding="utf-8")
        return [md, js]

    # ----------------------------------------------------------------- DFM
    def _is_stock_face(self, f) -> bool:
        n = geom.plane_normal(f)
        if n is None or self.stock_box is None:
            return False
        lo, hi = self.stock_box
        p = geom.inside_point(f).point
        for i in range(3):
            if abs(abs(n[i]) - 1) < 1e-6:
                bound = hi[i] if n[i] > 0 else lo[i]
                return abs(p[i] - bound) < 1e-6
        return False

    def _hole_ops(self) -> list[tuple[Operation, tuple[float, float, float], float]]:
        out = []
        for op in self.ops:
            if op.kind in ("drill", "tap"):
                for x, y in op.points:
                    p = geom.vec(op.setup.plane.from_local_coords((x, y, 0)))
                    out.append((op, p, (op.drill_diameter or 0) / 2))
        return out

    def _apply_maker_limits(self) -> None:
        """A vendor's own wall minimum (JLCCNC: 0.8 mm metal, 1.5 mm plastic) replaces Gusset's."""
        m = self.maker
        if m is None or m.kind == "homegrown":
            return
        wall = m.limits("machined").get("min_wall")
        if isinstance(wall, dict):
            wall = wall.get("plastic" if self.limits.get("family") == "plastic" else "metal")
        if wall:
            self.limits["min_wall"] = float(wall)

    def _work_size(self) -> list[float]:
        stock = self.process.stock
        return [float(v) for v in stock] if stock else self._bbox_size()

    def _vendor_checks(self, maker) -> list[Finding]:
        lim = maker.limits("machined")
        p: Machined = self.process
        out: list[Finding] = []
        axes = lim.get("axes")
        if axes and p.axes > int(axes):
            out.append(Finding("maker.capability", "error",
                               f"{maker.name} machines on at most {axes} axes; the part asks for {p.axes}",
                               measured=p.axes, limit=int(axes), unit="axes"))
        tool = lim.get("min_tool_diameter")
        if tool and p.min_tool_diameter < float(tool) - 1e-6:
            out.append(Finding("maker.capability", "error",
                               f"{maker.name}'s smallest tool is Ø{fmt(float(tool))} mm (internal radius "
                               f"{fmt(float(tool) / 2)} mm); the part needs Ø{fmt(p.min_tool_diameter)} mm",
                               measured=p.min_tool_diameter, limit=float(tool)))
        out += self._envelope_findings(maker, self._work_size(), lim.get("envelope"), lim.get("min_size"),
                                       "stock" if p.stock else "part")
        out += self._review_checks(maker, lim.get("review") or {})
        return out

    def _review_checks(self, maker, review: dict[str, Any]) -> list[Finding]:
        """A maker's automatic-quote limits (makers.toml ``[maker.<id>.machined.review]``, Arthan's): past one the
        maker still makes the part, but a machinist prices it first, so each is a warning naming the maker."""
        if not review:
            return []
        out: list[Finding] = []
        why = f"past {maker.name}'s instant quote: a machinist reviews it before a price"

        def warn(rule: str, text: str, op: Operation | None = None, **kw: Any) -> None:
            out.append(Finding(rule, "warning", f"{text}; {why}", faces=self._op_faces(op) if op else [], **kw))

        setups = review.get("max_setups")
        if setups and len(self.setups) > int(setups):
            warn("maker.capability", f"{len(self.setups)} setups ({maker.name} quotes up to {int(setups)})",
                 measured=len(self.setups), limit=int(setups), unit="setups")
        kg = review.get("max_stock_kg")
        if kg:
            size = self._work_size()
            mass = size[0] * size[1] * size[2] / 1e6 * data.mechanics(self.process.material)["density"]
            if mass > float(kg) + 1e-9:
                warn("maker.capability", f"the stock block weighs {fmt(mass)} kg ({maker.name} quotes up to "
                     f"{fmt(float(kg))} kg)", measured=round(mass, 3), limit=float(kg), unit="kg")
        ratio_max, reach = review.get("pocket_depth_ratio"), review.get("max_pocket_depth")
        small, below = review.get("small_drills") or [], review.get("small_drills_below")
        for op in self.ops:
            if op.kind in ("pocket", "profile", "bore") and not op.through:
                d = op.tool_diameter(self)
                depth = op.from_depth + op.depth
                if ratio_max and d and depth / d > float(ratio_max) + 1e-9:
                    warn("machined.depth_ratio", f"{op.setup.name}: {op.kind} {fmt(depth)} mm deep with a Ø{fmt(d)} "
                         f"tool is {depth / d:.1f} x D ({maker.name} quotes up to {fmt(float(ratio_max))} x D)", op,
                         measured=round(depth / d, 3), limit=float(ratio_max), unit="x D")
                elif reach and depth > float(reach) + 1e-9:
                    warn("machined.depth_ratio", f"{op.setup.name}: {op.kind} {fmt(depth)} mm deep is past "
                         f"{maker.name}'s longest cutter ({fmt(float(reach))} mm)", op, measured=depth,
                         limit=float(reach), unit="mm")
            if op.kind not in ("drill", "tap"):
                continue
            dia = op.drill_diameter or op.diameter or 0.0
            if op.kind == "drill" and dia:
                limit = review.get("through_drill_depth_ratio" if op.through else "drill_depth_ratio")
                ratio = (op.setup.extent if op.through else op.depth) / dia
                if limit and ratio > float(limit) + 1e-9:
                    warn("machined.depth_ratio", f"{op.setup.name}: Ø{fmt(dia)} {'through' if op.through else 'blind'} "
                         f"hole is {ratio:.1f} x D deep ({maker.name} drills up to {fmt(float(limit))} x D)", op,
                         measured=round(ratio, 3), limit=float(limit), unit="x D")
            if review.get("min_hole") and dia < float(review["min_hole"]) - 1e-9:
                warn("maker.capability", f"{op.setup.name}: Ø{fmt(dia)} hole is under {maker.name}'s smallest drill "
                     f"(Ø{fmt(float(review['min_hole']))})", op, measured=dia, limit=float(review["min_hole"]))
            elif small and below and dia < float(below) - 1e-9 and not any(abs(dia - s) < 0.01 for s in small):
                warn("machined.drill_size", f"{op.setup.name}: Ø{fmt(dia)} is not one of {maker.name}'s drills under "
                     f"Ø{fmt(float(below))} ({', '.join(fmt(float(s)) for s in small)})", op, measured=dia)
        return out

    def _shop_checks(self, maker) -> list[Finding]:
        out = super()._shop_checks(maker)
        if out:
            return out
        p: Machined = self.process
        mills = maker.machines("mill")
        size = self._work_size()
        fit = [m for m in mills if not m.get("travel") or self._fits(size, list(m["travel"]))]
        if not fit:
            best = max(mills, key=lambda m: sorted(m.get("travel", [0, 0, 0])))
            out.append(Finding("maker.size", "error",
                               f"the {'stock' if p.stock else 'part'} ({' x '.join(fmt(v) for v in size)} mm) "
                               f"fits no mill in your shop ({best.get('name')}: "
                               f"{' x '.join(fmt(float(v)) for v in best.get('travel', []))} mm travel)",
                               measured=" x ".join(fmt(v) for v in size),
                               limit=" x ".join(fmt(float(v)) for v in best.get("travel", []))))
            return out
        if not any(int(m.get("axes", 3)) >= p.axes for m in fit):
            out.append(Finding("maker.capability", "error",
                               f"no mill in your shop has {p.axes} axes (the largest has "
                               f"{max(int(m.get('axes', 3)) for m in fit)})", measured=p.axes, unit="axes"))
        return out

    def _sharp_internal_edges(self, shape) -> list:
        """Straight concave corners that a setup's round cutter cannot leave sharp."""
        axes = [s.axis for s in self.setups]
        sharp = []
        em = geom.edge_map(shape)
        for e in geom.edges(shape):
            line = geom.edge_line(e)
            if line is None:
                continue
            d = geom.unit(geom.sub(line[1], line[0]))
            if not any(geom.norm(geom.cross(d, a)) < 1e-6 for a in axes):
                continue
            kind, angle = geom.edge_concavity(shape, e, em)
            if kind == "concave" and angle > 5:
                sharp.append(e)
        return sharp

    def _dfm(self) -> list[Finding]:
        shape = self.part()
        out: list[Finding] = []
        if not self.setups:
            return out
        lim = self.limits
        tool_r = self.tool_radius
        all_faces = geom.faces(shape)
        machined = [f for f in all_faces if not self._is_stock_face(f)]
        axes = [s.axis for s in self.setups]
        holes = self._hole_ops()

        # internal corner radius: concave vertical corners and small concave cylinders along a setup axis
        sharp_edges = self._sharp_internal_edges(shape)
        if sharp_edges:
            out.append(Finding("machined.internal_radius", "error",
                               f"{len(sharp_edges)} sharp internal corner(s) along a setup's tool axis; an end mill "
                               f"leaves at least its radius ({fmt(tool_r)} mm with the Ø{fmt(2 * tool_r)} tool)",
                               measured=0.0, limit=tool_r, edges=sharp_edges))
        small = []
        smallest = None
        for f in machined:
            cyl = geom.cylinder(f)
            if cyl is None:
                continue
            r, p, a = cyl
            if not any(geom.norm(geom.cross(a, ax)) < 1e-6 for ax in axes):
                continue
            if r >= tool_r - 1e-6:
                continue
            fp = geom.inside_point(f)
            if fp is None:
                continue
            radial = geom.sub(fp.point, p)
            radial = geom.sub(radial, geom.mul(a, geom.dot(radial, a)))
            if geom.dot(radial, fp.normal) > 0:
                continue  # convex (a boss or an outside corner)
            if any(abs(hr - r) < 1e-6 and geom.colinear(hp, op.setup.axis, p, a) for op, hp, hr in holes):
                continue  # a drilled or tapped hole
            small.append(f)
            smallest = r if smallest is None else min(smallest, r)
        if small:
            out.append(Finding("machined.internal_radius", "error",
                               f"{len(small)} internal corner(s) or bore(s) of radius {fmt(smallest)} mm are smaller "
                               f"than the smallest tool's radius {fmt(tool_r)} mm",
                               measured=smallest, limit=tool_r, faces=small))

        # reach: each machined face faces a setup's tool and is not hidden under material
        unreachable = []
        for f in machined:
            pts = geom.sample(f, 3) or ([geom.inside_point(f)] if geom.inside_point(f) else [])
            if not pts:
                continue
            ok = False
            for s in self.setups:
                a = s.axis
                if all(geom.dot(fp.normal, a) > -1e-6 for fp in pts) and \
                        all(geom.clear_along(shape, fp, a) for fp in pts):
                    ok = True
                    break
            if not ok:
                unreachable.append(f)
        if unreachable:
            out.append(Finding("machined.reach", "error",
                               f"{len(unreachable)} machined face(s) cannot be reached from any declared setup "
                               f"({', '.join(f'{s.name} {s.label}' for s in self.setups)}); add a setup or change "
                               "the feature", measured=len(unreachable), limit=0, unit="faces", faces=unreachable))

        # walls and floors
        thin_walls, thin_floors = [], []
        min_wall_seen = min_floor_seen = math.inf
        for f in machined:
            n = geom.plane_normal(f)
            cyl = geom.cylinder(f)
            if n is None and cyl is None:
                continue
            for fp in geom.sample(f, 3):
                along = [geom.dot(fp.normal, a) for a in axes]
                if n is not None and any(x > 1 - 1e-6 for x in along):
                    thk = geom.thickness_at(shape, fp)
                    if thk < lim["min_floor"] - 1e-6:
                        thin_floors.append(f)
                        min_floor_seen = min(min_floor_seen, thk)
                elif all(abs(x) < 1e-6 for x in along):
                    thk = geom.thickness_at(shape, fp)
                    if thk < lim["min_wall"] - 1e-6:
                        thin_walls.append(f)
                        min_wall_seen = min(min_wall_seen, thk)
        if thin_walls:
            out.append(Finding("machined.min_wall", "error",
                               f"wall {fmt(min_wall_seen)} mm thick is below the {fmt(lim['min_wall'])} mm minimum for "
                               f"{lim.get('family') or 'this material'}", measured=min_wall_seen,
                               limit=lim["min_wall"], faces=geom.unique(thin_walls)))
        if thin_floors:
            out.append(Finding("machined.min_floor", "error",
                               f"floor {fmt(min_floor_seen)} mm thick is below the {fmt(lim['min_floor'])} mm minimum",
                               measured=min_floor_seen, limit=lim["min_floor"], faces=geom.unique(thin_floors)))

        # depth to tool diameter
        for op in self.ops:
            if op.kind in ("pocket", "profile", "bore") and not op.through:
                d = op.tool_diameter(self)
                if not d:
                    continue
                total = op.from_depth + op.depth
                ratio = total / d
                sev = ("error" if ratio > lim["pocket_depth_ratio_error"] else
                       "warning" if ratio > lim["pocket_depth_ratio_warn"] else None)
                if sev:
                    limit = lim["pocket_depth_ratio_error" if sev == "error" else "pocket_depth_ratio_warn"]
                    out.append(Finding("machined.depth_ratio", sev,
                                       f"{op.setup.name}: {op.kind} {fmt(total)} mm deep with a Ø{fmt(d)} tool is "
                                       f"{ratio:.1f} x D (limit {fmt(limit)} x D)", measured=round(ratio, 3),
                                       limit=limit, unit="x D", faces=self._op_faces(op)))
            if op.kind == "drill":
                ratio = (op.depth if not op.through else op.setup.extent) / (op.diameter or 1)
                sev = ("error" if ratio > lim["drill_depth_ratio_error"] else
                       "warning" if ratio > lim["drill_depth_ratio_warn"] else None)
                if sev:
                    limit = lim["drill_depth_ratio_error" if sev == "error" else "drill_depth_ratio_warn"]
                    out.append(Finding("machined.depth_ratio", sev,
                                       f"{op.setup.name}: Ø{fmt(op.diameter or 0)} hole is {ratio:.1f} x D deep "
                                       f"(limit {fmt(limit)} x D); use a gun drill or a bigger hole",
                                       measured=round(ratio, 3), limit=limit, unit="x D", faces=self._op_faces(op)))

        # taps and drill sizes
        tap = data.tapping()
        for op in self.ops:
            if op.kind == "tap":
                faces = self._op_faces(op)
                spec = data.thread(op.thread or "")
                if spec is None:
                    out.append(Finding("machined.tap", "error", f"{op.setup.name}: unknown thread {op.thread}",
                                       measured=op.thread, unit="", faces=faces))
                    continue
                if abs((op.drill_diameter or 0) - spec["tap_drill"]) > tap["drill_tolerance"]:
                    out.append(Finding("machined.tap", "error",
                                       f"{op.setup.name}: {spec['name']} tap drill is Ø{fmt(spec['tap_drill'])}, not "
                                       f"Ø{fmt(op.drill_diameter or 0)}", measured=op.drill_diameter,
                                       limit=spec["tap_drill"], faces=faces))
                if not op.through:
                    need = op.depth + tap["blind_extra_pitches"] * spec["pitch"]
                    if (op.drill_depth or 0) < need - 1e-6:
                        out.append(Finding("machined.tap", "error",
                                           f"{op.setup.name}: blind {spec['name']} drill is {fmt(op.drill_depth or 0)} "
                                           f"mm deep; a {fmt(op.depth)} mm thread needs {fmt(need)} mm "
                                           f"(+{fmt(tap['blind_extra_pitches'])} pitches for the tap's lead)",
                                           measured=op.drill_depth, limit=need, faces=faces))
                lo, hi = tap["min_depth_factor"] * spec["major"], tap["max_depth_factor"] * spec["major"]
                if op.depth < lo - 1e-6:
                    out.append(Finding("machined.tap", "warning",
                                       f"{op.setup.name}: {spec['name']} thread {fmt(op.depth)} mm deep is under 1 x D; "
                                       "it may strip", measured=op.depth, limit=lo, faces=faces))
                elif op.depth > hi + 1e-6:
                    out.append(Finding("machined.tap", "warning",
                                       f"{op.setup.name}: {spec['name']} thread {fmt(op.depth)} mm deep is over 3 x D; "
                                       "it adds no strength and risks breaking the tap", measured=op.depth, limit=hi,
                                       faces=faces))
            if op.kind in ("drill", "tap") and op.drill_diameter and not data.is_standard_drill(op.drill_diameter):
                out.append(Finding("machined.drill_size", "warning",
                                   f"{op.setup.name}: Ø{fmt(op.drill_diameter)} is not a standard drill size",
                                   measured=op.drill_diameter, faces=self._op_faces(op)))
        return out

    def _op_faces(self, op: Operation) -> list:
        shape = self.part()
        out = []
        if op.kind in ("drill", "tap", "bore"):
            r = (op.drill_diameter or op.diameter or 0) / 2
            for x, y in op.points:
                p = geom.vec(op.setup.plane.from_local_coords((x, y, 0)))
                out += geom.cylinder_faces(shape, r, p, op.setup.axis)
        elif op.kind in ("pocket", "profile"):
            a = op.setup.axis
            depth = op.from_depth + op.depth
            floor_pt = geom.vec(op.setup.plane.from_local_coords((0, 0, -depth)))
            out += geom.plane_faces(shape, floor_pt, a)
        return out

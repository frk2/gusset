"""Cast builder: a free solid made by investment casting.

The geometry is any build123d solid, drawn at its finished size. Investment casting pours metal into a
ceramic shell built around a printed or wax pattern, so it needs no draft and no parting line; the maker
scales the pattern for the alloy's shrink and cuts off the gates. DFM checks what the metal and the shell
allow: wall thickness, thick sections, internal fillets, cored holes, enclosed voids and the part's
proportions, with limits from ``data/casting.toml`` replaced by the maker's ``[maker.<id>.cast]``.
"""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any

from ..provenance import Cast
from . import data, geom
from .base import BuilderError, Finding, ProcessBuilder, as_part, fmt

# The maker's cast table keys that replace casting.toml's limits (the rest are envelope, materials, ...).
LIMIT_KEYS = ("min_wall", "max_wall", "min_fillet", "min_hole", "min_hole_any", "blind_ratio", "blind_ratio_max",
              "max_aspect", "tolerance_per_mm", "surface_ra", "shrink")
FILLET_SWEEP = math.radians(175)  # a concave cylinder sweeping less than this is a fillet; more, a hole
SHARP_ANGLE = 5.0  # degrees between the face normals at a sharp internal corner


class CastBuilder(ProcessBuilder):
    """Builder for ``Cast`` parts. Create it with ``PART.builder()``::

        c = PART.builder()
        c.solid(body)                         # any build123d solid, at its finished size
        result = c.part()
    """

    process_cls = Cast
    name = "cast"
    export_kinds = ("step",)

    def __init__(self, part):
        super().__init__(part)
        self._solid = None
        self.limits = data.casting()
        m = self.maker
        if m is not None and m.kind != "homegrown":
            self.limits.update({k: v for k, v in m.limits("cast").items() if k in LIMIT_KEYS})

    def solid(self, shape) -> CastBuilder:
        """The part's geometry (a build123d Part, Solid or BuildPart) at its finished size."""
        if hasattr(shape, "part") and not hasattr(shape, "wrapped"):
            shape = shape.part
        if not hasattr(shape, "wrapped") or not shape.solids():
            raise BuilderError("solid() needs a build123d solid (a Part, Solid or BuildPart)")
        self._solid = as_part(shape)
        self._changed()
        return self

    def _build(self):
        if self._solid is None:
            raise BuilderError("the cast part has no geometry; call c.solid(shape)")
        return self._solid

    # --------------------------------------------------------------- maker
    def _vendor_checks(self, maker) -> list[Finding]:
        lim = maker.limits("cast")
        size = self._bbox_size()
        out = self._envelope_findings(maker, size, lim.get("envelope"))
        shortest_long = lim.get("min_length")
        if shortest_long and max(size) < float(shortest_long) - 1e-6:
            out.append(Finding("maker.size", "error",
                               f"the part's longest side is {fmt(round(max(size), 3))} mm; {maker.name} casts parts "
                               f"at least {fmt(float(shortest_long))} mm long", measured=round(max(size), 3),
                               limit=float(shortest_long)))
        return out

    # ------------------------------------------------------------- outputs
    def summary(self) -> dict[str, Any]:
        shape = self.part()
        size = self._bbox_size()
        lim = self.limits
        volume = shape.volume / 1000.0  # cm3
        density = data.mechanics(self.process.material)["density"]
        longest = max(size)
        return {
            "method": "investment",
            "size": [round(v, 3) for v in size],
            "volume_cm3": round(volume, 3),
            "area_cm2": round(shape.area / 100.0, 3),
            "mass_g": round(volume * density, 1),
            "tolerance": round(longest * float(lim["tolerance_per_mm"]), 3),
            "surface_ra": lim.get("surface_ra"),
            "shrink": lim.get("shrink"),
        }

    def _export(self, kind: str, out_dir: Path, name: str) -> list[Path]:
        if kind == "step":
            return self._export_step(out_dir, name)
        raise BuilderError(f"unknown export {kind!r}")

    # ----------------------------------------------------------------- DFM
    def _dfm(self) -> list[Finding]:
        shape = self.part()
        lim = self.limits
        out: list[Finding] = []
        faces = geom.faces(shape)
        out += self._walls(shape, faces)
        out += self._fillets(shape, faces)
        holes = self._hole_groups(shape, faces)
        out += self._holes(holes)
        out += self._voids(shape)

        size = sorted(self._bbox_size(), reverse=True)
        if size[1] > 1e-9 and size[0] / size[1] > float(lim["max_aspect"]) + 1e-6:
            ratio = size[0] / size[1]
            out.append(Finding("cast.aspect", "warning",
                               f"the part is {fmt(round(ratio, 2))} times as long as it is wide; a casting longer "
                               f"than {fmt(float(lim['max_aspect']))} : 1 warps as it cools (add ribs, or make it "
                               "from stock)", measured=round(ratio, 3), limit=float(lim["max_aspect"]), unit=""))

        if holes:  # where the as-cast tolerance matters: say how holes come out and what to machine
            per_mm = float(lim["tolerance_per_mm"])
            tol = size[0] * per_mm
            ds = sorted({round(g["d"], 3) for g in holes})
            bits = [f"{len(holes)} hole(s) (Ø{', Ø'.join(fmt(d) for d in ds)}) come out within ±{fmt(per_mm * 10)} mm "
                    f"per 10 mm as cast (±{fmt(round(tol, 2))} mm across the part)"]
            if lim.get("surface_ra"):
                bits.append(f"Ra {fmt(float(lim['surface_ra']))} µm")
            shrink = lim.get("shrink")
            if shrink:
                span = "–".join(fmt(float(v)) for v in shrink) if isinstance(shrink, list) else fmt(float(shrink))
                bits.append(f"the maker scales the pattern {span} % for shrink")
            out.append(Finding("cast.tolerance", "info",
                               "; ".join(bits) + ". Ream bores and fits and tap threads after casting",
                               measured=round(tol, 3), faces=[f for g in holes for f in g["faces"]]))
        return out

    def _walls(self, shape, faces) -> list[Finding]:
        lim = self.limits
        min_wall = float(lim["min_wall"])
        max_wall = float(lim["max_wall"]) if lim.get("max_wall") else None
        thin, thick = [], []
        thinnest, thickest = math.inf, 0.0
        for f in faces:
            for fp in geom.sample(f, 3):
                t = geom.thickness_at(shape, fp)
                if not math.isfinite(t):
                    continue
                if t < min_wall - 1e-6:
                    thin.append(f)
                    thinnest = min(thinnest, t)
                elif max_wall is not None and t > max_wall + 1e-6:
                    section = self._section(shape, fp, t)
                    if section > max_wall + 1e-6:
                        thick.append(f)
                        thickest = max(thickest, section)
        out = []
        if thin:
            out.append(Finding("cast.min_wall", "error",
                               f"wall {fmt(round(thinnest, 3))} mm thick is below the {fmt(min_wall)} mm the metal "
                               f"fills at {self.maker_label()}", measured=round(thinnest, 4), limit=min_wall,
                               faces=geom.unique(thin)))
        if thick:
            out.append(Finding("cast.max_wall", "warning",
                               f"a section about {fmt(round(thickest, 1))} mm thick is over the {fmt(max_wall)} mm "
                               f"maximum wall at {self.maker_label()}: it shrinks and leaves porosity; core it out "
                               "or blend it into thinner walls", measured=round(thickest, 3), limit=max_wall,
                               faces=geom.unique(thick)))
        return out

    @staticmethod
    def _section(shape, fp, t: float) -> float:
        """The section's thickness at a face point: twice the distance from the middle of the ray through the
        material to the nearest surface (the ray alone measures a plate's length from its edge)."""
        from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeVertex
        from OCP.BRepExtrema import BRepExtrema_DistShapeShape
        from OCP.gp import gp_Pnt

        mid = geom.add(fp.point, geom.mul(fp.normal, -t / 2))
        vertex = BRepBuilderAPI_MakeVertex(gp_Pnt(*mid)).Vertex()
        wrapped = shape.wrapped if hasattr(shape, "wrapped") else shape
        shells = [s.wrapped for s in shape.shells()] if hasattr(shape, "shells") else [wrapped]
        best = math.inf
        for shell in shells:
            dist = BRepExtrema_DistShapeShape(vertex, shell)
            if dist.IsDone():
                best = min(best, dist.Value())
        return min(t, 2 * best) if math.isfinite(best) else t

    def _fillets(self, shape, faces) -> list[Finding]:
        min_r = float(self.limits["min_fillet"])
        out = []
        sharp = []
        em = geom.edge_map(shape)
        for e in geom.edges(shape):
            kind, angle = geom.edge_concavity(shape, e, em)
            if kind == "concave" and angle > SHARP_ANGLE:
                sharp.append(e)
        if sharp:
            out.append(Finding("cast.fillet", "error",
                               f"{len(sharp)} sharp internal corner(s); fillet them to at least R{fmt(min_r)} mm "
                               "(a sharp internal corner cracks or tears as the metal cools)",
                               measured=0.0, limit=min_r, edges=sharp))
        small, smallest = [], math.inf
        for f in faces:
            cyl = geom.cylinder(f)
            if cyl is None or cyl[0] >= min_r - 1e-6 or not _concave(f, cyl) or _sweep(f) >= FILLET_SWEEP:
                continue
            small.append(f)
            smallest = min(smallest, cyl[0])
        if small:
            out.append(Finding("cast.fillet", "error",
                               f"{len(small)} internal fillet(s) of R{fmt(round(smallest, 3))} mm are below the "
                               f"R{fmt(min_r)} mm minimum at {self.maker_label()}", measured=round(smallest, 4),
                               limit=min_r, faces=small))
        return out

    def _hole_groups(self, shape, faces) -> list[dict[str, Any]]:
        """Holes: concave cylinders that sweep (nearly) all the way round, grouped by axis and radius, with their
        diameter ``d``, axial ``depth`` and whether they are ``blind`` (material past one end)."""
        groups: list[dict[str, Any]] = []
        for f in faces:
            cyl = geom.cylinder(f)
            if cyl is None or not _concave(f, cyl) or _sweep(f) < FILLET_SWEEP:
                continue
            r, p, a = cyl
            for g in groups:
                if abs(g["r"] - r) < 1e-6 and geom.colinear(g["p"], g["a"], p, a):
                    g["faces"].append(f)
                    break
            else:
                groups.append({"r": r, "p": p, "a": geom.unit(a), "faces": [f]})
        out = []
        for g in groups:
            lo, hi = math.inf, -math.inf
            for f in g["faces"]:
                for v in _vertices(f):
                    s = geom.dot(geom.sub(v, g["p"]), g["a"])
                    lo, hi = min(lo, s), max(hi, s)
            if not math.isfinite(lo) or hi - lo < 1e-6:
                continue
            ends = [geom.add(g["p"], geom.mul(g["a"], s)) for s in (lo - 0.05, hi + 0.05)]
            out.append({**g, "d": 2 * g["r"], "depth": hi - lo, "blind": any(shape.is_inside(pt) for pt in ends)})
        return out

    def _holes(self, holes: list[dict[str, Any]]) -> list[Finding]:
        lim = self.limits
        min_hole, min_any = float(lim["min_hole"]), float(lim["min_hole_any"])
        ratio_warn, ratio_max = float(lim["blind_ratio"]), float(lim["blind_ratio_max"])
        narrow, uncastable, deep_warn, deep_err = [], [], [], []
        for g in holes:
            d = g["d"]
            if d < min_any - 1e-6:
                uncastable.append((g, d))
            elif d < min_hole - 1e-6:
                narrow.append((g, d))
            if g["blind"]:
                ratio = g["depth"] / d
                if ratio > ratio_max + 1e-6:
                    deep_err.append((g, ratio))
                elif ratio > ratio_warn + 1e-6:
                    deep_warn.append((g, ratio))
        out = []

        def faces_of(items):
            return [f for g, _ in items for f in g["faces"]]

        def sizes(items):
            return ", Ø".join(fmt(round(d, 3)) for d in sorted({round(d, 3) for _, d in items}))

        if uncastable:
            out.append(Finding("cast.hole", "warning",
                               f"{len(uncastable)} hole(s) (Ø{sizes(uncastable)}) are too small to cast (below "
                               f"{fmt(min_any)} mm): they are drilled after casting, so the quote needs machining",
                               measured=min(d for _, d in uncastable), limit=min_any, faces=faces_of(uncastable)))
        if narrow:
            out.append(Finding("cast.hole", "warning",
                               f"{len(narrow)} hole(s) (Ø{sizes(narrow)}) are below the {fmt(min_hole)} mm that "
                               "casts reliably: drill them after casting, or open them up",
                               measured=min(d for _, d in narrow), limit=min_hole, faces=faces_of(narrow)))
        if deep_err:
            worst = max(r for _, r in deep_err)
            out.append(Finding("cast.hole", "error",
                               f"{len(deep_err)} blind hole(s) up to {fmt(round(worst, 2))} x their width deep; the "
                               f"shell fills at most {fmt(ratio_max)} x (make it through, shallower or wider)",
                               measured=round(worst, 3), limit=ratio_max, unit="", faces=faces_of(deep_err)))
        if deep_warn:
            worst = max(r for _, r in deep_warn)
            out.append(Finding("cast.hole", "warning",
                               f"{len(deep_warn)} blind hole(s) up to {fmt(round(worst, 2))} x their width deep; keep "
                               f"blind holes within {fmt(ratio_warn)} x", measured=round(worst, 3), limit=ratio_warn,
                               unit="", faces=faces_of(deep_warn)))
        return out

    def _voids(self, shape) -> list[Finding]:
        inner = []
        for solid in shape.solids():
            shells = list(solid.shells())
            if len(shells) > 1:
                outer = max(range(len(shells)), key=lambda i: shells[i].bounding_box().diagonal)
                inner += [f.wrapped for i, s in enumerate(shells) if i != outer for f in s.faces()]
        if not inner:
            return []
        return [Finding("cast.enclosed_void", "error",
                        "the part has a void sealed inside it; the shell cannot be removed from it (open it to the "
                        "outside with two drain holes of at least Ø6 mm, or make it solid)", faces=inner)]


def _concave(face, cyl) -> bool:
    """Whether a cylindrical face is concave (a hole or an internal fillet: material outside it)."""
    r, p, a = cyl
    fp = geom.inside_point(face)
    if fp is None:
        return False
    radial = geom.sub(fp.point, p)
    radial = geom.sub(radial, geom.mul(a, geom.dot(radial, a)))
    return geom.dot(radial, fp.normal) < 0


def _sweep(face) -> float:
    from OCP.BRepTools import BRepTools
    from OCP.TopoDS import TopoDS

    wrapped = face.wrapped if hasattr(face, "wrapped") else face
    umin, umax, _vmin, _vmax = BRepTools.UVBounds_s(TopoDS.Face(wrapped))
    return abs(umax - umin)


def _vertices(face) -> list[geom.Vec]:
    from OCP.BRep import BRep_Tool
    from OCP.TopAbs import TopAbs_VERTEX
    from OCP.TopExp import TopExp_Explorer
    from OCP.TopoDS import TopoDS

    out = []
    exp = TopExp_Explorer(face, TopAbs_VERTEX)
    while exp.More():
        out.append(geom.vec(BRep_Tool.Pnt_s(TopoDS.Vertex(exp.Current()))))
        exp.Next()
    return out

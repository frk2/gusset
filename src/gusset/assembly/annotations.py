"""Datums, dimensions and constraints: measured at the solved pose. Runs in the kernel worker.

A **datum** is a named axis, plane or point of a component (``DATUMS`` in a part file, ``[datums]`` in a
component.toml): a swing arm's pivot axis, a hub's axle axis, a mounting face. It is a joint frame too.

``ASSEMBLY.dimension`` measures between two refs (datums, frames, faces, edges, origins), or the size of one
round face or edge; ``ASSEMBLY.constrain`` says how two refs relate. Each ref becomes an element in world
coordinates at the solved pose: a **point**, an **axis** (a point and a direction) or a **plane** (a point and its
normal). A dimension with a target (``value``) or a constraint that does not hold within its tolerance is an
``assembly.constraint`` error.

The viewer draws them from ``annotations``: every anchor is given as ``[instance, point in its own coordinates]``
so a dimension follows its components when a joint slider poses them.
"""

from __future__ import annotations

import math
from typing import Any

from OCP.BRepAdaptor import BRepAdaptor_Curve, BRepAdaptor_Surface
from OCP.GeomAbs import GeomAbs_Circle, GeomAbs_Cone, GeomAbs_Cylinder, GeomAbs_Sphere, GeomAbs_Torus
from OCP.gp import gp_Dir, gp_Pnt
from OCP.TopAbs import TopAbs_FACE
from OCP.TopoDS import TopoDS

from . import pose
from .frames import FrameError, edge_frame, face_frame, find
from .model import Assembly, Constraint, Dimension, Ref

RULE = "assembly.constraint"
SYMBOLS = {"parallel": "∥", "perpendicular": "⊥", "coaxial": "◎", "coincident": "≡"}


class _Fail(ValueError):
    pass


def tolerances() -> dict[str, float]:
    from ..processes import data

    return {k: float(v) for k, v in data.load("annotations")["tolerance"].items()}


# ------------------------------------------------------------------------------------------ vectors
def _sub(a, b) -> list[float]:
    return [x - y for x, y in zip(a, b, strict=True)]


def _add(a, b) -> list[float]:
    return [x + y for x, y in zip(a, b, strict=True)]


def _mul(a, k: float) -> list[float]:
    return [x * k for x in a]


def _dot(a, b) -> float:
    return sum(x * y for x, y in zip(a, b, strict=True))


def _cross(a, b) -> list[float]:
    return [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]]


def _len(a) -> float:
    return math.sqrt(_dot(a, a))


def _unit(a) -> list[float]:
    n = _len(a)
    return _mul(a, 1.0 / n) if n > 1e-15 else [0.0, 0.0, 1.0]


def _angle(a, b) -> float:
    """Degrees between two directions, 0..180."""
    return math.degrees(math.acos(max(-1.0, min(1.0, _dot(_unit(a), _unit(b))))))


def _line_angle(a, b) -> float:
    """Degrees between two lines (unsigned directions), 0..90."""
    t = _angle(a, b)
    return min(t, 180.0 - t)


def _foot_on_line(p, o, d) -> list[float]:
    return _add(o, _mul(d, _dot(_sub(p, o), d)))


def _foot_on_plane(p, o, n) -> list[float]:
    return _sub(p, _mul(n, _dot(_sub(p, o), n)))


# ----------------------------------------------------------------------------------------- elements
class Element:
    """A ref at the solved pose: ``kind`` point, axis or plane; ``p`` a point on it and ``d`` its direction (an
    axis) or normal (a plane), in world coordinates. ``radius`` for a round face or edge. ``instance`` and ``trsf``
    (its placement) turn world points back into the component's own coordinates for the viewer."""

    def __init__(self, ref: Ref, kind: str, p, d, trsf, radius: float | None = None, label: str = ""):
        self.ref, self.kind, self.p, self.d, self.trsf, self.radius = ref, kind, p, _unit(d), trsf, radius
        self.label = label or ref.label()

    @property
    def instance(self) -> str:
        return self.ref.instance

    def local(self, world) -> list[float]:
        q = gp_Pnt(*world).Transformed(self.trsf.Inverted())
        return [round(q.X(), 6) + 0.0, round(q.Y(), 6) + 0.0, round(q.Z(), 6) + 0.0]

    def local_dir(self, world) -> list[float]:
        q = gp_Dir(*_unit(world)).Transformed(self.trsf.Inverted())
        return [round(q.X(), 9) + 0.0, round(q.Y(), 9) + 0.0, round(q.Z(), 9) + 0.0]

    def anchor(self, world) -> list[Any]:
        return [self.instance, self.local(world)]


def _radius(shape) -> float | None:
    """The radius of a round face (cylinder, cone at its mid height, sphere, torus' minor radius) or circular edge."""
    if shape.ShapeType() == TopAbs_FACE:
        surf = BRepAdaptor_Surface(TopoDS.Face(shape))
        kind = surf.GetType()
        if kind == GeomAbs_Cylinder:
            return surf.Cylinder().Radius()
        if kind == GeomAbs_Sphere:
            return surf.Sphere().Radius()
        if kind == GeomAbs_Torus:
            return surf.Torus().MinorRadius()
        if kind == GeomAbs_Cone:
            cone = surf.Cone()
            v = (surf.FirstVParameter() + surf.LastVParameter()) / 2
            return cone.RefRadius() + v * math.sin(cone.SemiAngle())
        return None
    curve = BRepAdaptor_Curve(TopoDS.Edge(shape))
    return curve.Circle().Radius() if curve.GetType() == GeomAbs_Circle else None


def element(ref: Ref, sources: dict[str, Any], asm: Assembly, placements: dict[str, Any],
            notes: list[dict[str, Any]] | None = None) -> Element:
    """The ref at the solved pose; raises _Fail with the reason when it cannot be found."""
    inst = asm.instances.get(ref.instance)
    if inst is None:
        raise _Fail(f"{ref.instance!r} is not a component of the assembly")
    if ref.instance not in placements:
        raise _Fail(f"{ref.instance} is not placed (it does not build, or nothing joins it)")
    src = sources.get(inst.source)
    trsf = placements[ref.instance]
    radius = None
    if ref.kind == "origin":
        fr = {"origin": [0.0, 0.0, 0.0], "z": [0.0, 0.0, 1.0], "x": [1.0, 0.0, 0.0], "kind": "point"}
    elif ref.kind == "frame":
        fr = (src.frames if src else {}).get(ref.name)
        if fr is None:
            names = ", ".join(sorted((src.frames if src else {}) or {})) or "none"
            raise _Fail(f"{ref.instance} has no datum or frame {ref.name!r} (its datums and frames: {names})")
    else:
        if src is None or src.shape is None:
            raise _Fail(f"{ref.instance}'s model is not built, so its {ref.kind} {ref.index} cannot be found")
        found = find(src.shape, ref.kind, ref.index, ref.signature)
        if found["status"] == "lost":
            raise _Fail(f"{ref.instance} {ref.kind} {ref.index} cannot be found (gone after a rebuild?); select it "
                        "again and update the reference")
        if found["status"] == "moved" and notes is not None:
            notes.append({"ref": ref.id, "to": found["index"], "distance": found.get("distance")})
        try:
            at = ref.at if ref.at is not None else "mid"
            fr = (face_frame if ref.kind == "face" else edge_frame)(found["shape"], at)
        except FrameError as exc:
            raise _Fail(f"{ref.instance} {ref.kind} {ref.index}: {exc}") from exc
        radius = _radius(found["shape"])
    world = pose.trsf_frame(pose.mul(trsf, pose.frame_trsf(fr)), fr.get("kind", "frame"))
    kind = fr.get("kind", "frame")
    kind = "point" if kind == "frame" else kind
    return Element(ref, kind, world["origin"], world["z"], trsf, radius)


# ------------------------------------------------------------------------------------- measurement
def distance(a: Element, b: Element, parallel_deg: float) -> tuple[float, list[float], list[float], str | None]:
    """The distance between two elements and the two points it runs between (on a and on b). The last value is a
    note when the distance is a nearest approach (axes that are not parallel)."""
    kinds = (a.kind, b.kind)
    if kinds == ("point", "point"):
        return _len(_sub(b.p, a.p)), a.p, b.p, None
    if "point" in kinds:
        pt, other, flip = (a, b, False) if a.kind == "point" else (b, a, True)
        foot = _foot_on_line(pt.p, other.p, other.d) if other.kind == "axis" else _foot_on_plane(pt.p, other.p, other.d)
        pa, pb = (foot, pt.p) if flip else (pt.p, foot)
        return _len(_sub(pb, pa)), pa, pb, None
    if kinds == ("axis", "axis"):
        if _line_angle(a.d, b.d) <= parallel_deg:
            foot = _foot_on_line(a.p, b.p, b.d)
            return _len(_sub(foot, a.p)), a.p, foot, None
        n = _cross(a.d, b.d)
        w = _sub(a.p, b.p)
        # nearest points of two skew lines
        aa, bb, ab = _dot(a.d, a.d), _dot(b.d, b.d), _dot(a.d, b.d)
        da, db = _dot(a.d, w), _dot(b.d, w)
        den = aa * bb - ab * ab
        s = (ab * db - bb * da) / den
        t = (aa * db - ab * da) / den
        pa, pb = _add(a.p, _mul(a.d, s)), _add(b.p, _mul(b.d, t))
        return abs(_dot(w, _unit(n))), pa, pb, "nearest approach: the axes are not parallel"
    if kinds in (("axis", "plane"), ("plane", "axis")):
        ax, pl = (a, b) if a.kind == "axis" else (b, a)
        if abs(90.0 - _line_angle(ax.d, pl.d)) > parallel_deg:
            raise _Fail(f"{ax.label} crosses {pl.label} (not parallel to it): there is no distance between them")
        foot = _foot_on_plane(ax.p, pl.p, pl.d)
        pa, pb = (ax.p, foot) if a is ax else (foot, ax.p)
        return _len(_sub(foot, ax.p)), pa, pb, None
    if _line_angle(a.d, b.d) > parallel_deg:
        raise _Fail(f"{a.label} and {b.label} are not parallel planes: there is no distance between them")
    foot = _foot_on_plane(a.p, b.p, b.d)
    return _len(_sub(foot, a.p)), a.p, foot, None


def angle(a: Element, b: Element) -> float:
    """Degrees between two axes (0..90), two planes (between their normals, 0..180) or an axis and a plane
    (0..90)."""
    if "point" in (a.kind, b.kind):
        raise _Fail("an angle is between two axes or planes, not a point")
    if a.kind == "plane" and b.kind == "plane":
        return _angle(a.d, b.d)
    if a.kind == "axis" and b.kind == "axis":
        return _line_angle(a.d, b.d)
    return 90.0 - _line_angle(a.d, b.d)


def _fmt(v: float, unit: str) -> str:
    text = f"{v:.2f}".rstrip("0").rstrip(".") if abs(v - round(v, 1)) > 1e-9 else f"{v:.1f}"
    return f"{text}°" if unit == "deg" else text


def _anchors_for_angle(a: Element, b: Element) -> tuple[list[float], list[float], list[float]]:
    """Where an angle is drawn: the vertex (the axes' nearest approach, else a's point) and the two directions."""
    vertex = a.p
    if a.kind == "axis" and b.kind == "axis":
        try:
            _, pa, _pb, _ = distance(a, b, -1.0)
            vertex = pa
        except (ZeroDivisionError, _Fail):
            pass
    da, db = a.d, b.d
    if _dot(da, db) < 0 and not (a.kind == "plane" and b.kind == "plane"):
        db = _mul(db, -1.0)
    return vertex, da, db


def measure_dimension(dim: Dimension, sources, asm, placements, tol: dict[str, float]) -> dict[str, Any]:
    out: dict[str, Any] = {"name": dim.name, "kind": dim.kind, "line": dim.line,
                           "refs": [r.label() if isinstance(r, Ref) else str(r) for r in dim.refs],
                           "unit": "deg" if dim.kind == "angle" else "mm"}
    if dim.value is not None:
        out["target"] = dim.value
        out["tol"] = dim.tol if dim.tol is not None else tol["angle" if dim.kind == "angle" else "distance"]
    if dim.error:
        out.update(status="error", error=dim.error)
        return out
    try:
        els = [element(r, sources, asm, placements) for r in dim.refs]
        if dim.kind in ("diameter", "radius"):
            e = els[0]
            if e.radius is None or e.kind != "axis":
                raise _Fail(f"{e.label} is not round: a {dim.kind} needs a cylindrical, conical or spherical face, or "
                            "a circular edge")
            value = 2 * e.radius if dim.kind == "diameter" else e.radius
            # the viewer draws it across the circle, square to the axis: the centre, the axis and a radial direction
            radial = _unit(_cross(e.d, [0.0, 0.0, 1.0] if abs(e.d[2]) < 0.9 else [1.0, 0.0, 0.0]))
            out.update(center=e.anchor(e.p), axis=e.local_dir(e.d), radial=e.local_dir(radial), radius=e.radius)
            out["anchors"] = [e.anchor(_add(e.p, _mul(radial, -e.radius if dim.kind == "diameter" else 0.0))),
                              e.anchor(_add(e.p, _mul(radial, e.radius)))]
        elif dim.kind == "angle":
            a, b = els
            value = angle(a, b)
            vertex, da, db = _anchors_for_angle(a, b)
            out.update(vertex=a.anchor(vertex), dirs=[a.local_dir(da), a.local_dir(db)])
            out["anchors"] = [a.anchor(a.p), b.anchor(b.p)]
        else:
            a, b = els
            value, pa, pb, note = distance(a, b, tol["parallel"])
            out["anchors"] = [a.anchor(pa), b.anchor(pb)]
            if note:
                out["note"] = note
            # a hint for where the viewer puts the dimension line: along the axes when both are parallel axes
            if a.kind == "axis" and b.kind == "axis" and _line_angle(a.d, b.d) <= tol["parallel"]:
                out["along"] = a.local_dir(a.d)
            elif a.kind == "plane" and b.kind == "plane":
                out["along"] = a.local_dir(_unit(_cross(a.d, [0.0, 0.0, 1.0] if abs(a.d[2]) < 0.9
                                                         else [1.0, 0.0, 0.0])))
            out["along_instance"] = a.instance
    except _Fail as exc:
        out.update(status="error", error=f"dimension {dim.name!r}: {exc}")
        return out
    out["value"] = round(value, 6)
    out["text"] = ("⌀" if dim.kind == "diameter" else "R" if dim.kind == "radius" else "") + _fmt(value, out["unit"])
    if dim.value is None:
        out["status"] = "reference"
    else:
        off = abs(value - dim.value)
        out["off"] = round(off, 6)
        out["status"] = "ok" if off <= out["tol"] + 1e-9 else "off"
    return out


def check_constraint(con: Constraint, sources, asm, placements, tol: dict[str, float]) -> dict[str, Any]:
    out: dict[str, Any] = {"name": con.name, "kind": con.kind, "line": con.line, "symbol": SYMBOLS[con.kind],
                           "refs": [r.label() if isinstance(r, Ref) else str(r) for r in (con.a, con.b)]}
    tol_mm = con.tol if con.tol is not None else tol["constraint_distance"]
    tol_deg = con.tol if con.tol is not None else tol["constraint_angle"]
    out["tol"] = {"mm": tol_mm, "deg": tol_deg}
    if con.error:
        out.update(status="error", error=con.error)
        return out
    try:
        a = element(con.a, sources, asm, placements)
        b = element(con.b, sources, asm, placements)
        out["anchors"] = [a.anchor(a.p), b.anchor(b.p)]
        deg = mm = None
        kinds = {a.kind, b.kind}
        if con.kind in ("parallel", "perpendicular"):
            if "point" in kinds:
                raise _Fail(f"{con.kind} relates axes and planes, not a point")
            lines = _line_angle(a.d, b.d)
            mixed = a.kind != b.kind  # an axis and a plane: parallel when the axis is square to the normal
            want_parallel = (con.kind == "parallel") != mixed
            deg = lines if want_parallel else 90.0 - lines
        elif con.kind == "coaxial":
            if a.kind != "axis" or b.kind not in ("axis", "point"):
                raise _Fail("coaxial needs two axes (or an axis and a point, such as a sphere's centre)")
            if b.kind == "axis":
                deg = _line_angle(a.d, b.d)
            mm = max(_len(_sub(b.p, _foot_on_line(b.p, a.p, a.d))),
                     _len(_sub(a.p, _foot_on_line(a.p, b.p, b.d))) if b.kind == "axis" else 0.0)
            out["anchors"] = [a.anchor(a.p), b.anchor(_foot_on_line(a.p, b.p, b.d) if b.kind == "axis" else b.p)]
        else:  # coincident
            if a.kind == "point" or b.kind == "point":
                mm, pa, pb, _ = distance(a, b, tol["parallel"]) if kinds != {"point"} else (
                    _len(_sub(b.p, a.p)), a.p, b.p, None)
                out["anchors"] = [a.anchor(pa), b.anchor(pb)]
            elif kinds == {"axis"}:
                deg = _line_angle(a.d, b.d)
                mm = _len(_sub(b.p, _foot_on_line(b.p, a.p, a.d)))
            elif kinds == {"plane"}:
                deg = _line_angle(a.d, b.d)
                mm = abs(_dot(_sub(b.p, a.p), a.d))
            else:  # an axis in a plane
                ax, pl = (a, b) if a.kind == "axis" else (b, a)
                deg = 90.0 - _line_angle(ax.d, pl.d)
                mm = abs(_dot(_sub(ax.p, pl.p), pl.d))
    except _Fail as exc:
        out.update(status="error", error=f"constraint {con.name!r}: {exc}")
        return out
    off = {}
    if deg is not None:
        off["deg"] = round(deg, 6)
    if mm is not None:
        off["mm"] = round(mm, 6)
    out["off"] = off
    held = (deg is None or deg <= tol_deg + 1e-9) and (mm is None or mm <= tol_mm + 1e-9)
    out["status"] = "ok" if held else "off"
    return out


def _off_text(off: dict[str, float]) -> str:
    bits = []
    if "mm" in off:
        bits.append(f"{off['mm']:.3g} mm")
    if "deg" in off:
        bits.append(f"{off['deg']:.3g}°")
    return " and ".join(bits)


def measure(asm: Assembly, sources: dict[str, Any],
            placements: dict[str, Any]) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Every datum of a placed component, dimension and constraint, and the ``assembly.constraint`` findings."""
    tol = tolerances()
    datums = []
    for name in placements:
        inst = asm.instances.get(name)
        src = sources.get(inst.source) if inst else None
        for dname, fr in sorted(((src.frames if src else None) or {}).items()):
            if fr.get("datum"):
                datums.append({"instance": name, "source": inst.source, "name": dname, "kind": fr.get("kind"),
                               "origin": fr["origin"], "z": fr["z"], "x": fr.get("x")})
    dims = [measure_dimension(d, sources, asm, placements, tol) for d in asm.dimensions.values()]
    cons = [check_constraint(c, sources, asm, placements, tol) for c in asm.constraints.values()]
    findings: list[dict[str, Any]] = []
    for d in dims:
        comps = sorted({a[0] for a in d.get("anchors", [])} or {r.split(" ")[0] for r in d["refs"]})
        if d["status"] == "error":
            findings.append(_finding("error", d["error"], dimension=d["name"], components=comps))
        elif d["status"] == "off":
            unit = "°" if d["unit"] == "deg" else " mm"
            findings.append(_finding(
                "error", f"dimension {d['name']!r} ({' to '.join(d['refs'])}) is {d['value']:.4g}{unit}; it must be "
                f"{d['target']:g}{unit} ±{d['tol']:g}", dimension=d["name"], measured=d["value"], limit=d["target"],
                unit=d["unit"], components=comps))
    for c in cons:
        comps = sorted({a[0] for a in c.get("anchors", [])})
        if c["status"] == "error":
            findings.append(_finding("error", c["error"], constraint=c["name"], components=comps))
        elif c["status"] == "off":
            findings.append(_finding(
                "error", f"constraint {c['name']!r}: {c['refs'][0]} and {c['refs'][1]} are not {c['kind']} "
                f"(off by {_off_text(c['off'])}; holds within {c['tol']['mm']:g} mm and {c['tol']['deg']:g}°)",
                constraint=c["name"], components=comps, measured=c["off"]))
    held = sum(1 for x in dims + cons if x["status"] in ("ok", "reference"))
    if dims or cons:
        findings.append(_finding("info", f"{held} of {len(dims) + len(cons)} dimensions and constraints hold"
                                 + (f"; {len(datums)} datums" if datums else ""), measured=held))
    return {"datums": datums, "dimensions": dims, "constraints": cons}, findings


def _finding(severity: str, message: str, **extra: Any) -> dict[str, Any]:
    from .solve import RULES

    return {"rule": RULE, "severity": severity, "title": RULES[RULE][0], "message": message, **extra}

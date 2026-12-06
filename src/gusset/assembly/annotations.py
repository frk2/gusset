"""Datums, dimensions and constraints: measured at the solved pose. Runs in the kernel worker.

A **reference** is the assembly's own point, axis or plane (``ASSEMBLY.point/axis/plane``, placed from a primary
plane: ``references.py``); ``reference("top")`` names a primary plane. Its anchors are in world coordinates
(instance ``""``).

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
from .frames import FrameError, find, ref_frame
from .measure import MeasureError as _Fail
from .measure import _add, _cross, _dot, _line_angle, _mul, _unit, angle, distance, relation
from .model import Assembly, Constraint, Dimension, Ref

RULE = "assembly.constraint"
SYMBOLS = {"parallel": "∥", "perpendicular": "⊥", "coaxial": "◎", "coincident": "≡"}


def tolerances() -> dict[str, float]:
    from ..processes import data

    return {k: float(v) for k, v in data.load("annotations")["tolerance"].items()}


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
    if ref.kind == "reference":
        return _reference_element(ref, asm)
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
            fr = ref_frame(found["shape"], ref.kind, at, ref.point)
        except FrameError as exc:
            raise _Fail(f"{ref.instance} {ref.kind} {ref.index}: {exc}") from exc
        radius = None if ref.kind == "vertex" or ref.point else _radius(found["shape"])
    world = pose.trsf_frame(pose.mul(trsf, pose.frame_trsf(fr)), fr.get("kind", "frame"))
    kind = fr.get("kind", "frame")
    kind = "point" if kind == "frame" else kind
    return Element(ref, kind, world["origin"], world["z"], trsf, radius)


def _reference_element(ref: Ref, asm: Assembly) -> Element:
    """The assembly's own point, axis or plane, or a primary plane: in world coordinates (its anchors carry the
    instance ``""``, the world)."""
    from OCP.gp import gp_Trsf

    from .references import PRIMARY, primary_frame

    found = asm.references.get(ref.name or "")
    if found is not None:
        fr = found.frame()
    elif ref.name in PRIMARY:
        fr = primary_frame(ref.name)
    else:
        names = ", ".join([*PRIMARY, *sorted(asm.references)])
        raise _Fail(f"the assembly has no reference {ref.name!r} (its references: {names})")
    return Element(ref, fr["kind"], fr["origin"], fr["z"], gp_Trsf())


def references(asm: Assembly) -> list[dict[str, Any]]:
    """The assembly's reference points, axes and planes in world coordinates, as the viewer draws them."""
    out = []
    for r in asm.references.values():
        fr = r.frame()
        out.append({**r.to_dict(), "origin": fr["origin"], "z": fr["z"], "x": fr["x"]})
    return out


# ------------------------------------------------------------------------------------- measurement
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
        deg, mm, anchors = relation(con.kind, a, b, tol["parallel"])
        if anchors is not None:
            out["anchors"] = [a.anchor(anchors[0]), b.anchor(anchors[1])]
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
        comps = sorted({a[0] for a in d.get("anchors", []) if a[0]}
                       or {r.split(" ")[0] for r in d["refs"] if " · " in r or r.endswith("(origin)")})
        if d["status"] == "error":
            findings.append(_finding("error", d["error"], dimension=d["name"], components=comps))
        elif d["status"] == "off":
            unit = "°" if d["unit"] == "deg" else " mm"
            findings.append(_finding(
                "error", f"dimension {d['name']!r} ({' to '.join(d['refs'])}) is {d['value']:.4g}{unit}; it must be "
                f"{d['target']:g}{unit} ±{d['tol']:g}", dimension=d["name"], measured=d["value"], limit=d["target"],
                unit=d["unit"], components=comps))
    for c in cons:
        comps = sorted({a[0] for a in c.get("anchors", []) if a[0]})
        if c["status"] == "error":
            findings.append(_finding("error", c["error"], constraint=c["name"], components=comps))
        elif c["status"] == "off":
            findings.append(_finding(
                "error", f"constraint {c['name']!r}: {c['refs'][0]} and {c['refs'][1]} are not {c['kind']} "
                f"(off by {_off_text(c['off'])}; holds within {c['tol']['mm']:g} mm and {c['tol']['deg']:g}°)",
                constraint=c["name"], components=comps, measured=c["off"]))
    refs = references(asm)
    held = sum(1 for x in dims + cons if x["status"] in ("ok", "reference"))
    if dims or cons:
        findings.append(_finding("info", f"{held} of {len(dims) + len(cons)} dimensions and constraints hold"
                                 + (f"; {len(datums)} datums" if datums else "")
                                 + (f"; {len(refs)} references" if refs else ""), measured=held))
    return {"datums": datums, "references": refs, "dimensions": dims, "constraints": cons}, findings


def _finding(severity: str, message: str, **extra: Any) -> dict[str, Any]:
    from .solve import RULES

    return {"rule": RULE, "severity": severity, "title": RULES[RULE][0], "message": message, **extra}

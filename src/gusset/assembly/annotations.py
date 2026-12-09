"""Datums, dimensions and constraints: measured at the solved pose. Runs in the kernel worker.

A **reference** is the assembly's own point, axis, plane or line (``ASSEMBLY.point/axis/plane/line``, placed on a
primary plane and floating: ``references.py``); ``reference("top")`` names a primary plane. Before anything is
measured, the solver (``refsolve.py``) moves the references so every driving dimension and constraint on them holds
(``solve_references``). Their anchors are in world coordinates (instance ``""``).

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
from .measure import (
    SYMBOLS,
    _add,
    _cross,
    _dot,
    _len,
    _line_angle,
    _mul,
    _sub,
    _unit,
    angle,
    distance,
    ends_of,
    relation,
    symmetric_residual,
    symmetry,
)
from .measure import MeasureError as _Fail
from .model import Assembly, Constraint, Dimension, Ref

RULE = "assembly.constraint"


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
        self.ends: list | None = None  # a reference line's two ends (midpoint, equal)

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
    el = Element(ref, kind, world["origin"], world["z"], trsf, radius)
    if ref.kind == "edge" and not ref.point and kind == "axis":
        el.ends = _line_ends(found["shape"], trsf)  # a straight edge is a line (midpoint, equal length)
    return el


def _line_ends(edge, trsf) -> list | None:
    """A straight edge's two ends in world coordinates, or None (any other edge)."""
    from OCP.GeomAbs import GeomAbs_Line

    curve = BRepAdaptor_Curve(TopoDS.Edge(edge))
    a, b = curve.FirstParameter(), curve.LastParameter()
    if curve.GetType() != GeomAbs_Line or not (math.isfinite(a) and math.isfinite(b)):
        return None
    return [[q.X(), q.Y(), q.Z()] for q in (curve.Value(t).Transformed(trsf) for t in (a, b))]


def _reference_element(ref: Ref, asm: Assembly) -> Element:
    """The assembly's own point, axis, plane or line where the solver put it, or a primary plane: in world
    coordinates (its anchors carry the instance ``""``, the world). A line is measured as the axis through it; a
    point of it (``reference("line_1", "end")``) as a point."""
    from OCP.gp import gp_Trsf

    fr = reference_frame(ref, asm)
    if isinstance(ref.at, str):
        from .references import end_point

        return Element(ref, "point", end_point(fr, ref.at), fr["z"], gp_Trsf())
    el = Element(ref, "axis" if fr["kind"] == "line" else fr["kind"], fr["origin"], fr["z"], gp_Trsf())
    el.line = fr if fr["kind"] == "line" else None
    el.ends = [list(p) for p in fr["ends"]] if fr["kind"] == "line" else None
    return el


def reference_frame(ref: Ref, asm: Assembly) -> dict[str, Any]:
    from .references import BUILTIN, primary_frame

    found = asm.references.get(ref.name or "")
    if found is not None:
        fr = (getattr(asm, "solved_references", None) or {}).get(found.name) or found.frame()
    elif ref.name in BUILTIN:
        fr = primary_frame(ref.name)
    else:
        names = ", ".join([*BUILTIN, *sorted(asm.references)])
        raise _Fail(f"the assembly has no reference {ref.name!r} (its references: {names})")
    if isinstance(ref.at, str) and fr["kind"] != "line":
        raise _Fail(f"{ref.name} is a {fr['kind']}: only a line has a {ref.at}")
    return fr


# --------------------------------------------------------------------------- the floating references
def _floating(ref: Any, asm: Assembly) -> str | None:
    """The name of the assembly's reference this ref moves with, or None (a part, a primary plane)."""
    if isinstance(ref, Ref) and ref.kind == "reference" and ref.name in asm.references:
        return ref.name
    return None


def _simple(ref: Ref, fr: dict[str, Any]):
    from .measure import Simple
    from .references import end_point

    if isinstance(ref.at, str):
        return Simple("point", end_point(fr, ref.at), fr["z"], ref.label())
    ends = [list(p) for p in fr["ends"]] if fr["kind"] == "line" else None
    return Simple("axis" if fr["kind"] == "line" else fr["kind"], fr["origin"], fr["z"], ref.label(), ends)


def _residual(kind: str, refs: tuple[Any, ...], fixed: dict[int, Any], asm: Assembly, target: float | None,
              tol: dict[str, float], constraint: bool, moving: dict[int, tuple[str, Any]] | None = None):
    """The equation's residuals at the references' frames: what measure_dimension or check_constraint would find,
    less the target (mm or degrees). ``moving``: the refs on a component that moves, each as its instance and the
    element in the component's own coordinates (placed by the frames' ``layout.PLACEMENTS``)."""
    from .layout import PLACEMENTS

    moving = moving or {}

    def els(frames):
        out = []
        for i, r in enumerate(refs):
            name = _floating(r, asm)
            if name:
                out.append(_simple(r, frames[name]))
            elif i in moving:
                inst, local = moving[i]
                out.append(_placed(local, frames[PLACEMENTS][inst]))
            else:
                out.append(fixed[i])
        return out

    def residual(frames):
        e = els(frames)
        if constraint and kind == "symmetric":
            return symmetric_residual(e[0], e[1], e[2])
        if constraint:
            exact = _held(kind, e[0], e[1])
            if exact is not None:
                return exact
            deg, mm, _ = relation(kind, e[0], e[1], tol["parallel"])
            return [v for v in (deg, mm) if v is not None]
        if kind == "length":
            fr = frames[_floating(refs[0], asm)]
            return [fr["length"] - target]
        if kind == "angle":
            exact = _held("parallel" if abs(target) < 1e-9 or abs(target - 180) < 1e-9 else "perpendicular"
                          if abs(target - 90) < 1e-9 else "", e[0], e[1])
            return exact if exact is not None else [angle(e[0], e[1]) - target]
        if abs(target) < 1e-9:
            exact = _held("coincident", e[0], e[1])
            if exact is not None:
                return exact
        return [distance(e[0], e[1], tol["parallel"])[0] - target]

    return residual


def _held(kind: str, a, b) -> list[float] | None:
    """A relation as smooth residuals, zero where it holds: vectors where it takes more than one degree of freedom
    (a point on a point takes three, two parallel directions two), so the solver counts what is left right.
    None where ``relation``'s own numbers do."""
    da, db = a.d, b.d
    if kind == "midpoint":
        pt, line = (a, b) if a.kind == "point" else (b, a)
        ends = ends_of(line)
        return _sub(pt.p, _mul(_add(ends[0], ends[1]), 0.5)) if pt.kind == "point" and ends else None
    if kind == "equal":
        ea, eb = ends_of(a), ends_of(b)
        return [_len(_sub(ea[1], ea[0])) - _len(_sub(eb[1], eb[0]))] if ea and eb else None
    if kind == "parallel" and "point" not in (a.kind, b.kind):
        return _cross(da, db) if a.kind == b.kind else [_dot(da, db)]
    if kind == "perpendicular" and "point" not in (a.kind, b.kind):
        return [_dot(da, db)] if a.kind == b.kind else _cross(da, db)
    if kind == "coaxial" and a.kind == "axis" and b.kind in ("axis", "point"):
        off = _sub(b.p, _foot(b.p, a))
        return off if b.kind == "point" else _cross(da, db) + off
    if kind != "coincident":
        return None
    if a.kind == "plane" and b.kind != "plane":
        a, b = b, a
    if a.kind == "point" and b.kind == "point":
        return _sub(a.p, b.p)
    if b.kind == "point" and a.kind == "axis":
        a, b = b, a
    if a.kind == "point":
        return _sub(a.p, _foot(a.p, b)) if b.kind == "axis" else [_dot(_sub(a.p, b.p), b.d)]
    if a.kind == "axis" and b.kind == "axis":
        return _cross(da, db) + _sub(b.p, _foot(b.p, a))
    if a.kind == "plane" and b.kind == "plane":
        return _cross(da, db) + [_dot(_sub(b.p, a.p), da)]
    return [_dot(a.d, b.d), _dot(_sub(a.p, b.p), b.d)]  # an axis in a plane


def _foot(p, line) -> list[float]:
    return _add(line.p, _mul(line.d, _dot(_sub(p, line.p), line.d)))


def _local(el: Element, trsf) -> Any:
    """An element in its component's own coordinates (``_placed`` puts it back at a placement)."""
    from .measure import Simple

    inv = trsf.Inverted()

    def pt(p):
        q = gp_Pnt(*p).Transformed(inv)
        return [q.X(), q.Y(), q.Z()]

    d = gp_Dir(*el.d).Transformed(inv)
    ends = [pt(e) for e in el.ends] if getattr(el, "ends", None) else None
    return Simple(el.kind, pt(el.p), [d.X(), d.Y(), d.Z()], el.label, ends)


def _placed(local: Any, trsf) -> Any:
    from .measure import Simple

    def pt(p):
        q = gp_Pnt(*p).Transformed(trsf)
        return [q.X(), q.Y(), q.Z()]

    d = gp_Dir(*local.d).Transformed(trsf)
    ends = [pt(e) for e in local.ends] if local.ends else None
    return Simple(local.kind, pt(local.p), [d.X(), d.Y(), d.Z()], local.label, ends)


def sketch_basis(on: dict[str, Any], sources: dict[str, Any], asm: Assembly,
                 placements: dict[str, Any]) -> tuple[dict[str, Any], str | None]:
    """The sketch plane of a reference placed on a part's flat face or plane datum, in world coordinates at the solved
    pose (``references.basis``), and what is wrong (None when nothing): a face a rebuild lost, or one that is not flat,
    keeps the plane its signature recorded (its centre and normal), so the reference stays where it was and is an
    error until it is placed again (Q2 of "Sketch on any face")."""
    from .frames import flat_face_frame
    from .model import ref_from
    from .references import basis, on_label

    ref = ref_from(on)
    label = on_label(on)
    trsf = placements.get(ref.instance)
    inst = asm.instances.get(ref.instance)
    src = sources.get(inst.source) if inst is not None else None
    problem = None
    fr = None
    if inst is None:
        problem = f"its plane, {label}, is on {ref.instance!r}, which is not a component of the assembly"
    elif trsf is None:
        problem = f"its plane, {label}: {ref.instance} is not placed (it does not build, or nothing joins it)"
    elif ref.kind == "frame":
        fr = (src.frames if src else {}).get(ref.name)
        if fr is None:
            problem = f"its plane: {ref.instance} has no datum or frame {ref.name!r}"
        elif fr.get("kind") != "plane":
            problem, fr = f"its plane, {label}, is a{'n' if fr.get('kind') == 'axis' else ''} {fr.get('kind')}", None
    elif src is None or src.shape is None:
        problem = f"its plane, {label}: {ref.instance}'s model is not built"
    else:
        found = find(src.shape, "face", ref.index, ref.signature)
        if found["status"] == "lost":
            problem = f"its face, {label}, cannot be found (gone after a rebuild?): place it on a face again"
        else:
            fr = flat_face_frame(found["shape"])
            if fr is None:
                problem = f"its face, {label}, is not flat: place it on a flat face or a plane"
    if fr is not None:
        w = pose.trsf_frame(pose.mul(trsf, pose.frame_trsf(fr)), "plane")
        return basis(w["origin"], w["z"], w.get("x"), on), None
    sig = ref.signature
    center, normal = sig.get("center"), sig.get("normal")
    if center and normal:  # where the face was, as recorded when it was picked
        if trsf is not None:
            w = pose.trsf_frame(pose.mul(trsf, pose.frame_trsf({"origin": list(center), "z": list(normal),
                                                                   "kind": "plane"})), "plane")
            center, normal = w["origin"], w["z"]
        return basis(center, normal, None, on), problem
    return basis([0.0, 0.0, 0.0], [0.0, 0.0, 1.0], None, on), problem


def solve_references(asm: Assembly, sources: dict[str, Any], placements: dict[str, Any],
                     tol: dict[str, float], layout: Any = None) -> dict[str, Any]:
    """Move the references, and with ``layout`` (``layout.Layout``) the components within their freedom, so the
    driving dimensions and constraints on them hold (``refsolve``); keeps the references' frames on
    ``asm.solved_references`` for everything measured after. Returns, per reference, its free and total degrees of
    freedom, and the equations that conflict or cannot be measured; with ``layout``, also ``placements`` (every
    instance's, where the solver put it), ``joint_values`` and ``component_free`` (what each floating component's
    pose and each joint has left). A reference on a part's face or datum sits on that face where the part ends up:
    when the solver moved the part, the references are solved again with every part where it ended up and each
    such reference's sketch plane carried with its part, so it rides along as if sketched there (a second pass: a
    reference never moves a part); one on a reference plane moves with it."""
    from .layout import PLACEMENTS, words
    from .references import plane_basis
    from .refsolve import solve

    groups = {g[0]: g for g in chains(asm).values()}
    unknowns, equations, movers, on_errors = _system(asm, sources, placements, tol, layout)
    result = solve(unknowns, equations, groups, derive=layout.derive if layout is not None and movers else None)
    moved = result.derived.get(PLACEMENTS) or dict(placements)
    refs, again = result, set()  # what places the references; the equations solved again for them
    if layout is not None and _sketched_on_moved(asm, placements, moved):
        unknowns, ref_equations, _, on_errors = _system(asm, sources, moved, tol, None, moved_from=placements)
        refs = solve(unknowns, ref_equations, groups)
        again = {eq.key for eq in ref_equations}
    asm.solved_references = {k: v for k, v in refs.frames.items() if k in asm.references}
    for u in unknowns:  # the sketch plane each reference on a reference plane found there
        if u.host is not None:
            host = refs.frames.get(u.host)
            ref = asm.references[u.name]
            ref.basis = plane_basis(host, ref.on) if host else None
    drives: dict[str, list[str]] = {}
    for eq in equations:  # the components' from the first pass; the references' from the pass that placed them
        if eq.key in result.held:
            for n in eq.names:
                if refs is result or n[:1] in "@~":
                    drives.setdefault(n, []).append(eq.key.split(":", 1)[1])
    if refs is not result:
        for eq in ref_equations:
            if eq.key in refs.held:
                for n in eq.names:
                    drives.setdefault(n, []).append(eq.key.split(":", 1)[1])

    def merged(first: dict[str, str], second: dict[str, str]) -> dict[str, str]:
        return {**{k: v for k, v in first.items() if k not in again}, **second} if again else first

    out = {"free": {**result.free, **refs.free}, "values": {**result.values, **refs.values},
           "conflicts": merged(result.conflicts, refs.conflicts), "errors": merged(result.errors, refs.errors),
           "drives": drives, "equations": {eq.key: [words(n) for n in eq.names] for eq in equations},
           "chain_free": refs.group_free, "on_errors": on_errors,
           "unreached": result.unreached}  # the pass that moves the components says what it did not reach
    if layout is not None:
        out["placements"] = moved
        out["joint_values"] = {n[1:]: {k: round(float(v), 9) + 0.0 for k, v in result.frames[n].items()}
                               for n in movers if n.startswith("~")}
        out["component_free"] = {n: result.free.get(n, 0) for n in movers}
    return out


def _sketched_on_moved(asm: Assembly, before: dict[str, Any], after: dict[str, Any]) -> bool:
    """Whether a reference is sketched on a part's face or datum whose part the solver moved."""
    for r in asm.references.values():
        on = r.on
        if isinstance(on, dict) and on.get("kind") in ("face", "frame"):
            a, b = before.get(on.get("instance")), after.get(on.get("instance"))
            if a is not None and b is not None and _moved(a, b):
                return True
    return False


def _carried(b: dict[str, Any], before: Any, after: Any) -> dict[str, Any]:
    """A sketch plane moved with its part from ``before`` to ``after`` (placements): its own axes and names kept."""
    if before is None or after is None or not _moved(before, after):
        return b
    t = pose.mul(after, pose.inv(before))

    def pt(p):
        q = gp_Pnt(*p).Transformed(t)
        return [round(q.X(), 9) + 0.0, round(q.Y(), 9) + 0.0, round(q.Z(), 9) + 0.0]

    def dr(d):
        q = gp_Dir(*d).Transformed(t)
        return [round(q.X(), 12) + 0.0, round(q.Y(), 12) + 0.0, round(q.Z(), 12) + 0.0]

    return {**b, "origin": pt(b["origin"]), "u": dr(b["u"]), "v": dr(b["v"]), "n": dr(b["n"])}


def _moved(a: Any, b: Any) -> bool:
    return any(abs(x - y) > 1e-12 for x, y in zip(pose.to_list(a), pose.to_list(b), strict=True))


def _system(asm: Assembly, sources: dict[str, Any], placements: dict[str, Any], tol: dict[str, float], layout: Any,
            moved_from: dict[str, Any] | None = None) -> tuple[list[Any], list[Any], set[str], dict[str, str]]:
    """The solver's unknowns and equations with the components at ``placements`` (and, with ``layout``, moving within
    their freedom): the references' sketch planes found there. With ``moved_from`` (where the solver moved the
    components from), a sketch plane on a part's face or datum is found where its part started and carried by the
    part's move, so ``near`` keeps its place on the part. Also the components' unknowns' names and what is wrong
    with each reference's plane."""
    from .references import GeometryError, names_of, place, plane_basis, start
    from .refsolve import Equation, Unknown

    unknowns = []
    on_errors: dict[str, str] = {}
    for r in asm.references.values():
        on = r.on
        r.basis = None
        if isinstance(on, dict) and on.get("kind") == "reference":
            spec = dict(r.spec)

            def on_plane(x, host_frame, spec=spec, on=on):
                return place({**spec, "basis": plane_basis(host_frame, on)}, x)

            host = on.get("name")
            if host in asm.references:
                unknowns.append(Unknown(r.name, start(spec), on_plane, host=host))
                continue
            on_errors[r.name] = f"its plane, {host!r}, is not a reference plane of the assembly"
            r.basis = plane_basis({"origin": [0.0, 0.0, 0.0], "z": [0.0, 0.0, 1.0]}, on)
        elif isinstance(on, dict):
            r.basis, problem = sketch_basis(on, sources, asm, placements if moved_from is None else moved_from)
            if moved_from is not None:
                r.basis = _carried(r.basis, moved_from.get(on.get("instance")), placements.get(on.get("instance")))
            if problem:
                on_errors[r.name] = problem
        names = names_of(r.spec)
        held = [w for w in (r.along if r.kind == "axis" and r.along not in ("normal", "free") else None, r.about)
                if w]
        if any(w not in names for w in held):
            on_errors.setdefault(r.name, f"{held[0]!r} is not one of its plane's own axes, {names[0]} and "
                                         f"{names[1]}: it is taken as {names[0]}")
            fix = {"along": names[0]} if r.kind == "axis" else {"about": names[0]}
            spec = {**r.spec, **fix}
        else:
            spec = r.spec
        try:
            unknowns.append(Unknown(r.name, start(spec), lambda x, spec=spec: place(spec, x)))
        except GeometryError as exc:
            on_errors.setdefault(r.name, str(exc))
    items: list[tuple[int, str, Any]] = [(d.line or 0, "dimension", d) for d in asm.dimensions.values()]
    items += [(c.line or 0, "constraint", c) for c in asm.constraints.values()]
    equations = []
    movers: set[str] = set()
    for _line, what, item in sorted(items, key=lambda t: t[0]):
        refs = tuple(item.refs)
        if item.error or (what == "dimension" and (item.value is None or item.kind in ("diameter", "radius"))):
            continue
        each: list[set[str]] = []  # what moves each ref
        moving: dict[int, tuple[str, Any]] = {}
        try:
            fixed = {}
            for i, r in enumerate(refs):
                if _floating(r, asm):
                    each.append({_floating(r, asm)})
                    continue
                el = element(r, sources, asm, placements)
                inst = r.instance if isinstance(r, Ref) and r.kind != "reference" else ""
                ways = layout.movers(inst) if layout is not None and inst else []
                each.append(set(ways))
                if ways:
                    moving[i] = (inst, _local(el, placements[inst]))
                else:
                    fixed[i] = el
        except _Fail:
            continue  # measured as an error after
        # a component's pose or joint that moves every side alike moves them together and changes nothing the
        # equation measures (two points of one component, two components on one joint): not an unknown of it
        together = set.intersection(*each) if len(each) > 1 else set()
        names = set().union(*each) - {n for n in together if n[:1] in "@~"}  # a reference's ends move apart
        if not names:
            continue
        movers.update(n for n in names if n[:1] in "@~")
        equations.append(Equation(f"{what}:{item.name}", tuple(sorted(names)), _residual(
            item.kind, refs, fixed, asm, item.value if what == "dimension" else None, tol, what == "constraint",
            moving)))
    if layout is not None:
        unknowns += layout.unknowns(movers)
    return unknowns, equations, movers, on_errors


def references(asm: Assembly, solved: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """The assembly's reference points, axes, planes and lines in world coordinates where the solver put them, as
    the viewer draws them, with the degrees of freedom each has left (``free``: 0 is fixed)."""
    from .references import free as total

    solved = solved or {}
    out = []
    for r in asm.references.values():
        fr = reference_frame(Ref("", "reference", name=r.name), asm)
        left = (solved.get("free") or {}).get(r.name, total(r.spec))
        item = {**r.to_dict(), "origin": fr["origin"], "z": fr["z"], "x": fr["x"], "dof": total(r.spec),
                "free": left, "status": "fixed" if left == 0 else "free",
                "driven_by": (solved.get("drives") or {}).get(r.name, [])}
        if fr["kind"] == "line":
            item.update(ends=fr["ends"], length=fr["length"])
        if r.basis is not None:
            item["basis"] = {k: (list(v) if isinstance(v, tuple) else v) for k, v in r.basis.items()}
        problem = (solved.get("on_errors") or {}).get(r.name)
        if problem:
            item["error"] = f"{r.kind} {r.name!r}: {problem}"
        out.append(item)
    groups = chains(asm)
    for item in out:
        if item["name"] in groups:
            item["chain"] = groups[item["name"]]
            first = groups[item["name"]][0]
            item["chain_free"] = (solved.get("chain_free") or {}).get(
                first, sum(total(r.spec) for r in asm.references.values() if r.name in groups[first]))
    return out


def chains(asm: Assembly) -> dict[str, list[str]]:
    """The reference lines joined end to end by coincident constraints (one end of each on one end of the other),
    as the Line tool writes a chain: each such line's chain, its lines in file order. A line joined to no other
    line is in none. The viewer draws, selects and lists a chain as one line."""
    lines = [r.name for r in asm.references.values() if r.spec.get("kind") == "line"]
    parent = {n: n for n in lines}

    def root(n: str) -> str:
        while parent[n] != n:
            parent[n] = parent[parent[n]]
            n = parent[n]
        return n

    def end(ref: Any) -> str | None:
        if (isinstance(ref, Ref) and ref.kind == "reference" and ref.name in parent
                and ref.at in ("start", "end")):
            return ref.name
        return None

    for con in asm.constraints.values():
        if con.kind != "coincident" or con.error:
            continue
        a, b = end(con.a), end(con.b)
        if a and b and a != b:
            parent[root(a)] = root(b)
    groups: dict[str, list[str]] = {}
    for n in lines:
        groups.setdefault(root(n), []).append(n)
    return {n: g for g in groups.values() if len(g) > 1 for n in g}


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
    # what it measures, as references: a component's tree row lights the dimensions with an end on it
    out["targets"] = [r.to_dict() for r in dim.refs if isinstance(r, Ref)]
    if dim.value is not None:
        out["target"] = dim.value
        out["tol"] = dim.tol if dim.tol is not None else tol["angle" if dim.kind == "angle" else "distance"]
    if dim.error:
        out.update(status="error", error=dim.error)
        return out
    try:
        els = [element(r, sources, asm, placements) for r in dim.refs]
        if dim.kind == "length":
            line = getattr(els[0], "line", None)
            if line is None:
                raise _Fail(f"{els[0].label} is not a reference line: a length is of a line")
            value = line["length"]
            out["anchors"] = [els[0].anchor(line["ends"][0]), els[0].anchor(line["ends"][1])]
            out["along_instance"] = ""
        elif dim.kind in ("diameter", "radius"):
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
    if dim.at is not None:  # the user's place for its value: in the first ref's component's coordinates
        out["place"] = [els[0].instance, list(dim.at)]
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
    # what it relates, as references (the mirror last): the viewport lights them while it is selected
    out["targets"] = [r.to_dict() for r in (con.a, con.b, con.about) if isinstance(r, Ref)]
    if con.about is not None:
        out["about"] = con.about.label() if isinstance(con.about, Ref) else str(con.about)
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
        if con.kind == "symmetric":
            m = element(con.about, sources, asm, placements)
            deg, mm, anchors = symmetry(a, b, m)
            # where the badge goes: on the mirror, between the two (the foot of their middle on it)
            mid = _mul(_add(anchors[0], anchors[1]), 0.5)
            on = (_sub(mid, _mul(m.d, _dot(_sub(mid, m.p), m.d))) if m.kind == "plane"
                  else _add(m.p, _mul(m.d, _dot(_sub(mid, m.p), m.d))))
            out["mirror"] = m.anchor(on)
        else:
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


def measure(asm: Assembly, sources: dict[str, Any], placements: dict[str, Any],
            solved: dict[str, Any] | None = None) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Every datum of a placed component, dimension and constraint, and the ``assembly.constraint`` findings.
    ``solved``: ``solve_references``' result when the kernel already solved (and moved the components)."""
    tol = tolerances()
    if solved is None:
        solved = solve_references(asm, sources, placements, tol)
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
    for what, table in (("dimension", dims), ("constraint", cons)):
        for x in table:
            key = f"{what}:{x['name']}"
            moves = solved["equations"].get(key)
            if moves:
                x["drives"] = moves  # the references it places (Edit value acts directly: no part changes)
            if key in solved.get("unreached", {}) and x["status"] != "error":
                x["unreached"] = solved["unreached"][key]  # a part with freedom left did not get there: a target
                continue
            if key in solved["conflicts"] and x["status"] != "error":
                if not any(m in asm.references for m in moves or []):
                    # only components could move for it and their joints cannot reach it: a target the model must
                    # meet (the agent changes the parts or joints), as one between fixed things
                    x["unreached"] = f"{', '.join(moves or [])} cannot move so it holds"
                    continue
                x.update(status="error", error=f"{what} {x['name']!r} over-defines {', '.join(moves or [])}: "
                                               f"{solved['conflicts'][key]}")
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
                "error", f"constraint {c['name']!r}: {c['refs'][0]} and {c['refs'][1]} are not {c['kind']}"
                + (f" about {c['about']}" if c.get("about") else "") + " "
                f"(off by {_off_text(c['off'])}; holds within {c['tol']['mm']:g} mm and {c['tol']['deg']:g}°)",
                constraint=c["name"], components=comps, measured=c["off"]))
    refs = references(asm, solved)
    for item in refs:
        if item.get("error"):
            comps = [item["on"]["instance"]] if isinstance(item.get("on"), dict) and item["on"].get("instance") else []
            findings.append(_finding("error", item["error"], reference=item["name"], components=comps))
    groups = chains(asm)
    for c in cons:  # a coincident that joins two lines of one chain: the viewer shows the chain as one line
        con = asm.constraints.get(c["name"])
        ends = [r.name for r in (con.a, con.b) if isinstance(r, Ref) and r.kind == "reference"
                and r.at in ("start", "end") and r.name in groups] if con is not None and con.kind == "coincident" else []
        if len(ends) == 2 and ends[1] in groups[ends[0]]:
            c["joins_chain"] = True
    held = sum(1 for x in dims + cons if x["status"] in ("ok", "reference"))
    if dims or cons:
        findings.append(_finding("info", f"{held} of {len(dims) + len(cons)} dimensions and constraints hold"
                                 + (f"; {len(datums)} datums" if datums else "")
                                 + (f"; {len(refs)} references" if refs else ""), measured=held))
    return {"datums": datums, "references": refs, "dimensions": dims, "constraints": cons}, findings


def _finding(severity: str, message: str, **extra: Any) -> dict[str, Any]:
    from .solve import RULES

    return {"rule": RULE, "severity": severity, "title": RULES[RULE][0], "message": message, **extra}


# ------------------------------------------------------------------------------------- redundancy
# What a joint of each type holds between its own two frames, for every value of its free motion: a rigid joint
# every relation that holds now, a revolute, slider or cylindrical joint the frames' axes on one line, a ball joint
# their points together.
JOINT_HOLDS = {"rigid": ("parallel", "perpendicular", "coaxial", "coincident"), "revolute": ("parallel", "coaxial"),
               "linear": ("parallel", "coaxial"), "cylindrical": ("parallel", "coaxial"), "ball": ("coincident",)}
_SIZE = ("diameter", "radius")


def _refs_of(asm: Assembly) -> list[Ref]:
    """Every ref a joint, fastener, dimension or constraint names."""
    out: list[Ref] = []
    for j in asm.joints.values():
        out += [r for r in (j.a, j.b) if isinstance(r, Ref)]
        for key in ("hole", "seat"):
            side = (j.fasten or {}).get(key)
            if isinstance(side, dict) and side.get("kind") == "frame":
                out.append(Ref(side["instance"], "frame", name=side.get("name")))
    for d in asm.dimensions.values():
        out += [r for r in d.refs if isinstance(r, Ref)]
    for c in asm.constraints.values():
        out += [r for r in c.refs if isinstance(r, Ref)]
    return out


def _same_element(a: dict[str, Any], b: dict[str, Any], mm: float = 1e-3) -> bool:
    """Two datums of one source that are the same axis, plane or point."""
    kind = a.get("kind")
    if kind != b.get("kind"):
        return False
    pa, pb, da, db = a["origin"], b["origin"], _unit(a["z"]), _unit(b["z"])
    off = _sub(pb, pa)
    if kind == "axis":
        if max(abs(v) for v in _cross(da, db)) > 1e-6:
            return False
        return math.dist(off, _mul(da, _dot(off, da))) <= mm
    if kind == "plane":
        return max(abs(v) for v in _cross(da, db)) <= 1e-6 and abs(_dot(off, da)) <= mm
    return math.dist(pa, pb) <= mm


def redundant(asm: Assembly, sources: dict[str, Any], annotations: dict[str, Any],
              joints: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The datums, dimensions and constraints that define nothing the rest does not: a datum nothing uses or that
    repeats another, a dimension that measures what another already does, a constraint the part's own geometry
    or a joint already holds. Each is ``{"what", "name", "why"}`` (a datum's name is ``source · datum``, its
    ``source`` the part or component that names it). Information for the agent, never an error: the fewest that
    define the model are what it adds on its own (the gusset-task skill)."""
    out: list[dict[str, Any]] = []
    # datums: of every source with a placed instance
    used = {(asm.instances[r.instance].source, r.name) for r in _refs_of(asm)
            if r.kind == "frame" and r.instance in asm.instances}
    placed = {d["source"] for d in annotations.get("datums") or []}
    for source in sorted(placed):
        src = sources.get(source)
        datums = [(n, fr) for n, fr in ((src.frames if src else None) or {}).items() if fr.get("datum")]
        for i, (name, fr) in enumerate(datums):
            twin = next((n for n, f in datums[:i] if _same_element(f, fr)), None)
            if twin is not None:
                why = f"the same {fr.get('kind')} as datum {twin}"
            elif (source, name) not in used:
                why = "no joint, dimension or constraint uses it"
            else:
                continue
            out.append({"what": "datum", "name": f"{source} · {name}", "source": source, "datum": name, "why": why})
    # dimensions: two that measure the same thing (the same refs, a diameter and a radius of one round face)
    measured = {d["name"]: d for d in annotations.get("dimensions") or []}
    seen: dict[tuple[str, frozenset[str]], Dimension] = {}
    for d in sorted(asm.dimensions.values(), key=lambda x: (x.value is None, x.line or 0)):
        if d.error or measured.get(d.name, {}).get("status") == "error":
            continue
        key = ("size" if d.kind in _SIZE else d.kind, frozenset(r.id if isinstance(r, Ref) else str(r) for r in d.refs))
        first = seen.get(key)
        if first is None:
            seen[key] = d
        elif d.value is None or first.value is None or _target(first) == _target(d):
            out.append({"what": "dimension", "name": d.name, "why": f"measures what {first.name} does"})
    # constraints: both on one component, or between the two frames of a joint that holds that relation
    status = {c["name"]: c.get("status") for c in annotations.get("constraints") or []}
    holding = {j["name"] for j in joints if j.get("status") in ("ok", "loop_ok")}
    for c in asm.constraints.values():
        if (c.error or status.get(c.name) != "ok" or not (isinstance(c.a, Ref) and isinstance(c.b, Ref))
                or c.about is not None):
            continue
        if c.a.kind != "reference" and c.b.kind != "reference" and c.a.instance == c.b.instance:
            out.append({"what": "constraint", "name": c.name,
                        "why": f"both are on {c.a.instance}: its own geometry holds it"})
            continue
        pair = {c.a.id, c.b.id}
        joint = next((j for j in asm.joints.values() if j.name in holding and isinstance(j.a, Ref)
                      and isinstance(j.b, Ref) and {j.a.id, j.b.id} == pair and c.kind in JOINT_HOLDS.get(j.type, ())),
                     None)
        if joint is not None:
            out.append({"what": "constraint", "name": c.name, "why": f"the {joint.type} joint {joint.name} holds it"})
    return out


def _target(d: Dimension) -> float | None:
    """A size dimension's target as a diameter, so a diameter and a radius of one face compare."""
    return None if d.value is None else d.value * (2 if d.kind == "radius" else 1)

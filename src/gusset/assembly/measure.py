"""Measuring between points, axes and planes: pure math, no OCP, shared by the kernel (``annotations``) and the
viewer's Dimension tool (its live value before the kernel measures the added dimension).

An element is anything with ``kind`` (``point``, ``axis`` or ``plane``), ``p`` (a point on it), ``d`` (a unit
direction: an axis' direction, a plane's normal) and ``label``, in one coordinate system; a reference line is an axis
with ``ends`` (its two end points), which ``midpoint`` and ``equal`` need.

``symmetric`` relates three: two elements of one kind mirrored about a plane, or about an axis or line (a half turn
about it, which is a sketch's centreline mirror when all three lie in one plane): ``symmetry``.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

# each constraint kind's badge (``ASSEMBLY.constrain``)
SYMBOLS = {"parallel": "∥", "perpendicular": "⊥", "coaxial": "◎", "coincident": "≡", "midpoint": "⊙",
           "equal": "=", "symmetric": "⇋"}


class MeasureError(ValueError):
    """There is no such measurement between these two elements (a distance between planes that cross)."""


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
    """Degrees between two directions, 0..180 (atan2: exact near 0 and 180, where the solver works)."""
    return math.degrees(math.atan2(_len(_cross(a, b)), _dot(a, b)))


def _line_angle(a, b) -> float:
    """Degrees between two lines (unsigned directions), 0..90."""
    t = _angle(a, b)
    return min(t, 180.0 - t)


def _foot_on_line(p, o, d) -> list[float]:
    return _add(o, _mul(d, _dot(_sub(p, o), d)))


def _foot_on_plane(p, o, n) -> list[float]:
    return _sub(p, _mul(n, _dot(_sub(p, o), n)))


@dataclass
class Simple:
    """A plain element (the viewer's picks)."""

    kind: str
    p: list[float]
    d: list[float]
    label: str = ""
    ends: list | None = None  # a reference line's two ends


def ends_of(e) -> list | None:
    """A reference line's two ends, or None (anything else)."""
    ends = getattr(e, "ends", None)
    return [list(ends[0]), list(ends[1])] if ends else None


def _mid(ends) -> list[float]:
    return _mul(_add(ends[0], ends[1]), 0.5)


# ------------------------------------------------------------------------------------- measurement
def distance(a, b, parallel_deg: float) -> tuple[float, list[float], list[float], str | None]:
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
            raise MeasureError(f"{ax.label} crosses {pl.label} (not parallel to it): there is no distance between them")
        foot = _foot_on_plane(ax.p, pl.p, pl.d)
        pa, pb = (ax.p, foot) if a is ax else (foot, ax.p)
        return _len(_sub(foot, ax.p)), pa, pb, None
    if _line_angle(a.d, b.d) > parallel_deg:
        raise MeasureError(f"{a.label} and {b.label} are not parallel planes: there is no distance between them")
    foot = _foot_on_plane(a.p, b.p, b.d)
    return _len(_sub(foot, a.p)), a.p, foot, None


def angle(a, b) -> float:
    """Degrees between two axes (0..90), two planes (between their normals, 0..180) or an axis and a plane
    (0..90)."""
    if "point" in (a.kind, b.kind):
        raise MeasureError("an angle is between two axes or planes, not a point")
    if a.kind == "plane" and b.kind == "plane":
        return _angle(a.d, b.d)
    if a.kind == "axis" and b.kind == "axis":
        return _line_angle(a.d, b.d)
    return 90.0 - _line_angle(a.d, b.d)


def relation(kind: str, a, b, parallel_deg: float) -> tuple[float | None, float | None, tuple | None]:
    """How far ``a`` and ``b`` are from the constraint ``kind`` (parallel, perpendicular, coaxial, coincident,
    midpoint, equal): (degrees off or None, mm off or None, the two points to draw it between or None for the
    elements' own)."""
    deg = mm = anchors = None
    kinds = {a.kind, b.kind}
    if kind == "midpoint":
        pt, line = (a, b) if a.kind == "point" else (b, a)
        ends = ends_of(line)
        if pt.kind != "point" or not ends:
            raise MeasureError("midpoint needs a point and a reference line (the point at the line's middle)")
        mid = _mid(ends)
        mm = _len(_sub(pt.p, mid))
        anchors = (pt.p, mid) if pt is a else (mid, pt.p)
        return deg, mm, anchors
    if kind == "equal":
        ea, eb = ends_of(a), ends_of(b)
        if not ea or not eb:
            raise MeasureError("equal needs two reference lines (equal length)")
        mm = abs(_len(_sub(ea[1], ea[0])) - _len(_sub(eb[1], eb[0])))
        return deg, mm, (_mid(ea), _mid(eb))
    if kind in ("parallel", "perpendicular"):
        if "point" in kinds:
            raise MeasureError(f"{kind} relates axes and planes, not a point")
        lines = _line_angle(a.d, b.d)
        mixed = a.kind != b.kind  # an axis and a plane: parallel when the axis is square to the normal
        want_parallel = (kind == "parallel") != mixed
        deg = lines if want_parallel else 90.0 - lines
    elif kind == "coaxial":
        if a.kind != "axis" or b.kind not in ("axis", "point"):
            raise MeasureError("coaxial needs two axes (or an axis and a point, such as a sphere's centre)")
        if b.kind == "axis":
            deg = _line_angle(a.d, b.d)
        mm = max(_len(_sub(b.p, _foot_on_line(b.p, a.p, a.d))),
                 _len(_sub(a.p, _foot_on_line(a.p, b.p, b.d))) if b.kind == "axis" else 0.0)
        anchors = (a.p, _foot_on_line(a.p, b.p, b.d) if b.kind == "axis" else b.p)
    else:  # coincident
        if a.kind == "point" or b.kind == "point":
            mm, pa, pb, _ = distance(a, b, parallel_deg) if kinds != {"point"} else (
                _len(_sub(b.p, a.p)), a.p, b.p, None)
            anchors = (pa, pb)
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
    return deg, mm, anchors


def what_fits(a, b, parallel_deg: float, tol_mm: float, tol_deg: float) -> dict:
    """What the Dimension tool offers for two picks: ``dimension`` (distance or angle) with its value, and the
    constraints that hold between them now."""
    out: dict = {}
    try:
        if "point" not in (a.kind, b.kind) and _line_angle(a.d, b.d) > parallel_deg and not (
                {a.kind, b.kind} == {"axis", "plane"} and abs(90.0 - _line_angle(a.d, b.d)) <= parallel_deg):
            out["dimension"] = {"kind": "angle", "value": angle(a, b), "unit": "deg"}
        else:
            value, pa, pb, note = distance(a, b, parallel_deg)
            out["dimension"] = {"kind": "distance", "value": value, "unit": "mm", "points": [pa, pb],
                                **({"note": note} if note else {})}
    except (MeasureError, ZeroDivisionError) as exc:
        out["error"] = str(exc)
    held = []
    for kind in ("parallel", "perpendicular", "coaxial", "coincident", "midpoint", "equal"):
        try:
            deg, mm, _ = relation(kind, a, b, parallel_deg)
        except MeasureError:
            continue
        if (deg is None or deg <= tol_deg + 1e-9) and (mm is None or mm <= tol_mm + 1e-9):
            held.append(kind)
    if "coaxial" in held or "coincident" in held:
        held = [k for k in held if k != "parallel"]  # coaxial or coincident says it already
    if "coincident" in held and "coaxial" in held:
        held.remove("coaxial")
    out["constraints"] = held
    return out


# ------------------------------------------------------------------------------------------ symmetric
def _mirror_point(p, m) -> list[float]:
    """``p`` mirrored about the plane or axis ``m``."""
    if m.kind == "plane":
        return _sub(p, _mul(m.d, 2 * _dot(_sub(p, m.p), m.d)))
    return _sub(_mul(_foot_on_line(p, m.p, m.d), 2.0), p)


def _mirror_dir(d, m) -> list[float]:
    if m.kind == "plane":
        return _sub(d, _mul(m.d, 2 * _dot(d, m.d)))
    return _sub(_mul(m.d, 2 * _dot(d, m.d)), d)


def symmetric_pair(a, b) -> bool:
    """Whether two elements can be symmetric: two points, two axes (or lines) or two planes."""
    return a.kind == b.kind


def can_mirror(m) -> bool:
    """Whether an element is one two others can be symmetric about: a plane, an axis or a line."""
    return m.kind in ("plane", "axis")


def _check_symmetric(a, b, m) -> None:
    if not can_mirror(m):
        raise MeasureError(f"symmetric is about a plane, axis or line, not a {m.kind} ({m.label})")
    if not symmetric_pair(a, b):
        raise MeasureError(f"symmetric relates two of one kind (two points, two axes or lines, two planes), not a "
                           f"{a.kind} and a {b.kind}")


def _line_ends(a, b, m) -> tuple[list, list] | None:
    """Two reference lines: a's ends mirrored, matched to b's ends the nearer way round."""
    ea, eb = ends_of(a), ends_of(b)
    if not ea or not eb:
        return None
    ma = [_mirror_point(p, m) for p in ea]
    if _len(_sub(ma[0], eb[1])) + _len(_sub(ma[1], eb[0])) < _len(_sub(ma[0], eb[0])) + _len(_sub(ma[1], eb[1])):
        ma = ma[::-1]
    return ma, eb


def symmetric_residual(a, b, m) -> list[float]:
    """Smooth residuals, zero where ``b`` is ``a`` mirrored about ``m`` (the solver's equation): a vector per point,
    so the solver counts the freedom it takes."""
    _check_symmetric(a, b, m)
    if a.kind == "point":
        return _sub(b.p, _mirror_point(a.p, m))
    lines = _line_ends(a, b, m)
    if lines is not None:
        ma, eb = lines
        return _sub(eb[0], ma[0]) + _sub(eb[1], ma[1])
    pa, da = _mirror_point(a.p, m), _mirror_dir(a.d, m)
    if a.kind == "axis":
        return _cross(da, b.d) + _sub(pa, _foot_on_line(pa, b.p, b.d))
    return _cross(da, b.d) + [_dot(_sub(pa, b.p), b.d)]


def symmetry(a, b, m) -> tuple[float | None, float | None, tuple]:
    """How far ``a`` and ``b`` are from symmetric about ``m``: (degrees off or None, mm off, the two points to draw
    it between: a's and b's, their middle on the mirror)."""
    _check_symmetric(a, b, m)
    deg = None
    if a.kind == "point":
        mm = _len(_sub(b.p, _mirror_point(a.p, m)))
        return deg, mm, (a.p, b.p)
    lines = _line_ends(a, b, m)
    if lines is not None:
        ma, eb = lines
        mm = max(_len(_sub(eb[0], ma[0])), _len(_sub(eb[1], ma[1])))
        return deg, mm, (_mid(ends_of(a)), _mid(ends_of(b)))
    pa, da = _mirror_point(a.p, m), _mirror_dir(a.d, m)
    deg = _line_angle(da, b.d)
    if a.kind == "axis":
        mm = _len(_sub(pa, _foot_on_line(pa, b.p, b.d)))
        return deg, mm, (a.p, _foot_on_line(pa, b.p, b.d))
    mm = abs(_dot(_sub(pa, b.p), b.d))
    return deg, mm, (a.p, _foot_on_plane(pa, b.p, b.d))


def mirror_of(refs: list) -> int | None:
    """Of three elements, the index of the one the other two can be symmetric about (the last that fits), or
    None."""
    for i in (2, 1, 0):
        rest = [e for j, e in enumerate(refs) if j != i]
        if can_mirror(refs[i]) and symmetric_pair(*rest):
            return i
    return None


# --------------------------------------------------------------------------------- two references
def _line(e) -> bool:
    return e.kind == "axis" and bool(ends_of(e))


def constraint_options(a, b) -> list[dict]:
    """The constraints that relate these two elements, as a CAD sketch offers them for a pair (decided with Faraz on
    2026-12-07, Scratchpad mockup "Constrain two references"): each ``{"kind", "label", "symbol"}``, ``kind`` the
    constraint written (``ASSEMBLY.constrain``) and ``label`` its name for this pair (two axes on one line are
    Concentric, two lines Collinear, a point on a plane On plane)."""
    pa, pb = a.kind == "point", b.kind == "point"
    out: list[tuple[str, str]] = []
    if pa and pb:
        out = [("coincident", "Coincident")]
    elif pa or pb:
        other = b if pa else a
        if other.kind == "plane":
            out = [("coincident", "On plane")]
        elif _line(other):
            out = [("coincident", "On line"), ("midpoint", "Midpoint")]
        else:
            out = [("coincident", "On axis")]
    elif a.kind == "plane" and b.kind == "plane":
        out = [("parallel", "Parallel"), ("perpendicular", "Perpendicular"), ("coincident", "Coincident")]
    elif "plane" in (a.kind, b.kind):
        out = [("parallel", "Parallel"), ("perpendicular", "Perpendicular"), ("coincident", "In plane")]
    else:
        lines = _line(a) or _line(b)
        out = [("parallel", "Parallel"), ("perpendicular", "Perpendicular"),
               ("coincident", "Collinear") if lines else ("coaxial", "Concentric")]
        if _line(a) and _line(b):
            out.append(("equal", "Equal length"))
    return [{"kind": k, "label": label, "symbol": SYMBOLS[k]} for k, label in out]



def pair_offer(a, b, parallel_deg: float, tol_mm: float, tol_deg: float, movable: bool,
               changeable: bool = True) -> dict:
    """What the selection bar offers for two selected things (references, datums, a primary plane, the Origin, a
    part's face, edge or vertex): ``constraints``, each with whether it ``holds`` now, and ``dimensions`` (a distance
    where there is one, an angle between two directions), each with its value now. ``movable``: one of them is the
    assembly's own reference, which the solver moves, so every constraint adds directly. Between two fixed things
    (parts' faces, edges, vertices and datums) every constraint of the pair is offered too (decided with Faraz on
    2026-12-08, Scratchpad mockup "Constrain any two", Q1 A): one that holds now adds directly (a target the parts
    must keep), one that does not is ``agent`` (the agent changes the model so it holds, in a task). ``changeable``
    False (the Origin and the primary planes alone: nothing can change them) offers only what holds now."""
    options = []
    for opt in constraint_options(a, b):
        try:
            deg, mm, _ = relation(opt["kind"], a, b, parallel_deg)
        except (MeasureError, ZeroDivisionError):
            continue
        holds = (deg is None or deg <= tol_deg + 1e-9) and (mm is None or mm <= tol_mm + 1e-9)
        if movable or holds or changeable:
            options.append({**opt, "holds": holds, "agent": not (movable or holds)})
    dims = []
    try:
        value, pa, pb, note = distance(a, b, parallel_deg)
        if not note:  # skew axes: their nearest approach is no dimension to place them by
            dims.append({"kind": "distance", "value": value, "unit": "mm", "points": [pa, pb]})
    except (MeasureError, ZeroDivisionError):
        pass
    if "point" not in (a.kind, b.kind):
        dims.append({"kind": "angle", "value": angle(a, b), "unit": "deg"})
    out = {"constraints": options, "dimensions": dims}
    if symmetric_pair(a, b):  # three picks: the mirror is picked after (Symmetric…)
        out["symmetric"] = {"kind": "symmetric", "label": "Symmetric…", "symbol": SYMBOLS["symmetric"]}
    return out

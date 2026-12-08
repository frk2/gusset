"""Reference geometry: the assembly's own points, axes, planes and lines, each placed on a primary plane and left
floating. Pure Python.

The three **primary planes** are the assembly's (world) planes through the origin, Z up: **Top** (XY, normal +Z),
**Front** (XZ, normal -Y: the front view looks along +Y) and **Right** (YZ, normal +X). Each has two in-plane axes,
``u`` and ``v`` (Top: X and Y; Front: X and Z; Right: Y and Z), so a point on it is ``(u, v)``. The **origin** is
the assembly's point where the three meet (``reference("origin")``, ``"ref:origin"``): fixed, like the planes. The
primary planes and the origin are built in: every project has them, also one with no part yet (decided with Faraz on
2026-12-07: references and dimensions start in an empty project).

A reference is placed on one of them (``ASSEMBLY.point/axis/plane/line`` in assembly.py, the toolbar's Point, Axis,
Plane and Line in the app). The plane holds it; what the plane leaves free floats (decided with Faraz on
2026-12-06, Scratchpad mockup "Floating references"):

* a **point** lies on the plane: 2 free (its position on it);
* an **axis** is square to the plane (``along="normal"``, the default) or lies in it (``along`` one of the plane's
  own axes, its starting direction): 2 free either way (a position, or an offset and an angle in the plane);
* a **plane** is parallel to it (1 free: its offset) or tilts about one of its axes (``about``; 2 free: its offset
  and its angle);
* a **line**, a segment, lies on the plane: 4 free (each end's position on it).

``near`` is only where it starts (where the user clicked): the kernel's solver (``refsolve.py``) moves each reference
the least it can so every driving dimension and constraint on it holds, re-solved on every model change. A file
written before references floated (``at=``, ``offset=``, ``tilt=``) reads as the same start; a point's, axis's or
line's ``offset`` moves the plane that holds it.
"""

from __future__ import annotations

import math
import re
from typing import Any

KINDS = ("point", "axis", "plane", "line")
ENDS = ("start", "mid", "end")  # the points of a line that a dimension can pick: reference("line_1", "start")
AXES = {"x": (1.0, 0.0, 0.0), "y": (0.0, 1.0, 0.0), "z": (0.0, 0.0, 1.0)}
PRIMARY: dict[str, dict[str, Any]] = {
    "top": {"label": "Top", "plane": "XY", "u": "x", "v": "y", "n": (0.0, 0.0, 1.0)},
    "front": {"label": "Front", "plane": "XZ", "u": "x", "v": "z", "n": (0.0, -1.0, 0.0)},
    "right": {"label": "Right", "plane": "YZ", "u": "y", "v": "z", "n": (1.0, 0.0, 0.0)},
}
ORIGIN = "origin"  # the built-in point at (0, 0, 0), where the primary planes meet
BUILTIN = (*PRIMARY, ORIGIN)  # names every assembly has: no reference of its own may use one
DEFAULT_LINE = ((0.0, 0.0), (50.0, 0.0))


class GeometryError(ValueError):
    pass


def _num(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def _pair(v: Any) -> bool:
    return isinstance(v, (list, tuple)) and len(v) == 2 and all(_num(x) for x in v)


def _rotate(v, axis, deg: float) -> tuple[float, float, float]:
    """``v`` turned ``deg`` degrees about the unit ``axis`` (right hand)."""
    a = math.radians(deg)
    c, s = math.cos(a), math.sin(a)
    kx, ky, kz = axis
    dot = kx * v[0] + ky * v[1] + kz * v[2]
    cross = (ky * v[2] - kz * v[1], kz * v[0] - kx * v[2], kx * v[1] - ky * v[0])
    return tuple(round(v[i] * c + cross[i] * s + axis[i] * dot * (1 - c), 12) + 0.0 for i in range(3))


def in_plane(on: str) -> tuple[str, str]:
    """The primary plane's own two axes (``u``, ``v``), as world axis letters."""
    p = PRIMARY[on]
    return p["u"], p["v"]


def check(kind: str, on: Any, near: Any = None, along: Any = None, about: Any = None, *, at: Any = None,
          offset: Any = 0.0, tilt: Any = 0.0) -> dict[str, Any]:
    """The arguments made whole and checked; raises ``GeometryError`` with what is wrong. ``at``, ``offset`` and
    ``tilt`` are the fixed placement of a file written before references floated: they read as ``near``."""
    if kind not in KINDS:
        raise GeometryError(f"a reference is one of {', '.join(KINDS)}, got {kind!r}")
    if not isinstance(on, str) or on.lower() not in PRIMARY:
        raise GeometryError(f"{kind}: on must be a primary plane, {', '.join(map(repr, PRIMARY))}, got {on!r}")
    on = on.lower()
    u, v = in_plane(on)
    label = PRIMARY[on]["label"]
    offset = 0.0 if offset is None else offset
    tilt = 0.0 if tilt is None else tilt
    if not _num(offset):
        raise GeometryError(f"{kind}: offset must be a number (mm), got {offset!r}")
    if not _num(tilt):
        raise GeometryError(f"{kind}: tilt must be a number (degrees), got {tilt!r}")
    if at is not None and not _pair(at):
        raise GeometryError(f"{kind}: at must be ({u}, {v}) on the {label} plane, got {at!r}")
    out: dict[str, Any] = {"kind": kind, "on": on}
    if kind in ("point", "axis"):
        near = at if near is None else near
        near = (0.0, 0.0) if near is None else near
        if not _pair(near):
            raise GeometryError(f"{kind}: near must be ({u}, {v}) on the {label} plane, got {near!r}")
        out["near"] = (float(near[0]), float(near[1]))
    if kind == "axis":
        along = "normal" if along is None else along
        if along not in ("normal", u, v):
            raise GeometryError(f"axis: along must be 'normal', {u!r} or {v!r} (the {label} plane's own axes), "
                                f"got {along!r}")
        out["along"] = along
    elif along is not None:
        raise GeometryError(f"{kind}: along is for an axis")
    if kind == "line":
        near = DEFAULT_LINE if near is None else near
        if not (isinstance(near, (list, tuple)) and len(near) == 2 and all(_pair(p) for p in near)):
            raise GeometryError(f"line: near must be its two ends on the {label} plane, (({u}, {v}), ({u}, {v})), "
                                f"got {near!r}")
        out["near"] = tuple((float(p[0]), float(p[1])) for p in near)
    if kind == "plane":
        if about is None and tilt:
            about = u
        if about is not None and about not in (u, v):
            raise GeometryError(f"plane: about must be {u!r} or {v!r} (the {label} plane's own axes), got {about!r}")
        if near is None:
            near = offset if about is None else (offset, tilt)
        if about is None:
            if not _num(near):
                raise GeometryError(f"plane: near must be its offset from the {label} plane (mm), got {near!r}")
            out["near"] = float(near)
        else:
            if _num(near):
                near = (near, tilt)
            if not _pair(near):
                raise GeometryError(f"plane: near must be (offset mm, tilt °) for a plane that tilts about "
                                    f"{about!r}, got {near!r}")
            out["near"] = (float(near[0]), float(near[1]))
        out["about"] = about
    else:
        if about is not None or tilt:
            raise GeometryError(f"{kind}: tilt and about are for a plane")
        out["offset"] = float(offset)  # the plane that holds it, moved (a file from before references floated)
    return out


def free(spec: dict[str, Any]) -> int:
    """How many degrees of freedom the reference has on its plane, before any dimension."""
    return len(start(spec))


def start(spec: dict[str, Any]) -> list[float]:
    """The reference's free values where it starts (``near``): the solver's unknowns, in mm and degrees."""
    kind, near = spec["kind"], spec["near"]
    if kind == "point" or (kind == "axis" and spec["along"] == "normal"):
        return [near[0], near[1]]
    if kind == "axis":  # its offset in the plane, square to it, and its angle from the plane's u axis
        theta = _start_angle(spec)
        t = math.radians(theta)
        return [-near[0] * math.sin(t) + near[1] * math.cos(t), theta]
    if kind == "plane":
        return [near] if spec.get("about") is None else [near[0], near[1]]
    return [near[0][0], near[0][1], near[1][0], near[1][1]]


def _start_angle(spec: dict[str, Any]) -> float:
    return 0.0 if spec["along"] == in_plane(spec["on"])[0] else 90.0


def _on(spec: dict[str, Any], a: float, b: float, w: float = 0.0) -> list[float]:
    p = PRIMARY[spec["on"]]
    u, v, n = AXES[p["u"]], AXES[p["v"]], p["n"]
    return [round(a * u[i] + b * v[i] + w * n[i], 9) + 0.0 for i in range(3)]


def _unit(a) -> list[float]:
    n = math.sqrt(sum(x * x for x in a))
    return [x / n for x in a] if n > 1e-12 else []


def place(spec: dict[str, Any], x: list[float] | None = None) -> dict[str, Any]:
    """The reference in world coordinates at the free values ``x`` (default: where it starts): ``kind``,
    ``origin``, ``z`` (an axis's or line's direction, a plane's normal) and ``x`` (a direction in a plane, or square
    to an axis); a line also has ``ends`` and ``length``."""
    x = start(spec) if x is None else [float(t) for t in x]
    kind = spec["kind"]
    p = PRIMARY[spec["on"]]
    u, v, n = list(AXES[p["u"]]), list(AXES[p["v"]]), list(p["n"])
    w = spec.get("offset", 0.0)
    if kind == "point" or (kind == "axis" and spec["along"] == "normal"):
        return {"kind": kind, "origin": _on(spec, x[0], x[1], w), "z": n, "x": u}
    if kind == "axis":
        t0 = math.radians(_start_angle(spec))
        along0 = spec["near"][0] * math.cos(t0) + spec["near"][1] * math.sin(t0)  # where on the line it is drawn
        t = math.radians(x[1])
        c, s = math.cos(t), math.sin(t)
        origin = _on(spec, along0 * c - x[0] * s, along0 * s + x[0] * c, w)
        d = [round(c * u[i] + s * v[i], 12) + 0.0 for i in range(3)]
        return {"kind": "axis", "origin": origin, "z": d, "x": n}
    if kind == "plane":
        if spec.get("about") is None:
            return {"kind": "plane", "origin": [round(x[0] * n[i], 9) + 0.0 for i in range(3)], "z": n, "x": u}
        pivot = AXES[spec["about"]]
        z = list(_rotate(n, pivot, x[1]))
        return {"kind": "plane", "origin": [round(x[0] * z[i], 9) + 0.0 for i in range(3)], "z": z, "x": list(pivot)}
    a, b = _on(spec, x[0], x[1], w), _on(spec, x[2], x[3], w)
    d = _unit([b[i] - a[i] for i in range(3)]) or u
    side = [n[1] * d[2] - n[2] * d[1], n[2] * d[0] - n[0] * d[2], n[0] * d[1] - n[1] * d[0]]
    length = math.dist(a, b)
    return {"kind": "line", "origin": a, "z": d, "x": side, "ends": [a, b], "length": round(length, 9)}


def frame(kind: str, on: str, near: Any = None, along: str | None = None, about: str | None = None, **legacy: Any
          ) -> dict[str, Any]:
    """The reference where it starts, in world coordinates (``place``)."""
    return place(check(kind, on, near, along, about, **legacy))


def end_point(fr: dict[str, Any], at: str) -> list[float]:
    """A line's ``start``, ``mid`` or ``end`` (world)."""
    a, b = fr["ends"]
    if at == "start":
        return list(a)
    if at == "end":
        return list(b)
    return [(a[i] + b[i]) / 2 for i in range(3)]


def primary_frame(on: str) -> dict[str, Any]:
    """A built-in reference in world coordinates: a primary plane through the origin, or the origin itself (a point,
    its ``z`` up and ``x`` along X)."""
    if on == ORIGIN:
        return {"kind": "point", "origin": [0.0, 0.0, 0.0], "z": [0.0, 0.0, 1.0], "x": [1.0, 0.0, 0.0]}
    return place(check("plane", on, 0.0))


def builtin_name(name: str) -> str:
    """A built-in reference's name in words: ``Top plane``, ``Origin``."""
    return "Origin" if name == ORIGIN else f"{PRIMARY[name]['label']} plane"


AUTO_NAME = re.compile(r"(point|axis|plane|line)_[0-9]+")


def named(name: str) -> bool:
    """Whether a reference carries a name the user gave it. One left blank gets an id of its kind and a number
    (``point_3``, ``line_12``): it is unnamed, so the viewport draws no tag for it (decided with Faraz on 2026-12-08,
    Scratchpad mockup "References: dots, one-line chains, no auto names")."""
    return bool(name) and name not in BUILTIN and AUTO_NAME.fullmatch(name) is None


def title(kind: str) -> str:
    """An unnamed reference's name in words: ``Point``, ``Line``."""
    return str(kind or "reference").capitalize()


def label(name: str, at: str | None = None) -> str:
    """How a reference is named in words: a primary plane by its label (``Top plane``), the origin as ``Origin``,
    else its name (and the end of a line: ``line_1 start``)."""
    base = builtin_name(name) if name in BUILTIN else name
    return f"{base} {at}" if at else base

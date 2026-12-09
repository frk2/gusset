"""Reference geometry: the assembly's own points, axes, planes and lines, each placed on a plane and left floating.
Pure Python.

The three **primary planes** are the assembly's (world) planes through the origin, Z up: **Top** (XY, normal +Z),
**Front** (XZ, normal -Y: the front view looks along +Y) and **Right** (YZ, normal +X). Each has two in-plane axes,
``u`` and ``v`` (Top: X and Y; Front: X and Z; Right: Y and Z), so a point on it is ``(u, v)``. The **origin** is
the assembly's point where the three meet (``reference("origin")``, ``"ref:origin"``): fixed, like the planes. The
primary planes and the origin are built in: every project has them, also one with no part yet (decided with Faraz on
2026-12-07: references and dimensions start in an empty project).

A reference is placed on one of them (``ASSEMBLY.point/axis/plane/line`` in assembly.py, the toolbar's Point, Axis,
Plane and Line in the app), or on any other flat thing: a part's flat face (``face("bracket", 7, ...)``), a part's plane
datum (``datum("arm", "centre")``) or a reference plane of the assembly's own defined before it
(``reference("plane_1")``). That plane is the reference's **sketch plane** (its ``basis``): it follows the face, the
datum or the plane when the part changes or moves, and a face a rebuild loses is an error (decided with Faraz on
2026-12-08, Scratchpad mockup "Sketch on any face", all four answers A). A sketch plane parallel to a primary plane
takes that plane's own axes (Top: X and Y); a slanted one has ``u`` along its longest straight edge (a datum's or a
reference plane's own x) and ``v`` across it, so ``along`` and ``about`` name ``"u"`` or ``"v"`` there. Its origin is
the world origin's foot on it, so on a face parallel to Top ``near=(40, 10)`` is X 40, Y 10.

The plane holds it; what the plane leaves free floats (decided with Faraz on 2026-12-06, Scratchpad mockup
"Floating references"):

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


ON_KINDS = ("face", "frame", "reference")  # a sketch plane besides a primary one: a flat face, a plane datum, a plane
LETTERS = ("x", "y", "z", "u", "v")  # what along and about can name before the sketch plane is known (a face's)


class GeometryError(ValueError):
    pass


def _dot(a, b) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _cross(a, b) -> list[float]:
    return [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]]


def on_value(on: Any) -> str | dict[str, Any]:
    """What a reference is placed on, made whole: a primary plane's name, or a ref as a dict (a face, a part's datum or
    frame, or the assembly's own reference plane, ``{"kind": "reference", "name": ...}``). A ``Ref`` (assembly.py's
    ``face(...)``) reads as its dict; a name that is not a primary plane's is a reference plane's. Raises
    ``GeometryError``."""
    if hasattr(on, "to_dict"):
        on = on.to_dict()
    if isinstance(on, str):
        if on.lower() in PRIMARY:
            return on.lower()
        if on.lower() == ORIGIN or not on:
            raise GeometryError(f"on must be a plane, got {on!r}")
        return {"instance": "", "kind": "reference", "name": on}
    if isinstance(on, dict) and on.get("kind") in ON_KINDS:
        if on["kind"] == "reference":
            name = on.get("name")
            if name in PRIMARY:
                return name
            if not isinstance(name, str) or not name or name == ORIGIN or on.get("at") is not None:
                raise GeometryError(f"on must be a plane, got reference {name!r}" + (f" {on['at']}" if on.get("at")
                                                                                       else ""))
            return {"instance": "", "kind": "reference", "name": name}
        if on["kind"] == "face" and (on.get("point") or isinstance(on.get("index"), bool)
                                     or not isinstance(on.get("index"), int)):
            raise GeometryError(f"on: a face needs its index, got {on!r}")
        return {k: v for k, v in on.items() if k != "at"}
    raise GeometryError(f"on must be a primary plane, {', '.join(map(repr, PRIMARY))}, a part's flat face, a plane "
                        f"datum or a reference plane, got {on!r}")


def on_label(on: Any) -> str:
    """The sketch plane in words: ``Top``, ``bracket face 7``, ``arm · centre``, ``plane_1``; ``free`` for an axis on
    no plane (``free_axis``)."""
    if on is None:
        return "free"
    if isinstance(on, str):
        return PRIMARY[on]["label"] if on in PRIMARY else on
    kind = on.get("kind")
    if kind == "reference":
        return str(on.get("name"))
    if kind == "face":
        return f"{on.get('instance')} face {on.get('index')}"
    return f"{on.get('instance')} · {on.get('name')}"


def on_key(on: Any) -> str:
    """A sketch plane's key, as the tools and the viewer name it: ``top``, ``face:bracket/7``, ``reference:plane_1``,
    ``datum:arm/centre``."""
    if on is None:
        return ""
    if isinstance(on, str):
        return on
    kind = on.get("kind")
    if kind == "face":
        return f"face:{on.get('instance')}/{on.get('index')}"
    if kind == "reference":
        return f"reference:{on.get('name')}"
    return f"datum:{on.get('instance')}/{on.get('name')}"


def on_text(on: Any) -> str:
    """A sketch plane as the service's tools take it: ``top``, ``bracket/face/7``, ``ref:plane_1``,
    ``arm/datum/centre``."""
    if on is None:
        return ""
    if isinstance(on, str):
        return on
    kind = on.get("kind")
    if kind == "face":
        return f"{on.get('instance')}/face/{on.get('index')}"
    if kind == "reference":
        return f"ref:{on.get('name')}"
    return f"{on.get('instance')}/datum/{on.get('name')}"


def basis(point, normal, u_hint=None, on: Any = None) -> dict[str, Any]:
    """A sketch plane through ``point`` with ``normal``: ``origin`` (the world origin's foot on it), ``u``, ``v``
    (its own axes), ``n`` and ``names`` (the axes' names). Parallel to a primary plane it takes that plane's axes and
    names (``x``, ``y``); else ``u`` is ``u_hint`` laid in the plane (a face's longest straight edge, a datum's x),
    or the world axis that lies most in it, its largest part positive, and ``v`` is ``n`` x ``u`` (Q4 of "Sketch on
    any face")."""
    n = _unit(list(normal))
    if not n:
        raise GeometryError("a sketch plane needs a normal")
    for p in PRIMARY.values():
        if abs(abs(_dot(n, p["n"])) - 1.0) < 1e-7:
            u, v, names = list(AXES[p["u"]]), list(AXES[p["v"]]), (p["u"], p["v"])
            n = [float(round(c)) + 0.0 for c in n]
            break
    else:
        u = []
        if u_hint is not None:
            u = _unit([u_hint[i] - n[i] * _dot(u_hint, n) for i in range(3)])
        if not u:
            ax = max(AXES.values(), key=lambda a: 1.0 - abs(_dot(a, n)))
            u = _unit([ax[i] - n[i] * _dot(ax, n) for i in range(3)])
        big = max(range(3), key=lambda i: abs(u[i]))
        if u[big] < 0:
            u = [-c for c in u]
        v, names = _unit(_cross(n, u)), ("u", "v")
    w = _dot(point, n)
    return {"origin": [round(w * c, 9) + 0.0 for c in n], "u": [round(c, 12) + 0.0 for c in u],
            "v": [round(c, 12) + 0.0 for c in v], "n": [round(c, 12) + 0.0 for c in n], "names": names,
            "on": on, "label": on_label(on) if on is not None else "", "key": on_key(on) if on is not None else ""}


def primary_basis(on: str) -> dict[str, Any]:
    p = PRIMARY[on]
    return {"origin": [0.0, 0.0, 0.0], "u": list(AXES[p["u"]]), "v": list(AXES[p["v"]]), "n": list(p["n"]),
            "names": (p["u"], p["v"]), "on": on, "label": p["label"], "key": on}


def plane_basis(fr: dict[str, Any], on: Any = None) -> dict[str, Any]:
    """The sketch plane of a plane frame (a reference plane where the solver put it, a datum): its own x as ``u``."""
    return basis(fr["origin"], fr["z"], fr.get("x"), on)


def basis_of(spec: dict[str, Any]) -> dict[str, Any]:
    """The reference's sketch plane: its ``basis`` (found by the kernel, or the tool) or its primary plane's."""
    b = spec.get("basis")
    if b is not None:
        return b
    on = spec.get("on")
    if isinstance(on, str) and on in PRIMARY:
        return primary_basis(on)
    raise GeometryError(f"{spec.get('kind', 'reference')} on {on_label(on)}: its plane is not known here")


def names_of(spec: dict[str, Any]) -> tuple[str, str]:
    """The sketch plane's own axes' names, ``x``/``y`` on Top, ``u``/``v`` on a slanted face. Before the plane is known
    (a face's, in a file just read), the names ``along`` or ``about`` give, else ``u``/``v``."""
    on = spec.get("on")
    if spec.get("basis") is not None:
        return tuple(spec["basis"]["names"])
    if isinstance(on, str) and on in PRIMARY:
        return in_plane(on)
    return ("u", "v")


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
    if kind == "axis" and on is None:
        return free_axis(near, along)
    try:
        on = on_value(on)
    except GeometryError as exc:
        raise GeometryError(f"{kind}: {exc}") from None
    primary = isinstance(on, str)
    u, v = in_plane(on) if primary else ("u", "v")
    label = on_label(on)
    own = (u, v) if primary else LETTERS  # a face's own axes are known only where its plane is (the kernel)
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
        if along not in ("normal", *own):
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
        if about is not None and about not in own:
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


def _triple(v: Any) -> bool:
    return isinstance(v, (list, tuple)) and len(v) == 3 and all(_num(x) for x in v)


def free_axis(near: Any, along: Any = None) -> dict[str, Any]:
    """An axis on no plane (``on=None``), made from geometry (requested by Faraz on 2026-12-08, Scratchpad mockup
    "Axis from geometry"): ``near`` = ((x, y, z), (dx, dy, dz)), a point it starts through and its direction, in
    world coordinates. 4 free (two to move it across itself, two to turn it): the constraints the Axis tool writes
    with it (coaxial with a round face, coincident with a point, parallel to an edge...) hold it."""
    if along not in (None, "normal", "free"):
        raise GeometryError(f"axis: along is for an axis on a plane, got {along!r} for one on none")
    if not (isinstance(near, (list, tuple)) and len(near) == 2 and _triple(near[0]) and _triple(near[1])):
        raise GeometryError(f"axis: on no plane, near must be ((x, y, z), (dx, dy, dz)), a point and its direction, "
                            f"got {near!r}")
    d = _unit([float(c) for c in near[1]])
    if not d:
        raise GeometryError("axis: its direction (dx, dy, dz) must not be zero")
    p = tuple(round(float(c), 9) + 0.0 for c in near[0])
    return {"kind": "axis", "on": None, "near": (p, tuple(round(c, 12) + 0.0 for c in d)), "along": "free",
            "offset": 0.0}


def is_free(spec: dict[str, Any]) -> bool:
    """An axis on no plane (``free_axis``)."""
    return spec.get("kind") == "axis" and spec.get("on") is None


def _across(d) -> tuple[list[float], list[float]]:
    """Two unit directions square to ``d`` and to each other (``u`` from the world axis most square to it)."""
    k = min(range(3), key=lambda i: abs(d[i]))
    e = [0.0, 0.0, 0.0]
    e[k] = 1.0
    u = _unit([e[i] - d[k] * d[i] for i in range(3)])
    v = [d[1] * u[2] - d[2] * u[1], d[2] * u[0] - d[0] * u[2], d[0] * u[1] - d[1] * u[0]]
    return u, v


def free(spec: dict[str, Any]) -> int:
    """How many degrees of freedom the reference has on its plane, before any dimension."""
    return len(start(spec))


def start(spec: dict[str, Any]) -> list[float]:
    """The reference's free values where it starts (``near``): the solver's unknowns, in mm and degrees."""
    kind, near = spec["kind"], spec["near"]
    if is_free(spec):  # moved across itself (mm) and turned (degrees) from where it starts
        return [0.0, 0.0, 0.0, 0.0]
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
    return 90.0 if spec["along"] == names_of(spec)[1] else 0.0


def _on(spec: dict[str, Any], a: float, b: float, w: float = 0.0) -> list[float]:
    bs = basis_of(spec)
    o, u, v, n = bs["origin"], bs["u"], bs["v"], bs["n"]
    return [round(o[i] + a * u[i] + b * v[i] + w * n[i], 9) + 0.0 for i in range(3)]


def _unit(a) -> list[float]:
    n = math.sqrt(sum(x * x for x in a))
    return [x / n for x in a] if n > 1e-12 else []


def place(spec: dict[str, Any], x: list[float] | None = None) -> dict[str, Any]:
    """The reference in world coordinates at the free values ``x`` (default: where it starts): ``kind``,
    ``origin``, ``z`` (an axis's or line's direction, a plane's normal) and ``x`` (a direction in a plane, or square
    to an axis); a line also has ``ends`` and ``length``."""
    x = start(spec) if x is None else [float(t) for t in x]
    kind = spec["kind"]
    if is_free(spec):
        p0, d0 = list(spec["near"][0]), list(spec["near"][1])
        u, v = _across(d0)
        ta, tb = math.tan(math.radians(x[2])), math.tan(math.radians(x[3]))
        d = _unit([d0[i] + ta * u[i] + tb * v[i] for i in range(3)])
        origin = [round(p0[i] + x[0] * u[i] + x[1] * v[i], 9) + 0.0 for i in range(3)]
        side, _ = _across(d)
        return {"kind": "axis", "origin": origin, "z": [round(c, 12) + 0.0 for c in d], "x": side}
    bs = basis_of(spec)
    o, u, v, n = bs["origin"], list(bs["u"]), list(bs["v"]), list(bs["n"])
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
            return {"kind": "plane", "origin": [round(o[i] + x[0] * n[i], 9) + 0.0 for i in range(3)], "z": n, "x": u}
        pivot = v if spec["about"] == bs["names"][1] else u
        z = list(_rotate(n, pivot, x[1]))
        return {"kind": "plane", "origin": [round(o[i] + x[0] * z[i], 9) + 0.0 for i in range(3)], "z": z,
                "x": list(pivot)}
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

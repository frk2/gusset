"""Reference geometry: the assembly's own points, axes and planes, each placed from a primary plane. Pure Python.

The three **primary planes** are the assembly's (world) planes through the origin, Z up: **Top** (XY, normal +Z),
**Front** (XZ, normal -Y: the front view looks along +Y) and **Right** (YZ, normal +X). Each has two in-plane axes,
``u`` and ``v`` (Top: X and Y; Front: X and Z; Right: Y and Z), so a point on it is ``at = (u, v)``.

A reference is placed from one of them (``ASSEMBLY.plane/axis/point`` in assembly.py, the toolbar's Point, Axis and
Plane in the app):

* a **plane**: the primary plane moved ``offset`` mm along its normal, tilted ``tilt`` degrees about one of its own
  axes (``about``: ``"x"``, ``"y"`` or ``"z"``, in the plane; default its first);
* an **axis**: through ``at`` on the plane (and ``offset`` off it), ``along`` its normal (default) or one of its own
  axes;
* a **point**: at ``at`` on the plane, ``offset`` off it.

The kernel measures dimensions and constraints to them like datums (``assembly/annotations.py``); the viewer draws
them and previews a new one with these same numbers, so what the bar shows is what is saved.
"""

from __future__ import annotations

import math
from typing import Any

KINDS = ("point", "axis", "plane")
AXES = {"x": (1.0, 0.0, 0.0), "y": (0.0, 1.0, 0.0), "z": (0.0, 0.0, 1.0)}
PRIMARY: dict[str, dict[str, Any]] = {
    "top": {"label": "Top", "plane": "XY", "u": "x", "v": "y", "n": (0.0, 0.0, 1.0)},
    "front": {"label": "Front", "plane": "XZ", "u": "x", "v": "z", "n": (0.0, -1.0, 0.0)},
    "right": {"label": "Right", "plane": "YZ", "u": "y", "v": "z", "n": (1.0, 0.0, 0.0)},
}


class GeometryError(ValueError):
    pass


def _num(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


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


def check(kind: str, on: Any, at: Any = None, offset: Any = 0.0, along: Any = None, tilt: Any = 0.0,
          about: Any = None) -> dict[str, Any]:
    """The arguments made whole and checked; raises ``GeometryError`` with what is wrong."""
    if kind not in KINDS:
        raise GeometryError(f"a reference is one of {', '.join(KINDS)}, got {kind!r}")
    if not isinstance(on, str) or on.lower() not in PRIMARY:
        raise GeometryError(f"{kind}: on must be a primary plane, {', '.join(map(repr, PRIMARY))}, got {on!r}")
    on = on.lower()
    u, v = in_plane(on)
    if at is None:
        at = (0.0, 0.0)
    if not (isinstance(at, (list, tuple)) and len(at) == 2 and all(_num(x) for x in at)):
        raise GeometryError(f"{kind}: at must be ({u}, {v}) on the {PRIMARY[on]['label']} plane, got {at!r}")
    if not _num(offset):
        raise GeometryError(f"{kind}: offset must be a number (mm), got {offset!r}")
    out: dict[str, Any] = {"kind": kind, "on": on, "at": (float(at[0]), float(at[1])), "offset": float(offset)}
    if kind == "axis":
        along = "normal" if along is None else along
        if along not in ("normal", u, v):
            raise GeometryError(f"axis: along must be 'normal', {u!r} or {v!r} (the {PRIMARY[on]['label']} plane's "
                                 f"own axes), got {along!r}")
        out["along"] = along
    elif along is not None:
        raise GeometryError(f"{kind}: along is for an axis")
    if kind == "plane":
        if not _num(tilt):
            raise GeometryError(f"plane: tilt must be a number (degrees), got {tilt!r}")
        about = u if about is None else about
        if about not in (u, v):
            raise GeometryError(f"plane: about must be {u!r} or {v!r} (the {PRIMARY[on]['label']} plane's own "
                                 f"axes), got {about!r}")
        out.update(tilt=float(tilt), about=about)
    elif (tilt or 0.0) != 0.0 or about is not None:
        raise GeometryError(f"{kind}: tilt and about are for a plane")
    return out


def frame(kind: str, on: str, at=None, offset: float = 0.0, along: str | None = None, tilt: float = 0.0,
          about: str | None = None) -> dict[str, Any]:
    """The reference in world coordinates: ``kind``, ``origin``, ``z`` (an axis's direction, a plane's normal) and
    ``x`` (a direction in a plane, or square to an axis)."""
    a = check(kind, on, at, offset, along, tilt, about)
    p = PRIMARY[a["on"]]
    u, v, n = AXES[p["u"]], AXES[p["v"]], p["n"]
    origin = tuple(round(a["at"][0] * u[i] + a["at"][1] * v[i] + a["offset"] * n[i], 9) + 0.0 for i in range(3))
    if kind == "plane":
        pivot = AXES[a["about"]]
        z = _rotate(n, pivot, a["tilt"])
        x = pivot
    elif kind == "axis":
        z = n if a["along"] == "normal" else AXES[a["along"]]
        x = u if a["along"] != p["u"] else n
    else:
        z, x = n, u
    return {"kind": kind, "origin": list(origin), "z": list(z), "x": list(x)}


def primary_frame(on: str) -> dict[str, Any]:
    return frame("plane", on)


def label(name: str) -> str:
    """How a reference is named in words: a primary plane by its label (``Top plane``), else its name."""
    return f"{PRIMARY[name]['label']} plane" if name in PRIMARY else name

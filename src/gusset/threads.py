"""Cosmetic threads: where a part's or component's threads are, for the viewer to draw. Runs in the kernel worker.

A thread is not in Gusset's B-rep: a machined ``tap()`` drills the tap drill, a turned ``thread()`` records the spec
on a plain diameter, and a catalog screw or nut is built plain (bd_warehouse's ``simple``: the screw's threaded
length at its minor diameter, the nut's bore at its major). Here each thread becomes a descriptor that the viewer
draws as ridges on that surface (``app/cosmetics.py``). The ridges stand on the surface's free side (out of a screw,
into a hole), so nothing in the part hides them. It is a cosmetic: never part of a part's B-rep, DFM, mass, BOM or
STEP, never an error, never pickable, and hidden by the view bar's Cosmetics toggle.

A descriptor is in the part's or component's own coordinates::

    {"spec": "M5", "origin": [x, y, z], "axis": [dx, dy, dz], "length": 8.0, "radius": 2.1,
     "pitch": 0.8, "internal": True, "hand": "right"}

``origin`` is on the axis where the thread starts, ``axis`` runs along the thread, ``radius`` is the B-rep
surface's (the tap drill's, a turned diameter's, a simple screw's minor, a nut's major).
"""

from __future__ import annotations

import math
from typing import Any

from .processes import data

_TOL = 0.02  # mm: a cylinder this close in radius and axis is the thread's surface
_GAP = 0.05  # mm: cylinder faces this close along the axis are one thread


def _unit(v) -> tuple[float, float, float]:
    x, y, z = (float(c) for c in v)
    n = math.sqrt(x * x + y * y + z * z) or 1.0
    return (x / n, y / n, z / n)


def descriptor(spec: str, origin, axis, length: float, radius: float, pitch: float, internal: bool,
               hand: str = "right") -> dict[str, Any]:
    return {"spec": str(spec), "origin": [round(float(c), 6) for c in origin],
            "axis": [round(c, 9) + 0.0 for c in _unit(axis)], "length": round(float(length), 6),
            "radius": round(float(radius), 6), "pitch": float(pitch), "internal": bool(internal),
            "hand": "left" if str(hand).lower().startswith("l") else "right"}


def spans(shape, origin, axis, radius: float, tol: float = _TOL) -> list[tuple[float, float]]:
    """Where cylinder faces of ``shape`` of ``radius`` about the line (``origin``, ``axis``) lie along it: merged
    ranges of the axial coordinate ``t`` (``origin`` is t = 0), sorted."""
    from OCP.BRepAdaptor import BRepAdaptor_Surface
    from OCP.BRepTools import BRepTools
    from OCP.GeomAbs import GeomAbs_Cylinder
    from OCP.TopAbs import TopAbs_FACE
    from OCP.TopExp import TopExp_Explorer
    from OCP.TopoDS import TopoDS

    shape = getattr(shape, "wrapped", shape)
    ox, oy, oz = (float(c) for c in origin)
    ax = _unit(axis)
    found: list[tuple[float, float]] = []
    exp = TopExp_Explorer(shape, TopAbs_FACE)
    while exp.More():
        face = TopoDS.Face(exp.Current())
        exp.Next()
        surf = BRepAdaptor_Surface(face)
        if surf.GetType() != GeomAbs_Cylinder:
            continue
        cyl = surf.Cylinder()
        if abs(cyl.Radius() - radius) > tol:
            continue
        a = cyl.Axis()
        d, p = a.Direction(), a.Location()
        dot = d.X() * ax[0] + d.Y() * ax[1] + d.Z() * ax[2]
        if abs(dot) < 1 - 1e-6:
            continue
        # the cylinder's axis must pass through the thread's axis
        rx, ry, rz = p.X() - ox, p.Y() - oy, p.Z() - oz
        along = rx * ax[0] + ry * ax[1] + rz * ax[2]
        off = math.sqrt(max(rx * rx + ry * ry + rz * rz - along * along, 0.0))
        if off > tol:
            continue
        _u0, _u1, v0, v1 = BRepTools.UVBounds_s(face)
        t0, t1 = sorted((along + v0 * dot, along + v1 * dot))
        found.append((t0, t1))
    merged: list[tuple[float, float]] = []
    for t0, t1 in sorted(found):
        if merged and t0 <= merged[-1][1] + _GAP:
            merged[-1] = (merged[-1][0], max(merged[-1][1], t1))
        else:
            merged.append((t0, t1))
    return merged


def along(shape, spec: str, origin, axis, radius: float, pitch: float, internal: bool, *,
          length: float | None = None, hand: str = "right") -> list[dict[str, Any]]:
    """The thread on ``shape``'s cylinder of ``radius`` about (``origin``, ``axis``): from where the first such
    surface starts along ``axis``, for ``length`` (default: to its end), never past the surface. None found: []."""
    found = spans(shape, origin, axis, radius)
    if not found or pitch <= 0:
        return []
    t0, t1 = found[0]
    if length is not None:
        t1 = min(t1, t0 + float(length))
    if t1 - t0 < pitch / 2:
        return []
    ax = _unit(axis)
    start = [float(o) + t0 * a for o, a in zip(origin, ax, strict=True)]
    return [descriptor(spec, start, ax, t1 - t0, radius, pitch, internal, hand)]


def every(shape, spec: str, origin, axis, radius: float, pitch: float, internal: bool,
          hand: str = "right") -> list[dict[str, Any]]:
    """A thread on each run of ``shape``'s cylinder of ``radius`` about (``origin``, ``axis``)."""
    ax = _unit(axis)
    out = []
    for t0, t1 in spans(shape, origin, axis, radius):
        if t1 - t0 >= pitch / 2:
            start = [float(o) + t0 * a for o, a in zip(origin, ax, strict=True)]
            out.append(descriptor(spec, start, ax, t1 - t0, radius, pitch, internal, hand))
    return out


def from_hints(shape, hints: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Threads a Gusset generator names (``part.threads``: spec, origin, axis, radius, internal and optionally
    length), each found on the shape."""
    out = []
    for h in hints:
        spec = data.thread(str(h["spec"]))
        if spec is None:
            continue
        out += along(shape, spec["name"], h["origin"], h["axis"], float(h["radius"]), spec["pitch"],
                     bool(h.get("internal")), length=h.get("length"), hand=h.get("hand", "right"))
    return out


def of_library(obj, shape) -> list[dict[str, Any]]:
    """The threads of a catalog component's generator object: a bd_warehouse screw's threaded length (its minor
    diameter cylinder, below the head along -Z), a bd_warehouse nut's bore (its major diameter, along +Z), or the
    threads a Gusset generator names. Anything else (bd_warehouse's IsoThread is modelled): []."""
    hints = getattr(obj, "threads", None)
    if isinstance(hints, list):
        return from_hints(shape, hints)
    try:
        from bd_warehouse.fastener import Nut, Screw
    except ImportError:  # pragma: no cover - bd_warehouse is a dependency
        return []
    if not isinstance(obj, (Screw, Nut)) or not getattr(obj, "simple", True):
        return []
    major, pitch = float(obj.thread_diameter), float(obj.thread_pitch)
    known = data.thread(f"M{major:g}") if getattr(obj, "is_metric", True) else None
    if known is not None and abs(known["pitch"] - pitch) < 1e-6:
        spec = known["name"]  # "M5", as Gusset writes a coarse thread
    elif getattr(obj, "is_metric", True):
        spec = f"M{major:g}x{pitch:g}"
    else:
        spec = str(getattr(obj, "thread_size", "")) or f"{major:g} mm x {pitch:g}"
    hand = str(getattr(obj, "hand", "right"))
    if isinstance(obj, Nut):
        return every(shape, spec, (0, 0, 0), (0, 0, 1), major / 2, pitch, True, hand)
    # bd_warehouse draws the threaded length at the basic minor diameter (5/8 of the fundamental triangle in)
    minor = major / 2 - 5 / 8 * math.sqrt(3) / 2 * pitch
    return every(shape, spec, (0, 0, 0), (0, 0, -1), minor, pitch, False, hand)

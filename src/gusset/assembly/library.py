"""Named joint frames: a part file's ``FRAMES`` and library components' automatic frames.

Runs in the kernel worker (it needs the build123d objects).

Library components get frames from their generator:

* bearings (``bd_warehouse.bearing``): ``bore`` and ``outer`` (the axis, origin on the bottom
  face), ``bottom`` and ``top`` (the faces, z outward)
* screws and bolts (``bd_warehouse.fastener`` with a head): ``axis`` (origin under the head,
  z toward the head), ``head`` (the underside of the head, z outward = toward the tip) and
  ``tip``
* nuts and washers: ``axis``, ``bottom``, ``top``
* every build123d joint the generator defines (``a``, ``b``) as a frame of that name
"""

from __future__ import annotations

from typing import Any

from .frames import edge_frame, face_frame, make_frame
from .pose import trsf_frame


class FramesError(ValueError):
    pass


def _from_location(loc) -> dict[str, Any]:
    wrapped = getattr(loc, "wrapped", loc)
    t = wrapped.Transformation() if hasattr(wrapped, "Transformation") else wrapped
    return trsf_frame(t, "frame")


def convert(name: str, value: Any) -> dict[str, Any]:
    """A ``FRAMES`` entry (build123d Location, Axis, Plane, Face, Edge or a point) as a frame."""
    from build123d import Axis, Edge, Face, Location, Plane, Vector

    where = f"FRAMES[{name!r}]"
    if isinstance(value, Location):
        out = _from_location(value)
    elif isinstance(value, Axis):
        out = make_frame(tuple(value.position), tuple(value.direction), "axis")
    elif isinstance(value, Plane):
        out = make_frame(tuple(value.origin), tuple(value.z_dir), "plane", x=tuple(value.x_dir))
    elif isinstance(value, Face):
        out = face_frame(value.wrapped)
    elif isinstance(value, Edge):
        out = edge_frame(value.wrapped)
    elif isinstance(value, (Vector, tuple, list)) and len(tuple(value)) == 3:
        out = make_frame(tuple(value), (0, 0, 1), "point", x=(1, 0, 0))
    else:
        raise FramesError(f"{where} must be a build123d Location, Axis, Plane, Face, Edge or a point (x, y, z), "
                          f"got {type(value).__name__}")
    out["source"] = "FRAMES"
    return out


def part_frames(namespace: dict[str, Any], where: str) -> dict[str, dict[str, Any]]:
    frames = namespace.get("FRAMES")
    if frames is None:
        return {}
    if not isinstance(frames, dict):
        raise FramesError(f"{where}: FRAMES must be a dict of name -> Location/Axis/Plane/Face/Edge")
    out = {}
    for name, value in frames.items():
        if not isinstance(name, str) or not name:
            raise FramesError(f"{where}: FRAMES keys must be names (strings)")
        try:
            out[name] = convert(name, value)
        except FramesError as exc:
            raise FramesError(f"{where}: {exc}") from exc
    return out


def library_frames(obj: Any, generator: str) -> dict[str, dict[str, Any]]:
    frames: dict[str, dict[str, Any]] = {}
    for label, joint in (getattr(obj, "joints", None) or {}).items():
        loc = getattr(joint, "relative_location", None)
        if loc is not None:
            frames[label] = {**_from_location(loc), "source": f"{generator} joint {label!r}"}
    bb = obj.bounding_box()
    z0, z1 = bb.min.Z, bb.max.Z
    module = generator.rpartition(".")[0]
    cls = generator.rpartition(".")[2].lower()
    auto: dict[str, dict[str, Any]] = {}
    if module.endswith("bearing"):
        auto["bore"] = make_frame((0, 0, z0), (0, 0, 1), "axis", source="bearing bore axis, origin on the bottom face")
        auto["outer"] = make_frame((0, 0, z0), (0, 0, 1), "axis", source="bearing outer ring axis, origin on the bottom face")
        auto["bottom"] = make_frame((0, 0, z0), (0, 0, -1), "plane", source="bearing bottom face")
        auto["top"] = make_frame((0, 0, z1), (0, 0, 1), "plane", source="bearing top face")
    elif module.endswith("fastener") and hasattr(obj, "head_height") and ("screw" in cls or "bolt" in cls):
        length = float(getattr(obj, "length", -z0))
        auto["axis"] = make_frame((0, 0, 0), (0, 0, 1), "axis", source="screw axis, origin under the head, z toward the head")
        auto["head"] = make_frame((0, 0, 0), (0, 0, -1), "plane", source="underside of the head, z toward the tip")
        auto["tip"] = make_frame((0, 0, -length), (0, 0, 1), "axis", source="screw tip")
    elif module.endswith("fastener"):
        auto["axis"] = make_frame((0, 0, z0), (0, 0, 1), "axis", source="fastener axis, origin on the bottom face")
        auto["bottom"] = make_frame((0, 0, z0), (0, 0, -1), "plane", source="bottom face")
        auto["top"] = make_frame((0, 0, z1), (0, 0, 1), "plane", source="top face")
    frames.update(auto)
    return frames

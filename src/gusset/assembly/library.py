"""Named joint frames: a part file's ``FRAMES`` and library components' automatic frames.

Runs in the kernel worker (it needs the build123d objects).

Library components get frames from their generator (by the catalog family's category):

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


def _named(namespace: dict[str, Any], var: str, where: str) -> dict[str, dict[str, Any]]:
    table = namespace.get(var)
    if table is None:
        return {}
    if not isinstance(table, dict):
        raise FramesError(f"{where}: {var} must be a dict of name -> Location/Axis/Plane/Face/Edge")
    out = {}
    for name, value in table.items():
        if not isinstance(name, str) or not name:
            raise FramesError(f"{where}: {var} keys must be names (strings)")
        try:
            out[name] = convert(name, value)
        except FramesError as exc:
            raise FramesError(f"{where}: {str(exc).replace('FRAMES[', var + '[')}") from exc
        out[name]["source"] = var
    return out


def part_frames(namespace: dict[str, Any], where: str) -> dict[str, dict[str, Any]]:
    """A part file's named frames: ``FRAMES`` (joint frames) and ``DATUMS`` (its important axes, planes and points,
    such as a swing arm's pivot and axle axes: drawn in the viewport with their names, and joint frames too). A
    datum's frame carries ``"datum": True``. A name in both is an error."""
    frames = _named(namespace, "FRAMES", where)
    datums = _named(namespace, "DATUMS", where)
    both = sorted(set(frames) & set(datums))
    if both:
        raise FramesError(f"{where}: {', '.join(both)} is named in both FRAMES and DATUMS; a datum is a joint frame "
                          "too, so name it once (in DATUMS)")
    return {**frames, **{k: {**v, "datum": True} for k, v in datums.items()}}


def datums_of(frames: dict[str, dict[str, Any]] | None) -> dict[str, dict[str, Any]]:
    """The datums among a source's frames."""
    return {k: v for k, v in (frames or {}).items() if v.get("datum")}


AXIAL = ("nut", "washer", "insert", "o_ring", "retaining_ring", "set_screw", "thread", "shaft_key", "pem")
BORED = ("coupler", "collar", "gear", "sprocket", "bushing", "flange")
LONG = ("extrusion", "pipe", "shaft")


def library_frames(obj: Any, generator: str, category: str | None = None) -> dict[str, dict[str, Any]]:
    """Frames of a library component: its build123d joints, then the frames of its category
    (``catalog.toml``; guessed from the generator's module for an unknown generator). A
    generator that names its own frames (Gusset's, ``obj.frames``) gives those."""
    frames: dict[str, dict[str, Any]] = {}
    for label, joint in (getattr(obj, "joints", None) or {}).items():
        loc = getattr(joint, "relative_location", None)
        if loc is not None:
            frames[label] = {**_from_location(loc), "source": f"{generator} joint {label!r}"}
    own = getattr(obj, "frames", None)
    if isinstance(own, dict) and own:
        frames.update({k: {**v, "source": v.get("source") or generator} for k, v in own.items()})
        return frames
    bb = obj.bounding_box()
    z0, z1 = bb.min.Z, bb.max.Z
    module = generator.rpartition(".")[0]
    cls = generator.rpartition(".")[2].lower()
    if category is None:
        if module.endswith("bearing"):
            category = "bearing"
        elif module.endswith("fastener") and hasattr(obj, "head_height") and ("screw" in cls or "bolt" in cls):
            category = "screw"
        elif module.endswith("fastener"):
            category = "nut"
    auto: dict[str, dict[str, Any]] = {}
    if category == "bearing":
        auto["bore"] = make_frame((0, 0, z0), (0, 0, 1), "axis", source="bearing bore axis, origin on the bottom face")
        auto["outer"] = make_frame((0, 0, z0), (0, 0, 1), "axis", source="bearing outer ring axis, origin on the bottom face")
        auto["bottom"] = make_frame((0, 0, z0), (0, 0, -1), "plane", source="bearing bottom face")
        auto["top"] = make_frame((0, 0, z1), (0, 0, 1), "plane", source="bearing top face")
    elif category == "screw" and hasattr(obj, "head_height"):
        length = float(getattr(obj, "length", -z0))
        auto["axis"] = make_frame((0, 0, 0), (0, 0, 1), "axis", source="screw axis, origin under the head, z toward the head")
        auto["head"] = make_frame((0, 0, 0), (0, 0, -1), "plane", source="underside of the head, z toward the tip")
        auto["tip"] = make_frame((0, 0, -length), (0, 0, 1), "axis", source="screw tip")
    elif category in AXIAL or category == "screw":
        auto["axis"] = make_frame((0, 0, z0), (0, 0, 1), "axis", source="axis, origin on the bottom face")
        auto["bottom"] = make_frame((0, 0, z0), (0, 0, -1), "plane", source="bottom face")
        auto["top"] = make_frame((0, 0, z1), (0, 0, 1), "plane", source="top face")
    elif category in BORED:
        auto["bore_a"] = make_frame((0, 0, z0), (0, 0, 1), "axis", source="bore at the bottom face, z into the part")
        auto["bore_b"] = make_frame((0, 0, z1), (0, 0, -1), "axis", source="bore at the top face, z into the part")
        auto["bore"] = dict(auto["bore_a"])
        auto["center"] = make_frame((0, 0, (z0 + z1) / 2), (0, 0, 1), "axis", source="axis at mid-height")
        auto["bottom"] = make_frame((0, 0, z0), (0, 0, -1), "plane", source="bottom face")
        auto["top"] = make_frame((0, 0, z1), (0, 0, 1), "plane", source="top face")
    elif category in LONG:
        x0, x1, y0, y1 = bb.min.X, bb.max.X, bb.min.Y, bb.max.Y
        zm = (z0 + z1) / 2
        auto["axis"] = make_frame((0, 0, z0), (0, 0, 1), "axis", source="axis, origin at end a")
        auto["end_a"] = make_frame((0, 0, z0), (0, 0, -1), "plane", x=(1, 0, 0), source="end a")
        auto["end_b"] = make_frame((0, 0, z1), (0, 0, 1), "plane", x=(1, 0, 0), source="end b")
        auto["tip"] = make_frame((0, 0, z1), (0, 0, 1), "axis", source="axis at end b, z out")
        auto["side_px"] = make_frame((x1, 0, zm), (1, 0, 0), "plane", x=(0, 0, 1), source="+X side at mid-length")
        auto["side_nx"] = make_frame((x0, 0, zm), (-1, 0, 0), "plane", x=(0, 0, 1), source="-X side at mid-length")
        auto["side_py"] = make_frame((0, y1, zm), (0, 1, 0), "plane", x=(0, 0, 1), source="+Y side at mid-length")
        auto["side_ny"] = make_frame((0, y0, zm), (0, -1, 0), "plane", x=(0, 0, 1), source="-Y side at mid-length")
    frames.update(auto)
    return frames

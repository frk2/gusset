"""The assembly model an ``assembly.py`` file builds.

``assembly.py`` lists component instances and the joints between them::

    from gusset.assembly import *

    ASSEMBLY = Assembly()

    ASSEMBLY.add("base_plate", ground=True)
    ASSEMBLY.add("bearing", "bearing_6000")
    ASSEMBLY.add("shaft")

    ASSEMBLY.rigid("bearing_seat", face("base_plate", 9, type="cylinder", radius=13, center=(0, 0, 5)),
                   frame("bearing", "outer"), join=pressed())
    ASSEMBLY.revolute("shaft_spin", frame("bearing", "bore"), face("shaft", 4, type="cylinder", radius=5),
                      angle=0, limits=(0, 360), offset=-2)

Every statement names its instance or joint first, so tools can find, change and remove it
by name. This module only records what the file declares (pure Python, no geometry); the
kernel worker resolves references to frames, solves the joint tree and runs the checks
(``gusset.assembly.solve``).

Joints connect components only: each side of a joint is a component instance, a named
frame of it, or one of its faces or edges (``origin``, ``frame``, ``face``, ``edge``, or the
same methods on the ``Instance`` that ``add`` returns). Anything else is recorded as an
``assembly.joint_target`` error.

A rigid joint says how it is held with ``join=``: ``fastened("screw_1", "screw_2")`` (screws
placed with ``fasten``), ``clamped("clamp")`` (the part or parts that clamp), ``welded(edge(...))``
(the edge the weld runs along) or ``pressed()`` (a press-in part such as a bearing). The kernel
checks it (``assembly.rigid_join``).
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from typing import Any

__all__ = [
    "Assembly",
    "AssemblyError",
    "Instance",
    "JOINT_TYPES",
    "JOIN_KINDS",
    "Join",
    "Ref",
    "clamped",
    "datum",
    "edge",
    "face",
    "fastened",
    "frame",
    "origin",
    "point",
    "pressed",
    "vertex",
    "welded",
]

NAME_RE = re.compile(r"^[a-z][a-z0-9_]{0,63}$")

# joint type -> (degrees of freedom, value keys)
JOINT_TYPES: dict[str, int] = {"rigid": 0, "revolute": 1, "linear": 1, "cylindrical": 2, "ball": 3}
DEFAULT_LIMITS = {
    "revolute": {"angle": (0.0, 360.0)},
    "linear": {"position": (0.0, 100.0)},
    "cylindrical": {"angle": (0.0, 360.0), "position": (0.0, 100.0)},
    "ball": {"rx": (-45.0, 45.0), "ry": (-45.0, 45.0), "rz": (-45.0, 45.0)},
}
AT_WORDS = ("start", "mid", "end", "center")
JOIN_KINDS = ("fastened", "clamped", "welded", "pressed")
# what ASSEMBLY.dimension measures and ASSEMBLY.constrain holds (assembly/annotations.py measures them)
DIMENSION_KINDS = ("distance", "angle", "diameter", "radius", "length")
CONSTRAINT_KINDS = ("parallel", "perpendicular", "coaxial", "coincident", "midpoint", "equal", "symmetric")
# a constraint nobody named: the id a tool or the agent gives it, its kind or "constraint" and a number
AUTO_CONSTRAINT = re.compile(rf"({'|'.join(('constraint', *CONSTRAINT_KINDS))})_[0-9]+")


def constraint_named(name: str) -> bool:
    """Whether a constraint carries a name the user gave it. One left blank (``parallel_2``, ``constraint_4``) is
    unnamed: the viewport shows its symbol alone (decided with Faraz on 2026-12-08), as an unnamed reference shows no
    tag (``references.named``)."""
    return bool(name) and AUTO_CONSTRAINT.fullmatch(name) is None


class AssemblyError(ValueError):
    """assembly.py declares something invalid (a bad name, value or limit)."""


def _num(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def _vec(name: str, v: Any, n: int = 3) -> tuple[float, ...]:
    if _num(v) and n == 3 and name.endswith("offset"):
        return (0.0, 0.0, float(v))  # a single number offsets along the frame's z
    if not (isinstance(v, (tuple, list)) and len(v) == n and all(_num(x) for x in v)):
        raise AssemblyError(f"{name} must be {n} numbers, got {v!r}")
    return tuple(float(x) for x in v)


def _limits(name: str, v: Any) -> tuple[float, float]:
    if not (isinstance(v, (tuple, list)) and len(v) == 2 and all(_num(x) for x in v)):
        raise AssemblyError(f"{name} must be (min, max), got {v!r}")
    lo, hi = float(v[0]), float(v[1])
    if lo > hi:
        raise AssemblyError(f"{name} min {lo:g} is greater than max {hi:g}")
    return lo, hi


# ----------------------------------------------------------------------------- references


@dataclass(frozen=True)
class Ref:
    """One side of a joint: a component instance and where on it.

    ``kind`` is ``origin`` (the component's own origin), ``frame`` (a named frame from the
    part file's ``FRAMES`` or a library component's automatic frames), ``face`` or ``edge``
    (index in the component's own shape plus its geometric signature, the same reference the
    viewer's selection gives) or ``vertex`` (a corner: a point). ``at`` picks the origin on an axis (``start``,
    ``mid``, ``end``) or a point to project onto the face's plane or axis. ``point`` makes an edge a point on it
    (``point(edge(...), "mid")``: its ``start``, ``mid``, ``end`` or a circle's ``center``).
    """

    instance: str
    kind: str = "origin"
    index: int | None = None
    name: str | None = None
    signature: dict[str, Any] = field(default_factory=dict)
    at: str | tuple[float, float, float] | None = None
    point: bool = False

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"instance": self.instance, "kind": self.kind}
        if self.index is not None:
            out["index"] = self.index
        if self.name is not None:
            out["name"] = self.name
        if self.signature:
            out["signature"] = dict(self.signature)
        if self.at is not None:
            out["at"] = self.at if isinstance(self.at, str) else list(self.at)
        if self.point:
            out["point"] = True
        return out

    @property
    def id(self) -> str:
        if self.kind == "reference":
            return f"ref:{self.name}" + (f"/{self.at}" if isinstance(self.at, str) else "")
        if self.kind == "origin":
            return self.instance
        if self.kind == "frame":
            return f"{self.instance}/frame/{self.name}"
        if self.point:
            return f"{self.instance}/{self.kind}/{self.index}/{self.at or 'mid'}"
        return f"{self.instance}/{self.kind}/{self.index}"

    def label(self) -> str:
        if self.kind == "reference":
            from .references import label

            return label(self.name or "", self.at if isinstance(self.at, str) else None)
        if self.kind == "origin":
            return f"{self.instance} (origin)"
        if self.kind == "frame":
            return f"{self.instance} · {self.name}"
        if self.kind == "vertex":
            return f"{self.instance} · vertex {self.index}"
        kind = self.signature.get("type", "")
        if self.point:
            where = {"mid": "midpoint", "center": "centre", "start": "start", "end": "end"}.get(self.at or "mid", "point")
            return f"{self.instance} · {where} of edge {self.index}"
        return f"{self.instance} · {self.kind} {self.index}" + (f" ({kind})" if kind else "")


def _instance_name(component: Any) -> str:
    if isinstance(component, Instance):
        return component.name
    if isinstance(component, str):
        return component
    raise AssemblyError(f"a reference needs a component instance (its name), got {type(component).__name__}")


def _at(v: Any) -> str | tuple[float, float, float] | None:
    if v is None or (isinstance(v, str) and v in AT_WORDS):
        return v
    if isinstance(v, str):
        raise AssemblyError(f"at must be one of {', '.join(AT_WORDS)} or a point (x, y, z), got {v!r}")
    return _vec("at", v)


def _sub(kind: str, component: Any, index: Any, at: Any, sig: dict[str, Any]) -> Ref:
    if not (isinstance(index, int) and not isinstance(index, bool) and index >= 1):
        raise AssemblyError(f"{kind}(): index must be a positive integer (1-based, as the selection shows it), got {index!r}")
    signature: dict[str, Any] = {}
    for key, value in sig.items():
        if value is None:
            continue
        if key == "type":
            if not isinstance(value, str):
                raise AssemblyError(f"{kind}(): type must be a string")
            signature[key] = value
        elif key in ("radius", "area", "length"):
            if not _num(value):
                raise AssemblyError(f"{kind}(): {key} must be a number")
            signature[key] = float(value)
        else:
            signature[key] = list(_vec(f"{kind}(): {key}", value))
    return Ref(_instance_name(component), kind, index=index, signature=signature, at=_at(at))


def face(component: Any, index: int, *, type: str | None = None, center=None, radius: float | None = None,  # noqa: A002
         normal=None, axis=None, area: float | None = None, at=None) -> Ref:
    """A face of a component instance: its 1-based index in the component's own shape and its
    geometric signature (``type``, ``center``, ``radius``, ``normal`` or ``axis``), which re-finds
    the face when a rebuild renumbers it. A cylindrical face gives an axis frame, a planar face a
    plane frame (z = outward normal), a spherical face a point."""
    return _sub("face", component, index, at, {"type": type, "center": center, "radius": radius,
                                                "normal": normal, "axis": axis, "area": area})


def edge(component: Any, index: int, *, type: str | None = None, center=None, radius: float | None = None,
         axis=None, length: float | None = None, at=None) -> Ref:
    """An edge of a component instance: a circle gives an axis through its centre, a line an
    axis along it."""
    return _sub("edge", component, index, at, {"type": type, "center": center, "radius": radius,
                                                "axis": axis, "length": length})


def vertex(component: Any, index: int, *, center=None) -> Ref:
    """A vertex (corner) of a component instance: a point. ``center`` (where it is) re-finds it when a rebuild
    renumbers the vertices."""
    ref = _sub("vertex", component, index, None, {"center": center})
    return Ref(ref.instance, "vertex", index=ref.index, signature={"type": "vertex", **ref.signature})


POINT_AT = ("start", "mid", "end", "center")


def point(ref: Any, at: str = "mid") -> Ref:
    """A point on an edge, for dimensions and constraints: ``point(edge("arm", 5, ...), "mid")`` is the edge's
    midpoint, ``"start"`` and ``"end"`` its ends, ``"center"`` a circle's or arc's centre."""
    if not (isinstance(ref, Ref) and ref.kind == "edge"):
        raise AssemblyError(f"point(): the first argument must be edge(component, index, ...), got {_describe(ref)}")
    if at not in POINT_AT:
        raise AssemblyError(f"point(): at must be one of {', '.join(POINT_AT)}, got {at!r}")
    return Ref(ref.instance, "edge", index=ref.index, signature=dict(ref.signature), at=at, point=True)


def frame(component: Any, name: str | None = None) -> Ref:
    """A named frame of a component instance (``FRAMES`` in its part file, or a library
    component's automatic frames such as a bearing's ``bore``); without a name, its origin."""
    if name is None:
        return origin(component)
    if not isinstance(name, str) or not name:
        raise AssemblyError(f"frame(): name must be a string, got {name!r}")
    return Ref(_instance_name(component), "frame", name=name)


def datum(component: Any, name: str) -> Ref:
    """A named datum of a component instance (``DATUMS`` in its part file, ``[datums]`` in its component.toml): an
    axis, plane or point the viewport draws with its name, such as a swing arm's pivot axis. Same as ``frame``:
    a datum is a joint frame too."""
    if not isinstance(name, str) or not name:
        raise AssemblyError(f"datum(): name must be a string, got {name!r}")
    return frame(component, name)


def origin(component: Any) -> Ref:
    """The component instance's own origin and axes."""
    return Ref(_instance_name(component), "origin")


def ref_from(d: dict[str, Any]) -> Ref:
    """A ref from its dict (``Ref.to_dict``)."""
    at = d.get("at")
    return Ref(d.get("instance") or "", d.get("kind", "origin"), index=d.get("index"), name=d.get("name"),
               signature=dict(d.get("signature") or {}), at=tuple(at) if isinstance(at, list) else at,
               point=bool(d.get("point")))


def reference(name: str, at: str | None = None) -> Ref:
    """A point, axis, plane or line of the assembly itself (``ASSEMBLY.point/axis/plane/line``), a primary plane:
    ``"top"`` (XY), ``"front"`` (XZ) or ``"right"`` (YZ), or ``"origin"``, the point where they meet. ``at`` picks a point of a line: ``"start"``, ``"mid"`` or
    ``"end"``. For dimensions and constraints; joints connect components only."""
    from .references import ENDS

    if not isinstance(name, str) or not name:
        raise AssemblyError(f"reference(): name must be a string, got {name!r}")
    if at is not None and at not in ENDS:
        raise AssemblyError(f"reference({name!r}): at is a point of a line, {', '.join(ENDS)}; got {at!r}")
    return Ref("", "reference", name=name, at=at)


# ---------------------------------------------------------------------------------- joins


@dataclass(frozen=True)
class Join:
    """How a rigid joint is held: ``kind`` is fastened (``screws``: screw instances), clamped
    (``clamps``: the instances that clamp), welded (``edge``: the weld's edge on one of the two
    components; ``process``: the weld process the viewer draws, or None to choose it from the materials) or
    pressed (``fit``: the ISO 286 fit such as "H7/s7", or None for the press-in part's default)."""

    kind: str
    screws: tuple[str, ...] = ()
    clamps: tuple[str, ...] = ()
    edge: Ref | None = None
    process: str | None = None
    fit: str | None = None

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"kind": self.kind}
        if self.kind == "fastened":
            out["screws"] = list(self.screws)
        elif self.kind == "clamped":
            out["clamps"] = list(self.clamps)
        elif self.kind == "welded" and self.edge is not None:
            out["edge"] = self.edge.to_dict()
            if self.process:
                out["process"] = self.process
        elif self.kind == "pressed" and self.fit:
            out["fit"] = self.fit
        return out

    def label(self) -> str:
        if self.kind == "fastened":
            return "fastened" + (f" by {', '.join(self.screws)}" if self.screws else "")
        if self.kind == "clamped":
            return "clamped" + (f" by {', '.join(self.clamps)}" if self.clamps else "")
        if self.kind == "welded" and self.edge is not None:
            how = f" ({self.process.upper()})" if self.process else ""
            return f"welded{how} along {self.edge.instance} edge {self.edge.index}"
        if self.kind == "pressed" and self.fit:
            return f"pressed ({self.fit})"
        return self.kind


def _names(kind: str, items: tuple[Any, ...]) -> tuple[str, ...]:
    out = []
    for item in items:
        if isinstance(item, (list, tuple)):
            out.extend(_names(kind, tuple(item)))
            continue
        name = _instance_name(item) if isinstance(item, (Instance, str)) else None
        if name is None or not NAME_RE.match(name):
            raise AssemblyError(f"{kind}(): give component instances (their names), got {item!r}")
        if name not in out:
            out.append(name)
    return tuple(out)


def fastened(*screws: Any) -> Join:
    """Held by screws: each a screw instance placed with ``ASSEMBLY.fasten`` in a hole of one of the
    two components, its thread ending in a nut or a tapped hole of the other."""
    return Join("fastened", screws=_names("fastened", screws))


def clamped(*by: Any) -> Join:
    """Held by a clamp: the component instance(s) that clamp the two together (a clamp part, or its
    halves and their screws). A coupler or collar clamps itself: it may be one of the two sides."""
    return Join("clamped", clamps=_names("clamped", by))


def welded(along: Any, process: str | None = None) -> Join:
    """Welded along an edge of one of the two components (where the weld bead sits). ``process`` ("mig",
    "tig": data/welds.toml) is how the viewer draws the bead; by default it follows the two parts' materials."""
    if not (isinstance(along, Ref) and along.kind == "edge"):
        raise AssemblyError(f"welded(): give the weld's edge, edge(component, index, ...), got {_describe(along)}")
    if process is not None:
        from ..processes import data

        known = tuple(data.load("welds")["process"])
        if process not in known:
            raise AssemblyError(f"welded(): process must be one of {', '.join(map(repr, known))}, got {process!r}")
    return Join("welded", edge=along, process=process)


def pressed(fit: str | None = None) -> Join:
    """A press fit: one side is a press-in part (a bearing, bushing, PEM or insert). The two may overlap as a press
    fit (a thin ring on the seat's cylinder) without an interference error. ``fit`` is the ISO 286 fit, "H7/s7"
    (the hole's class and the shaft's) or one side's class alone ("H7"); left out, the press-in part's catalog
    data gives it (data/fits.toml). Gusset advises how the made side's seat holds it."""
    if fit is not None:
        from ..fits import FitError, parse_fit

        if not isinstance(fit, str):
            raise AssemblyError(f"pressed(): fit is text such as 'H7/s7', got {fit!r}")
        try:
            parse_fit(fit)
        except FitError as e:
            raise AssemblyError(f"pressed(): {e}") from e
    return Join("pressed", fit=fit.strip() if fit else None)


# ------------------------------------------------------------------------------ instances


@dataclass
class Instance:
    """One component instance: a made part (``parts/<source>.py``) or bought component
    (``components/<source>/``) placed in the assembly."""

    name: str
    source: str
    ground: bool = False
    at: tuple[float, float, float] = (0.0, 0.0, 0.0)
    rotate: tuple[float, float, float] = (0.0, 0.0, 0.0)  # degrees, intrinsic XYZ (build123d Rot)
    line: int | None = None
    fixed: bool = False  # held at ``at``/``rotate`` in the world, not by a joint (the user allowed it): anchored

    def face(self, index: int, **kw: Any) -> Ref:
        return face(self, index, **kw)

    def edge(self, index: int, **kw: Any) -> Ref:
        return edge(self, index, **kw)

    def frame(self, name: str | None = None) -> Ref:
        return frame(self, name)

    @property
    def origin(self) -> Ref:
        return origin(self)

    def to_dict(self) -> dict[str, Any]:
        return {"name": self.name, "source": self.source, "ground": self.ground, "fixed": self.fixed,
                "at": list(self.at), "rotate": list(self.rotate), "line": self.line}


@dataclass
class Joint:
    name: str
    type: str
    a: Any  # Ref, or whatever the file passed (then ``error`` says why it is not allowed)
    b: Any
    values: dict[str, float] = field(default_factory=dict)
    limits: dict[str, tuple[float, float]] = field(default_factory=dict)
    offset: tuple[float, float, float] = (0.0, 0.0, 0.0)
    offset_rotate: tuple[float, float, float] = (0.0, 0.0, 0.0)
    flip: bool | None = None  # None = auto (True when both frames are planes: faces touch)
    fasten: dict[str, Any] | None = None
    join: Join | None = None
    error: str | None = None
    line: int | None = None

    @property
    def dof(self) -> int:
        return JOINT_TYPES[self.type]

    def to_dict(self) -> dict[str, Any]:
        def side(r: Any) -> Any:
            return r.to_dict() if isinstance(r, Ref) else {"invalid": _describe(r)}

        out = {"name": self.name, "type": self.type, "dof": self.dof, "a": side(self.a), "b": side(self.b),
               "values": dict(self.values), "limits": {k: list(v) for k, v in self.limits.items()},
               "offset": list(self.offset), "offset_rotate": list(self.offset_rotate), "flip": self.flip,
               "line": self.line}
        if self.fasten is not None:
            out["fasten"] = dict(self.fasten)
        if self.join is not None:
            out["join"] = self.join.to_dict()
        if self.error:
            out["error"] = self.error
        return out


@dataclass
class Dimension:
    """A dimension the viewport shows: ``distance`` between two refs (points, axes, planes), the ``angle`` between
    two, or the ``diameter``/``radius`` of one round face or edge. With ``value`` it is a target the design must
    hold within ``tol`` (checked on every solve, ``assembly.constraint``); without, a reference dimension."""

    name: str
    kind: str
    refs: tuple[Any, ...]
    value: float | None = None
    tol: float | None = None
    error: str | None = None
    line: int | None = None
    # where its value sits, placed by the user (the Dimension tool): a point in the first ref's component's own
    # coordinates (world for the assembly's reference geometry), so it moves with that component; None: Gusset's place
    at: tuple[float, float, float] | None = None

    def to_dict(self) -> dict[str, Any]:
        out = {"name": self.name, "kind": self.kind, "refs": [_side(r) for r in self.refs], "line": self.line}
        for key in ("value", "tol", "error"):
            if getattr(self, key) is not None:
                out[key] = getattr(self, key)
        if self.at is not None:
            out["at"] = list(self.at)
        return out


@dataclass
class Constraint:
    """A relation two refs must keep: ``parallel``, ``perpendicular``, ``coaxial`` (two axes on one line),
    ``coincident`` (a point on a point, axis or plane; two planes in one), ``midpoint`` (a point at a reference
    line's middle), ``equal`` (two reference lines of one length) or ``symmetric`` (``a`` and ``b`` mirror images
    ``about`` a plane, axis or line). Checked on every solve within ``tol`` (mm and degrees; default from
    data/annotations.toml), ``assembly.constraint``."""

    name: str
    kind: str
    a: Any
    b: Any
    tol: float | None = None
    error: str | None = None
    line: int | None = None
    about: Any = None  # symmetric: the plane, axis or line a and b mirror about

    @property
    def refs(self) -> tuple[Any, ...]:
        """Its two refs, and the mirror of a symmetric one."""
        return (self.a, self.b) if self.about is None else (self.a, self.b, self.about)

    def to_dict(self) -> dict[str, Any]:
        out = {"name": self.name, "kind": self.kind, "a": _side(self.a), "b": _side(self.b), "line": self.line}
        if self.about is not None:
            out["about"] = _side(self.about)
        for key in ("tol", "error"):
            if getattr(self, key) is not None:
                out[key] = getattr(self, key)
        return out


@dataclass
class Reference:
    """A point, axis, plane or line of the assembly, placed on a plane and left floating (``assembly/references.py``):
    a primary plane (``on`` its name) or a part's flat face, a plane datum or a reference plane above it (``on`` that
    ref as a dict), its sketch plane. The plane holds it, and the kernel's solver (``refsolve.py``) moves it so the
    driving dimensions and constraints on it hold. ``near`` is where it starts. Drawn in the viewport like a datum; it
    never changes a part. ``basis`` is its sketch plane in world coordinates where the kernel found it."""

    name: str
    kind: str
    on: Any
    near: Any = None
    along: str | None = None
    about: str | None = None
    offset: float = 0.0  # the plane that holds a point, axis or line, moved (a file from before references floated)
    line: int | None = None
    basis: dict[str, Any] | None = None

    @property
    def spec(self) -> dict[str, Any]:
        out: dict[str, Any] = {"kind": self.kind, "on": self.on, "near": self.near}
        if self.basis is not None:
            out["basis"] = self.basis
        if self.kind == "axis":
            out["along"] = self.along
        if self.kind == "plane":
            out["about"] = self.about
        else:
            out["offset"] = self.offset
        return out

    def frame(self) -> dict[str, Any]:
        """Where it starts, in world coordinates (the solver moves it from there)."""
        from .references import place

        return place(self.spec)

    def to_dict(self) -> dict[str, Any]:
        near = self.near
        near = [list(p) for p in near] if self.kind == "line" else list(near) if isinstance(near, tuple) else near
        on = self.on if isinstance(self.on, str) or self.on is None else dict(self.on)
        if self.on is None:  # a free axis: its point and direction
            near = [list(p) for p in self.near]
        out: dict[str, Any] = {"name": self.name, "kind": self.kind, "on": on, "near": near, "line": self.line}
        if self.kind == "axis":
            out["along"] = self.along
        if self.kind == "plane":
            out["about"] = self.about
        elif self.offset:
            out["offset"] = self.offset
        return out


def _side(r: Any) -> dict[str, Any]:
    return r.to_dict() if isinstance(r, Ref) else {"invalid": _describe(r)}


def _describe(v: Any) -> str:
    if isinstance(v, str):
        return f"the name {v!r}"
    text = repr(v)
    return f"{type(v).__name__} {text[:60]}" if not text.startswith(type(v).__name__) else text[:80]


def _caller_line() -> int | None:
    """The line of ``assembly.py`` that called into this module. Frames are told apart by their
    module name, not their file name: a frozen build's own modules carry relative file names."""
    import sys

    frame_ = sys._getframe(2)
    while frame_ is not None:
        module = frame_.f_globals.get("__name__", "")
        own = module == "gusset" or module.startswith("gusset.")
        if not own and not frame_.f_code.co_filename.startswith("<"):
            return frame_.f_lineno
        frame_ = frame_.f_back
    return None


class Assembly:
    """Component instances and the joints between them. ``assembly.py`` assigns one to
    ``ASSEMBLY`` and calls ``add`` and the joint methods on it."""

    def __init__(self, name: str | None = None):
        self.name = name
        self.instances: dict[str, Instance] = {}
        self.joints: dict[str, Joint] = {}
        self.dimensions: dict[str, Dimension] = {}
        self.constraints: dict[str, Constraint] = {}
        self.references: dict[str, Reference] = {}  # the assembly's own points, axes, planes and lines
        self.solved_references: dict[str, dict[str, Any]] = {}  # their world frames, where the kernel's solver put them
        self.problems: list[dict[str, Any]] = []  # declaration problems found while recording

    # -------------------------------------------------------------- components
    def add(self, name: str, source: str | None = None, *, ground: bool = False, at=(0, 0, 0),
            rotate=(0, 0, 0), fixed: bool = False) -> Instance:
        """Add an instance of a part or bought component. ``source`` defaults to ``name``
        (one instance named like its part). ``ground=True`` fixes it in place (one per
        assembly); ``at``/``rotate`` place a grounded, fixed or floating instance (mm, degrees). ``fixed=True`` holds
        an instance that is not grounded at ``at``/``rotate`` instead of by a joint: a position the user allowed (the
        agent asks first), drawn with an anchor. Every other instance takes its place from its joints."""
        self._check_name(name, "component")
        source = name if source is None else source
        if not isinstance(source, str) or not NAME_RE.match(source):
            raise AssemblyError(f"add({name!r}): source must be the name of a part or component, got {source!r}")
        if self._used(name):
            raise AssemblyError(f"add({name!r}): the name is already used in this assembly")
        if fixed and ground:
            raise AssemblyError(f"add({name!r}): the grounded component is fixed already; give ground=True or "
                                "fixed=True, not both")
        inst = Instance(name, source, bool(ground), _vec("at", at), _vec("rotate", rotate), line=_caller_line(),
                        fixed=bool(fixed))
        self.instances[name] = inst
        return inst

    # ------------------------------------------------------------------ joints
    def rigid(self, name: str, a: Any, b: Any, *, join: Join | None = None, offset=None, offset_rotate=None,
              flip: bool | None = None) -> Joint:
        """Fix ``b`` to ``a``: b's frame on a's frame (0 DOF). ``join`` says how the two are held:
        ``fastened(screws...)``, ``clamped(parts...)``, ``welded(edge(...))`` or ``pressed()``."""
        if join is not None and not isinstance(join, Join):
            raise AssemblyError(f"rigid({name!r}): join must be fastened(...), clamped(...), welded(...) or "
                                f"pressed(), got {_describe(join)}")
        joint = self._joint(name, "rigid", a, b, {}, {}, offset, offset_rotate, flip)
        joint.join = join
        return joint

    def revolute(self, name: str, a: Any, b: Any, *, angle: float = 0.0, limits=None, offset=None,
                 offset_rotate=None, flip: bool | None = None) -> Joint:
        """``b`` turns about ``a``'s frame z axis by ``angle`` degrees (1 DOF)."""
        return self._joint(name, "revolute", a, b, {"angle": angle}, {"angle": limits}, offset, offset_rotate, flip)

    def linear(self, name: str, a: Any, b: Any, *, position: float = 0.0, limits=None, offset=None,
               offset_rotate=None, flip: bool | None = None) -> Joint:
        """``b`` slides along ``a``'s frame z axis by ``position`` mm (1 DOF)."""
        return self._joint(name, "linear", a, b, {"position": position}, {"position": limits}, offset,
                           offset_rotate, flip)

    def cylindrical(self, name: str, a: Any, b: Any, *, angle: float = 0.0, position: float = 0.0,
                    angle_limits=None, position_limits=None, offset=None, offset_rotate=None,
                    flip: bool | None = None) -> Joint:
        """``b`` turns about and slides along ``a``'s frame z axis (2 DOF)."""
        return self._joint(name, "cylindrical", a, b, {"angle": angle, "position": position},
                           {"angle": angle_limits, "position": position_limits}, offset, offset_rotate, flip)

    def ball(self, name: str, a: Any, b: Any, *, angles=(0.0, 0.0, 0.0), limits=None, offset=None,
             offset_rotate=None, flip: bool | None = None) -> Joint:
        """``b`` turns about ``a``'s frame origin by ``angles`` = (rx, ry, rz) degrees, intrinsic XYZ
        like build123d's BallJoint (3 DOF). ``limits`` is ((min, max),) * 3."""
        rx, ry, rz = _vec(f"ball({name!r}): angles", angles)
        lim: dict[str, Any] = {"rx": None, "ry": None, "rz": None}
        if limits is not None:
            if not (isinstance(limits, (tuple, list)) and len(limits) == 3):
                raise AssemblyError(f"ball({name!r}): limits must be three (min, max) pairs")
            lim = dict(zip(("rx", "ry", "rz"), limits, strict=True))
        return self._joint(name, "ball", a, b, {"rx": rx, "ry": ry, "rz": rz}, lim, offset, offset_rotate, flip)

    def fasten(self, screw: Any, hole: Any, seat: Any = None, *, name: str | None = None, depth: float = 0.0) -> Joint:
        """Put a screw into a hole: the screw's axis on the hole's axis and the underside of its
        head on ``seat`` (a planar face around the hole; default: the one at the hole's end that
        faces out along the hole's axis). ``screw`` is the screw instance; it needs a ``head``
        frame (library fasteners have one). ``depth`` sinks the head below the seat (counterbore).
        A rigid joint (0 DOF)."""
        screw_name = _instance_name(screw) if isinstance(screw, (Instance, str)) else None
        name = name or (f"fasten_{screw_name}" if screw_name else "fasten")
        b = frame(screw_name, "head") if screw_name else screw
        info = {"screw": screw_name, "hole": hole.to_dict() if isinstance(hole, Ref) else None,
                "seat": seat.to_dict() if isinstance(seat, Ref) else None, "depth": float(depth)}
        joint = self._joint(name, "rigid", hole, b, {}, {}, (0.0, 0.0, -float(depth)), None, True)
        joint.fasten = info
        if joint.error is None and isinstance(hole, Ref) and hole.kind not in ("face", "edge"):
            joint.error = f"fasten {name!r}: hole must be a cylindrical face or circular edge of a component"
        if joint.error is None and seat is not None and not (isinstance(seat, Ref) and seat.kind == "face"):
            joint.error = (f"fasten {name!r}: seat must be a planar face of a component, got {_describe(seat)}")
        if joint.error is None and isinstance(seat, Ref) and isinstance(hole, Ref) and seat.instance != hole.instance:
            joint.error = f"fasten {name!r}: the seat must be on the same component as the hole ({hole.instance})"
        return joint

    # ------------------------------------------------------ dimensions and constraints
    def dimension(self, name: str, a: Any, b: Any = None, *, kind: str | None = None, value: float | None = None,
                  tol: float | None = None, at=None) -> Dimension:
        """A dimension drawn in the viewport. Two refs: ``distance`` (default; between points, axes and planes, e.g.
        a swing arm's pivot to axle) or ``angle`` (degrees between two axes or planes). One ref, a round face or
        edge: ``diameter`` (default) or ``radius``. ``value`` makes it a target to hold within ``tol``. ``at`` is
        where its value is drawn (x, y, z in the first ref's component's coordinates; the Dimension tool sets it),
        never part of what it measures."""
        self._check_name(name, "dimension")
        self._free(name, "dimension")
        dim = self.dimension_spec(name, a, b, kind=kind, value=value, tol=tol, at=at)
        self.dimensions[name] = dim
        return dim

    def dimension_spec(self, name: str, a: Any, b: Any = None, *, kind: str | None = None,
                       value: float | None = None, tol: float | None = None, at=None) -> Dimension:
        """Build and validate a dimension for measurement without registering it in the assembly."""
        refs = (a,) if b is None else (a, b)
        line = (b is None and isinstance(a, Ref) and a.kind == "reference" and a.at is None
                and getattr(self.references.get(a.name or ""), "kind", None) == "line")
        kind = kind or ("length" if line else "diameter" if b is None else "distance")
        if kind not in DIMENSION_KINDS:
            raise AssemblyError(f"dimension({name!r}): kind must be one of {', '.join(DIMENSION_KINDS)}, got {kind!r}")
        if value is not None and not _num(value):
            raise AssemblyError(f"dimension({name!r}): value must be a number, got {value!r}")
        if tol is not None and not (_num(tol) and tol >= 0):
            raise AssemblyError(f"dimension({name!r}): tol must be a number >= 0, got {tol!r}")
        if at is not None and not (isinstance(at, (tuple, list)) and len(at) == 3 and all(_num(v) for v in at)):
            raise AssemblyError(f"dimension({name!r}): at must be (x, y, z), got {at!r}")
        dim = Dimension(name, kind, refs, None if value is None else float(value), None if tol is None else float(tol),
                        line=_caller_line(), at=None if at is None else tuple(float(v) for v in at))
        need = 1 if kind in ("diameter", "radius", "length") else 2
        if len(refs) != need:
            one = "one reference line" if kind == "length" else "one round face or edge"
            dim.error = f"dimension {name!r}: a {kind} takes {one if need == 1 else 'two refs'}, got {len(refs)}"
        elif kind == "length" and not line:
            dim.error = f"dimension {name!r}: a length is of a reference line (reference(\"line_1\"))"
        dim.error = dim.error or _refs_error(f"dimension {name!r}", refs)
        return dim

    def constrain(self, name: str, kind: str, a: Any, b: Any, *, about: Any = None,
                  tol: float | None = None) -> Constraint:
        """A relation the design keeps, drawn as a symbol between ``a`` and ``b``: ``parallel``, ``perpendicular``,
        ``coaxial``, ``coincident``, ``midpoint``, ``equal``, or ``symmetric`` ``about`` a plane, axis or line.
        Checked on every solve (``tol``: mm and degrees)."""
        self._check_name(name, "constraint")
        self._free(name, "constraint")
        if kind not in CONSTRAINT_KINDS:
            raise AssemblyError(f"constrain({name!r}): kind must be one of {', '.join(CONSTRAINT_KINDS)}, "
                                f"got {kind!r}")
        if tol is not None and not (_num(tol) and tol >= 0):
            raise AssemblyError(f"constrain({name!r}): tol must be a number >= 0, got {tol!r}")
        if (kind == "symmetric") != (about is not None):
            raise AssemblyError(f"constrain({name!r}): " + ("symmetric needs about=, the plane, axis or line the two "
                                                            "mirror about" if about is None else
                                                            "about= is for a symmetric constraint"))
        con = Constraint(name, kind, a, b, None if tol is None else float(tol), line=_caller_line(), about=about)
        con.error = _refs_error(f"constraint {name!r}", con.refs)
        self.constraints[name] = con
        return con

    # --------------------------------------------------------- reference geometry
    def plane(self, name: str, on: Any, *, near: Any = None, about: str | None = None, offset: float = 0.0,
              tilt: float = 0.0, at=None) -> Reference:
        """A reference plane parallel to the plane ``on`` (a primary plane, ``"top"``, ``"front"`` or ``"right"``, or
        ``face(...)`` of a part, a plane ``datum(...)`` or ``reference("plane_1")`` defined above), floating
        along its normal (1 free); with ``about`` (one of the plane's own axes) it also tilts about that axis (2
        free). ``near`` is where it starts: its offset (mm), or (offset, tilt °) when it tilts. ``offset``, ``tilt``
        and ``at`` are the fixed placement of a file from before references floated, read as ``near``."""
        return self._reference(name, "plane", on, near=near, about=about, at=at, offset=offset, tilt=tilt)

    def axis(self, name: str, on: Any = None, *, near: Any = None, along: str | None = None, offset: float = 0.0,
             at=None) -> Reference:
        """A reference axis square to the plane ``on`` (``along="normal"``, the default), or lying in it, starting along
        one of its own axes (``along="x"``...): 2 free either way. ``near`` = (u, v) on the plane, where it starts.
        With no ``on``, an axis made from geometry: ``near`` = ((x, y, z), (dx, dy, dz)), 4 free, held by the
        constraints written with it."""
        return self._reference(name, "axis", on, near=near, along=along, at=at, offset=offset)

    def point(self, name: str, on: Any, *, near: Any = None, offset: float = 0.0, at=None) -> Reference:
        """A reference point on the primary plane ``on``, floating on it (2 free); ``near`` = (u, v), where it
        starts."""
        return self._reference(name, "point", on, near=near, at=at, offset=offset)

    def line(self, name: str, on: Any, *, near: Any = None, offset: float = 0.0) -> Reference:
        """A reference line, a segment on the primary plane ``on``, each end floating on it (4 free); ``near`` =
        ((u, v), (u, v)), its ends where it starts. ``reference(name, "start")`` (``"mid"``, ``"end"``) is a point
        on it, and a dimension on it alone is its length."""
        return self._reference(name, "line", on, near=near, offset=offset)

    def _reference(self, name: str, kind: str, on: Any, **kw: Any) -> Reference:
        from .references import BUILTIN, GeometryError, check

        self._check_name(name, kind)
        if name in BUILTIN:
            raise AssemblyError(f"{kind}({name!r}): {name!r} is a built-in reference's name (the primary planes and "
                                "the origin); choose another")
        self._free(name, kind)
        try:
            a = check(kind, on, **kw)
        except GeometryError as exc:
            raise AssemblyError(f"{kind}({name!r}): {exc}") from exc
        host = a["on"].get("name") if isinstance(a["on"], dict) and a["on"]["kind"] == "reference" else None
        if host is not None and getattr(self.references.get(host), "kind", None) != "plane":
            raise AssemblyError(f"{kind}({name!r}): on={host!r} must be a reference plane defined above it (or a "
                                "primary plane, a part's flat face or a plane datum)")
        ref = Reference(name, kind, a["on"], a["near"], a.get("along"), a.get("about"), a.get("offset", 0.0),
                        line=_caller_line())
        self.references[name] = ref
        return ref

    # --------------------------------------------------------------- internals
    def _used(self, name: str) -> bool:
        return any(name in table for table in (self.instances, self.joints, self.dimensions, self.constraints,
                                                 self.references))

    def _free(self, name: str, what: str) -> None:
        if self._used(name):
            raise AssemblyError(f"{what}({name!r}): the name is already used in this assembly")

    def _check_name(self, name: Any, what: str) -> None:
        if not isinstance(name, str) or not NAME_RE.match(name):
            raise AssemblyError(f"invalid {what} name {name!r}: use lowercase letters, digits and underscores, "
                                "starting with a letter")

    def _joint(self, name, type_, a, b, values, limits, offset, offset_rotate, flip) -> Joint:
        self._check_name(name, "joint")
        if self._used(name):
            raise AssemblyError(f"{type_}({name!r}): the name is already used in this assembly")
        vals = {}
        for key, value in values.items():
            if not _num(value):
                raise AssemblyError(f"{type_}({name!r}): {key} must be a number, got {value!r}")
            vals[key] = float(value)
        lims = {}
        for key, default in DEFAULT_LIMITS.get(type_, {}).items():
            given = limits.get(key)
            lims[key] = default if given is None else _limits(f"{type_}({name!r}) {key} limits", given)
        if flip is not None and not isinstance(flip, bool):
            raise AssemblyError(f"{type_}({name!r}): flip must be True, False or None")
        joint = Joint(name, type_, a, b, vals, lims,
                      _vec(f"{type_}({name!r}) offset", offset) if offset is not None else (0.0, 0.0, 0.0),
                      _vec(f"{type_}({name!r}) offset_rotate", offset_rotate) if offset_rotate is not None
                      else (0.0, 0.0, 0.0),
                      flip, line=_caller_line())
        for side, ref in (("a", a), ("b", b)):
            if not isinstance(ref, Ref):
                joint.error = (f"joint {name!r}: side {side} is {_describe(ref)}; joints connect components only - "
                               "use a component instance, frame(component, name), face(component, index, ...) or "
                               "edge(component, index, ...)")
                break
        if joint.error is None and "reference" in (a.kind, b.kind):
            joint.error = (f"joint {name!r}: a reference point, axis or plane is the assembly's, not a component's; "
                           "joints connect components only")
        if joint.error is None and a.instance == b.instance:
            joint.error = f"joint {name!r}: both sides are on {a.instance}; a joint connects two components"
        self.joints[name] = joint
        return joint

    def to_dict(self) -> dict[str, Any]:
        return {"name": self.name, "instances": [i.to_dict() for i in self.instances.values()],
                "joints": [j.to_dict() for j in self.joints.values()],
                "dimensions": [d.to_dict() for d in self.dimensions.values()],
                "constraints": [c.to_dict() for c in self.constraints.values()],
                "references": [r.to_dict() for r in self.references.values()]}


def _refs_error(where: str, refs: tuple[Any, ...]) -> str | None:
    for i, ref in enumerate(refs):
        if not isinstance(ref, Ref):
            return (f"{where}: ref {i + 1} is {_describe(ref)}; use datum(component, name), frame(component, name), "
                    "face(component, index, ...), edge(component, index, ...), vertex(component, index, ...), "
                    "point(edge(...), \"mid\"), origin(component) or reference(name)")
    return None

"""Provenance metadata: every part and component says where it comes from.

A component is either **made** (a build123d part file that declares its
manufacturing process with ``PART = made(process=...)``), **bought** (a
``components/<name>/component.toml`` with a ``[source]`` table) or a **mock** (a part file
with ``PART = mock(...)``: a stand-in whose source is not decided yet, locked down later to a
bought component or a made part). A **modified bought** part (``PART = modified("<component>", by=...,
process=Machined(...), changes=[...])``) is a bought component a maker then machines or turns to fit: a made
part whose stock is the bought part, used only when the user chose it. Missing or invalid provenance is an error; see
``docs/design.md``.
"""

from __future__ import annotations

import datetime as _dt
import math
import re
from dataclasses import asdict, dataclass, field
from typing import Any, ClassVar

__all__ = [
    "BoughtSource",
    "Cast",
    "LibrarySpec",
    "Machined",
    "MadePart",
    "MockPart",
    "ModifiedPart",
    "Printed",
    "Process",
    "ProvenanceError",
    "SheetMetal",
    "Tube",
    "Turned",
    "made",
    "mock",
    "modified",
    "parse_bought",
]


class ProvenanceError(ValueError):
    """Raised when provenance metadata is missing or invalid."""


def _require(cond: bool, message: str) -> None:
    if not cond:
        raise ProvenanceError(message)


def _positive(name: str, value: Any, *, optional: bool = False) -> None:
    if value is None and optional:
        return
    _require(
        isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0,
        f"{name} must be a positive number, got {value!r}",
    )


def _text(name: str, value: Any) -> None:
    _require(isinstance(value, str) and value.strip() != "", f"{name} must be a non-empty string")


# --------------------------------------------------------------------------- made


@dataclass(frozen=True)
class Process:
    """Base class of the manufacturing processes (sheet metal, tube, machined, turned, printed, cast).
    Every process names its material."""

    tag: ClassVar[str] = ""
    kind: ClassVar[str] = ""

    def validate(self) -> None:  # pragma: no cover - overridden
        raise NotImplementedError

    def to_dict(self) -> dict[str, Any]:
        data = {k: v for k, v in asdict(self).items() if v is not None}
        return {"process": self.kind, "tag": self.tag, **data}


@dataclass(frozen=True)
class SheetMetal(Process):
    """Uniform-thickness stock: cut a flat blank, with optional bends where the maker offers them."""

    tag: ClassVar[str] = "SHEET"
    kind: ClassVar[str] = "sheet_metal"

    material: str
    thickness: float
    bend_radius: float | None = None  # default inside radius; None = the material minimum
    k_factor: float | None = None  # None = the material's K-factor from sheet_metal.toml

    def validate(self) -> None:
        _text("SheetMetal.material", self.material)
        _positive("SheetMetal.thickness", self.thickness)
        _positive("SheetMetal.bend_radius", self.bend_radius, optional=True)
        _require(
            self.k_factor is None
            or (isinstance(self.k_factor, (int, float)) and not isinstance(self.k_factor, bool) and 0 < self.k_factor < 1),
            f"SheetMetal.k_factor must be in (0, 1), got {self.k_factor!r}",
        )


TUBE_PROFILES = ("round", "square", "rectangular", "custom")


def _number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


_SECTION_TOL = 0.002  # mm, for a Tube declaration against STEP measurements


def tube_section_mismatch(measured, profile, size, wall) -> str | None:
    """Check a declaration (including optional per-field import overrides)."""
    expected = measured["size"]
    dims = expected if isinstance(expected, list) else [expected]
    given = size if isinstance(size, (list, tuple)) else [size]

    def number(v):
        return type(v) in (int, float) and math.isfinite(v) and v > 0

    if (profile is not None and profile != measured["profile"] or
            size is not None and (isinstance(size, (list, tuple)) != isinstance(expected, list) or
                                  len(given) != len(dims) or not all(number(v) for v in given) or
                                  math.dist(sorted(given), sorted(dims)) > _SECTION_TOL) or
            wall is not None and (not number(wall) or abs(wall - measured["wall"]) > _SECTION_TOL)):
        return (f"measures as {measured['profile']} tube with outside size {expected} mm and wall "
                f"{measured['wall']} mm (given profile={profile!r}, size={size!r}, wall={wall!r}; "
                f"section tolerance {_SECTION_TOL:g} mm)")
    return None


@dataclass(frozen=True)
class Tube(Process):
    """Bent and laser-cut tube: a profile swept along straights and bends, plus laser cuts.

    ``profile`` is "round" (``size`` = outside diameter), "square" (``size`` = side),
    "rectangular" (``size`` = (x, y)) or "custom" (the builder's ``section()`` gives any
    cross-section; ``size`` and ``wall`` are optional then).
    """

    tag: ClassVar[str] = "TUBE"
    kind: ClassVar[str] = "tube"

    material: str
    profile: str = "round"
    size: float | tuple[float, float] | None = None
    wall: float | None = None
    corner_radius: float | None = None  # outside corner radius of square/rectangular tube; None = stock's
    bend_radius: float | None = None  # default centreline bend radius; None = the stock tooling's

    def validate(self) -> None:
        _text("Tube.material", self.material)
        _require(self.profile in TUBE_PROFILES,
                 f"Tube.profile must be one of {', '.join(TUBE_PROFILES)}, got {self.profile!r}")
        if self.profile == "custom":
            if self.size is not None:
                _require(_number(self.size) and self.size > 0, "Tube.size of a custom profile is its largest "
                         "outside dimension (a positive number) or None")
            _positive("Tube.wall", self.wall, optional=True)
        else:
            if self.profile == "rectangular":
                _require(isinstance(self.size, (tuple, list)) and len(self.size) == 2
                         and all(_number(v) and v > 0 for v in self.size),
                         f"Tube.size of rectangular tube must be (x, y) in mm, got {self.size!r}")
            else:
                _require(_number(self.size) and self.size > 0,
                         f"Tube.size of {self.profile} tube must be a positive number "
                         f"({'outside diameter' if self.profile == 'round' else 'side'}), got {self.size!r}")
            _positive("Tube.wall", self.wall)
            smallest = min(self.size) if isinstance(self.size, (tuple, list)) else self.size
            _require(self.wall < smallest / 2, f"Tube.wall {self.wall} must be less than half of the size {smallest}")
        _positive("Tube.corner_radius", self.corner_radius, optional=True)
        _positive("Tube.bend_radius", self.bend_radius, optional=True)

    @property
    def outer(self) -> tuple[float, float] | None:
        """Outside size (x, y) of the profile, or None for a custom profile without ``size``."""
        if self.size is None:
            return None
        if isinstance(self.size, (tuple, list)):
            return (float(self.size[0]), float(self.size[1]))
        return (float(self.size), float(self.size))

    def to_dict(self) -> dict[str, Any]:
        out = super().to_dict()
        if isinstance(self.size, (tuple, list)):
            out["size"] = list(self.size)
        return out


@dataclass(frozen=True)
class Machined(Process):
    """Machined from stock: a block minus operations from named setups."""

    tag: ClassVar[str] = "MACHINED"
    kind: ClassVar[str] = "machined"

    material: str
    stock: tuple[float, float, float] | None = None
    axes: int = 3
    min_tool_diameter: float = 3.0

    def validate(self) -> None:
        _text("Machined.material", self.material)
        if self.stock is not None:
            _require(
                isinstance(self.stock, (tuple, list)) and len(self.stock) == 3,
                "Machined.stock must be (x, y, z) in project units",
            )
            for i, v in enumerate(self.stock):
                _positive(f"Machined.stock[{i}]", v)
        _require(self.axes in (3, 4, 5), f"Machined.axes must be 3, 4 or 5, got {self.axes!r}")
        _positive("Machined.min_tool_diameter", self.min_tool_diameter)


@dataclass(frozen=True)
class Turned(Process):
    """Turned on a lathe: a revolved profile on one axis plus secondary ops."""

    tag: ClassVar[str] = "TURNED"
    kind: ClassVar[str] = "turned"

    material: str
    bar_diameter: float
    max_length: float | None = None

    def validate(self) -> None:
        _text("Turned.material", self.material)
        _positive("Turned.bar_diameter", self.bar_diameter)
        _positive("Turned.max_length", self.max_length, optional=True)


PRINT_TECHNOLOGIES = ("FDM", "SLA", "SLS", "MJF")


@dataclass(frozen=True)
class Printed(Process):
    """3D printed: a free solid plus print orientation and settings."""

    tag: ClassVar[str] = "PRINTED"
    kind: ClassVar[str] = "printed"

    material: str
    technology: str = "FDM"
    layer_height: float = 0.2
    infill: float = 0.3

    def validate(self) -> None:
        _text("Printed.material", self.material)
        _require(
            self.technology in PRINT_TECHNOLOGIES,
            f"Printed.technology must be one of {', '.join(PRINT_TECHNOLOGIES)}, got {self.technology!r}",
        )
        _positive("Printed.layer_height", self.layer_height)
        _require(0 <= self.infill <= 1, f"Printed.infill must be in [0, 1], got {self.infill!r}")


@dataclass(frozen=True)
class Cast(Process):
    """Investment cast: a free solid, drawn at its finished size, poured in a ceramic shell around a printed or
    wax pattern. The maker scales the pattern for the alloy's shrink and removes the gates; no draft is needed."""

    tag: ClassVar[str] = "CAST"
    kind: ClassVar[str] = "cast"

    material: str

    def validate(self) -> None:
        _text("Cast.material", self.material)


PROCESSES: dict[str, type[Process]] = {
    cls.kind: cls for cls in (SheetMetal, Tube, Machined, Turned, Printed, Cast)
}
TAGS = {cls.kind: cls.tag for cls in PROCESSES.values()}


@dataclass(frozen=True)
class MadePart:
    """Provenance of a made part, declared in its part file: its process and its maker (who makes
    it: a vendor such as "oshcut", or "homegrown" for the user's own shop)."""

    process: Process
    description: str = ""
    maker: str | None = None

    @property
    def tag(self) -> str:
        return self.process.tag

    def to_dict(self) -> dict[str, Any]:
        out = {"kind": "made", "description": self.description, **self.process.to_dict()}
        if self.maker:
            from .makers import registry

            m = registry.get(self.maker)
            out["maker"] = self.maker
            out["maker_name"] = m.name if m else self.maker
            out["maker_kind"] = m.kind if m else None
        return out

    def builder(self):
        """The builder of this part's process (``SheetMetalBuilder``, ``TubeBuilder``,
        ``MachinedBuilder``, ``TurnedBuilder``, ``PrintedBuilder`` or ``CastBuilder``). A made part's
        ``result`` must come from it."""
        from .processes import builder_for

        return builder_for(self)

    def imported(self, path: str, **options: Any):
        """The builder of this part's process with a STEP file's solid as its geometry (a part designed
        in another CAD program): ``result = PART.imported("bracket.step").part()``. A relative path is
        taken from the part file's folder (``parts/``). For any process, ``modify=fn`` passes the
        STEP solid in source coordinates to ``fn``, which returns the edited build123d solid. The
        STEP stays unchanged and DFM runs on the returned geometry. ``rebuild=fn`` makes the same solid from
        first principles (no arguments, STEP coordinates); Gusset compares it with the STEP on every build and
        uses it only when it matches (``use="step"`` keeps the STEP). Machined imports also accept
        ``setups=["+Z", "-Z"]`` (the default) and ``round_corners`` for the verified corner repair."""
        from .processes.imported import caller_file, imported_builder

        return imported_builder(self, path, caller_file=caller_file(2), **options)


def made(process: Process, description: str = "", *, by: str | None = None) -> MadePart:
    """Declare a made part and its maker. Call it at the top of a part file::

        PART = made(by="jlccnc", process=Machined(material="6061-T6"))

    ``by`` is required: a maker id (``oshcut``, ``rmfg``, ``sendcutsend``, ``jlccnc``, ``jlc3dp``,
    ``digitalmetal``, ``homegrown`` or an addon's) that makes this process. The maker's stock, tooling and limits
    define the part's DFM.
    """
    _require(
        isinstance(process, Process) and type(process) is not Process,
        "made(process=...) needs SheetMetal(...), Tube(...), Machined(...), Turned(...), Printed(...) or Cast(...)",
    )
    process.validate()
    _require(isinstance(description, str), "made(description=...) must be a string")
    from .makers import registry

    makers_for = [m.id for m in registry.for_process(process.kind)]
    _require(isinstance(by, str) and by.strip() != "",
             f"made(by=...) is required: who makes this part ({process.kind} makers: {', '.join(makers_for)})")
    maker = registry.get(by)
    _require(maker is not None, f"made(by={by!r}): no such maker; {process.kind} makers: {', '.join(makers_for)}")
    _require(maker.offers(process.kind),
             f"made(by={by!r}): {maker.name} does not make {process.kind.replace('_', ' ')} parts; "
             f"{process.kind} makers: {', '.join(makers_for)}")
    return MadePart(process=process, description=description, maker=maker.id)


# ----------------------------------------------------------------- modified bought

# The processes that can modify a bought part: they only take material away (cut to length, drill, tap, mill a
# flat, turn down a diameter). Decided with Faraz on 2026-12-09 (Scratchpad "Modified bought parts", Q4 A).
MODIFY_PROCESSES = ("machined", "turned")


@dataclass(frozen=True)
class ModifiedPart(MadePart):
    """Provenance of a modified bought part: the bought component ``component`` (in ``components/<component>/``,
    unchanged), then machined or turned by ``maker`` (``changes``: what is done to it, in words). Its geometry starts
    from the bought part's solid (``PART.builder(modify=fn)``) and may only lose material. It costs a purchase and a
    machining job, so the agent makes one only when the user allowed it (see ``docs/design.md``, "Modified bought
    parts")."""

    component: str = ""
    changes: tuple[str, ...] = ()
    why: str = ""

    def to_dict(self) -> dict[str, Any]:
        out = super().to_dict()
        out["modified"] = {"component": self.component, "changes": list(self.changes),
                           **({"why": self.why} if self.why else {})}
        return out

    def builder(self, modify=None, **options: Any):
        """The process's builder with the bought part's solid as its geometry, edited by ``modify(solid)`` (the
        solid in the component's own coordinates; return the edited build123d solid): ``result =
        PART.builder(modify=cut).part()``. The kernel loads the bought part; the edit may only remove material, and
        DFM checks only the faces it made. A machined part also takes ``setups=["+Z", "-Z"]``."""
        from .processes.modified import modified_builder

        return modified_builder(self, modify, **options)

    def imported(self, path: str, **options: Any):
        raise ProvenanceError("a modified bought part starts from its bought component, not a STEP file: "
                              "result = PART.builder(modify=fn).part()")


def modified(component: str, *, by: str | None = None, process: Process | None = None,
             changes: list[str] | tuple[str, ...] = (), why: str = "", description: str = "") -> ModifiedPart:
    """Declare a modified bought part: the bought component ``component`` (``components/<component>/``) machined
    or turned by ``by`` to fit. Call it at the top of a part file::

        PART = modified("rail_2020", by="homegrown", process=Machined(material="6063-T5"),
                        changes=["Cut to 280 mm", "Two 5.5 mm holes through, 20 mm from each end"],
                        why="the motor plate needs the rail drilled; no made part can reach")
        result = PART.builder(modify=lambda rail: rail - holes).part()

    ``process`` is ``Machined(...)`` or ``Turned(...)`` (the material is the bought part's). ``changes`` lists what
    the maker does, one change per item, in words a machinist reads; ``why`` says why no made part could do it."""
    _require(isinstance(component, str) and re.fullmatch(r"[a-z][a-z0-9_]*", component or "") is not None,
             "modified(component) is the bought component's name (its folder in components/)")
    _require(isinstance(process, Process) and process.kind in MODIFY_PROCESSES,
             "modified(process=...) is Machined(...) or Turned(...): a bought part is only modified by taking "
             "material away")
    _require(isinstance(changes, (list, tuple)) and len(changes) > 0
             and all(isinstance(c, str) and c.strip() for c in changes),
             "modified(changes=[...]) lists what the maker does to the bought part, one change per item "
             "(\"Cut to 280 mm\", \"Two 5.5 mm holes through\")")
    _require(isinstance(why, str), "modified(why=...) must be a string")
    base = made(process, description, by=by)
    return ModifiedPart(process=base.process, description=base.description, maker=base.maker,
                        component=component, changes=tuple(c.strip() for c in changes), why=why.strip())


# --------------------------------------------------------------------------- mock

# What a mock may become when it is locked down: a bought component, a made part of a process, or
# either (not decided).
MOCK_BECOMES = ("either", "bought", *PROCESSES)


@dataclass(frozen=True)
class MockPart:
    """Provenance of a mock part: a stand-in whose source (vendor or maker) is not decided yet.

    The agent models it from scratch in plain build123d around its attach points (``FRAMES``, at
    least one). It takes space, mass and joints in the assembly, but has no maker, no DFM and no
    quote until it is locked down to a bought component or a made part."""

    description: str
    becomes: str = "either"
    mass: float | None = None  # kg; None = volume x a generic density (data/mechanics.toml)
    spec: tuple[tuple[str, Any], ...] = ()  # what the vendor says (od_tolerance, ...): the spec card, as pairs

    tag: ClassVar[str] = "MOCK"

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"kind": "mock", "tag": self.tag, "description": self.description,
                               "becomes": self.becomes}
        if self.mass is not None:
            out["mass"] = self.mass
        if self.spec:
            out["spec"] = {k: list(v) if isinstance(v, tuple) else v for k, v in self.spec}
        return out


def mock(description: str, *, becomes: str = "either", mass: float | None = None,
         spec: dict[str, Any] | None = None) -> MockPart:
    """Declare a mock part: a stand-in whose vendor or maker is not decided yet. Call it at the top
    of a part file, before any geometry::

        PART = mock("Gear pump, about 40 x 40 x 62 mm, 8 mm shaft", becomes="bought", mass=0.35)
        ...                      # plain build123d
        result = body
        FRAMES = {"mount": Location((0, 0, 0))}   # at least one attach point

    ``becomes`` says what it will be when it is locked down: ``"bought"``, a process
    (``"sheet_metal"``, ``"tube"``, ``"machined"``, ``"turned"``, ``"printed"``, ``"cast"``) or ``"either"``.
    ``mass`` (kg) is optional. ``spec`` is what the vendor's listing says that Gusset can use, like a bought
    component's ``[spec]``: ``od_tolerance=[0.025, 0.05]`` (mm from nominal) or ``"s7"`` for a press-in part's
    seat (data/fits.toml), which comes before the catalog's default.
    """
    _require(isinstance(description, str) and description.strip() != "",
             "mock(description) is required: say what the part is (what it does, its rough size, its interfaces)")
    _require(becomes in MOCK_BECOMES, f"mock(becomes=...) must be one of {', '.join(MOCK_BECOMES)}, got {becomes!r}")
    _positive("mock(mass=...)", mass, optional=True)
    table = parse_spec(spec, "mock(spec=...)") if spec is not None else {}
    return MockPart(description=description.strip(), becomes=becomes,
                    mass=float(mass) if mass is not None else None,
                    spec=tuple((k, tuple(v) if isinstance(v, list) else v) for k, v in table.items()))


# ------------------------------------------------------------------------- bought

# user_download: a file the user downloaded with their own browser and dropped; in_app_download: a STEP
# the user downloaded in the in-app vendor browser Gusset had until 2026-12-09 (older projects); vendor_api:
# fetched from the vendor by Gusset (McMaster-Carr: mcmaster-cli; an addon: its API)
# (gusset.vendors); user_step: the user's own part; parametric: a catalog generator.
CAD_ORIGINS = ("user_download", "in_app_download", "vendor_api", "parametric", "user_step")
VENDOR_ORIGINS = ("user_download", "in_app_download", "vendor_api")
_LIBRARY_PREFIXES = ("bd_warehouse.", "gusset.catalog.generators.")
_URL = re.compile(r"^https?://\S+$")
FRAME_KINDS = ("axis", "plane", "point", "frame")


@dataclass(frozen=True)
class LibrarySpec:
    generator: str
    size: str
    params: dict[str, Any] = field(default_factory=dict)
    order_as: dict[str, Any] = field(default_factory=dict)
    family: str | None = None  # the catalog family (data/catalog.toml)
    options: dict[str, Any] = field(default_factory=dict)  # choices that do not change the model (seals)


@dataclass(frozen=True)
class BoughtSource:
    """Provenance of a bought component (``component.toml``)."""

    vendor: str
    description: str
    cad_origin: str
    part_number: str | None = None
    url: str | None = None
    retrieved: str | None = None
    library: LibrarySpec | None = None
    frames: dict[str, dict[str, Any]] = field(default_factory=dict)  # [frames]: joint frames (STEP imports)
    datums: dict[str, dict[str, Any]] = field(default_factory=dict)  # [datums]: named axes, planes, points (drawn)
    spec: dict[str, Any] = field(default_factory=dict)  # [spec]: bore, OD, width, thread, ...
    geometry_use: str = "rebuild"  # [geometry] use: "step" keeps model.step even when rebuild.py matches it

    @property
    def tag(self) -> str:
        return "BOUGHT"

    @property
    def label(self) -> str:
        """Vendor and part number, as the tree and BOM show it."""
        if self.vendor == "library" and self.library is not None:
            order = self.library.order_as
            hint = order.get("part_number") or order.get("search")
            base = f"library {self.library.size}"
            return f"{base} (order: {order.get('vendor', '?')} {hint})" if hint else base
        return f"{self.vendor} {self.part_number}" if self.part_number else self.vendor

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "kind": "bought",
            "tag": self.tag,
            "vendor": self.vendor,
            "description": self.description,
            "cad_origin": self.cad_origin,
        }
        for key in ("part_number", "url", "retrieved"):
            if getattr(self, key):
                data[key] = getattr(self, key)
        if self.library is not None:
            data["library"] = {k: v for k, v in asdict(self.library).items() if v not in (None, {})}
        if self.spec:
            data["spec"] = dict(self.spec)
        if self.frames:
            data["frame_names"] = sorted(self.frames)
        if self.datums:
            data["datum_names"] = sorted(self.datums)
        if self.geometry_use != "rebuild":
            data["geometry_use"] = self.geometry_use
        return data


def parse_bought(data: dict[str, Any], *, where: str = "component.toml") -> BoughtSource:
    """Validate the parsed TOML of a ``component.toml`` and return its provenance."""
    source = data.get("source")
    _require(isinstance(source, dict), f"{where}: missing [source] table")
    _require(source.get("kind") == "bought", f"{where}: [source] kind must be \"bought\"")
    vendor = source.get("vendor")
    _require(isinstance(vendor, str) and vendor.strip() != "", f"{where}: [source] vendor is required")
    vendor = vendor.strip().lower()
    description = source.get("description")
    _require(
        isinstance(description, str) and description.strip() != "",
        f"{where}: [source] description is required",
    )
    origin = source.get("cad_origin")
    _require(
        origin in CAD_ORIGINS,
        f"{where}: [source] cad_origin must be one of {', '.join(CAD_ORIGINS)}, got {origin!r}",
    )
    part_number = source.get("part_number")
    _require(
        part_number is None or (isinstance(part_number, str) and part_number.strip() != ""),
        f"{where}: [source] part_number must be a non-empty string when given",
    )
    url = source.get("url")
    _require(url is None or (isinstance(url, str) and _URL.match(url)), f"{where}: [source] url must be http(s)")
    retrieved = source.get("retrieved")
    if isinstance(retrieved, _dt.date):
        retrieved = retrieved.isoformat()
    if retrieved is not None:
        try:
            _dt.date.fromisoformat(str(retrieved))
        except ValueError as exc:
            raise ProvenanceError(f"{where}: [source] retrieved must be an ISO date (YYYY-MM-DD)") from exc

    library = None
    if vendor == "library":
        _require(origin == "parametric", f"{where}: library components must have cad_origin = \"parametric\"")
        lib = data.get("library")
        _require(isinstance(lib, dict), f"{where}: vendor = \"library\" needs a [library] table")
        generator = lib.get("generator")
        _require(
            isinstance(generator, str) and generator.startswith(_LIBRARY_PREFIXES),
            f"{where}: [library] generator must name a bd_warehouse.* class or a gusset.catalog.generators.* "
            "generator",
        )
        size = lib.get("size")
        _require(isinstance(size, str) and size.strip() != "", f"{where}: [library] size is required")
        params = lib.get("params", {})
        _require(isinstance(params, dict), f"{where}: [library] params must be a table")
        order_as = lib.get("order_as", {})
        _require(isinstance(order_as, dict), f"{where}: [library] order_as must be a table")
        family = lib.get("family")
        _require(family is None or (isinstance(family, str) and family.strip() != ""),
                 f"{where}: [library] family must be a catalog family id")
        options = lib.get("options", {})
        _require(isinstance(options, dict), f"{where}: [library] options must be a table")
        library = LibrarySpec(generator=generator, size=size, params=dict(params), order_as=dict(order_as),
                              family=family, options=dict(options))
    else:
        _require("library" not in data, f"{where}: [library] is only allowed with vendor = \"library\"")
        _require(origin != "parametric", f"{where}: cad_origin = \"parametric\" needs vendor = \"library\"")
        if vendor == "mcmaster":
            _require(part_number is not None, f"{where}: McMaster components need part_number")
            _require(
                origin in VENDOR_ORIGINS,
                f"{where}: McMaster CAD comes from a download or McMaster's API (cad_origin = one of "
                f"{', '.join(VENDOR_ORIGINS)})",
            )

    return BoughtSource(
        vendor=vendor,
        description=description.strip(),
        cad_origin=origin,
        part_number=part_number,
        url=url,
        retrieved=retrieved,
        library=library,
        frames=parse_frames(data.get("frames"), where),
        datums=parse_datums(data.get("datums"), data.get("frames"), where),
        spec=parse_spec(data.get("spec"), where),
        geometry_use=_geometry_use(data.get("geometry"), where, library is not None),
    )


def _geometry_use(table: Any, where: str, library: bool) -> str:
    """``[geometry] use``: a STEP component's ``rebuild.py`` is used when it matches ``model.step`` ("rebuild", the
    default) or never ("step")."""
    if table is None:
        return "rebuild"
    _require(isinstance(table, dict), f"{where}: [geometry] must be a table")
    _require(not library, f"{where}: [geometry] is only for a component from a STEP file")
    _require(set(table) <= {"use"}, f"{where}: [geometry] has only use")
    use = table.get("use", "rebuild")
    _require(use in ("rebuild", "step"), f'{where}: [geometry] use is "rebuild" or "step", not {use!r}')
    return use


def _vec3(value: Any) -> bool:
    return (isinstance(value, (list, tuple)) and len(value) == 3
            and all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in value))


def parse_frames(table: Any, where: str = "component.toml", section: str = "frames") -> dict[str, dict[str, Any]]:
    """``[frames]``: named joint frames in the component's own coordinates, each
    ``{origin = [x, y, z], z = [..], x = [..] (optional), kind = "axis"|"plane"|"point"}``. ``[datums]`` has the
    same form."""
    if table is None:
        return {}
    _require(isinstance(table, dict), f"{where}: [{section}] must be a table of name = {{origin, z, kind}}")
    out = {}
    for name, fr in table.items():
        _require(isinstance(fr, dict), f"{where}: [{section}] {name} must be a table")
        _require(re.fullmatch(r"[a-z][a-z0-9_]{0,40}", str(name)) is not None,
                 f"{where}: [{section}] name {name!r} must be lowercase letters, digits and _")
        _require(_vec3(fr.get("origin")), f"{where}: [{section}] {name}.origin must be [x, y, z]")
        _require(_vec3(fr.get("z")) and any(abs(v) > 1e-9 for v in fr["z"]),
                 f"{where}: [{section}] {name}.z must be a direction [x, y, z]")
        _require(fr.get("x") is None or _vec3(fr["x"]),
                 f"{where}: [{section}] {name}.x must be a direction [x, y, z]")
        kind = fr.get("kind", "frame")
        _require(kind in FRAME_KINDS,
                 f"{where}: [{section}] {name}.kind must be one of {', '.join(FRAME_KINDS)}")
        out[str(name)] = {k: (list(v) if isinstance(v, (list, tuple)) else v) for k, v in fr.items()}
        out[str(name)]["kind"] = kind
    return out


def parse_datums(table: Any, frames: Any, where: str = "component.toml") -> dict[str, dict[str, Any]]:
    """``[datums]``: the component's named axes, planes and points (a hub's axle axis, a mounting face), drawn in
    the viewport with their names and usable as joint frames. A name in both [frames] and [datums] is an error."""
    out = parse_frames(table, where, "datums")
    both = sorted(set(out) & set(frames or {})) if isinstance(frames, dict) else []
    _require(not both, f"{where}: {', '.join(both)} is in both [frames] and [datums]; a datum is a joint frame too, "
             "so name it once (in [datums])")
    return out


def parse_spec(table: Any, where: str = "component.toml") -> dict[str, Any]:
    """``[spec]``: the spec card (bore, od, width, thread, length, loads ...): numbers, strings or
    lists of them."""
    if table is None:
        return {}
    _require(isinstance(table, dict), f"{where}: [spec] must be a table")
    for k, v in table.items():
        ok = isinstance(v, (int, float, str, bool)) or (isinstance(v, list) and all(
            isinstance(x, (int, float, str)) for x in v))
        _require(ok, f"{where}: [spec] {k} must be a number, text or a list of them")
    return dict(table)

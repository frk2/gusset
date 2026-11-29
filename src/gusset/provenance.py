"""Provenance metadata: every part and component says where it comes from.

A component is either **made** (a build123d part file that declares its
manufacturing process with ``PART = made(process=...)``) or **bought** (a
``components/<name>/component.toml`` with a ``[source]`` table). Missing or
invalid provenance is an error; see ``docs/design.md``.
"""

from __future__ import annotations

import datetime as _dt
import re
from dataclasses import asdict, dataclass, field
from typing import Any, ClassVar

__all__ = [
    "BoughtSource",
    "LibrarySpec",
    "Machined",
    "MadePart",
    "Printed",
    "Process",
    "ProvenanceError",
    "SheetMetal",
    "Turned",
    "made",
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
    """Base class of the four manufacturing processes."""

    tag: ClassVar[str] = ""
    kind: ClassVar[str] = ""

    def validate(self) -> None:  # pragma: no cover - overridden
        raise NotImplementedError

    def to_dict(self) -> dict[str, Any]:
        data = {k: v for k, v in asdict(self).items() if v is not None}
        return {"process": self.kind, "tag": self.tag, **data}


@dataclass(frozen=True)
class SheetMetal(Process):
    """Bent sheet metal: uniform thickness, flat blank plus bends."""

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


PROCESSES: dict[str, type[Process]] = {
    cls.kind: cls for cls in (SheetMetal, Machined, Turned, Printed)
}
TAGS = {cls.kind: cls.tag for cls in PROCESSES.values()}


@dataclass(frozen=True)
class MadePart:
    """Provenance of a made part, declared in its part file."""

    process: Process
    description: str = ""

    @property
    def tag(self) -> str:
        return self.process.tag

    def to_dict(self) -> dict[str, Any]:
        return {"kind": "made", "description": self.description, **self.process.to_dict()}

    def builder(self):
        """The builder of this part's process (``SheetMetalBuilder``, ``MachinedBuilder``,
        ``TurnedBuilder`` or ``PrintedBuilder``). A made part's ``result`` must come from it."""
        from .processes import builder_for

        return builder_for(self)


def made(process: Process, description: str = "") -> MadePart:
    """Declare a made part. Call it at the top of a part file::

        PART = made(process=Machined(material="6061-T6"))
    """
    _require(
        isinstance(process, Process) and type(process) is not Process,
        "made(process=...) needs SheetMetal(...), Machined(...), Turned(...) or Printed(...)",
    )
    process.validate()
    _require(isinstance(description, str), "made(description=...) must be a string")
    return MadePart(process=process, description=description)


# ------------------------------------------------------------------------- bought

CAD_ORIGINS = ("user_download", "parametric", "user_step")
_LIBRARY_PREFIX = "bd_warehouse."
_URL = re.compile(r"^https?://\S+$")


@dataclass(frozen=True)
class LibrarySpec:
    generator: str
    size: str
    params: dict[str, Any] = field(default_factory=dict)
    order_as: dict[str, Any] = field(default_factory=dict)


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
            data["library"] = asdict(self.library)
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
            isinstance(generator, str) and generator.startswith(_LIBRARY_PREFIX),
            f"{where}: [library] generator must name a {_LIBRARY_PREFIX}* class",
        )
        size = lib.get("size")
        _require(isinstance(size, str) and size.strip() != "", f"{where}: [library] size is required")
        params = lib.get("params", {})
        _require(isinstance(params, dict), f"{where}: [library] params must be a table")
        order_as = lib.get("order_as", {})
        _require(isinstance(order_as, dict), f"{where}: [library] order_as must be a table")
        library = LibrarySpec(generator=generator, size=size, params=dict(params), order_as=dict(order_as))
    else:
        _require("library" not in data, f"{where}: [library] is only allowed with vendor = \"library\"")
        _require(origin != "parametric", f"{where}: cad_origin = \"parametric\" needs vendor = \"library\"")
        if vendor == "mcmaster":
            _require(part_number is not None, f"{where}: McMaster components need part_number")
            _require(
                origin == "user_download",
                f"{where}: McMaster CAD must be a user download (cad_origin = \"user_download\")",
            )

    return BoughtSource(
        vendor=vendor,
        description=description.strip(),
        cad_origin=origin,
        part_number=part_number,
        url=url,
        retrieved=retrieved,
        library=library,
    )

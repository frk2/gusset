"""What every process builder shares: the builder base class and DFM findings."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, ClassVar

from ..provenance import MadePart, Process, ProvenanceError
from . import data
from .rules import RULES, SEVERITY_RANK


class BuilderError(ProvenanceError):
    """The part's result does not come from its declared process's builder, or a builder
    operation was given invalid arguments."""


@dataclass
class Finding:
    """One DFM result: a rule that passed with a note, warned, or failed."""

    rule: str
    severity: str  # error | warning | info
    message: str
    measured: float | str | None = None
    limit: float | str | None = None
    unit: str = "mm"
    faces: list = field(default_factory=list)  # TopoDS faces of the final shape
    edges: list = field(default_factory=list)  # TopoDS edges of the final shape

    def __post_init__(self) -> None:
        if self.rule not in RULES:
            raise ValueError(f"unknown DFM rule {self.rule!r}")
        if self.severity not in SEVERITY_RANK:
            raise ValueError(f"unknown severity {self.severity!r}")

    def to_dict(self, component: str, root_shape) -> dict[str, Any]:
        from .. import topology

        refs = []
        for kind, subs in (("face", self.faces), ("edge", self.edges)):
            seen: list = []
            for sub in subs:
                sub = sub.wrapped if hasattr(sub, "wrapped") else sub
                if any(sub.IsSame(s) for s in seen):
                    continue
                seen.append(sub)
                ref = topology.reference(component, "part", kind, root_shape, sub)
                if ref.get("index"):
                    refs.append(ref)
        out: dict[str, Any] = {"rule": self.rule, "severity": self.severity, "message": self.message,
                               "title": RULES[self.rule].title}
        for key in ("measured", "limit"):
            value = getattr(self, key)
            if value is not None:
                out[key] = round(value, 4) if isinstance(value, float) else value
        if self.measured is not None or self.limit is not None:
            out["unit"] = self.unit
        out["refs"] = refs
        return out


def sort_findings(findings: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return sorted(findings, key=lambda f: (SEVERITY_RANK[f["severity"]], f["rule"]))


def summarize(findings: list[dict[str, Any]]) -> dict[str, int]:
    out = {"errors": 0, "warnings": 0, "info": 0}
    for f in findings:
        out[{"error": "errors", "warning": "warnings", "info": "info"}[f["severity"]]] += 1
    return out


def fmt(x: float) -> str:
    """Short number for messages: 2.5, 0.88, 12."""
    return f"{x:.3f}".rstrip("0").rstrip(".") if abs(x - round(x)) > 1e-9 else str(int(round(x)))


class ProcessBuilder:
    """Base class of the four process builders.

    A part file creates its builder from its provenance header, ``b = PART.builder()``,
    applies operations, and assigns ``result = b.part()`` (or the builder itself).
    """

    process_cls: ClassVar[type[Process]] = Process
    name: ClassVar[str] = ""  # "sheet metal", "machined", ...
    export_kinds: ClassVar[tuple[str, ...]] = ()

    def __init__(self, part: MadePart | Process):
        process = part.process if isinstance(part, MadePart) else part
        if not isinstance(process, self.process_cls):
            raise BuilderError(
                f"{type(self).__name__} needs a {self.process_cls.__name__}(...) process, "
                f"got {type(process).__name__}"
            )
        process.validate()
        self.process = process
        self._shape = None  # cached build123d shape of the finished part
        self.notes: list[str] = []

    # ----------------------------------------------------------------- build
    def _changed(self) -> None:
        self._shape = None

    def _build(self):  # pragma: no cover - overridden
        raise NotImplementedError

    def part(self):
        """The finished part (a build123d ``Part``), built from the operations so far."""
        if self._shape is None:
            shape = self._build()
            if hasattr(shape, "clean"):
                shape = shape.clean()
            shape = as_part(shape)
            try:
                shape._gusset_builder = self
            except AttributeError:  # pragma: no cover - build123d shapes accept attributes
                pass
            self._shape = shape
        return self._shape

    @property
    def shape(self):
        return self.part()

    # -------------------------------------------------------------- DFM
    def dfm(self) -> list[Finding]:
        """Run this process's DFM rules on the finished part."""
        self.part()
        findings = self._material_findings()
        findings += self._dfm()
        return findings

    def _dfm(self) -> list[Finding]:  # pragma: no cover - overridden
        return []

    def _material_findings(self) -> list[Finding]:
        canonical, info = data.material(self.process.material)
        if canonical is None:
            known = ", ".join(data.known_materials(self.process.kind))
            return [Finding("common.material", "warning",
                            f"material {self.process.material!r} is not in Gusset's data; generic limits apply "
                            f"(known for {self.name}: {known})", measured=self.process.material, unit="")]
        if self.process.kind not in info.get("processes", []):
            return [Finding("common.material", "warning",
                            f"{canonical} is not usually used for {self.name} parts", measured=canonical, unit="")]
        return []

    # ----------------------------------------------------------- outputs
    def summary(self) -> dict[str, Any]:
        """Process facts for the DFM panel and the agent (setups, bends, orientation...)."""
        return {}

    def extras(self, cache_dir: Path, name: str) -> dict[str, Any]:
        """Extra shapes for the viewer (for example the flat pattern); written as BREP."""
        return {}

    def export(self, kind: str, out_dir: Path, name: str) -> list[Path]:
        """Write the export files of ``kind`` (see ``export_kinds``) and return their paths."""
        kinds = (*self.export_kinds, "all")
        if kind not in kinds:
            raise BuilderError(f"{self.name} parts export {', '.join(kinds)}; not {kind!r}")
        out_dir = Path(out_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        if kind == "all":
            files: list[Path] = []
            for k in self.export_kinds:
                files += self._export(k, out_dir, name)
            return files
        return self._export(kind, out_dir, name)

    def _export(self, kind: str, out_dir: Path, name: str) -> list[Path]:  # pragma: no cover
        raise NotImplementedError

    def _export_step(self, out_dir: Path, name: str, shape=None) -> list[Path]:
        from ..geometry import write_step

        shape = shape if shape is not None else self.part()
        return [write_step(shape.wrapped, out_dir / f"{name}.step")]


def as_part(shape):
    """A build123d ``Part`` for any solid-like shape (``Part(solid.wrapped)`` would be empty)."""
    from build123d import Compound, Part

    if isinstance(shape, Part):
        return shape
    wrapped = shape.wrapped if hasattr(shape, "wrapped") else shape
    from OCP.TopAbs import TopAbs_COMPOUND

    if wrapped.ShapeType() == TopAbs_COMPOUND:
        return Part(wrapped)
    return Part(Compound([shape if hasattr(shape, "wrapped") else Compound(wrapped)]).wrapped)


def resolve_builder(value: Any) -> ProcessBuilder | None:
    """The builder behind a part file's ``result`` (a builder, or a shape a builder made)."""
    if isinstance(value, ProcessBuilder):
        return value
    builder = getattr(value, "_gusset_builder", None)
    return builder if isinstance(builder, ProcessBuilder) else None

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
    action: str | None = None  # what the app offers for it: "refresh_stock:<maker>" (catalog not downloaded)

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
        if self.action:
            out["action"] = self.action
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
    clean_geometry: ClassVar[bool] = True

    def __init__(self, part: MadePart | Process):
        process = part.process if isinstance(part, MadePart) else part
        if not isinstance(process, self.process_cls):
            raise BuilderError(
                f"{type(self).__name__} needs a {self.process_cls.__name__}(...) process, "
                f"got {type(process).__name__}"
            )
        process.validate()
        self.process = process
        self.maker_id: str | None = part.maker if isinstance(part, MadePart) else None
        self._shape = None  # cached build123d shape of the finished part
        self.notes: list[str] = []
        self.second_ops: list[dict[str, Any]] = []  # a ream or bore after the part's own process (gusset.fits)
        self.toleranced: list[dict[str, Any]] = []  # features that ask their maker for a tolerance class (tol=)

    # ----------------------------------------------------------------- build
    def _changed(self) -> None:
        self._shape = None

    def _build(self):  # pragma: no cover - overridden
        raise NotImplementedError

    def part(self):
        """The finished part (a build123d ``Part``), built from the operations so far."""
        if self._shape is None:
            shape = self._build()
            if self.clean_geometry and hasattr(shape, "clean"):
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
        findings += self._maker_findings()
        findings += self._dfm()
        findings += self._tolerance_findings()
        return findings

    # -------------------------------------------------------------- tolerances and second operations
    # The operation a feature is made by for gusset.fits ("laser", "drilled", ...): the process's default.
    seat_op: ClassVar[str] = ""

    def _hole_class(self, tol: Any, what: str) -> str | None:
        """A feature's ``tol=``: an ISO 286 hole class such as "H7", or None."""
        if tol is None:
            return None
        from ..fits import FitError, is_hole

        try:
            if not isinstance(tol, str) or not is_hole(tol):
                raise FitError(f"{tol!r} is not a hole class")
        except FitError as e:
            raise BuilderError(f"{what}: tol is an ISO 286 hole class such as \"H7\" ({e})") from e
        return tol.strip()

    def add_toleranced(self, op: str, diameter: float, tol: Any, *, count: int = 1, axes=None,
                       feature: str = "") -> None:
        """A feature that asks its maker to hold ``tol`` (an ISO 286 hole class) on ``diameter``: the maker's
        standard tolerance or a tighter option (``tolerance.maker`` checks it; an option may cost extra)."""
        cls = self._hole_class(tol, feature or op)
        if cls is None:
            return
        self.toleranced.append({"op": op, "diameter": float(diameter), "class": cls, "count": int(count),
                                "axes": axes, "feature": feature or op})

    def add_second_op(self, kind: str, diameter: float, tol: Any = "H7", *, by: str | None = None, count: int = 1,
                      before: float | None = None, before_range: tuple[float, float] | None = None,
                      depth: float | None = None, axes=None, feature: str = "", after: str | None = None
                      ) -> dict[str, Any]:
        """A second operation (``kind``: ream or bore) that brings ``diameter`` to ``tol`` after the part's own
        process. ``by`` is the maker that does it: by default the part's maker when it does, else Homegrown.
        ``before`` is the size the part's process leaves (a pilot), ``before_range`` its spread (a tube's ID);
        ``after`` the operation that leaves it (data/fits.toml [process]: drilled, milled, laser...)."""
        from ..fits import data as fit_data
        from ..fits import second_op_maker
        from ..makers import registry

        known = tuple(fit_data()["second_op"])
        if kind not in known:
            raise BuilderError(f"a second operation is one of {', '.join(known)}, got {kind!r}")
        if not diameter > 0:
            raise BuilderError(f"{kind}(): the diameter must be positive, got {diameter!r}")
        cls = self._hole_class(tol, kind) or "H7"
        who = second_op_maker(self.maker_id, kind, by)
        if registry.get(who) is None:
            raise BuilderError(f"{kind}(by={who!r}): no such maker; makers: {', '.join(registry.ids())}")
        entry = {"kind": kind, "diameter": float(diameter), "class": cls, "by": who, "count": int(count),
                 "before": None if before is None else float(before),
                 "before_range": None if before_range is None else [float(v) for v in before_range],
                 "depth": None if depth is None else float(depth), "axes": axes, "feature": feature or kind,
                 "after": after}
        self.second_ops.append(entry)
        self._changed()
        return entry

    def tolerance_summary(self) -> dict[str, Any]:
        """``second_ops`` and ``toleranced`` for the part's process_info (the Process tab, the BOM, the fit check)."""
        from ..fits import maker_name

        out: dict[str, Any] = {}
        if self.second_ops:
            out["second_ops"] = [{**op, "by_name": maker_name(op["by"])} for op in self.second_ops]
        if self.toleranced:
            out["toleranced"] = [dict(t) for t in self.toleranced]
        return out

    def _cylinder_faces(self, diameter: float) -> list:
        """The finished part's cylindrical faces of ``diameter`` (to show a feature's faces)."""
        try:
            return [f for f in self.part().faces() if f.geom_type.name == "CYLINDER"
                    and abs(2 * f.radius - diameter) < 0.01]
        except Exception:  # noqa: BLE001 - only for highlighting
            return []

    def _tolerance_findings(self) -> list[Finding]:
        """``second_op.maker``, ``second_op.stock`` and ``tolerance.maker``."""
        from .. import fits
        from ..makers import registry

        out: list[Finding] = []
        for op in self.second_ops:
            d, cls, kind = op["diameter"], op["class"], op["kind"]
            maker = registry.get(op["by"])
            name = maker.name if maker else op["by"]
            faces = self._cylinder_faces(d)
            if maker is None or kind not in maker.second_ops():
                why = ("add a mill or a lathe to your shop (Settings -> Manufacturers -> Homegrown)"
                       if maker is not None and maker.kind == "homegrown" else
                       "name a maker that does (by=\"homegrown\" for your own shop)")
                out.append(Finding("second_op.maker", "error", f"{op['feature']}: {name} does not {kind}; {why}",
                                   measured=name, unit="", faces=faces))
            lo, hi = fits.limits(cls, d)
            span = op.get("before_range") or ([op["before"], op["before"]] if op.get("before") is not None else None)
            if span is None:
                continue
            if kind == "ream":
                a_min, a_max = fits.ream_allowance(d)
                if span[1] > d - a_min + 1e-9 or span[0] < d - a_max - 1e-9:
                    out.append(Finding(
                        "second_op.stock", "error",
                        f"{op['feature']}: a reamer takes {fmt(a_min)}–{fmt(a_max)} mm off Ø{fmt(d)}, so the hole "
                        f"before it must be Ø{fmt(d - a_max)}–{fmt(d - a_min)}; it is Ø{fmt(span[0])}–{fmt(span[1])}"
                        + (": bore it instead (a single-point bore takes any stock)" if span[1] < d + hi else ""),
                        measured=f"Ø{fmt(span[0])}–{fmt(span[1])}", limit=f"Ø{fmt(d - a_max)}–{fmt(d - a_min)}",
                        faces=faces))
            elif span[1] > d + hi + 1e-9:
                out.append(Finding("second_op.stock", "error",
                                   f"{op['feature']}: the hole is Ø{fmt(span[1])} before the {kind}, past Ø{fmt(d)} "
                                   f"{cls}'s largest size ({fmt(d + hi)}): nothing is left to {kind}",
                                   measured=fmt(span[1]), limit=f"<= {fmt(d + hi)}", faces=faces))

        for t in self.toleranced:
            d, cls = t["diameter"], t["class"]
            standard, *options = fits.tiers(self.maker_id, self.process.kind, t["op"])
            name = fits.maker_name(self.maker_id)
            faces = self._cylinder_faces(d)
            lo, hi = fits.limits(cls, d)
            need = f"{cls} ({fits.range_text(d, lo, hi)}, {fits.fmt_um(hi - lo)})"
            if fits.holds(standard["tolerance"], cls, d):
                continue  # the maker's standard tolerance holds it
            tight = next((o for o in options if fits.holds(o["tolerance"], cls, d)), None)
            if tight is not None:
                out.append(Finding("tolerance.maker", "info",
                                   f"{t['feature']}: Ø{fmt(d)} {need}: ask {name} for its {tight['name']} tolerance "
                                   f"{fits.describe(tight['tolerance'])}"
                                   + (" (extra cost)" if tight.get("cost") else ""), faces=faces, unit=""))
                continue
            out.append(Finding("tolerance.maker", "error",
                               f"{t['feature']}: Ø{fmt(d)} {need}: {name} holds "
                               f"{fits.describe((options or [standard])[-1]['tolerance'])} at best; make it "
                               f"Ø{fmt(fits.pilot(d))} and ream it (ream=\"{cls}\"), or bore it",
                               measured=fits.describe((options or [standard])[-1]["tolerance"]),
                               limit=fits.fmt_um(hi - lo), unit="", faces=faces))
        return out

    # -------------------------------------------------------------- maker
    @property
    def maker(self):
        """The part's ``Maker`` (``made(by=...)``), or None for a builder made from a bare process."""
        if not self.maker_id:
            return None
        from ..makers import registry

        return registry.get(self.maker_id)

    @property
    def strict(self) -> bool:
        """Stock the maker lacks is an error (a vendor), not a warning (Homegrown, no maker)."""
        m = self.maker
        return bool(m and m.strict)

    def stock_severity(self) -> str:
        return "error" if self.strict else "warning"

    def stock_missing(self) -> str | None:
        """The message when the maker's stock is downloaded on demand and is not here yet."""
        m = self.maker
        if m is None or not m.stock or not data.maker_stock_source(m.id).get("missing"):
            return None
        return (f"{m.name}: catalog not downloaded on this machine, so Gusset cannot check its stock; Refresh it "
                f"(Settings ▸ Manufacturers, or `python -m gusset.makers refresh {m.id}`)")

    def stock_action(self) -> str | None:
        """``refresh_stock:<maker>`` while the maker's stock is not downloaded."""
        return f"refresh_stock:{self.maker.id}" if self.stock_missing() else None

    def maker_label(self) -> str:
        m = self.maker
        return m.name if m else "Gusset's data"

    def _maker_findings(self) -> list[Finding]:
        """``maker.capability`` and ``maker.size``: what the maker (or a Homegrown shop) can make."""
        m = self.maker
        if m is None:
            return []
        from ..makers.base import MakerError

        try:
            if m.kind == "homegrown":
                return self._shop_checks(m)
            return self._vendor_checks(m)
        except MakerError as e:
            return [Finding("maker.capability", "error", str(e), measured=m.id, unit="")]

    def _vendor_checks(self, maker) -> list[Finding]:
        """Process-specific vendor checks (envelope, axes, technologies); default none."""
        return []

    def _shop_checks(self, maker) -> list[Finding]:
        """Process-specific Homegrown checks: the shop needs a machine for the process."""
        from ..makers.base import PROCESS_MACHINES

        if not maker.machines_for(self.process.kind):
            kinds = " or ".join(PROCESS_MACHINES.get(self.process.kind, ()))
            return [Finding("maker.capability", "error",
                            f"your Homegrown shop has no {kinds} for {self.name} parts; add one in Settings -> "
                            "Manufacturers -> Homegrown (or [[homegrown.machine]] in gusset.toml), or choose "
                            "another maker", measured="no machine", unit="")]
        return []

    def _bbox_size(self) -> list[float]:
        from .. import geometry

        shape = self.part()
        wrapped = shape.wrapped if hasattr(shape, "wrapped") else shape
        return [float(v) for v in geometry.bbox(wrapped)["size"]]

    @staticmethod
    def _fits(size: list[float], envelope: list[float]) -> bool:
        """Whether a box fits an envelope in some axis-aligned orientation (sorted sides)."""
        return all(a <= b + 1e-6 for a, b in zip(sorted(size), sorted(envelope), strict=False))

    def _envelope_findings(self, maker, size: list[float], envelope, min_size=None, what: str = "part") -> list[Finding]:
        out: list[Finding] = []
        dims = " x ".join(fmt(v) for v in size)
        if envelope and not self._fits(size, list(envelope)):
            out.append(Finding("maker.size", "error",
                               f"the {what} ({dims} mm) does not fit {maker.name}'s "
                               f"{' x '.join(fmt(float(v)) for v in envelope)} mm envelope",
                               measured=dims, limit=" x ".join(fmt(float(v)) for v in envelope)))
        if min_size and not self._fits(list(min_size), size):
            out.append(Finding("maker.size", "error",
                               f"the {what} ({dims} mm) is smaller than {maker.name}'s smallest part "
                               f"({' x '.join(fmt(float(v)) for v in min_size)} mm)",
                               measured=dims, limit=">= " + " x ".join(fmt(float(v)) for v in min_size)))
        return out

    def _dfm(self) -> list[Finding]:  # pragma: no cover - overridden
        return []

    def _maker_materials(self) -> list[str] | None:
        """The Gusset materials the maker uses for this part (None: its stock or nothing decides)."""
        m = self.maker
        return m.materials(self.process.kind) if m is not None and m.kind != "homegrown" else None

    def _material_findings(self) -> list[Finding]:
        canonical, info = data.material(self.process.material)
        allowed = self._maker_materials()
        if allowed is not None:
            names = {data.material(a)[0] or a for a in allowed}
            if (canonical or self.process.material) not in names:
                return [Finding("maker.capability", "error",
                                f"{self.maker.name} does not offer {canonical or self.process.material!r} for "
                                f"{self.name} parts; it offers {', '.join(allowed)}",
                                measured=canonical or self.process.material, unit="")]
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

    def cosmetic_threads(self) -> list[dict[str, Any]]:
        """The part's threads for the viewer to draw (``gusset/threads.py`` descriptors, own coordinates)."""
        return []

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

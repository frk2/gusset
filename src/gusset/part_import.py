"""``import_part_step``: a STEP file the user designed elsewhere becomes a made part of the project.

The service writes ``parts/<name>.step`` (the file, byte for byte) and ``parts/<name>.py``, a part file
whose provenance header names the maker and the process the user chose and whose geometry is the
file (``PART.imported("<name>.step")``, see ``gusset.processes.imported``), builds it, and drops it into
the assembly beside the others: one history step, rolled back if the part does not build. DFM, exports,
maker comparison and quotes then work as for any other part. Mixed into ``ProjectService``.
"""

from __future__ import annotations

import json
import re
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import Any

from .catalog.tools import STEP_SUFFIXES, _slug
from .kernel.client import KernelError
from .provenance import PROCESSES, tube_section_mismatch

PROCESS_ALIASES = {
    "sheet": "sheet_metal", "sheet metal": "sheet_metal",
    "3dp": "printed", "3d_printed": "printed", "3d printed": "printed", "print": "printed",
    "machining": "machined", "cnc": "machined",
    "turning": "turned", "lathe": "turned",
}
APPROACH_RE = re.compile(r"^[+-][XYZ]$")


def process_kind(process: str) -> str | None:
    """The process kind for a name the user or the agent gives ("sheet", "3dp", "machining", ...)."""
    name = (process or "").strip().lower().replace("-", "_")
    kind = PROCESS_ALIASES.get(name, name)
    return kind if kind in PROCESSES else None


def render_part(name: str, filename: str, maker: str, cls: str, args: dict[str, Any], description: str,
                options: dict[str, Any] | None = None, orient: str | None = None) -> str:
    """The part file of an imported part."""
    def lit(v: Any) -> str:
        if isinstance(v, float):
            return repr(v) if abs(v - round(v)) > 1e-9 else str(int(round(v)))
        if isinstance(v, str):
            return json.dumps(v)
        if isinstance(v, (list, tuple)):
            return "[" + ", ".join(lit(x) for x in v) + "]"
        return repr(v)

    pargs = ", ".join(f"{k}={lit(v)}" for k, v in args.items())
    opts = "".join(f", {k}={lit(v)}" for k, v in (options or {}).items())
    lines = [lit(f"{description} (imported from {filename})."), "",
             f"from gusset import {cls}, made", "",
             f"PART = made(by={lit(maker)}, process={cls}({pargs}),",
             f"            description={lit(description)})", "",
             f"# the geometry is {filename}, next to this file; DFM runs on it"]
    if options and "round_corners" in options:
        lines.append("# User-selected internal fillets so a round end mill can cut the corners.")
    lines.append(f"part = PART.imported({lit(filename)}{opts})")
    if orient:
        lines.append(f"part.orient({lit(orient)})")
    lines += ["", "result = part.part()", ""]
    return "\n".join(lines)


class PartImportMixin:
    """Needs the ``ProjectService`` state (root, kernel, results, history, lock) and ``place``."""

    def _step_path(self, path: str) -> Path:
        if not isinstance(path, str) or re.match(r"^[a-z]+://", path.strip(), re.I):
            raise self._error("use a local STEP file the user has, not a URL")
        p = Path(path).expanduser()
        if not p.is_absolute():
            p = (self.root / p).resolve()
        if not p.is_file():
            raise self._error(f"{path} does not exist")
        if p.suffix.lower() not in STEP_SUFFIXES:
            raise self._error(f"{p.name} is not a STEP file (.step or .stp)")
        return p

    def _inspect_step_parts(self, path: Path, split_dir: str | None = None) -> dict[str, Any]:
        try:
            return self.kernel.inspect_step_parts(path, split_dir)
        except Exception as exc:
            raise self._error(f"{path.name} could not be read as made parts: {exc}") from exc

    def inspect_step_parts(self, path: str) -> dict[str, Any]:
        """Identify and measure every solid of a local STEP file without staging project changes."""
        return self._inspect_step_parts(self._step_path(path))

    def import_step_parts(self, path: str, parts: list[dict[str, Any]], *,
                          _repair_prompt: Callable[[dict[str, Any]], bool] | None = None) -> dict[str, Any]:
        """Import one made part per solid and place them together as one history transaction."""
        from .assembly import source as src

        p = self._step_path(path)
        with tempfile.TemporaryDirectory(prefix="gusset-step-") as folder, self._lock:
            found = self._inspect_step_parts(p, folder)
            solids = {r["solid"]: r for r in found["parts"]}
            specs = {}
            keys = {"solid", "name", "description", "process", "maker", "material", "thickness",
                    "bar_diameter", "technology", "setups", "orient", "profile", "size", "wall"}
            for spec in parts:
                if not isinstance(spec, dict) or spec.keys() - keys:
                    raise self._error("each solid needs a part specification with name, process and material")
                index = spec.get("solid")
                if type(index) is not int or index not in solids or index in specs:
                    raise self._error(f"specify each solid once (1–{len(solids)}); invalid or repeated solid {index!r}")
                if any(not isinstance(spec.get(k), str) or not spec[k].strip()
                       for k in ("name", "process", "material")):
                    raise self._error(f"solid {index} needs a name, process and chosen or suggested material")
                specs[index] = {k: v for k, v in spec.items() if k != "solid"}
            if missing := solids.keys() - specs.keys():
                raise self._error(f"give a plan for every solid; missing {', '.join(map(str, sorted(missing)))}")

            text = self._source_text()
            has_instances = any(statement.kind == "add" for statement in src.statements(text))
            offset = (self._beside_assembly()[0] - min(r["metrics"]["bbox"]["min"][0] for r in solids.values())
                      if has_instances else 0.0)
            out = []
            names = set()
            with self.history.transaction(f"import {p.name} as made parts", kind="import") as tx:
                try:
                    for index in solids:
                        spec = specs[index]
                        spec.setdefault("description", f"{p.stem.replace('_', ' ')} · solid {index}"
                                        if len(solids) > 1 else p.stem.replace("_", " "))
                        single = p if len(solids) == 1 else Path(folder) / f"solid_{index}.step"
                        part = self.import_part_step(str(single), **spec, _tx=tx, _repair_prompt=_repair_prompt)
                        placement = part.pop("_source_placement", None)
                        part.pop("history_step")
                        out.append(dict(part, solid=index))
                        name = part["part"]
                        if name in self._names() or name in names:
                            raise self._error(f"the name {name!r} is already used in assembly.py")
                        names.add(name)
                        at = list(placement["position"]) if placement else [0.0, 0.0, 0.0]
                        at[0] += offset
                        line = src.add_code(name, name, ground=not has_instances and index == 1, at=at,
                                            rotate=placement["rotation"] if placement else None)
                        text = src.insert(text, line, "add")
                    self._write(text, tx=tx)
                except Exception:
                    tx.rollback()
                    self._rebuild_paths(list(tx.before))
                    raise
        step = tx.step
        return {"file": found["file"], "parts": out, "offset": [offset, 0, 0],
                "history_step": step and {"id": step["id"], "title": step["title"]}}

    def import_part_step(self, path: str, process: str, maker: str | None = None, material: str | None = None,
                         name: str | None = None, description: str | None = None, thickness: float | None = None,
                         bar_diameter: float | None = None, technology: str | None = None,
                         setups: list[str] | None = None, orient: str | None = None,
                         place: dict[str, Any] | None = None, *, profile: str | None = None,
                         size: float | list[float] | tuple[float, float] | None = None,
                         wall: float | None = None, _tx=None,
                         _repair_prompt: Callable[[dict[str, Any]], bool] | None = None) -> dict[str, Any]:
        """Import a STEP file (a local path) as a made part: the user's own design, made by a maker.
        ``process``: sheet_metal, tube, printed, machined or turned (the user's choice); ``maker`` defaults to the
        project's maker for it, ``material`` to the project's default; a sheet's thickness is measured from
        the file, as are the tube's profile, size and wall. Any supplied tube dimensions must match the
        measurement. A turned part's bar is the smallest stock bar
        it fits. Writes parts/<name>.step and
        parts/<name>.py, builds the part (DFM) and adds it to the assembly beside the others: one history
        step. ``place``: arguments of ``place`` (``{}`` to drop it in, None to leave the assembly alone)."""
        from .makers import registry
        from .makers.compare import default_maker
        from .processes import data
        from .project import NAME_RE, load_project

        p = self._step_path(path)
        kind = process_kind(process)
        if kind is None:
            raise self._error(f"process must be one of {', '.join(PROCESSES)} (got {process!r})")
        project = load_project(self.root)
        try:
            found = self.kernel.inspect_part_step(p, source_pose=_tx is not None and kind == "turned")
        except Exception as exc:  # noqa: BLE001 - the kernel's text goes to the user
            raise self._error(f"{p.name} could not be read as a part: {exc}") from exc

        tube_dims = {}
        declared = {"profile": profile, "size": size, "wall": wall}
        overrides = {k: v for k, v in declared.items() if v is not None}
        if overrides and kind != "tube":
            raise self._error("profile, size and wall apply to tube plans only")
        if kind == "tube":
            tube = found.get("tube")
            if not tube:
                raise self._error(f"{p.name} has {found['tube_rejection']}")
            if mismatch := tube_section_mismatch(tube, **declared):
                raise self._error(f"{p.name} {mismatch}")
            tube_dims = {k: tube[k] for k in ("profile", "size", "wall")}
            tube_dims.update(overrides)
        material = (material or project.defaults.get(kind) or data.bridge_data()["materials"][kind]).strip()
        settings = self.maker_settings()
        maker = (maker or default_maker(kind, material, settings, **tube_dims) or "homegrown").strip().lower()
        m = registry.get(maker)
        if m is None:
            raise self._error(f"no maker {maker!r}; {kind.replace('_', ' ')} makers: "
                              f"{', '.join(x.id for x in registry.for_process(kind))}")
        if not m.offers(kind):
            raise self._error(f"{m.name} does not make {kind.replace('_', ' ')} parts; makers for it: "
                              f"{', '.join(x.id for x in registry.for_process(kind))}")
        allowed = settings.get("allowed")
        if allowed is not None and m.id not in allowed:
            raise self._error(f"{m.name} is not one of this project's makers ({', '.join(allowed)})")

        args: dict[str, Any] = {"material": material}
        options: dict[str, Any] = {}
        notes: list[str] = []
        if kind == "sheet_metal":
            sheet = found.get("sheet") or {}
            if thickness is None:
                if not sheet.get("thickness"):
                    raise self._error(f"{p.name} has no flat face to measure a sheet thickness from; give thickness")
                thickness = float(sheet["thickness"])
                notes.append(f"thickness {thickness:g} mm measured from the file")
            args["thickness"] = float(thickness)
        elif kind == "tube":
            args.update(tube_dims)
            notes.append("declared tube section verified against the file" if overrides else
                         "tube profile, outside size and wall measured from the file")
        elif kind == "turned":
            turned = found.get("turned") or {}
            if bar_diameter is None:
                if not turned.get("max_diameter"):
                    raise self._error(f"{p.name} has no round faces, so no turning axis; is it really turned?")
                dmax = float(turned["max_diameter"])
                bars = [b for b in data.bar_sizes(material) if b >= dmax - 1e-6]
                if not bars:
                    raise self._error(f"{p.name} measures Ø{dmax:g} mm, larger than the known bar sizes; "
                                      "give a confirmed bar diameter")
                bar_diameter = min(bars)
                notes.append(f"Ø{bar_diameter:g} bar: the smallest stock bar the part's Ø{dmax:g} fits")
            args["bar_diameter"] = float(bar_diameter)
        elif kind == "printed":
            techs = list(m.technologies()) if m.kind != "homegrown" else []
            tech = (technology or ("FDM" if not techs or "FDM" in techs else techs[0])).upper()
            args["technology"] = tech
        elif kind == "machined":
            steps = [s.strip().upper() for s in (setups or ["+Z", "-Z"])]
            if not steps or any(not APPROACH_RE.match(s) for s in steps):
                raise self._error("setups are tool approach directions such as [\"+Z\", \"-Z\", \"+X\"]")
            if steps != ["+Z", "-Z"]:
                options["setups"] = steps
        if orient is not None and kind != "printed":
            raise self._error("orient is the build direction of a printed part")

        taken = {x.name for x in project.parts} | {c.name for c in project.components}
        if name is not None:
            if not NAME_RE.match(name):
                raise self._error(f"invalid part name {name!r}: lowercase letters, digits and underscores")
            if name in taken:
                raise self._error(f"the project already has a part or component {name!r}")
        else:
            base = _slug(p.stem)
            name, n = base, 1
            while name in taken:
                n += 1
                name = f"{base}_{n}"
        description = (description or p.stem.replace("_", " ")).strip()
        filename = f"{name}.step"
        code = render_part(name, filename, m.id, PROCESSES[kind].__name__, args, description, options, orient)
        rel_step, rel_py = f"parts/{filename}", f"parts/{name}.py"
        repair = None
        with self._lock:
            tx = _tx or self.history.transaction(f"import {p.name} as part {name}", kind="import",
                                          info={"part": name, "process": kind, "maker": m.id})
            try:
                tx.write(rel_step, p.read_bytes())
                tx.write(rel_py, code)
                self.regen([name], motion=False)
                item = self.results.get(name) or {}
                if not item.get("ok"):
                    raise self._error(f"{name} did not build: {item.get('error', 'not built')}")
                if kind == "machined" and _repair_prompt is not None and any(
                    f["rule"] == "machined.internal_radius" and f.get("measured") == 0 for f in item.get("dfm", [])
                ):
                    with tempfile.TemporaryDirectory(prefix="gusset-import-repair-") as preview_dir:
                        try:
                            candidate = self.kernel.request("preview_import_repair", project=str(self.root),
                                                            path=str(self.root / rel_step), name=name, maker=m.id,
                                                            args=args, options=options, baseline=item["dfm"],
                                                            out=preview_dir)
                        except KernelError as exc:
                            candidate = None
                            notes.append(f"Could not evaluate a corner repair for {name}: {exc}")
                        if candidate:
                            repair = {k: candidate[k] for k in ("what", "why", "added_volume", "added_percent")}
                            repair["selected"] = _repair_prompt(candidate)
                            if repair["selected"]:
                                code = render_part(name, filename, m.id, PROCESSES[kind].__name__, args,
                                                   description, candidate["options"])
                                tx.write(rel_py, code)
                                self.regen([name], motion=False)
                                item = self.results.get(name) or {}
                                errors = [f["message"] for f in item.get("dfm", []) if f["severity"] == "error"]
                                if (not item.get("ok") or item.get("dfm_error") or errors != candidate["remaining"]
                                        or item.get("metrics") != candidate["metrics"]):
                                    raise self._error(f"{name}: the selected repair did not reproduce its preview")
                placed = None
                if place is not None:
                    placed = self.place(name, _tx=tx, **place)
                step = tx.commit() if _tx is None else None
            except Exception:
                if _tx is None and not tx.done:
                    tx.rollback()
                    self._rebuild_paths([rel_py, "assembly.py"])
                raise
        from .service import compact_finding

        out = {"part": name, "files": [rel_py, rel_step], "process": kind, "maker": m.id, "provenance": item["provenance"],
               "code": code, "dfm_summary": item.get("dfm_summary"),
               "dfm": [compact_finding(f) for f in item.get("dfm", [])],
               "process_info": item.get("process_info"), "file": found.get("file"), "notes": notes,
               "history_step": step and {"id": step["id"], "title": step["title"]},
               "next": (f"dfm({name!r}) for the findings; set_maker({name!r}, ...) or edit_part to change the maker, "
                        "material or process. Do not change the STEP geometry without the user's decision.")}
        if repair is not None:
            out["repair"] = repair
        if placed is not None:
            out["placed"] = placed
        if _tx is not None and kind == "turned":
            # Turning normalizes the solid to its lathe axis. Restore the exported solid's source pose
            # on placement, using the same round-tripped file the builder used to choose the axis.
            out["_source_placement"] = (found.get("turned") or {}).get("source_placement")
        return out

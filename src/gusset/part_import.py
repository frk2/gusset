"""``import_part_step``: a STEP file the user designed elsewhere becomes a made part of the project.

The service writes ``parts/<name>.step`` (the file, byte for byte) and ``parts/<name>.py``, a part file
whose provenance header names the maker and the process the user chose and whose geometry is the
file (``PART.imported("<name>.step")``, see ``gusset.processes.imported``), builds it, and drops it into
the assembly beside the others: one history step, rolled back if the part does not build. DFM, exports,
maker comparison and quotes then work as for any other part. Mixed into ``ProjectService``.
"""

from __future__ import annotations

import json
import math
import re
from pathlib import Path
from typing import Any

from .catalog.tools import STEP_SUFFIXES, _slug
from .processes import IMPORTABLE

PROCESS_ALIASES = {
    "sheet": "sheet_metal", "sheet_metal": "sheet_metal", "sheet metal": "sheet_metal",
    "printed": "printed", "3dp": "printed", "3d_printed": "printed", "3d printed": "printed", "print": "printed",
    "machined": "machined", "machining": "machined", "cnc": "machined",
    "turned": "turned", "turning": "turned", "lathe": "turned",
}
PROCESS_CLASSES = {"sheet_metal": "SheetMetal", "printed": "Printed", "machined": "Machined", "turned": "Turned"}
APPROACH_RE = re.compile(r"^[+-][XYZ]$")


def process_kind(process: str) -> str | None:
    """The process kind for a name the user or the agent gives ("sheet", "3dp", "machining", ...)."""
    return PROCESS_ALIASES.get((process or "").strip().lower().replace("-", "_"))


def render_part(name: str, filename: str, maker: str, cls: str, args: dict[str, Any], description: str,
                options: dict[str, Any] | None = None, orient: str | None = None) -> str:
    """The part file of an imported part."""
    def lit(v: Any) -> str:
        if isinstance(v, float):
            return f"{v:g}" if abs(v - round(v)) > 1e-9 else str(int(round(v)))
        if isinstance(v, str):
            return json.dumps(v)
        if isinstance(v, (list, tuple)):
            return "[" + ", ".join(lit(x) for x in v) + "]"
        return repr(v)

    pargs = ", ".join(f"{k}={lit(v)}" for k, v in args.items())
    opts = "".join(f", {k}={lit(v)}" for k, v in (options or {}).items())
    lines = [f'"""{description} (imported from {filename})."""', "",
             f"from gusset import {cls}, made", "",
             f"PART = made(by={lit(maker)}, process={cls}({pargs}),",
             f"            description={lit(description)})", "",
             f"# the geometry is {filename}, next to this file; DFM runs on it",
             f"part = PART.imported({lit(filename)}{opts})"]
    if orient:
        lines.append(f"part.orient({lit(orient)})")
    lines += ["", "result = part.part()", ""]
    return "\n".join(lines)


class PartImportMixin:
    """Needs the ``ProjectService`` state (root, kernel, results, history, lock) and ``place``."""

    def import_part_step(self, path: str, process: str, maker: str | None = None, material: str | None = None,
                         name: str | None = None, description: str | None = None, thickness: float | None = None,
                         bar_diameter: float | None = None, technology: str | None = None,
                         setups: list[str] | None = None, orient: str | None = None,
                         place: dict[str, Any] | None = None) -> dict[str, Any]:
        """Import a STEP file (a local path) as a made part: the user's own design, made by a maker.
        ``process``: sheet_metal, printed, machined or turned (the user's choice); ``maker`` defaults to the
        project's maker for it, ``material`` to the project's default; a sheet's thickness is measured from
        the file, a turned part's bar is the smallest stock bar it fits. Writes parts/<name>.step and
        parts/<name>.py, builds the part (DFM) and adds it to the assembly beside the others: one history
        step. ``place``: arguments of ``place`` (``{}`` to drop it in, None to leave the assembly alone)."""
        from .makers import registry
        from .makers.compare import default_maker
        from .processes import data
        from .project import NAME_RE, load_project

        if not isinstance(path, str) or re.match(r"^[a-z]+://", path.strip(), re.I):
            raise self._error("import_part_step takes a local STEP file the user has, not a URL")
        p = Path(path).expanduser()
        if not p.is_absolute():
            p = (self.root / p).resolve()
        if not p.is_file():
            raise self._error(f"{path} does not exist")
        if p.suffix.lower() not in STEP_SUFFIXES:
            raise self._error(f"{p.name} is not a STEP file (.step or .stp)")
        kind = process_kind(process)
        if kind not in IMPORTABLE:
            raise self._error(f"process must be one of sheet_metal, printed, machined or turned (got {process!r}); "
                              "ask the user how the part is made")
        project = load_project(self.root)
        try:
            found = self.kernel.inspect_part_step(p)
        except Exception as exc:  # noqa: BLE001 - the kernel's text goes to the user
            raise self._error(f"{p.name} could not be read as a part: {exc}") from exc

        material = (material or project.defaults.get(kind) or data.bridge_data()["materials"][kind]).strip()
        settings = self.maker_settings()
        maker = (maker or default_maker(kind, material, settings) or "homegrown").strip().lower()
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
                thickness = round(float(sheet["thickness"]), 3)
                notes.append(f"thickness {thickness:g} mm measured from the file")
            args["thickness"] = float(thickness)
        elif kind == "turned":
            turned = found.get("turned") or {}
            if bar_diameter is None:
                if not turned.get("max_diameter"):
                    raise self._error(f"{p.name} has no round faces, so no turning axis; is it really turned?")
                dmax = float(turned["max_diameter"])
                bars = [b for b in data.bar_sizes(material) if b >= dmax - 1e-6]
                bar_diameter = min(bars) if bars else float(math.ceil(dmax))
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
        code = render_part(name, filename, m.id, PROCESS_CLASSES[kind], args, description, options, orient)
        rel_step, rel_py = f"parts/{filename}", f"parts/{name}.py"
        with self._lock:
            tx = self.history.transaction(f"import {p.name} as part {name}", kind="import",
                                          info={"part": name, "process": kind, "maker": m.id})
            try:
                tx.write(rel_step, p.read_bytes())
                tx.write(rel_py, code)
                self.regen([name], motion=False)
                item = self.results.get(name) or {}
                if not item.get("ok"):
                    raise self._error(f"{name} did not build: {item.get('error', 'not built')}")
                placed = None
                if place is not None:
                    placed = self.place(name, _tx=tx, **place)
                step = tx.commit()
            except Exception:
                if not tx.done:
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
                        "material or process; the geometry is the file's (import it again after a change)")}
        if placed is not None:
            out["placed"] = placed
        return out

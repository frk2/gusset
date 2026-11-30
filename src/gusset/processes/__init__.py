"""Process builders and their DFM rules.

Every made part is built with its declared process's builder::

    PART = made(by="oshcut", process=SheetMetal(material="5052-H32", thickness=2))
    sm = PART.builder()          # SheetMetalBuilder
    ...
    result = sm.part()

and the kernel runs that process's DFM rules on every regeneration. The builders need
build123d and run only in the kernel worker; ``rules`` and ``data`` are plain Python.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from .rules import RULES, SEVERITIES, Rule, rules_for

if TYPE_CHECKING:  # pragma: no cover
    from .base import ProcessBuilder

BUILDERS = {
    "sheet_metal": ("gusset.processes.sheet", "SheetMetalBuilder"),
    "tube": ("gusset.processes.tube", "TubeBuilder"),
    "machined": ("gusset.processes.machined", "MachinedBuilder"),
    "turned": ("gusset.processes.turned", "TurnedBuilder"),
    "printed": ("gusset.processes.printed", "PrintedBuilder"),
}
# processes a part can be imported for from a STEP file (``PART.imported``, ``gusset.processes.imported``)
IMPORTABLE = ("sheet_metal", "printed", "machined", "turned")


def builder_class(kind: str) -> type[ProcessBuilder]:
    import importlib

    module, name = BUILDERS[kind]
    return getattr(importlib.import_module(module), name)


def builder_for(part) -> ProcessBuilder:
    """A new builder for a ``made(...)`` part or a process."""
    process = getattr(part, "process", part)
    return builder_class(process.kind)(part)


__all__ = ["BUILDERS", "IMPORTABLE", "RULES", "SEVERITIES", "Rule", "builder_class", "builder_for", "rules_for"]

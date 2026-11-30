"""Gusset: agent-first CAD for functional mechanisms, built on build123d.

Part files import their provenance helpers from here and build with their process's
builder::

    from gusset import made, Machined
    PART = made(by="jlccnc", process=Machined(material="6061-T6", stock=(60, 40, 6)))
    m = PART.builder()
    ...
    result = m.part()

The builder classes (``SheetMetalBuilder``, ``TubeBuilder``, ``MachinedBuilder``,
``TurnedBuilder``, ``PrintedBuilder``) load on first use, since they need build123d.
"""

from .provenance import (
    BoughtSource,
    Machined,
    MadePart,
    Printed,
    ProvenanceError,
    SheetMetal,
    Tube,
    Turned,
    made,
)

__version__ = "0.1.0"

_LAZY = {
    "SheetMetalBuilder": "gusset.processes.sheet",
    "TubeBuilder": "gusset.processes.tube",
    "MachinedBuilder": "gusset.processes.machined",
    "TurnedBuilder": "gusset.processes.turned",
    "PrintedBuilder": "gusset.processes.printed",
    "BuilderError": "gusset.processes.base",
}


def __getattr__(name: str):
    if name in _LAZY:
        import importlib

        return getattr(importlib.import_module(_LAZY[name]), name)
    raise AttributeError(f"module 'gusset' has no attribute {name!r}")


__all__ = [
    "BoughtSource",
    "BuilderError",
    "Machined",
    "MachinedBuilder",
    "MadePart",
    "Printed",
    "PrintedBuilder",
    "ProvenanceError",
    "SheetMetal",
    "SheetMetalBuilder",
    "Tube",
    "TubeBuilder",
    "Turned",
    "TurnedBuilder",
    "made",
]

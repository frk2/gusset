"""Gusset: agent-first CAD for functional mechanisms, built on build123d.

Part files import their provenance helpers from here and build with their process's
builder::

    from gusset import made, Machined
    PART = made(by="jlccnc", process=Machined(material="6061-T6", stock=(60, 40, 6)))
    m = PART.builder()
    ...
    result = m.part()

The builder classes (``SheetMetalBuilder``, ``TubeBuilder``, ``MachinedBuilder``,
``TurnedBuilder``, ``PrintedBuilder``, ``CastBuilder``) load on first use, since they need build123d.

A part whose source is not decided yet is a mock: ``PART = mock("what it is", becomes="bought")``,
modelled in plain build123d with at least one attach point in ``FRAMES``.

A bought part a maker then machines or turns to fit is a modified bought part:
``PART = modified("rail_2020", by="homegrown", process=Machined(...), changes=[...])``, built with
``PART.builder(modify=fn)`` from the bought component's solid.
"""

from .provenance import (
    BoughtSource,
    Cast,
    Machined,
    MadePart,
    MockPart,
    ModifiedPart,
    Printed,
    ProvenanceError,
    SheetMetal,
    Tube,
    Turned,
    made,
    mock,
    modified,
)

__version__ = "0.6.0"

_LAZY = {
    "SheetMetalBuilder": "gusset.processes.sheet",
    "TubeBuilder": "gusset.processes.tube",
    "MachinedBuilder": "gusset.processes.machined",
    "TurnedBuilder": "gusset.processes.turned",
    "PrintedBuilder": "gusset.processes.printed",
    "CastBuilder": "gusset.processes.cast",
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
    "Cast",
    "CastBuilder",
    "Machined",
    "MachinedBuilder",
    "MadePart",
    "MockPart",
    "ModifiedPart",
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
    "mock",
    "modified",
]

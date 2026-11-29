"""Gusset: agent-first CAD for functional mechanisms, built on build123d.

Part files import their provenance helpers from here::

    from gusset import made, Machined
    PART = made(process=Machined(material="6061-T6"))
"""

from .provenance import (
    BoughtSource,
    Machined,
    MadePart,
    Printed,
    ProvenanceError,
    SheetMetal,
    Turned,
    made,
)

__version__ = "0.1.0"

__all__ = [
    "BoughtSource",
    "Machined",
    "MadePart",
    "Printed",
    "ProvenanceError",
    "SheetMetal",
    "Turned",
    "made",
]

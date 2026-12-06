"""Assemblies: component instances connected by joints (``assembly.py`` in a project).

An assembly file starts with ``from gusset.assembly import *`` and builds ``ASSEMBLY``::

    from gusset.assembly import *

    ASSEMBLY = Assembly()
    ASSEMBLY.add("base_plate", ground=True)
    ASSEMBLY.add("bearing", "bearing_6000")
    ASSEMBLY.rigid("bearing_seat", face("base_plate", 9, type="cylinder", radius=13), frame("bearing", "outer"),
                   join=pressed())

Joints: ``rigid``, ``revolute``, ``linear``, ``cylindrical``, ``ball`` (build123d's five) and
``fasten`` (a screw into a hole). They connect components only. A rigid joint says how it is
held: ``join=fastened(screws...)``, ``clamped(parts...)``, ``welded(edge(...))`` or ``pressed()``.
``ASSEMBLY.dimension`` and ``ASSEMBLY.constrain`` declare dimensions and constraints between the
components' datums, faces, edges, vertices and points on edges (``vertex``, ``point``); the viewport draws them and the solve checks them
(``annotations``), and to the assembly's own reference geometry: ``ASSEMBLY.point``, ``axis`` and ``plane``, each
placed from a primary plane (``reference("top")``, ``"front"``, ``"right"``; see ``references``). See ``model`` for the API, ``pose`` for the math, ``solve`` for the checks
(kernel worker), ``source`` for editing the file and ``bom`` for the bill of materials.
"""

from .model import (
    JOINT_TYPES,
    Assembly,
    AssemblyError,
    Instance,
    Ref,
    clamped,
    datum,
    edge,
    face,
    fastened,
    frame,
    origin,
    point,
    pressed,
    reference,
    vertex,
    welded,
)

ASSEMBLY_FILE = "assembly.py"

__all__ = ["Assembly", "AssemblyError", "Instance", "JOINT_TYPES", "Ref", "clamped", "datum", "edge", "face",
           "fastened", "frame", "origin", "point", "pressed", "reference", "vertex", "welded"]

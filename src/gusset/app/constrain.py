"""Two references selected: what relates them (decided with Faraz on 2026-12-07, Scratchpad mockup "Constrain two
references", all three answers A).

A click selects a reference (the assembly's point, axis, plane or line, a line's start or end, a primary plane, the
Origin) or a part's datum, and a plain click on another adds it (``ViewerCore.pairs_with``). The selection bar then
offers what a CAD sketch offers for that pair (``assembly.measure.pair_offer``): its constraints (Coincident, On
line, Midpoint, Parallel, Perpendicular, Concentric, Collinear, In plane, Equal length) and a distance or angle. One
click adds the constraint straight into assembly.py, one undoable step and no agent (as the Dimension tool's Add),
and the kernel's solver moves the reference so it holds; one that over-defines it is refused and undone.
"""

from __future__ import annotations

from typing import Any

from ..assembly.measure import pair_offer
from ..assembly.references import BUILTIN, label, primary_frame
from .dimension_tool import element, ref_of, tolerances
from .reference_tool import reference_target


def target(core, ref: dict[str, Any]) -> dict[str, Any] | None:
    """A selected reference or datum as the Dimension tool's pick (its world element), or None (gone, or not
    reference geometry)."""
    if ref.get("topology") == "datum":
        return core.snapper.datum_target(ref["component"], ref["name"])
    if ref.get("topology") != "reference":
        return None
    name = ref["name"]
    if name in BUILTIN:
        fr = primary_frame(name)
    else:
        fr = next((r for r in core.annotations.data.get("references") or [] if r.get("name") == name), None)
        if fr is None or not fr.get("origin") or not fr.get("z"):
            return None
    return reference_target(name, fr, ref.get("at"))


def words(ref: dict[str, Any]) -> str:
    """A selected reference or datum in words, as the kernel labels a constraint's sides: ``line_1 end``, ``Origin``,
    ``Top plane``, ``swingarm · pivot``."""
    if ref.get("topology") == "datum":
        return f"{ref['component']} · {ref['name']}"
    return label(ref["name"], ref.get("at"))


def movable(ref: dict[str, Any]) -> bool:
    """The assembly's own reference: the solver moves it (a primary plane, the Origin and a part's datum stay)."""
    return ref.get("topology") == "reference" and ref.get("name") not in BUILTIN


def is_pair(refs: list[dict[str, Any]]) -> bool:
    """Whether the selection is reference geometry the bar relates: one or two of the assembly's references, the
    Origin, primary planes, a line's ends and parts' datums, with a reference among them (two datums alone too)."""
    if not 1 <= len(refs) <= 2 or any(r.get("topology") not in ("reference", "datum") for r in refs):
        return False
    return any(r.get("topology") == "reference" for r in refs) or len(refs) == 2


def offer(core, refs: list[dict[str, Any]], annotations: dict[str, Any]) -> dict[str, Any] | None:
    """What the bar shows for the selection: ``names``, and for two, the ``offer`` (constraints, dimensions), the
    constraints already between them (``existing``: kind -> name), the picks (``targets``) and the refs
    ``add_constraint`` takes (``refs``). None: a pick that is gone."""
    targets = [target(core, r) for r in refs]
    if any(t is None for t in targets):
        return None
    names = [words(r) for r in refs]
    out: dict[str, Any] = {"names": names, "targets": targets, "refs": [ref_of(t) for t in targets], "offer": None,
                           "existing": {}}
    if len(refs) < 2:
        return out
    tol = tolerances()
    a, b = (element(t) for t in targets)
    out["offer"] = pair_offer(a, b, tol["parallel"], tol["constraint_distance"], tol["constraint_angle"],
                              any(movable(r) for r in refs))
    if all(r.get("topology") == "reference" and r.get("name") in BUILTIN for r in refs):
        out["offer"]["dimensions"] = []  # the Origin and the primary planes: nothing between them changes
    pair = set(names)
    for c in annotations.get("constraints") or []:
        if set(c.get("refs") or []) == pair and len(pair) == 2:
            out["existing"].setdefault(c["kind"], c["name"])
    return out

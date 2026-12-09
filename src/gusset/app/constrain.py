"""Two references selected: what relates them (decided with Faraz on 2026-12-07, Scratchpad mockup "Constrain two
references", all three answers A).

A click selects a reference (the assembly's point, axis, plane or line, a line's start or end, a primary plane, the
Origin), a part's datum, or a part's face, edge or vertex, and a plain click on another adds it
(``ViewerCore.pairs_with``, ``pairs_with_detected``). The selection bar then
offers what a CAD sketch offers for that pair (``assembly.measure.pair_offer``): its constraints (Coincident, On
line, Midpoint, Parallel, Perpendicular, Concentric, Collinear, In plane, Equal length) and a distance or angle. One
click adds the constraint straight into assembly.py, one undoable step and no agent (as the Dimension tool's Add),
and the kernel's solver moves the reference so it holds; one that over-defines it is refused and undone.

**Any two** (decided with Faraz on 2026-12-08, Scratchpad mockup "Constrain any two": Q1 A, Q2 A, Q3 A, Q4 B): a
part's faces, edges and vertices pair too (a plane face is a plane, a round face or edge its axis, a straight edge a
line with its ends, a vertex a point), and the bar shows only the pair's constraints and dimensions (no Bridge, Mate,
Mock or Ask). Between two fixed things (parts' faces, edges, vertices, datums) a constraint that does not hold now is
offered too: its click is a UI shortcut, the agent adds it and changes the model so it holds, in a task.

**Symmetric** takes three (decided with Faraz on 2026-12-08, Scratchpad mockup "Symmetric constraint", both answers
A): two of one kind (points, axes or lines, planes) and the plane, axis or line they mirror about. The pair's
**⇋ Symmetric…** waits for a click on the mirror (``ViewerCore.mirror_pick``) and adds it at once; three selected
with Ctrl offer it too (``offer`` with three, the mirror last).
"""

from __future__ import annotations

from typing import Any

from .. import topology
from ..assembly.measure import SYMBOLS, MeasureError, can_mirror, mirror_of, pair_offer, symmetric_pair, symmetry
from ..assembly.references import BUILTIN, label, primary_frame
from .dimension_tool import element, ref_of, tolerances
from .reference_tool import reference_target

PART = ("face", "edge", "vertex")  # a part's own geometry that pairs


def target(core, ref: dict[str, Any]) -> dict[str, Any] | None:
    """A selected reference, datum, or a part's face, edge or vertex as the Dimension tool's pick (its world
    element), or None (gone, not in the assembly, or nothing to measure, such as a free-form face)."""
    if ref.get("topology") in PART:
        item = core.items.get(ref.get("component") or "")
        if item is None or not item.instance or not ref.get("index"):
            return None  # a part beside the assembly: nothing in assembly.py can name it
        return core.snapper.part_target(ref["component"], ref["topology"], int(ref["index"]))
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
    if ref.get("topology") in PART:  # as the kernel labels it: ``bracket · face 4 (plane)``
        return topology.label(ref)
    return label(ref["name"], ref.get("at"))


def movable(ref: dict[str, Any], moving: dict[str, int] | None = None) -> bool:
    """Whether the solver moves it, the bar's one test of what moves: a constraint with a side that moves adds
    directly, one between things that stay goes to the agent unless it holds. The assembly's own reference moves (a
    primary plane and the Origin stay), and so does a datum, face, edge or vertex of a component that has freedom
    left (``moving``: the kernel's ``annotations["moving"]``, each such component's DOF left; decided with Faraz on
    2026-12-08, Scratchpad mockup "Constraints move components"). The grounded component, a fixed one and one its
    joints and constraints hold stay."""
    if ref.get("topology") == "reference":
        return ref.get("name") not in BUILTIN
    return bool(ref.get("component")) and bool((moving or {}).get(ref["component"]))


def moves(refs: list[dict[str, Any]], moving: dict[str, int] | None = None) -> bool:
    """Whether the solver can change what ``refs`` measure: one of them moves (``movable``) and not all are on one
    component (moving a component carries its own faces together: a diameter, or two faces of one part, stay)."""
    if not any(movable(r, moving) for r in refs):
        return False
    return any(r.get("topology") == "reference" and r.get("name") not in BUILTIN for r in refs) or len(
        {r.get("component") or "" for r in refs}) > 1


def changeable(ref: dict[str, Any]) -> bool:
    """Whether anything can change it: all but the Origin and the primary planes (a part's geometry and datums the
    agent changes, a reference the solver moves)."""
    return not (ref.get("topology") == "reference" and ref.get("name") in BUILTIN)


MIRRORS = ("plane", "axis", "line")  # what two can be symmetric about


def _kind(ref: dict[str, Any]) -> str:
    """A selected reference's or datum's kind as the math measures it: a line is an axis."""
    kind = ref.get("kind") or ""
    return "axis" if kind == "line" else kind


def is_mirror_triple(refs: list[dict[str, Any]]) -> bool:
    """Three selected: two of one kind and a plane, axis or line among them to mirror them about."""
    if len(refs) != 3:
        return False
    for i in (2, 1, 0):
        rest = [r for j, r in enumerate(refs) if j != i]
        if refs[i].get("kind") in MIRRORS and _kind(rest[0]) == _kind(rest[1]) and _kind(rest[0]):
            return True
    return False


def is_pair(refs: list[dict[str, Any]], mirror: bool = False) -> bool:
    """Whether the selection is geometry the bar relates: one or two of the assembly's references, the Origin,
    primary planes, a line's ends, parts' datums and parts' faces, edges and vertices, with a reference among them
    (any two alone too); or three that can be symmetric (two of one kind and a plane, axis or line). Three with a
    part's face, edge or vertex among them only after the pair's Symmetric… (``mirror``): three faces selected with
    Ctrl are for Bridge."""
    if not 1 <= len(refs) <= 3 or any(r.get("topology") not in ("reference", "datum", *PART) or r.get("kind") == "chain"
                                       for r in refs):
        return False  # a chain of lines is no one line: its lines' ends or the Dimension tool's picks relate
    if len(refs) == 3:
        if any(r.get("topology") in PART for r in refs):
            return mirror  # the elements decide which is the mirror (``offer``)
        return is_mirror_triple(refs)
    return any(r.get("topology") == "reference" for r in refs) or len(refs) == 2


def symmetric_offer(a, b, m, movable: bool, changeable: bool = False) -> dict[str, Any] | None:
    """Symmetric for two picks and their mirror (the math's elements): ``{"kind", "label", "symbol", "holds",
    "agent"}``, or None when they cannot be (not two of one kind, a mirror that is no plane, axis or line) or when
    nothing can change and they are not symmetric now. Nothing moves but a part or datum the agent can change:
    ``agent`` (the agent changes the model so it holds)."""
    if not (symmetric_pair(a, b) and can_mirror(m)):
        return None
    tol = tolerances()
    try:
        deg, mm, _ = symmetry(a, b, m)
    except (MeasureError, ZeroDivisionError):
        return None
    holds = (deg is None or deg <= tol["constraint_angle"] + 1e-9) and (mm is None or mm <= tol["constraint_distance"]
                                                                       + 1e-9)
    if not (movable or holds or changeable):
        return None
    return {"kind": "symmetric", "label": "Symmetric", "symbol": SYMBOLS["symmetric"], "holds": holds,
            "agent": not (movable or holds)}


def offer(core, refs: list[dict[str, Any]], annotations: dict[str, Any]) -> dict[str, Any] | None:
    """What the bar shows for the selection: ``names``, and for two, the ``offer`` (constraints, dimensions, and
    ``symmetric`` where the two can mirror about a third), the constraints already between them (``existing``: kind
    -> name), the picks (``targets``) and the refs ``add_constraint`` takes (``refs``); for three, Symmetric with the
    mirror last. None: a pick that is gone, or three that cannot be symmetric."""
    targets = [target(core, r) for r in refs]
    if any(t is None for t in targets):
        return None
    if len(refs) == 3:
        return _triple(refs, targets, annotations)
    names = [words(r) for r in refs]
    out: dict[str, Any] = {"names": names, "targets": targets, "refs": [ref_of(t) for t in targets], "offer": None,
                           "existing": {}}
    if len(refs) < 2:
        return out
    tol = tolerances()
    a, b = (element(t) for t in targets)
    out["offer"] = pair_offer(a, b, tol["parallel"], tol["constraint_distance"], tol["constraint_angle"],
                              moves(refs, annotations.get("moving")), any(changeable(r) for r in refs))
    if all(r.get("topology") == "reference" and r.get("name") in BUILTIN for r in refs):
        out["offer"]["dimensions"] = []  # the Origin and the primary planes: nothing between them changes
    pair = set(names)
    for c in annotations.get("constraints") or []:
        if set(c.get("refs") or []) == pair and len(pair) == 2:
            out["existing"].setdefault(c["kind"], c["name"])
    return out


def _triple(refs: list[dict[str, Any]], targets: list[dict[str, Any]], annotations: dict[str, Any]
            ) -> dict[str, Any] | None:
    """Three selected: Symmetric, the mirror last (``names``, ``targets`` and ``refs`` reordered so)."""
    els = [element(t) for t in targets]
    i = mirror_of(els)
    if i is None:
        return None
    order = [j for j in range(3) if j != i] + [i]
    refs, targets, els = [refs[j] for j in order], [targets[j] for j in order], [els[j] for j in order]
    names = [words(r) for r in refs]
    sym = symmetric_offer(*els, moves(refs, annotations.get("moving")),
                          any(changeable(r) for r in refs))
    out: dict[str, Any] = {"names": names, "targets": targets, "refs": [ref_of(t) for t in targets], "existing": {},
                           "offer": {"constraints": [sym] if sym else [], "dimensions": []}, "ordered": refs}
    for c in annotations.get("constraints") or []:
        if c.get("kind") == "symmetric" and set(c.get("refs") or []) == set(names[:2]) and c.get("about") == names[2]:
            out["existing"]["symmetric"] = c["name"]
    return out

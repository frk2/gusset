"""Conservative, kernel-only repair proposals for made STEP. Never write a project file here."""

from __future__ import annotations

import math
from collections import Counter
from pathlib import Path

from . import data, geom
from .base import BuilderError, as_part, fmt

CORNER_RULE = "machined.internal_radius"
REACH_RULE = "machined.reach"


def _line(edge):
    if line := geom.edge_line(edge):
        return tuple(sorted(tuple(round(v, 6) for v in p) for p in line))
    return None


def fillet_corners(shape, radius, lines):
    """Replay explicitly accepted edges by their STEP coordinates, not unstable topology indices."""
    from build123d import Shape
    from OCP.BRepFilletAPI import BRepFilletAPI_MakeFillet

    if not math.isfinite(radius) or radius <= 0 or not lines:
        raise BuilderError("invalid STEP corner repair")
    wanted = {tuple(tuple(p) for p in line) for line in lines}
    matched = {}
    edge_map = geom.edge_map(shape)
    for edge in geom.edges(shape):
        line = _line(edge)
        if line in wanted:
            if line in matched or geom.edge_concavity(shape, edge, edge_map)[0] != "concave":
                raise BuilderError("the selected STEP repair edge no longer identifies a unique inside corner")
            matched[line] = edge
    if matched.keys() != wanted:
        raise BuilderError("the STEP no longer contains the selected repair edges")
    fillet = BRepFilletAPI_MakeFillet(shape.wrapped)
    for line in sorted(matched):
        fillet.Add(radius, matched[line])
    fillet.Build()
    if not fillet.IsDone():
        raise BuilderError("the selected STEP corners cannot be rounded at that radius")
    return as_part(Shape.cast(fillet.Shape()))


def _load(findings):
    """Count affected features as well as rules (one reach finding can name several faces)."""
    counts: Counter = Counter()
    for f in findings:
        if f["severity"] != "info":
            counts[f["rule"], f["severity"]] += max(1, len(f["refs"]))
    return counts


def preview(project, path, name, maker, args, options, baseline, out):
    """Prefer the existing setups. Try one more approach if it can also clear a reach failure."""
    from ..geometry import metrics, write_brep
    from ..partdiff import diff_breps
    from ..provenance import Machined, made
    from ..topology import reference
    from .base import sort_findings
    from .imported import SETUP_NAMES, imported_builder

    if not any(f["rule"] == CORNER_RULE and f.get("measured") == 0 for f in baseline):
        return None
    data.set_project(project)
    part = made(by=maker, process=Machined(**args))
    original = imported_builder(part, path, **options)
    shape = original.part()
    before = metrics(shape.wrapped)
    if not before["valid"]:
        return None
    fraction = float(data.load("machining")["import_repair"]["max_added_volume_fraction"])
    out = Path(out)
    source_brep = str(write_brep(shape.wrapped, out / "imported.brep"))
    baseline_load = _load(baseline)
    approaches = [s.label for s in original.setups]

    def try_repair(extra=None):
        plan = options if extra is None else {**options, "setups": [*approaches, extra]}
        builder = original if extra is None else imported_builder(part, path, **plan)
        if extra and any(f.rule == REACH_RULE for f in builder._dfm()):
            return None  # not worth altering geometry for an approach that still cannot reach all faces
        edges = builder._sharp_internal_edges(builder.part())
        if not edges:
            return None
        plan = {**plan, "round_corners": [builder.tool_radius, [_line(e) for e in edges]]}
        try:
            candidate = imported_builder(part, path, **plan)
            repaired = candidate.part()
        except (BuilderError, RuntimeError, ValueError):
            return None  # the fillet does not fit this STEP
        after = metrics(repaired.wrapped)
        added_volume = after["volume"] - before["volume"]
        bounds_changed = any(abs(a - b) > 1e-5 for k in ("min", "max")
                             for a, b in zip(before["bbox"][k], after["bbox"][k], strict=True))
        if not after["valid"] or after["solids"] != 1 or not 0 < added_volume <= before["volume"] * fraction or bounds_changed:
            return None
        findings = sort_findings([f.to_dict(name, repaired.wrapped) for f in candidate.dfm()])
        if any(f["rule"] == CORNER_RULE and f.get("measured") == 0 for f in findings) or _load(findings) - baseline_load:
            return None
        if extra and any(f["rule"] == REACH_RULE for f in findings):
            return None  # the new setup must resolve reach on the actual repaired solid, too

        prefix = SETUP_NAMES[extra] if extra else "original"
        candidate_brep = str(write_brep(repaired.wrapped, out / f"suggested-{prefix}.brep"))
        delta = diff_breps(source_brep, candidate_brep, str(out), prefix=f"{prefix}-")
        if not delta["added"] or delta["removed"]:
            return None  # no inspectable local addition, or the blend did more than round the material in
        corners = "corner" if len(edges) == 1 else "corners"
        what = f"Round {len(edges)} sharp internal {corners} to R{fmt(builder.tool_radius)} mm"
        why = "A round end mill leaves at least this radius in an inside corner."
        if extra:
            what += f" and add the {extra} setup"
            why += f" The {extra} setup reaches the faces missed by the original setups and requires re-fixturing."
        return {"name": name, "what": what, "why": why, "added_volume": added_volume,
                "added_percent": 100 * added_volume / before["volume"], "options": plan, "metrics": after,
                "refs": [reference(name, "part", "edge", shape.wrapped, e)["id"] for e in edges],
                "remaining": [f["message"] for f in findings if f["severity"] == "error"],
                "render": {"name": name, "before": source_brep, "after": candidate_brep, "added": delta["added"],
                           "provenance": part.to_dict(), "view": SETUP_NAMES[extra] if extra else "iso",
                           "highlight_hidden": True}}

    result = try_repair()
    if (not result or result["remaining"]) and baseline_load[REACH_RULE, "error"]:
        for direction in SETUP_NAMES:
            if direction not in approaches and (combined := try_repair(direction)):
                return combined
    return result

"""What the window needs of the annotations without OCCT: the Reference menu's kinds and the related items' keys.

``annotations`` (the view's datums, dimensions and constraints) imports OCCT's bindings; the window imports this module
instead, so it goes on screen before they load (app/viewport.py).
"""

from __future__ import annotations

from typing import Any

from .theme import CURRENT

COLORS = CURRENT.annotation  # the annotations' colours, the theme's

# the kinds of reference geometry the view bar's Reference ▾ menu shows or hides, each with its menu item
REFERENCE_KINDS = {"primary": "Primary planes", "planes": "Planes", "axes": "Axes", "points": "Points and lines",
                   "datums": "Part datums"}
REFERENCE_KIND = {"plane": "planes", "axis": "axes", "point": "points", "line": "points"}  # a reference's kind's item


def related_keys(ann: dict[str, Any] | None, components) -> list[str]:
    """What relates to these components (instance names), as the viewport and the model tree key it: their datums, the
    references placed on them, every dimension and constraint with an end on one of them (or on a reference placed on
    one), and what those tie them to at their other end (a reference, a datum, a primary plane, the Origin). Decided
    with Faraz on 2026-12-08 (Scratchpad mockup "Related items for a clicked component", Q3 A)."""
    names = set(components)
    ann = ann or {}
    if not names or not ann:
        return []
    datums = {(d.get("instance"), d.get("name")) for d in ann.get("datums") or []}
    out = [f"datum:{i}/{n}" for i, n in sorted(datums) if i in names]
    on_them = {r["name"] for r in ann.get("references") or []
               if isinstance(r.get("on"), dict) and r["on"].get("instance") in names}
    out += [f"reference:{n}" for n in sorted(on_them)]

    def key(t: dict[str, Any]) -> str | None:  # an end as the viewport draws it (a line's end: the line)
        kind, name = t.get("kind"), t.get("name") or ""
        if kind == "reference" and name:
            return f"reference:{name}"
        if kind == "frame" and (t.get("instance"), name) in datums:
            return f"datum:{t['instance']}/{name}"
        return None

    for what in ("dimension", "constraint"):
        for x in ann.get(f"{what}s") or []:
            ends = x.get("targets") or []
            if any(t.get("instance") in names or (t.get("kind") == "reference" and t.get("name") in on_them)
                   for t in ends):
                out.append(f"{what}:{x['name']}")
                out += [k for k in map(key, ends) if k]
    return list(dict.fromkeys(out))

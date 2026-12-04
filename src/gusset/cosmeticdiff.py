"""Weld meshes kept with a comparison, independent of the live assembly's expendable cache."""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any


def capture_welds(assembly: dict | None, directory: Path, part: str | None = None, *,
                  affected: set[str] | None = None) -> list[dict[str, Any]]:
    """Keep solved welds, their placements and finishes. A part comparison uses one instance of its source."""
    if not assembly or not assembly.get("ok"):
        return []
    instances = {i["name"]: i for i in assembly.get("instances", []) if i.get("ok") and i.get("placement")}
    anchor = next((n for n, i in instances.items() if i["source"] == part), None)
    if part is not None and anchor is None:
        return []
    out = []
    for weld in assembly.get("cosmetics") or []:
        if weld.get("kind") != "weld" or weld.get("error") or not weld.get("mesh"):
            continue
        a, b = weld["instance"], weld["other"]
        if a not in instances or b not in instances or (anchor is not None and anchor not in (a, b)):
            continue
        if affected is not None and a not in affected and b not in affected:
            continue
        source = Path(weld["mesh"])
        target = directory / "welds" / source.name
        try:
            if not target.is_file():
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(source, target)
        except OSError:
            continue  # a missing cosmetic must not prevent the review or version from being saved
        out.append(dict(weld, mesh=target.relative_to(directory).as_posix(), placement=instances[a]["placement"],
                        other_placement=instances[b]["placement"], source=instances[a]["source"],
                        other_source=instances[b]["source"], provenance=instances[a].get("provenance") or {},
                        other_provenance=instances[b].get("provenance") or {}))
    return out


def weld_paths(directory: Path, sides: dict[str, list[dict]] | None, *, part: str | None = None,
               instances: dict[str, dict] | None = None) -> dict[str, list[dict]]:
    """A diff spec's per-side welds, with absolute mesh paths and (in a part diff) the part's anchor."""
    out = {}
    for side, welds in (sides or {}).items():
        anchor = next((n for n, i in ((instances or {}).get(side) or {}).items() if i["source"] == part), None)
        shown = []
        for w in welds:
            spec = dict(w, mesh=str(directory / w["mesh"]))
            if part is not None:
                if (w["source"] == part and (anchor is None or w["instance"] == anchor)):
                    spec["anchor"] = w["placement"]
                elif (w["other_source"] == part and (anchor is None or w["other"] == anchor)):
                    spec["anchor"] = w["other_placement"]
                else:
                    continue
            shown.append(spec)
        out[side] = shown
    return out

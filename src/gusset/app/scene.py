"""Scene content shared by the live viewer and offscreen renders: colours and layout."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from OCP.gp import gp_Trsf, gp_Vec
from OCP.TopoDS import TopoDS_Shape

from ..geometry import bbox

# Tag colours follow the design mockups (Scratchpad "Gusset — design & mockups").
TAG_COLORS = {
    "SHEET": "#5b6b86",
    "MACHINED": "#6c5a8a",
    "TURNED": "#3d7a6a",
    "PRINTED": "#8a6a2e",
    "BOUGHT": "#6b6860",
}
# Body colours in the viewport: lighter versions of the tag colours.
BODY_COLORS = {
    "SHEET": (0.55, 0.65, 0.82),
    "MACHINED": (0.70, 0.64, 0.84),
    "TURNED": (0.50, 0.76, 0.66),
    "PRINTED": (0.93, 0.68, 0.35),
    "BOUGHT": (0.62, 0.61, 0.58),
}
ACCENT = (0.184, 0.435, 0.871)  # #2f6fde
HOVER = (0.48, 0.66, 0.98)
LAYOUT_GAP = 15.0


def tag_group(tag: str) -> str:
    return tag if tag in ("SHEET", "MACHINED", "TURNED", "PRINTED") else "BOUGHT"


@dataclass
class SceneItem:
    name: str
    kind: str  # "part" | "component"
    tag: str
    shape: TopoDS_Shape
    provenance: dict[str, Any] = field(default_factory=dict)
    offset: tuple[float, float, float] = (0.0, 0.0, 0.0)

    def trsf(self) -> gp_Trsf:
        t = gp_Trsf()
        t.SetTranslation(gp_Vec(*self.offset))
        return t


def arrange(items: list[SceneItem]) -> None:
    """Lay items out in a row along X, sitting on Z = 0, for display only.

    M1 has no assembly placements yet (assembly.py arrives with joints in M3), so
    the viewer arranges parts side by side. Selection references stay in each
    component's own coordinates.
    """
    cursor = 0.0
    for item in items:
        b = bbox(item.shape)
        (x0, y0, z0), (x1, y1, _z1) = b["min"], b["max"]
        item.offset = (cursor - x0, -(y0 + y1) / 2, -z0)
        cursor += (x1 - x0) + LAYOUT_GAP


def items_from_results(results: list[dict[str, Any]]) -> list[SceneItem]:
    """Scene items for every successfully built part and component (reads their BREP files)."""
    from ..geometry import read_brep

    out = []
    for r in results:
        if not r.get("ok") or not r.get("brep"):
            continue
        prov = r.get("provenance") or {}
        out.append(
            SceneItem(
                name=r["name"],
                kind=r["kind"],
                tag=prov.get("tag", "BOUGHT"),
                shape=read_brep(r["brep"]),
                provenance=prov,
            )
        )
    return out

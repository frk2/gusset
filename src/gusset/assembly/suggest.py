"""Which joint two selected faces or edges suggest (the Mate action). Pure Python.

The selection references carry each face's or edge's geometry type in the component's own
coordinates (``topology.reference``).
"""

from __future__ import annotations

from typing import Any

AXIS_FACES = ("cylinder", "cone", "torus")
AXIS_EDGES = ("circle",)


def _kind(ref: dict[str, Any]) -> str:
    geo = (ref.get("geometry") or {}).get("type", "")
    topo = ref.get("topology")
    if topo == "face" and geo in AXIS_FACES or topo == "edge" and geo in AXIS_EDGES:
        return "axis"
    if topo == "face" and geo == "plane":
        return "plane"
    if topo == "face" and geo == "sphere":
        return "point"
    if topo == "edge" and geo == "line":
        return "line"
    if topo == "body":
        return "body"
    return "other"


def is_fastener(provenance: dict[str, Any] | None) -> bool:
    lib = (provenance or {}).get("library") or {}
    gen = lib.get("generator", "").lower()
    return "fastener" in gen and ("screw" in gen or "bolt" in gen)


def suggest(a: dict[str, Any], b: dict[str, Any], prov_a: dict[str, Any] | None = None,
            prov_b: dict[str, Any] | None = None) -> tuple[str, str]:
    """(joint type, why) for mating selection ``a`` with ``b``. The type is one of the five
    joints or ``fasten`` (a library screw onto a hole)."""
    ka, kb = _kind(a), _kind(b)
    if is_fastener(prov_a) != is_fastener(prov_b):
        other = kb if is_fastener(prov_a) else ka
        if other == "axis":
            return "fasten", "a screw and a hole: fasten puts the screw on the hole's axis, head on the face"
    if ka == "axis" and kb == "axis":
        return "revolute", "two round faces share an axis: b turns about it (choose cylindrical to let it slide too)"
    if ka == "point" and kb == "point":
        return "ball", "two spherical faces share a centre: b turns about it in all three axes"
    if ka == "line" and kb == "line":
        return "linear", "two straight edges: b slides along a's edge"
    if ka == "plane" and kb == "plane":
        return "rigid", "two flat faces: b sits face to face on a, fixed"
    if {ka, kb} == {"axis", "plane"}:
        return "rigid", "an axis on a face: b stands on a, fixed (choose revolute to let it turn)"
    return "rigid", "b is fixed to a at these frames"


JOINT_CHOICES = ("rigid", "revolute", "linear", "cylindrical", "ball", "fasten")

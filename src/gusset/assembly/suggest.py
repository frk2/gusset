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


# Drop in (catalog): how a dropped-in component mounts on the selected face or frame of another
# component, by its family's `mount` rule (data/catalog.toml) and what the target is.
DROP = {
    ("bore_seat", "axis"): ("rigid", "outer", "a bearing in a bore: rigid on the bore's axis, outer ring in the bore"),
    ("bore_seat", "plane"): ("rigid", "bottom", "a bearing on a flat face: its side face on it (pick the bore to "
                                                "seat it)"),
    ("fasten", "axis"): ("fasten", "head", "a screw in a hole: fasten puts the screw on the hole's axis, head on "
                                         "the face"),
    ("fasten", "plane"): ("rigid", "head", "a screw on a flat face: the underside of its head on it (pick the hole "
                                          "to fasten it)"),
    ("face_mount", "plane"): ("rigid", "face", "a motor on a flat face: its mounting face against it"),
    ("face_mount", "axis"): ("rigid", "pilot", "a motor on a round face: its pilot on that axis"),
    ("on_shaft", "axis"): ("rigid", "bore_a", "a bored part on a shaft: rigid, its bore on the shaft's axis"),
    ("on_shaft", "plane"): ("rigid", "bottom", "a bored part on a flat face: its side face on it"),
    ("end_mount", "plane"): ("rigid", "end_a", "standing on a flat face: its end against it"),
    ("end_mount", "axis"): ("rigid", "axis", "in a bore: its axis on the bore's"),
    ("axis", "axis"): ("rigid", "axis", "on the round face's axis"),
    ("axis", "plane"): ("rigid", "bottom", "flat on the face"),
}


def suggest_drop(mount: str, target: str, frames: dict[str, Any]) -> dict[str, str]:
    """The joint type, the dropped-in component's frame and why, for its ``mount`` rule and the
    kind of the target (``axis``, ``plane`` ...: ``_kind`` of a selection). Falls back on the
    Mate suggestion's logic: an axis to an axis, a face to a face."""
    jtype, frame, why = DROP.get((mount, target), (None, None, None))
    if frame is not None and frame not in frames and jtype != "fasten":
        alts = {"outer": ("bore", "axis"), "bottom": ("seat", "end_a", "face"), "bore_a": ("bore", "axis"),
                "end_a": ("bottom", "seat"), "axis": ("bore", "bore_a", "outer"), "face": ("bottom",),
                "pilot": ("shaft", "axis")}.get(frame, ())
        frame = next((f for f in alts if f in frames), None)
    if jtype is None or frame is None and jtype != "fasten":
        planes = [k for k, v in frames.items() if v.get("kind") == "plane"]
        axes = [k for k, v in frames.items() if v.get("kind") == "axis"]
        if target == "plane" and planes:
            return {"type": "rigid", "frame": "bottom" if "bottom" in planes else planes[0],
                    "why": "two flat faces: rigid, face to face"}
        if target == "axis" and axes:
            return {"type": "rigid", "frame": "axis" if "axis" in axes else axes[0],
                    "why": "two axes: rigid on the target's axis"}
        if frames:
            name = sorted(frames)[0]
            return {"type": "rigid", "frame": name, "why": f"rigid at its {name} frame"}
        return {"type": "rigid", "frame": "", "why": "no frames"}
    return {"type": jtype, "frame": frame or "head", "why": why}

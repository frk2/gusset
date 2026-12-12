"""Solve an assembly and check it. Runs in the kernel worker.

``solve(asm, sources)`` takes the recorded ``Assembly`` and each source's built shape and named
frames, resolves every joint side to a frame (re-finding faces and edges by signature),
positions the components through the joint tree from the grounded one, closes loops with a
consistency check, counts degrees of freedom, flags floating components, and checks
interference at the current pose and sampled over each joint's range of motion.

Findings use the DFM finding format (rule, severity, message, measured, limit, refs) with
``component`` = the instance name in each reference.
"""

from __future__ import annotations

import time
from collections import deque
from pathlib import Path
from typing import Any

from OCP.Bnd import Bnd_Box
from OCP.BRepAlgoAPI import BRepAlgoAPI_Common
from OCP.BRepBndLib import BRepBndLib
from OCP.BRepGProp import BRepGProp
from OCP.collections import List_TopoDS_Shape
from OCP.GProp import GProp_GProps
from OCP.TopAbs import TopAbs_FACE
from OCP.TopLoc import TopLoc_Location

from ..geometry import indexed_map
from ..topology import edge_signature, face_signature
from . import joins as joins_data
from . import layout, pose
from .frames import TOPABS, FrameError, find, make_frame, ref_frame, seat_frame, signature
from .holds import hold_text
from .interference import (
    INTERFERENCE_MIN,
    MESH_MIN_COST,
    PENDING,
    VOLUME_PRECISION,
    PairResults,
    PairStore,
    apart,
    meshes_apart,
    near,
)
from .layout import joint_name, pose_name
from .model import JOINT_TYPES, Assembly, Joint, Ref

MAX_REFS = 8

RULES = {
    "assembly.ground": ("Grounded component", "exactly one component is grounded"),
    "assembly.source": ("Component source", "each instance is a part or bought component that builds"),
    "assembly.joint_target": ("Joints connect components", "each side of a joint is a component instance, or a "
                              "named frame, face or edge of one"),
    "assembly.frame_lost": ("Joint frames found", "each joint's face or edge is still there after a rebuild"),
    "assembly.frame_moved": ("Joint frames re-found", "a joint's face or edge was found again under another "
                             "index or position"),
    "assembly.limits": ("Joint values within limits", "each joint value is inside its limits"),
    "assembly.floating": ("Connected to ground", "every component is connected to the grounded one through joints"),
    "assembly.loop": ("Loops close", "a joint that closes a loop agrees with the pose the rest of the tree gives"),
    "assembly.interference": ("No interference", "no two components overlap at the current pose"),
    "assembly.motion_interference": ("No interference over motion", "no two components overlap anywhere in "
                                     "each joint's range of motion (sampled)"),
    "assembly.dof": ("Degrees of freedom", "the mechanism's mobility, joint by joint"),
    "assembly.rigid_join": ("Rigid joints held", "each rigid joint says how it is held and that holds up: "
                            "fastened (screws into nuts or tapped threads), clamped (by a part), welded (along an "
                            "edge where the two meet) or pressed (a press-in part)"),
    "assembly.constraint": ("Dimensions and constraints hold", "each dimension with a target is within its "
                            "tolerance and each constraint (parallel, perpendicular, coaxial, coincident, midpoint, equal, symmetric) holds at the "
                            "current pose"),
    "assembly.fit": ("Press fits", "each pressed joint has a seat (coaxial cylinders, one in the other); its overlap "
                     "is a press fit, not an interference; the bought side's tolerance and the fit give the made "
                     "seat's class, held by its maker or a ream or bore after (data/fits.toml)"),
    "assembly.mock_unattached": ("Mock parts attached", "every mock part (source not decided yet) is joined to the "
                                 "assembly at one of its attach points at least"),
}


def _finding(rule: str, severity: str, message: str, **extra: Any) -> dict[str, Any]:
    title = RULES[rule][0]
    return {"rule": rule, "severity": severity, "title": title, "message": message, **extra}


def _ref_dict(instance: str, topology: str, index: int, shape) -> dict[str, Any]:
    sig = signature(shape, topology) if topology == "vertex" else (
        face_signature(shape) if topology == "face" else edge_signature(shape))
    return {"component": instance, "kind": "instance", "topology": topology, "index": int(index),
            "id": f"{instance}/{topology}/{index}", "geometry": sig}


class _Src:
    """A built source: its shape, its named frames and its build result."""

    def __init__(self, item: dict[str, Any], shape, frames: dict[str, Any]):
        self.item = item
        self.shape = shape
        self.frames = frames or {}


def _side_frame(ref: Ref, src: _Src, joint: Joint, findings: list, side: str) -> dict[str, Any] | None:
    where = f"joint {joint.name!r} side {side}"
    if ref.kind == "origin":
        return make_frame((0, 0, 0), (0, 0, 1), "frame", x=(1, 0, 0), source="component origin")
    if ref.kind == "frame":
        fr = src.frames.get(ref.name)
        if fr is None:
            names = ", ".join(sorted(src.frames)) or "none"
            findings.append(_finding("assembly.frame_lost", "error",
                                     f"{where}: {ref.instance} has no frame {ref.name!r} (its frames: {names})",
                                     joint=joint.name))
            return None
        return dict(fr)
    if src.shape is None:
        findings.append(_finding("assembly.frame_lost", "error",
                                 f"{where}: {ref.instance}'s model is not downloaded, so its {ref.kind} {ref.index} "
                                 "cannot be found; re-fetch the model (or use a named frame)", joint=joint.name))
        return None
    found = find(src.shape, ref.kind, ref.index, ref.signature)
    if found["status"] == "lost":
        cands = found.get("candidates") or []
        hint = ("; nearest: " + ", ".join(f"{ref.kind} {c['index']} ({c.get('type')} at "
                                           f"{tuple(round(v, 2) for v in c.get('center', []))})" for c in cands)
                if cands else "")
        sig = ref.signature
        what = f"{ref.kind} {ref.index}" + (f" ({sig.get('type')}" + (f" r{sig['radius']:g}" if "radius" in sig else "")
                                             + (f" at {tuple(round(v, 2) for v in sig['center'])}" if "center" in sig else "")
                                             + ")" if sig.get("type") else "")
        findings.append(_finding("assembly.frame_lost", "error",
                                 f"{where}: {ref.instance} {what} cannot be found (gone after a rebuild?){hint}. "
                                 "Select the face again and update the joint.", joint=joint.name,
                                 refs=[_ref_dict(ref.instance, ref.kind, c["index"],
                                                 indexed_map(src.shape, TOPABS[ref.kind]).FindKey(c["index"]))
                                       for c in cands]))
        return None
    if found["status"] in ("renumbered", "moved"):
        how = (f"is now {ref.kind} {found['index']}" if found["status"] == "renumbered"
               else f"was re-found as {ref.kind} {found['index']}, {found['distance']:g} mm from where it was")
        findings.append(_finding("assembly.frame_moved", "warning" if found["status"] == "moved" else "info",
                                 f"{where}: {ref.instance} {ref.kind} {ref.index} {how}", joint=joint.name,
                                 refound={"from": ref.index, "to": found["index"]},
                                 refs=[_ref_dict(ref.instance, ref.kind, found["index"], found["shape"])]))
    try:
        return ref_frame(found["shape"], ref.kind, ref.at, ref.point,
                         source=f"{ref.kind} {found['index']}") | {"index": found["index"]}
    except FrameError as exc:
        findings.append(_finding("assembly.frame_lost", "error", f"{where}: {exc}", joint=joint.name))
        return None


def _fasten_frame(joint: Joint, src: _Src, findings: list) -> dict[str, Any] | None:
    hole: Ref = joint.a
    if src.shape is None:
        findings.append(_finding("assembly.frame_lost", "error",
                                 f"fasten {joint.name!r}: {hole.instance}'s model is not downloaded; re-fetch it",
                                 joint=joint.name))
        return None
    found = find(src.shape, hole.kind, hole.index, hole.signature)
    if found["status"] == "lost":
        findings.append(_finding("assembly.frame_lost", "error",
                                 f"fasten {joint.name!r}: hole {hole.kind} {hole.index} of {hole.instance} is gone "
                                 "after the rebuild; select the hole again", joint=joint.name))
        return None
    seat_shape = None
    seat = (joint.fasten or {}).get("seat")
    if seat:
        sfound = find(src.shape, "face", seat["index"], seat.get("signature") or {})
        if sfound["status"] == "lost":
            findings.append(_finding("assembly.frame_lost", "error",
                                     f"fasten {joint.name!r}: seat face {seat['index']} of {hole.instance} is gone",
                                     joint=joint.name))
            return None
        seat_shape = sfound["shape"]
    try:
        fr, seat_index = seat_frame(src.shape, found["shape"], hole.kind, seat_shape)
    except FrameError as exc:
        findings.append(_finding("assembly.joint_target", "error", f"fasten {joint.name!r}: {exc}", joint=joint.name))
        return None
    fr["index"] = found["index"]
    if seat_index is not None:
        fr["seat_index"] = seat_index
    return fr


def _located(shape, t):
    return shape.Moved(TopLoc_Location(t))


def _bbox(shape) -> Bnd_Box:
    box = Bnd_Box()
    BRepBndLib.Add_s(shape, box, False)
    return box


def _volume(shape, *, precision: float | None = None) -> float:
    p = GProp_GProps()
    if precision is None:
        BRepGProp.VolumeProperties_s(shape, p)
    else:
        BRepGProp.VolumeProperties_s(shape, p, precision)
    return p.Mass()


def _exact_common(a, b) -> BRepAlgoAPI_Common:
    """OCCT's Common of two located shapes, built with its parallel mode: the same result in about half the time."""
    arguments, tools = List_TopoDS_Shape(), List_TopoDS_Shape()
    arguments.Append(a)
    tools.Append(b)
    op = BRepAlgoAPI_Common()
    op.SetArguments(arguments)
    op.SetTools(tools)
    op.SetRunParallel(True)
    op.Build()
    return op


def overlap(a, b, pairs: PairResults | None = None, *, known_only: bool = False) -> dict[str, Any] | None:
    """Interference of two located shapes: OCCT's exact Common, its volume and face history.

    With a solve's ``pairs``, the same two built shapes at the same relative pose reuse the earlier result: the
    check is made in the first shape's coordinates, so its inputs are identical and it would give the same answer
    again. With ``known_only`` a pair not known yet is not checked: ``interference.PENDING``."""
    if pairs is None:
        return _overlap(a, b)
    return pairs.reuse(a, b, _overlap, known_only=known_only)


def _overlap(a, b) -> dict[str, Any] | None:
    if apart(a, b):
        return None  # no face of one comes near a face of the other, and neither is inside the other
    near_a, near_b = near(a, b), near(b, a)  # only the solids of each that come near the other
    cost = indexed_map(near_a, TopAbs_FACE).Extent() * indexed_map(near_b, TopAbs_FACE).Extent()
    if cost >= MESH_MIN_COST and meshes_apart(a, b):
        return None  # big, and their meshes never come near: a motor's hub in a tire's ring
    op = _exact_common(near_a, near_b)
    common = op.Shape() if op.IsDone() else None
    vol = _volume(common, precision=VOLUME_PRECISION) if common is not None and not common.IsNull() else 0.0
    if vol <= INTERFERENCE_MIN:
        return None

    def involved(shape, given) -> list[int]:
        """The faces of ``shape`` (its own numbering) that Common kept, of the ``given`` part of it."""
        m = indexed_map(shape, TopAbs_FACE)
        if given is shape:
            return [i for i in range(1, m.Extent() + 1) if not op.IsDeleted(m.FindKey(i))]
        g = indexed_map(given, TopAbs_FACE)
        return sorted(m.FindIndex(g.FindKey(i)) for i in range(1, g.Extent() + 1) if not op.IsDeleted(g.FindKey(i)))

    return {"volume": vol, "faces_a": involved(a, near_a), "faces_b": involved(b, near_b), "shape": common}


def _major_radius(provenance: dict[str, Any]) -> float | None:
    """A library screw's major radius from its size ("M4-0.7" -> 2.0)."""
    size = str(((provenance or {}).get("library") or {}).get("size") or "")
    if not size.upper().startswith("M"):
        return None
    try:
        return float(size[1:].split("-")[0].split("x")[0]) / 2
    except ValueError:
        return None


def thread_engagement(common, origin, axis, major_radius: float) -> bool:
    """Is an overlap a screw's thread in a tapped hole: a ring around the screw's axis inside its
    major diameter, no thicker than a thread (the tap drill is at least 75 % of the major
    diameter)?"""
    from OCP.BRep import BRep_Tool
    from OCP.TopAbs import TopAbs_VERTEX
    from OCP.TopoDS import TopoDS

    m = indexed_map(common, TopAbs_VERTEX)
    if not m.Extent():
        return False
    radial, along = [], []
    for i in range(1, m.Extent() + 1):
        p = BRep_Tool.Pnt_s(TopoDS.Vertex(m.FindKey(i)))
        v = [p.X() - origin[0], p.Y() - origin[1], p.Z() - origin[2]]
        s = sum(a * b for a, b in zip(v, axis, strict=True))
        along.append(s)
        radial.append(sum((v[k] - s * axis[k]) ** 2 for k in range(3)) ** 0.5)
    if max(radial) > major_radius + 0.02:
        return False
    length = max(along) - min(along)
    ring = 3.141592653589793 * (major_radius ** 2 - (0.75 * major_radius) ** 2) * max(length, 1e-6)
    return _volume(common) <= ring * 1.05


def _tapped_into(origin, z, major_radius: float, length: float, shape, placement) -> bool:
    """Does the screw (axis origin under its head, z toward the head, ``length`` to its tip) run
    along a hole of ``shape`` (placed at ``placement``) that is narrower than its thread but at
    least a tap drill: a tapped hole it threads into?"""
    from OCP.BRepAdaptor import BRepAdaptor_Surface
    from OCP.GeomAbs import GeomAbs_Cylinder
    from OCP.gp import gp_Dir, gp_Pnt
    from OCP.TopoDS import TopoDS

    to_local = pose.inv(placement)
    o = gp_Pnt(*origin).Transformed(to_local)
    d = gp_Dir(*z).Transformed(to_local)
    m = indexed_map(shape, TopAbs_FACE)
    for i in range(1, m.Extent() + 1):
        face = TopoDS.Face(m.FindKey(i))
        surf = BRepAdaptor_Surface(face)
        if surf.GetType() != GeomAbs_Cylinder:
            continue
        cyl = surf.Cylinder()
        r = cyl.Radius()
        if not (0.7 * major_radius <= r < major_radius - 0.02):
            continue
        ax = cyl.Axis()
        if abs(ax.Direction().Dot(d)) < 0.999:
            continue
        loc = ax.Location()
        v = (o.X() - loc.X(), o.Y() - loc.Y(), o.Z() - loc.Z())
        dd = (d.X(), d.Y(), d.Z())
        along = sum(a * b for a, b in zip(v, dd, strict=True))
        off = sum((v[k] - along * dd[k]) ** 2 for k in range(3)) ** 0.5
        if off > 0.05:
            continue
        # the hole's extent along the screw's axis, from its bounding box, against the shank (tip .. head)
        box = _bbox(face)
        lo, hi = box.CornerMin(), box.CornerMax()
        x0, y0, z0, x1, y1, z1 = lo.X(), lo.Y(), lo.Z(), hi.X(), hi.Y(), hi.Z()
        ts = [sum((c[k] - p) * dd[k] for k, p in enumerate((o.X(), o.Y(), o.Z())))
              for c in ((x, y, zz) for x in (x0, x1) for y in (y0, y1) for zz in (z0, z1))]
        if min(ts) < -0.5 and max(ts) > -length + 0.5:  # at least half a millimetre of thread in it
            return True
    return False


def _through_pem(origin, z, length: float, hardware: list[dict[str, Any]], placement) -> bool:
    """Does the screw's shank pass through a threaded PEM (nut or standoff) of a part placed at
    ``placement``?"""
    from OCP.gp import gp_Pnt

    for hw in hardware:
        if hw.get("kind") not in ("nut", "standoff"):
            continue
        for at in hw.get("at") or []:
            p = gp_Pnt(*at["point"]).Transformed(placement)
            v = (p.X() - origin[0], p.Y() - origin[1], p.Z() - origin[2])
            along = sum(a * b for a, b in zip(v, z, strict=True))
            off = sum((v[k] - along * z[k]) ** 2 for k in range(3)) ** 0.5
            if off < 0.3 and -length - 1.0 <= along <= 1.0:
                return True
    return False


def _face_refs(instance: str, shape, indices: list[int]) -> list[dict[str, Any]]:
    if not indices:
        return []
    m = indexed_map(shape, TopAbs_FACE)
    return [_ref_dict(instance, "face", i, m.FindKey(i)) for i in indices[:MAX_REFS]]


def samples(joint: dict[str, Any]) -> list[dict[str, float]]:
    """Joint values to try over its range of motion."""
    lim = joint["limits"]

    def even(lo: float, hi: float, n: int, periodic: bool = False) -> list[float]:
        if hi - lo <= 1e-9:
            return [lo]
        if periodic and hi - lo >= 360 - 1e-9:
            return [lo + (hi - lo) * k / n for k in range(n)]
        return [lo + (hi - lo) * k / (n - 1) for k in range(n)]

    t = joint["type"]
    if t == "revolute":
        return [{"angle": round(a, 4)} for a in even(*lim["angle"], 12 if lim["angle"][1] - lim["angle"][0] >= 360 - 1e-9
                                                      else 13, True)]
    if t == "linear":
        return [{"position": p} for p in even(*lim["position"], 9)]
    if t == "cylindrical":
        return [{"angle": a, "position": p} for p in even(*lim["position"], 5) for a in even(*lim["angle"], 8, True)]
    if t == "ball":
        cur = joint["values"]
        out = []
        for key in ("rx", "ry", "rz"):
            for v in even(*lim[key], 5):
                out.append({**cur, key: v})
        return out
    return []


def fmt_value(joint_type: str, values: dict[str, float]) -> str:
    if joint_type == "revolute":
        return f"{values['angle']:g}°"
    if joint_type == "linear":
        return f"{values['position']:g} mm"
    if joint_type == "cylindrical":
        return f"{values['angle']:g}°, {values['position']:g} mm"
    if joint_type == "ball":
        return f"({values['rx']:g}°, {values['ry']:g}°, {values['rz']:g}°)"
    return "fixed"


# what a pair not checked yet can change: its interference now and over motion, and whether a screw engages a part
PENDING_RULES = ("assembly.interference", "assembly.motion_interference", "assembly.rigid_join")


def _in_range(v: float, limits: list[float] | tuple[float, float] | None) -> float:
    """A solved angle turned by whole turns into its limits when that brings it in (a revolute's 0..360)."""
    if not limits:
        return v
    lo, hi = limits
    if lo - 1e-6 <= v <= hi + 1e-6 or hi - lo < 360 - 1e-9:
        return v
    return round(lo + (v - lo) % 360.0, 9) + 0.0


def _solve_layout(asm: Assembly, sources: dict[str, _Src], joints: dict[str, dict[str, Any]],
                  tree: list[dict[str, Any]], placements: dict[str, Any], floating: list[str]) -> dict[str, Any]:
    """Solve the references and move the components within their freedom (``layout.py``): the result of
    ``annotations.solve_references``, with each floating root's ``centres`` (what it turns about). ``floating``: the
    floating components whose own pose moves (a lone one, or the root of a group joined to each other)."""
    from .annotations import solve_references, tolerances
    from .drag import centres as centres_of

    centres = centres_of(asm, sources, placements, floating)
    lay = layout.Layout(joints, tree, placements, floating, centres)
    out = solve_references(asm, sources, placements, tolerances(), lay)
    out["centres"] = centres
    out["layout"] = lay
    return out


def solve(asm: Assembly, sources: dict[str, _Src], *, motion: bool = True,
          overrides: dict[str, dict[str, float]] | None = None, cache_dir: Path | None = None,
          known_only: bool = False) -> dict[str, Any]:
    """Place, check and sweep the assembly. With ``cache_dir`` (the project's cache folder), the interference
    checks also keep their results on disk for sources whose build records a BREP content hash.

    With ``known_only`` (the app's first look at a build), a pair whose result is not known in memory or on disk
    is not checked: the result's ``pending`` counts those pairs, and the findings they could change (an overlap, a
    screw's engagement for ``assembly.rigid_join``) are left out until a full solve. No pending pairs: the same
    result as a full solve."""
    t0 = time.perf_counter()
    findings: list[dict[str, Any]] = []
    overrides = overrides or {}

    # ---------------------------------------------------------------- instances
    instances: dict[str, dict[str, Any]] = {}
    for inst in asm.instances.values():
        src = sources.get(inst.source)
        entry: dict[str, Any] = {"name": inst.name, "source": inst.source, "ground": inst.ground,
                                 "fixed": bool(getattr(inst, "fixed", False)), "line": inst.line, "ok": False}
        if src is None:
            findings.append(_finding("assembly.source", "error",
                                     f"{inst.name}: there is no part or component named {inst.source!r}"))
        else:
            item = src.item
            entry.update(kind=item.get("kind"), provenance=item.get("provenance") or {})
            if item.get("missing_model"):
                # git-ignored vendor CAD not downloaded on this machine: placed from its [frames]
                # (joints and DOF count), left out of the interference checks until it is back
                entry.update(ok=True, missing_model=True, frames=sorted(src.frames))
                findings.append(_finding("assembly.source", "info",
                                         f"{inst.name}: {inst.source}'s model is not downloaded (git-ignored vendor "
                                         "CAD); it is placed from its frames and left out of the interference checks "
                                         "until it is re-fetched", components=[inst.name]))
            elif not item.get("ok") or src.shape is None:
                findings.append(_finding("assembly.source", "error",
                                         f"{inst.name}: {inst.source} does not build: "
                                         f"{(item.get('error') or 'error').splitlines()[0]}"))
            else:
                entry.update(ok=True, brep=item.get("brep"), frames=sorted(src.frames))
        entry["tag"] = (entry.get("provenance") or {}).get("tag", "BOUGHT")
        instances[inst.name] = entry

    ok_names = [n for n, e in instances.items() if e["ok"]]
    grounds = [n for n, e in instances.items() if e["ground"]]
    if not grounds and ok_names:
        grounds = [ok_names[0]]
        instances[ok_names[0]]["ground"] = True
        findings.append(_finding("assembly.ground", "warning",
                                 f"no component is grounded; {ok_names[0]} is held fixed. Add ground=True to the one "
                                 "that stays put."))
    elif len(grounds) > 1:
        findings.append(_finding("assembly.ground", "error",
                                 f"{len(grounds)} components are grounded ({', '.join(grounds)}); ground one and "
                                 "connect the others with joints"))

    # ------------------------------------------------------------------- joints
    joints: dict[str, dict[str, Any]] = {}
    for j in asm.joints.values():
        jd: dict[str, Any] = {"name": j.name, "type": j.type, "dof": JOINT_TYPES[j.type], "line": j.line,
                              "values": dict(j.values), "limits": {k: list(v) for k, v in j.limits.items()},
                              "offset": list(j.offset), "offset_rotate": list(j.offset_rotate), "status": "error"}
        if j.fasten is not None:
            jd["fasten"] = j.fasten
        if j.join is not None:
            jd["join"] = j.join.to_dict()
            jd["join_label"] = j.join.label()
        joints[j.name] = jd
        for key in ("a", "b"):
            r = getattr(j, key)
            jd[key] = ({"instance": r.instance, "kind": r.kind, "id": r.id, "label": r.label()}
                       if isinstance(r, Ref) else {"invalid": True, "label": str(r)[:80]})
        if j.error:
            findings.append(_finding("assembly.joint_target", "error", j.error, joint=j.name))
            jd["error"] = j.error
            continue
        bad = False
        for side, r in (("a", j.a), ("b", j.b)):
            if r.instance not in instances:
                hint = (f"; {r.instance} is a part or component but not an instance - add it with "
                        f"ASSEMBLY.add({r.instance!r}) first" if r.instance in sources else "")
                msg = (f"joint {j.name!r} side {side}: {r.instance!r} is not a component of the assembly{hint}. "
                       "Joints connect components only.")
                findings.append(_finding("assembly.joint_target", "error", msg, joint=j.name))
                jd["error"] = msg
                bad = True
            elif not instances[r.instance]["ok"]:
                jd["error"] = f"{r.instance} does not build"
                bad = True
        if bad:
            continue
        src_a = sources[asm.instances[j.a.instance].source]
        src_b = sources[asm.instances[j.b.instance].source]
        if j.fasten is not None:
            fa = _fasten_frame(j, src_a, findings)
            fb = _side_frame(j.b, src_b, j, findings, "b")
            if fb is None and j.b.kind == "frame":
                findings[-1]["message"] += ("; fasten needs a screw with a 'head' frame (library screws and bolts "
                                            "have one)")
        else:
            fa = _side_frame(j.a, src_a, j, findings, "a")
            fb = _side_frame(j.b, src_b, j, findings, "b")
        if fa is None or fb is None:
            jd["error"] = "frame not found"
            continue
        jd["frame_a"], jd["frame_b"] = fa, fb
        flip = j.flip if j.flip is not None else (fa["kind"] == "plane" and fb["kind"] == "plane")
        jd["flipped"] = bool(flip)
        # values: overrides, then limits
        vals = dict(j.values)
        vals.update({k: float(v) for k, v in (overrides.get(j.name) or {}).items() if k in vals})
        for key, (lo, hi) in j.limits.items():
            v = vals.get(key, 0.0)
            if v < lo - 1e-9 or v > hi + 1e-9:
                unit = "mm" if key == "position" else "°"
                findings.append(_finding("assembly.limits", "error",
                                         f"joint {j.name!r}: {key} {v:g}{unit} is outside its limits "
                                         f"({lo:g}..{hi:g}{unit}); using {min(max(v, lo), hi):g}",
                                         joint=j.name, measured=v, limit=[lo, hi], unit=unit))
                vals[key] = min(max(v, lo), hi)
        jd["values"] = vals
        jd["status"] = "ok"

    # --------------------------------------------------------------- the tree
    placements: dict[str, Any] = {}
    placed_by: dict[str, str] = {}
    for g in grounds:
        if instances[g]["ok"]:
            inst = asm.instances[g]
            placements[g] = pose.placement(inst.at, inst.rotate)
            placed_by[g] = "ground"
    # a component the user allowed to be held at a position (fixed=True): placed there like the grounded one, and
    # its joints, if any, are loops the tree must close
    fixed = [n for n, e in instances.items() if e["fixed"] and not e["ground"] and e["ok"]]
    for n in fixed:
        inst = asm.instances[n]
        placements[n] = pose.placement(inst.at, inst.rotate)
        placed_by[n] = "fixed"
        findings.append(_finding("assembly.floating", "info",
                                 f"{n} is fixed at ({', '.join(f'{v:g}' for v in inst.at)}) by its position, not by a "
                                 "joint (allowed by the user)",
                                 refs=[{"component": n, "kind": "instance", "topology": "body", "id": f"{n}/body"}]))
    adjacency: dict[str, list[tuple[str, str, bool]]] = {n: [] for n in instances}
    for name, jd in joints.items():
        if jd["status"] != "ok":
            continue
        a, b = jd["a"]["instance"], jd["b"]["instance"]
        adjacency[a].append((name, b, False))
        adjacency[b].append((name, a, True))
    tree: list[dict[str, Any]] = []
    used: set[str] = set()
    loops: list[str] = []

    def walk(start: str) -> list[str]:
        """Place what the joints hang on ``start`` (placed), breadth first: the components it reaches."""
        queue, reached = deque([start]), []
        while queue:
            cur = queue.popleft()
            for name, other, inverse in sorted(adjacency[cur]):
                if name in used:
                    continue
                used.add(name)
                jd = joints[name]
                if other in placements:
                    loops.append(name)
                    continue
                placements[other] = pose.child_placement(placements[cur], jd, jd["values"], inverse=inverse)
                placed_by[other] = name
                jd["parent"], jd["child"] = cur, other
                tree.append({"joint": name, "parent": cur, "child": other, "inverse": inverse})
                reached.append(other)
                queue.append(other)
        return reached

    for n in [*grounds, *fixed]:
        if n in placements:
            walk(n)
    grounded_steps = len(tree)  # the tree from the grounded component; the floating groups' steps follow

    # floating: what no joint connects to the grounded component. A group of them joined to each other is posed from
    # its root (the first of them in assembly.py) through their joints, so it moves as one; the root stays where
    # assembly.py puts it, unless a constraint moves it (below), and the rest hang on it
    floating: list[str] = []
    roots: dict[str, str] = {}  # each floating component's group root
    for n, e in instances.items():
        if not e["ok"] or n in placements:
            continue
        inst = asm.instances[n]
        placements[n] = pose.placement(inst.at, inst.rotate)
        placed_by[n] = "floating"
        group = [n, *walk(n)]
        floating += group
        roots.update(dict.fromkeys(group, n))
    group_roots = [n for n in floating if roots[n] == n]
    grounded_tree = tree[:grounded_steps]

    # the layout: the references, and the components within their freedom, moved so the driving dimensions and
    # constraints hold (layout.py)
    start_placements = dict(placements)
    layout_solved = _solve_layout(asm, sources, joints, tree, placements, group_roots)
    placements.update(layout_solved["placements"])
    for jname, vals in layout_solved["joint_values"].items():
        jd = joints[jname]
        jd["values"].update({k: _in_range(v, jd["limits"].get(k)) for k, v in vals.items()})
        free = layout_solved["component_free"].get(joint_name(jname), jd["dof"])
        jd["held"] = jd["dof"] - free
        jd["held_by"] = sorted({d for d in layout_solved["drives"].get(joint_name(jname), [])})
        for key, (lo, hi) in jd["limits"].items():
            v = jd["values"].get(key, 0.0)
            if v < lo - 1e-6 or v > hi + 1e-6:
                unit = "mm" if key == "position" else "°"
                findings.append(_finding("assembly.limits", "error",
                                         f"joint {jname!r}: its dimensions and constraints "
                                         f"({', '.join(jd['held_by'])}) put {key} at {v:g}{unit}, outside its limits "
                                         f"({lo:g}..{hi:g}{unit})", joint=jname, measured=v, limit=[lo, hi],
                                         unit=unit))

    # what a Ctrl-drag starts from (drag.py): the components where the layout put them, and how each can move
    # and where it put the references (a drag starts them there, so what held holds: not at their ``near``)
    asm.drag_state = {"sources": sources, "tree": tree, "placements": dict(placements), "floating": group_roots,
                      "joints": {n: {**jd, "values": dict(jd["values"])} for n, jd in joints.items()},
                      "references": {n: list(v) for n, v in layout_solved["values"].items() if n in asm.references}}

    # loop-closing joints: is the pose the tree gives consistent with them?
    for name in loops:
        jd = joints[name]
        a, b = jd["a"]["instance"], jd["b"]["instance"]
        la, lb = pose.joint_parts(jd)
        rel = pose.mul(pose.inv(pose.mul(placements[a], la)), placements[b], lb)
        c = pose.closure(jd["type"], rel)
        jd["status"] = "loop"
        jd["loop"] = c
        if c["closes"]:
            jd["values"].update(c["values"])
            jd["status"] = "loop_ok"
            inside = all(jd["limits"][k][0] - 1e-6 <= v <= jd["limits"][k][1] + 1e-6
                         for k, v in c["values"].items() if k in jd["limits"])
            msg = f"joint {name!r} closes a loop ({a} ↔ {b}) consistently"
            if c["values"]:
                msg += f" at {fmt_value(jd['type'], {**jd['values']})}"
            if not inside:
                findings.append(_finding("assembly.loop", "error", msg + ", but that value is outside its limits",
                                         joint=name, measured=0.0, unit="mm"))
            else:
                findings.append(_finding("assembly.loop", "info", msg, joint=name, measured=0.0, unit="mm"))
        else:
            findings.append(_finding(
                "assembly.loop", "error",
                f"joint {name!r} closes a loop ({a} ↔ {b}) but does not fit: {c['distance']:.3f} mm and "
                f"{c['angle']:.2f}° off. There is no loop solver yet; fix the frames, offsets or values so the "
                "loop closes.", joint=name, measured=c["distance"], limit=pose.TOL_LENGTH, unit="mm",
                angle=c["angle"]))

    # a mock stands in for a part not chosen yet: it means something only where it attaches
    joined = {getattr(r, "instance", None) for j in asm.joints.values() for r in (j.a, j.b)}
    for n, e in instances.items():
        if e["ok"] and (e.get("provenance") or {}).get("kind") == "mock" and n not in joined:
            attach = ", ".join(e.get("frames") or []) or "none"
            findings.append(_finding(
                "assembly.mock_unattached", "error",
                f"{n} is a mock part with no joint: join it to the assembly at one of its attach points ({attach}), "
                "the places where the part it stands in for meets the rest",
                refs=[{"component": n, "kind": "instance", "topology": "body", "id": f"{n}/body"}]))

    lay, component_free = layout_solved["layout"], layout_solved["component_free"]

    def free_of(n: str) -> int:
        """What a placed component has left to move by: its own pose's free values when it floats, else the free
        values of the joints above it, and its floating root's pose's."""
        out = 0
        for w in lay.movers(n):
            if w.startswith("@"):
                out += component_free.get(w, 6)
            else:
                jd = joints[w[1:]]
                out += jd["dof"] - jd.get("held", 0)
        return out

    def held_any(n: str) -> bool:
        """Do dimensions or constraints hold any of what would move ``n`` (a joint above it, its root's pose)?"""
        return any(component_free.get(w, 6) < 6 if w.startswith("@") else joints[w[1:]].get("held", 0) > 0
                   for w in lay.movers(n))

    def hold_of(n: str, free: int) -> dict[str, Any] | None:
        """What holds a placed component, for its row in the model tree (decided with Faraz on 2026-12-09, Scratchpad
        mockup "DOF on every held component's row"): ``floating`` (nothing), ``on_floating`` (joined to a floating
        root), ``constrained`` (dimensions or constraints hold some of its freedom), ``joint`` (a joint with freedom
        places it), ``on`` (rigid on a component that moves), ``full`` (constraints hold the last of its freedom);
        None for the grounded and fixed ones and what rigid joints alone hold."""
        if placed_by.get(n) in ("ground", "fixed"):
            return None
        if n in settled:
            return {"kind": "full", "free": 0}
        held = held_any(n)
        if n in floating:
            root = roots[n]
            if n == root:
                return {"kind": "constrained" if held else "floating", "free": free}
            if not held_any(root):
                return {"kind": "on_floating", "free": free, "on": root}
        jd = joints.get(placed_by.get(n, ""))
        if free == 0:
            return {"kind": "full", "free": 0} if held else None
        if held:
            return {"kind": "constrained", "free": free}
        if jd and jd["dof"]:
            return {"kind": "joint", "free": free, "joint": jd["type"]}
        return {"kind": "on", "free": free, "on": jd["parent"]} if jd else None

    settled: set[str] = set()  # floating, but its dimensions and constraints hold it (and its group) fully
    for n in floating:
        root = roots[n]
        free = free_of(n)
        body = [{"component": n, "kind": "instance", "topology": "body", "id": f"{n}/body"}]
        if pose_name(root) in component_free and free == 0:
            settled.add(n)
            if n == root:
                placed_by[n] = "constraints"
                msg = f"{n} is fully constrained: its dimensions and constraints place it, not a joint"
            else:
                msg = f"{n} is fully constrained: it hangs on {root}, which its dimensions and constraints place"
            findings.append(_finding("assembly.floating", "info", msg, refs=body))
            continue
        # in the model tree's words (holds.py): "floating" only for what nothing holds
        mark = hold_of(n, free) or {"kind": "floating", "free": free}
        ground = f" to the grounded component {grounds[0]}" if grounds else ""
        if mark["kind"] == "floating":
            why = f"nothing holds it: no joint{ground}, dimension or constraint"
        elif mark["kind"] == "on_floating":
            why = f"joined to {root}, which nothing holds"
        elif n == root:
            why = f"its dimensions and constraints hold {6 - free} of its 6 DOF; no joint{ground}"
        else:
            why = f"joined to {root}, which no joint connects{ground}"
        findings.append(_finding("assembly.floating", "warning", f"{n} is {hold_text(mark)}: {why}", refs=body))

    # ---------------------------------------------------------------- DOF
    # the grounded tree's; a floating group adds its root's pose and its own joints, reported apart
    tree_dof = sum(joints[s["joint"]]["dof"] for s in grounded_tree)
    loop_ok = [n for n in loops if joints[n]["status"] == "loop_ok"]
    loop_constraints = sum(6 - joints[n]["dof"] for n in loop_ok if joints[n]["a"]["instance"] not in roots)
    held = sum(joints[s["joint"]].get("held", 0) for s in grounded_tree)
    total = max(0, tree_dof - loop_constraints - held)
    floating_free = {n: (component_free.get(pose_name(n), 6) if roots[n] == n else
                         joints[placed_by[n]]["dof"] - joints[placed_by[n]].get("held", 0)) for n in floating}
    floating_loops = sum(6 - joints[n]["dof"] for n in loop_ok if joints[n]["a"]["instance"] in roots)
    dof = {"total": total, "tree": tree_dof, "loop_constraints": loop_constraints, "held": held,
           "joints": {s["joint"]: joints[s["joint"]]["dof"] - joints[s["joint"]].get("held", 0)
                      for s in grounded_tree},
           "floating": floating_free}
    moving = [s["joint"] for s in grounded_tree if joints[s["joint"]]["dof"] - joints[s["joint"]].get("held", 0)]
    msg = f"{total} DOF" + (f" ({', '.join(f'{n} {joints[n]['type']} {dof['joints'][n]}' for n in moving)})"
                             if moving else " (fully constrained)")
    if loop_constraints:
        msg += f"; loops remove {loop_constraints}"
    if held:
        msg += f"; dimensions and constraints hold {held}"
    if floating:
        extra = max(0, sum(floating_free.values()) - floating_loops)
        msg += f"; {len(floating)} component(s) with no joint to the grounded one add {extra} more"
    findings.append(_finding("assembly.dof", "info", msg, measured=total, unit="DOF",
                             refs=[]))

    # ------------------------------------------------------------- results
    for n, e in instances.items():
        if n in placements:
            e["placement"] = pose.to_list(placements[n])
            e["pose"] = pose.describe(placements[n])
            e["placed_by"] = placed_by[n]
            if n in start_placements:
                way = layout.moved(start_placements[n], placements[n], layout_solved["centres"].get(n)
                                   or pose.trsf_frame(start_placements[n])["origin"])
                if way["mm"] > 1e-6 or way["deg"] > 1e-6:
                    e["moved"] = way  # from where assembly.py starts it: its dimensions and constraints moved it
        e["floating"] = n in floating and n not in settled
        if n in placements:
            e["free"] = free_of(n)
            mark = hold_of(n, e["free"])
            if mark:
                e["hold"] = mark
    for jd in joints.values():
        if jd.get("frame_a") and jd["a"]["instance"] in placements:
            la, _lb = pose.joint_parts(jd)
            jd["world"] = pose.trsf_frame(pose.mul(placements[jd["a"]["instance"]], la), jd["frame_a"]["kind"])

    shapes = {n: sources[asm.instances[n].source].shape for n in placements
              if sources[asm.instances[n].source].shape is not None}  # not a model that is not downloaded
    interfering: set[tuple[str, str]] = set()
    pending: set[tuple[str, str]] = set()  # pairs not checked yet (known_only)
    engaged: dict[str, set[str]] = {}  # screw -> the components its thread engages
    t1 = time.perf_counter()
    contents = {n: (sources[asm.instances[n].source].item or {}).get("brep_hash") for n in shapes}
    pairs = PairResults([(shapes[n], contents[n]) for n in shapes],
                        store=PairStore(cache_dir) if cache_dir is not None else None)
    located = {n: _located(shapes[n], placements[n]) for n in placements if n in shapes}
    boxes = {n: _bbox(s) for n, s in located.items()}
    names = sorted(located)
    # fastened library screws: their axis in world coordinates and their major radius
    screws: dict[str, tuple[list[float], list[float], float]] = {}
    screw_length: dict[str, float] = {}
    for jd in joints.values():
        if jd.get("fasten") and jd["status"] == "ok":
            sname = jd["b"]["instance"]
            src_s = sources.get(asm.instances[sname].source) if sname in asm.instances else None
            radius = _major_radius((src_s.item.get("provenance") if src_s else None) or {})
            ax = (src_s.frames.get("axis") if src_s else None)
            if radius and ax and sname in placements:
                w = pose.trsf_frame(pose.mul(placements[sname], pose.frame_trsf(ax)))
                screws[sname] = (w["origin"], w["z"], radius)
                tip = src_s.frames.get("tip")
                if tip:
                    screw_length[sname] = abs(sum((t - o) * z for t, o, z in zip(tip["origin"], ax["origin"], ax["z"],
                                                                                 strict=True)))
    # pressed joints: their seats, so a press fit's overlap is not an interference
    from . import fitcheck

    presses: dict[tuple[str, str], tuple[Any, dict[str, Any] | None]] = {}
    for j in asm.joints.values():
        if not fitcheck.is_pressed(j) or joints[j.name]["status"] not in ("ok", "loop_ok"):
            continue
        a, b = j.a.instance, j.b.instance
        if a in located and b in located:
            presses[tuple(sorted((a, b)))] = (j, fitcheck.find_seat(located[a], located[b]))
    near_pairs = [(na, nb) for i, na in enumerate(names) for nb in names[i + 1:] if not boxes[na].IsOut(boxes[nb])]
    # many pairs not known yet (a first open): the pair workers check them at once, then each is read as before
    pairs.prefetch([(located[na], located[nb]) for na, nb in near_pairs], known_only=known_only)
    for na, nb in near_pairs:
        hit = overlap(located[na], located[nb], pairs, known_only=known_only)
        if hit is PENDING:
            pending.add((na, nb))
            continue
        screw = na if na in screws else nb if nb in screws else None
        if hit and screw and thread_engagement(hit["shape"], *screws[screw]):
            other = nb if screw == na else na
            engaged.setdefault(screw, set()).add(other)
            interfering.add((na, nb))  # not an interference, and not checked over motion either
            findings.append(_finding(
                "assembly.interference", "info",
                f"{screw} engages a tapped hole in {other} ({hit['volume']:.2f} mm³ of thread)",
                measured=round(hit["volume"], 3), unit="mm³", components=[na, nb]))
            continue
        press = presses.get((na, nb))
        if hit and press is not None and fitcheck.is_press_overlap(press[1], hit["volume"]):
            interfering.add((na, nb))  # a press fit, not an interference (and they move together)
            findings.append(_finding(
                "assembly.interference", "info",
                f"{na} and {nb} overlap by {hit['volume']:.2f} mm³: the press fit of {press[0].name!r} "
                f"(Ø{press[1]['d_shaft']:g} in Ø{press[1]['d_hole']:g} over {press[1]['length']:.1f} mm)",
                measured=round(hit["volume"], 3), unit="mm³", components=[na, nb], joint=press[0].name))
            continue
        if hit:
            interfering.add((na, nb))
            more = ""
            if press is not None:
                more = ("; more than the press fit of " + repr(press[0].name) + " makes (a ring of "
                        f"{fitcheck.ring_volume(press[1]):.2f} mm³)" if press[1] is not None else
                        f"; {press[0].name!r} is pressed, but they share no seat")
            findings.append(_finding(
                "assembly.interference", "error",
                f"{na} and {nb} overlap by {hit['volume']:.2f} mm³ at the current pose{more}",
                measured=round(hit["volume"], 3), limit=0, unit="mm³", components=[na, nb],
                refs=_face_refs(na, shapes[na], hit["faces_a"]) + _face_refs(nb, shapes[nb], hit["faces_b"])))
    interference_seconds = time.perf_counter() - t1
    fit_records = _fit_findings(asm, presses, sources, placements, shapes, findings)
    # a screw whose shank runs along a hole narrower than its thread (a tap drill) in another component
    for sname, (origin, z, radius) in screws.items():
        if sname not in screw_length:
            continue
        for other in names:
            if other != sname and other not in engaged.get(sname, ()) and _tapped_into(
                    origin, z, radius, screw_length[sname], shapes[other], placements[other]):
                engaged.setdefault(sname, set()).add(other)
    # a screw through a PEM nut or standoff pressed into a sheet metal part (its process records them)
    for sname, (origin, z, _radius) in screws.items():
        for other in placements:
            if other == sname or other not in asm.instances or other in engaged.get(sname, ()):
                continue
            hw = (sources[asm.instances[other].source].item.get("process_info") or {}).get("hardware") or []
            if _through_pem(origin, z, screw_length.get(sname, 0.0), hw, placements[other]):
                engaged.setdefault(sname, set()).add(other)
    check_joins(asm, instances, joints, sources, placements, set(floating), screws, engaged, findings)

    solved = {"instances": [dict(e) for e in instances.values()], "joints": list(joints.values()), "tree": tree}
    motion_report: list[dict[str, Any]] = []
    t2 = time.perf_counter()
    if motion:
        children: dict[str, list[str]] = {}
        for s in tree:
            children.setdefault(s["parent"], []).append(s["child"])

        def subtree(root: str) -> set[str]:
            out, stack = set(), [root]
            while stack:
                n = stack.pop()
                out.add(n)
                stack.extend(children.get(n, []))
            return out

        for s in tree:
            jd = joints[s["joint"]]
            if not jd["dof"] or jd.get("held", 0) >= jd["dof"]:
                continue  # rigid, or its dimensions and constraints hold it
            movers = subtree(s["child"])
            static = [n for n in names if n not in movers]
            tried = samples(jd)
            hits: dict[tuple[str, str], dict[str, Any]] = {}
            # (values, the moving component, its shape there, the static one, the pair)
            near_moves: list[tuple[Any, str, Any, str, tuple[str, str]]] = []
            for vals in tried:
                poses = pose.repose(solved, {jd["name"]: vals})
                moved = {m: _located(shapes[m], poses[m]) for m in movers if m in poses and m in shapes}
                mboxes = {m: _bbox(sh) for m, sh in moved.items()}
                for m, sh in moved.items():
                    for st in static:
                        pair = tuple(sorted((m, st)))
                        if st not in boxes or pair in interfering or mboxes[m].IsOut(boxes[st]):
                            continue
                        near_moves.append((vals, m, sh, st, pair))
            pairs.prefetch([(sh, located[st]) for _v, _m, sh, st, _p in near_moves], known_only=known_only)
            for vals, m, sh, st, pair in near_moves:
                hit = overlap(sh, located[st], pairs, known_only=known_only)
                if hit is PENDING:
                    pending.add(pair)
                    continue
                if hit:
                    rec = hits.setdefault(pair, {"values": [], "volume": 0.0, "moving": m, "static": st})
                    rec["values"].append(vals)
                    if hit["volume"] > rec["volume"]:
                        rec.update(volume=hit["volume"], refs=_face_refs(m, shapes[m], hit["faces_a"])
                                   + _face_refs(st, shapes[st], hit["faces_b"]), at=vals)
            motion_report.append({"joint": jd["name"], "type": jd["type"], "samples": len(tried),
                                  "moving": sorted(movers), "collisions": len(hits)})
            for rec in hits.values():
                where = ", ".join(fmt_value(jd["type"], v) for v in rec["values"][:6])
                more = f" (+{len(rec['values']) - 6} more)" if len(rec["values"]) > 6 else ""
                lim = ", ".join(f"{k} {lo:g}..{hi:g}" for k, (lo, hi) in jd["limits"].items())
                findings.append(_finding(
                    "assembly.motion_interference", "error",
                    f"moving joint {jd['name']!r} ({lim}): {rec['moving']} hits {rec['static']} at {where}{more}; "
                    f"worst {rec['volume']:.2f} mm³ at {fmt_value(jd['type'], rec['at'])}",
                    joint=jd["name"], measured=round(rec["volume"], 3), limit=0, unit="mm³",
                    components=[rec["moving"], rec["static"]], value=rec["at"],
                    values=rec["values"], refs=rec["refs"]))
    pairs.save()
    from .annotations import measure, redundant

    annotations, more = measure(asm, sources, placements, layout_solved)
    findings += more
    annotations["redundant"] = redundant(asm, sources, annotations, solved["joints"])
    # what is held at a position, drawn with an anchor: the grounded component and any fixed one
    # the components a constraint can still move (freedom left): the selection bar adds theirs directly
    annotations["moving"] = {e["name"]: e["free"] for e in solved["instances"] if e.get("free")}
    annotations["anchors"] = [{"instance": n, "how": "ground" if instances[n]["ground"] else "fixed",
                               "at": list(asm.instances[n].at), "rotate": list(asm.instances[n].rotate)}
                              for n in [*grounds, *fixed] if n in placements and n in asm.instances]
    if pending:  # what the pairs not checked yet could still change waits for the full solve
        findings = [f for f in findings if f["rule"] not in PENDING_RULES]
    severity_rank = {"error": 0, "warning": 1, "info": 2}
    findings.sort(key=lambda f: (severity_rank[f["severity"]], f["rule"]))
    summary = {s: sum(1 for f in findings if f["severity"] == s) for s in ("error", "warning", "info")}
    return {
        "ok": True,
        "name": asm.name,
        "instances": solved["instances"],
        "joints": solved["joints"],
        "tree": tree,
        "loops": loops,
        "dof": dof,
        "floating": [n for n in floating if n not in settled],
        "grounded": [g for g in grounds if g in instances],
        "fixed": fixed,
        "findings": findings,
        "annotations": annotations,
        "summary": {"errors": summary["error"], "warnings": summary["warning"], "info": summary["info"]},
        "motion": motion_report,
        "fits": fit_records,
        "seconds": {"total": round(time.perf_counter() - t0, 3), "interference": round(interference_seconds, 3),
                    "motion": round(time.perf_counter() - t2, 3)},
        **({"pending": {"pairs": len(pending), "rules": list(PENDING_RULES)}} if pending else {}),
    }


def _fit_findings(asm: Assembly, presses: dict[tuple[str, str], tuple[Any, dict[str, Any] | None]],
                  sources: dict[str, _Src], placements: dict[str, Any], shapes: dict[str, Any],
                  findings: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """``assembly.fit``: each pressed joint's seat, fit and the made side's plan (``fitcheck.analyse``)."""
    from ..fits import FitError
    from . import fitcheck

    records = []
    for (_a, _b), (j, seat) in sorted(presses.items(), key=lambda kv: kv[1][0].name):
        a, b = j.a.instance, j.b.instance
        if seat is None:
            findings.append(_finding("assembly.fit", "warning",
                                     f"pressed joint {j.name!r}: {a} and {b} share no seat (a cylinder of one in a "
                                     "hole of the other, coaxial and the same size): its fit cannot be checked",
                                     joint=j.name, components=[a, b]))
            continue
        sides = fitcheck.pressed_sides(asm, j, sources, placements)
        if sides is None:
            continue
        try:
            rec = fitcheck.analyse(j.name, seat, sides, j.join.fit)
        except FitError as e:
            findings.append(_finding("assembly.fit", "warning", f"pressed joint {j.name!r}: {e}", joint=j.name,
                                     components=[a, b]))
            continue
        refs = _face_refs(a, shapes[a], seat["faces_a"]) + _face_refs(b, shapes[b], seat["faces_b"])
        findings.append(_finding("assembly.fit", rec["severity"], rec["message"], joint=j.name, components=[a, b],
                                 refs=refs, fit={k: v for k, v in rec.items() if k not in ("severity", "message")}))
        records.append({k: v for k, v in rec.items() if k != "message"} | {"message": rec["message"]})
    return records


def _weld_gap(edge_shape, edge_at, other_shape, other_at, samples: int = 9) -> float | None:
    """How far the weld edge (on one component) strays from the other component: the largest
    distance over points along it (a point inside the other's solid is 0)."""
    from OCP.BRepAdaptor import BRepAdaptor_Curve
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeVertex
    from OCP.BRepClass3d import BRepClass3d_SolidClassifier
    from OCP.BRepExtrema import BRepExtrema_DistShapeShape
    from OCP.TopAbs import TopAbs_IN, TopAbs_ON
    from OCP.TopoDS import TopoDS

    curve = BRepAdaptor_Curve(TopoDS.Edge(edge_shape))
    other = _located(other_shape, other_at)
    classifier = BRepClass3d_SolidClassifier(other)
    worst = 0.0
    u0, u1 = curve.FirstParameter(), curve.LastParameter()
    for k in range(samples):
        p = curve.Value(u0 + (u1 - u0) * k / (samples - 1)).Transformed(edge_at)
        classifier.Perform(p, 1e-6)
        if classifier.State() in (TopAbs_IN, TopAbs_ON):
            continue
        dist = BRepExtrema_DistShapeShape(BRepBuilderAPI_MakeVertex(p).Vertex(), other)
        if not dist.IsDone() or dist.NbSolution() == 0:
            return None
        worst = max(worst, float(dist.Value()))
    return worst


def _join_text(joint: str, msg: str) -> str:
    """A rigid join finding's message without its "rigid joint '<name>'" lead, for the joint's own row."""
    prefix = f"rigid joint {joint!r}"
    return msg[len(prefix):].lstrip(": ").strip() if msg.startswith(prefix) else msg


def check_joins(asm: Assembly, instances: dict[str, dict[str, Any]], joints: dict[str, dict[str, Any]],
                sources: dict[str, _Src], placements: dict[str, Any], floating: set[str],
                screws: dict[str, tuple[list[float], list[float], float]], engaged: dict[str, set[str]],
                findings: list[dict[str, Any]]) -> None:
    """``assembly.rigid_join``: every rigid joint says how it is held, and that holds up."""
    prov = {n: e.get("provenance") or {} for n, e in instances.items()}
    for screw, into in engaged.items():
        if screw in instances:
            instances[screw]["threads_into"] = sorted(into)
    fastened_by: dict[str, dict[str, Any]] = {}  # screw instance -> its fasten joint
    joined_to: dict[str, set[str]] = {}
    for j in asm.joints.values():
        if not (isinstance(j.a, Ref) and isinstance(j.b, Ref)):
            continue
        joined_to.setdefault(j.a.instance, set()).add(j.b.instance)
        joined_to.setdefault(j.b.instance, set()).add(j.a.instance)
        if j.fasten is not None and j.b.instance in instances:
            fastened_by[j.b.instance] = joints[j.name]
    max_gap = float(joins_data.data()["welded"]["max_gap"])

    for j in asm.joints.values():
        jd = joints[j.name]
        if j.type != "rigid" or j.fasten is not None or j.error:
            continue
        a, b = j.a.instance, j.b.instance
        if a not in instances or b not in instances:
            continue  # assembly.joint_target already says so
        why = joins_data.exempt(prov[a], prov[b])
        if why:
            jd["join_exempt"] = why
            continue
        problems: list[str] = []
        warnings: list[str] = []
        refs: list[dict[str, Any]] = []
        measured: dict[str, Any] = {}
        join = j.join
        if join is None:
            problems.append(f"rigid joint {j.name!r} ({a} ↔ {b}) does not say how it is held: give it "
                            f"join={joins_data.JOIN_HINT}")
        elif join.kind == "fastened":
            if not join.screws:
                problems.append(f"rigid joint {j.name!r} is fastened but names no screws: fasten screws through "
                                f"{a} and {b} (ASSEMBLY.fasten) and list them in fastened(...)")
            for screw in join.screws:
                where = f"rigid joint {j.name!r}: screw {screw}"
                fj = fastened_by.get(screw)
                if screw not in instances:
                    problems.append(f"{where} is not a component of the assembly")
                    continue
                if fj is None:
                    problems.append(f"{where} is not fastened into a hole (ASSEMBLY.fasten({screw!r}, hole=...))")
                    continue
                hole = fj["a"].get("instance")
                if hole not in (a, b):
                    problems.append(f"{where} is fastened into {hole}, not into {a} or {b}")
                    continue
                if fj["status"] != "ok" or screw in floating:
                    continue  # its fasten joint's own finding says why
                nut = sorted(n for n in joined_to.get(screw, set()) | engaged.get(screw, set())
                             if n in instances and joins_data.is_nut(prov[n]))
                tapped = sorted(engaged.get(screw, set()) & {a, b})
                if nut or tapped:
                    continue
                if screw not in screws:
                    warnings.append(f"{where}: Gusset cannot tell where its thread ends (not a library screw with "
                                    "a metric size); add a nut on it or check the tapped hole by hand")
                    continue
                other = b if hole == a else a
                problems.append(f"{where} ends in neither a nut nor a tapped thread: tap the hole in {other} for "
                                "it, or put a nut on it")
        elif join.kind == "clamped":
            if not join.clamps:
                problems.append(f"rigid joint {j.name!r} is clamped but names no clamp: clamped(\"<the clamp "
                                "part>\", ...)")
            for clamp in join.clamps:
                where = f"rigid joint {j.name!r}: clamp {clamp}"
                if clamp not in instances:
                    problems.append(f"{where} is not a component of the assembly")
                elif clamp in (a, b) and not joins_data.is_self_clamping(prov[clamp]):
                    problems.append(f"{where} is one of the two clamped components; name the part that clamps "
                                    "them (only a coupler or collar clamps itself)")
                elif clamp in floating or not joined_to.get(clamp):
                    problems.append(f"{where} is not joined to the assembly; join it where it clamps")
        elif join.kind == "welded":
            edge = join.edge
            where = f"rigid joint {j.name!r}: weld edge"
            if edge.instance not in (a, b):
                problems.append(f"{where} is on {edge.instance}; it must be an edge of {a} or {b}")
            elif instances[a]["ok"] and instances[b]["ok"]:
                other = b if edge.instance == a else a
                src_e = sources[asm.instances[edge.instance].source]
                src_o = sources[asm.instances[other].source]
                found = find(src_e.shape, "edge", edge.index, edge.signature) if src_e.shape is not None else None
                if found is None:
                    warnings.append(f"{where}: {edge.instance}'s model is not downloaded, so the weld cannot be "
                                    "checked")
                elif found["status"] == "lost":
                    problems.append(f"{where}: {edge.instance} edge {edge.index} cannot be found (gone after a "
                                    "rebuild?); select the weld's edge again")
                else:
                    refs = [_ref_dict(edge.instance, "edge", found["index"], found["shape"])]
                    solved = jd["status"] in ("ok", "loop_ok")  # an unsolved joint has no pose to check
                    if solved and src_o.shape is not None and edge.instance in placements and other in placements:
                        gap = _weld_gap(found["shape"], placements[edge.instance], src_o.shape, placements[other])
                        if gap is not None and gap > max_gap:  # fit-up: a warning, the weld still holds it
                            warnings.append(f"{where} ({edge.instance} edge {found['index']}) strays {gap:.2f} mm "
                                            f"from {other}; a weld runs along where the two meet (within "
                                            f"{max_gap:g} mm)")
                            measured = {"measured": round(gap, 2), "unit": "mm"}
        elif join.kind == "pressed":
            if not (joins_data.is_press_in(prov[a]) or joins_data.is_press_in(prov[b])):
                kinds = ", ".join(joins_data.data()["pressed"]["categories"])
                problems.append(f"rigid joint {j.name!r} is pressed, but neither {a} nor {b} is a press-in part "
                                f"({kinds}); fasten, clamp or weld it")
        jd["join_ok"] = not problems
        if problems:
            jd["join_error"] = ("not held: say fastened, clamped, welded or pressed" if join is None
                                else _join_text(j.name, problems[0]))
        elif warnings:
            jd["join_warning"] = _join_text(j.name, warnings[0])
        for msg in problems:
            findings.append(_finding("assembly.rigid_join", "error", msg, joint=j.name, components=[a, b],
                                     **({"refs": refs} if refs else {})))
        for msg in warnings:
            findings.append(_finding("assembly.rigid_join", "warning", msg, joint=j.name, components=[a, b],
                                     **({"refs": refs} if refs else {}), **measured))


def sources_from(items: dict[str, tuple[dict[str, Any], Any, dict[str, Any]]]) -> dict[str, _Src]:
    return {name: _Src(item, shape, frames) for name, (item, shape, frames) in items.items()}

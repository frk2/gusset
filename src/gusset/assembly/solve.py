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
from typing import Any

from OCP.Bnd import Bnd_Box
from OCP.BRepAlgoAPI import BRepAlgoAPI_Common
from OCP.BRepBndLib import BRepBndLib
from OCP.BRepGProp import BRepGProp
from OCP.GProp import GProp_GProps
from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE
from OCP.TopLoc import TopLoc_Location

from ..geometry import indexed_map
from ..topology import edge_signature, face_signature
from . import pose
from .frames import FrameError, edge_frame, face_frame, find, make_frame, seat_frame
from .model import JOINT_TYPES, Assembly, Joint, Ref

INTERFERENCE_MIN = 0.01  # mm^3: less is touching (exact fits), not interference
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
    "assembly.mock_unattached": ("Mock parts attached", "every mock part (source not decided yet) is joined to the "
                                 "assembly at one of its attach points at least"),
}


def _finding(rule: str, severity: str, message: str, **extra: Any) -> dict[str, Any]:
    title = RULES[rule][0]
    return {"rule": rule, "severity": severity, "title": title, "message": message, **extra}


def _ref_dict(instance: str, topology: str, index: int, shape) -> dict[str, Any]:
    sig = face_signature(shape) if topology == "face" else edge_signature(shape)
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
                                                 indexed_map(src.shape, TopAbs_FACE if ref.kind == "face"
                                                             else TopAbs_EDGE).FindKey(c["index"])) for c in cands]))
        return None
    if found["status"] in ("renumbered", "moved"):
        how = (f"is now {ref.kind} {found['index']}" if found["status"] == "renumbered"
               else f"was re-found as {ref.kind} {found['index']}, {found['distance']:g} mm from where it was")
        findings.append(_finding("assembly.frame_moved", "warning" if found["status"] == "moved" else "info",
                                 f"{where}: {ref.instance} {ref.kind} {ref.index} {how}", joint=joint.name,
                                 refound={"from": ref.index, "to": found["index"]},
                                 refs=[_ref_dict(ref.instance, ref.kind, found["index"], found["shape"])]))
    try:
        if ref.kind == "face":
            return face_frame(found["shape"], ref.at, source=f"face {found['index']}") | {"index": found["index"]}
        return edge_frame(found["shape"], ref.at, source=f"edge {found['index']}") | {"index": found["index"]}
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


def _volume(shape) -> float:
    p = GProp_GProps()
    BRepGProp.VolumeProperties_s(shape, p)
    return p.Mass()


def overlap(a, b) -> dict[str, Any] | None:
    """Interference of two located shapes: volume and the faces of each involved, or None."""
    op = BRepAlgoAPI_Common(a, b)
    op.Build()
    if not op.IsDone():
        return None
    vol = _volume(op.Shape())
    if vol <= INTERFERENCE_MIN:
        return None

    def involved(shape) -> list[int]:
        m = indexed_map(shape, TopAbs_FACE)
        return [i for i in range(1, m.Extent() + 1) if not op.IsDeleted(m.FindKey(i))]

    return {"volume": vol, "faces_a": involved(a), "faces_b": involved(b), "shape": op.Shape()}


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


def _face_refs(instance: str, shape, indices: list[int]) -> list[dict[str, Any]]:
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


def solve(asm: Assembly, sources: dict[str, _Src], *, motion: bool = True,
          overrides: dict[str, dict[str, float]] | None = None) -> dict[str, Any]:
    t0 = time.perf_counter()
    findings: list[dict[str, Any]] = []
    overrides = overrides or {}

    # ---------------------------------------------------------------- instances
    instances: dict[str, dict[str, Any]] = {}
    for inst in asm.instances.values():
        src = sources.get(inst.source)
        entry: dict[str, Any] = {"name": inst.name, "source": inst.source, "ground": inst.ground, "line": inst.line,
                                 "ok": False}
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
    adjacency: dict[str, list[tuple[str, str, bool]]] = {n: [] for n in instances}
    for name, jd in joints.items():
        if jd["status"] != "ok":
            continue
        a, b = jd["a"]["instance"], jd["b"]["instance"]
        adjacency[a].append((name, b, False))
        adjacency[b].append((name, a, True))
    tree: list[dict[str, Any]] = []
    used: set[str] = set()
    queue = deque(n for n in grounds if n in placements)
    loops: list[str] = []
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
            queue.append(other)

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

    floating = [n for n, e in instances.items() if e["ok"] and n not in placements]
    for n in floating:
        inst = asm.instances[n]
        placements[n] = pose.placement(inst.at, inst.rotate)
        placed_by[n] = "floating"
        findings.append(_finding("assembly.floating", "warning",
                                 f"{n} is floating: no joint connects it to the grounded component "
                                 f"{grounds[0] if grounds else ''} (6 free DOF)".replace("  ", " "),
                                 refs=[{"component": n, "kind": "instance", "topology": "body", "id": f"{n}/body"}]))

    # ---------------------------------------------------------------- DOF
    tree_dof = sum(joints[s["joint"]]["dof"] for s in tree)
    loop_constraints = sum(6 - joints[n]["dof"] for n in loops if joints[n]["status"] == "loop_ok")
    total = max(0, tree_dof - loop_constraints)
    dof = {"total": total, "tree": tree_dof, "loop_constraints": loop_constraints,
           "joints": {s["joint"]: joints[s["joint"]]["dof"] for s in tree},
           "floating": {n: 6 for n in floating}}
    moving = [s["joint"] for s in tree if joints[s["joint"]]["dof"]]
    msg = f"{total} DOF" + (f" ({', '.join(f'{n} {joints[n]['type']} {joints[n]['dof']}' for n in moving)})"
                             if moving else " (fully constrained)")
    if loop_constraints:
        msg += f"; loops remove {loop_constraints}"
    if floating:
        msg += f"; {len(floating)} floating component(s) add {6 * len(floating)} more"
    findings.append(_finding("assembly.dof", "info", msg, measured=total, unit="DOF",
                             refs=[]))

    # ------------------------------------------------------------- results
    for n, e in instances.items():
        if n in placements:
            e["placement"] = pose.to_list(placements[n])
            e["pose"] = pose.describe(placements[n])
            e["placed_by"] = placed_by[n]
        e["floating"] = n in floating
    for jd in joints.values():
        if jd.get("frame_a") and jd["a"]["instance"] in placements:
            la, _lb = pose.joint_parts(jd)
            jd["world"] = pose.trsf_frame(pose.mul(placements[jd["a"]["instance"]], la), jd["frame_a"]["kind"])
        if jd["status"] in ("ok", "loop_ok", "loop") and jd["name"] not in loops and "parent" not in jd:
            jd["status"] = "unreached"  # both sides floating: solved later when connected

    shapes = {n: sources[asm.instances[n].source].shape for n in placements
              if sources[asm.instances[n].source].shape is not None}  # not a model that is not downloaded
    interfering: set[tuple[str, str]] = set()
    t1 = time.perf_counter()
    located = {n: _located(shapes[n], placements[n]) for n in placements if n in shapes}
    boxes = {n: _bbox(s) for n, s in located.items()}
    names = sorted(located)
    # fastened library screws: their axis in world coordinates and their major radius
    screws: dict[str, tuple[list[float], list[float], float]] = {}
    for jd in joints.values():
        if jd.get("fasten") and jd["status"] == "ok":
            sname = jd["b"]["instance"]
            src_s = sources.get(asm.instances[sname].source) if sname in asm.instances else None
            radius = _major_radius((src_s.item.get("provenance") if src_s else None) or {})
            ax = (src_s.frames.get("axis") if src_s else None)
            if radius and ax and sname in placements:
                w = pose.trsf_frame(pose.mul(placements[sname], pose.frame_trsf(ax)))
                screws[sname] = (w["origin"], w["z"], radius)
    for i, na in enumerate(names):
        for nb in names[i + 1:]:
            if boxes[na].IsOut(boxes[nb]):
                continue
            hit = overlap(located[na], located[nb])
            screw = na if na in screws else nb if nb in screws else None
            if hit and screw and thread_engagement(hit["shape"], *screws[screw]):
                other = nb if screw == na else na
                interfering.add((na, nb))  # not an interference, and not checked over motion either
                findings.append(_finding(
                    "assembly.interference", "info",
                    f"{screw} engages a tapped hole in {other} ({hit['volume']:.2f} mm³ of thread)",
                    measured=round(hit["volume"], 3), unit="mm³", components=[na, nb]))
                continue
            if hit:
                interfering.add((na, nb))
                findings.append(_finding(
                    "assembly.interference", "error",
                    f"{na} and {nb} overlap by {hit['volume']:.2f} mm³ at the current pose",
                    measured=round(hit["volume"], 3), limit=0, unit="mm³", components=[na, nb],
                    refs=_face_refs(na, shapes[na], hit["faces_a"]) + _face_refs(nb, shapes[nb], hit["faces_b"])))
    interference_seconds = time.perf_counter() - t1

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
            if not jd["dof"]:
                continue
            movers = subtree(s["child"])
            static = [n for n in names if n not in movers]
            tried = samples(jd)
            hits: dict[tuple[str, str], dict[str, Any]] = {}
            for vals in tried:
                poses = pose.repose(solved, {jd["name"]: vals})
                moved = {m: _located(shapes[m], poses[m]) for m in movers if m in poses and m in shapes}
                mboxes = {m: _bbox(sh) for m, sh in moved.items()}
                for m, sh in moved.items():
                    for st in static:
                        pair = tuple(sorted((m, st)))
                        if st not in boxes or pair in interfering or mboxes[m].IsOut(boxes[st]):
                            continue
                        hit = overlap(sh, located[st])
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
        "floating": floating,
        "grounded": [g for g in grounds if g in instances],
        "findings": findings,
        "summary": {"errors": summary["error"], "warnings": summary["warning"], "info": summary["info"]},
        "motion": motion_report,
        "seconds": {"total": round(time.perf_counter() - t0, 3), "interference": round(interference_seconds, 3),
                    "motion": round(time.perf_counter() - t2, 3)},
    }


def sources_from(items: dict[str, tuple[dict[str, Any], Any, dict[str, Any]]]) -> dict[str, _Src]:
    return {name: _Src(item, shape, frames) for name, (item, shape, frames) in items.items()}

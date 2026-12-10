"""Bridge context: what the agent needs to bridge components, computed from the selection.

OCP only (no part code runs here), so the service computes it from the solved assembly and
the built shapes. For each bridged component: its role (the *support* is connected to the
grounded component, the *supported* one is floating or was selected second), its attachment
(the selected face's frame, or for a whole body its natural mounting faces and frames: a
bearing's outer ring and faces, a plate's face toward the other component), the gap and the
straight-line span between the attachments, the keep-out volume (every other component's
envelope, swept over each joint's range of motion), the default process from the parts being
joined, and the fasteners that fit (``data/bridge.toml``, ``pem.toml``, ``threads.toml``).

A bridge connects components only: a selection that names anything else is an error.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from typing import Any

from OCP.Bnd import Bnd_Box
from OCP.BRepBndLib import BRepBndLib
from OCP.BRepExtrema import BRepExtrema_DistShapeShape
from OCP.gp import gp_Pnt, gp_Vec
from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE
from OCP.TopLoc import TopLoc_Location

from ..assembly import pose
from ..assembly.frames import FrameError, edge_frame, face_frame
from ..geometry import indexed_map
from ..processes import data
from ..topology import face_signature
from . import BridgeError  # noqa: F401 - re-exported: its users' name

# ----------------------------------------------------------------------- math


def _sub(a, b) -> list[float]:
    return [x - y for x, y in zip(a, b, strict=True)]


def _dot(a, b) -> float:
    return sum(x * y for x, y in zip(a, b, strict=True))


def _norm(v) -> float:
    return math.sqrt(_dot(v, v))


def _unit(v) -> list[float]:
    n = _norm(v) or 1.0
    return [c / n for c in v]


def _r(v, nd: int = 4):
    if isinstance(v, (list, tuple)):
        return [_r(x, nd) for x in v]
    return round(float(v), nd) + 0.0


def point(t, xyz) -> list[float]:
    p = gp_Pnt(*xyz).Transformed(t)
    return [p.X(), p.Y(), p.Z()]


def vector(t, xyz) -> list[float]:
    v = gp_Vec(*xyz).Transformed(t)
    return [v.X(), v.Y(), v.Z()]


def frame_trsf(frame: dict[str, Any]):
    return pose.frame_trsf(frame)


def world_box(shape, placement) -> list[list[float]]:
    box = Bnd_Box()
    BRepBndLib.Add_s(shape.Moved(TopLoc_Location(placement)), box, False)
    lo, hi = box.CornerMin(), box.CornerMax()
    return [[lo.X(), lo.Y(), lo.Z()], [hi.X(), hi.Y(), hi.Z()]]


def union(a, b):
    if a is None:
        return b
    return [[min(x, y) for x, y in zip(a[0], b[0], strict=True)], [max(x, y) for x, y in zip(a[1], b[1], strict=True)]]


def box_in(t_inv, box) -> list[list[float]]:
    """An axis-aligned box seen from another frame (the box around its moved corners)."""
    (x0, y0, z0), (x1, y1, z1) = box
    pts = [point(t_inv, (x, y, z)) for x in (x0, x1) for y in (y0, y1) for z in (z0, z1)]
    return [[min(p[i] for p in pts) for i in range(3)], [max(p[i] for p in pts) for i in range(3)]]


def overlap(a, b, margin: float = 0.0) -> float:
    """Overlap volume of two boxes, ``a`` grown by ``margin``."""
    v = 1.0
    for i in range(3):
        lo = max(a[0][i] - margin, b[0][i])
        hi = min(a[1][i] + margin, b[1][i])
        if hi <= lo:
            return 0.0
        v *= hi - lo
    return v


# ------------------------------------------------------------------ selection


def selection_refs(selection: Any, assembly: dict[str, Any]) -> list[dict[str, Any]]:
    """The bridged components from a selection: one entry per component instance, with the
    selected face or edge (or the whole body). Raises ``BridgeError`` for anything that is not a
    component of the assembly, or a selection of fewer than two components."""
    if not assembly or not assembly.get("ok"):
        raise BridgeError("bridge needs a solved assembly: assembly.py is missing or does not run")
    if isinstance(selection, (str, dict)):
        selection = [selection]
    if not isinstance(selection, list) or not selection:
        raise BridgeError("bridge needs a selection of two or more components or faces of components")
    instances = {i["name"]: i for i in assembly["instances"]}
    sources = {i["source"] for i in instances.values()}
    out: dict[str, dict[str, Any]] = {}
    for raw in selection:
        ref: dict[str, Any]
        if isinstance(raw, str):
            text, _, at = raw.partition("@")
            bits = text.strip().split("/")
            ref = {"component": bits[0], "topology": "body"}
            if len(bits) == 3 and bits[1] in ("face", "edge"):
                ref.update(topology=bits[1], index=int(bits[2]))
            elif len(bits) == 3 and bits[1] == "frame":
                ref.update(topology="frame", frame=bits[2])
            elif not (len(bits) == 1 or (len(bits) == 2 and bits[1] == "body")):
                raise BridgeError(f"bridge: {raw!r} is not a reference; use \"inst\", \"inst/face/<n>\", "
                                  "\"inst/edge/<n>\" or \"inst/frame/<name>\"")
            if at:
                ref["at"] = at
        elif isinstance(raw, dict):
            ref = dict(raw)
            if ref.get("frame"):
                ref["topology"] = "frame"
        else:
            raise BridgeError(f"bridge: a selection item must be a reference, got {type(raw).__name__}")
        name = ref.get("component") or ref.get("instance")
        if ref.get("view") == "flat pattern":
            raise BridgeError(f"bridge: {name} is shown as its flat pattern; fold it back and select it again")
        if not isinstance(name, str) or name not in instances:
            hint = ""
            if name in sources:
                hint = f"; select one of its instances ({', '.join(n for n, i in instances.items() if i['source'] == name)})"
            elif isinstance(name, str):
                hint = f"; {name} is not instanced in assembly.py (add_component it first)"
            raise BridgeError(f"bridge: {name!r} is not a component of the assembly{hint}. Bridge connects "
                              "components only: select component bodies, or faces or edges of components.")
        if not instances[name].get("ok"):
            raise BridgeError(f"bridge: {name} does not build")
        topo = ref.get("topology") or "body"
        if topo not in ("body", "face", "edge", "frame"):
            raise BridgeError(f"bridge: {name}: topology must be body, face, edge or frame")
        if name in out:  # a face beats the body
            if out[name]["topology"] == "body" and topo != "body":
                out[name] = {**ref, "component": name, "topology": topo}
            continue
        out[name] = {**ref, "component": name, "topology": topo}
    if len(out) < 2:
        raise BridgeError(f"bridge needs two or more components; the selection has {len(out)} "
                          f"({', '.join(out) or 'none'}). Select the bodies (or faces) to bridge with Ctrl+click.")
    return list(out.values())


# ----------------------------------------------------------------- attachment


def _faces(shape):
    return indexed_map(shape, TopAbs_FACE)


def _face_info(shape, index: int) -> dict[str, Any]:
    f = _faces(shape).FindKey(index)
    sig = face_signature(f)
    return {"index": index, "signature": sig, "frame": face_frame(f)}


def _round_faces(shape) -> list[dict[str, Any]]:
    m = _faces(shape)
    out = []
    for i in range(1, m.Extent() + 1):
        sig = face_signature(m.FindKey(i))
        if sig["type"] == "cylinder":
            out.append({"index": i, "radius": sig["radius"], "area": sig["area"], "axis": sig.get("axis"),
                        "center": sig["center"]})
    return out


def mass_of(item: dict[str, Any]) -> dict[str, Any]:
    """Mass (g) of a built part or component from its volume and material density."""
    vol = float((item.get("metrics") or {}).get("volume") or 0.0)
    prov = item.get("provenance") or {}
    if prov.get("kind") == "mock" and prov.get("mass"):
        grams = float(prov["mass"]) * 1000.0
        return {"grams": round(grams, 2), "volume": round(vol, 1), "density": round(grams * 1000.0 / vol, 4) if vol else 0,
                "density_source": "mock: its stated mass"}
    if prov.get("kind") == "made":
        mech = data.mechanics(prov.get("material"), prov.get("process"), prov.get("infill"))
        density, source = mech["density"], mech["source"]
    else:
        density, source = data.bought_density(), "bought: " + data.load("mechanics")["bought"]["note"]
    return {"grams": round(vol * density / 1000.0, 2), "volume": round(vol, 1), "density": round(density, 4),
            "density_source": source}


def attachment(inst: dict[str, Any], ref: dict[str, Any], item: dict[str, Any], shape, toward) -> dict[str, Any]:
    """How a component can be attached: kind (``plane``, ``seat`` or ``axis``), the frame in
    its own and world coordinates, and the faces and frames involved."""
    placement = pose.from_list(inst["placement"])
    frames = item.get("frames") or {}
    prov = item.get("provenance") or {}
    topo = ref["topology"]
    out: dict[str, Any] = {"component": inst["name"], "source": inst["source"], "selected": topo}
    if topo == "frame":
        name = ref.get("frame")
        if name not in frames:
            raise BridgeError(f"bridge: {inst['name']} has no frame {name!r}; its frames: {', '.join(sorted(frames))}")
        fr = dict(frames[name])
        out.update(kind="plane" if fr.get("kind") == "plane" else "axis", frame_ref={"frame": name}, frame=fr)
    elif topo in ("face", "edge"):
        m = indexed_map(shape, TopAbs_FACE if topo == "face" else TopAbs_EDGE)
        index = int(ref.get("index") or 0)
        if not 1 <= index <= m.Extent():
            raise BridgeError(f"bridge: {inst['name']} has no {topo} {index}")
        sub = m.FindKey(index)
        try:
            fr = face_frame(sub, ref.get("at")) if topo == "face" else edge_frame(sub, ref.get("at"))
        except FrameError as exc:
            raise BridgeError(f"bridge: {inst['name']} {topo} {index}: {exc}") from exc
        sig = face_signature(sub) if topo == "face" else {}
        out.update(kind="plane" if fr["kind"] == "plane" else "axis", frame=fr,
                   frame_ref={"topology": topo, "index": index, **({"at": ref["at"]} if ref.get("at") else {})},
                   face=({"index": index, "type": sig.get("type"), "area": sig.get("area"),
                          "radius": sig.get("radius")} if topo == "face" else None))
        if "outer" in frames:
            topo = "body"  # any face of a bearing: seat it on its outer ring, like the body
        elif topo == "face" and sig.get("type") == "cylinder":
            out["diameter"] = round(2 * sig["radius"], 4)
    if topo == "body" and "outer" in frames:
        # a bearing (library frames): seat it on its outer ring, the axis through its bore
        rounds = _round_faces(shape)
        od = max((f["radius"] for f in rounds), default=0.0) * 2
        bore = min((f["radius"] for f in rounds), default=0.0) * 2
        fr = dict(frames["outer"])
        bb = item.get("metrics", {}).get("bbox", {})
        height = abs(_dot(_sub(bb.get("max", [0, 0, 0]), bb.get("min", [0, 0, 0])), fr["z"]))
        inner = [f for f in rounds if f["radius"] * 2 < od - 1e-6 and f["radius"] * 2 > bore + 1e-6]
        out.update(kind="seat", frame=fr, frame_ref={"frame": "outer"}, diameter=round(od, 4), bore=round(bore, 4),
                   height=round(height, 4), selected=ref["topology"],
                   note="seated on its outer ring (frame 'outer': the axis, origin on its bottom face); keep the "
                        "inner ring and the bore clear")
        if inner:
            out["inner_ring_diameter"] = round(2 * min(f["radius"] for f in inner), 4)
    elif topo == "body":
        # the planar face that faces the other component, the larger the better
        m = _faces(shape)
        best = None
        for i in range(1, m.Extent() + 1):
            sig = face_signature(m.FindKey(i))
            if sig["type"] != "plane" or "normal" not in sig:
                continue
            n_world = vector(placement, sig["normal"])
            c_world = point(placement, sig["center"])
            facing = _dot(_unit(_sub(toward, c_world)), n_world)
            if facing < 0.2:
                continue
            score = sig["area"] * (0.5 + facing)
            if best is None or score > best[0]:
                best = (score, i, sig)
        if best is None:
            raise BridgeError(f"bridge: {inst['name']} has no planar face toward the other component; select the "
                              "face to attach to")
        _s, index, sig = best
        fr = face_frame(m.FindKey(index))
        out.update(kind="plane", frame=fr, frame_ref={"topology": "face", "index": index},
                   face={"index": index, "type": "plane", "area": sig["area"]},
                   note=f"face {index}: the largest planar face toward the other component")
    out["frame_world"] = pose.trsf_frame(pose.mul(placement, frame_trsf(out["frame"])), out["frame"].get("kind", "frame"))
    out["tag"] = prov.get("tag", "BOUGHT")
    out["kind_of_part"] = prov.get("kind", "bought")
    out["process"] = prov.get("process")
    if prov.get("process") == "sheet_metal":
        out["thickness"] = prov.get("thickness")
    return out


# ------------------------------------------------------------------- keep-out


def _children(assembly: dict[str, Any]) -> dict[str, list[str]]:
    kids: dict[str, list[str]] = {}
    for s in assembly.get("tree", []):
        kids.setdefault(s["parent"], []).append(s["child"])
    return kids


def _subtree(kids: dict[str, list[str]], root: str) -> set[str]:
    out, stack = set(), [root]
    while stack:
        n = stack.pop()
        out.add(n)
        stack.extend(kids.get(n, []))
    return out


def keepout(assembly: dict[str, Any], shape_of: Callable[[str], Any], bridged: set[str]) -> list[dict[str, Any]]:
    """Each component's envelope (world box) at the current pose, swept over every joint that
    moves it (the joint's sampled range of motion, as the motion interference check samples it)."""
    from ..assembly.solve import samples

    instances = {i["name"]: i for i in assembly["instances"] if i.get("placement") and i.get("ok")}
    joints = {j["name"]: j for j in assembly["joints"]}
    kids = _children(assembly)
    boxes: dict[str, dict[str, Any]] = {}
    for name, inst in instances.items():
        shape = shape_of(inst["source"])
        boxes[name] = {"component": name, "source": inst["source"], "box": world_box(shape, pose.from_list(inst["placement"])),
                       "swept_by": [], "bridged": name in bridged}
    for step in assembly.get("tree", []):
        j = joints[step["joint"]]
        if not j.get("dof"):
            continue
        movers = _subtree(kids, step["child"])
        for vals in samples(j):
            poses = pose.repose(assembly, {j["name"]: vals})
            for m in movers:
                if m in poses and m in boxes:
                    boxes[m]["box"] = union(boxes[m]["box"], world_box(shape_of(instances[m]["source"]), poses[m]))
        for m in movers:
            if m in boxes:
                boxes[m]["swept_by"].append(j["name"])
    out = []
    for b in boxes.values():
        b["box"] = _r(b["box"], 3)
        b["moving"] = bool(b["swept_by"])
        out.append(b)
    return out


# -------------------------------------------------------------------- context


def default_process(support: dict[str, Any]) -> dict[str, Any]:
    table = data.bridge_data()["process"]
    key = support.get("process") if support.get("kind_of_part") == "made" else "bought"
    row = table.get(key or "bought", table["bought"])
    return {"default": row["default"], "others": list(row["others"]), "why": row["why"], "from": support["component"]}


def fastener_options(support: dict[str, Any], supported: list[dict[str, Any]]) -> dict[str, Any]:
    """Screws, nuts and PEM hardware from the library and data/ that fit the support face."""
    bd = data.bridge_data()
    screws = bd["screws"]
    out: dict[str, Any] = {"screws": [], "library": screws["generator"], "lengths": screws["lengths"]}
    process = support.get("process") if support.get("kind_of_part") == "made" else None
    t = float(support.get("thickness") or 0.0)
    for size, row in screws["size"].items():
        entry = {"size": size, "thread": row["size"], "clearance_hole": row["clearance"],
                 "head_diameter": row["head_diameter"]}
        if process == "sheet_metal":
            nut = data.pem_nut(size, t)
            if nut:
                entry["support"] = {"kind": "pem", "part_number": nut[0], "hole": nut[1]["hole"],
                                    "min_edge": nut[1]["min_edge"], "min_sheet": nut[1]["min_sheet"]}
            else:
                entry["support"] = {"kind": "clearance", "note": f"no {size} PEM nut for {t:g} mm sheet"}
        elif process in ("machined", "turned", "cast"):  # a casting is drilled and tapped after casting
            th = data.thread(size)
            entry["support"] = {"kind": "tapped", "thread": size, "tap_drill": (th or {}).get("tap_drill")}
        elif process == "printed":
            entry["support"] = {"kind": "clearance", "note": "a nut or heat-set insert under the printed part"}
        elif process == "tube":
            entry["support"] = {"kind": "weld_or_clamp", "note": "weld a tube strut, or clamp around the tube"}
        else:
            entry["support"] = {"kind": "existing_holes",
                                "note": "a bought component is never changed: use its own holes and frames, or "
                                        "clamp or seat it"}
        out["screws"].append(entry)
    out["seat"] = [{"component": s["component"], "kind": s["kind"], "diameter": s.get("diameter"),
                    "note": "seat it in a bore or on a pad; no fasteners needed through a bought part"}
                   for s in supported if s["kind"] in ("seat", "axis")]
    out["recommended"] = "M4" if process in ("sheet_metal", "machined", "printed", None) else "M5"
    return out


def build_context(selection: Any, assembly: dict[str, Any], items: dict[str, dict[str, Any]],
                  shape_of: Callable[[str], Any], load: dict[str, Any] | None = None) -> dict[str, Any]:
    """The bridge context for a selection (see the module docstring)."""
    refs = selection_refs(selection, assembly)
    instances = {i["name"]: i for i in assembly["instances"]}
    centers = {}
    for r in refs:
        inst = instances[r["component"]]
        b = world_box(shape_of(inst["source"]), pose.from_list(inst["placement"]))
        centers[r["component"]] = [(a + c) / 2 for a, c in zip(b[0], b[1], strict=True)]
    atts = []
    for r in refs:
        inst = instances[r["component"]]
        others = [c for n, c in centers.items() if n != r["component"]]
        toward = [sum(c[i] for c in others) / len(others) for i in range(3)]
        att = attachment(inst, r, items[inst["source"]], shape_of(inst["source"]), toward)
        att["floating"] = bool(inst.get("floating"))
        att["grounded"] = bool(inst.get("ground"))
        att["mass"] = mass_of(items[inst["source"]])
        atts.append(att)
    supports = [a for a in atts if not a["floating"]]
    if not supports:
        raise BridgeError("bridge: every selected component is floating; one of them must be connected to the "
                          "grounded component (it carries the new part)")
    support = supports[0]
    supported = [a for a in atts if a is not support]
    support["role"] = "support"
    for a in supported:
        a["role"] = "supported"

    # the floating group that rides on each supported component (its weight is the load)
    floating_group: set[str] = set()
    adjacency: dict[str, set[str]] = {}
    for j in assembly["joints"]:
        a, b = j["a"].get("instance"), j["b"].get("instance")
        if a and b and j.get("status") not in ("error",):
            adjacency.setdefault(a, set()).add(b)
            adjacency.setdefault(b, set()).add(a)
    for a in supported:
        if not a["floating"]:
            continue
        stack = [a["component"]]
        while stack:
            n = stack.pop()
            if n in floating_group:
                continue
            floating_group.add(n)
            stack.extend(m for m in adjacency.get(n, ()) if instances.get(m, {}).get("floating"))
    weight_g = sum(mass_of(items[instances[n]["source"]])["grams"] for n in floating_group) if floating_group else \
        sum(a["mass"]["grams"] for a in supported)

    # gap and span between the support's face and each supported attachment
    fw = support["frame_world"]
    n = fw["z"] if support["kind"] == "plane" else None
    pairs = []
    for a in supported:
        sa = instances[support["component"]]
        sb = instances[a["component"]]
        dist = BRepExtrema_DistShapeShape(
            shape_of(sa["source"]).Moved(TopLoc_Location(pose.from_list(sa["placement"]))),
            shape_of(sb["source"]).Moved(TopLoc_Location(pose.from_list(sb["placement"]))))
        clear = dist.Value() if dist.IsDone() else None
        o = a["frame_world"]["origin"]
        d = _sub(o, fw["origin"])
        pair: dict[str, Any] = {"from": support["component"], "to": a["component"], "span": _r(_norm(d), 3),
                                "clear_distance": _r(clear, 3) if clear is not None else None}
        if n is not None:
            gap = _dot(d, n)
            foot = [p - gap * c for p, c in zip(o, n, strict=True)]
            pair.update(gap=_r(gap, 3), foot=_r(foot, 4), along=_r(n, 6))
            if a["kind"] in ("seat", "axis"):
                axis = a["frame_world"]["z"]
                pair["axis_angle_to_normal"] = _r(math.degrees(math.acos(max(-1.0, min(1.0, abs(_dot(axis, n)))))), 3)
            # the bridge frame: origin on the support face under the supported attachment, z out of the face,
            # x along the support's own x where it can
            placement = pose.from_list(sa["placement"])
            local_n = support["frame"]["z"]
            foot_local = point(placement.Inverted(), foot)
            t = pose.mul(placement, pose.frame_trsf({"origin": foot_local, "z": local_n,
                                                      "x": pose.default_x(local_n)}))
            pair["bridge_frame"] = pose.trsf_frame(t, "plane")
            pair["bridge_frame_trsf"] = pose.to_list(t)
            pair["foot_local"] = _r(foot_local, 4)
        pairs.append(pair)

    bridged = {a["component"] for a in atts}
    keep = keepout(assembly, shape_of, bridged)
    bd = data.bridge_data()
    lo = bd["load"]
    default_cases = [{k: c[k] for k in ("name", "label", "short", "direction") if k in c}
                     for c in lo.get("cases") or [{"name": "down", "label": "down (-Z)", "short": "down",
                                                   "direction": lo["direction"]}]]
    if load:
        force = load.get("force")
        if force is None and load.get("mass_kg") is not None:
            force = float(load["mass_kg"]) * lo["gravity"]
        if force is None:
            raise BridgeError("load: give force (N) or mass_kg")
        if load.get("direction"):
            # a stated direction is the one case
            direction = _unit(load["direction"])
            cases = [{"name": "stated", "label": "along the stated direction", "short": "along the load",
                      "direction": _r(direction, 6)}]
        else:
            direction = _unit(lo["direction"])
            cases = default_cases
        load_info = {"force": _r(float(force), 3), "direction": _r(direction, 6), "source": "stated",
                     "text": load.get("text") or f"{float(force):g} N stated", "cases": cases,
                     "weakest_horizontal": bool(lo.get("weakest_horizontal")) and len(cases) > 1}
    else:
        f = weight_g / 1000.0 * lo["gravity"] * lo["factor"]
        force = max(f, lo["min_force"])
        names = ", ".join(sorted(floating_group or {a["component"] for a in supported}))
        text = (f"{names} weight {weight_g:g} g x {lo['factor']:g} = {f:.2f} N"
                + (f", raised to the {lo['min_force']:g} N minimum" if force > f else "")
                + " along " + ", ".join(c["label"] for c in default_cases))
        load_info = {"force": _r(force, 3), "direction": _r(lo["direction"], 6), "source": "default", "text": text,
                     "supported_weight_g": _r(weight_g, 2), "factor": lo["factor"], "cases": default_cases,
                     "weakest_horizontal": bool(lo.get("weakest_horizontal"))}
    from .templates import applicable

    ctx = {
        "components": atts,
        "support": support["component"],
        "supported": [a["component"] for a in supported],
        "pairs": pairs,
        "keepout": keep,
        "process": default_process(support),
        "fasteners": fastener_options(support, supported),
        "load": load_info,
        "materials": dict(bd["materials"]),
    }
    ctx["templates"] = applicable(ctx)
    return ctx

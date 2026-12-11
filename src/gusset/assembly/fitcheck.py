"""Press fits in the kernel: the seat between a pressed joint's two sides, whether their overlap is a press fit,
and the fit's advice (``assembly.fit``; docs/design.md, "Press fits and tolerances").

A rigid joint held by ``pressed(fit=...)`` is a press fit. Its seat is a pair of coaxial cylinders, an outer one
(the shaft: a bushing's or bearing's OD, a pin) on one side and an inner one (the hole) on the other, of nearly
the same size (data/fits.toml ``[seat]``). Their overlap is a press fit, not an interference, when it is no more
than the ring between the two sizes over the seat's length. The bought side's tolerance (its vendor's data, else
the catalog's) and the fit give the made side's class; ``gusset.fits.plan`` says how its process and maker hold
it, or what second operation does.
"""

from __future__ import annotations

import math
from typing import Any

from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.BRepTools import BRepTools
from OCP.GeomAbs import GeomAbs_Cylinder
from OCP.TopAbs import TopAbs_FACE, TopAbs_REVERSED
from OCP.TopoDS import TopoDS

from .. import fits
from ..geometry import indexed_map
from . import pose


def _cylinders(shape) -> list[dict[str, Any]]:
    """Each cylindrical face of a located shape: index, diameter, axis (world), outer or not, axial extent."""
    out = []
    m = indexed_map(shape, TopAbs_FACE)
    for i in range(1, m.Extent() + 1):
        face = TopoDS.Face(m.FindKey(i))
        surf = BRepAdaptor_Surface(face)
        if surf.GetType() != GeomAbs_Cylinder:
            continue
        cyl = surf.Cylinder()
        ax = cyl.Axis()
        o, d = ax.Location(), ax.Direction()
        umin, umax, vmin, vmax = BRepTools.UVBounds_s(face)
        outer = cyl.Position().Direct() == (face.Orientation() != TopAbs_REVERSED)
        out.append({"index": i, "d": 2 * cyl.Radius(), "origin": (o.X(), o.Y(), o.Z()), "dir": (d.X(), d.Y(), d.Z()),
                    "outer": outer, "v": (vmin, vmax)})
    return out


def _dot(a, b) -> float:
    return sum(x * y for x, y in zip(a, b, strict=True))


def _sub(a, b):
    return tuple(x - y for x, y in zip(a, b, strict=True))


def _off_axis(point, origin, direction) -> float:
    v = _sub(point, origin)
    along = _dot(v, direction)
    return math.sqrt(max(_dot(v, v) - along * along, 0.0))


def _extent(c: dict[str, Any], origin, direction) -> tuple[float, float]:
    """A cylinder face's axial extent, measured along another axis from ``origin``."""
    base = _dot(_sub(c["origin"], origin), direction)
    s = _dot(c["dir"], direction)
    a, b = base + c["v"][0] * s, base + c["v"][1] * s
    return min(a, b), max(a, b)


def find_seat(shape_a, shape_b) -> dict[str, Any] | None:
    """The seat between two located shapes: {"shaft": "a" or "b", "d_shaft", "d_hole", "length", "faces_a",
    "faces_b", "origin", "dir"}; the pair of coaxial cylinders, one outer and one inner, of nearly the same size
    with the longest axial overlap. None when they have none."""
    cfg = fits.data()["seat"]
    cos_max = math.cos(math.radians(float(cfg["axis_angle"])))
    ca, cb = _cylinders(shape_a), _cylinders(shape_b)
    best = None
    for x in ca:
        for y in cb:
            if x["outer"] == y["outer"] or abs(_dot(x["dir"], y["dir"])) < cos_max:
                continue
            if _off_axis(y["origin"], x["origin"], x["dir"]) > float(cfg["axis_distance"]):
                continue
            d = max(x["d"], y["d"])
            if abs(x["d"] - y["d"]) > float(cfg["max_difference"]) * d:
                continue
            lo_x, hi_x = _extent(x, x["origin"], x["dir"])
            lo_y, hi_y = _extent(y, x["origin"], x["dir"])
            length = min(hi_x, hi_y) - max(lo_x, lo_y)
            if length < float(cfg["min_length"]):
                continue
            if best is None or length > best[0]:
                best = (length, x, y)
    if best is None:
        return None
    length, x, y = best
    shaft, hole = (x, y) if x["outer"] else (y, x)

    def same(c, ref) -> bool:  # the faces of one cylinder (split at seams or edges)
        return (abs(c["d"] - ref["d"]) < 1e-4 and c["outer"] == ref["outer"]
                and abs(_dot(c["dir"], ref["dir"])) >= cos_max
                and _off_axis(c["origin"], ref["origin"], ref["dir"]) < 1e-3)

    return {"shaft": "a" if x["outer"] else "b", "d_shaft": shaft["d"], "d_hole": hole["d"], "length": length,
            "faces_a": [c["index"] for c in ca if same(c, x)], "faces_b": [c["index"] for c in cb if same(c, y)],
            "origin": list(x["origin"]), "dir": list(x["dir"])}


def ring_volume(seat: dict[str, Any]) -> float:
    """The overlap a press fit of the model's two sizes makes over the seat's length (mm³)."""
    ds, dh = seat["d_shaft"], seat["d_hole"]
    return math.pi / 4 * max(ds * ds - dh * dh, 0.0) * seat["length"]


def is_press_overlap(seat: dict[str, Any] | None, volume: float) -> bool:
    """Is an overlap of ``volume`` the seat's press fit: the shaft is the larger and the overlap no more than
    their ring (with fits.toml's slack)?"""
    if seat is None or seat["d_shaft"] <= seat["d_hole"]:
        return False
    slack = float(fits.data()["seat"]["volume_slack"])
    return volume <= ring_volume(seat) * (1 + slack) + 0.01


# ------------------------------------------------------------------------ advice


def _op(prov: dict[str, Any], info: dict[str, Any], d: float, hole: bool) -> str:
    """The operation that makes a made part's seat (a key of fits.toml ``[process]``)."""
    process = prov.get("process")
    if process == "tube":
        inside = (float(prov["size"]) - 2 * float(prov["wall"])) if prov.get("size") and prov.get("wall") else None
        if hole and inside is not None and abs(inside - d) <= 0.5:
            return "tube_id"
        return "tube_laser"
    if process == "sheet_metal":
        return "laser"
    if process == "machined":
        for setup in info.get("setups") or []:
            for op in setup.get("operations") or []:
                if isinstance(op, dict) and op.get("kind") == "drill" and fits.isclose(float(op.get("diameter") or 0), d):
                    return "drilled"
        return "milled"
    if process == "turned":
        return "bored" if hole else "turned"
    return {"printed": "printed", "cast": "cast"}.get(process or "", "milled")


def _local_axis(seat: dict[str, Any], placement) -> tuple[tuple, tuple]:
    from OCP.gp import gp_Dir, gp_Pnt

    t = pose.inv(placement)
    p = gp_Pnt(*seat["origin"]).Transformed(t)
    d = gp_Dir(*seat["dir"]).Transformed(t)
    return (p.X(), p.Y(), p.Z()), (d.X(), d.Y(), d.Z())


def _matches(entry: dict[str, Any], d: float, local) -> bool:
    if not fits.isclose(float(entry.get("diameter") or 0), d):
        return False
    axes = entry.get("axes")
    if not axes or local is None:
        return True
    origin, direction = local
    return any(abs(_dot(tuple(a[1]), direction)) > 0.999 and _off_axis(tuple(a[0]), origin, direction) < 0.5
               for a in axes)


def _ream_stock(prov: dict[str, Any], d: float, maker: str | None) -> tuple[str | None, str | None]:
    """For a tube's seat in its ID as drawn: why a reamer cannot take it to size (None when it can), and a thicker
    stock wall that leaves a reamer its stock (None when the maker has none)."""
    from ..processes import data as data_files

    inside = float(prov["size"]) - 2 * float(prov["wall"])
    drawn = fits.tiers(maker, "tube", "tube_id")[0]["tolerance"]
    spread = drawn if isinstance(drawn, (list, tuple)) else [-float(drawn), float(drawn)]
    a_min, a_max = fits.ream_allowance(d)
    top = inside + float(spread[1])
    if inside + float(spread[0]) >= d - a_max and top <= d - a_min:
        return None, None  # a reamer takes it from the ID as drawn
    why = (f"its ID Ø{inside:.3f} ({fits.describe(drawn)}) leaves no stock for a reamer, which takes "
           f"{a_min:g}–{a_max:g} mm at Ø{d:g}")
    try:
        rows = data_files.tube_stock(prov.get("material", ""), "round", prov["size"], prov["wall"], maker)["rows"]
    except Exception:  # noqa: BLE001 - only advice
        rows = []
    walls = []
    for r in rows:
        sizes = r["size"] if isinstance(r["size"], (list, tuple)) else [r["size"]]
        if abs(float(sizes[0]) - float(prov["size"])) > 0.05 or r["wall"] <= float(prov["wall"]) + 1e-6:
            continue
        i = float(sizes[0]) - 2 * float(r["wall"])
        if d - a_max - 1.0 <= i + float(spread[1]) <= d - a_min:
            walls.append((r["wall"], i, r.get("label") or f"{r['wall']:g} wall"))
    if walls:
        wall, i, label = min(walls)
        return why, f"use {label} (ID Ø{i:.2f})"
    return why, None


# where a made part's seat gets its second operation or tolerance (the builders' calls)
_HINTS = {"tube": "tb.bore(d, \"H7\", end=..., depth=...) or tb.ream(...)",
          "sheet_metal": "sm.hole(d, ..., ream=\"H7\") or tol=\"H7\"",
          "machined": "setup.bore(d, ..., finish=\"ream\") or finish=\"bore\", or tol=\"H7\"",
          "turned": "t.bore(d, depth, tol=\"H7\")"}


def analyse(joint: str, seat: dict[str, Any], sides: dict[str, dict[str, Any]], fit_text: str | None
            ) -> dict[str, Any]:
    """The fit of a pressed joint's seat. ``sides`` maps "a"/"b" to {"instance", "source", "provenance",
    "process_info", "placement"}. Returns the fit record: the pressed part and the part it goes into, the nominal
    size, the bought side's tolerance, the made side's class and plan, the interference range, and a finding's
    severity and message."""
    fit = fits.parse_fit(fit_text)
    shaft_key = seat["shaft"]
    hole_key = "b" if shaft_key == "a" else "a"
    shaft, hole = sides[shaft_key], sides[hole_key]
    catalog = [k for k in ("a", "b") if sides[k]["provenance"].get("kind") in ("bought", "mock")]
    # the nominal size: the catalog side's model size (its vendor's number), else the hole's
    if catalog:
        k = catalog[0]
        d = seat["d_shaft"] if k == shaft_key else seat["d_hole"]
    else:
        d = seat["d_hole"]
    d = fits.nominal(d)
    rec: dict[str, Any] = {"joint": joint, "pressed": shaft["instance"], "into": hole["instance"], "d": d,
                           "length": round(seat["length"], 2), "fit": fit_text,
                           "model_interference": round(seat["d_shaft"] - seat["d_hole"], 4)}
    limits: dict[str, tuple[float, float] | None] = {"shaft": None, "hole": None}
    notes: list[str] = []
    made: dict[str, Any] | None = None
    for key, role in ((shaft_key, "shaft"), (hole_key, "hole")):
        side = sides[key]
        prov = side["provenance"]
        surface = "od" if role == "shaft" else "bore"
        if prov.get("kind") in ("bought", "mock"):
            known = fits.bought_tolerance(prov, prov.get("spec"), surface, d)
            if known is None and fit.get(role):
                lo, hi = fits.limits(fit[role], d)
                known = {"lo": lo, "hi": hi, "text": fit[role], "source": "the joint's fit"}
            if known is None:
                notes.append(f"{side['instance']}'s {'OD' if role == 'shaft' else 'bore'} tolerance is not known: "
                             f"give its vendor's number in its spec ({surface}_tolerance) or fit= on the joint")
                continue
            limits[role] = (known["lo"], known["hi"])
            rec["bought"] = {"instance": side["instance"], "surface": surface, "text": known["text"],
                             "lo": known["lo"], "hi": known["hi"], "source": known["source"]}
            continue
        other = sides[hole_key if role == "shaft" else shaft_key]["provenance"]
        cls = fits.advised_class(fit, other, role == "hole")
        if cls is None:
            notes.append(f"no fit for {side['instance']}'s seat: give the joint fit=\"H7/s7\"")
            continue
        lo, hi = fits.limits(cls, d)
        limits[role] = (lo, hi)
        info = side.get("process_info") or {}
        local = _local_axis(seat, side["placement"]) if side.get("placement") is not None else None
        second = next((s for s in info.get("second_ops") or [] if _matches(s, d, local)), None)
        asked = next((t for t in info.get("toleranced") or [] if _matches(t, d, local)), None)
        op = _op(prov, info, d, role == "hole")
        if second is not None and second.get("after"):
            op = second["after"]  # the operation that leaves the second op's stock (a pilot drill, a milled bore)
        maker = prov.get("maker")
        no_ream, ream_with = _ream_stock(prov, d, maker) if op == "tube_id" and second is None else (None, None)
        planned = fits.plan(d, cls, prov.get("process") or "", op, maker,
                            second_op=second and {"kind": second["kind"], "by": second.get("by")},
                            requested=asked and asked["class"], no_ream=no_ream, ream_with=ream_with)
        made = {"instance": side["instance"], "source": side["source"], "role": role, "class": cls,
                "lo": lo, "hi": hi, "plan": planned, "hint": _HINTS.get(prov.get("process") or "", "")}
        if second is not None:
            made["second_op"] = {k: second.get(k) for k in ("kind", "by", "by_name", "class", "feature")}
        rec.setdefault("made", []).append(made)
    if limits["shaft"] and limits["hole"]:
        least, most = fits.interference(limits["hole"], limits["shaft"])
        rec["interference"] = [round(least, 4), round(most, 4)]
    rec["notes"] = notes
    rec["severity"], rec["message"] = _message(rec)
    return rec


def _message(rec: dict[str, Any]) -> tuple[str, str]:
    d = rec["d"]
    def iso(text):  # an ISO 286 class, not a bought part's own tolerance ("ISO 492 Normal")
        try:
            fits.parse_class(text)
            return text
        except (fits.FitError, TypeError):
            return None

    fit = rec.get("fit") or "/".join(c for c in (
        next((m["class"] for m in rec.get("made", []) if m["role"] == "hole"), None)
        or (iso(rec.get("bought", {}).get("text")) if rec.get("bought", {}).get("surface") == "bore" else None),
        next((m["class"] for m in rec.get("made", []) if m["role"] == "shaft"), None)
        or (iso(rec.get("bought", {}).get("text")) if rec.get("bought", {}).get("surface") == "od" else None)) if c)
    rec["fit_text"] = fit or None  # the Process tab's words for the fit
    head = f"{rec['pressed']} presses into {rec['into']}: Ø{d:g}" + (f" {fit}" if fit else "")
    if rec.get("interference"):
        least, most = rec["interference"]
        head += f", {least:.3f}–{most:.3f} mm interference" if least >= 0 else \
            f", {least:+.3f} to {most:+.3f} mm (a transition fit)"
    parts = [head]
    if rec.get("bought"):
        b = rec["bought"]
        source = "" if b["source"] == b["text"] else f", {b['source']}"
        parts.append(f"{b['instance']} {'OD' if b['surface'] == 'od' else 'bore'} {b['text']} "
                     f"({fits.range_text(d, b['lo'], b['hi'])}{source})")
    severity = "info"
    for m in rec.get("made", []):
        p = m["plan"]
        seat = f"{m['instance']}'s seat Ø{d:g} {m['class']} ({fits.range_text(d, m['lo'], m['hi'])})"
        if p["held"]:
            parts.append(f"{seat}: {p['how']}")
        else:
            severity = "warning"
            parts.append(f"{seat} needs {fits.fmt_um(p['band'])}: {p['how']}. Plan: " + "; or ".join(p["plans"]))
            if m.get("second_op") is None and m.get("hint"):
                parts[-1] += f" ({m['hint']} in parts/{m['source']}.py)"
    parts += rec.get("notes") or []
    return severity, ". ".join(parts)


def pressed_sides(asm, joint, sources, placements) -> dict[str, dict[str, Any]] | None:
    """The two sides of a pressed joint for ``analyse``, or None when one is not built or placed."""
    out = {}
    for key in ("a", "b"):
        inst = getattr(joint, key).instance
        if inst not in asm.instances or inst not in placements:
            return None
        src = sources.get(asm.instances[inst].source)
        if src is None or src.shape is None:
            return None
        out[key] = {"instance": inst, "source": asm.instances[inst].source,
                    "provenance": dict((src.item or {}).get("provenance") or {}),
                    "process_info": dict((src.item or {}).get("process_info") or {}),
                    "placement": placements[inst]}
    return out


def is_pressed(joint) -> bool:
    return joint.type == "rigid" and joint.join is not None and joint.join.kind == "pressed" and not joint.error


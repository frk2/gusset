"""The diff of two builds of one part: where material was added or removed, and which features changed.

Runs in the kernel worker (``diff`` op), on BREP files, with OCP only:

- **Regions.** ``after − before`` and ``before − after`` (boolean cuts). Each positive-volume solid is one region
  with its volume, centroid and bounding box, in the part's own coordinates. The boolean tolerance handles
  coincident geometry. There is no size cutoff on the regions the cuts return.
- **Features.** The part's round holes and bosses (full cylinders: a bend or a fillet is not one), matched
  between the two builds by axis and position: a changed diameter, a moved hole, a hole added or removed.
  Equal changes are grouped ("hole Ø3.4 → Ø5.1 ×4").
- **Groups.** What a reviewer sees as one change: a feature change with the regions it sits on, or regions
  of the same size and kind (four equal cut-outs). The report numbers groups, puts a pin on each, and
  matches the agent's notes to them (``match_notes``); a group with no note is *Unexplained*.

``match_notes`` is pure Python, so the app and the tests can run it on a stored diff.
"""

from __future__ import annotations

import math
import re
from pathlib import Path
from typing import Any

DEFAULTS = {"match_distance": 4.0, "same_size": 0.03, "fuzzy": 1e-5, "zoom_spread": 3.0, "zoom_pictures": 3,
            "zoom_fill": 0.65}


def settings() -> dict[str, float]:
    """The diff tolerances (``[diff]`` in data/appearance.toml) over the defaults."""
    try:
        from .processes import data

        return {**DEFAULTS, **(data.load("appearance").get("diff") or {})}
    except Exception:  # noqa: BLE001 - no data: the defaults
        return dict(DEFAULTS)


# ------------------------------------------------------------------ geometry (kernel)
def _solids(shape) -> list:
    from OCP.TopAbs import TopAbs_SOLID
    from OCP.TopExp import TopExp_Explorer

    out = []
    exp = TopExp_Explorer(shape, TopAbs_SOLID)
    while exp.More():
        out.append(exp.Current())
        exp.Next()
    return out


def _volume(shape) -> tuple[float, list[float]]:
    from OCP.BRepGProp import BRepGProp
    from OCP.GProp import GProp_GProps

    props = GProp_GProps()
    BRepGProp.VolumeProperties_s(shape, props)
    c = props.CentreOfMass()
    return props.Mass(), [c.X(), c.Y(), c.Z()]


def _cut(a, b, fuzzy: float):
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut
    from OCP.collections import List_TopoDS_Shape as TopTools_ListOfShape

    op = BRepAlgoAPI_Cut()
    args, tools = TopTools_ListOfShape(), TopTools_ListOfShape()
    args.Append(a)
    tools.Append(b)
    op.SetArguments(args)
    op.SetTools(tools)
    op.SetFuzzyValue(fuzzy)
    op.SetRunParallel(True)
    op.Build()
    if not op.IsDone():
        raise RuntimeError("the boolean cut of the two builds failed")
    return op.Shape()


def _compound(shapes: list):
    from OCP.BRep import BRep_Builder
    from OCP.TopoDS import TopoDS_Compound

    comp = TopoDS_Compound()
    builder = BRep_Builder()
    builder.MakeCompound(comp)
    for s in shapes:
        builder.Add(comp, s)
    return comp


def _r(v: float, n: int = 3) -> float:
    return round(float(v), n)


def regions(before, after, opts: dict[str, float]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """The regions that gained (``added``) or lost (``removed``) material, largest first, and the solids
    of each kind (for drawing)."""
    from .geometry import bbox

    out: list[dict[str, Any]] = []
    solids: dict[str, list] = {"added": [], "removed": []}
    for kind, a, b in (("added", after, before), ("removed", before, after)):
        for s in _solids(_cut(a, b, opts["fuzzy"])):
            vol, centroid = _volume(s)
            if not math.isfinite(vol) or vol <= 0:
                continue
            box = bbox(s)
            solids[kind].append(s)
            out.append({"kind": kind, "volume": vol, "centroid": [_r(v) for v in centroid],
                        "min": box["min"], "max": box["max"], "size": [_r(v) for v in box["size"]]})
    out.sort(key=lambda r: -r["volume"])
    for i, r in enumerate(out, 1):
        r["id"] = f"R{i}"
    return out, solids


def features(shape) -> list[dict[str, Any]]:
    """The part's full cylinders: round holes (material outside) and bosses or pins (inside), each with its
    diameter, axis, centre (``at``, on the axis midway along it) and length. A bend, a fillet or a slot's
    round end is only part of a cylinder, so it is not one."""
    from OCP.BRepAdaptor import BRepAdaptor_Surface
    from OCP.BRepGProp import BRepGProp
    from OCP.BRepTools import BRepTools
    from OCP.GeomAbs import GeomAbs_Cylinder
    from OCP.gp import gp_Pnt, gp_Vec
    from OCP.GProp import GProp_GProps
    from OCP.TopAbs import TopAbs_FACE, TopAbs_REVERSED
    from OCP.TopExp import TopExp_Explorer
    from OCP.TopoDS import TopoDS

    from .geometry import bbox

    groups: dict[tuple, dict[str, Any]] = {}
    exp = TopExp_Explorer(shape, TopAbs_FACE)
    while exp.More():
        face = TopoDS.Face(exp.Current())
        exp.Next()
        surf = BRepAdaptor_Surface(face)
        if surf.GetType() != GeomAbs_Cylinder:
            continue
        cyl = surf.Cylinder()
        radius = cyl.Radius()
        ax = cyl.Axis()
        d = ax.Direction()
        dv = [d.X(), d.Y(), d.Z()]
        k = max(range(3), key=lambda i: abs(dv[i]))
        if dv[k] < 0:
            dv = [-v for v in dv]
        dirv = gp_Vec(*dv)
        loc = ax.Location()
        p = gp_Vec(loc.X(), loc.Y(), loc.Z())
        foot = p.Subtracted(dirv.Multiplied(p.Dot(dirv)))  # the axis line's point nearest the origin
        u0, u1, v0, v1 = BRepTools.UVBounds_s(face)
        props = GProp_GProps()
        BRepGProp.SurfaceProperties_s(face, props)
        area = props.Mass()
        # a hole when the face's outward normal points at the axis
        pnt, d1u, d1v = gp_Pnt(), gp_Vec(), gp_Vec()
        surf.D1((u0 + u1) / 2, (v0 + v1) / 2, pnt, d1u, d1v)
        normal = d1u.Crossed(d1v)
        if face.Orientation() == TopAbs_REVERSED:
            normal.Reverse()
        radial = gp_Vec(pnt.X(), pnt.Y(), pnt.Z()).Subtracted(foot)
        radial = radial.Subtracted(dirv.Multiplied(radial.Dot(dirv)))
        hole = normal.Dot(radial) < 0
        box = bbox(face)
        c = gp_Vec(*[(lo + hi) / 2 for lo, hi in zip(box["min"], box["max"], strict=True)])
        t = c.Subtracted(foot).Dot(dirv)
        key = (round(radius, 2), tuple(round(v, 3) for v in dv), round(foot.X(), 1), round(foot.Y(), 1),
               round(foot.Z(), 1), hole)
        g = groups.setdefault(key, {"span": 0.0, "area": 0.0, "t": 0.0, "radius": radius, "axis": dv,
                                    "foot": [foot.X(), foot.Y(), foot.Z()], "hole": hole})
        g["span"] += abs(u1 - u0)
        g["area"] += area
        g["t"] += t * area
    out = []
    for g in groups.values():
        if g["span"] < 2 * math.pi - 0.02:
            continue  # part of a cylinder: a bend, a fillet, a slot's end
        r = g["radius"]
        t = g["t"] / g["area"] if g["area"] > 0 else 0.0
        at = [g["foot"][i] + t * g["axis"][i] for i in range(3)]
        out.append({"kind": "hole" if g["hole"] else "boss", "d": _r(2 * r), "axis": [_r(v, 4) for v in g["axis"]],
                    "length": _r(g["area"] / (2 * math.pi * r) if r > 0 else 0.0, 2), "at": [_r(v) for v in at]})
    return sorted(out, key=lambda f: (f["kind"], f["d"], f["at"]))


def _parallel(a: list[float], b: list[float]) -> bool:
    return abs(sum(x * y for x, y in zip(a, b, strict=True))) > 0.999


def _same_axis_line(f: dict[str, Any], g: dict[str, Any], tol: float) -> bool:
    if not _parallel(f["axis"], g["axis"]):
        return False
    d = [g["at"][i] - f["at"][i] for i in range(3)]
    along = sum(d[i] * f["axis"][i] for i in range(3))
    off = [d[i] - along * f["axis"][i] for i in range(3)]
    return math.hypot(*off) <= tol


def feature_changes(before: list[dict[str, Any]], after: list[dict[str, Any]], tol: float = 0.05) -> list[dict[str, Any]]:
    """Round features that changed: a diameter, a position, or a feature added or removed; equal changes
    grouped with a count. Each change lists where it is (``at``: one point per feature, after if any)."""
    left_b = list(range(len(before)))
    left_a = list(range(len(after)))
    raw: list[dict[str, Any]] = []
    # 1. the same axis line and kind: unchanged, or a new diameter
    for i in list(left_b):
        f = before[i]
        for j in left_a:
            g = after[j]
            if g["kind"] == f["kind"] and _same_axis_line(f, g, tol):
                if abs(g["d"] - f["d"]) > 0.001:
                    raw.append({"kind": f["kind"], "change": "diameter", "from": f["d"], "to": g["d"], "at": g["at"]})
                left_b.remove(i)
                left_a.remove(j)
                break
    # 2. the same diameter and kind elsewhere: moved (nearest first)
    pairs = sorted((math.dist(before[i]["at"], after[j]["at"]), i, j) for i in left_b for j in left_a
                    if before[i]["kind"] == after[j]["kind"] and abs(before[i]["d"] - after[j]["d"]) <= 0.001
                    and _parallel(before[i]["axis"], after[j]["axis"]))
    for dist, i, j in pairs:
        if i in left_b and j in left_a:
            raw.append({"kind": before[i]["kind"], "change": "moved", "from": before[i]["d"], "to": after[j]["d"],
                        "at": after[j]["at"], "was": before[i]["at"], "by": _r(dist, 2)})
            left_b.remove(i)
            left_a.remove(j)
    for j in left_a:
        raw.append({"kind": after[j]["kind"], "change": "added", "from": None, "to": after[j]["d"], "at": after[j]["at"]})
    for i in left_b:
        raw.append({"kind": before[i]["kind"], "change": "removed", "from": before[i]["d"], "to": None,
                    "at": before[i]["at"]})
    grouped: dict[tuple, dict[str, Any]] = {}
    for c in raw:
        key = (c["kind"], c["change"], c["from"], c["to"], c.get("by"))
        g = grouped.setdefault(key, {k: v for k, v in c.items() if k not in ("at", "was")}
                               | {"at": [], "was": [], "count": 0})
        g["at"].append(c["at"])
        if c.get("was"):
            g["was"].append(c["was"])
        g["count"] += 1
    out = list(grouped.values())
    for c in out:
        if not c["was"]:
            del c["was"]
        c["text"] = feature_text(c)
    return out


def _mm(v: float | None) -> str:
    return "–" if v is None else f"{v:.2f}".rstrip("0").rstrip(".")


def feature_text(c: dict[str, Any]) -> str:
    noun = c["kind"]
    n = f" ×{c['count']}" if c.get("count", 1) > 1 else ""
    if c["change"] == "diameter":
        return f"{noun} Ø{_mm(c['from'])} → Ø{_mm(c['to'])}{n}"
    if c["change"] == "moved":
        return f"{noun} Ø{_mm(c['to'])} moved {_mm(c.get('by'))} mm{n}"
    if c["change"] == "added":
        return f"new {noun} Ø{_mm(c['to'])}{n}"
    return f"{noun} Ø{_mm(c['from'])} removed{n}"


# ------------------------------------------------------------------ grouping (pure)
def _near_box(p: list[float], r: dict[str, Any], margin: float) -> float:
    """Distance from a point to a region's bounding box (0 inside), less ``margin``."""
    d = [max(r["min"][i] - p[i], 0.0, p[i] - r["max"][i]) for i in range(3)]
    return max(0.0, math.hypot(*d) - margin)


def group_changes(regs: list[dict[str, Any]], feats: list[dict[str, Any]], opts: dict[str, float] | None = None
                  ) -> list[dict[str, Any]]:
    """One group per change a reviewer sees: each feature change with the regions it sits on, then the
    remaining regions, equal ones (kind, volume and size within ``same_size``) together."""
    opts = opts or DEFAULTS
    groups: list[dict[str, Any]] = []
    used: set[str] = set()
    for c in feats:
        mine = []
        for p in c["at"] + c.get("was", []):
            for r in regs:
                if r["id"] not in used and r["id"] not in mine and _near_box(p, r, 0.5) == 0.0:
                    mine.append(r["id"])
        used.update(mine)
        groups.append({"text": c["text"], "feature": c, "regions": mine, "points": list(c["at"])})
    rest = [r for r in regs if r["id"] not in used]
    tol = opts.get("same_size", DEFAULTS["same_size"])
    for r in rest:
        for g in groups:
            if g.get("feature") is None and g["kind"] == r["kind"] and _similar(g["first"], r, tol):
                g["regions"].append(r["id"])
                g["points"].append(r["centroid"])
                g["count"] += 1
                break
        else:
            groups.append({"kind": r["kind"], "first": r, "regions": [r["id"]], "points": [r["centroid"]], "count": 1})
    by_id = {r["id"]: r for r in regs}
    for g in groups:
        if g.get("feature") is None:
            vol = sum(by_id[i]["volume"] for i in g["regions"])
            sign = "+" if g["kind"] == "added" else "−"
            n = f" in {g['count']} places" if g["count"] > 1 else ""
            g["text"] = f"{sign}{_vol(vol)} {'added' if g['kind'] == 'added' else 'removed'}{n}"
            g.pop("first", None)
            g.pop("count", None)
        else:
            kinds = {by_id[i]["kind"] for i in g["regions"]}
            g["kind"] = kinds.pop() if len(kinds) == 1 else ("mixed" if kinds else "feature")
        g["volume"] = sum(by_id[i]["volume"] for i in g["regions"])
    for i, g in enumerate(groups, 1):
        g["id"] = f"G{i}"
    return groups


def _similar(a: dict[str, Any], b: dict[str, Any], tol: float) -> bool:
    if abs(a["volume"] - b["volume"]) > tol * max(a["volume"], b["volume"]):
        return False
    sa, sb = sorted(a["size"]), sorted(b["size"])
    return all(abs(x - y) <= tol * max(x, y, 1e-6) + 0.01 for x, y in zip(sa, sb, strict=True))


def _vol(v: float) -> str:
    if v >= 1000:
        return f"{v / 1000:.2f}".rstrip("0").rstrip(".") + " cm³"
    if 0 < v < 0.1:
        return f"{v:.2g} mm³"
    return f"{v:.1f}".rstrip("0").rstrip(".") + " mm³"


def _bounds(regs: list[dict[str, Any]]) -> tuple[list[float], list[float]]:
    return ([min(r["min"][i] for r in regs) for i in range(3)], [max(r["max"][i] for r in regs) for i in range(3)])


def _spread(regs: list[dict[str, Any]], tol: float) -> bool:
    """True when the regions are too far apart to show together: their joint box is more than ``tol`` times
    the largest region's diagonal."""
    lo, hi = _bounds(regs)
    biggest = max(math.dist(r["min"], r["max"]) for r in regs)
    return math.dist(lo, hi) > tol * max(biggest, 1e-6)


def focus(diff: dict[str, Any], groups: list[dict[str, Any]] | None = None, opts: dict[str, float] | None = None
          ) -> dict[str, Any]:
    """Where an option card's zoomed pictures look, so each change fills the picture: ``{"views": [{min, max,
    pins, places}], "more": n}``. Changes close together share a view; a group whose equal regions are far apart
    ("in 4 places") is shown by its largest one (``places``: how many it stands for). At most ``zoom_pictures``
    views, largest change first; ``more`` counts the changes left out. ``pins``: the groups each view shows (their
    ``pin``, or their 1-based number)."""
    opts = {**DEFAULTS, **(opts or {})}
    tol = float(opts["zoom_spread"])
    by_id = {r["id"]: r for r in diff.get("regions", [])}
    items = []
    for i, g in enumerate(diff.get("groups", []) if groups is None else groups, 1):
        mine = [by_id[r] for r in g.get("regions", []) if r in by_id]
        if not mine:
            continue
        shown = [max(mine, key=lambda r: r["volume"])] if _spread(mine, tol) else mine
        items.append({"regions": shown, "pins": [g.get("pin", i)], "places": len(mine) if len(shown) < len(mine)
                      else None, "volume": sum(r["volume"] for r in mine)})
    views: list[dict[str, Any]] = []
    for it in sorted(items, key=lambda it: -it["volume"]):
        for v in views:
            if not _spread(v["regions"] + it["regions"], tol):
                v["regions"] += it["regions"]
                v["pins"] += it["pins"]
                v["places"] = v["places"] or it["places"]
                break
        else:
            views.append(it)
    keep = views[:max(1, int(opts["zoom_pictures"]))]
    out = []
    for v in keep:
        lo, hi = _bounds(v["regions"])
        out.append({"min": lo, "max": hi, "pins": sorted(v["pins"]), "places": v["places"]})
    return {"views": out, "more": sum(len(v["pins"]) for v in views[len(keep):])}


# ------------------------------------------------------------------ the kernel op
def diff_breps(before: str | None, after: str | None, out_dir: str | None = None, prefix: str = "") -> dict[str, Any]:
    """Diff two BREP files of one part (either may be None: a new or a deleted part). Writes the added and
    removed solids as BREPs in ``out_dir`` (``<prefix>added.brep``, ``<prefix>removed.brep``)."""
    from .geometry import read_brep, write_brep

    opts = settings()
    b = read_brep(before) if before else None
    a = read_brep(after) if after else None
    out: dict[str, Any] = {"regions": [], "features": [], "groups": [], "added": None, "removed": None}
    if b is None and a is None:
        return out
    if b is None or a is None:
        shape = a if a is not None else b
        vol, centroid = _volume(shape)
        from .geometry import bbox

        box = bbox(shape)
        kind = "added" if a is not None else "removed"
        regs = [{"id": "R1", "kind": kind, "volume": vol, "centroid": [_r(v) for v in centroid],
                 "min": box["min"], "max": box["max"], "size": box["size"]}]
        out["regions"] = regs
        out["groups"] = [{"id": "G1", "kind": kind, "regions": ["R1"], "points": [regs[0]["centroid"]],
                          "volume": regs[0]["volume"], "text": "new part" if a is not None else "part removed",
                          "whole": True}]
        if out_dir:
            out[kind] = str(write_brep(shape, Path(out_dir) / f"{prefix}{kind}.brep"))
        return out
    regs, solids = regions(b, a, opts)
    fb, fa = features(b), features(a)
    feats = feature_changes(fb, fa)
    out["regions"], out["features"] = regs, feats
    out["groups"] = group_changes(regs, feats, opts)
    if out_dir:
        for kind in ("added", "removed"):
            if solids[kind]:
                out[kind] = str(write_brep(_compound(solids[kind]), Path(out_dir) / f"{prefix}{kind}.brep"))
    return out


def face_points(brep: str, faces: list[int]) -> dict[str, list[float]]:
    """The centre of each numbered face of a BREP (1-based, TopExp order), part coordinates."""
    from OCP.BRepGProp import BRepGProp
    from OCP.GProp import GProp_GProps
    from OCP.TopAbs import TopAbs_FACE

    from .geometry import indexed_map, read_brep

    m = indexed_map(read_brep(brep), TopAbs_FACE)
    out = {}
    for i in faces:
        if 1 <= int(i) <= m.Extent():
            props = GProp_GProps()
            BRepGProp.SurfaceProperties_s(m.FindKey(int(i)), props)
            c = props.CentreOfMass()
            out[str(int(i))] = [_r(c.X()), _r(c.Y()), _r(c.Z())]
    return out


# ------------------------------------------------------------------ notes against the diff (pure)
_NUM = re.compile(r"(\d+(?:[.,]\d+)?)")


def _where_point(where: Any, faces: dict[str, list[float]]) -> list[float] | None:
    """A note's ``where``: a point [x, y, z] in the part's coordinates, a face ("face/12", {"index": 12}), or
    a selection reference with a point."""
    if isinstance(where, (list, tuple)) and len(where) == 3 and all(isinstance(v, (int, float)) for v in where):
        return [float(v) for v in where]
    if isinstance(where, dict):
        if isinstance(where.get("point"), (list, tuple)) and len(where["point"]) == 3:
            return [float(v) for v in where["point"]]
        if where.get("index") is not None and str(int(where["index"])) in faces:
            return faces[str(int(where["index"]))]
    if isinstance(where, str):
        m = re.search(r"face/(\d+)", where)
        if m and m.group(1) in faces:
            return faces[m.group(1)]
    return None


def where_faces(where: Any) -> list[int]:
    """The face numbers a note's ``where`` names (to look up their centres)."""
    if isinstance(where, dict) and where.get("index") is not None and where.get("topology", "face") == "face":
        try:
            return [int(where["index"])]
        except (TypeError, ValueError):
            return []
    if isinstance(where, str):
        return [int(m) for m in re.findall(r"face/(\d+)", where)]
    return []


def _numbers(text: str) -> set[float]:
    return {round(float(m.replace(",", ".")), 2) for m in _NUM.findall(text or "")}


def match_notes(groups: list[dict[str, Any]], regs: list[dict[str, Any]], notes: list[dict[str, Any]],
                faces: dict[str, list[float]] | None = None, distance: float | None = None) -> dict[str, Any]:
    """Match a part's notes to its change groups. A note with ``where`` takes the group nearest that point;
    a note naming a changed feature's sizes ("Ø8.5 → Ø10.5") takes that feature's group; any other note takes
    the largest group left. Returns ``{"notes": [group id or None per note], "unexplained": [group ids],
    "no_change": [note indexes]}`` (``no_change``: a located note with no change near it), and the resolved
    part-coordinate ``points`` for the notes; ``also``: {group id: note index} for a feature no note took that a
    note naming its sizes explains along with its own group."""
    faces = faces or {}
    distance = DEFAULTS["match_distance"] if distance is None else distance
    by_id = {r["id"]: r for r in regs}
    taken: set[str] = set()
    result: list[str | None] = [None] * len(notes)
    no_change: list[int] = []

    def feature_distance(g: dict[str, Any], p: list[float]) -> float:
        ds = [math.dist(p, q) for q in (g.get("feature") or {}).get("at") or []]
        return min(ds) if ds else math.inf

    def group_distance(g: dict[str, Any], p: list[float]) -> float:
        ds = [_near_box(p, by_id[i], 0.0) for i in g["regions"] if i in by_id]
        ds += [math.dist(p, q) for q in g.get("points", [])]
        return min(ds + [feature_distance(g, p)])

    # 1. located notes: the nearest group; between groups the point is in or as near (a hole filled in where a new
    # hole's material went), the one whose feature sits nearest
    points = [_where_point(note.get("where"), faces) for note in notes]
    for n, p in enumerate(points):
        if p is None:
            continue
        best = min(groups, key=lambda g: (group_distance(g, p), feature_distance(g, p)), default=None)
        if best is not None and group_distance(best, p) <= distance:
            result[n] = best["id"]
            taken.add(best["id"])
        else:
            no_change.append(n)
    # 2. notes that name a feature's sizes
    nums = [_numbers(" ".join(str(note.get(k) or "") for k in ("what", "why"))) for note in notes]

    def sizes(g: dict[str, Any]) -> set[float]:
        f = g.get("feature") or {}
        return {round(v, 2) for v in (f.get("from"), f.get("to"), f.get("by")) if v is not None}

    for n, _note in enumerate(notes):
        if result[n] is not None or n in no_change:
            continue
        best, score = None, 0
        for g in groups:
            if g["id"] in taken:
                continue
            hit = len(sizes(g) & nums[n])
            if hit > score:
                best, score = g, hit
        if best is not None:
            result[n] = best["id"]
            taken.add(best["id"])
    # 3. the rest: the largest group left
    for n, _note in enumerate(notes):
        if result[n] is not None or n in no_change:
            continue
        left = [g for g in groups if g["id"] not in taken]
        if not left:
            break
        best = max(left, key=lambda g: g.get("volume", 0.0))
        result[n] = best["id"]
        taken.add(best["id"])
    # 4. a feature no note took, named by a note that took another ("Ø8.5 hole removed for the Ø22.5 pilot"): that
    # note explains it too
    also: dict[str, int] = {}
    for g in groups:
        if g["id"] in taken or not sizes(g):
            continue
        hits = [(len(sizes(g) & nums[n]), -n) for n in range(len(notes)) if result[n] is not None]
        if hits and max(hits)[0] > 0:
            also[g["id"]] = -max(hits)[1]
    unexplained = [g["id"] for g in groups if g["id"] not in taken and g["id"] not in also]
    return {"notes": result, "unexplained": unexplained, "no_change": no_change, "points": points, "also": also}


def compact(diff: dict[str, Any]) -> dict[str, Any]:
    """A diff as an agent tool returns it: the changes a reviewer would see (numbered), the changed round
    features and the regions' count and volumes."""
    added = sum(r["volume"] for r in diff.get("regions", []) if r["kind"] == "added")
    removed = sum(r["volume"] for r in diff.get("regions", []) if r["kind"] == "removed")
    return {"changes": [{"n": i, "change": g["text"], "kind": g.get("kind"), "volume_mm3": g.get("volume"),
                         "at": (g.get("points") or [None])[0]} for i, g in enumerate(diff.get("groups", []), 1)],
            "features": [{k: f[k] for k in ("text", "kind", "change", "from", "to", "count", "at") if k in f}
                         for f in diff.get("features", [])],
            "added_mm3": added, "removed_mm3": removed, "regions": len(diff.get("regions", [])),
            "note": "points are in the part's own coordinates (mm); no changes means the two builds are the same shape"}

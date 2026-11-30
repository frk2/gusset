"""Bridge part templates: a typical bridge is a few parameters, not geometry from scratch.

Each template writes an ordinary part file (``PART = made(...)``, the process builder,
``result``) in *bridge coordinates*: the origin on the support face under the supported
attachment, z out of that face, so the supported attachment is at height ``gap``. The part
file goes through the same builder and DFM as any other part. A template also says where its
screws go (``holes``, bridge coordinates on the support face): the bridge adds the matching
features to a made support (PEM nuts in sheet metal, tapped holes in a machined part) and the
screws from the library.

Templates (``TEMPLATES``):

* ``sheet_z_bracket``: a sheet metal Z: a foot screwed to the support, a web, and a top flange
  the supported component sits on (a bearing over a hole that clears its inner ring).
* ``machined_block``: a machined column on a foot with a bored seat (a pillow block standing up).
* ``printed_tower``: a printed round tower on a foot with a seat pocket, printed upright, no supports.
* ``tube_strut``: a round tube welded square between two faces of made metal parts.

``applicable(ctx)`` says which templates fit a bridge context and with what defaults;
``draft(name, ctx, params)`` writes one.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any

from ..assembly import pose
from ..processes import data
from .context import BridgeError, box_in, overlap

SIDES = {"+x": (1.0, 0.0), "-x": (-1.0, 0.0), "+y": (0.0, 1.0), "-y": (0.0, -1.0)}
OPPOSITE = {"+x": "-x", "-x": "+x", "+y": "-y", "-y": "+y"}


@dataclass
class Draft:
    template: str
    name: str
    process: str
    material: str
    description: str
    code: str
    holes: list[dict[str, Any]] = field(default_factory=list)  # screws: {"at": (x, y), "size": "M4"}
    params: dict[str, Any] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)
    joining: str = "screws"  # screws | weld | seat


def _g(v: float) -> str:
    r = round(float(v), 3)
    return str(int(r)) if r == int(r) else f"{r:g}"


def _pt(p) -> str:
    return "(" + ", ".join(_g(v) for v in p) + ")"


def _pts(ps) -> str:
    return "[" + ", ".join(_pt(p) for p in ps) + "]"


def _q(s: str) -> str:
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'


# ------------------------------------------------------------------ the context


class Plan:
    """What a template needs from the context: the bridge frame, the gap, the supported
    attachment and the keep-out boxes, all in bridge coordinates."""

    def __init__(self, ctx: dict[str, Any], supported: str | None = None):
        comps = {c["component"]: c for c in ctx["components"]}
        self.ctx = ctx
        self.support = comps[ctx["support"]]
        name = supported or ctx["supported"][0]
        if name not in ctx["supported"]:
            raise BridgeError(f"{name} is not a supported component of this bridge")
        self.target = comps[name]
        self.pair = next(p for p in ctx["pairs"] if p["to"] == name)
        if self.support["kind"] != "plane" or "bridge_frame_trsf" not in self.pair:
            raise BridgeError(f"the templates need a planar face on {self.support['component']} to stand on; "
                              "select that face (or write the part yourself)")
        self.T = pose.from_list(self.pair["bridge_frame_trsf"])
        self.T_inv = self.T.Inverted()
        self.gap = float(self.pair["gap"])
        if self.gap <= 0:
            raise BridgeError(f"the selected face of {self.support['component']} faces away from "
                              f"{self.target['component']} ({self.gap:g} mm along its normal); select the face toward it, "
                              "or the whole body")
        self.keepout = [box_in(self.T_inv, k["box"]) for k in ctx["keepout"] if not k["bridged"]]
        self.keepout_names = [k["component"] for k in ctx["keepout"] if not k["bridged"]]
        sup_box = next((k["box"] for k in ctx["keepout"] if k["component"] == self.support["component"]), None)
        self.support_box = box_in(self.T_inv, sup_box) if sup_box else None
        self.clear = float(data.bridge_data()["clearance"]["keepout"])
        axis_angle = self.pair.get("axis_angle_to_normal")
        self.seat_upright = self.target["kind"] in ("seat", "axis") and axis_angle is not None and axis_angle < 3.0
        self.pad_down = (self.target["kind"] == "plane"
                         and sum(a * b for a, b in zip(self.target["frame_world"]["z"],
                                                       self.support["frame_world"]["z"], strict=True)) < -0.99)

    def material(self, process: str, params: dict[str, Any]) -> str:
        return params.get("material") or self.ctx["materials"].get(process) or data.bridge_data()["materials"][process]

    def maker(self, process: str, params: dict[str, Any], material: str, **kw: Any) -> str:
        """Who makes the bridge part: the variant's ``maker`` param, else the project's default for the
        process, else the first maker that makes it in this material (see makers.compare)."""
        if params.get("maker"):
            return str(params["maker"])
        from ..makers.compare import default_maker

        return default_maker(process, material, self.ctx.get("makers") or project_makers(), **kw) or "homegrown"

    def score(self, boxes: list[list[list[float]]]) -> float:
        """How badly a footprint collides with the keep-out and hangs off the support face."""
        hit = sum(overlap(b, k, self.clear) for b in boxes for k in self.keepout)
        off = 0.0
        if self.support_box is not None:
            (sx0, sy0, _), (sx1, sy1, _) = self.support_box
            for (x0, y0, _), (x1, y1, _) in boxes:
                off += max(0, sx0 - x0) + max(0, x1 - sx1) + max(0, sy0 - y0) + max(0, y1 - sy1)
        return hit + 1000.0 * off

    def colliders(self, boxes) -> list[str]:
        return sorted({n for b in boxes for k, n in zip(self.keepout, self.keepout_names, strict=True)
                       if overlap(b, k, self.clear) > 0})


def project_makers() -> dict[str, Any]:
    """The open project's [makers] settings (``{}`` when there is none or it is invalid)."""
    root = data.project_root()
    if root is None:
        return {}
    from ..project import ProjectError, load_project

    try:
        return dict(load_project(root).makers)
    except (ProjectError, OSError, ValueError):
        return {}


def _sheet_gauge(material: str, target: float) -> float:
    rows = []
    for m in data.find_materials(material, "sheet_metal")[:1]:
        rows = [r for r in m["sheet"] if r.get("bend") and r.get("radius")]
    if not rows:
        return target
    return min(rows, key=lambda r: (abs(r["t"] - target), -r["t"]))["t"]


def _screw(size: str) -> dict[str, Any]:
    table = data.bridge_data()["screws"]["size"]
    if size not in table:
        raise BridgeError(f"screw size {size!r}: use one of {', '.join(table)}")
    return dict(table[size])


def _seat_dims(plan: Plan) -> dict[str, float]:
    t = plan.target
    d = float(t.get("diameter") or 0.0)
    if not d:
        raise BridgeError(f"{t['component']} has no diameter to seat")
    inner = t.get("inner_ring_diameter")
    relief = (inner + 2.0) if inner else (float(t.get("bore") or d * 0.5) + 6.0)
    return {"d": d, "r": d / 2, "relief": math.ceil(relief * 2) / 2, "height": float(t.get("height") or 8.0)}


def _header(process_code: str, description: str, template: str, plan: Plan) -> str:
    return (f'"""{description}.\n\nBridge part ({template}): holds {plan.target["component"]} on '
            f'{plan.support["component"]}. Bridge coordinates: z = 0 on {plan.support["component"]}\'s face, '
            f'{plan.target["component"]} at z = {_g(plan.gap)}."""\n\n'
            f"from build123d import *\nfrom gusset import {process_code.split('(')[0]}, made\n\n")


# ----------------------------------------------------------------- templates


def sheet_z_bracket(plan: Plan, p: dict[str, Any]) -> Draft:
    if not (plan.seat_upright or plan.pad_down):
        raise BridgeError("sheet_z_bracket carries a component that sits on top of its upper flange: a bearing or "
                          "round part whose axis is square to the support face, or a face that faces down")
    mat = plan.material("sheet_metal", p)
    t = float(p.get("thickness") or _sheet_gauge(mat, 2.0))
    lim = data.sheet_limits(mat, t)
    r = float(lim["min_radius"])
    screw = p.get("screw", "M4")
    sc = _screw(screw)
    if plan.seat_upright:
        seat = _seat_dims(plan)
        rad, hole = seat["r"], float(p.get("seat_hole") or seat["relief"])
        if hole >= 2 * rad - 2:
            raise BridgeError(f"seat_hole {hole:g} mm leaves no flange under the Ø{2 * rad:g} seat")
    else:
        rad, hole = 15.0, 0.0
    width = float(p.get("width") or max(2 * rad + 8, 30.0))
    foot = float(p.get("foot") or math.ceil(max(24.0, sc["clearance"] * 2 + 2.5 * t + r + t + 8) * 2) / 2)
    web_off = float(p.get("web_offset") or max(rad + 3.0, hole / 2 + 2.5 * t + r + t + 1.0))
    web_off = math.ceil(web_off * 2) / 2
    top_len = web_off + t + rad + 4.0
    H = plan.gap
    if H < 4 * t + r + 8:
        raise BridgeError(f"the gap {H:g} mm is too short for a Z-bracket")

    def footprint(side: str):
        ux, uy = SIDES[side]
        a, b = web_off - t, web_off + foot
        if ux:
            xs = sorted((ux * a, ux * b))
            ys = (-width / 2, width / 2)
        else:
            xs = (-width / 2, width / 2)
            ys = sorted((uy * a, uy * b))
        return [[[xs[0], ys[0], 0.0], [xs[1], ys[1], H]]]

    side = p.get("side")
    if side is None:
        side = min(SIDES, key=lambda s: (plan.score(footprint(s)), list(SIDES).index(s)))
    if side not in SIDES:
        raise BridgeError(f"side must be one of {', '.join(SIDES)}")
    ux, uy = SIDES[side]
    cx, cy = ux * (web_off + foot / 2), uy * (web_off + foot / 2)
    rect = f"Rectangle({_g(foot)}, {_g(width)})" if ux else f"Rectangle({_g(width)}, {_g(foot)})"
    hx = math.ceil((web_off + foot * 0.6) * 2) / 2
    if ux:
        holes = [(ux * hx, -width / 4), (ux * hx, width / 4)]
    else:
        holes = [(-width / 4, uy * hx), (width / 4, uy * hx)]
    desc = f"Sheet metal Z-bracket, {_g(t)} mm {mat}, 2 bends"
    proc = f'SheetMetal(material={_q(mat)}, thickness={_g(t)})'
    by = plan.maker("sheet_metal", p, mat, thickness=t)
    code = _header(proc, desc, "sheet_z_bracket", plan)
    code += (f"PART = made(by={_q(by)}, process={proc}, description={_q(desc)})\n\n"
             f"FOOT, WEB, TOP, WIDTH = {_g(foot)}, {_g(H)}, {_g(top_len)}, {_g(width)}  # outside dimensions\n\n"
             "sm = PART.builder()\n"
             f"foot = sm.base_flange(Pos({_g(cx)}, {_g(cy)}) * {rect})  # on the support, z = 0 .. t\n"
             f"web = sm.edge_flange(foot, {_q(OPPOSITE[side])}, length=WEB)  # up to the seat\n"
             "top = sm.edge_flange(web, \"end\", length=TOP, direction=\"down\")  # back over the axis: a Z\n")
    if hole:
        code += f"sm.hole({_g(hole)}, at=(0, {_g(web_off + t)}), on=top)  # clears the inner ring and the shaft\n"
    code += (f"sm.hole({_g(sc['clearance'])}, at={_pts(holes)}, on=foot)  # {screw} clearance\n\n"
             "result = sm.part()\n")
    notes = [f"web on the {side} side of the axis"]
    hits = plan.colliders(footprint(side))
    if hits:
        notes.append(f"the footprint still meets the keep-out of {', '.join(hits)}")
    return Draft("sheet_z_bracket", p.get("name", ""), "sheet_metal", mat, desc, code,
                 holes=[{"at": h, "size": screw} for h in holes],
                 params={"material": mat, "thickness": t, "width": width, "foot": foot, "web_offset": web_off,
                         "side": side, "screw": screw, "seat_hole": hole}, notes=notes)


def machined_block(plan: Plan, p: dict[str, Any]) -> Draft:
    if not (plan.seat_upright or plan.pad_down):
        raise BridgeError("machined_block seats a round component whose axis is square to the support face, or "
                          "carries a face that faces down")
    mat = plan.material("machined", p)
    screw = p.get("screw", "M4")
    sc = _screw(screw)
    tool = float(p.get("tool") or 16)
    wall = float(p.get("wall") or 3.5)
    H = plan.gap
    if plan.seat_upright:
        seat = _seat_dims(plan)
        depth = float(p.get("seat_depth") or min(6.0, round(seat["height"] * 0.75, 1)))
        a = float(p.get("column") or math.ceil((seat["d"] + 2 * wall) / 2) * 2)
        if a < seat["d"] + 2 * 1.5:
            raise BridgeError(f"column {a:g} mm leaves less than 1.5 mm of wall around the Ø{seat['d']:g} seat")
    else:
        seat, depth, a = None, 0.0, float(p.get("column") or 30)
    foot_t = float(p.get("foot_thickness") or 8)
    height = H + depth
    off = a / 2 + sc["head_diameter"] / 2 + 1.5
    length = 2 * (off + 2 * sc["clearance"])

    def footprint(axis: str):
        if axis == "x":
            return [[[-length / 2, -a / 2, 0], [length / 2, a / 2, foot_t]], [[-a / 2, -a / 2, 0], [a / 2, a / 2, height]]]
        return [[[-a / 2, -length / 2, 0], [a / 2, length / 2, foot_t]], [[-a / 2, -a / 2, 0], [a / 2, a / 2, height]]]

    axis = p.get("foot_axis")
    if axis is None:
        axis = min(("x", "y"), key=lambda s: (plan.score(footprint(s)), s))
    stock = (length, a, height) if axis == "x" else (a, length, height)
    holes = [(-off, 0.0), (off, 0.0)] if axis == "x" else [(0.0, -off), (0.0, off)]
    desc = "Machined 6061 block, bored seat" if mat == "6061-T6" else f"Machined {mat} block, bored seat"
    proc = f'Machined(material={_q(mat)}, stock={_pt(stock)}, axes=3, min_tool_diameter={_g(tool)})'
    by = plan.maker("machined", p, mat)
    code = _header(proc, desc, "machined_block", plan)
    code += (f"PART = made(by={_q(by)}, process={proc}, description={_q(desc)})\n\n"
             "m = PART.builder()\n"
             "m.stock()  # centred on X/Y, bottom on the support (z = 0)\n"
             "top = m.setup(\"top\", \"+Z\")\n"
             f"top.profile(Rectangle({_g(a)}, {_g(a)}), depth={_g(height - foot_t)})  # the column on a "
             f"{_g(foot_t)} mm foot\n")
    if seat:
        code += (f"top.bore({_g(seat['d'])}, depth={_g(depth)})  # the seat, {_g(depth)} deep\n"
                 f"top.drill({_g(seat['relief'])}, through=True)  # clears the inner ring and the shaft\n")
    code += ("bottom = m.setup(\"bottom\", \"-Z\")  # the foot's screw holes from below: only the foot is drilled\n"
             f"bottom.drill({_g(sc['clearance'])}, depth={_g(foot_t + 1)}, at={_pts(holes)})  # {screw} clearance\n\n"
             "result = m.part()\n")
    notes = [f"foot along {axis}"]
    hits = plan.colliders(footprint(axis))
    if hits:
        notes.append(f"the footprint still meets the keep-out of {', '.join(hits)}")
    return Draft("machined_block", p.get("name", ""), "machined", mat, desc, code,
                 holes=[{"at": h, "size": screw} for h in holes],
                 params={"material": mat, "column": a, "wall": wall, "seat_depth": depth, "foot_thickness": foot_t,
                         "foot_axis": axis, "tool": tool, "screw": screw}, notes=notes)


def printed_tower(plan: Plan, p: dict[str, Any]) -> Draft:
    if not (plan.seat_upright or plan.pad_down):
        raise BridgeError("printed_tower seats a round component whose axis is square to the support face, or "
                          "carries a face that faces down")
    mat = plan.material("printed", p)
    screw = p.get("screw", "M4")
    sc = _screw(screw)
    wall = float(p.get("wall") or 4.0)
    infill = float(p.get("infill") or 0.4)
    H = plan.gap
    if plan.seat_upright:
        seat = _seat_dims(plan)
        depth = float(p.get("seat_depth") or min(6.0, round(seat["height"] * 0.75, 1)))
        od = float(p.get("od") or seat["d"] + 2 * wall)
        if od < seat["d"] + 2 * 2.0:
            raise BridgeError(f"od {od:g} mm leaves less than 2 mm of printed wall around the Ø{seat['d']:g} seat")
    else:
        seat, depth, od = None, 0.0, float(p.get("column") or 30)
    foot_t = float(p.get("foot_thickness") or 6)
    height = H + depth
    off = od / 2 + sc["head_diameter"] / 2 + 1.5
    length = 2 * (off + 2 * sc["clearance"])
    width = od

    def footprint(axis: str):
        if axis == "x":
            return [[[-length / 2, -width / 2, 0], [length / 2, width / 2, foot_t]],
                    [[-od / 2, -od / 2, 0], [od / 2, od / 2, height]]]
        return [[[-width / 2, -length / 2, 0], [width / 2, length / 2, foot_t]],
                [[-od / 2, -od / 2, 0], [od / 2, od / 2, height]]]

    axis = p.get("foot_axis")
    if axis is None:
        axis = min(("x", "y"), key=lambda s: (plan.score(footprint(s)), s))
    holes = [(-off, 0.0), (off, 0.0)] if axis == "x" else [(0.0, -off), (0.0, off)]
    box = f"Box({_g(length)}, {_g(width)}, {_g(foot_t)}" if axis == "x" else f"Box({_g(width)}, {_g(length)}, {_g(foot_t)}"
    desc = f"Printed {mat} tower, no supports"
    proc = f'Printed(material={_q(mat)}, technology="FDM", infill={_g(infill)})'
    by = plan.maker("printed", p, mat, technology="FDM")
    code = _header(proc, desc, "printed_tower", plan)
    code += (f"PART = made(by={_q(by)}, process={proc}, description={_q(desc)})\n\n"
             "BOTTOM = (Align.CENTER, Align.CENTER, Align.MIN)\n"
             "with BuildPart() as body:\n"
             f"    {box}, align=BOTTOM)  # the foot\n"
             f"    Cylinder({_g(od / 2)}, {_g(height)}, align=BOTTOM)  # the tower\n")
    if seat:
        code += (f"    with Locations((0, 0, {_g(height - depth)})):\n"
                 f"        Cylinder({_g(seat['r'])}, {_g(depth)}, align=BOTTOM, mode=Mode.SUBTRACT)  # the seat\n"
                 f"    Cylinder({_g(seat['relief'] / 2)}, {_g(height)}, align=BOTTOM, mode=Mode.SUBTRACT)"
                 "  # clears the inner ring and the shaft\n")
    code += (f"    with Locations(*{_pts(holes)}):\n"
             f"        Cylinder({_g(sc['clearance'] / 2)}, {_g(foot_t)}, align=BOTTOM, mode=Mode.SUBTRACT)  # {screw}\n\n"
             "p = PART.builder()\np.solid(body.part)\np.orient(\"+Z\")  # printed upright: no overhangs\n"
             "p.settings(supports=False)\n\nresult = p.part()\n")
    notes = [f"foot along {axis}", f"{infill:g} infill"]
    hits = plan.colliders(footprint(axis))
    if hits:
        notes.append(f"the footprint still meets the keep-out of {', '.join(hits)}")
    return Draft("printed_tower", p.get("name", ""), "printed", mat, desc, code,
                 holes=[{"at": h, "size": screw} for h in holes],
                 params={"material": mat, "od": od, "wall": wall, "seat_depth": depth, "foot_thickness": foot_t, "foot_axis": axis,
                         "infill": infill, "screw": screw}, notes=notes)


WELDABLE = ("aluminum", "steel", "stainless")


def tube_strut(plan: Plan, p: dict[str, Any]) -> Draft:
    if not plan.pad_down:
        raise BridgeError("tube_strut welds a tube square between two parallel faces facing each other")
    for c in (plan.support, plan.target):
        if c["kind_of_part"] != "made":
            raise BridgeError(f"tube_strut welds to made metal parts; {c['component']} is bought (never changed or "
                              "welded); use a clamp or seat instead")
    mat = plan.material("tube", p)
    fam = data.family(mat)
    if fam not in WELDABLE:
        raise BridgeError(f"tube_strut needs a weldable metal tube, not {mat}")
    size = float(p.get("size") or 25.4)
    stock = None
    for m in data.find_materials(mat, "tube")[:1]:
        rows = [r for r in m["tube"] if r["shape"] == "round" and abs(r["size"][0] - size) < 0.05]
        if rows:
            stock = min(rows, key=lambda r: r["wall"])
    wall = float(p.get("wall") or (stock["wall"] if stock else 1.65))
    H = plan.gap
    desc = f"Tube strut, Ø{_g(size)} x {_g(wall)} {mat}, welded"
    proc = f'Tube(material={_q(mat)}, profile="round", size={_g(size)}, wall={_g(wall)})'
    by = plan.maker("tube", p, mat, profile="round", size=size, wall=wall)
    code = _header(proc, desc, "tube_strut", plan)
    code += (f"PART = made(by={_q(by)}, process={proc}, description={_q(desc)})\n\n"
             "tb = PART.builder()  # from the support face (z = 0) along +Z, ends cut square\n"
             f"tb.straight({_g(H)})\n\nresult = tb.part()\n")
    return Draft("tube_strut", p.get("name", ""), "tube", mat, desc, code, holes=[],
                 params={"material": mat, "size": size, "wall": wall}, joining="weld",
                 notes=["welded at both ends (no fasteners)"])


TEMPLATES = {
    "sheet_z_bracket": ("sheet_metal", sheet_z_bracket),
    "machined_block": ("machined", machined_block),
    "printed_tower": ("printed", printed_tower),
    "tube_strut": ("tube", tube_strut),
}


def draft(name: str, ctx: dict[str, Any], params: dict[str, Any] | None = None, supported: str | None = None) -> Draft:
    if name not in TEMPLATES:
        raise BridgeError(f"no template {name!r}; templates: {', '.join(TEMPLATES)}")
    plan = Plan(ctx, supported)
    params = dict(params or {})
    d = TEMPLATES[name][1](plan, params)
    unknown = sorted(set(params) - set(d.params) - {"name"})
    if unknown:
        raise BridgeError(f"{name} has no parameter {', '.join(unknown)}; its parameters: {', '.join(sorted(d.params))}")
    return d


def applicable(ctx: dict[str, Any]) -> list[dict[str, Any]]:
    """Each template with whether it fits this bridge (and why not) and its default parameters,
    the default process's first."""
    order = [ctx["process"]["default"], *ctx["process"]["others"]]
    out = []
    for name, (process, _fn) in TEMPLATES.items():
        entry: dict[str, Any] = {"template": name, "process": process}
        try:
            d = draft(name, ctx)
            entry.update(ok=True, description=d.description, defaults=d.params, notes=d.notes)
        except BridgeError as exc:
            entry.update(ok=False, why=str(exc))
        except Exception as exc:  # a template bug must not hide the others
            entry.update(ok=False, why=f"{type(exc).__name__}: {exc}")
        out.append(entry)
    out.sort(key=lambda e: (not e["ok"], order.index(e["process"]) if e["process"] in order else 9))
    return out

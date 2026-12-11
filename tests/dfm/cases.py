"""A passing and a firing fixture for every DFM rule.

Each case is a part body for one process; ``part_source`` adds the provenance header and
the ``result`` line. The passing fixture is a near neighbour of the firing one, so each
pair shows the limit itself.
"""

from __future__ import annotations

HEADERS = {
    "sheet": ("SheetMetal", "sm", "oshcut"),
    "tube": ("Tube", "tb", "oshcut"),
    "machined": ("Machined", "m", "jlccnc"),
    "turned": ("Turned", "t", "homegrown"),
    "printed": ("Printed", "p", "homegrown"),
    "cast": ("Cast", "c", "digitalmetal"),
}


def part_source(process: str, params: str, body: str, by: str | None = None) -> str:
    cls, var, maker = HEADERS[process]
    return (
        "from build123d import *\n"
        f"from gusset import made, {cls}\n\n"
        f"PART = made(by={by or maker!r}, process={cls}({params}))\n"
        f"{var} = PART.builder()\n"
        f"{body.strip()}\n"
        f"result = {var}.part()\n"
    )


S2 = 'material="5052-H32", thickness=2.0'
M = 'material="6061-T6", stock=(60, 40, 20), min_tool_diameter=6'
T = 'material="303 stainless", bar_diameter=12, max_length=60'
P = 'material="PETG", technology="FDM"'
C = 'material="A356"'
# a 4 mm rib on a 4 mm plate, its two internal corners filleted to R{r} (Digital Metal: at least R0.8)
CAST_RIB = """
with BuildPart() as b:
    Box(40, 30, 4, align=(Align.CENTER, Align.CENTER, Align.MIN))
    with Locations((0, 0, 4)):
        Box(4, 30, 10, align=(Align.CENTER, Align.CENTER, Align.MIN))
    fillet(b.edges().filter_by(Axis.Y).filter_by_position(Axis.Z, 4, 4), {r})
c.solid(b.part)
"""
# 1" x 0.065" 4130: stock, bends at R76.2 with 57.15 mm minimum straights
TB = 'material="4130 steel", profile="round", size=25.4, wall=1.651'
TUBE_U = "tb.straight(60)\ntb.bend(90)\ntb.straight(100)\ntb.bend(90)\ntb.straight(60)"

SHEET_L = """
base = sm.base_flange(Rectangle(40, 30, align=(Align.MAX, Align.CENTER)))
wall = sm.edge_flange(base, "+x", length=30)
"""

CRS = 'material="1008 CRS", thickness=3.429'  # RMFG 0.135": its press bends at most 1222 mm of it
BEND_LONG = """
base = sm.base_flange(Rectangle({w}, 60, align=(Align.CENTER, Align.MAX)))
sm.edge_flange(base, "+y", length=40)
"""

# rule -> ((process, params, body[, maker]) passing, (...) firing); the maker defaults to HEADERS'
CASES: dict[str, tuple[tuple, tuple]] = {
    "common.material": (("sheet", S2, "sm.base_flange(Rectangle(20, 20))"),
                        ("sheet", 'material="Unobtainium", thickness=2.0', "sm.base_flange(Rectangle(20, 20))")),
    "maker.capability": (("machined", M, "m.stock()"),
                         ("machined", M.replace('"6061-T6"', '"303 stainless"'), "m.stock()")),
    "maker.size": (("machined", M, "m.stock()"),
                   ("machined", M.replace("(60, 40, 20)", "(1200, 40, 20)"), "m.stock()")),
    "second_op.maker": (("machined", M, 'm.stock()\ntop = m.setup("top", "+Z")\ntop.ream(10, "H7", through=True)'),
                        ("machined", M, 'm.stock()\ntop = m.setup("top", "+Z")\n'
                                        'top.ream(10, "H7", through=True, by="oshcut")')),
    # a tube's ID as drawn (22.098 +0/-0.127) can be bored to 22.2 H7, but a reamer needs 0.2-0.3 mm of stock
    "second_op.stock": (("tube", TB, 'tb.straight(80)\ntb.bore(22.2, "H7", end="end", depth=15)'),
                        ("tube", TB, 'tb.straight(80)\ntb.ream(22.2, "H7", end="end", depth=15)')),
    # Homegrown's lathe holds ±0.025: H11 at Ø6 (75 µm) but not H7 (12 µm)
    "tolerance.maker": (("turned", T, 't.steps([(10, 30)])\nt.bore(6, depth=10, end="end", tol="H11")'),
                        ("turned", T, 't.steps([(10, 30)])\nt.bore(6, depth=10, end="end", tol="H7")')),
    "sheet.bend_angle": (("sheet", S2, SHEET_L, "rmfg"),
                         ("sheet", S2, SHEET_L.replace("length=30)", "length=30, angle=125)"), "rmfg")),
    "sheet.bend_length": (("sheet", CRS, BEND_LONG.format(w=1200), "rmfg"),
                          ("sheet", CRS, BEND_LONG.format(w=1230), "rmfg")),
    "sheet.blank_size": (("sheet", S2, "sm.base_flange(Rectangle(700, 300))", "jlccnc"),
                         ("sheet", S2, "sm.base_flange(Rectangle(900, 300))", "jlccnc")),
    "sheet.uniform_thickness": (
        ("sheet", S2, "sm.base_flange(Box(30, 20, 2, align=(Align.CENTER, Align.CENTER, Align.MIN)))"),
        ("sheet", S2, "sm.base_flange(Box(30, 20, 2, align=(Align.CENTER, Align.CENTER, Align.MIN))"
                      " + Pos(0, 0, 2) * Box(6, 6, 1, align=(Align.CENTER, Align.CENTER, Align.MIN)))")),
    "sheet.gauge": (("sheet", S2, "sm.base_flange(Rectangle(20, 20))"),
                    ("sheet", 'material="5052-H32", thickness=1.85', "sm.base_flange(Rectangle(20, 20))")),
    "sheet.bendable": (("sheet", S2, SHEET_L),
                       ("sheet", 'material="Steel, AR500", thickness=6.35',
                        'base = sm.base_flange(Rectangle(80, 40, align=(Align.MAX, Align.CENTER)))\n'
                        'sm.edge_flange(base, "+x", length=40)')),
    "sheet.bend_radius": (("sheet", S2, SHEET_L),
                          ("sheet", S2, SHEET_L.replace("length=30)", "length=30, inside_radius=0.5)"))),
    "sheet.bend_relief": (
        ("sheet", S2, 'b = sm.base_flange(Rectangle(40, 40))\nsm.edge_flange(b, "+x", length=20, width=20)'),
        ("sheet", S2, 'b = sm.base_flange(Rectangle(40, 40))\nsm.edge_flange(b, "+x", length=20, width=20, relief="none")')),
    "sheet.hole_to_bend": (("sheet", S2, SHEET_L + "sm.hole(5, at=(-20, 0), on=base)"),
                           ("sheet", S2, SHEET_L + "sm.hole(5, at=(-8, 0), on=base)")),
    "sheet.hole_to_edge": (("sheet", S2, SHEET_L + "sm.hole(5, at=(-30, 8), on=base)"),
                           ("sheet", S2, SHEET_L + "sm.hole(5, at=(-30, 12), on=base)")),
    "sheet.flange_length": (("sheet", S2, SHEET_L),
                            ("sheet", S2, SHEET_L.replace("length=30", "length=8"))),
    "sheet.hole_diameter": (("sheet", S2, SHEET_L + "sm.hole(2, at=(-25, 0), on=base)"),
                            ("sheet", S2, SHEET_L + "sm.hole(0.4, at=(-25, 0), on=base)")),
    "sheet.pem": (("sheet", S2, SHEET_L + 'sm.pem("CLS-M4-1", at=(-25, 0), on=base)'),
                  ("sheet", S2, SHEET_L + 'sm.pem("CLS-M6-2", at=(-25, 0), on=base)')),
    "sheet.flat_pattern": (
        ("sheet", S2, "sm.base_flange(Rectangle(40, 30))"),
        ("sheet", 'material="5052-H32", thickness=1.5',
         "b = sm.base_flange(Rectangle(60, 60) - Pos(15, 15) * Rectangle(30, 30))\n"
         "sm.edge_flange(b, ((0, 0), (0, 30)), length=25)\nsm.edge_flange(b, ((0, 0), (30, 0)), length=25)")),
    # tube
    "tube.stock": (("tube", TB, "tb.straight(200)"),
                   ("tube", TB.replace("wall=1.651", "wall=1.5"), "tb.straight(200)")),
    "tube.bend_tooling": (("tube", TB, TUBE_U),
                          ("tube", TB, TUBE_U.replace("tb.bend(90)\ntb.straight(60)", "tb.bend(90, radius=60)\ntb.straight(60)"))),
    "tube.bend_spacing": (("tube", TB, TUBE_U.replace("straight(100)", "straight(57.2)")),
                          ("tube", TB, TUBE_U.replace("straight(100)", "straight(57.0)"))),
    "tube.length": (("tube", TB, "tb.straight(5969)"), ("tube", TB, "tb.straight(5970)")),
    "tube.hole_to_bend": (("tube", TB, TUBE_U + "\ntb.hole(6.5, at=60 - 25.4 - 3.25, angle=90)"),
                          ("tube", TB, TUBE_U + "\ntb.hole(6.5, at=60 - 25.4 - 3.0, angle=90)")),
    "tube.hole_size": (("tube", TB, "tb.straight(200)\ntb.hole(1.7, at=100)"),
                       ("tube", TB, "tb.straight(200)\ntb.hole(1.6, at=100)")),
    # machined
    "machined.internal_radius": (
        ("machined", M, 'm.stock()\ntop = m.setup("top", "+Z")\ntop.pocket(Rectangle(20, 12), depth=5, corner_radius=3)'),
        ("machined", M, 'm.stock()\ntop = m.setup("top", "+Z")\ntop.pocket(Rectangle(20, 12), depth=5, corner_radius=1)')),
    "machined.reach": (
        ("machined", M, 'm.stock()\ntop = m.setup("top", "+Z")\nbot = m.setup("bottom", "-Z")\n'
                        "top.pocket(Rectangle(20, 12), depth=5)\nbot.pocket(Rectangle(20, 12), depth=5)"),
        ("machined", M, 'm.stock()\ntop = m.setup("top", "+Z")\n'
                        "top.pocket(Rectangle(20, 12), depth=5)\ntop.cut(Pos(0, 0, 3) * Box(30, 6, 3))")),
    "machined.min_wall": (
        ("machined", M, 'm.stock()\ntop = m.setup("top", "+Z")\ntop.pocket(Rectangle(10, 10), depth=5, at=(23, 0))'),
        ("machined", M, 'm.stock()\ntop = m.setup("top", "+Z")\ntop.pocket(Rectangle(10, 10), depth=5, at=(24.5, 0))')),
    "machined.min_floor": (
        ("machined", M, 'm.stock()\ntop = m.setup("top", "+Z")\ntop.pocket(Rectangle(20, 12), depth=19)'),
        ("machined", M, 'm.stock()\ntop = m.setup("top", "+Z")\ntop.pocket(Rectangle(20, 12), depth=19.6)')),
    "machined.depth_ratio": (  # Ø6 tool: 23 mm is 3.8 x D, 25 mm is 4.2 x D (limit 4)
        ("machined", M.replace("(60, 40, 20)", "(60, 40, 40)"),
         'm.stock()\ntop = m.setup("top", "+Z")\ntop.pocket(Rectangle(12, 12), depth=23, corner_radius=3)'),
        ("machined", M.replace("(60, 40, 20)", "(60, 40, 40)"),
         'm.stock()\ntop = m.setup("top", "+Z")\ntop.pocket(Rectangle(12, 12), depth=25, corner_radius=3)')),
    "machined.tap": (
        ("machined", M, 'm.stock()\ntop = m.setup("top", "+Z")\ntop.tap("M5", depth=10, at=(0, 0))'),
        ("machined", M, 'm.stock()\ntop = m.setup("top", "+Z")\ntop.tap("M5", depth=10, at=(0, 0), drill_depth=11)')),
    "machined.drill_size": (
        ("machined", M, 'm.stock()\ntop = m.setup("top", "+Z")\ntop.drill(5.5, through=True)'),
        ("machined", M, 'm.stock()\ntop = m.setup("top", "+Z")\ntop.drill(5.37, through=True)')),
    # turned
    "turned.bar_stock": (("turned", T, "t.steps([(12, 30)])"), ("turned", T, "t.steps([(12.5, 30)])")),
    "turned.bar_size": (("turned", T, "t.steps([(10, 30)])"),
                        ("turned", T.replace("bar_diameter=12", "bar_diameter=13"), "t.steps([(10, 30)])")),
    "turned.length": (("turned", T, "t.steps([(10, 30), (8, 30)])"), ("turned", T, "t.steps([(10, 30), (8, 31)])")),
    "turned.slenderness": (("turned", T, "t.steps([(10, 40)])"), ("turned", T, "t.steps([(10, 41)])")),
    "turned.groove_width": (("turned", T, "t.steps([(10, 30)])\nt.groove(z=10, width=1.0, depth=0.5)"),
                            ("turned", T, "t.steps([(10, 30)])\nt.groove(z=10, width=0.8, depth=0.5)")),
    "turned.internal_access": (
        ("turned", T, 't.steps([(10, 30)])\nt.bore(6, depth=10, end="end")'),
        ("turned", T, 't.steps([(10, 30)])\nt.bore(4, depth=10, end="end")\nt.internal_groove(z=24, width=2, diameter=7)')),
    "turned.thread": (("turned", T, "t.steps([(10, 20), (8, 10)])\nt.thread('M8', 20, 30)"),
                      ("turned", T, "t.steps([(10, 20), (8, 10)])\nt.thread('M10', 20, 30)")),
    # printed
    "printed.overhang": (
        ("printed", P, "p.solid(Box(20, 20, 10) + Pos(15, 0, 0) * Box(10, 20, 10))"),
        ("printed", P, "p.solid(Cylinder(10, 30, rotation=(90, 0, 0)))")),
    "printed.min_wall": (
        ("printed", P, "p.solid(Box(20, 20, 2) + Pos(0, 0, 5) * Box(20, 0.8, 8))"),
        ("printed", P, "p.solid(Box(20, 20, 2) + Pos(0, 0, 5) * Box(20, 0.6, 8))")),
    "printed.bridge": (
        ("printed", P, "p.solid(Box(30, 20, 10, align=(Align.CENTER, Align.CENTER, Align.MIN))"
                       " - Box(10, 30, 6, align=(Align.CENTER, Align.CENTER, Align.MIN)))"),
        ("printed", P, "p.solid(Box(30, 20, 10, align=(Align.CENTER, Align.CENTER, Align.MIN))"
                       " - Box(14, 30, 6, align=(Align.CENTER, Align.CENTER, Align.MIN)))")),
    "printed.build_volume": (("printed", P, "p.solid(Box(240, 20, 10))"),
                             ("printed", P, "p.solid(Box(260, 20, 10))")),
    "printed.hole_compensation": (("printed", P, "p.solid(Box(20, 20, 5))"),
                                  ("printed", P, "p.solid(Box(20, 20, 5) - Cylinder(2, 5))")),
    # cast (Digital Metal's limits)
    "cast.min_wall": (("cast", C, "c.solid(Box(40, 30, 2))"), ("cast", C, "c.solid(Box(40, 30, 1.8))")),
    "cast.max_wall": (("cast", C, "c.solid(Box(40, 30, 8))"), ("cast", C, "c.solid(Box(40, 30, 9))")),
    "cast.fillet": (("cast", C, CAST_RIB.format(r=0.8)), ("cast", C, CAST_RIB.format(r=0.6))),
    "cast.hole": (("cast", C, "c.solid(Box(40, 30, 4) - Cylinder(1.5, 4))"),
                  ("cast", C, "c.solid(Box(40, 30, 4) - Cylinder(1.4, 4))")),
    "cast.enclosed_void": (("cast", C, "c.solid(Box(40, 30, 6))"),
                           ("cast", C, "c.solid(Box(40, 30, 6) - Box(10, 10, 2))")),
    "cast.aspect": (("cast", C, "c.solid(Box(160, 20, 4))"), ("cast", C, "c.solid(Box(170, 20, 4))")),
    "cast.tolerance": (("cast", C, "c.solid(Box(40, 30, 4))"),
                       ("cast", C, "c.solid(Box(40, 30, 4) - Cylinder(3, 4))")),
}


def sources() -> dict[str, str]:
    """``{part_name: source}`` for every passing (``<rule>__pass``) and firing fixture."""
    out = {}
    for rule, (passing, firing) in CASES.items():
        stem = rule.replace(".", "_")
        for kind, case in (("pass", passing), ("fire", firing)):
            out[f"{stem}__{kind}"] = part_source(*case)
    return out

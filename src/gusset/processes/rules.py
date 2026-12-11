"""The DFM rules of every process: ids, titles and what each one checks.

Pure Python (no build123d) so the UI, the agent prompt and the verification checks can
list the rules. The checks themselves live with each process builder; their limits come
from ``gusset/data/*.toml``.
"""

from __future__ import annotations

from dataclasses import dataclass

SEVERITIES = ("error", "warning", "info")
SEVERITY_RANK = {s: i for i, s in enumerate(SEVERITIES)}


@dataclass(frozen=True)
class Rule:
    id: str
    process: str  # sheet_metal | tube | machined | turned | printed | cast | common
    title: str
    severity: str  # the highest severity the rule reports
    check: str  # what it checks, for the agent and the DFM panel


_RULES = [
    Rule("common.material", "common", "Known material", "warning",
         "The material is in Gusset's material data (materials.toml, the OSH Cut stock catalog or the "
         "project's materials.toml), so its limits apply (otherwise generic limits are used)."),
    Rule("maker.capability", "common", "The maker makes it", "error",
         "The part's maker (made(by=...)) has the process, print technology, axes and material for it: a "
         "vendor's machining and printing materials (makers.toml), a Homegrown shop's machines."),
    Rule("maker.size", "common", "Fits the maker's machines", "error",
         "The part fits the maker's envelope or a Homegrown machine (mill travel, lathe swing and length, "
         "printer volume) and is not below the maker's smallest part."),
    Rule("second_op.maker", "common", "Second operation's maker", "error",
         "A ream or bore after the part's own process (ream=, tb.ream(), tb.bore(), setup.ream()) names a maker "
         "that does it: by default the part's maker when it does (makers.toml tolerance second_ops), else your "
         "Homegrown shop, which needs a mill or a lathe."),
    Rule("second_op.stock", "common", "Stock for the second operation", "error",
         "The hole before a ream leaves the reamer's allowance for its size (data/fits.toml ream_allowance: a "
         "pilot, or a tube's ID as drawn with its tolerance); before a bore, no larger than the class's largest "
         "size."),
    Rule("tolerance.maker", "common", "The maker holds the tolerance", "error",
         "A feature that asks for a tolerance class (tol=\"H7\") gets it from its maker's standard tolerance or "
         "a tighter option the maker offers (makers.toml [maker.<id>.tolerance]; an option may cost extra); "
         "otherwise ream or bore it after."),
    # sheet metal
    Rule("sheet.uniform_thickness", "sheet_metal", "Uniform thickness", "error",
         "Every flat face of the folded part is exactly the declared sheet thickness from its opposite face."),
    Rule("sheet.gauge", "sheet_metal", "Stock gauge", "error",
         "The thickness is a stock gauge of the material at the part's maker, within the gauge's tolerance "
         "(the maker's stock or the project's materials.toml). A vendor cannot make stock it lacks (error); "
         "Homegrown and parts without data warn."),
    Rule("sheet.bendable", "sheet_metal", "Gauge can be bent", "error",
         "A part with bends uses a gauge the maker's press brake bends (not every gauge bends, for example "
         "armor plate or the thickest aluminum)."),
    Rule("sheet.bend_radius", "sheet_metal", "Minimum bend radius", "error",
         "Each bend's inside radius is at least the radius the gauge's tooling makes (>= t without gauge data)."),
    Rule("sheet.bend_relief", "sheet_metal", "Bend relief", "error",
         "A bend that ends inside the sheet has a relief cut at that end, at least t wide and past the bend line."),
    Rule("sheet.hole_to_bend", "sheet_metal", "Hole to bend distance", "error",
         "Holes and cut-outs keep the maker's distance from every adjacent bend line (its gauge data, e.g. "
         "RMFG 2 t + r, SendCutSend half the die; >= 2.5 t without data), or they distort."),
    Rule("sheet.hole_to_edge", "sheet_metal", "Hole to edge distance", "warning",
         "Holes keep the gauge's minimum (>= 1 t without data) from the part's outer edge."),
    Rule("sheet.flange_length", "sheet_metal", "Minimum flange length", "error",
         "Each flange is long enough for the press brake die (the gauge's minimum flange; >= 4 t + inside "
         "radius without gauge data; longer for bends past 90 deg)."),
    Rule("sheet.hole_diameter", "sheet_metal", "Minimum hole diameter", "error",
         "Laser-cut holes are at least the gauge's minimum (error) and recommended (warning) diameter; >= t "
         "without gauge data."),
    Rule("sheet.pem", "sheet_metal", "PEM hardware", "error",
         "Self-clinching hardware is a known part, the sheet is thick enough for it and its hole keeps the "
         "minimum centreline-to-edge distance."),
    Rule("sheet.bend_angle", "sheet_metal", "Maximum bend angle", "error",
         "Each bend is at most the maker's largest bend angle for the gauge (RMFG 120 deg below 2.54 mm, "
         "95 deg from it; SendCutSend 130 deg)."),
    Rule("sheet.bend_length", "sheet_metal", "Maximum bend length", "error",
         "Each bend line is at most the maker's longest bend for the gauge (press width and tonnage)."),
    Rule("sheet.blank_size", "sheet_metal", "Fits the largest blank", "error",
         "The flat blank fits the maker's largest sheet for the gauge, either way round."),
    Rule("sheet.flat_pattern", "sheet_metal", "Flat pattern", "error",
         "The flat blank, unfolded from the bends and K-factor, does not overlap itself; its size and bend "
         "deductions are reported as a note."),
    # tube
    Rule("tube.stock", "tube", "Stock tube", "error",
         "The profile, size and wall are a stock tube of the material at the part's maker (its stock or the "
         "project's materials.toml); a vendor cannot make stock it lacks (error), Homegrown warns; a custom "
         "section is noted."),
    Rule("tube.bend_tooling", "tube", "Bend tooling", "error",
         "Each bend uses a centreline radius the maker has rotary-draw tooling for on that stock tube (round "
         "tube only; RMFG bends no tube)."),
    Rule("tube.bend_spacing", "tube", "Straight between bends", "error",
         "Straights between bends and at both ends are at least the tooling's minimum (1.5 D without tooling "
         "data), so the bender can clamp."),
    Rule("tube.length", "tube", "Fits the stick", "error",
         "The developed cut length fits the stock stick length."),
    Rule("tube.hole_to_bend", "tube", "Cut to bend distance", "error",
         "Laser-cut holes and slots keep at least 1 D from every bend's tangent line."),
    Rule("tube.hole_size", "tube", "Minimum cut size", "error",
         "Laser-cut holes and slots are at least the wall thickness wide."),
    # machined
    Rule("machined.internal_radius", "machined", "Internal corner radius", "error",
         "Internal corners along a setup's tool axis have a radius >= the smallest tool's radius "
         "(Machined.min_tool_diameter / 2); sharp internal corners cannot be milled."),
    Rule("machined.reach", "machined", "Reachable from a setup", "error",
         "Every machined face faces the tool of at least one declared setup and is not hidden under material."),
    Rule("machined.min_wall", "machined", "Minimum wall thickness", "error",
         "Walls left between machined faces are at least the material minimum (machining.toml)."),
    Rule("machined.min_floor", "machined", "Minimum floor thickness", "error",
         "Pocket floors are at least the material minimum thick."),
    Rule("machined.depth_ratio", "machined", "Depth to tool diameter", "error",
         "Pocket depth / tool diameter and drill depth / diameter stay within the tool set's limits."),
    Rule("machined.tap", "machined", "Tap drill and depth", "error",
         "A tapped hole uses the table tap drill, a blind tap drill goes past the thread by >= 3 pitches, and "
         "the thread depth is 1-3 x D."),
    Rule("machined.drill_size", "machined", "Standard drill size", "warning",
         "Drilled holes use a standard drill diameter (0.1 mm steps to 13 mm, then 0.5 mm)."),
    # turned
    Rule("turned.bar_stock", "turned", "Fits the bar stock", "error",
         "The largest turned diameter is at most the bar diameter."),
    Rule("turned.bar_size", "turned", "Stock bar size", "warning",
         "The bar diameter is a stocked size (turning.toml)."),
    Rule("turned.length", "turned", "Maximum length", "error",
         "The part is no longer than Turned.max_length."),
    Rule("turned.slenderness", "turned", "Length to diameter", "warning",
         "Length / diameter above 4 needs tailstock support; above 10 a steady rest."),
    Rule("turned.groove_width", "turned", "Minimum groove width", "error",
         "Grooves are at least as wide as the narrowest grooving insert."),
    Rule("turned.internal_access", "turned", "Internal features reachable from an end", "error",
         "Every bore and internal feature opens to an end face; enclosed cavities are errors and internal "
         "undercuts behind a smaller bore are warnings."),
    Rule("turned.thread", "turned", "Thread matches its diameter", "error",
         "A thread spec is a known ISO thread and sits on a diameter equal to its major (external) or tap "
         "drill (internal) diameter."),
    # printed
    Rule("printed.overhang", "printed", "Overhang", "error",
         "No downward surface is steeper than the technology's limit from the build direction "
         "(FDM 45 deg) unless supports are enabled."),
    Rule("printed.min_wall", "printed", "Minimum wall", "error",
         "Walls are at least the technology's minimum (FDM 0.8 mm)."),
    Rule("printed.bridge", "printed", "Bridging span", "error",
         "Horizontal roofs span at most the technology's bridge limit (FDM 10 mm) unless supported."),
    Rule("printed.build_volume", "printed", "Fits the build volume", "error",
         "The part in its print orientation fits the printer's build volume."),
    Rule("printed.hole_compensation", "printed", "Hole compensation", "info",
         "Notes how holes print: vertical holes come out undersize, horizontal holes print oval."),
    # cast (investment)
    Rule("cast.min_wall", "cast", "Minimum wall", "error",
         "Walls are at least the maker's minimum (Digital Metal 2 mm), or the metal does not fill them."),
    Rule("cast.max_wall", "cast", "Thick section", "warning",
         "No section is thicker than the maker's maximum wall (Digital Metal 8 mm): a thick section shrinks "
         "and leaves porosity; core it out or blend it into thinner walls."),
    Rule("cast.fillet", "cast", "Internal fillet", "error",
         "Internal corners have a fillet of at least the maker's minimum radius (Digital Metal 0.8 mm); a sharp "
         "internal corner cracks or tears as the metal cools."),
    Rule("cast.hole", "cast", "Cast holes", "error",
         "Through holes are at least the width cast reliably (3 mm; narrower ones are drilled after casting, a "
         "warning) and blind holes are at most 2 x their width deep (1.5 x recommended)."),
    Rule("cast.enclosed_void", "cast", "No enclosed void", "error",
         "The part has no void sealed inside it: the shell and core cannot be removed from one."),
    Rule("cast.aspect", "cast", "Length to width", "warning",
         "The part's length is at most the maker's ratio (8 : 1) to its width (its box's two longest sides); a "
         "long thin casting warps."),
    Rule("cast.tolerance", "cast", "As-cast tolerance", "info",
         "Notes how a part's holes come out as cast (+/-0.1 mm per 10 mm, Ra 3.2 um, the shrink the maker allows "
         "for): ream bores and fits and tap threads after casting."),
]

RULES: dict[str, Rule] = {r.id: r for r in _RULES}


def rules_for(process: str) -> list[Rule]:
    """The rules that run for a process (its own plus the common ones)."""
    return [r for r in _RULES if r.process in (process, "common")]

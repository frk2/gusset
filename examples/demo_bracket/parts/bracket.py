"""Bent L bracket that holds the knob shaft upright."""

from build123d import *
from gusset import SheetMetal, made

PART = made(
    process=SheetMetal(material="5052-H32", thickness=1.5, bend_radius=1.5),
    description="L bracket, one 90 degree bend",
)

T, R, W = 1.5, 1.5, 30
BASE, HEIGHT = 40, 30

with BuildPart() as bracket:
    Box(BASE, W, T, align=(Align.MIN, Align.CENTER, Align.MIN))
    Box(T, W, HEIGHT, align=(Align.MIN, Align.CENTER, Align.MIN))
    y_edges = bracket.edges().filter_by(Axis.Y)
    inner = y_edges.filter_by_position(Axis.X, T - 0.01, T + 0.01).filter_by_position(Axis.Z, T - 0.01, T + 0.01)
    fillet(inner, radius=R)
    outer = bracket.edges().filter_by(Axis.Y).filter_by_position(Axis.X, -0.01, 0.01).filter_by_position(Axis.Z, -0.01, 0.01)
    fillet(outer, radius=R + T)
    with Locations((28, -8, 0), (28, 8, 0)):
        Cylinder(2.75, T, align=(Align.CENTER, Align.CENTER, Align.MIN), mode=Mode.SUBTRACT)

result = bracket.part

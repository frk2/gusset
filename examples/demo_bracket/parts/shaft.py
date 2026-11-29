"""Stepped shaft: 10 mm journal in the bearing, 8 mm end for the knob."""

from build123d import *
from gusset import Turned, made

PART = made(process=Turned(material="303 stainless", bar_diameter=12, max_length=60))

with BuildPart() as shaft:
    with BuildSketch(Plane.XZ):
        Polygon((0, 0), (5, 0), (5, 40), (4, 40), (4, 52), (0, 52), align=None)
    revolve(axis=Axis.Z)
    chamfer(shaft.edges().group_by(Axis.Z)[0], length=0.5)
    chamfer(shaft.edges().group_by(Axis.Z)[-1], length=0.5)

result = shaft.part

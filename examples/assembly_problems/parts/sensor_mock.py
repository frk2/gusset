"""A distance sensor not chosen yet: a mock with one attach point (its mounting face)."""

from build123d import *
from gusset import mock

PART = mock("Distance sensor, about 20 x 12 x 10 mm on its mounting face; model not chosen", becomes="bought",
            mass=0.01)

result = Box(20, 12, 10, align=(Align.CENTER, Align.CENTER, Align.MIN))

FRAMES = {"mount": Location((0, 0, 0))}

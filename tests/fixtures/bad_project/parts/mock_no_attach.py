"""A mock part whose FRAMES names no attach point: it passes the static check, the kernel rejects it."""

from build123d import *
from gusset import mock

PART = mock("A sensor, model not chosen", becomes="bought")

result = Box(20, 12, 10)

FRAMES = {}

"""A flanged sleeve bushing not chosen yet: a mock press-in part (its OD 0.02 mm over the 10 mm seat, as pressed)."""

from build123d import *
from gusset import mock

PART = mock("Flanged sleeve bearing, sintered bronze, 6 mm bore, 10 mm OD, 8 mm long, 14 mm flange; model not chosen",
            becomes="bought", mass=0.005)

OD, ID, LENGTH, FLANGE_OD, FLANGE_T = 10.02, 6.0, 8.0, 14.0, 1.5
result = (Pos(0, 0, -LENGTH / 2) * Cylinder(OD / 2, LENGTH) + Pos(0, 0, FLANGE_T / 2) * Cylinder(FLANGE_OD / 2, FLANGE_T)
          - Pos(0, 0, (FLANGE_T - LENGTH) / 2) * Cylinder(ID / 2, LENGTH + FLANGE_T + 2))

FRAMES = {"seat": Location((0, 0, 0))}  # under the flange, on the housing's face; z out of the hole

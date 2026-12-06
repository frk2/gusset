"""A small project with every kind of cosmetic thread, for render and UI tests: a machined block with a blind and a
through M8 tapped hole, a turned stud with an M10 thread, an M8 socket head cap screw and an M8 hex nut."""

from __future__ import annotations

import shutil
from pathlib import Path

from tests.conftest import EXAMPLE

BLOCK = '''"""A block with M8 tapped holes."""
from build123d import *
from gusset import Machined, made

PART = made(by="jlccnc", process=Machined(material="6061-T6", stock=(60, 30, 20), axes=3, min_tool_diameter=6))
m = PART.builder()
m.stock()
top = m.setup("top", "+Z")
top.tap("M8", depth=14, at=[(-15, 0)])
top.tap("M8", depth=12, through=True, at=[(15, 0)])
result = m.part()
'''
STUD = '''"""A turned stud with an M10 thread."""
from build123d import *
from gusset import Turned, made

PART = made(by="homegrown", process=Turned(material="303 stainless", bar_diameter=16, max_length=60))
t = PART.builder()
t.profile([(0, 0), (7, 0), (7, 10), (5, 10), (5, 40), (0, 40)])
t.thread("M10", 14, 40)
result = t.part()
'''
COMPONENT = '''[source]
kind = "bought"
vendor = "library"
description = "{description}"
cad_origin = "parametric"
retrieved = "2026-12-06"

[library]
generator = "bd_warehouse.fastener.{cls}"
size = "M8-1.25"
params = {params}
'''
THREADS = {"block": 2, "stud": 1, "shcs_m8x30": 1, "hex_nut_m8": 1}  # threads each body draws


def make(dest: Path) -> Path:
    """Write the project at ``dest`` (its gusset.toml is the demo bracket's: the same makers)."""
    (dest / "parts").mkdir(parents=True)
    shutil.copy(EXAMPLE / "gusset.toml", dest / "gusset.toml")
    (dest / "parts" / "block.py").write_text(BLOCK, encoding="utf-8")
    (dest / "parts" / "stud.py").write_text(STUD, encoding="utf-8")
    for name, cls, description, params in (
            ("shcs_m8x30", "SocketHeadCapScrew", "Socket head cap screw M8 x 30, ISO 4762",
             '{ length = 30, fastener_type = "iso4762" }'),
            ("hex_nut_m8", "HexNut", "Hex nut M8, ISO 4032", '{ fastener_type = "iso4032" }')):
        (dest / "components" / name).mkdir(parents=True)
        (dest / "components" / name / "component.toml").write_text(
            COMPONENT.format(description=description, cls=cls, params=params), encoding="utf-8")
    return dest

"""Render snapshots of a part diff: the offscreen CLI (``python -m gusset.render --diff``, what the standalone MCP
server's ``render_view(diff=...)`` runs) draws removed material red, added material green and the measured callouts."""

import pytest
from PySide6.QtGui import QImage

from gusset.agent.mcp_server import render_offscreen
from gusset.app.theme import THEMES, choose
from gusset.service import ProjectService
from gusset.versions import version_spec

pytestmark = pytest.mark.gl


def share(path, kind: str) -> float:
    img = QImage(str(path))
    hits = total = 0
    for y in range(0, img.height(), 2):
        for x in range(0, img.width(), 2):
            c = img.pixelColor(x, y)
            r, g, b = c.redF(), c.greenF(), c.blueF()
            total += 1
            if kind == "removed" and r > 0.5 and r - g > 0.3 and b >= g:
                hits += 1
            elif kind == "added" and g - r > 0.15 and g - b > 0.1:
                hits += 1
    return hits / total


@pytest.mark.parametrize("theme", THEMES)
def test_diff_render_snapshot(kernel, demo_project, evidence_dir, monkeypatch, theme):
    import base64

    service = ProjectService(demo_project, kernel)
    service.regen()
    service.edit_part("bracket", find="at=[(10, -20), (10, 20)]", replace="at=[(13, -20), (13, 20)]")
    service.edit_part("bracket", find="sm.hole(8.5, at=(0, 18)", replace="sm.hole(12.5, at=(0, 18)")
    diff = service.part_diff("bracket", 1, 3)
    assert [c["change"] for c in diff["changes"]] == ["hole Ø8.5 → Ø12.5", "hole Ø5.5 moved 3 mm ×2"]
    spec = version_spec(service.versions.diff(kernel, "bracket", 1, 3), service.results["bracket"]["provenance"])
    assert [(p["label"], p["text"]) for p in spec["pins"]] == [("1", "hole Ø8.5 → Ø12.5"),
                                                           ("2", "hole Ø5.5 moved 3 mm ×2")]
    monkeypatch.setenv("GUSSET_THEME", theme)  # the renderer starts in a fresh process
    out = render_offscreen(demo_project, "iso", 800, 600, diff=spec)
    suffix = "" if theme == choose(env={}).name else f"-{theme}"
    path = evidence_dir / f"render-diff{suffix}.png"
    path.write_bytes(base64.b64decode(out["png_base64"]))
    assert (QImage(str(path)).width(), QImage(str(path)).height()) == (800, 600)
    assert share(path, "removed") > 0.0015  # see-through red: the bigger cable hole, the moved holes' far sides
    assert share(path, "added") > 0.0005  # the near sides of the moved holes, filled in

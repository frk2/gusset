"""A component selected (its row in the model tree, or a click on it in the viewport) lights what relates to it:
its datums, the dimensions and constraints with an end on it and what they tie it to, one step stronger in the
viewport (as under the cursor) and tinted light blue in the tree. None of it joins the agent's selection; a click on
empty space clears it. Decided with Faraz on 2026-12-08 (Scratchpad mockup "Related items for a clicked component")."""

import shutil

import pytest

from gusset.app.capture import capture_window
from gusset.app.settings import app_settings
from tests.conftest import REPO
from tests.ui.helpers import open_window
from tests.ui.test_annotations_ui import _bare_part, _click, _tree_click

pytestmark = pytest.mark.gl

SWINGARM = {"datum:swingarm/axle", "datum:swingarm/centre_plane", "datum:swingarm/pivot", "dimension:pivot_to_axle",
            "constraint:axle_parallel", "constraint:axle_on_axis", "constraint:parallel_1", "constraint:coaxial_1",
            "reference:line_1"}
AXLE = {"constraint:axle_on_axis", "constraint:coaxial_1", "datum:swingarm/axle"}


def _empty_spot(w):
    """A point (logical pixels) in the viewport with no part and no mark under it."""
    from PySide6.QtCore import QPoint

    core = w.viewer.core
    r = w.viewer.devicePixelRatioF()
    width, height = core.view.Window().Size()
    for y in range(height - 40, 40, -20):
        for x in range(40, width - 200, 20):
            if core.mark_at(x, y) is not None:
                continue
            core.context.MoveTo(x, y, core.view, False)
            found = core.context.HasDetected()
            core.context.MoveTo(-10000, -10000, core.view, False)
            if not found:
                return QPoint(round(x / r), round(y / r))
    raise AssertionError("no empty spot")


@pytest.mark.pr_ui
def test_a_component_lights_what_relates_to_it(qtbot, tmp_path, evidence_dir):
    root = tmp_path / "swingarm"
    shutil.copytree(REPO / "examples" / "swingarm", root, ignore=shutil.ignore_patterns(".gusset", "exports"))
    with (root / "assembly.py").open("a") as f:
        f.write('ASSEMBLY.line("line_1", "top", near=((-150, -60), (-150, 60)))\n'
                'ASSEMBLY.constrain("parallel_1", "parallel", reference("line_1"), datum("swingarm", "pivot"))\n'
                'ASSEMBLY.constrain("coaxial_1", "coaxial", face("axle", 1), datum("swingarm", "axle"))\n'
                'ASSEMBLY.plane("plane_1", "front", near=60)\n')  # nobody's: never lit
    app_settings().setValue("view/annotations", True)
    app_settings().setValue("view/references", True)
    w = open_window(qtbot, root, count=2)
    try:
        qtbot.waitUntil(lambda: bool(w.assembly and w.assembly.get("ok")), timeout=60000)
        core = w.viewer.core
        ann = core.annotations
        qtbot.waitUntil(lambda: "coaxial_1" in ann.drawn["constraints"], timeout=10000)
        core.set_view("iso")
        core.fit()
        tree = w.tree

        def selected():
            return [r["id"] for r in w.controller.selection]

        # the swing arm's row: its three datums, the dimension, its four constraints and the line one ties it to
        _tree_click(qtbot, w, tree.instance_rows["swingarm"])
        qtbot.waitUntil(lambda: set(tree.related_rows()) == SWINGARM, timeout=5000)
        assert ann.part_related == SWINGARM
        assert selected() == ["swingarm/body"] and core.marks == []  # lit only: not in the agent's selection
        assert "reference:plane_1" not in tree.related and "reference:top" not in tree.related
        # in the viewport each is drawn one step stronger, as under the cursor; the unrelated plane as it was
        for key, want in (("constraint:coaxial_1", "hover"), ("datum:swingarm/pivot", "hover"),
                          ("reference:line_1", "hover"), ("reference:plane_1", None)):
            ann._key = key
            assert ann._state() == want, key
        ann._key = None
        capture_window(w, w.viewer, evidence_dir / "related-swingarm.png")

        # the axle's row: what ties it to the swing arm, and the swing arm's datum at their other end
        _tree_click(qtbot, w, tree.instance_rows["axle"])
        qtbot.waitUntil(lambda: set(tree.related_rows()) == AXLE, timeout=5000)
        assert ann.part_related == AXLE
        capture_window(w, w.viewer, evidence_dir / "related-axle.png")
        tree.scrollToItem(tree.dims_row("constraint:coaxial_1"))
        capture_window(w, w.viewer, evidence_dir / "related-axle-constraints.png")

        # a dimension's row: a mark, not a component, so nothing is lit around it
        _tree_click(qtbot, w, tree.dims_row("dimension:pivot_to_axle"))
        qtbot.waitUntil(lambda: selected() == ["dimension:pivot_to_axle"], timeout=5000)
        assert tree.related == set() and ann.part_related == set()

        # a click on a part in the viewport lights the same as its row; a click on empty space clears it
        pt = _bare_part(w)
        _click(qtbot, w, pt)
        # (a face of it, as a plain click picks)
        qtbot.waitUntil(lambda: len(w.controller.selection) == 1, timeout=5000)
        part = w.controller.selection[0]["component"]
        assert part in ("swingarm", "axle")
        want = SWINGARM if part == "swingarm" else AXLE
        qtbot.waitUntil(lambda: set(tree.related_rows()) == want, timeout=5000)
        assert ann.part_related == want
        _click(qtbot, w, _empty_spot(w))
        qtbot.waitUntil(lambda: selected() == [], timeout=5000)
        assert tree.related == set() and ann.part_related == set()
        capture_window(w, w.viewer, evidence_dir / "related-cleared.png")
    finally:
        w.close()

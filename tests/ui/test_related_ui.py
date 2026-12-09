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
from tests.ui.test_annotations_ui import _bare_part, _click

pytestmark = pytest.mark.gl

SWINGARM = {"datum:swingarm/axle", "datum:swingarm/centre_plane", "datum:swingarm/pivot", "dimension:pivot_to_axle",
            "constraint:axle_parallel", "constraint:axle_on_axis", "constraint:parallel_1", "constraint:coaxial_1",
            "reference:line_1"}
AXLE = {"constraint:axle_on_axis", "constraint:coaxial_1", "datum:swingarm/axle"}


def _select_row(qtbot, w, row, want: str) -> None:
    """A real click on a tree row until the selection is ``want`` (an id); a click Qt drops is clicked again."""
    from PySide6.QtCore import Qt

    w.tree.scrollToItem(row)
    for _ in range(3):
        pos = w.tree.visualItemRect(row).center()
        qtbot.mouseMove(w.tree.viewport(), pos)
        qtbot.mouseClick(w.tree.viewport(), Qt.MouseButton.LeftButton, pos=pos)
        try:
            qtbot.waitUntil(lambda: [r["id"] for r in w.controller.selection] == [want], timeout=2000)
            return
        except Exception:  # noqa: BLE001 - pytest-qt's TimeoutError: the click did not arrive; click again
            continue
    from PySide6.QtWidgets import QApplication

    raise AssertionError(f"{want} not selected: {[r['id'] for r in w.controller.selection]}; tree selected "
                         f"{[i.data(0, Qt.ItemDataRole.UserRole) for i in w.tree.selectedItems()]}, current "
                         f"{w.tree.currentItem() and w.tree.currentItem().data(0, Qt.ItemDataRole.UserRole)}, focus "
                         f"{QApplication.focusWidget()}, active {QApplication.activeWindow()}, at "
                         f"{w.tree.itemAt(w.tree.visualItemRect(row).center()) is row}, popup "
                         f"{QApplication.activePopupWidget()}, modal {QApplication.activeModalWidget()}; viewer: items "
                         f"{[i.name for i in w.viewer.core.items_for(want.split('/')[0])]}, due "
                         f"{getattr(w.viewer.core, '_selection_due', None)}, nsel {w.viewer.core.context.NbSelected()}, "
                         f"dim {w.viewer.core.dimension_mode}, tool {w.viewer.core.reftool.kind}, filters "
                         f"{w.viewer.core.filters}, marks {w.viewer.core.marks}, diff {w.viewer.core.diff_spec}, "
                         f"showing {getattr(w, 'showing_me', None) and w.showing_me.get('key')}")


def _lit(qtbot, w, want: set[str]) -> None:
    """Wait until the tree's related rows and the viewport's lit keys are ``want``; say what they are if not."""
    ann = w.viewer.core.annotations
    try:
        qtbot.waitUntil(lambda: set(w.tree.related_rows()) == want and ann.part_related == want, timeout=5000)
    except Exception as exc:  # noqa: BLE001 - pytest-qt's TimeoutError: say what is lit instead
        raise AssertionError(f"tree {sorted(w.tree.related_rows())}, viewport {sorted(ann.part_related)}, want "
                             f"{sorted(want)}; selection {[r['id'] for r in w.controller.selection]}") from exc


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
    from gusset.activity import LOG

    start = LOG.seq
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
        # a click on a part's row while the window is not active (another window had the focus, as in a long test
        # run) selects the row before it makes it current, the PARTS heading still current: the part is selected
        tree.setCurrentItem(tree.parts_root)
        tree.instance_rows["swingarm"].setSelected(True)
        qtbot.waitUntil(lambda: selected() == ["swingarm/body"], timeout=5000)
        _lit(qtbot, w, SWINGARM)
        w.viewer.clear_selection()
        tree.clear_pick()
        _lit(qtbot, w, set())
        # and a plain click on its row
        _select_row(qtbot, w, tree.instance_rows["swingarm"], "swingarm/body")
        _lit(qtbot, w, SWINGARM)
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
        _select_row(qtbot, w, tree.instance_rows["axle"], "axle/body")
        _lit(qtbot, w, AXLE)
        capture_window(w, w.viewer, evidence_dir / "related-axle.png")
        tree.scrollToItem(tree.dims_row("constraint:coaxial_1"))
        capture_window(w, w.viewer, evidence_dir / "related-axle-constraints.png")

        # a dimension's row: a mark, not a component, so nothing is lit around it
        _select_row(qtbot, w, tree.dims_row("dimension:pivot_to_axle"), "dimension:pivot_to_axle")
        assert tree.related == set() and ann.part_related == set()

        # a click on a part in the viewport lights the same as its row; a click on empty space clears it
        pt = _bare_part(w)
        _click(qtbot, w, pt)
        # (a face of it, as a plain click picks)
        qtbot.waitUntil(lambda: len(w.controller.selection) == 1, timeout=5000)
        part = w.controller.selection[0]["component"]
        assert part in ("swingarm", "axle")
        want = SWINGARM if part == "swingarm" else AXLE
        _lit(qtbot, w, want)
        _click(qtbot, w, _empty_spot(w))
        qtbot.waitUntil(lambda: selected() == [], timeout=5000)
        assert tree.related == set() and ann.part_related == set()
        capture_window(w, w.viewer, evidence_dir / "related-cleared.png")
        errors = [f"{e.source}: {e.message}" for e in LOG.since(start) if e.level == "error"]
        assert not errors, errors  # nothing failed on the way (the Status tab's log)
    finally:
        w.close()

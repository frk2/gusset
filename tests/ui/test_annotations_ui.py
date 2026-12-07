"""Datums, dimensions and constraints in the window: drawn in the viewport on open, listed in the model tree's
DIMENSIONS section, carried along when a component moves, hidden by the view bar's toggle (remembered) and in a
diff."""

import shutil

import pytest

from gusset.app.capture import capture_window
from gusset.app.settings import app_settings
from tests.conftest import REPO
from tests.ui.helpers import open_window

pytestmark = pytest.mark.gl


@pytest.mark.pr_ui
def test_annotations_in_the_window(qtbot, tmp_path, evidence_dir):
    root = tmp_path / "swingarm"
    shutil.copytree(REPO / "examples" / "swingarm", root, ignore=shutil.ignore_patterns(".gusset", "exports"))
    app_settings().setValue("view/annotations", True)
    app_settings().setValue("view/references", True)
    w = open_window(qtbot, root, count=2)
    qtbot.waitUntil(lambda: bool(w.assembly and w.assembly.get("ok")), timeout=60000)
    core = w.viewer.core
    qtbot.waitUntil(lambda: bool(core.annotations.drawn["dimensions"]), timeout=10000)
    assert sorted(core.annotations.drawn["datums"]) == ["swingarm/axle", "swingarm/centre_plane", "swingarm/pivot"]
    assert core.annotations.drawn["dimensions"] == ["pivot_to_axle"]
    assert sorted(core.annotations.drawn["constraints"]) == ["axle_on_axis", "axle_parallel"]
    assert "420.0" in w.tree.dimension_text("dimension:pivot_to_axle")
    assert "holds" in w.tree.dimension_text("constraint:axle_parallel")
    assert "DATUM" in w.tree.dimension_text("datum:swingarm/pivot")
    assert w.tree.dims_root.text(0).startswith("DIMENSIONS  (3")
    capture_window(w, w.viewer, evidence_dir / "annotations-window.png")

    # a component moved (a slider preview): everything is drawn again where it is now
    from OCP.gp import gp_Trsf, gp_Vec

    shown = len(core.annotations.ais)
    shift = gp_Trsf()
    shift.SetTranslation(gp_Vec(0, 0, 40))
    core.set_placements({"axle": shift.Multiplied(core.items["axle"].placement)})
    assert len(core.annotations.ais) == shown and core.annotations.drawn["dimensions"] == ["pivot_to_axle"]

    # Dimensions hides the dimensions and constraints (the datums stay: they are Reference's), remembered
    w.annotations_button.click()
    assert not w.annotations_button.isChecked() and core.annotations.datum_ais
    assert not core.annotations.drawn["dimensions"] and not core.annotations.drawn["constraints"]
    assert app_settings().value("view/annotations", type=bool) is False
    w.annotations_button.click()
    assert core.annotations.drawn["datums"] and core.annotations.drawn["dimensions"]
    # Reference hides the datums and the primary planes, remembered
    assert sorted(core.annotations.drawn["primary"]) == ["front", "right", "top"]
    w.references_button.click()
    assert not core.annotations.datum_ais and not core.annotations.drawn["primary"]
    assert core.annotations.drawn["dimensions"]
    assert app_settings().value("view/references", type=bool) is False
    w.references_button.click()
    assert core.annotations.drawn["datums"] and core.annotations.drawn["primary"]

    # a diff shows the change, not the dimensions
    core.diff_spec = {"mode": "overlay"}
    core._draw_annotations()
    assert not core.annotations.ais and not core.annotations.datum_ais
    core.diff_spec = None
    core._draw_annotations()
    assert core.annotations.drawn["constraints"]
    w.close()


def _tree_click(qtbot, w, row) -> None:
    """A real click on a model tree row."""
    from PySide6.QtCore import Qt

    w.tree.scrollToItem(row)
    pos = w.tree.visualItemRect(row).center()
    qtbot.mouseMove(w.tree.viewport(), pos)
    qtbot.mouseClick(w.tree.viewport(), Qt.MouseButton.LeftButton, pos=pos)


def _over_part(w, key):
    """A point (logical pixels) on one of ``key``'s lines where a part lies behind it: OCCT finds the part there."""
    from PySide6.QtCore import QPoint

    core = w.viewer.core
    segments = core.annotations.segments.get(key) or []
    if key.startswith("joint:"):
        from OCP.gp import gp_Pnt

        from gusset.assembly.pose import joint_parts, mul

        j = next(j for j in core.glyph_joints if j["name"] == key.split(":", 1)[1])
        trsf = mul(core.items[j["a"]["instance"]].trsf(), joint_parts(j)[0])
        segments = [tuple(tuple(getattr(gp_Pnt(*p).Transformed(trsf), c)() for c in "XYZ") for p in seg)
                    for seg in core.glyph_segments[j["name"]]]
    r = w.viewer.devicePixelRatioF()
    for a, b in segments:
        for t in (0.5, 0.3, 0.7, 0.15, 0.85):
            p = [a[i] + (b[i] - a[i]) * t for i in range(3)]
            x, y = core.view.Convert(*p)
            if not (20 < x < core.view.Window().Size()[0] - 160 and 20 < y < core.view.Window().Size()[1] - 20):
                continue
            core.context.MoveTo(x, y, core.view, False)
            behind = core.context.HasDetected() and core._name_of(core.context.DetectedInteractive())
            core.context.MoveTo(-10000, -10000, core.view, False)
            if behind and core.mark_at(x, y) == key:
                return QPoint(round(x / r), round(y / r)), behind
    return None, None


def _bare_part(w):
    """A point (logical pixels) on a part with no datum, dimension or glyph over it."""
    from PySide6.QtCore import QPoint

    core = w.viewer.core
    r = w.viewer.devicePixelRatioF()
    width, height = core.view.Window().Size()
    for y in range(40, height - 40, 15):
        for x in range(40, width - 200, 15):
            if core.mark_at(x, y) is not None:
                continue
            core.context.MoveTo(x, y, core.view, False)
            found = core.context.HasDetected() and core._name_of(core.context.DetectedInteractive())
            core.context.MoveTo(-10000, -10000, core.view, False)
            if found and core.mark_at(x - 12, y) is None and core.mark_at(x + 12, y) is None:
                return QPoint(round(x / r), round(y / r))
    raise AssertionError("no part without a mark over it")


@pytest.mark.pr_ui
def test_select_and_hover_datums_dimensions_and_joints(qtbot, tmp_path, evidence_dir):
    """A click on a datum's, dimension's or joint's row in the model tree selects it as a click on a part's row does:
    drawn in the pick colour and in the agent's selection (its chip). In the viewport the one under the cursor lights
    up as a part does, and wins the hover and the click over the part behind it."""
    from PySide6.QtCore import Qt

    root = tmp_path / "swingarm"
    shutil.copytree(REPO / "examples" / "swingarm", root, ignore=shutil.ignore_patterns(".gusset", "exports"))
    app_settings().setValue("view/annotations", True)
    app_settings().setValue("view/references", True)
    w = open_window(qtbot, root, count=2)
    qtbot.waitUntil(lambda: bool(w.assembly and w.assembly.get("ok")), timeout=60000)
    core = w.viewer.core
    qtbot.waitUntil(lambda: bool(core.annotations.drawn["dimensions"]), timeout=10000)
    if not w.glyph_button.isChecked():
        w.glyph_button.click()
    assert "axle_spin" in core.glyphs
    core.set_view("iso")
    core.fit()

    from PySide6.QtWidgets import QToolButton

    def chips():
        return [c.text() for c in w.agent.chips.findChildren(QToolButton, "chip") if c.isVisible()]

    def selected():
        return [r["id"] for r in w.controller.selection]

    # the model tree: a dimension, a joint and a datum, each selected (pick colour) and in the agent's selection
    for key, row, label in (
            ("dimension:pivot_to_axle", w.tree.dims_row("dimension:pivot_to_axle"), "dimension pivot_to_axle (420.0)"),
            ("joint:axle_spin", w.tree.joint_rows["axle_spin"], "joint axle_spin (revolute)"),
            ("datum:swingarm/pivot", w.tree.dims_row("datum:swingarm/pivot"), "swingarm · pivot")):
        _tree_click(qtbot, w, row)
        qtbot.waitUntil(lambda key=key: selected() == [key], timeout=5000)
        assert core.marks == [key] and w.tree.currentItem() is row
        assert [r["topology"] for r in w.controller.selection] == [key.split(":")[0]]
        assert w.agent.chip_refs == w.controller.selection
        qtbot.waitUntil(lambda: bool(chips()), timeout=5000)
        assert label in chips()[0]
        qtbot.waitUntil(lambda: w.agent.chips.findChild(QToolButton, "chip").width() > 100, timeout=5000)
        if key.startswith("joint:"):
            assert core.annotations.picked == [] and {r for r, _ in core.highlights} == {"swingarm/body", "axle/body"}
        else:
            assert core.annotations.picked == [key] and not core.highlights  # the joint's highlight went
        capture_window(w, w.viewer, evidence_dir / f"select-tree-{key.split(':')[0]}.png")
    ref = w.controller.selection[0]
    assert ref == {"id": "datum:swingarm/pivot", "component": "swingarm", "topology": "datum", "name": "pivot",
                   "kind": "axis", "ref": "swingarm/datum/pivot", "instance": True}
    w.viewer.clear_selection()
    assert selected() == [] and core.marks == [] and core.annotations.picked == []

    # the viewport: each one hovered and clicked where a part lies behind it
    for key in ("datum:swingarm/pivot", "dimension:pivot_to_axle", "joint:axle_spin"):
        pt, behind = _over_part(w, key)
        assert pt is not None, f"no point on {key} in front of a part"
        qtbot.mouseMove(w.viewer, pt)
        qtbot.waitUntil(lambda key=key: core.mark_hover == key, timeout=5000)
        assert not core.context.HasDetected(), f"{behind} lit up behind {key}"
        if not key.startswith("joint:"):
            assert core.annotations.hovered == key
        capture_window(w, w.viewer, evidence_dir / f"hover-{key.split(':')[0]}-over-{behind}.png")
        qtbot.mouseClick(w.viewer, Qt.MouseButton.LeftButton, pos=pt)
        assert selected() == [key], f"the click on {key} picked {selected()} (the part behind: {behind})"
        assert w.tree.currentItem() is (w.tree.joint_rows["axle_spin"] if key.startswith("joint:")
                                        else w.tree.dims_row(key))
        capture_window(w, w.viewer, evidence_dir / f"click-{key.split(':')[0]}-over-{behind}.png")

    # a dimension's tag lights up too; off it, the part under the cursor lights up again
    tag = w.viewer.tag_to_widget("dimension:pivot_to_axle")
    qtbot.mouseMove(w.viewer, tag)
    qtbot.waitUntil(lambda: core.mark_hover == "dimension:pivot_to_axle", timeout=5000)
    capture_window(w, w.viewer, evidence_dir / "hover-dimension-tag.png")
    part = _bare_part(w)
    qtbot.mouseMove(w.viewer, part)
    qtbot.waitUntil(lambda: core.mark_hover is None, timeout=5000)
    assert core.annotations.hovered is None and core.context.HasDetected()

    # Ctrl adds a dimension to a part's selection; a plain click on the part leaves the part alone
    qtbot.mouseClick(w.viewer, Qt.MouseButton.LeftButton, pos=part)
    assert selected() and all("/" in s and ":" not in s for s in selected())
    qtbot.mouseClick(w.viewer, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.ControlModifier, pos=tag)
    assert selected()[-1] == "dimension:pivot_to_axle" and len(selected()) == 2
    w.close()

"""Datums, dimensions and constraints in the window: drawn in the viewport on open, listed in the model tree's
DIMENSIONS section, carried along when a component moves, hidden by the view bar's toggle (remembered) and in a
diff."""

import shutil

import pytest
from PySide6.QtCore import QSettings

from gusset.app.capture import capture_window
from tests.conftest import REPO
from tests.ui.helpers import open_window

pytestmark = pytest.mark.gl


@pytest.mark.pr_ui
def test_annotations_in_the_window(qtbot, tmp_path, evidence_dir):
    root = tmp_path / "swingarm"
    shutil.copytree(REPO / "examples" / "swingarm", root, ignore=shutil.ignore_patterns(".gusset", "exports"))
    QSettings("Gusset", "Gusset").setValue("view/annotations", True)
    QSettings("Gusset", "Gusset").setValue("view/references", True)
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
    assert QSettings("Gusset", "Gusset").value("view/annotations", type=bool) is False
    w.annotations_button.click()
    assert core.annotations.drawn["datums"] and core.annotations.drawn["dimensions"]
    # Reference hides the datums and the primary planes, remembered
    assert sorted(core.annotations.drawn["primary"]) == ["front", "right", "top"]
    w.references_button.click()
    assert not core.annotations.datum_ais and not core.annotations.drawn["primary"]
    assert core.annotations.drawn["dimensions"]
    assert QSettings("Gusset", "Gusset").value("view/references", type=bool) is False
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

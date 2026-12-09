"""One change of a diff shown alone: the parts around it turn a little see-through (never hidden), so a change
inside the assembly (a shaft's groove in its bearing and plate) or inside a part (a wider bore) shows through
them; the parts the change is about stay solid; every change again puts them back. Runs against the mock CLI."""

import pytest
from PySide6.QtCore import Qt

from gusset.app.capture import capture_window
from tests.ui.helpers import open_window

pytestmark = pytest.mark.gl


def _transparency(core, name: str) -> float:
    return core.ais[name].Transparency()


def _views(w, core, path) -> None:
    """The focused change as the glide frames it, and from a step back (the bearing framed, iso)."""
    w.viewer.stop_glide()
    core.render_png(path.with_name(path.stem + "-framed.png"), 900, 640)
    keep = core.camera()
    core.fit_to(["bearing"], redraw=False)
    core.render_png(path.with_name(path.stem + "-near.png"), 900, 640)
    core.show_camera(keep, keep, 1.0)


@pytest.mark.pr_ui
def test_focused_change_dims_the_parts_around_it(qtbot, demo_project, fake_cli, evidence_dir):
    from gusset.app.viewer import FOCUS_AROUND

    w = open_window(qtbot, demo_project)
    w.resize(1600, 1000)
    call = w.controller.call_tool
    call("edit_part", {"name": "shaft", "find": "t.flat(43, 52",
                       "replace": "t.groove(z=5, width=1.1, depth=0.6)\nt.flat(43, 52"})
    call("edit_part", {"name": "base_plate", "find": "top.drill(14, through=True)",
                       "replace": "top.drill(16, through=True)"})
    call("propose_task", {"title": "Shaft seal groove and wider clearance", "changes": [
        {"part": "shaft", "what": "Seal groove at z = 5, inside the bearing"},
        {"part": "base_plate", "what": "Shaft clearance Ø14 → Ø16"},
    ]})
    w.show_task_diff("T-1")
    qtbot.waitUntil(lambda: w.diff is not None and w.viewer.core.diff_spec is not None, timeout=60000)
    core = w.viewer.core
    capture_window(w, w.viewer, evidence_dir / "focus-all-changes.png")
    assert {"shaft", "base_plate"} <= set(core._diff_swapped)
    keys = {it["text"]: it["key"] for it in w.diff_list.items}
    groove = keys["Seal groove at z = 5, inside the bearing"]
    bore = keys["Shaft clearance Ø14 → Ø16"]
    # every change: the diffed parts solid, the rest of the assembly at the slider's 85 %
    assert _transparency(core, "shaft") == pytest.approx(0.0)
    assert _transparency(core, "base_plate") == pytest.approx(0.0)

    # the groove's row clicked: the plate around it (a diffed part) and the bearing see-through, the shaft solid
    row = [it["key"] for it in w.diff_list.items].index(groove)
    rect = w.diff_list.list.visualItemRect(w.diff_list.list.item(row))
    qtbot.mouseClick(w.diff_list.list.viewport(), Qt.MouseButton.LeftButton, pos=rect.center())
    assert w.diff["focus"] == groove
    qtbot.wait(400)  # the glide
    capture_window(w, w.viewer, evidence_dir / "focus-groove.png")
    _views(w, core, evidence_dir / "focus-groove.png")
    assert FOCUS_AROUND == pytest.approx(0.5)  # a little see-through, never hidden (option A, 2026-12-09)
    assert _transparency(core, "shaft") == pytest.approx(0.0)
    assert _transparency(core, "base_plate") == pytest.approx(FOCUS_AROUND)
    assert _transparency(core, "bearing") == pytest.approx(0.85, abs=0.01)  # the slider's, when fainter
    # the slider set solid: the rest of the assembly is still see-through around the change
    w.diff_bar.context.setValue(100)
    assert _transparency(core, "bearing") == pytest.approx(FOCUS_AROUND)
    assert _transparency(core, "base_plate") == pytest.approx(FOCUS_AROUND)
    w.diff_bar.context.setValue(15)

    # the bore alone: a change inside the plate, the shaft in it see-through
    w.focus_change(bore)
    qtbot.wait(400)
    capture_window(w, w.viewer, evidence_dir / "focus-bore.png")
    _views(w, core, evidence_dir / "focus-bore.png")
    assert _transparency(core, "base_plate") == pytest.approx(0.0)
    assert _transparency(core, "shaft") == pytest.approx(FOCUS_AROUND)

    # every change again (Esc): solid
    w.viewer.setFocus()
    qtbot.keyClick(w.viewer, Qt.Key.Key_Escape)
    assert w.diff["focus"] is None
    assert _transparency(core, "shaft") == pytest.approx(0.0)
    assert _transparency(core, "base_plate") == pytest.approx(0.0)
    w.close()

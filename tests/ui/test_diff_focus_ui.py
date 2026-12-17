"""One change of a diff shown alone: a fly-in as every zoom onto one thing makes (app/flyin.py, asked for by Faraz on
2026-12-10): as close as a joining part's, iso to the face of the part it is in, and the parts in its way turn
see-through grey, so a change inside the assembly (a shaft's groove in its bearing and plate) or inside a part (a
wider bore) shows through them; the parts the change is about stay solid; every change again puts them back. Runs
against the mock CLI."""

import math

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


def _in_its_way(core, about: str) -> dict[str, float]:
    """What the change shown alone found in its way: each see-through grey, at least the fly-in's amount; the part
    the change is about never among them, and solid."""
    from gusset.app.flyin import SEE_THROUGH

    way = dict(core.guide_faded)
    assert way and about not in way, way
    for name in way:
        assert _transparency(core, name) >= SEE_THROUGH - 0.01, name
    assert _transparency(core, about) == pytest.approx(0.0)
    return way


def _iso_to_flat_face(core, about: str) -> None:
    """The camera looks at the changed part's largest flat face at the iso angle, 54.7°."""
    n = core.flat_face([about])
    d = core.view.Camera().Direction()
    cos = abs(d.X() * n[0] + d.Y() * n[1] + d.Z() * n[2])
    assert math.degrees(math.acos(min(1.0, cos))) == pytest.approx(math.degrees(math.acos(1 / math.sqrt(3))), abs=1.0)


@pytest.mark.pr_ui
def test_focused_change_flies_in_through_the_parts_in_its_way(qtbot, demo_project, fake_cli, evidence_dir):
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

    # the groove's row clicked: the camera flies in iso to the shaft's face, the bearing round the groove (in its
    # way) see-through, the shaft solid
    row = [it["key"] for it in w.diff_list.items].index(groove)
    rect = w.diff_list.list.visualItemRect(w.diff_list.list.item(row))
    qtbot.mouseClick(w.diff_list.list.viewport(), Qt.MouseButton.LeftButton, pos=rect.center())
    assert w.diff_list.parents[w.diff["focus"]] == groove
    qtbot.waitUntil(lambda: not w.viewer.gliding, timeout=5000)
    capture_window(w, w.viewer, evidence_dir / "focus-groove.png")
    _iso_to_flat_face(core, "shaft")
    way = _in_its_way(core, "shaft")
    assert "bearing" in way
    _views(w, core, evidence_dir / "focus-groove.png")
    # the slider set solid: what is in its way is still see-through, the rest solid
    w.diff_bar.context.setValue(100)
    assert _in_its_way(core, "shaft") == way
    assert all(_transparency(core, n) == pytest.approx(0.0) for n in core.ais
               if n not in way and core.context.IsDisplayed(core.ais[n]))
    w.diff_bar.context.setValue(15)

    # the bore alone: a change inside the plate, the shaft in it see-through
    w.focus_change(bore)
    qtbot.waitUntil(lambda: not w.viewer.gliding, timeout=5000)
    capture_window(w, w.viewer, evidence_dir / "focus-bore.png")
    _iso_to_flat_face(core, "base_plate")
    assert "shaft" in _in_its_way(core, "base_plate")
    _views(w, core, evidence_dir / "focus-bore.png")

    # every change again (Esc): solid
    w.viewer.setFocus()
    qtbot.keyClick(w.viewer, Qt.Key.Key_Escape)
    assert w.diff["focus"] is None
    assert not core.guide_faded
    assert _transparency(core, "shaft") == pytest.approx(0.0)
    assert _transparency(core, "base_plate") == pytest.approx(0.0)
    w.close()


def _through(core, path, points) -> float:
    """How much the shaft shows through what is in front of it at ``points`` (world): the mean change (0..255) of
    those pixels between the view as it is and the view without the shaft."""
    from PySide6.QtGui import QImage

    width, height = (int(v) for v in core.window.Size())
    shaft = core.ais["shaft"]
    with_shaft = QImage(str(core.render_png(path, width, height)))
    core.context.Erase(shaft, False)
    without = QImage(str(core.render_png(path.with_name(path.stem + "-no-shaft.png"), width, height)))
    core.context.Display(shaft, False)
    core.redraw()
    change = []
    for p in points:
        x, y = core.project("", p)
        for dx in (-2, 0, 2):
            for dy in (-2, 0, 2):
                a, b = with_shaft.pixelColor(x + dx, y + dy), without.pixelColor(x + dx, y + dy)
                change.append((abs(a.red() - b.red()) + abs(a.green() - b.green()) + abs(a.blue() - b.blue())) / 3)
    return sum(change) / len(change)


@pytest.mark.pr_ui
def test_focused_change_shows_through_a_metal_part_in_its_way(qtbot, demo_project, fake_cli, evidence_dir):
    """A part in the way of the change shown alone (the steel bearing round the shaft's groove) is see-through grey,
    not its own finish: a metal finish adds the studio's reflections whatever its transparency, so it hid the groove
    as if solid. From the fly-in's camera the groove shows through it."""
    from gusset.app.viewer import CONTEXT_FINISH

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
    groove = next(it["key"] for it in w.diff_list.items if it["text"].startswith("Seal groove"))
    w.focus_change(groove)
    qtbot.waitUntil(lambda: not w.viewer.gliding, timeout=5000)
    bearing = core.ais["bearing"]
    assert "bearing" in core.guide_faded
    assert bearing.Transparency() >= 0.79
    # the bearing wears the see-through grey, not its steel finish (metallic, which stays opaque-looking)
    pbr = bearing.Attributes().ShadingAspect().Material().PBRMaterial()
    assert pbr.Metallic() == pytest.approx(CONTEXT_FINISH["metallic"])
    assert [round(c, 3) for c in (pbr.Color().GetRGB().Red(), pbr.Color().GetRGB().Green())] == \
        [round(c, 3) for c in CONTEXT_FINISH["color"][:2]]
    # the shaft inside the bearing shows through it, seen from where the camera flew
    shaft_box, bearing_box = core._world_box("shaft"), core._world_box("bearing")
    lo = [max(a, b) for a, b in zip((shaft_box.CornerMin().X(), shaft_box.CornerMin().Y(), shaft_box.CornerMin().Z()),
                                    (bearing_box.CornerMin().X(), bearing_box.CornerMin().Y(),
                                     bearing_box.CornerMin().Z()), strict=True)]
    hi = [min(a, b) for a, b in zip((shaft_box.CornerMax().X(), shaft_box.CornerMax().Y(), shaft_box.CornerMax().Z()),
                                    (bearing_box.CornerMax().X(), bearing_box.CornerMax().Y(),
                                     bearing_box.CornerMax().Z()), strict=True)]
    # on the shaft's axis near the bearing's top, above the groove (whose material is drawn over everything)
    points = [((lo[0] + hi[0]) / 2, (lo[1] + hi[1]) / 2, lo[2] + f * (hi[2] - lo[2])) for f in (0.85, 0.95)]
    core.diff_callouts.clear()  # the change's note sits on the groove: measure the model, not its balloon
    through = _through(core, evidence_dir / "focus-groove-through.png", points)
    assert through > 12, f"the shaft barely shows through the bearing in its way ({through:.1f} of 255)"
    w.close()

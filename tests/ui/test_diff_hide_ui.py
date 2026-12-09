"""Hide and Isolate in a task's diff, as in the viewport: right-click a part of the diff → Hide or Isolate; while a
part is isolated, right-click → Unisolate shows again what Isolate hid. The diff hides parts on its own: it opens
with every part shown, and the model's hidden parts come back when it ends. Runs against the mock CLI."""

import pytest

from gusset.app import visibility
from gusset.app.capture import capture_window
from tests.ui.helpers import open_window
from tests.ui.test_visibility_ui import _menu_picture, _on_part, _shown_menu

pytestmark = pytest.mark.gl


def _shown(core) -> set[str]:
    """The scene instances the viewport draws."""
    return {n for n, ais in core.ais.items() if core.context.IsDisplayed(ais)}


def _pick(w, qtbot, key: str, at: tuple[int, int], action: str, picture=None) -> list[str]:
    """Right-click at ``at`` (expecting ``key`` there), trigger ``action`` in the scene menu; the menu's texts."""
    assert w.viewer.right_click_at(*at) == key
    menu = _shown_menu(w, qtbot, "sceneMenu")
    texts = [a.text() for a in menu.actions()]
    if picture is not None:
        _menu_picture(w, menu, picture)
    next(a for a in menu.actions() if a.text() == action).trigger()
    menu.close()
    return texts


@pytest.mark.pr_ui
def test_hide_isolate_and_unisolate_in_a_task_diff(qtbot, demo_project, fake_cli, evidence_dir):
    w = open_window(qtbot, demo_project)
    w.resize(1600, 1000)
    core = w.viewer.core
    qtbot.waitUntil(lambda: "knob" in core.items, timeout=60000)

    # Isolate and Unisolate in the model: Unisolate shows what Isolate hid, not what was hidden before
    w.hide(["part:knob"])
    w.scene_menu("part:bracket", None).actions()[1].trigger()  # Isolate bracket
    assert set(core.items) == {"bracket"}
    texts = [a.text() for a in w.scene_menu("", None).actions()]
    assert texts[:2] == ["Unisolate bracket", ""] and texts[2].startswith("Show all hidden")
    w.unisolate()
    assert "knob" not in core.items and {"bracket", "shaft", "base_plate", "bearing"} <= set(core.items)
    assert w.isolated is None and w.hidden == {"part:knob"}
    assert [a.text() for a in w.scene_menu("", None).actions()] == ["Show all hidden (1)"]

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
    qtbot.waitUntil(lambda: w.diff is not None and core.diff_spec is not None, timeout=60000)
    # the diff opens with every part shown: the model's hidden knob too
    assert "knob" in _shown(core) and w.tree.eyes["part:knob"] == "shown"
    assert not core.diff_spec.get("user_hidden")
    bubbles = len(core.diff_callouts.pins)
    assert bubbles == 2
    capture_window(w, w.viewer, evidence_dir / "diff-hide-0-task-diff.png")

    # Hide a part around the changes: right-click → Hide bearing
    texts = _pick(w, qtbot, "part:bearing", _on_part(w, "bearing"), "Hide bearing",
                  evidence_dir / "diff-hide-1-right-click-bearing.png")
    assert texts == ["Hide bearing", "Isolate bearing", "", "Show all hidden (0)"]
    assert "bearing" not in _shown(core) and {"shaft", "base_plate"} <= _shown(core)
    assert w.tree.eyes["part:bearing"] == "hidden"
    assert visibility.load(demo_project) == {"part:knob"}  # the diff's own: not saved
    capture_window(w, w.viewer, evidence_dir / "diff-hide-2-bearing-hidden.png")

    # Isolate a changed part (the diff's build in its place): only the shaft, and only its change's bubble
    texts = _pick(w, qtbot, "part:shaft", _on_part(w, "shaft"), "Isolate shaft",
                  evidence_dir / "diff-hide-3-right-click-shaft.png")
    assert texts == ["Hide shaft", "Isolate shaft", "", "Show all hidden (1)"]
    assert _shown(core) == {"shaft"}
    assert "base_plate" in core.diff_spec["user_hidden"] and "shaft" not in core.diff_spec["user_hidden"]
    assert len(core.diff_callouts.pins) == 1  # the plate's bore change went with the plate
    core.fit_diff(margin=0.2)
    capture_window(w, w.viewer, evidence_dir / "diff-hide-4-shaft-isolated.png")

    # right-click on nothing → Unisolate: what Isolate hid comes back, the bearing hidden before stays hidden
    texts = _pick(w, qtbot, "", (3, w.viewer.height() - 3), "Unisolate shaft",
                  evidence_dir / "diff-hide-5-right-click-unisolate.png")
    assert texts[:2] == ["Unisolate shaft", ""]
    assert "bearing" not in _shown(core) and {"shaft", "base_plate", "knob", "bracket"} <= _shown(core)
    assert len(core.diff_callouts.pins) == bubbles
    assert w.isolated is None
    capture_window(w, w.viewer, evidence_dir / "diff-hide-6-unisolated.png")

    # H hides the selection in the diff too
    w.viewer.select_body("base_plate")
    w.act_hide.trigger()
    assert "base_plate" not in _shown(core) and "base_plate" in core.diff_spec["user_hidden"]

    # the diff ends: the model's own hidden parts again, the diff's gone
    w.exit_diff()
    assert w.hidden == {"part:knob"} and visibility.load(demo_project) == {"part:knob"}
    assert "knob" not in core.items and {"bearing", "base_plate", "shaft"} <= set(core.items)
    assert w.tree.eyes["part:bearing"] == "shown" and w.tree.eyes["part:knob"] == "hidden"
    w.close()

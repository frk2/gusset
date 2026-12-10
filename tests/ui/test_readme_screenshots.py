"""The README's screenshots (docs/images/), taken from the bundled examples with the mock CLI (tests/fake_claude.py)
and McMaster-Carr's stand-in client (made-up parts): no user project, no network. Skipped unless
GUSSET_README_SHOTS is set:

    GUSSET_README_SHOTS=1 GUSSET_VIEW_QUALITY=high QT_SCALE_FACTOR=2 \
        xvfb-run -a -s "-screen 0 3200x2000x24" uv run pytest tests/ui/test_readme_screenshots.py

Look at each picture before you commit it."""

import math
import os
from pathlib import Path

import pytest
from PySide6.QtCore import Qt, QUrl
from PySide6.QtWidgets import QApplication

from gusset.app.capture import capture_window
from tests.ui.helpers import open_window, review_buttons
from tests.ui.test_diff_ui import run_turn

pytestmark = [pytest.mark.gl, pytest.mark.skipif(not os.environ.get("GUSSET_README_SHOTS"),
                                                 reason="writes the README's screenshots (GUSSET_README_SHOTS=1)")]

REPO = Path(__file__).resolve().parents[2]
OUT = REPO / "docs" / "images"
EXAMPLES = REPO / "examples"
SIZE = (1440, 860)  # logical pixels: at QT_SCALE_FACTOR=2, a picture that stays legible at GitHub's page width


def _shot(w, name: str) -> None:
    """The window as shown, less what only a test run says: the mock CLI's model line, its stock brief, the turn's
    0.0 s and the software renderer's name."""
    OUT.mkdir(parents=True, exist_ok=True)
    entries = w.agent.entries
    entries[:] = [e for e in entries if not (e.get("role") == "info" or "Do what the user asked" in str(e.get("text")))]
    w.agent._render()
    w.gl_label.setText("")
    QApplication.processEvents()
    capture_window(w, w.viewer, OUT / name)


def test_task_with_show_me(qtbot, demo_project, fake_cli):
    w = open_window(qtbot, demo_project)
    w.resize(*SIZE)
    qtbot.waitUntil(lambda: w.session.status is not None and w.session.status.ok, timeout=20000)
    run_turn(qtbot, w, "Make the bracket's cable hole fit an M8 cable gland, and show me on your scratchpad")
    qtbot.waitUntil(lambda: (w.controller.tasks.get("T-1") or {}).get("status") == "proposed", timeout=60000)
    qtbot.wait(500)
    assert 'href="gusset:view/hole"' in w.agent.transcript.toHtml()
    w.agent.transcript.anchorClicked.emit(QUrl("gusset:view/hole"))
    qtbot.waitUntil(lambda: w.viewer.core.show_me_state is not None and not w.viewer.gliding, timeout=10000)
    qtbot.wait(1000)
    _shot(w, "show-me.png")


def test_markup(qtbot, demo_project, fake_cli):
    w = open_window(qtbot, demo_project)
    w.resize(*SIZE)
    qtbot.waitUntil(lambda: bool(w.assembly and w.assembly.get("ok")), timeout=60000)
    w.activateWindow()
    qtbot.waitUntil(w.isActiveWindow)
    w.viewer.setFocus()
    qtbot.keyClick(w.viewer, Qt.Key.Key_M)
    core = w.viewer.core
    assert core.markup_mode
    x, y = w.viewer.point_to_widget("bracket", (0, 0, 18)).toTuple()
    w.viewer.stroke_at([(x - 22 + 7 * i, y + (i % 3)) for i in range(11)])
    cx, cy = x - 66, y + 2  # the wall's top corner, beside the hole
    w.viewer.stroke_at([(cx + round(26 * math.cos(2 * math.pi * i / 30 + 2.2)), cy + round(20 * math.sin(2 * math.pi * i / 30 + 2.2)))
                        for i in range(33)])
    assert [m["label"] for m in core.markup.marks] == ["1", "2"]
    w.agent.input.setPlainText("1: make this hole fit an M8 cable gland; 2: round off this corner, R3")
    qtbot.wait(500)
    _shot(w, "markup.png")


def test_task_diff(qtbot, demo_project, fake_cli):
    w = open_window(qtbot, demo_project)
    w.resize(*SIZE)
    qtbot.waitUntil(lambda: w.session.status is not None and w.session.status.ok, timeout=20000)
    run_turn(qtbot, w, "Gland, grip and knob: make room for an M8 cable gland, soften the knob's top edge and give "
                       "the knob a quarter turn")
    qtbot.waitUntil(lambda: (w.controller.tasks.get("T-1") or {}).get("status") == "proposed", timeout=60000)
    qtbot.waitUntil(lambda: "taskdiff" in review_buttons(w.agent), timeout=5000)
    qtbot.mouseClick(review_buttons(w.agent)["taskdiff"], Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: w.diff is not None and w.viewer.core.diff_spec is not None, timeout=60000)
    qtbot.wait(1000)
    _shot(w, "task-diff.png")


def test_mcmaster_search(qtbot, demo_project, my_library, fake_cli, no_mcmaster, mcmaster_standin):
    w = open_window(qtbot, demo_project)
    w.resize(*SIZE)
    panel = w.components
    w.act_components.trigger()
    qtbot.waitUntil(lambda: panel.isVisible(), timeout=5000)
    w.resizeDocks([w.components_dock], [440], Qt.Orientation.Horizontal)
    panel.search_box.setText("flanged bushing")
    panel.run_search()
    qtbot.keyClick(panel.search_box, Qt.Key.Key_Return)
    qtbot.waitUntil(lambda: bool(panel.hit_rows("mcmaster")), timeout=30000)
    qtbot.wait(800)
    _shot(w, "mcmaster.png")


def test_dfm(qtbot, violations_project, fake_cli):
    w = open_window(qtbot, violations_project, count=11)
    w.resize(*SIZE)
    w.tree.setCurrentItem(w.tree.rows["sheet_bends"])
    panel = w.process_panel
    i = next(n for n, r in enumerate(panel.rows) if r.get("rule") == "sheet.hole_to_bend" and r.get("refs"))
    row = panel.findings.topLevelItem(i)
    panel.findings.scrollToItem(row)
    qtbot.wait(50)
    qtbot.mouseClick(panel.findings.viewport(), Qt.MouseButton.LeftButton,
                     pos=panel.findings.visualItemRect(row).center())
    qtbot.waitUntil(lambda: bool(w.viewer.core.highlights) and not w.viewer.gliding, timeout=10000)
    w.viewer.core.fit_to(["sheet_bends"])
    qtbot.wait(1000)
    _shot(w, "dfm.png")


LAYOUT = '''from gusset.assembly import *

ASSEMBLY = Assembly("Swing arm layout")

ASSEMBLY.axis("pivot", "front", near=(150, 380))
ASSEMBLY.axis("axle", "front", near=(-260, 290))
ASSEMBLY.point("shock", "front", near=(0, 480))

ASSEMBLY.dimension("pivot_height", reference("pivot"), reference("top"), value=380)
ASSEMBLY.dimension("pivot_from_frame", reference("pivot"), reference("right"), value=150)
ASSEMBLY.dimension("pivot_to_axle", reference("pivot"), reference("axle"), value=420)
ASSEMBLY.dimension("axle_height", reference("axle"), reference("top"), value=290)
ASSEMBLY.dimension("shock_to_pivot", reference("shock"), reference("pivot"), value=180)
ASSEMBLY.dimension("shock_to_axle", reference("shock"), reference("axle"), value=320)
'''


def test_references(qtbot, tmp_path):
    """A swing arm's layout set out before any part: pivot and axle axes and a shock mount, placed by driving
    dimensions from the ground (Top) and the frame (Right)."""
    from gusset.app.settings import app_settings

    root = tmp_path / "layout"
    for d in ("parts", "components"):
        (root / d).mkdir(parents=True)
    (root / "gusset.toml").write_text('[project]\nname = "Swing arm layout"\nunits = "mm"\n', encoding="utf-8")
    (root / "assembly.py").write_text(LAYOUT, encoding="utf-8")
    settings = app_settings()
    settings.setValue("view/annotations", True)
    settings.setValue("view/references", True)
    from gusset.app.window import MainWindow

    w = MainWindow()
    qtbot.addWidget(w)
    w.show()
    qtbot.waitExposed(w)
    w.open_project(root)
    w.resize(*SIZE)
    qtbot.waitUntil(lambda: w.viewer.core is not None and bool(w.assembly) and not w._first_load
                    and len(w.viewer.core.annotations.drawn["dimensions"]) == 6, timeout=120000)
    dims = {d["name"]: d for d in w.assembly["annotations"]["dimensions"]}
    assert all(d["status"] == "ok" for d in dims.values()), dims
    from OCP.gp import gp_Pnt, gp_Vec

    core = w.viewer.core
    core.set_view("front")
    cam = core.view.Camera()
    shift = gp_Vec(cam.Center(), gp_Pnt(-55, 0, 265))  # the layout and the origin below it, filling the view
    cam.SetEyeAndCenter(cam.Eye().Translated(shift), cam.Center().Translated(shift))
    cam.SetScale(690)
    core.view.ZFitAll()
    core.redraw()
    qtbot.wait(1500)
    _shot(w, "references.png")


def test_live_check(qtbot, demo_project, fake_cli, oshcut_api, monkeypatch):
    """The Manufacturers tab after Check live at OSH Cut (the test stand-in for its API: made-up finding and price)."""
    from gusset.app import maker_dialog
    from tests.fixtures.mock_makers import NARROW

    monkeypatch.setattr(maker_dialog, "ask_live_consent", lambda parent, name, part: True)
    oshcut_api.findings = [NARROW]
    w = open_window(qtbot, demo_project)
    w.resize(*SIZE)
    w.tree.setCurrentItem(w.tree.instance_rows["bracket"])
    w.process_panel._on_link("maker:change")
    dlg = w.makers_panel
    qtbot.waitUntil(lambda: dlg.table.rowCount() > 3 and dlg.running is None, timeout=120000)
    names = [dlg.table.item(i, 0).text().split("  ")[0] for i in range(dlg.table.rowCount())]
    dlg.table.selectRow(names.index("OSH Cut"))
    dlg.check.click()
    qtbot.waitUntil(lambda: "oshcut" in dlg.live, timeout=60000)
    assert "Narrow features" in dlg.detail.text()
    w.center.setSizes([380, 480])
    qtbot.wait(1000)
    _shot(w, "live-check.png")


def test_diff_focus(qtbot, demo_project, fake_cli):
    """One change of a task's diff framed alone, the parts around it see-through."""
    w = open_window(qtbot, demo_project)
    w.resize(*SIZE)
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
    keys = {it["text"]: it["key"] for it in w.diff_list.items}
    w.focus_change(keys["Seal groove at z = 5, inside the bearing"])
    qtbot.waitUntil(lambda: not w.viewer.gliding, timeout=10000)
    w.viewer.core.set_view("iso")
    w.viewer.core.fit_to(["bearing"])  # a step back: the groove inside the bearing, the plate around it
    qtbot.wait(1000)
    _shot(w, "diff-focus.png")


def test_bridge(qtbot, bridge_project, fake_cli):
    """Bridge: three variants on different processes, one shown as a ghost."""
    from tests.ui.helpers import wait_agents
    from tests.ui.test_bridge_ui import PROMPT, frame_bridge, select_bearing_and_plate_top

    w = open_window(qtbot, bridge_project, count=3)
    w.resize(*SIZE)
    qtbot.waitUntil(lambda: bool(w.assembly) and w.session.status is not None and w.session.status.ok,
                    timeout=30000)
    select_bearing_and_plate_top(w)
    w.agent.input.setPlainText(PROMPT)
    w.selection_bar.bridge.click()
    wait_agents(qtbot, w, 300000)
    qtbot.waitUntil(lambda: len(w.agent.variants.cards) == 3, timeout=30000)
    w.viewer.clear_selection()
    w.agent.variants.cards["A"].clicked.emit("A")
    frame_bridge(w)
    qtbot.wait(1000)
    _shot(w, "bridge.png")

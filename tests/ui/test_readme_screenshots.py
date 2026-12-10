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


def test_swingarm(qtbot, tmp_path):
    import shutil

    root = tmp_path / "swingarm"
    shutil.copytree(EXAMPLES / "swingarm", root, ignore=shutil.ignore_patterns(".gusset", "exports"))
    w = open_window(qtbot, root, count=1)
    w.resize(*SIZE)
    qtbot.waitUntil(lambda: bool(w.assembly), timeout=120000)
    qtbot.wait(1500)
    _shot(w, "swingarm.png")

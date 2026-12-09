"""The Checks panel and the status bar in the model tree's words (decided with Faraz on 2026-12-09): "floating" only
for a component nothing holds; one its dimensions or constraints partly hold is "constrained · 3 DOF", one joined to
a floating one "on floating cart · 7 DOF", one they hold fully "fully constrained"."""

import shutil

import pytest

from gusset.app.capture import capture_window
from gusset.app.settings import app_settings
from tests.assembly.cases import HEAD
from tests.conftest import REPO
from tests.ui.test_tree_dof_ui import BODY

pytestmark = pytest.mark.gl


def _grab(widget, path):
    path.parent.mkdir(parents=True, exist_ok=True)
    widget.grab().save(str(path))


@pytest.mark.pr_ui
def test_checks_and_status_bar_call_only_what_nothing_holds_floating(qtbot, tmp_path, evidence_dir, kernel,
                                                                     my_library):
    from gusset.app.window import MainWindow

    root = tmp_path / "dof"
    shutil.copytree(REPO / "examples" / "assembly_problems", root, ignore=shutil.ignore_patterns(".gusset", "exports"))
    (root / "assembly.py").write_text(HEAD + BODY, encoding="utf-8")
    app_settings().setValue("view/annotations", True)
    w = MainWindow()
    qtbot.addWidget(w)
    w.show()
    qtbot.waitExposed(w)
    w.open_project(root)
    qtbot.waitUntil(lambda: bool(w.assembly and w.assembly.get("ok")) and not w._first_load
                    and not w.assembly.get("pending"), timeout=90000)
    w.resize(1500, 950)
    out = evidence_dir / "checks-dof"

    # the Checks panel: its header counts only what nothing holds; each finding says what holds its component
    w.bottom_tabs.setCurrentWidget(w.assembly_panel)
    text = w.assembly_panel.toPlainText()
    # each finding's message (the Check column keeps the rule's ID, assembly.floating)
    rows = {m.split(" ")[0]: m for m in (r.split(" | ")[1] for r in text.splitlines() if "assembly.floating" in r)}
    assert "2 floating" in w.assembly_panel.header.text(), w.assembly_panel.header.text()
    assert "loose is floating: nothing holds it" in rows["loose"] and "cart is floating" in rows["cart"], rows
    assert "block is constrained · 3 DOF" in rows["block"] and "floating" not in rows["block"], rows
    assert "wheel is on floating cart · 7 DOF" in rows["wheel"], rows
    assert "seated is fully constrained" in rows["seated"] and "floating" not in rows["seated"], rows
    assert not any(n in rows for n in ("arm", "lever")), rows  # the hinged arm and what rides on it are grounded
    dof = next(r for r in text.splitlines() if "assembly.dof" in r)
    assert "hinge revolute 1" in dof and "floating" not in dof, dof
    w.center.setSizes([250, 650])  # room for every finding in the picture
    qtbot.wait(100)
    _grab(w.bottom_tabs, out / "1-checks-panel.png")

    # the status bar after a drop in: the new bearing and the loose parts float; block and wheel say their DOF
    panel = w.components
    w.act_components.trigger()
    qtbot.waitUntil(lambda: panel.isVisible(), timeout=5000)
    panel.search_box.setText("deep groove bearing 10 mm bore sealed")
    qtbot.waitUntil(lambda: len(panel.rows) >= 1, timeout=5000)
    panel.rows[0].drop.click()
    qtbot.waitUntil(lambda: getattr(w, "last_placed", None) is not None, timeout=60000)
    msg = w.statusBar().currentMessage()
    assert "floating: " in msg and "loose" in msg.split("floating: ")[1].split(";")[0], msg
    assert "block constrained · 3 DOF" in msg and "wheel on floating cart · 7 DOF" in msg, msg
    assert "block" not in msg.split("floating: ")[1].split(";")[0], msg
    capture_window(w, w.viewer, out / "2-window-status-bar.png")
    _grab(w.statusBar(), out / "3-status-bar.png")
    w.close()

"""Assembly UI: instances and joints in the tree, the Mate flow, joint sliders and animation,
joint glyphs, and DOF / interference results that highlight when clicked. Mate and Keep pose are
shortcuts: the mock CLI makes the change in a task, which the test approves."""

import shutil
from pathlib import Path

import pytest
from PySide6.QtCore import QPoint, Qt

from gusset import topology
from gusset.app.capture import capture_window
from gusset.geometry import indexed_map
from tests.conftest import REPO, read_log
from tests.ui.helpers import Resizes, approve_task, click_point, open_window, wait_agents

pytestmark = pytest.mark.gl


@pytest.mark.pr_ui
def test_joint_slider_distinguishes_preview_from_commit(qtbot):
    from gusset.app.assembly_panels import JointSlider

    slider = JointSlider("angle", -90, 90, 0)
    qtbot.addWidget(slider)
    with qtbot.assertNotEmitted(slider.released), qtbot.waitSignal(slider.moved) as preview:
        slider.set_value(30, emit=True)
    assert preview.args == ["angle", 30.0]
    with qtbot.waitSignal(slider.released) as commit:
        slider.slider.sliderReleased.emit()
    assert commit.args == ["angle", 30.0]
    with qtbot.assertNotEmitted(slider.moved):
        slider.set_value(100)  # refreshing from the model clamps without issuing a new edit
    assert slider.value() == 90


def _pos(w, name):
    t = w.viewer.core.items[name].trsf()
    tr = t.TranslationPart()
    return [round(tr.X(), 4), round(tr.Y(), 4), round(tr.Z(), 4)]


def _point(w, name, xyz):
    from OCP.gp import gp_Pnt

    p = gp_Pnt(*xyz).Transformed(w.viewer.core.items[name].trsf())
    return [round(p.X(), 4), round(p.Y(), 4), round(p.Z(), 4)]


def _face_ref(w, instance, index):
    from OCP.TopAbs import TopAbs_FACE

    item = w.viewer.core.items[instance]
    face = indexed_map(item.shape, TopAbs_FACE).FindKey(index)
    ref = topology.reference(instance, item.kind, "face", item.shape, face)
    ref["source"] = item.source
    return ref


@pytest.mark.pr_ui
def test_tree_lists_parts_and_joints_without_axes_by_default(qtbot, demo_project, fake_cli, evidence_dir):
    w = open_window(qtbot, demo_project)
    qtbot.waitUntil(lambda: bool(w.tree.joint_rows), timeout=30000)
    shown = [w.tree.topLevelItem(i) for i in range(w.tree.topLevelItemCount()) if not w.tree.topLevelItem(i).isHidden()]
    # REFERENCES always (the Origin and the primary planes, each with its eye); DIMENSIONS only with dimensions
    assert [r.text(0).split()[0] for r in shown] == ["PARTS", "JOINTS", "REFERENCES"]
    assert set(w.tree.instance_rows) == {"base_plate", "bearing", "shaft", "knob", "bracket", "screw_1", "screw_2",
                                        "knob_set_screw"}
    assert set(w.tree.rows) == {"clevis", "handle"} and w.tree.parts_root.childCount() == 10
    assert "grounded" in w.tree.instance_text("base_plate") and "MACHINED" in w.tree.instance_text("base_plate")
    assert "✓ DFM" in w.tree.instance_text("bracket") and "OSH Cut" in w.tree.instance_text("bracket")
    assert "BOUGHT" in w.tree.instance_text("screw_2") and "screw_m5x12" in w.tree.instance_text("screw_2")
    w.tree.setCurrentItem(w.tree.instance_rows["screw_2"])
    assert [ref["id"] for ref in w.controller.selection] == ["screw_2/body"]
    assert w.process_panel.property("item") == "screw_m5x12"
    text = w.tree.joint_text("shaft_spin")
    assert "REVOLUTE" in text and "bearing ↔ shaft" in text and "0°" in text
    assert "FASTEN" in w.tree.joint_text("fasten_screw_1")
    assert "1 DOF" in w.tree.parts_root.text(0) and "(7)" in w.tree.joints_root.text(0)
    assert not w.glyph_button.isChecked() and not w.viewer.core.glyphs
    w.glyph_button.click()
    assert w.glyph_button.isChecked() and set(w.viewer.core.glyphs) == set(w.tree.joint_rows)
    w.glyph_button.click()
    assert not w.glyph_button.isChecked() and not w.viewer.core.glyphs
    # the viewer shows the instances where the joints put them
    assert _pos(w, "bearing") == [0, 0, 2] and _pos(w, "knob") == [0, 0, 42] and _pos(w, "bracket") == [-40, 0, 8]
    capture_window(w, w.viewer, evidence_dir / "ui-assembly.png")


@pytest.mark.pr_ui
def test_joint_highlight_clears(qtbot, demo_project, fake_cli, evidence_dir):
    """Clicking a joint lights its two components; the next click in the viewport, or another row, clears it."""
    w = open_window(qtbot, demo_project)
    qtbot.waitUntil(lambda: bool(w.tree.joint_rows), timeout=30000)
    w.viewer.core.set_view("iso")
    w.viewer.core.fit()

    def lit():
        """What the joint's Show me keeps solid (the rest see-through): nothing is tinted."""
        state = w.viewer.core.show_me_state
        assert not w.viewer.core.highlights
        return {f"{n}/body" for n in state["keep"]} if state else set()

    w.tree.setCurrentItem(w.tree.joint_rows["shaft_spin"])
    assert lit() == {"bearing/body", "shaft/body"}
    capture_window(w, w.viewer, evidence_dir / "ui-joint-highlight-set.png")
    w.tree.setCurrentItem(w.tree.joint_rows["fasten_screw_1"])  # another joint replaces it
    assert "shaft/body" not in lit() and "screw_1/body" in lit()
    w.viewer.click_at(8, w.viewer.height() - 8)  # empty space in the viewport
    assert lit() == set() and w.controller.selection == [] and not w.tree.selectedItems()
    capture_window(w, w.viewer, evidence_dir / "ui-joint-highlight-cleared.png")
    # the row was deselected, so clicking the same joint again lights it again
    row = w.tree.joint_rows["fasten_screw_1"]
    w.tree.scrollToItem(row)
    qtbot.mouseClick(w.tree.viewport(), Qt.MouseButton.LeftButton, pos=w.tree.visualItemRect(row).center())
    assert "screw_1/body" in lit()
    w.tree.setCurrentItem(w.tree.joint_rows["shaft_spin"])
    assert lit() == {"bearing/body", "shaft/body"}
    w.tree.setCurrentItem(w.tree.instance_rows["bracket"])  # a part's row
    assert lit() == set() and [r["id"] for r in w.controller.selection] == ["bracket/body"]


@pytest.mark.pr_ui
def test_parts_remain_accessible_when_assembly_fails(qtbot):
    from gusset.app.panels import ModelTree

    tree = ModelTree()
    qtbot.addWidget(tree)
    items = [{"name": "plate", "kind": "part", "ok": True}, {"name": "motor", "kind": "component", "ok": True}]
    tree.set_model(items, {"ok": False, "error": "assembly.py failed\nTraceback"})
    assert "assembly error" in tree.parts_root.text(0) and tree.joints_root.isHidden()
    assert tree.parts_root.child(0).toolTip(0) == "assembly.py failed\nTraceback"
    assert set(tree.rows) == {"plate", "motor"}
    with qtbot.waitSignal(tree.itemActivated_) as activated:
        tree.setCurrentItem(tree.rows["motor"])
    assert activated.args == ["motor"]


def agent_ready(qtbot, w) -> None:
    qtbot.waitUntil(lambda: w.session.status is not None and w.session.status.ok, timeout=20000)


def shortcut_of(fake_cli) -> dict:
    import json

    prompt = read_log(fake_cli)[-1]["prompt"]
    return json.loads(prompt.split("<gusset-shortcut>", 1)[1].split("</gusset-shortcut>", 1)[0])


def test_joint_slider_poses_and_keep_pose_asks_the_agent(qtbot, demo_project, fake_cli, evidence_dir):
    w = open_window(qtbot, demo_project)
    qtbot.waitUntil(lambda: "shaft_spin" in w.joints_panel.sliders, timeout=30000)
    agent_ready(qtbot, w)
    w.bottom_tabs.setCurrentWidget(w.joints_panel)
    knob_pin = _point(w, "knob", (12.99, 7.5, 6))  # a grip hole of the knob, off the axis
    w.joints_panel.drag("shaft_spin", "angle", 90, release=False)
    # preview: the shaft and the knob riding on it turn at once; nothing is written yet
    assert _point(w, "knob", (12.99, 7.5, 6)) == pytest.approx([-7.5, 12.99, 48], abs=1e-3)
    assert knob_pin == pytest.approx([12.99, 7.5, 48], abs=1e-3)
    assert "angle=0" in (demo_project / "assembly.py").read_text(encoding="utf-8")
    w.viewer.core.fit_to(["shaft", "knob", "bearing", "base_plate"])
    capture_window(w, w.viewer, evidence_dir / "ui-joint-slider-90.png")
    # release: still only the view; the row offers Keep pose and Reset
    w.joints_panel.drag("shaft_spin", "angle", 90, release=True)
    keep, reset = w.joints_panel.keep_buttons["shaft_spin"], w.joints_panel.reset_buttons["shaft_spin"]
    assert keep.isVisible() and reset.isVisible() and keep.isEnabled()
    assert "angle=0" in (demo_project / "assembly.py").read_text(encoding="utf-8")
    capture_window(w, w.viewer, evidence_dir / "ui-joint-keep-pose.png")
    # Reset: back to the value in assembly.py
    reset.click()
    assert w.joints_panel.sliders["shaft_spin"]["angle"].value() == 0 and not keep.isVisible()
    assert _point(w, "knob", (12.99, 7.5, 6)) == pytest.approx(knob_pin, abs=1e-3)
    # Keep pose: a shortcut; the agent sets the value in a task, and approving it writes assembly.py
    w.joints_panel.drag("shaft_spin", "angle", 90, release=True)
    keep.click()
    assert not keep.isEnabled()  # the agent is working
    wait_agents(qtbot, w, 120000)
    sc = shortcut_of(fake_cli)
    assert sc == {"shortcut": "pose", "tool": "set_joint_value", "args": {"name": "shaft_spin", "angle": 90}}
    assert [c["tool"] for c in read_log(fake_cli)[-1]["tool_calls"]] == ["set_joint_value", "check_assembly",
                                                                          "propose_task"]
    assert "angle=0" in (demo_project / "assembly.py").read_text(encoding="utf-8")
    task = approve_task(qtbot, w)
    assert task["title"] == "Keep pose: shaft_spin at angle 90°"
    qtbot.waitUntil(lambda: "90°" in w.tree.joint_text("shaft_spin"), timeout=30000)
    assert "angle=90" in (demo_project / "assembly.py").read_text(encoding="utf-8")
    assert w.joints_panel.sliders["shaft_spin"]["angle"].value() == 90 and not w.joints_panel.posed("shaft_spin")
    assert w.assembly["summary"]["errors"] == 0


def test_animate_sweeps_a_joint(qtbot, tmp_path, fake_cli, evidence_dir):
    zoo = tmp_path / "zoo"
    shutil.copytree(REPO / "examples" / "joints_zoo", zoo, ignore=shutil.ignore_patterns(".gusset", "exports"))
    w = open_window(qtbot, zoo, count=6)
    qtbot.waitUntil(lambda: "arm_hinge" in w.joints_panel.sliders, timeout=30000)
    assert set(w.joints_panel.sliders) == {"arm_hinge", "slider_rail", "plunger_bore", "joystick_ball"}
    assert set(w.joints_panel.sliders["joystick_ball"]) == {"rx", "ry", "rz"}
    assert set(w.joints_panel.sliders["plunger_bore"]) == {"angle", "position"}
    w.bottom_tabs.setCurrentWidget(w.joints_panel)
    start = _pos(w, "slider")
    w.joints_panel.animate_buttons["slider_rail"].setChecked(True)
    seen = set()
    for _ in range(12):
        qtbot.wait(80)
        seen.add(tuple(_pos(w, "slider")))
    assert len(seen) > 5  # it moves along the rail
    assert all(-60 <= p[0] <= -20 and p[1] == -30 for p in seen)
    capture_window(w, w.viewer, evidence_dir / "ui-animate-zoo.png")
    w.joints_panel.animate_buttons["slider_rail"].setChecked(False)
    qtbot.wait(100)
    assert _pos(w, "slider") == start  # back where assembly.py has it


@pytest.mark.pr_ui
def test_the_mate_card_drops_down_without_resizing_the_viewport(qtbot, demo_project, fake_cli, evidence_dir,
                                                                 monkeypatch):
    """Faces on two components offer a Mate on the selection bar's chip ("Mate: Revolute ▾"); a click drops its card
    down over the model, a popup (decided with Faraz on 2026-12-09, "Mate bar: options" A). The Mate bar was a row
    under the selection row: the viewport shrank 46 px at such a pick and grew back at its clearing, drawing the
    model each time (about 0.8 s on llvmpipe). Two round faces also make a pair the bar offers constraints for: its
    buttons and the chip fit the row (the chip says "Mate ▾" when short of room)."""
    w = open_window(qtbot, demo_project)
    agent_ready(qtbot, w)
    qtbot.wait(300)  # the open's own layout settles
    size = w.viewer.size()
    resizes = Resizes()
    w.viewer.installEventFilter(resizes)
    sent = []
    monkeypatch.setattr(w, "send_shortcut", lambda *a, **k: sent.append(a) or True)
    chip = w.selection_bar.mate_chip
    window = w.size()
    w.controller.set_selection([_face_ref(w, "shaft", 4), _face_ref(w, "knob", 28)])
    assert chip.isVisible() and chip.text() == "Mate: Revolute ▾" and not w.mate_bar.isVisible()
    qtbot.wait(300)  # the layout's posted requests run
    # the pair's buttons and the chip fit the row: the window does not widen (its docks gave way, and the viewport
    # resized), the bar squeezes its own text
    assert w.size() == window and resizes.count == 0 and w.viewer.size() == size
    bar = w.selection_bar
    assert bar.width() <= w.selection_row.width() and all(b.width() >= b.sizeHint().width()
                                                         for b in bar.pair_buttons.values())
    qtbot.mouseClick(chip, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(w.mate_bar.isVisible, timeout=3000)
    card = w.mate_bar.geometry()
    under = chip.mapToGlobal(QPoint(chip.width(), chip.height()))
    assert card.top() >= under.y() and abs(card.right() + 1 - under.x()) <= 1  # under the chip, right-aligned
    capture_window(w, w.viewer, evidence_dir / "ui-mate-card.png")
    qtbot.keyClick(w.mate_bar, Qt.Key.Key_Escape)  # Esc closes the card; the chip stays with the picks
    assert not w.mate_bar.isVisible() and chip.isVisible()
    chip.click()
    w.mate_bar.choose("rigid")
    assert chip.text() == "Mate: Rigid ▾"  # the chip says the joint the card will add
    w.mate_bar.button.click()
    assert len(sent) == 1 and sent[0][1] == "add_joint" and sent[0][2]["type"] == "rigid"
    assert not w.mate_bar.isVisible() and not chip.isVisible() and w.viewer.selection() == []
    qtbot.wait(300)  # the layout's posted requests run
    assert resizes.count == 0 and w.viewer.size() == size
    w.viewer.removeEventFilter(resizes)


def test_mate_flow_adds_a_joint(qtbot, demo_project, fake_cli, evidence_dir):
    text = (demo_project / "assembly.py").read_text(encoding="utf-8")
    start = text.index('ASSEMBLY.rigid("knob_on_shaft"')
    end = text.index('ASSEMBLY.rigid("knob_set_screw_in_knob"')  # the set screw stays in the knob
    text = text[:start] + text[end:]
    text = text.replace('ASSEMBLY.add("knob")', 'ASSEMBLY.add("knob", at=(70, 0, 0))')
    (demo_project / "assembly.py").write_text(text, encoding="utf-8")
    w = open_window(qtbot, demo_project)
    qtbot.waitUntil(lambda: bool(w.assembly) and "knob" in w.assembly["floating"], timeout=30000)
    agent_ready(qtbot, w)
    assert "floating" in w.tree.instance_text("knob")
    # selecting two faces on one component offers no mate
    click_point(w, "base_plate", (25, 0, 8))
    chip = w.selection_bar.mate_chip
    assert not w.mate_bar.offered and not chip.isVisible()
    # two flat faces on two components: rigid is suggested, on the selection bar's Mate chip
    click_point(w, "bracket", (12, 0, 1.6), toggle=True)
    assert w.mate_bar.offered and w.mate_bar.suggested == "rigid"
    assert chip.isVisible() and chip.text() == "Mate: Rigid ▾" and not w.mate_bar.isVisible()
    # the shaft's 8 mm end and the knob's bore: round faces, revolute suggested; the user picks rigid
    w.controller.set_selection([_face_ref(w, "shaft", 4), _face_ref(w, "knob", 28)])
    assert w.mate_bar.offered and w.mate_bar.suggested == "revolute" and chip.text() == "Mate: Revolute ▾"
    chip.click()  # the Mate card drops down under the chip
    assert w.mate_bar.isVisible()
    assert "shaft · face 4 (cylinder)" in w.mate_bar.text() and "knob · face 28 (cylinder)" in w.mate_bar.text()
    assert not w.mate_bar.held.isVisibleTo(w.mate_bar)  # a revolute joint moves: no join
    capture_window(w, w.viewer, evidence_dir / "ui-mate-bar.png")
    w.mate_bar.choose("rigid")
    assert chip.text() == "Mate: Rigid ▾"  # the chip follows the card's joint type
    # rigid: the card asks how the two are held (two made parts: fastened is offered first); no edge is
    # selected, so it cannot be welded
    assert w.mate_bar.held.isVisibleTo(w.mate_bar) and w.mate_bar.held.currentData() == "fastened"
    welded = w.mate_bar.held.findData("welded")
    assert not w.mate_bar.held.model().item(welded).isEnabled()
    w.mate_bar.held.setCurrentIndex(w.mate_bar.held.findData("clamped"))
    assert "Held by: Clamped" in w.mate_bar.text()
    capture_window(w, w.viewer, evidence_dir / "ui-mate-held-by.png")
    # Mate is a shortcut: the agent adds the joint in a task; the project changes when it is approved
    w.mate_bar.button.click()
    assert not w.mate_bar.isVisible() and not chip.isVisible()  # the picks go with the Mate
    qtbot.waitUntil(lambda: w.agents_idle() and w.controller.tasks.open_id is not None, timeout=120000)
    sc = shortcut_of(fake_cli)
    assert sc["shortcut"] == "mate" and sc["tool"] == "add_joint" and sc["args"]["type"] == "rigid"
    assert {sc["args"]["a"]["component"], sc["args"]["b"]["component"]} == {"shaft", "knob"}
    assert sc["args"]["join"] == {"kind": "clamped", "clamps": []}  # the Mate card's "Held by" goes with it
    assert "<gusset-selection>" in read_log(fake_cli)[-1]["prompt"]
    assert "knob_rigid" not in (demo_project / "assembly.py").read_text(encoding="utf-8")
    assert "Mate: rigid joint" in w.agent.transcript_text("*")
    capture_window(w, w.viewer, evidence_dir / "ui-mate-task.png")
    # the Mate as picked puts both frames at the faces' starts: the shaft's last 2 mm run into the knob and nothing
    # clamps it. Gusset shows a blocked card, so the agent fixes the errors in the task, then proposes
    calls = read_log(fake_cli)[-1]["tool_calls"]
    assert [c["tool"] for c in calls] == ["add_joint", "check_assembly", "propose_task", "edit_joint",
                                          "check_assembly", "propose_task"]
    refused = str(calls[2]["result"])
    assert not calls[2]["is_error"] and calls[2]["result"]["status"] == "blocked"
    assert "knob and shaft overlap" in refused and "names no clamp" in refused
    assert not calls[-1]["is_error"]
    task = approve_task(qtbot, w)
    assert task["title"].startswith("Mate: rigid joint")
    assert [c["what"] for c in task["revisions"][-1]["assembly"]["notes"]][-1] == (
        "knob_rigid: knob lifted 2 mm, clamped by knob_set_screw")
    qtbot.waitUntil(lambda: "knob_rigid" in w.tree.joint_rows, timeout=30000)
    text = (demo_project / "assembly.py").read_text(encoding="utf-8")
    assert 'ASSEMBLY.rigid("knob_rigid", face("shaft", 4,' in text and 'join=clamped("knob_set_screw")' in text
    assert "knob" not in w.assembly["floating"] and _pos(w, "knob") == [0, 0, 42]
    assert w.assembly["summary"]["errors"] == 0, w.assembly["findings"]
    assert "RIGID · CLAMPED" in w.tree.joint_text("knob_rigid")
    w.viewer.core.fit_to(["base_plate", "knob"])
    capture_window(w, w.viewer, evidence_dir / "ui-mate-done.png")


def test_assembly_checks_highlight(qtbot, tmp_path, fake_cli, evidence_dir):
    root = tmp_path / "problems"
    shutil.copytree(REPO / "examples" / "assembly_problems", root, ignore=shutil.ignore_patterns(".gusset", "exports"))
    w = open_window(qtbot, root, count=5)
    qtbot.waitUntil(lambda: bool(w.assembly), timeout=30000)
    panel = w.assembly_panel
    w.bottom_tabs.setCurrentWidget(panel)
    text = panel.toPlainText()
    for rule in ("assembly.ground", "assembly.joint_target", "assembly.frame_lost", "assembly.limits",
                 "assembly.floating", "assembly.loop", "assembly.interference", "assembly.motion_interference"):
        assert rule in text, rule
    assert "1 DOF" in text
    # the swing collision: the arm is posed where it hits the post, the faces light up
    finding = panel.rows[panel.index_of("assembly.motion_interference")]
    panel.activate(panel.index_of("assembly.motion_interference"))
    hit = {r.split("/")[0] for r, _ in w.viewer.core.highlights}
    assert hit == {"arm", "post"} and len(w.viewer.core.highlights) == len(finding["refs"])
    assert w.preview["arm_hinge"]["angle"] == pytest.approx(finding["value"]["angle"])
    w.viewer.core.fit_to(["arm", "post", "plate"])
    capture_window(w, w.viewer, evidence_dir / "ui-motion-interference.png")
    # a floating component lights up as a body
    panel.activate(panel.index_of("assembly.floating"))  # a body: kept as it is, the rest see-through
    assert not w.viewer.core.highlights and w.viewer.core.show_me_state["keep"]
    assert w.preview == {}
    # DOF: the moving bodies
    panel.activate(panel.index_of("assembly.dof"))
    assert w.viewer.core.show_me_state["keep"] == ["arm"] and not w.viewer.core.highlights
    w.viewer.core.fit()
    capture_window(w, w.viewer, evidence_dir / "ui-assembly-checks.png")


@pytest.mark.pr_ui
def test_weld_fit_up_is_a_warning(qtbot, tmp_path, fake_cli, evidence_dir):
    """A weld edge 1 mm off the other part (past joins.toml's max_gap): the joint still holds, and the fit-up
    shows as a warning in the Checks panel and on the joint's row, never as an error."""
    from tests.assembly.cases import BLOCK, HEAD, WELD

    root = tmp_path / "weld_gap"
    shutil.copytree(REPO / "examples" / "assembly_problems", root, ignore=shutil.ignore_patterns(".gusset", "exports"))
    (root / "assembly.py").write_text(
        HEAD + BLOCK + 'ASSEMBLY.rigid("seat", frame("plate", "block_seat"), origin("block"), offset=1, '
        + WELD + ")\n", encoding="utf-8")
    w = open_window(qtbot, root, count=5)
    qtbot.waitUntil(lambda: "seat" in w.tree.joint_rows, timeout=30000)
    assert w.assembly["summary"]["errors"] == 0, w.assembly["findings"]
    panel = w.assembly_panel
    w.bottom_tabs.setCurrentWidget(panel)
    text = panel.toPlainText()
    assert "no errors" in text and "error(s)" not in text, text
    assert "⚠  assembly.rigid_join | rigid joint 'seat': weld edge (block edge 24) strays 1.00 mm from plate" in text
    assert "| 1 mm" in text and "✗" not in text, text
    row = w.tree.joint_text("seat")
    assert "RIGID · WELDED" in row and "⚠ weld edge (block edge 24) strays 1.00 mm from plate" in row
    assert "✗" not in row and "NOT HELD" not in row
    panel.activate(panel.index_of("assembly.rigid_join"))
    assert [r for r, _ in w.viewer.core.highlights] == ["block/edge/24"]
    w.viewer.core.fit_to(["plate", "block"])
    capture_window(w, w.viewer, evidence_dir / "ui-weld-fit-up-warning.png")


def test_undo_redo_refreshes_every_panel(qtbot, demo_project, fake_cli, evidence_dir):
    """Undo and redo of a Mate, a part edit and an assembly edit: the tree, the DFM panel, the
    checks, the joint sliders and the selection all follow the project's files."""
    text = (demo_project / "assembly.py").read_text(encoding="utf-8")
    start = text.index('ASSEMBLY.rigid("knob_on_shaft"')
    end = text.index('ASSEMBLY.rigid("knob_set_screw_in_knob"')  # the set screw stays in the knob
    text = text[:start] + text[end:]
    text = text.replace('ASSEMBLY.add("knob")', 'ASSEMBLY.add("knob", at=(70, 0, 0))')
    (demo_project / "assembly.py").write_text(text, encoding="utf-8")
    w = open_window(qtbot, demo_project)
    qtbot.waitUntil(lambda: bool(w.assembly) and "knob" in w.assembly["floating"], timeout=30000)
    agent_ready(qtbot, w)
    floating_checks = w.assembly_panel.toPlainText()

    # Mate (a task the agent stages and the test approves): the knob onto the shaft, then undo and redo it
    w.controller.set_selection([_face_ref(w, "shaft", 4), _face_ref(w, "knob", 28)])
    w.mate_bar.choose("rigid")
    w.mate_bar.button.click()
    approve_task(qtbot, w, timeout=120000)
    qtbot.waitUntil(lambda: "knob_rigid" in w.tree.joint_rows, timeout=30000)
    assert "knob" not in w.assembly["floating"]
    w.act_undo.trigger()
    qtbot.waitUntil(lambda: "knob_rigid" not in w.tree.joint_rows, timeout=30000)
    assert "knob" in w.assembly["floating"] and "floating" in w.tree.instance_text("knob")
    assert w.assembly_panel.toPlainText() == floating_checks
    w.act_redo.trigger()
    qtbot.waitUntil(lambda: "knob_rigid" in w.tree.joint_rows, timeout=30000)
    assert "knob" not in w.assembly["floating"]

    # a part edit: the DFM panel shows the part as it is after each step
    w.tree.setCurrentItem(w.tree.instance_rows["bracket"])
    assert w.process_panel.property("item") == "bracket"
    vol = w.items["bracket"]["metrics"]["volume"]
    w.controller.run_async(w.controller.service.edit_part, "bracket", find="sm.hole(8.5, at=(0, 18), on=wall)",
                           replace="sm.hole(4.5, at=(0, 18), on=wall)")
    qtbot.waitUntil(lambda: w.items["bracket"]["metrics"]["volume"] > vol, timeout=60000)
    edited = w.process_panel.toPlainText()
    w.act_undo.trigger()
    qtbot.waitUntil(lambda: w.items["bracket"]["metrics"]["volume"] == vol, timeout=60000)
    assert w.process_panel.property("item") == "bracket" and w.process_panel.toPlainText() != edited
    w.act_redo.trigger()
    qtbot.waitUntil(lambda: w.items["bracket"]["metrics"]["volume"] > vol, timeout=60000)
    assert w.process_panel.toPlainText() == edited

    # an assembly edit from the joint slider's Keep pose (a task): undo puts the slider back
    w.joints_panel.drag("shaft_spin", "angle", 90, release=True)
    w.joints_panel.keep_buttons["shaft_spin"].click()
    approve_task(qtbot, w, timeout=120000)
    qtbot.waitUntil(lambda: "90°" in w.tree.joint_text("shaft_spin"), timeout=30000)
    w.act_undo.trigger()
    qtbot.waitUntil(lambda: "0°" in w.tree.joint_text("shaft_spin") and "90°" not in w.tree.joint_text("shaft_spin"),
                    timeout=30000)
    assert w.joints_panel.sliders["shaft_spin"]["angle"].value() == 0

    # a new part shown in the DFM panel and selected, then undone: the panel clears and the
    # selection forgets it
    code = (demo_project / "parts" / "knob.py").read_text(encoding="utf-8")
    w.controller.run_async(w.controller.service.new_part, "spare_knob", code)
    qtbot.waitUntil(lambda: "spare_knob" in w.items and w.process_panel.property("item") == "spare_knob",
                    timeout=60000)
    w.viewer.select_body("spare_knob")
    assert any(r["component"] == "spare_knob" for r in w.controller.selection)
    w.act_undo.trigger()
    qtbot.waitUntil(lambda: "spare_knob" not in w.items, timeout=60000)
    assert w.process_panel.property("item") is None and "spare_knob" not in w.process_panel.toPlainText()
    assert not any(r["component"] == "spare_knob" for r in w.controller.selection)
    capture_window(w, w.viewer, evidence_dir / "ui-undo-refresh.png")


@pytest.mark.pr_ui
def test_cosmetics_toggle_hides_weld_beads(qtbot, tmp_path, fake_cli, evidence_dir, monkeypatch):
    """A welded joint's bead is drawn on its component, never picked, hidden in a diff, and the view bar's
    Cosmetics button hides every cosmetic, remembered for the next window."""
    from OCP.collections import List_int

    from gusset.app.settings import app_settings

    monkeypatch.setenv("GUSSET_SETTINGS", str(tmp_path / "settings.ini"))
    zoo = tmp_path / "zoo"
    shutil.copytree(REPO / "examples" / "joints_zoo", zoo, ignore=shutil.ignore_patterns(".gusset", "exports"))
    w = open_window(qtbot, zoo, count=6)
    core = w.viewer.core
    qtbot.waitUntil(lambda: bool(core.cosmetic_ais), timeout=30000)
    assert w.cosmetics_button.isChecked()
    assert {name for name, _ais in core.cosmetic_ais} == {"stop_block"} and len(core.cosmetic_ais) == 3
    for _name, ais in core.cosmetic_ais:
        assert core.context.IsDisplayed(ais)
        modes = List_int()
        core.context.ActivatedModes(ais, modes)
        assert modes.Size() == 0  # never picked
    capture_window(w, w.viewer, evidence_dir / "ui-weld-cosmetics.png")
    # it moves with its component (a slider preview)
    from OCP.gp import gp_Trsf, gp_Vec

    moved = gp_Trsf()
    moved.SetTranslation(gp_Vec(0, 0, 20))
    core.set_placements({"stop_block": moved})
    loc = core.cosmetic_ais[0][1].LocalTransformation().TranslationPart()
    assert round(loc.Z(), 4) == 20
    # a diff shows only the parts' own geometry
    core.set_diff({"part": "stop_block", "after": w.items["stop_block"]["brep"], "mode": "after"})
    assert not core.cosmetic_ais
    core.set_diff(None)
    assert len(core.cosmetic_ais) == 3
    # a task's sandbox has its own copy of each bead's mesh file (the same content key): switching the viewport
    # between the project and the task draws the beads it already has instead of building them again
    specs, drawn = list(core.cosmetic_specs), [ais for _n, ais in core.cosmetic_ais]
    sandbox = tmp_path / "sandbox-cache"
    sandbox.mkdir()
    copies = []
    for spec in specs:
        shutil.copy2(spec["mesh"], sandbox / Path(spec["mesh"]).name)
        copies.append(dict(spec, mesh=str(sandbox / Path(spec["mesh"]).name)))
    core.set_cosmetics(copies)
    assert [ais for _n, ais in core.cosmetic_ais] == drawn
    # two instances with the same weld (the same mesh) each have their own bead, at their own placement
    other = next(n for n, i in core.items.items() if n not in ("stop_block", specs[0].get("other"))
                 and i.placement is not None and not i.flat)
    core.set_cosmetics(specs + [dict(specs[0], instance=other)])
    assert len(core.cosmetic_ais) == 6 and len({id(ais) for _n, ais in core.cosmetic_ais}) == 6
    core.set_placements({"stop_block": moved})
    a, b = (next(ais for n, ais in core.cosmetic_ais if n == name).LocalTransformation().TranslationPart()
            for name in ("stop_block", other))
    assert (a.X(), a.Y(), a.Z()) != (b.X(), b.Y(), b.Z())
    core.set_cosmetics(specs)
    assert len(core.cosmetic_ais) == 3
    # the toggle hides them all and is remembered
    w.cosmetics_button.click()
    assert not w.cosmetics_button.isChecked() and not core.cosmetic_ais and not core.show_cosmetics
    assert app_settings().value("view/cosmetics", True, type=bool) is False
    capture_window(w, w.viewer, evidence_dir / "ui-weld-cosmetics-off.png")
    w.close()
    w2 = open_window(qtbot, zoo, count=6)
    assert not w2.cosmetics_button.isChecked() and not w2.viewer.core.show_cosmetics
    w2.cosmetics_button.click()
    qtbot.waitUntil(lambda: len(w2.viewer.core.cosmetic_ais) == 3, timeout=10000)
    w2.close()


def test_checks_panel_says_interference_is_being_checked(qtbot):
    """The first look at a build (``regen(early=True)``): the panel says how many pairs are being checked, and
    claims neither "no interference" nor a pass for the checks that wait."""
    from gusset.app.assembly_panels import AssemblyPanel
    from gusset.assembly.solve import PENDING_RULES

    panel = AssemblyPanel()
    qtbot.addWidget(panel)
    asm = {"ok": True, "instances": [{"name": "a"}, {"name": "b"}], "joints": [], "floating": [], "motion": [],
           "dof": {"total": 0, "joints": {}}, "findings": [], "summary": {"errors": 0, "warnings": 0, "info": 0}}
    panel.set_assembly({**asm, "pending": {"pairs": 3, "rules": list(PENDING_RULES)}})
    text = panel.toPlainText()
    assert "checking interference of 3 pairs…" in text and "Checking" in text
    assert "no interference" not in text and "all checks pass" not in text
    passed = [r for r in text.splitlines() if "checks pass" in r][0]
    assert "No interference" not in passed and "Connected to ground" in passed
    panel.set_assembly(asm)
    text = panel.toPlainText()
    assert "no interference" in text and "all checks pass" in text and "Checking" not in text


def test_opening_a_task_shows_its_model_while_its_pairs_are_checked(qtbot, demo_project, fake_cli):
    """A task whose change made new interference pairs: its model shows while they are checked, before the UI's
    edits move to its sandbox; then the full checks follow."""
    w = open_window(qtbot, demo_project)
    c = w.controller
    tid = c.tasks.start("longer groove", "move the groove")["id"]
    shaft = c.tasks.sandbox_root(tid) / "parts" / "shaft.py"
    shaft.write_text(shaft.read_text(encoding="utf-8").replace("groove(z=34", "groove(z=33"), encoding="utf-8")
    seen = []
    c.resultsReady.connect(lambda ev: seen.append((ev.get("source"), (ev.get("assembly") or {}).get("pending"),
                                                   c.preview_id)))
    c.set_preview(tid)
    qtbot.waitUntil(lambda: c.preview_id == tid and not (w.assembly or {}).get("pending"), timeout=60000)
    first = [s for s in seen if s[0] == f"task:{tid}"][0]
    assert first[1] and first[1]["pairs"] > 0 and first[2] is None  # shown first, with its checks running
    assert seen[-1][0] == f"task:{tid}" and seen[-1][1] is None and seen[-1][2] == tid
    assert c.opening_preview is None and c.service is c.tasks.sandbox(tid)

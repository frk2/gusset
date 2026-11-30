"""Assembly UI: instances and joints in the tree, the Mate flow, joint sliders and animation,
joint glyphs, and DOF / interference results that highlight when clicked."""

import shutil

import pytest

from gusset import topology
from gusset.app.capture import capture_window
from gusset.geometry import indexed_map
from tests.conftest import REPO
from tests.ui.helpers import click_point, open_window

pytestmark = pytest.mark.gl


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


def test_tree_lists_instances_and_joints(qtbot, demo_project, fake_cli, evidence_dir):
    w = open_window(qtbot, demo_project)
    qtbot.waitUntil(lambda: bool(w.tree.joint_rows), timeout=30000)
    assert set(w.tree.instance_rows) == {"base_plate", "bearing", "shaft", "knob", "bracket", "screw_1", "screw_2",
                                        "knob_set_screw"}
    assert "grounded" in w.tree.instance_text("base_plate") and "MACHINED" in w.tree.instance_text("base_plate")
    assert "BOUGHT" in w.tree.instance_text("screw_2") and "screw_m5x12" in w.tree.instance_text("screw_2")
    text = w.tree.joint_text("shaft_spin")
    assert "REVOLUTE" in text and "bearing ↔ shaft" in text and "0°" in text
    assert "FASTEN" in w.tree.joint_text("fasten_screw_1")
    assert "1 DOF" in w.tree.assembly_root.text(0) and "(7)" in w.tree.joints_root.text(0)
    assert set(w.viewer.core.glyphs) == {j["name"] for j in w.assembly["joints"]}  # axes drawn for every joint
    # the viewer shows the instances where the joints put them
    assert _pos(w, "bearing") == [0, 0, 2] and _pos(w, "knob") == [0, 0, 42] and _pos(w, "bracket") == [-40, 0, 8]
    capture_window(w, w.viewer, evidence_dir / "ui-assembly.png")


def test_joint_slider_poses_and_writes_the_value(qtbot, demo_project, fake_cli, evidence_dir):
    w = open_window(qtbot, demo_project)
    qtbot.waitUntil(lambda: "shaft_spin" in w.joints_panel.sliders, timeout=30000)
    w.bottom_tabs.setCurrentWidget(w.joints_panel)
    knob_pin = _point(w, "knob", (12.99, 7.5, 6))  # a grip hole of the knob, off the axis
    w.joints_panel.drag("shaft_spin", "angle", 90, release=False)
    # preview: the shaft and the knob riding on it turn at once; nothing is written yet
    assert _point(w, "knob", (12.99, 7.5, 6)) == pytest.approx([-7.5, 12.99, 48], abs=1e-3)
    assert knob_pin == pytest.approx([12.99, 7.5, 48], abs=1e-3)
    assert "angle=0" in (demo_project / "assembly.py").read_text(encoding="utf-8")
    w.viewer.core.fit_to(["shaft", "knob", "bearing", "base_plate"])
    capture_window(w, w.viewer, evidence_dir / "ui-joint-slider-90.png")
    # release: the value goes into assembly.py and the assembly re-solves
    w.joints_panel.drag("shaft_spin", "angle", 90, release=True)
    qtbot.waitUntil(lambda: "90°" in w.tree.joint_text("shaft_spin"), timeout=30000)
    assert "angle=90" in (demo_project / "assembly.py").read_text(encoding="utf-8")
    assert w.joints_panel.sliders["shaft_spin"]["angle"].value() == 90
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


def test_mate_flow_adds_a_joint(qtbot, demo_project, fake_cli, evidence_dir):
    text = (demo_project / "assembly.py").read_text(encoding="utf-8")
    start = text.index('ASSEMBLY.rigid("knob_on_shaft"')
    end = text.index('ASSEMBLY.rigid("knob_set_screw_in_knob"')  # the set screw stays in the knob
    text = text[:start] + text[end:]
    text = text.replace('ASSEMBLY.add("knob")', 'ASSEMBLY.add("knob", at=(70, 0, 0))')
    (demo_project / "assembly.py").write_text(text, encoding="utf-8")
    w = open_window(qtbot, demo_project)
    qtbot.waitUntil(lambda: bool(w.assembly) and "knob" in w.assembly["floating"], timeout=30000)
    assert "floating" in w.tree.instance_text("knob")
    # selecting two faces on one component offers no mate
    click_point(w, "base_plate", (25, 0, 8))
    assert not w.mate_bar.isVisible()
    # two flat faces on two components: rigid is suggested
    click_point(w, "bracket", (12, 0, 1.6), toggle=True)
    assert w.mate_bar.isVisible() and w.mate_bar.suggested == "rigid"
    w.mate_bar.dismiss()
    # the shaft's 8 mm end and the knob's bore: round faces, revolute suggested; the user picks rigid
    w.controller.set_selection([_face_ref(w, "shaft", 4), _face_ref(w, "knob", 28)])
    assert w.mate_bar.isVisible() and w.mate_bar.suggested == "revolute"
    assert "shaft · face 4 (cylinder)" in w.mate_bar.text() and "knob · face 28 (cylinder)" in w.mate_bar.text()
    assert not w.mate_bar.held.isVisibleTo(w.mate_bar)  # a revolute joint moves: no join
    capture_window(w, w.viewer, evidence_dir / "ui-mate-bar.png")
    w.mate_bar.choose("rigid")
    # rigid: the bar asks how the two are held (two made parts: fastened is offered first); no edge is
    # selected, so it cannot be welded
    assert w.mate_bar.held.isVisibleTo(w.mate_bar) and w.mate_bar.held.currentData() == "fastened"
    welded = w.mate_bar.held.findData("welded")
    assert not w.mate_bar.held.model().item(welded).isEnabled()
    w.mate_bar.held.setCurrentIndex(w.mate_bar.held.findData("clamped"))
    assert "Held by: Clamped" in w.mate_bar.text()
    capture_window(w, w.viewer, evidence_dir / "ui-mate-held-by.png")
    w.mate_bar.button.click()
    qtbot.waitUntil(lambda: "knob_rigid" in w.tree.joint_rows, timeout=30000)
    text = (demo_project / "assembly.py").read_text(encoding="utf-8")
    assert 'ASSEMBLY.rigid("knob_rigid", face("shaft", 4,' in text and "join=clamped()" in text
    assert "knob" not in w.assembly["floating"] and _pos(w, "knob") == [0, 0, 40]
    # clamped by nothing yet: the joint's row says so
    row = w.tree.joint_text("knob_rigid")
    assert "RIGID · CLAMPED" in row and "names no clamp" in row
    # both frames sit at the faces' starts, so the shaft's last 2 mm run into the knob: the check says so
    inter = [f for f in w.assembly["findings"] if f["rule"] == "assembly.interference"]
    assert len(inter) == 1 and inter[0]["components"] == ["knob", "shaft"]
    w.bottom_tabs.setCurrentWidget(w.assembly_panel)
    w.assembly_panel.activate(w.assembly_panel.index_of("assembly.interference"))
    assert {r.split("/")[0] for r, _ in w.viewer.core.highlights} == {"knob", "shaft"}
    w.viewer.core.fit_to(["knob", "shaft"])
    capture_window(w, w.viewer, evidence_dir / "ui-mate-interference.png")
    # lift it 2 mm and name the set screw that clamps it: clean
    w.controller.service.edit_joint("knob_rigid", offset=2, join={"kind": "clamped", "clamps": ["knob_set_screw"]})
    qtbot.waitUntil(lambda: w.assembly["summary"]["errors"] == 0, timeout=30000)
    assert _pos(w, "knob") == [0, 0, 42]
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
    panel.activate(panel.index_of("assembly.floating"))
    assert [r for r, _ in w.viewer.core.highlights][0].endswith("/body")
    assert w.preview == {}
    # DOF: the moving bodies
    panel.activate(panel.index_of("assembly.dof"))
    assert [r for r, _ in w.viewer.core.highlights] == ["arm/body"]
    w.viewer.core.fit()
    capture_window(w, w.viewer, evidence_dir / "ui-assembly-checks.png")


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
    floating_checks = w.assembly_panel.toPlainText()

    # Mate: the knob onto the shaft, then undo and redo it
    w.controller.set_selection([_face_ref(w, "shaft", 2), _face_ref(w, "knob", 28)])
    w.mate_bar.choose("rigid")
    w.mate_bar.button.click()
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
    w.tree.setCurrentItem(w.tree.rows["bracket"])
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

    # an assembly edit from the joint slider: undo puts the slider back
    w.joints_panel.drag("shaft_spin", "angle", 90, release=True)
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

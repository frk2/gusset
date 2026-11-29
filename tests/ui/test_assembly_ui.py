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
    assert set(w.tree.instance_rows) == {"base_plate", "bearing", "shaft", "knob", "bracket", "screw_1", "screw_2"}
    assert "grounded" in w.tree.instance_text("base_plate") and "MACHINED" in w.tree.instance_text("base_plate")
    assert "BOUGHT" in w.tree.instance_text("screw_2") and "screw_m5x12" in w.tree.instance_text("screw_2")
    text = w.tree.joint_text("shaft_spin")
    assert "REVOLUTE" in text and "bearing ↔ shaft" in text and "0°" in text
    assert "FASTEN" in w.tree.joint_text("fasten_screw_1")
    assert "1 DOF" in w.tree.assembly_root.text(0) and "(6)" in w.tree.joints_root.text(0)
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
    end = text.index('ASSEMBLY.rigid("bracket_on_plate"')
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
    w.controller.set_selection([_face_ref(w, "shaft", 2), _face_ref(w, "knob", 28)])
    assert w.mate_bar.isVisible() and w.mate_bar.suggested == "revolute"
    assert "shaft · face 2 (cylinder)" in w.mate_bar.text() and "knob · face 28 (cylinder)" in w.mate_bar.text()
    capture_window(w, w.viewer, evidence_dir / "ui-mate-bar.png")
    w.mate_bar.choose("rigid")
    w.mate_bar.button.click()
    qtbot.waitUntil(lambda: "knob_rigid" in w.tree.joint_rows, timeout=30000)
    assert 'ASSEMBLY.rigid("knob_rigid", face("shaft", 2,' in (demo_project / "assembly.py").read_text(encoding="utf-8")
    assert "knob" not in w.assembly["floating"] and _pos(w, "knob") == [0, 0, 40]
    # both frames sit at the faces' starts, so the shaft's last 2 mm run into the knob: the check says so
    inter = [f for f in w.assembly["findings"] if f["rule"] == "assembly.interference"]
    assert len(inter) == 1 and inter[0]["components"] == ["knob", "shaft"]
    w.bottom_tabs.setCurrentWidget(w.assembly_panel)
    w.assembly_panel.activate(w.assembly_panel.index_of("assembly.interference"))
    assert {r.split("/")[0] for r, _ in w.viewer.core.highlights} == {"knob", "shaft"}
    w.viewer.core.fit_to(["knob", "shaft"])
    capture_window(w, w.viewer, evidence_dir / "ui-mate-interference.png")
    # lift it 2 mm: clean
    w.controller.service.edit_joint("knob_rigid", offset=2)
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

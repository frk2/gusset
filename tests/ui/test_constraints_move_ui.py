"""Constraints move components in the window (decided with Faraz on 2026-12-08, Scratchpad mockup "Constraints move
components", all three answers A): a floating block's corner selected with a reference point offers every constraint
(the block can move), and Coincident moves the block onto the point, a point sketched on its top face riding along
(drawn on the face where the block ends up); a hinged arm's axis datum with a tilted
reference plane offers Parallel, which turns the arm about its hinge; the joint's slider then locks. Each is one
undoable step, and the status bar says how far the part moved."""

import shutil

import pytest

from gusset.app.capture import capture_window
from gusset.app.settings import app_settings
from tests.assembly.cases import HEAD
from tests.conftest import REPO
from tests.ui.test_constrain_pair_ui import _click_mark, _cons

pytestmark = pytest.mark.gl

BODY = ('ASSEMBLY.add("block", "stop_block", at=(-10, 70, 25), rotate=(0, 0, 30))\n'
        'ASSEMBLY.add("arm")\n'
        'ASSEMBLY.revolute("hinge", frame("plate", "hinge"), face("arm", 10, type="cylinder", radius=3, '
        'center=(-20, 0, 2.5)), angle=0, limits=(0, 120))\n')


def _project(root):
    shutil.copytree(REPO / "examples" / "assembly_problems", root, ignore=shutil.ignore_patterns(".gusset", "exports"))
    block = root / "parts" / "stop_block.py"
    block.write_text(block.read_text(encoding="utf-8").replace(
        "result = m.part()", 'result = m.part()\n\nDATUMS = {"corner": Vector(-10, -5, 0)}'), encoding="utf-8")
    arm = root / "parts" / "arm.py"
    arm.write_text(arm.read_text(encoding="utf-8").replace(
        "result = m.part()", 'result = m.part()\n\nDATUMS = {"spine": Axis((-20, 0, 5), (1, 0, 0))}'),
        encoding="utf-8")
    (root / "assembly.py").write_text(HEAD + BODY, encoding="utf-8")
    return root


def _click(w, qtbot, key):
    """A click on a datum's or reference's name tag in the viewport, as the user clicks it."""
    if not key.startswith("datum:"):
        _click_mark(w, qtbot, key)
        return
    core = w.viewer.core
    qtbot.waitUntil(lambda: any(t["key"] == key for t in core.annotations.tags), timeout=10000)
    tag = next(t for t in core.annotations.tags if t["key"] == key)
    x, y = core.view.Convert(*[float(v) for v in tag["at"]])
    lines = tag["text"].split("\n")
    h = tag["height"] * len(lines) * 1.25
    wd = max(len(line) for line in lines) * tag["height"] * 0.62
    cx, cy = (x, y) if tag["centre"] else (x + wd / 2, y - h / 2)
    r = w.viewer.devicePixelRatioF()
    w.viewer.hover_at(round(cx / r), round(cy / r))
    w.viewer.click_at(round(cx / r), round(cy / r))
    qtbot.wait(50)
    assert key in core.marks, (key, core.marks)


def _inst(w, name):
    return next(i for i in w.assembly["instances"] if i["name"] == name)


def _joint(w, name):
    return next(j for j in w.assembly["joints"] if j["name"] == name)


def _shot(w, path):
    core = w.viewer.core
    core.fit_to(["plate", "block", "arm"])
    core.redraw()
    w._qtbot.wait(150)
    capture_window(w, w.viewer, path)


@pytest.mark.pr_ui
def test_constraints_move_a_floating_and_a_jointed_component(qtbot, tmp_path, evidence_dir, kernel):
    from gusset.app.window import MainWindow
    from gusset.service import ProjectService

    root = _project(tmp_path / "moves")
    service = ProjectService(root, kernel)
    service.regen()
    service.add_reference("p", "point", "top", near=(85, -55))
    service.add_dimension("p_x", "ref:p", "ref:right", value=85, direct=True)
    service.add_dimension("p_y", "ref:p", "ref:front", value=55, direct=True)
    service.add_reference("pl", "plane", "front", near=(0, 40), about="z")
    service.add_dimension("pl_tilt", "ref:pl", "ref:front", kind="angle", value=40, direct=True)
    service.add_reference("q", "point", "block/face/1", near=(-10, 70))  # on the block's top face (z 35), its middle
    settings = app_settings()
    settings.setValue("view/annotations", True)
    settings.setValue("view/references", True)
    w = MainWindow()
    w._qtbot = qtbot
    qtbot.addWidget(w)
    w.show()
    qtbot.waitExposed(w)
    w.open_project(root)
    qtbot.waitUntil(lambda: bool(w.assembly and w.assembly.get("ok")) and not w._first_load, timeout=90000)
    w.resize(1500, 950)
    out = evidence_dir / "constraints-move"
    qtbot.wait(300)
    assert w.assembly["annotations"]["moving"] == {"block": 6, "arm": 1}
    q0 = next(r for r in w.assembly["annotations"]["references"] if r["name"] == "q")
    assert q0["origin"] == pytest.approx([-10, 70, 35], abs=1e-6)
    assert w.joints_panel.sliders["hinge"]["angle"].isEnabled()  # free: the slider poses
    _shot(w, out / "1-before.png")

    # the floating block: its corner and the point; the block can move, so every constraint is offered
    w.viewer.clear_selection()
    _click(w, qtbot, "datum:block/corner")
    _click(w, qtbot, "reference:p")
    bar = w.selection_bar
    assert bar.pair is not None and bar.pair["offer"] is not None
    assert "coincident" in [k for k, b in bar.pair_buttons.items() if b.isVisible()], bar.text()
    _shot(w, out / "2-block-and-point-selected.png")
    before = set(_cons(w))
    bar.pair_buttons["coincident"].click()
    qtbot.waitUntil(lambda: len(set(_cons(w)) - before) == 1, timeout=90000)
    name = (set(_cons(w)) - before).pop()
    assert _cons(w)[name]["status"] == "ok"
    block = _inst(w, "block")
    assert block["moved"]["mm"] > 10 and block["free"] == 3
    corner = next(d for d in w.assembly["annotations"]["datums"] if d["name"] == "corner")
    assert corner["instance"] == "block"
    p = next(r for r in w.assembly["annotations"]["references"] if r["name"] == "p")
    assert p["origin"] == pytest.approx([85, -55, 0], abs=1e-6)  # the reference stayed: the part went to it
    assert "at=(-10, 70, 25)" in (root / "assembly.py").read_text()  # assembly.py keeps where it starts
    # the point sketched on the block's top face rode along: on the face's middle where the block ended up
    q = next(r for r in w.assembly["annotations"]["references"] if r["name"] == "q")
    top = [a + b for a, b in zip(block["pose"]["position"], [0, 0, 10], strict=True)]
    assert q["origin"] == pytest.approx(top, abs=1e-3) and "error" not in q  # the pose is given to 4 places
    drawn = next(r for r in w.viewer.core.annotations.data["references"] if r["name"] == "q")
    assert drawn["origin"] == pytest.approx(q["origin"])  # the viewport draws it there
    assert any(t["key"] == "reference:q" for t in w.viewer.core.annotations.tags)
    qtbot.waitUntil(lambda: "block moved" in w.statusBar().currentMessage(), timeout=10000)
    qtbot.wait(600)  # the glide
    _shot(w, out / "3-block-moved-onto-the-point.png")

    # the hinged arm: its spine and the tilted plane; Parallel turns it about the hinge
    w.select_annotation(None)
    w.viewer.clear_selection()
    _click(w, qtbot, "datum:arm/spine")
    _click(w, qtbot, "reference:pl")
    assert "parallel" in [k for k, b in bar.pair_buttons.items() if b.isVisible()], bar.text()
    _shot(w, out / "4-arm-and-plane-selected.png")
    before = set(_cons(w))
    bar.pair_buttons["parallel"].click()
    qtbot.waitUntil(lambda: len(set(_cons(w)) - before) == 1, timeout=90000)
    hinge = _joint(w, "hinge")
    assert hinge["values"]["angle"] == pytest.approx(40, abs=1e-4) and hinge["held"] == 1
    assert "angle=0" in (root / "assembly.py").read_text()
    qtbot.waitUntil(lambda: not w.joints_panel.sliders["hinge"]["angle"].isEnabled(), timeout=10000)
    assert "arm" not in w.assembly["annotations"]["moving"]
    qtbot.wait(600)
    _shot(w, out / "5-arm-turned-parallel.png")
    w.bottom_tabs.setCurrentWidget(w.joints_panel)
    held = w.joints_panel.frames["hinge"].findChildren(type(w.joints_panel.header))
    assert any("held by" in label.text() for label in held)
    qtbot.wait(100)
    capture_window(w, w.viewer, out / "6-hinge-slider-held.png")

    # Undo puts the arm back
    w.controller.run_async(service_of(w).undo)
    qtbot.waitUntil(lambda: _joint(w, "hinge")["values"]["angle"] == pytest.approx(0, abs=1e-6), timeout=90000)
    w.close()


def service_of(w):
    return w.controller.service

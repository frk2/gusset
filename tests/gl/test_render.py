"""Offscreen viewer render snapshots (needs OpenGL; software GL is fine)."""

import pytest
from PySide6.QtGui import QColor, QImage

from gusset.app.scene import items_from_results
from gusset.app.viewer import OCCViewerWidget

pytestmark = pytest.mark.gl

VIEWS = ("iso", "front", "top", "right")


def _coverage(path, background_tolerance=12) -> float:
    """Fraction of pixels that differ clearly from the corner (background) colour."""
    img = QImage(str(path))
    w, h = img.width(), img.height()
    bg = img.pixelColor(w // 2, 2)
    step = 4
    hits = total = 0
    for y in range(0, h, step):
        for x in range(0, w, step):
            c = img.pixelColor(x, y)
            total += 1
            if abs(c.red() - bg.red()) + abs(c.green() - bg.green()) + abs(c.blue() - bg.blue()) > background_tolerance:
                hits += 1
    return hits / total


@pytest.fixture(scope="module")
def scene(kernel, tmp_path_factory):
    import shutil

    from tests.conftest import EXAMPLE

    dest = tmp_path_factory.mktemp("render") / "demo_bracket"
    shutil.copytree(EXAMPLE, dest, ignore=shutil.ignore_patterns(".gusset"))
    return kernel.build(dest)["items"]


@pytest.fixture
def hidden_viewer(qtbot):
    from PySide6.QtCore import Qt

    w = OCCViewerWidget()
    w.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    w.resize(640, 480)
    qtbot.addWidget(w)
    w.show()
    w.ensure_core()
    return w


def test_render_snapshots(hidden_viewer, scene, evidence_dir):
    hidden_viewer.set_items(items_from_results(scene))
    for view in VIEWS:
        hidden_viewer.core.set_view(view)
        out = hidden_viewer.core.render_png(evidence_dir / f"render-{view}.png", 800, 600)
        img = QImage(str(out))
        assert (img.width(), img.height()) == (800, 600)
        cov = _coverage(out)
        assert 0.03 < cov < 0.9, f"{view}: {cov:.3f} of the image is geometry"


def test_hidden_viewers_stay_off_screen(hidden_viewer, qtbot):
    """A view not meant for the screen (WA_DontShowOnScreen) keeps its native window unmapped. OCCT mapped
    it itself, so the task report's renderer put a blank 480 × 320 window on the desktop once an agent task
    (such as Use <maker>) rendered its report. It still renders offscreen (the snapshots here)."""
    from gusset.app.task_report import PICTURE, ReportRenderer
    from tests.conftest import native_on_screen

    assert not native_on_screen(hidden_viewer)
    renderer = ReportRenderer()
    try:
        renderer._core()
        assert renderer.widget.size().toTuple() == PICTURE
        assert not native_on_screen(renderer.widget)
    finally:
        renderer.close()


def test_each_part_renders(hidden_viewer, scene, evidence_dir):
    items = items_from_results(scene)
    for item in items:
        hidden_viewer.set_items([item], fit=True)
        out = hidden_viewer.core.render_png(evidence_dir / f"part-{item.name}.png", 320, 240)
        assert _coverage(out) > 0.02, item.name


def test_gl_info(hidden_viewer, evidence_dir):
    info = hidden_viewer.core.gl_info()
    (evidence_dir / "gl-info.json").write_text(__import__("json").dumps(info, indent=1))
    assert info.get("GLversion")


@pytest.mark.gpu
def test_hardware_renderer(hidden_viewer):
    """GPU-only: the viewer runs on a hardware OpenGL driver, not a software rasteriser."""
    info = hidden_viewer.core.gl_info()
    device = (info.get("GLdevice", "") + " " + info.get("GLvendor", "")).lower()
    assert not any(s in device for s in ("llvmpipe", "softpipe", "swrast", "gdi generic", "microsoft basic")), device
    major = int(info["GLversion"].split(".")[0])
    assert major >= 4, info["GLversion"]


def test_assembly_renders_posed(evidence_dir, qtbot, tmp_path):
    """The renderer places instances by their joints and honours joint values (render_view(joints=...))."""
    import shutil

    from gusset.render import render_project
    from tests.conftest import EXAMPLE, REPO

    demo = tmp_path / "demo"
    shutil.copytree(EXAMPLE, demo, ignore=shutil.ignore_patterns(".gusset", "exports"))
    info = render_project(demo, evidence_dir / "render-assembly-iso.png", "iso", 800, 600)
    assert _coverage(evidence_dir / "render-assembly-iso.png") > 0.03 and "screw_m5x12" in info["items"]
    zoo = tmp_path / "zoo"
    shutil.copytree(REPO / "examples" / "joints_zoo", zoo, ignore=shutil.ignore_patterns(".gusset", "exports"))
    a = render_project(zoo, evidence_dir / "render-zoo-arm-0.png", "top", 640, 480, joints={"arm_hinge": 0})["out"]
    b = render_project(zoo, evidence_dir / "render-zoo-arm-90.png", "top", 640, 480, joints={"arm_hinge": 90})["out"]
    ia, ib = QImage(a), QImage(b)
    diff = sum(1 for y in range(0, 480, 4) for x in range(0, 640, 4) if ia.pixelColor(x, y) != ib.pixelColor(x, y))
    assert diff > 200, diff  # the arm moved


def test_metal_finish(hidden_viewer, evidence_dir):
    """Bodies shade physically based under the studio environment: a machined aluminium sphere
    reflects it (a wide range of tones, a highlight), a printed PETG one is matte and orange."""
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeSphere
    from OCP.gp import gp_Pnt

    from gusset.app.scene import SceneItem

    core = hidden_viewer.core
    assert core.pbr, "PBR shading is unavailable on this driver"
    assert core.view.IsImageBasedLighting()
    items = [SceneItem(name=name, kind="part", tag=tag, shape=BRepPrimAPI_MakeSphere(gp_Pnt(0, 0, 0), 20).Shape(),
                       provenance={"kind": "made", "material": material})
             for name, tag, material in (("alu", "MACHINED", "6061-T6"), ("petg", "PRINTED", "PETG"))]
    for item in items:
        hidden_viewer.set_items([item], fit=True)
        core.set_view("iso")
        out = core.render_png(evidence_dir / f"render-finish-{item.name}.png", 320, 320)
        img = QImage(str(out))
        tones = [img.pixelColor(x, y) for y in range(120, 200, 4) for x in range(120, 200, 4)]
        values = sorted(c.value() for c in tones)
        spread = values[-1] - values[0]
        if item.name == "alu":
            assert spread > 60, spread  # reflections, not one flat tone
            assert max(c.saturation() for c in tones) < 40  # grey metal, not a tinted plastic
        else:
            orange = tones[len(tones) // 2]
            assert orange.red() > orange.blue() + 60, orange.name()


def test_weld_bead_renders(evidence_dir, tmp_path):
    """A welded joint draws its bead (a cosmetic) around the joint; without cosmetics the parts are as before."""
    import shutil

    from gusset.render import render_project
    from tests.conftest import REPO

    zoo = tmp_path / "zoo"
    shutil.copytree(REPO / "examples" / "joints_zoo", zoo, ignore=shutil.ignore_patterns(".gusset", "exports"))
    on = render_project(zoo, evidence_dir / "render-weld-on.png", "iso", 800, 600, glyphs=False)["out"]
    off = render_project(zoo, evidence_dir / "render-weld-off.png", "iso", 800, 600, glyphs=False,
                         cosmetics=False)["out"]
    ia, ib = QImage(on), QImage(off)
    changed = [(x, y) for y in range(0, 600, 2) for x in range(0, 800, 2) if ia.pixelColor(x, y) != ib.pixelColor(x, y)]
    assert len(changed) > 300, len(changed)  # the bead and its zone
    xs, ys = [p[0] for p in changed], [p[1] for p in changed]
    assert max(xs) - min(xs) < 300 and max(ys) - min(ys) < 200  # only round the stop block


def test_annotations_render(evidence_dir, tmp_path):
    """The swingarm's datums, dimension and constraints are drawn in an offscreen render (as in the viewport):
    datum-coloured lines and tags appear; without annotations they do not."""
    import shutil

    from gusset.app.theme import CURRENT
    from gusset.render import render_project
    from tests.conftest import REPO

    arm = tmp_path / "swingarm"
    shutil.copytree(REPO / "examples" / "swingarm", arm, ignore=shutil.ignore_patterns(".gusset", "exports"))
    on = render_project(arm, evidence_dir / "render-annotations-on.png", "iso", 1000, 700, glyphs=False)["out"]
    off = render_project(arm, evidence_dir / "render-annotations-off.png", "iso", 1000, 700, glyphs=False,
                         annotations=False)["out"]
    datum = QColor(CURRENT.annotation["datum"])

    def cyan(image):
        return sum(1 for y in range(0, 700, 2) for x in range(0, 1000, 2)
                   if abs(image.pixelColor(x, y).hue() - datum.hue()) < 12 and image.pixelColor(x, y).saturation() > 120)

    assert cyan(QImage(on)) > 150 and cyan(QImage(off)) < 10


def test_high_quality_ground_and_shadow(monkeypatch, qtbot, scene, evidence_dir):
    """The "high" tier (forced here, so software GL runs it too) draws a ground under the scene with the parts'
    shadow on it, keeps the ground out of the fit, and hides it when the camera looks from below."""
    from PySide6.QtCore import Qt

    monkeypatch.setenv("GUSSET_VIEW_QUALITY", "high")
    w = OCCViewerWidget()
    w.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    w.resize(640, 480)
    qtbot.addWidget(w)
    w.show()
    core = w.ensure_core()
    assert core.quality == "high" and core.ground is not None
    core.set_items(items_from_results(scene))
    core.set_view("iso")
    with_ground = QImage(str(core.render_png(evidence_dir / "render-high-iso.png", 800, 600)))
    assert core.ground.shown
    scale = core.view.Camera().Scale()

    ground, core.ground = core.ground, None  # the same view without the ground
    ground._show(False)
    core.set_view("iso")
    assert core.view.Camera().Scale() == pytest.approx(scale, rel=1e-3)  # the ground never widens the fit
    core.render_png(evidence_dir / "render-high-iso-bare.png", 800, 600)  # evidence: the view without the ground
    core.ground = ground
    # the shadow: the same view with the overhead light's shadows off. Against the ground itself, not the bare
    # background: on the dark theme's floor a shadow cannot fall far below an already dark background.
    from gusset.app.look import _lights

    sun = next(light for light in _lights(core.viewer) if light.ToCastShadows())
    core.set_view("iso")
    sun.SetCastShadows(False)
    unshadowed = QImage(str(core.render_png(evidence_dir / "render-high-iso-unshadowed.png", 800, 600)))
    sun.SetCastShadows(True)
    darker = sum(
        1
        for y in range(0, 600, 4)
        for x in range(0, 800, 4)
        if sum(unshadowed.pixelColor(x, y).getRgb()[:3]) - sum(with_ground.pixelColor(x, y).getRgb()[:3]) > 24
    )
    assert darker / (200 * 150) > 0.01, "no shadow on the ground"

    core.set_view("bottom")
    core.render_png(evidence_dir / "render-high-bottom.png", 800, 600)
    assert not ground.shown


def test_threads_render(evidence_dir, tmp_path):
    """Tapped holes, a turned thread, a screw and a nut draw their threads (cosmetics) in a render; without
    cosmetics the bodies are plain, as before."""
    from gusset.render import render_project
    from tests.fixtures import thread_lab

    lab = thread_lab.make(tmp_path / "lab")
    on = render_project(lab, evidence_dir / "render-threads-on.png", "iso", 1000, 600, loose=True)
    assert not on["errors"]
    off = render_project(lab, evidence_dir / "render-threads-off.png", "iso", 1000, 600, loose=True,
                         cosmetics=False)["out"]
    ia, ib = QImage(on["out"]), QImage(off)
    changed = [(x, y) for y in range(0, 600, 2) for x in range(0, 1000, 2) if ia.pixelColor(x, y) != ib.pixelColor(x, y)]
    assert len(changed) > 1500, len(changed)  # ridges on four bodies
    # every body's threads: the changes spread over the row of bodies, not one spot
    xs = sorted(p[0] for p in changed)
    assert xs[-1] - xs[0] > 400, (xs[0], xs[-1])

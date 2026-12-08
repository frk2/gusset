"""The busy gears in the viewport's corner: the kernel's while it works, an agent's while one does, gone when idle."""

import pytest
from PySide6.QtGui import QColor, QGuiApplication, QImage

from gusset.activity import KERNEL, LOG
from gusset.app import busy_gear
from gusset.app.theme import CURRENT
from tests.ui.helpers import open_window


def _corner_has(viewer, color: str, image: QImage | None = None) -> bool:
    """Whether the viewport's bottom-right corner (on screen, or ``image``) shows ``color`` (within a few levels)."""
    if image is None:
        image = QGuiApplication.primaryScreen().grabWindow(int(viewer.winId())).toImage()
    want = QColor(color)
    ratio = image.devicePixelRatio()
    w, h = int(image.width() / ratio), int(image.height() / ratio)
    for x in range(w - 70, w, 2):
        for y in range(h - 70, h, 2):
            c = image.pixelColor(round(x * ratio), round(y * ratio))
            if abs(c.red() - want.red()) + abs(c.green() - want.green()) + abs(c.blue() - want.blue()) < 24:
                return True
    return False


def _caption(viewer) -> QImage:
    """The screen left of the gears, where their caption is."""
    image = QGuiApplication.primaryScreen().grabWindow(int(viewer.winId())).toImage()
    ratio = image.devicePixelRatio()
    return image.copy(image.width() - round(300 * ratio), image.height() - round(70 * ratio),
                      round(240 * ratio), round(70 * ratio))


@pytest.mark.pr_ui
def test_gears_turn_while_kernel_or_agent_works_and_go_when_idle(qtbot, demo_project, tmp_path):
    window = open_window(qtbot, demo_project)
    gear, viewer = window.busy_gear, window.viewer
    qtbot.waitUntil(lambda: LOG.running(KERNEL) is None and not gear.turning, timeout=60000)
    assert not _corner_has(viewer, CURRENT.gear[0]) and not _corner_has(viewer, CURRENT.gear[1])

    # the kernel works: its gear shows after SHOW_AFTER, captioned with the step, and turns
    LOG.set_now(KERNEL, "build demo_bracket › part bracket: meshing")
    try:
        gear.update()
        assert gear.wanted == (False, False, "")  # not at once: a quick request never flickers
        qtbot.waitUntil(lambda: gear.turning, timeout=3000)
        overlay = viewer.core.gear
        assert overlay.state == (True, False, "Building bracket")
        angle = overlay.angle
        qtbot.waitUntil(lambda: overlay.angle > angle + 0.3, timeout=3000)
        qtbot.waitUntil(lambda: _corner_has(viewer, CURRENT.gear[0]), timeout=3000)
        building = _caption(viewer)
        # Gusset's own renders (the agent's, Capture) leave the gears out
        png = viewer.core.render_png(tmp_path / "render.png", viewer.width(), viewer.height())
        assert not _corner_has(viewer, CURRENT.gear[0], QImage(str(png)))

        # an agent works too: its gear meshes beside the kernel's
        window.agents_busy = lambda: True
        window._on_any_busy()
        assert gear.agent
        qtbot.waitUntil(lambda: overlay.state[:2] == (True, True), timeout=3000)
        qtbot.waitUntil(lambda: _corner_has(viewer, CURRENT.gear[1]), timeout=3000)
    finally:
        LOG.set_now(KERNEL, None)

    # the kernel idle: the agent's gear alone, "Agent working"
    qtbot.waitUntil(lambda: overlay.state == (False, True, busy_gear.AGENT_CAPTION), timeout=3000)
    assert gear.turning
    qtbot.waitUntil(lambda: _caption(viewer) != building, timeout=3000)  # the caption's text changed on screen

    # both idle: nothing in the corner, and nothing turns
    window.agents_busy = lambda: False
    window._on_any_busy()
    qtbot.waitUntil(lambda: not gear.turning and not overlay.shown, timeout=3000)
    qtbot.waitUntil(lambda: not _corner_has(viewer, CURRENT.gear[0]) and not _corner_has(viewer, CURRENT.gear[1]),
                    timeout=3000)
    window.close()


@pytest.mark.parametrize(("now", "caption"), [
    ("build demo_bracket", "Building demo_bracket"),
    ("build demo_bracket › part bracket: meshing", "Building bracket"),
    ("build demo › component nema17", "Loading nema17"),
    ("build demo › assembly: interference", "Solving the assembly"),
    ("starting the kernel worker", "Starting the kernel worker"),
    ("render " + "x" * 60, "Render " + "x" * 28 + "…"),
    (None, ""),
])
def test_caption_says_the_innermost_step(now, caption):
    assert busy_gear.caption_of(now) == caption

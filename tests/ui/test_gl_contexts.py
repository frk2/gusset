"""OCCT's OpenGL context beside Qt's own: once a Qt WebEngine view (the vendor browser) is in the window, Qt
composites it with OpenGL and caches which of its contexts is current. OCCT switches contexts behind Qt's back,
so the viewer releases Qt's context before every OCCT call (``viewer.release_qt_gl``); without that Qt draws
into OCCT's context and the viewport fails ("glBufferData ... failed", "Main FBO ... initialization has
failed") and flickers."""

from __future__ import annotations

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QOffscreenSurface, QOpenGLContext

from gusset.app.capture import capture_window
from tests.ui.helpers import open_window

pytestmark = pytest.mark.gl

# A page that repaints every frame, so Qt composites the window with OpenGL all the time (local, no network).
ANIMATED = ("<html><body><canvas id=c width=300 height=300></canvas><script>let t=0;function f(){"
            "const x=document.getElementById('c').getContext('2d');x.fillStyle='hsl('+(t++%360)+',80%,50%)';"
            "x.fillRect(0,0,300,300);document.title=String(t);requestAnimationFrame(f)}f()</script></body></html>")


@pytest.mark.pr_ui
@pytest.mark.parametrize("report_first", [False, True])
def test_close_views_without_an_intervening_redraw(qtbot, monkeypatch, report_first):
    """Closing the viewport and the hidden report view back to back used to crash removing the second grid.
    Force the GPU tier on software GL too. Checking NVIDIA's native context lifetime needs a real GPU."""
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox

    from gusset.app.scene import SceneItem
    from gusset.app.viewer import OCCViewerWidget

    monkeypatch.setenv("GUSSET_VIEW_QUALITY", "high")
    viewport, report = OCCViewerWidget(), OCCViewerWidget()
    report.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    for widget in (viewport, report):
        qtbot.addWidget(widget)
        widget.resize(360, 260)
        widget.show()
        core = widget.ensure_core()
        core.set_items([SceneItem("block", "part", "MACHINED", BRepPrimAPI_MakeBox(10, 10, 10).Shape())], fit=True)
        assert core.ground.shown

    first, last = (report, viewport) if report_first else (viewport, report)
    first.close()
    ctx = last.core.view.View().GlWindow().GetGlContext()
    assert ctx.IsCurrent() and ctx.ShaderManager().IsSameContext(ctx)
    del ctx  # let OCCT destroy it on close
    last.close()
    assert viewport.core is report.core is None


@pytest.mark.pr_ui
def test_occt_calls_release_qts_context(qtbot, plate_project, fake_cli):
    w = open_window(qtbot, plate_project, count=1)
    ctx, surface = QOpenGLContext(), QOffscreenSurface()
    surface.create()
    assert ctx.create() and ctx.makeCurrent(surface)
    assert QOpenGLContext.currentContext() is ctx
    w.viewer.core.view.Redraw()
    assert QOpenGLContext.currentContext() is None  # Qt makes its context current again before its next GL call
    assert ctx.makeCurrent(surface)
    w.viewer.core.context.UpdateCurrentViewer()
    assert QOpenGLContext.currentContext() is None
    ctx.doneCurrent()


@pytest.mark.pr_ui
def test_viewer_beside_a_webengine_view_draws_cleanly(qtbot, plate_project, fake_cli, evidence_dir, capfd):
    from PySide6.QtWebEngineWidgets import QWebEngineView

    from gusset.app.window import MainWindow

    # Let Qt choose an OpenGL surface before OCCT binds its native window. Adding the
    # first WebEngine view to an already shown window can replace that window on X11.
    w = MainWindow()
    qtbot.addWidget(w)
    page = QWebEngineView()
    try:
        w._dock("Page", page, Qt.DockWidgetArea.RightDockWidgetArea, 400)
        page.setHtml(ANIMATED)
        w.show()
        qtbot.waitExposed(w)
        w.open_project(plate_project)
        qtbot.waitUntil(lambda: w.viewer.view_started and bool(w.viewer.core.ais), timeout=30000)
        qtbot.waitUntil(lambda: page.title().isdigit() and int(page.title()) > 5, timeout=30000)
        core = w.viewer.core
        window_id = int(w.viewer.winId())
        for i in range(60):
            core.set_items(list(core.items.values()))  # new buffers for every presentation
            w.statusBar().showMessage(f"redraw {i}")  # Qt composites the window again
            if i % 10 == 0:
                w.resize(w.width() - 7, w.height())  # OCCT sizes its frame buffers again
            qtbot.wait(20)
        frames = int(page.title())
        qtbot.wait(300)
        assert int(page.title()) > frames  # the page still draws
        assert int(w.viewer.winId()) == window_id
        capture_window(w, w.viewer, evidence_dir / "ui-viewer-beside-webengine.png")
    finally:
        out = capfd.readouterr()
        page.setParent(None)
        page.deleteLater()  # before the default profile goes at exit
        qtbot.wait(50)
    errors = [line for line in (out.out + out.err).splitlines()
              if any(s in line for s in ("TKOpenGl | Type: Error", "glXMakeCurrent() has failed", "glBufferData", "VBO creation", "Main FBO"))]
    assert not errors, errors[:6]


@pytest.mark.pr_ui
def test_a_closed_windows_viewer_freed_late_does_not_break_the_next_window(qtbot, plate_project, tmp_path, fake_cli,
                                                                           evidence_dir):
    """All viewers share one OpenGL driver. Something that keeps a closed window's viewer (a slot left on its
    controller, a closure) used to keep its OCCT objects, and freeing them later, with the next window's context
    current, crashed that window's next redraw on Windows (an access violation). Closing the viewer frees them."""
    import gc
    import shutil

    first = open_window(qtbot, plate_project, count=1)
    stray = [first.viewer.core]  # what a slot left on the closed window's controller would hold
    first.close()
    left = sorted(k for k, v in vars(stray[0]).items() if type(v).__module__.startswith("OCP"))
    again = tmp_path / "again"
    shutil.copytree(plate_project, again, ignore=shutil.ignore_patterns(".gusset"))
    second = open_window(qtbot, again, count=1)
    qtbot.wait(200)  # the second window has drawn: its context is the current one
    stray.clear()
    gc.collect()  # the closed viewer goes now
    core = second.viewer.core
    for _ in range(3):
        core.set_items(list(core.items.values()))
        second.viewer.repaint()
        qtbot.wait(50)
    capture_window(second, second.viewer, evidence_dir / "ui-viewer-after-a-late-free.png")
    assert core.ais and not core.closed
    assert not left, f"the closed viewer still held OCCT objects: {left}"

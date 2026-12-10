"""Startup: the window goes on screen before OCCT's bindings load, so the desktop's dock or taskbar shows Gusset at once.

OCCT's bindings (OCP, about 380 MB of native libraries) take half a second or more to load, a second or two on a cold
start. The window and everything it imports keep them out of their top-level imports; the view loads them when it
starts, a turn after the window's first paint (app/viewport.py). A top-level OCP import anywhere in the window's
imports brings the wait back: these probes fail then and name the module.
"""

from __future__ import annotations

import os
import subprocess
import sys
import textwrap

import pytest

from gusset.app import viewer, viewport

pytestmark = pytest.mark.gl

FIRST_IMPORTER = textwrap.dedent("""
    import builtins, sys, traceback
    real = builtins.__import__
    def imp(name, globals=None, *args, **kwargs):
        if name.startswith("OCP") and "OCP" not in sys.modules:
            where = [f"{f.filename.split('src/')[-1]}:{f.lineno}" for f in traceback.extract_stack()[:-1]
                     if "gusset" in f.filename and "site-packages" not in f.filename]
            print("OCP first imported by", " <- ".join(reversed(where)), file=sys.stderr)
        return real(name, globals, *args, **kwargs)
    builtins.__import__ = imp
""")


def _run(code: str, tmp_path) -> subprocess.CompletedProcess:
    env = {**os.environ, "GUSSET_SETTINGS": str(tmp_path / "settings.ini")}
    return subprocess.run([sys.executable, "-c", FIRST_IMPORTER + textwrap.dedent(code)], cwd=tmp_path, env=env,
                          capture_output=True, text=True, timeout=120)


@pytest.mark.pr_ui
def test_the_window_imports_no_occt(tmp_path):
    result = _run("""
        import gusset.app.main, gusset.app.window
        print("OCP" in sys.modules)
    """, tmp_path)
    assert result.returncode == 0, result.stderr
    assert result.stdout.split() == ["False"], result.stderr


@pytest.mark.pr_ui
def test_gusset_shows_its_window_before_occt_loads_and_then_starts_the_view(tmp_path):
    """``gusset`` with no project: the window is built, shown and on screen (exposed) before OCP loads; the view then
    loads it and starts."""
    result = _run("""
        from PySide6.QtCore import QEvent, QObject, QTimer
        from PySide6.QtWidgets import QApplication
        from gusset.app import main, window

        seen = []
        Main = window.MainWindow
        show = Main.show

        def shown(self):
            seen.append(("show", "OCP" in sys.modules))
            show(self)

            class Exposed(QObject):
                def eventFilter(self, obj, event):
                    if event.type() == QEvent.Type.Expose and obj.isExposed() and len(seen) == 1:
                        seen.append(("exposed", "OCP" in sys.modules))
                    return False

            self._exposed = Exposed(self)
            self.windowHandle().installEventFilter(self._exposed)

            def started():
                if self.viewer.view_started:
                    print(seen, "OCP" in sys.modules, flush=True)
                    self._poll.stop()
                    QApplication.instance().quit()  # main() returns: the kernel and agent sessions close as usual

            self._poll = QTimer(self, interval=20)
            self._poll.timeout.connect(started)
            self._poll.start()

        Main.show = shown
        main.main([])
    """, tmp_path)
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "[('show', False), ('exposed', False)] True", result.stderr


@pytest.mark.pr_ui
def test_the_viewports_view_names_are_the_viewers():
    assert viewport.VIEW_NAMES == tuple(viewer.VIEWS)
    assert viewer.OCCViewerWidget is viewport.OCCViewerWidget  # its old home still names it

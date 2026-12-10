"""The startup window: on screen before OCCT and the main window load, so the dock shows Gusset at once, then closed
when the main window is on screen."""

from __future__ import annotations

import os
import subprocess
import sys
import textwrap

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QMainWindow

from gusset import __version__
from gusset.app import startup


@pytest.mark.pr_ui
def test_startup_window_shows_at_once_and_hands_over_to_the_main_window(qtbot):
    starting = startup.show(__version__, "swingarm")  # hand_over deletes it: not qtbot's to close
    # on screen when show() returns: the caller's imports block the event loop next
    assert starting.isVisible() and starting.windowHandle().isExposed()
    # an ordinary window, which docks and taskbars list (they skip a splash screen's type)
    assert starting.windowType() == Qt.WindowType.Window
    assert starting.windowTitle() == "Gusset" and not starting.windowIcon().isNull()
    assert starting.status.text() == "Opening swingarm…"

    main = QMainWindow()
    qtbot.addWidget(main)
    startup.hand_over(starting, main)
    assert starting.isVisible()  # until the main window is on screen: the app is never without a window
    with qtbot.waitSignal(starting.destroyed, timeout=5000):
        main.show()
    assert main.isVisible()


@pytest.mark.pr_ui
def test_main_shows_the_startup_window_before_occt_loads(tmp_path):
    """``gusset`` puts the startup window on screen before it imports the main window and OCCT's bindings."""
    code = textwrap.dedent("""
        import sys
        from gusset.app import main, startup
        real = startup.show
        def show(*args, **kwargs):
            window = real(*args, **kwargs)
            print("OCP" in sys.modules, "gusset.app.window" in sys.modules, window.windowHandle().isExposed(),
                  window.status.text(), flush=True)
            raise SystemExit(0)
        startup.show = show
        main.main([])
    """)
    env = {**os.environ, "GUSSET_SETTINGS": str(tmp_path / "settings.ini")}
    result = subprocess.run([sys.executable, "-c", code], cwd=tmp_path, env=env, capture_output=True, text=True,
                            timeout=60)
    assert result.returncode == 0, result.stderr
    assert result.stdout.split() == ["False", "False", "True", "Starting…"]

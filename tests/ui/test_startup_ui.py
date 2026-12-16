"""Startup: the window goes on screen before OCCT's bindings load, so the desktop's dock or taskbar shows Gusset at once.

OCCT's bindings (OCP, about 380 MB of native libraries) take half a second or more to load, a second or two on a cold
start. The window and everything it imports keep them out of their top-level imports; the view loads them when it
starts, a turn after the window's first paint (app/viewport.py). A top-level OCP import anywhere in the window's
imports brings the wait back: these probes fail then and name the module.

The project opens once the window is on screen (``turns.after_shown``), and its model shows while a slow part still
builds (``runner.build_project``'s ``progress``; asked for by Faraz on 2026-12-09: "the window should appear first and
then the model should load lazily").
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import textwrap

import pytest

from gusset.app import viewer, viewport
from gusset.app.capture import capture_window
from gusset.app.window import MainWindow
from gusset.kernel import runner
from tests.ui.helpers import activate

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
@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="OCCT uses X11 on Linux")
@pytest.mark.parametrize(("requested", "expected"), [
    ("", "xcb"),
    ("wayland;xcb", "xcb"),  # Omarchy's desktop default
    ("wayland", "xcb"),
    ("wayland-egl;xcb:grab", "xcb:grab"),
    ("xcb", "xcb"),
    ("offscreen", "offscreen"),
])
def test_linux_viewer_platform(monkeypatch, requested, expected):
    from gusset.qtenv import display_error, prepare_qt_platform

    monkeypatch.setenv("QT_QPA_PLATFORM", requested)
    monkeypatch.delenv("DISPLAY", raising=False)
    prepare_qt_platform()
    assert os.environ["QT_QPA_PLATFORM"] == expected
    assert bool(display_error()) == expected.startswith("xcb")


@pytest.mark.pr_ui
@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="OCCT uses X11 on Linux")
@pytest.mark.parametrize("display", [None, ":59999"])
def test_missing_x_display_exits_cleanly(tmp_path, monkeypatch, display):
    monkeypatch.setenv("QT_QPA_PLATFORM", "wayland;xcb")
    if display is None:
        monkeypatch.delenv("DISPLAY", raising=False)
    else:
        monkeypatch.setenv("DISPLAY", display)
    result = _run("""
        from gusset.app.main import main
        sys.exit(main([]))
    """, tmp_path)
    assert result.returncode == 1, result.stderr  # a Qt abort would be -SIGABRT
    assert len(result.stderr.splitlines()) == 1
    assert (display or "DISPLAY is unset") in result.stderr
    assert "XWayland" in result.stderr


@pytest.mark.pr_ui
def test_gusset_shows_its_window_before_occt_loads_and_then_starts_the_view(tmp_path, monkeypatch):
    """``gusset`` with no project: the window is built, shown and on screen (exposed) before OCP loads; the view then
    loads it and starts."""
    if sys.platform.startswith("linux"):
        monkeypatch.setenv("QT_QPA_PLATFORM", "wayland;xcb")
    result = _run("""
        from PySide6.QtCore import QEvent, QObject, QTimer
        from PySide6.QtWidgets import QApplication
        from gusset.app import main, window

        seen = []
        Main = window.MainWindow
        show = Main.show

        def shown(self):
            if sys.platform.startswith("linux"):
                assert QApplication.platformName() == "xcb"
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
    assert "[('show', False), ('exposed', False)] True" in result.stdout.splitlines(), result.stderr


@pytest.mark.pr_ui
@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="Linux font discovery")
def test_viewer_without_occt_default_fonts(tmp_path):
    """Reproduce a desktop with fonts outside OCCT's short lists, even on a machine with DejaVu.
    Change the process-wide font database only in this subprocess.
    """
    result = _run("""
        from gusset.qtenv import prepare_qt_platform
        prepare_qt_platform()
        from PySide6.QtWidgets import QApplication
        app = QApplication(["gusset"])
        from OCP.Font import Font_FontMgr
        from OCP.TCollection import TCollection_AsciiString
        from gusset.app import annotations, viewport

        manager = Font_FontMgr.GetInstance_s()
        for alias in ("sans-serif", "serif"):
            manager.RemoveFontAlias(TCollection_AsciiString(alias), TCollection_AsciiString(""))
            assert not annotations.has_glyphs(alias, "TOP")
        annotations._font = "Missing theme family"
        widget = viewport.OCCViewerWidget()
        widget.show()
        core = widget.ensure_core()
        core.redraw()
        assert annotations.has_glyphs(core.cube.Font().ToCString(), "TOP FRONT RIGHT")
        assert annotations.has_glyphs("serif", "XYZ")
        assert annotations.has_glyphs(annotations.label_font(), "pivot 420")
        widget.close()
    """, tmp_path)
    output = result.stdout + result.stderr
    assert result.returncode == 0, output
    assert "Font_FontMgr," not in output
    assert "Fontconfig error:" not in output and "Fontconfig warning:" not in output


@pytest.mark.pr_ui
def test_building_the_window_puts_no_other_window_on_screen(tmp_path):
    """Only the main window goes on the desktop while it is built and shown. A widget made visible before it has a
    parent (a stacked layout's page, ``setVisible`` on a parentless button) is mapped as a window of its own for a
    moment, and GNOME's dock then left Gusset's running icon out (found 2026-12-10)."""
    result = _run("""
        from PySide6.QtCore import QEvent, QObject
        from PySide6.QtWidgets import QApplication, QWidget
        from gusset.qtenv import prepare_qt_platform, set_app_identity

        prepare_qt_platform()
        set_app_identity()
        app = QApplication(sys.argv[:1])

        class Shown(QObject):
            def eventFilter(self, obj, event):
                if event.type() == QEvent.Type.Show and isinstance(obj, QWidget) and obj.isWindow():
                    print(type(obj).__name__, obj.objectName() or "-", flush=True)
                return False

        shown = Shown()
        app.installEventFilter(shown)
        from gusset.app.window import MainWindow

        w = MainWindow()
        w.show()
        app.processEvents()
        w.close()
    """, tmp_path)
    assert result.returncode == 0, result.stderr
    assert result.stdout.split("\n")[:-1] == ["MainWindow -"], result.stdout


@pytest.mark.pr_ui
def test_the_viewports_view_names_are_the_viewers():
    assert viewport.VIEW_NAMES == tuple(viewer.VIEWS)
    assert viewer.OCCViewerWidget is viewport.OCCViewerWidget  # its old home still names it


@pytest.mark.pr_ui
def test_a_project_opens_once_the_window_is_on_screen(tmp_path):
    """``gusset <project>``: the project (its files, the kernel worker) starts after the window is exposed, and before
    the view loads OCCT."""
    project = tmp_path / "proj"
    project.mkdir()
    (project / "gusset.toml").write_text('[project]\nname = "Empty"\nunits = "mm"\n', encoding="utf-8")
    result = _run(f"""
        from PySide6.QtCore import QEvent, QObject
        from PySide6.QtWidgets import QApplication
        from gusset.app import main, window

        seen = []
        Main = window.MainWindow
        show, open_project = Main.show, Main.open_project

        def shown(self):
            show(self)

            class Exposed(QObject):
                def eventFilter(self, obj, event):
                    if event.type() == QEvent.Type.Expose and obj.isExposed() and not seen:
                        seen.append("exposed")
                    return False

            self._exposed = Exposed(self)
            self.windowHandle().installEventFilter(self._exposed)

        def opened(self, root):
            seen.append(("open", "OCP" in sys.modules))
            open_project(self, root)
            print(seen, flush=True)
            QApplication.instance().quit()

        Main.show, Main.open_project = shown, opened
        main.main([{str(project)!r}])
    """, tmp_path)
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "['exposed', ('open', False)]", result.stderr


@pytest.mark.pr_ui
def test_the_model_shows_while_a_slow_part_builds(qtbot, demo_project, evidence_dir):
    """The knob took seconds last time: the rest of the model shows first, in the viewport only (the tree, checks and
    BOM wait for the whole build), with the set screw that only the knob holds; then the whole build."""
    knob = demo_project / "parts" / "knob.py"
    knob.write_text(knob.read_text(encoding="utf-8") + "\nimport time\ntime.sleep(4)\n", encoding="utf-8")
    cache = demo_project / ".gusset" / "cache"
    cache.mkdir(parents=True)
    (cache / runner.SECONDS_FILE).write_text(json.dumps({"part:knob": 4.0}), encoding="utf-8")
    w = MainWindow()
    qtbot.addWidget(w)
    w.resize(1400, 900)
    w.show()
    qtbot.waitExposed(w)
    activate(qtbot, w)
    w.open_project(demo_project)

    # The kernel can also send earlier progress snapshots if the quick sources take PROGRESS_SECONDS.
    # Check the partial scene just before the slow knob, once all the other sources have built.
    qtbot.waitUntil(lambda: w._partial_shown and w.viewer.core is not None and bool(w.viewer.core.ais)
                    and "building knob" in w.statusBar().currentMessage(), timeout=120000)
    shown = {i.name for i in w.scene_items}
    assert {"base_plate", "shaft", "bearing", "bracket", "screw_1"} <= shown
    assert not shown & {"knob", "knob_set_screw"}
    assert w.loose == {"clevis", "handle"}  # in no instance: hidden from the assembly view, as after a whole build
    assert set(w.viewer.core.ais) == shown - w.loose
    assert w.items == {} and w.assembly is None  # the tree, checks and BOM: the whole build's
    capture_window(w, w.viewer, evidence_dir / "model-while-knob-builds.png")

    qtbot.waitUntil(lambda: "knob" in w.items and not w._partial_shown, timeout=120000)
    assert {"knob", "knob_set_screw"} <= {i.name for i in w.scene_items}
    assert {"knob", "knob_set_screw"} <= set(w.viewer.core.ais)
    assert (w.assembly or {}).get("ok")
    capture_window(w, w.viewer, evidence_dir / "model-whole-build.png")


@pytest.mark.pr_ui
@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="Hyprland's XWayland")
def test_unscaled_xwayland_uses_monitor_scales_only_when_needed(monkeypatch):
    from gusset.qtenv import xwayland_screen_scales

    monkeypatch.setenv("QT_QPA_PLATFORM", "xcb")
    monkeypatch.setenv("HYPRLAND_INSTANCE_SIGNATURE", "test")
    monkeypatch.setenv("WAYLAND_DISPLAY", "wayland-test")
    for key in ("QT_SCALE_FACTOR", "QT_SCREEN_SCALE_FACTORS", "QT_FONT_DPI", "QT_AUTO_SCREEN_SCALE_FACTOR",
                "QT_ENABLE_HIGHDPI_SCALING"):
        monkeypatch.delenv(key, raising=False)

    option = {"bool": True}

    def output(command, **kwargs):
        assert command[:2] == ["hyprctl", "-j"]
        if command[2:] == ["getoption", "xwayland:force_zero_scaling"]:
            return json.dumps(option)
        assert command[2:] == ["monitors"]
        return b'[{"name":"DP-1","scale":1.6},{"name":"HDMI-A-1","scale":1},{"name":"DP-2","scale":2}]'

    monkeypatch.setattr(subprocess, "check_output", output)
    assert xwayland_screen_scales() == "DP-1=1.6;DP-2=2.0"
    option["bool"] = False
    assert not xwayland_screen_scales()
    option["bool"] = True
    for key in ("QT_SCALE_FACTOR", "QT_SCREEN_SCALE_FACTORS"):
        monkeypatch.setenv(key, "1.25")
        assert not xwayland_screen_scales()
        monkeypatch.delenv(key)
    monkeypatch.delenv("WAYLAND_DISPLAY")
    assert not xwayland_screen_scales()


@pytest.mark.pr_ui
def test_omarchy_text_size_when_xcb_only_has_the_fallback(qapp, tmp_path, monkeypatch):
    from PySide6.QtGui import QFontInfo

    from gusset.app import theme

    monkeypatch.setenv("HYPRLAND_INSTANCE_SIGNATURE", "test")
    monkeypatch.setenv("WAYLAND_DISPLAY", "wayland-test")
    monkeypatch.delenv("QT_FONT_DPI", raising=False)
    monkeypatch.setattr(theme.Path, "home", lambda: tmp_path)
    monkeypatch.setattr(QFontInfo, "pixelSize", lambda self: 12)
    config = tmp_path / ".config/omarchy/shell.toml"
    config.parent.mkdir(parents=True)
    config.write_text("[font]\nbase-size = 14\n")
    assert theme.desktop_text_size() == 14
    monkeypatch.setattr(QFontInfo, "pixelSize", lambda self: 15)
    assert theme.desktop_text_size() == 15  # a configured Qt desktop font wins

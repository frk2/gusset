"""Qt platform setup shared by the app, offscreen renders and tests."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from functools import cache

_PRELOADED = None


def preload_opengl() -> None:
    """Windows: load the opengl32.dll named by ``GUSSET_OPENGL_DLL`` before Qt or OCCT do.

    Windows reuses an already loaded module of the same name, so this selects a
    software OpenGL such as Mesa llvmpipe on machines without a GPU driver (CI).
    """
    global _PRELOADED
    path = os.environ.get("GUSSET_OPENGL_DLL")
    if sys.platform == "win32" and path and _PRELOADED is None:
        import ctypes

        try:
            os.add_dll_directory(os.path.dirname(os.path.abspath(path)))
            _PRELOADED = ctypes.WinDLL(os.path.abspath(path))
        except OSError as exc:
            print(f"gusset: could not load GUSSET_OPENGL_DLL={path}: {exc}", file=sys.stderr)
            _PRELOADED = False


def loaded_opengl_module() -> str:
    """Windows: the path of the opengl32.dll this process uses ("" elsewhere)."""
    if sys.platform != "win32":
        return ""
    import ctypes
    from ctypes import wintypes

    handle = ctypes.windll.kernel32.GetModuleHandleW("opengl32.dll")
    if not handle:
        return ""
    buf = ctypes.create_unicode_buffer(1024)
    ctypes.windll.kernel32.GetModuleFileNameW(wintypes.HMODULE(handle), buf, 1024)
    return buf.value


@cache
def _preload_fontconfig() -> None:
    """Resolve OCCT's Fontconfig calls against the host library, before importing OCP.

    The Linux wheel brings Fontconfig 2.13.1. It cannot parse newer system font rules
    (generic families on Arch), even though OCCT only asks for the font directories.
    Use the same ABI as Qt, leaving the wheel's copy as a fallback on minimal systems.
    """
    import ctypes

    try:
        ctypes.CDLL("libfontconfig.so.1", mode=ctypes.RTLD_GLOBAL)
    except OSError:
        pass


def prepare_qt_platform() -> None:
    """OCCT draws into a native X11 window on Linux, so use Qt's xcb platform there.

    A Wayland window's winId() is invalid for OCCT's Xw_Window. Desktops such
    as Omarchy set QT_QPA_PLATFORM=wayland;xcb, so skip native Wayland even
    when it is available. Keep other overrides and their plugin options.
    """
    preload_opengl()
    if sys.platform.startswith("linux"):
        _preload_fontconfig()
        platforms = os.environ.get("QT_QPA_PLATFORM", "").split(";")
        choices = [p for p in platforms if p and not p.lower().startswith("wayland")]
        os.environ["QT_QPA_PLATFORM"] = ";".join(choices) or "xcb"
    # Qt WebEngine (an agentic catalog's background browser, McMaster's session; child processes) needs shared OpenGL contexts,
    # set before the QApplication exists. OCCT's viewer draws into its own native window and context.
    from PySide6.QtCore import QCoreApplication, Qt

    if QCoreApplication.instance() is None:
        QCoreApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts)


def display_error() -> str | None:
    """Check the desktop before QApplication, which aborts if xcb cannot connect."""
    if not sys.platform.startswith("linux"):
        return None
    platforms = os.environ.get("QT_QPA_PLATFORM", "xcb").split(";")
    if any(p.partition(":")[0].lower() != "xcb" for p in platforms):
        return None  # keep explicit alternatives such as offscreen
    display = os.environ.get("DISPLAY")
    if not display:
        return "DISPLAY is unset. Start Gusset from a desktop session with X11 or XWayland."

    # Ask Xlib so forwarded displays, abstract sockets and X authority work as usual.
    import ctypes

    try:
        x11 = ctypes.CDLL("libX11.so.6")
    except OSError:
        return "Cannot load libX11.so.6. Install the X11 client libraries and try again."
    x11.XOpenDisplay.argtypes = [ctypes.c_char_p]
    x11.XOpenDisplay.restype = ctypes.c_void_p
    x11.XCloseDisplay.argtypes = [ctypes.c_void_p]
    connection = x11.XOpenDisplay(None)
    if not connection:
        return f"Cannot connect to X display {display!r}. Check DISPLAY and that X11 or XWayland is running."
    x11.XCloseDisplay(connection)
    return None


def xwayland_screen_scales() -> str:
    """On Hyprland with unscaled XWayland, xcb sees physical pixels at 96 dpi.
    Let Qt scale each output by name. Else leave the desktop and Qt in charge.
    """
    if not (sys.platform.startswith("linux") and os.environ.get("WAYLAND_DISPLAY")
            and os.environ.get("HYPRLAND_INSTANCE_SIGNATURE")
            and os.environ.get("QT_QPA_PLATFORM", "").split(":")[0] == "xcb"):
        return ""
    if any(key in os.environ for key in ("QT_SCALE_FACTOR", "QT_SCREEN_SCALE_FACTORS", "QT_AUTO_SCREEN_SCALE_FACTOR",
                                         "QT_ENABLE_HIGHDPI_SCALING", "QT_FONT_DPI")):
        return ""
    from .runtime import external_env

    def query(*args):
        return json.loads(subprocess.check_output(
            ["hyprctl", "-j", *args], env=external_env(), stderr=subprocess.DEVNULL, timeout=0.5))

    try:
        option = query("getoption", "xwayland:force_zero_scaling")
        if not (option.get("bool") or option.get("int")):
            return ""
        return ";".join(f"{m['name']}={float(m['scale'])}" for m in query("monitors") if float(m["scale"]) > 1)
    except (OSError, subprocess.SubprocessError, ValueError, TypeError, KeyError, AttributeError):
        return ""  # older Hyprland, no hyprctl, or the compositor did not answer


def set_app_identity() -> None:
    """Name the desktop app before the QApplication exists.

    On Linux Qt registers the desktop file name with the desktop portal (``org.freedesktop.host.portal.Registry``)
    while the QApplication starts, and the portal takes one app ID per connection. Set after the QApplication, the
    name comes too late: the portal has already tied the connection to an unnamed app, so Qt logs "Failed to register
    with host portal". The same name is the window's app ID (``_GTK_APPLICATION_ID``) that matches ``gusset.desktop``.
    """
    from PySide6.QtGui import QGuiApplication

    QGuiApplication.setApplicationName("Gusset")
    QGuiApplication.setOrganizationName("Gusset")
    QGuiApplication.setDesktopFileName("gusset")

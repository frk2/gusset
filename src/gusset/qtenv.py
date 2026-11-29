"""Qt platform setup shared by the app, offscreen renders and tests."""

from __future__ import annotations

import os
import sys


def prepare_qt_platform() -> None:
    """OCCT draws into a native X11 window on Linux, so use Qt's xcb platform there.

    Under a Wayland session this runs the app through XWayland. Respect an
    explicit ``QT_QPA_PLATFORM`` from the user.
    """
    if sys.platform.startswith("linux") and not os.environ.get("QT_QPA_PLATFORM"):
        os.environ["QT_QPA_PLATFORM"] = "xcb"

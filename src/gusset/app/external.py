"""Open links in the user's own programs (web browser, file viewer).

An installed Linux build runs with the bundle's library path and Qt variables set (PyInstaller).
Qt's default ``QDesktopServices.openUrl`` starts ``xdg-open`` with that environment, so the user's
browser could load Gusset's bundled Qt or ICU instead of its own. Gusset therefore opens http, https,
file and mailto links itself with the user's environment (``runtime.external_env``). From a checkout,
and on Windows (``ShellExecute`` starts the browser registered for the scheme), Qt's default is kept.
"""

from __future__ import annotations

import shutil
import subprocess
import sys

from PySide6.QtCore import QObject, QUrl, Slot
from PySide6.QtGui import QDesktopServices

from .. import runtime

SCHEMES = ("http", "https", "file", "mailto")


class _Opener(QObject):
    def __init__(self) -> None:
        super().__init__()
        self.opened: list[str] = []  # for tests

    @Slot(QUrl)
    def open(self, url: QUrl) -> None:
        text = url.toString()
        self.opened.append(text)
        tool = shutil.which("xdg-open", path=runtime.external_env().get("PATH")) or "xdg-open"
        try:
            subprocess.Popen([tool, text], env=runtime.external_env(), start_new_session=True,
                             stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except OSError as exc:
            print(f"gusset: could not open {text}: {exc}", file=sys.stderr)


_OPENER: _Opener | None = None


def install(force: bool = False) -> _Opener | None:
    """Route link opening through ``xdg-open`` with the user's environment (an installed Linux
    build, or ``force`` for tests). Returns the opener, or None when Qt's default is kept."""
    global _OPENER
    if not force and not (runtime.frozen() and sys.platform.startswith("linux")):
        return None
    if _OPENER is None:
        _OPENER = _Opener()
        for scheme in SCHEMES:
            QDesktopServices.setUrlHandler(scheme, _OPENER, "open")
    return _OPENER

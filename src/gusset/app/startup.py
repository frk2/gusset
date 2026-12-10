"""The startup window: on screen before the main window's imports, so the desktop shows Gusset at once.

A desktop's dock or taskbar shows a running app from its first window. The main window needs OCCT's bindings (OCP,
about 380 MB of native libraries) and the rest of the app imported first, one to two seconds after the launch (more on a
cold start), and until then the launch looked like nothing happened. This window needs only Qt and the theme: it goes
on screen right after the QApplication, says what is starting, and closes once the main window is on screen, so the app
always has a window and its icon stays in the dock.

It is an ordinary top-level window without a frame, not a Qt.SplashScreen: GNOME's dock and most taskbars skip a splash
window's type, which would leave the icon missing again until the main window maps.
"""

from __future__ import annotations

from PySide6.QtCore import QEvent, QEventLoop, QObject, Qt, QTimer
from PySide6.QtGui import QCursor, QGuiApplication
from PySide6.QtWidgets import QApplication, QFrame, QLabel, QVBoxLayout, QWidget

from . import theme
from .icons import brand_icon

MAP_WAIT_MS = 400  # longest wait for the window system to map the window before the imports go on
CLOSE_AFTER_MS = 15000  # close it then even if the main window never comes on screen


class StartupWindow(QWidget):
    def __init__(self, version: str, project: str | None = None):
        super().__init__(None, Qt.WindowType.Window | Qt.WindowType.FramelessWindowHint)
        self.setObjectName("startupWindow")
        self.setWindowTitle("Gusset")
        self.setWindowIcon(brand_icon())
        self.setFixedSize(360, 132)
        card = QFrame(self)
        card.setObjectName("startupCard")
        card.setGeometry(0, 0, self.width(), self.height())
        card.setStyleSheet(theme.qss(
            "#startupCard { background: $surface; border: 1px solid $border; }"
            "#startupCard QLabel { background: transparent; }"
            "#startupName { color: $text; font-size: 20px; font-weight: 600; }"
            "#startupStatus { color: $mute; }"))
        icon = QLabel(card)
        icon.setPixmap(brand_icon().pixmap(56, 56))
        icon.setGeometry(24, (self.height() - 56) // 2, 56, 56)
        text = QWidget(card)
        text.setGeometry(96, 0, self.width() - 96 - 20, self.height())
        lay = QVBoxLayout(text)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(2)
        lay.addStretch(1)
        name = QLabel(f"Gusset <span style='color:{theme.MUTE}; font-size:13px; font-weight:400'>{version}</span>")
        name.setObjectName("startupName")
        status = QLabel(f"Opening {project}…" if project else "Starting…")
        status.setObjectName("startupStatus")
        status.setTextFormat(Qt.TextFormat.PlainText)
        lay.addWidget(name)
        lay.addWidget(status)
        status.ensurePolished()  # its style sheet's font, for a long project name's elision
        status.setText(status.fontMetrics().elidedText(status.text(), Qt.TextElideMode.ElideMiddle, text.width()))
        lay.addStretch(1)
        self.status = status


class _Exposed(QObject):
    """Calls ``fn`` once, at the watched window's first expose."""

    def __init__(self, parent: QObject, fn):
        super().__init__(parent)
        self._fn = fn

    def eventFilter(self, obj, event) -> bool:  # noqa: N802 - Qt API
        if event.type() == QEvent.Type.Expose and obj.isExposed() and self._fn is not None:
            fn, self._fn = self._fn, None
            obj.removeEventFilter(self)
            fn()
        return False


def show(version: str, project: str | None = None) -> StartupWindow:
    """Show the startup window and return once it is on screen and painted (or after MAP_WAIT_MS).

    The caller's imports then block the event loop, so the window is mapped, painted and flushed to the window system
    here first: a request still in Qt's buffer would wait for those imports."""
    window = StartupWindow(version, project)
    screen = QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()
    if screen is not None:
        window.move(screen.availableGeometry().center() - window.rect().center())
    window.show()
    handle = window.windowHandle()
    if handle is not None and not handle.isExposed():
        loop = QEventLoop()
        handle.installEventFilter(_Exposed(window, loop.quit))
        QTimer.singleShot(MAP_WAIT_MS, loop.quit)
        loop.exec()
    window.repaint()
    QGuiApplication.sync()
    return window


def hand_over(startup: StartupWindow, main: QWidget) -> None:
    """Close the startup window once ``main`` is on screen (after ``main.show()``), so the app is never without a
    window in between; or after CLOSE_AFTER_MS at the latest."""
    done = False

    def close() -> None:
        nonlocal done
        if not done:
            done = True
            startup.close()
            startup.deleteLater()

    handle = main.windowHandle()
    if handle is None or handle.isExposed():
        QTimer.singleShot(0, close)
    else:
        handle.installEventFilter(_Exposed(main, close))
    QTimer.singleShot(CLOSE_AFTER_MS, close)
    app = QApplication.instance()
    if app is not None:
        app.aboutToQuit.connect(close)

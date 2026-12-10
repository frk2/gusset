"""Work for a later turn of the event loop, after the window's input, paints and timers.

``QTimer.singleShot(0, fn)`` is a posted event in Qt 6: the event loop runs posted events before its timers and the
window system's events, so a chain of them (one step posting the next) runs as one block and the window does not
answer meanwhile. A 1 ms timer goes through the timers instead, so input and paints run between the steps.
"""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import QEvent, QObject, QTimer
from PySide6.QtWidgets import QWidget


def next_turn(fn: Callable[[], object]) -> None:
    """Run ``fn`` in a later turn of the event loop, once the window had its own events."""
    QTimer.singleShot(1, fn)


SHOWN_LIMIT_MS = 1000  # a window the window system never exposes (minimized at start on some desktops): go on anyway


def after_shown(widget: QWidget, fn: Callable[[], object]) -> None:
    """Run ``fn`` once, as soon as the event loop is free, after ``widget``'s window is first exposed (on screen, so the
    desktop shows the app: its dock icon, its window), or after ``SHOWN_LIMIT_MS`` without that."""
    done = False

    def run() -> None:
        nonlocal done
        if not done:
            done = True
            if watcher is not None:
                watcher.deleteLater()
            # a posted event: before the timers (the 3D view's start, half a second or more), after the first paint
            QTimer.singleShot(0, fn)

    class _Watch(QObject):
        def eventFilter(self, obj, event) -> bool:  # noqa: N802
            if event.type() == QEvent.Type.Expose and obj.isExposed():
                run()
            return False

    handle = widget.windowHandle()
    watcher = None
    if handle is not None and not handle.isExposed():
        watcher = _Watch(handle)
        handle.installEventFilter(watcher)
        QTimer.singleShot(SHOWN_LIMIT_MS, run)
    else:
        run()

"""Work for a later turn of the event loop, after the window's input, paints and timers.

``QTimer.singleShot(0, fn)`` is a posted event in Qt 6: the event loop runs posted events before its timers and the
window system's events, so a chain of them (one step posting the next) runs as one block and the window does not
answer meanwhile. A 1 ms timer goes through the timers instead, so input and paints run between the steps.
"""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import QTimer


def next_turn(fn: Callable[[], object]) -> None:
    """Run ``fn`` in a later turn of the event loop, once the window had its own events."""
    QTimer.singleShot(1, fn)

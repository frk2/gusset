"""Soft transitions: fades for panels that appear and an eased camera glide for view changes.

Set ``GUSSET_REDUCED_MOTION=1`` (or ``GUSSET_ANIMATIONS=0``) to make every transition instant.
A fade lends its widget a ``QGraphicsOpacityEffect`` only while it runs, so nothing stays
composited afterwards; never fade a widget that holds a native window (the OCCT viewport, the
vendor browser).
"""

from __future__ import annotations

import os

from PySide6.QtCore import QAbstractAnimation, QEasingCurve, QEvent, QObject, QPropertyAnimation
from PySide6.QtWidgets import QGraphicsOpacityEffect, QTabWidget, QWidget

FADE_MS = 180
CAMERA_MS = 320


def enabled() -> bool:
    if os.environ.get("GUSSET_REDUCED_MOTION", "").strip() not in ("", "0"):
        return False
    return os.environ.get("GUSSET_ANIMATIONS", "1").strip() != "0"


def fade_in(widget: QWidget, ms: int = FADE_MS) -> QPropertyAnimation | None:
    """Fade ``widget`` from transparent to opaque; returns the running animation (or None)."""
    if not enabled() or ms <= 0:
        return None
    old = getattr(widget, "_gusset_fade", None)
    if old is not None:
        old.stop()
    effect = QGraphicsOpacityEffect(widget)
    effect.setOpacity(0.0)
    widget.setGraphicsEffect(effect)
    anim = QPropertyAnimation(effect, b"opacity", widget)
    anim.setDuration(ms)
    anim.setStartValue(0.0)
    anim.setEndValue(1.0)
    anim.setEasingCurve(QEasingCurve.Type.OutCubic)

    def done() -> None:
        if widget.graphicsEffect() is effect:
            widget.setGraphicsEffect(None)  # deletes the effect
        widget._gusset_fade = None

    anim.finished.connect(done)
    widget._gusset_fade = anim
    anim.start(QAbstractAnimation.DeletionPolicy.DeleteWhenStopped)
    return anim


class _FadeOnShow(QObject):
    def __init__(self, widget: QWidget, ms: int):
        super().__init__(widget)
        self.ms = ms

    def eventFilter(self, obj, event) -> bool:  # noqa: N802 - Qt API
        if event.type() == QEvent.Type.Show and not event.spontaneous():
            fade_in(obj, self.ms)
        return False


def fade_on_show(widget: QWidget, ms: int = FADE_MS) -> None:
    """Fade ``widget`` in each time it is shown (a bar that appears with a selection)."""
    widget.installEventFilter(_FadeOnShow(widget, ms))


def fade_tabs(tabs: QTabWidget, ms: int = FADE_MS) -> None:
    """Fade the page in when the tab changes."""
    tabs.currentChanged.connect(lambda i: (w := tabs.widget(i)) is not None and fade_in(w, ms))

"""Window screenshots that include the OpenGL viewport.

``QWidget.grab()`` cannot read the native OpenGL child window, so the
viewport's pixels are rendered by OCCT (``V3d_View::ToPixMap``) at the
widget's own size and painted into the grabbed window image at its position. An open popup of the window (the Mate
card) is painted over it where it shows.
"""

from __future__ import annotations

import tempfile
from pathlib import Path

from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QImage, QPainter
from PySide6.QtWidgets import QWidget


def capture_window(window: QWidget, viewer, path: str | Path) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    pixmap = window.grab()
    if viewer is not None and viewer.core is not None and viewer.isVisible():
        ratio = pixmap.devicePixelRatio()
        w, h = round(viewer.width() * ratio), round(viewer.height() * ratio)
        with tempfile.TemporaryDirectory() as tmp:
            png = viewer.core.render_png(Path(tmp) / "viewport.png", w, h, hint=True)
            image = QImage(str(png))
        image.setDevicePixelRatio(ratio)
        origin = viewer.mapTo(window, QPoint(0, 0))
        painter = QPainter(pixmap)
        painter.drawImage(origin, image)
        painter.end()
    popups = [p for p in window.findChildren(QWidget) if p.isWindow() and p.isVisible()
              and p.windowType() == Qt.WindowType.Popup]
    if popups:
        painter = QPainter(pixmap)
        for p in popups:
            painter.drawPixmap(window.mapFromGlobal(p.mapToGlobal(QPoint(0, 0))), p.grab())
        painter.end()
    pixmap.save(str(path))
    return path

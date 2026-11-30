"""Mark up a frozen frame of the viewport: circle, arrow, pen and pin marks, each with a note.

The OCCT viewport is a native window that Qt cannot paint over, so markup draws on a picture of
the view as it is. The camera stays put while the dialog is open (it is modal), so each mark's pixels
are picked in the live view afterwards: the faces under a circle, along a pen stroke, at an arrow's
tip or under a pin (``ViewerCore.pick_refs``).
"""

from __future__ import annotations

import math
import string
from typing import Any

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QBrush, QColor, QFont, QImage, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QButtonGroup,
    QDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QSizePolicy,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from .theme import ACCENT, MUTE, ON_ACCENT, SURFACE

TOOLS = (("circle", "◯ Circle", "Drag to circle an area"), ("arrow", "↗ Arrow", "Drag from the note to the spot"),
         ("pen", "✎ Pen", "Draw freehand"), ("pin", "● Pin", "Click to pin a spot"))
KIND_WORDS = {"circle": "circle", "arrow": "arrow", "pen": "stroke", "pin": "pin"}


def sample_points(mark: dict[str, Any], step: float = 10.0) -> list[tuple[int, int]]:
    """Pixels to pick for a mark (image pixels): inside a circle, along a pen stroke, near an arrow's
    tip, at a pin. The first point is the mark's own spot (a circle's centre, an arrow's tip)."""
    pts = mark["points"]
    if mark["kind"] == "circle":
        (x0, y0), (x1, y1) = pts[0], pts[-1]
        cx, cy, rx, ry = (x0 + x1) / 2, (y0 + y1) / 2, abs(x1 - x0) / 2, abs(y1 - y0) / 2
        out = [(cx, cy)]
        n = 7
        for i in range(n):
            for j in range(n):
                u, v = -1 + 2 * (i + 0.5) / n, -1 + 2 * (j + 0.5) / n
                if u * u + v * v <= 0.9:
                    out.append((cx + u * rx, cy + v * ry))
        return [(round(x), round(y)) for x, y in out]
    if mark["kind"] == "arrow":
        (x0, y0), (x1, y1) = pts[0], pts[-1]
        length = math.hypot(x1 - x0, y1 - y0) or 1.0
        ux, uy = (x1 - x0) / length, (y1 - y0) / length
        return [(round(x1 - ux * d), round(y1 - uy * d)) for d in (2, 6, 12)]
    if mark["kind"] == "pen":
        out, last = [], None
        for x, y in pts:
            if last is None or math.hypot(x - last[0], y - last[1]) >= step:
                out.append((round(x), round(y)))
                last = (x, y)
        return out
    return [(round(pts[0][0]), round(pts[0][1]))]


class MarkupCanvas(QWidget):
    """A picture of the view with the user's marks; marks are kept in the picture's pixels."""

    marksChanged = Signal()

    def __init__(self, image: QImage, parent: QWidget | None = None):
        super().__init__(parent)
        self.image = image
        self.marks: list[dict[str, Any]] = []
        self.tool = "circle"
        self._drag: dict[str, Any] | None = None
        self.setMouseTracking(False)
        self.setCursor(Qt.CursorShape.CrossCursor)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setMinimumSize(320, 220)

    def sizeHint(self) -> QSize:  # noqa: N802
        w, h = self.image.width() / max(self.devicePixelRatioF(), 1.0), self.image.height() / max(self.devicePixelRatioF(), 1.0)
        s = min(1.0, 1100 / max(w, 1), 640 / max(h, 1))
        return QSize(int(w * s), int(h * s))

    # ------------------------------------------------------------- geometry
    def _fit(self) -> tuple[float, float, float]:
        iw, ih = self.image.width(), self.image.height()
        s = min(self.width() / max(iw, 1), self.height() / max(ih, 1))
        return s, (self.width() - iw * s) / 2, (self.height() - ih * s) / 2

    def to_image(self, pos: QPointF) -> tuple[float, float]:
        s, ox, oy = self._fit()
        x = min(max((pos.x() - ox) / s, 0), self.image.width() - 1)
        y = min(max((pos.y() - oy) / s, 0), self.image.height() - 1)
        return x, y

    def next_label(self) -> str:
        used = {m["label"] for m in self.marks}
        return next(c for c in string.ascii_uppercase + string.ascii_lowercase if c not in used)

    # ---------------------------------------------------------------- marks
    def add_mark(self, kind: str, points: list[tuple[float, float]], note: str = "") -> dict[str, Any]:
        mark = {"label": self.next_label(), "kind": kind, "points": [[round(x, 1), round(y, 1)] for x, y in points],
                "note": note}
        self.marks.append(mark)
        self.update()
        self.marksChanged.emit()
        return mark

    def undo(self) -> None:
        if self.marks:
            self.marks.pop()
            self.update()
            self.marksChanged.emit()

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() != Qt.MouseButton.LeftButton:
            return
        p = self.to_image(event.position())
        if self.tool == "pin":
            self.add_mark("pin", [p])
            return
        self._drag = {"kind": self.tool, "points": [p, p]}
        self.update()

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if self._drag is None:
            return
        p = self.to_image(event.position())
        if self._drag["kind"] == "pen":
            self._drag["points"].append(p)
        else:
            self._drag["points"][-1] = p
        self.update()

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        drag, self._drag = self._drag, None
        if drag is None:
            return
        (x0, y0), (x1, y1) = drag["points"][0], drag["points"][-1]
        span = max(abs(x1 - x0), abs(y1 - y0), *(abs(x - x0) + abs(y - y0) for x, y in drag["points"]))
        if span < 6:  # a click with a drag tool: a pin
            self.add_mark("pin", [drag["points"][0]])
        else:
            self.add_mark(drag["kind"], drag["points"])

    # -------------------------------------------------------------- drawing
    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.fillRect(self.rect(), QColor(SURFACE))
        s, ox, oy = self._fit()
        painter.drawImage(QRectF(ox, oy, self.image.width() * s, self.image.height() * s), self.image)
        painter.translate(ox, oy)
        painter.scale(s, s)
        for mark in self.marks + ([dict(self._drag, label="")] if self._drag else []):
            draw_mark(painter, mark, 1.0 / s)
        painter.end()

    def composite(self) -> bytes:
        """The picture with the marks drawn on it, as PNG bytes."""
        image = self.image.convertToFormat(QImage.Format.Format_ARGB32)
        painter = QPainter(image)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        scale = max(1.0, image.width() / 900)
        for mark in self.marks:
            draw_mark(painter, mark, scale)
        painter.end()
        data = QByteArray()
        buf = QBuffer(data)
        buf.open(QIODevice.OpenModeFlag.WriteOnly)
        image.save(buf, "PNG")
        return bytes(data)


def draw_mark(painter: QPainter, mark: dict[str, Any], unit: float) -> None:
    """Draw one mark; ``unit`` is one screen pixel in image pixels (so strokes look the same at any zoom)."""
    color = QColor(ACCENT)
    pen = QPen(color, 3 * unit, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
    painter.setPen(pen)
    painter.setBrush(Qt.BrushStyle.NoBrush)
    pts = [QPointF(x, y) for x, y in mark["points"]]
    kind = mark["kind"]
    badge = pts[0]
    if kind == "circle":
        rect = QRectF(pts[0], pts[-1]).normalized()
        painter.drawEllipse(rect)
        badge = QPointF(rect.right(), rect.top())
    elif kind == "arrow":
        a, b = pts[0], pts[-1]
        painter.drawLine(a, b)
        ang = math.atan2(b.y() - a.y(), b.x() - a.x())
        head = 12 * unit
        for d in (2.6, -2.6):
            painter.drawLine(b, QPointF(b.x() + head * math.cos(ang + d), b.y() + head * math.sin(ang + d)))
        badge = a
    elif kind == "pen":
        path = QPainterPath(pts[0])
        for p in pts[1:]:
            path.lineTo(p)
        painter.drawPath(path)
        badge = pts[0]
    else:
        painter.setBrush(QBrush(color))
        painter.drawEllipse(pts[0], 4 * unit, 4 * unit)
        badge = QPointF(pts[0].x() + 10 * unit, pts[0].y() - 10 * unit)
    if mark.get("label"):
        r = 10 * unit
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QBrush(color))
        painter.drawEllipse(badge, r, r)
        font = QFont(painter.font())
        font.setBold(True)
        font.setPixelSize(max(6, int(13 * unit)))
        painter.setFont(font)
        painter.setPen(QColor(ON_ACCENT))
        painter.drawText(QRectF(badge.x() - r, badge.y() - r, 2 * r, 2 * r), Qt.AlignmentFlag.AlignCenter, mark["label"])


class MarkupDialog(QDialog):
    """Draw on a frozen frame of the view and say what should change; ``result_data()`` after accept."""

    def __init__(self, png: bytes, title: str, intro: str, parent: QWidget | None = None, send_text: str = "Send to agent"):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setObjectName("markupDialog")
        image = QImage.fromData(png, "PNG")
        self.canvas = MarkupCanvas(image)
        self.canvas.marksChanged.connect(self._rebuild_notes)

        tools = QHBoxLayout()
        self.tool_buttons = QButtonGroup(self)
        self.tool_buttons.setExclusive(True)
        for key, label, tip in TOOLS:
            b = QToolButton(text=label, objectName=f"markup_{key}", checkable=True)
            b.setToolTip(tip)
            b.clicked.connect(lambda _=False, k=key: setattr(self.canvas, "tool", k))
            self.tool_buttons.addButton(b)
            tools.addWidget(b)
            if key == "circle":
                b.setChecked(True)
        undo = QToolButton(text="Undo mark", objectName="markupUndo")
        undo.clicked.connect(self.canvas.undo)
        tools.addWidget(undo)
        hint = QLabel(intro)
        hint.setWordWrap(True)
        hint.setStyleSheet(f"color:{MUTE}")
        tools.addWidget(hint, 1)

        self.notes_box = QWidget()
        self.notes_form = QFormLayout(self.notes_box)
        self.notes_form.setContentsMargins(0, 0, 0, 0)
        self.note_edits: dict[str, QLineEdit] = {}
        self.note = QPlainTextEdit(objectName="markupNote")
        self.note.setPlaceholderText("What should change? (Each mark can have its own note above.)")
        self.note.setFixedHeight(64)

        self.send = QPushButton(send_text, objectName="markupSend")
        self.send.setDefault(True)
        self.send.clicked.connect(self._on_send)
        cancel = QPushButton("Cancel")
        cancel.clicked.connect(self.reject)
        buttons = QHBoxLayout()
        self.problem = QLabel("")
        self.problem.setStyleSheet(f"color:{MUTE}")
        buttons.addWidget(self.problem, 1)
        buttons.addWidget(cancel)
        buttons.addWidget(self.send)

        layout = QVBoxLayout(self)
        layout.addLayout(tools)
        layout.addWidget(self.canvas, 1)
        layout.addWidget(self.notes_box)
        layout.addWidget(self.note)
        layout.addLayout(buttons)
        self._rebuild_notes()

    def _rebuild_notes(self) -> None:
        for label, edit in self.note_edits.items():
            for m in self.canvas.marks:
                if m["label"] == label:
                    m["note"] = edit.text()
        while self.notes_form.rowCount():
            self.notes_form.removeRow(0)
        self.note_edits = {}
        for m in self.canvas.marks:
            edit = QLineEdit(m.get("note", ""), objectName=f"markupNote_{m['label']}")
            edit.setPlaceholderText(f"What about this {KIND_WORDS[m['kind']]}?")
            edit.textChanged.connect(lambda text, mm=m: mm.__setitem__("note", text))
            self.notes_form.addRow(f"{m['label']}", edit)
            self.note_edits[m["label"]] = edit
        self.notes_box.setVisible(bool(self.canvas.marks))
        if self.canvas.marks:
            self.note_edits[self.canvas.marks[-1]["label"]].setFocus()

    def _on_send(self) -> None:
        if not self.canvas.marks and not self.note.toPlainText().strip():
            self.problem.setText("Mark the view or write what should change.")
            return
        self.accept()

    def result_data(self) -> dict[str, Any]:
        return {"note": self.note.toPlainText().strip(),
                "marks": [dict(m, note=m.get("note", "").strip()) for m in self.canvas.marks],
                "image": self.canvas.composite()}

"""Show me: the one control every "take me there" in Gusset uses.

A blue pill with a crosshair (``ShowMeButton``; ``pill_image`` draws the same pill for rich text: the agent's
conversation, the task card) on a scratchpad's changes and the agent's views, a part's DFM findings, the assembly
checks, joints and the Tasks tab. Each click does the same thing in the viewport (``MainWindow.show_me``): the camera
glides to the place, the other parts turn see-through (a whole part is never tinted), the faces and edges it is about
are drawn over everything, and its text and dimensions sit on the geometry until Esc or the next Show me.
"""

from __future__ import annotations

import base64
import html as html_lib
import re
from functools import lru_cache

from PySide6.QtCore import QPointF, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QIcon, QImage, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QToolButton, QWidget

from .theme import CURRENT, qss

STYLE = """
QToolButton#showMe { background: $show; color: $on_show; border: none; border-radius: 10px; padding: 0 9px 0 6px;
  font-size: 11px; font-weight: 600; }
QToolButton#showMe:hover { background: $show_hover; }
QToolButton#showMe:pressed { background: $show_hover; }
"""
LINK = re.compile(r'<a href="(gusset:view/[^"]+)"[^>]*>(.*?)</a>', re.S)


def style() -> str:
    return qss(STYLE)


def _crosshair(p: QPainter, center: QPointF, r: float, color: QColor) -> None:
    pen = QPen(color, max(1.2, r * 0.28))
    pen.setCapStyle(Qt.PenCapStyle.FlatCap)
    p.setPen(pen)
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawEllipse(center, r * 0.62, r * 0.62)
    for dx, dy in ((0, -1), (0, 1), (-1, 0), (1, 0)):
        p.drawLine(QPointF(center.x() + dx * r * 0.45, center.y() + dy * r * 0.45),
                   QPointF(center.x() + dx * r * 1.05, center.y() + dy * r * 1.05))
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(color)
    p.drawEllipse(center, r * 0.16, r * 0.16)


def crosshair_icon(size: int = 14, ratio: float = 1.0, color: str | None = None) -> QIcon:
    """The crosshair the pill starts with."""
    pix = QPixmap(round(size * ratio), round(size * ratio))
    pix.setDevicePixelRatio(ratio)
    pix.fill(Qt.GlobalColor.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    _crosshair(p, QPointF(size / 2, size / 2), size / 2 - 1, QColor(color or CURRENT.on_show))
    p.end()
    return QIcon(pix)


PILL_HEIGHT = 20


class ShowMeButton(QToolButton):
    """⌖ Show me (or ⌖ <label>): the blue pill. ``clicked`` is the click; the window does the rest."""

    def __init__(self, text: str = "Show me", parent: QWidget | None = None, tooltip: str = ""):
        super().__init__(parent)
        self.setObjectName("showMe")
        self.setText(text)
        self.setIcon(crosshair_icon(12, self.devicePixelRatioF()))
        self.setIconSize(QSize(12, 12))
        self.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setToolTip(tooltip or "Show me: glide there; the other parts turn see-through")
        self.setStyleSheet(style())
        self.setFixedHeight(PILL_HEIGHT)


SHOW_ME_COLUMN = 92  # a findings table's Show me column
PILL_ROW = QSize(SHOW_ME_COLUMN, PILL_HEIGHT + 4)  # a findings table's row, its pill or not


def add_show_me(tree, row, on_click, text: str = "Show me") -> ShowMeButton:
    """A Show me pill in the last column of a QTreeWidget row (a part's DFM findings, the assembly checks)."""
    from PySide6.QtWidgets import QHBoxLayout

    holder = QWidget()
    layout = QHBoxLayout(holder)
    layout.setContentsMargins(2, 0, 4, 0)
    button = ShowMeButton(text)
    button.clicked.connect(on_click)
    layout.addWidget(button)
    layout.addStretch(1)
    column = tree.columnCount() - 1
    row.setSizeHint(column, PILL_ROW)  # the row is tall enough for the whole pill
    tree.setItemWidget(row, column, holder)
    return button


def pill_image(text: str, ratio: float = 2.0, height: int = 18, font: QFont | None = None,
               gone: bool = False) -> QImage:
    """The pill as an image, for rich text (a QTextBrowser cannot round a span's corners). ``gone``: gray, a Show
    me that no longer applies to the model (what it points at is not there now)."""
    f = QFont(font) if font is not None else QFont()
    f.setPixelSize(11)
    f.setBold(True)
    metrics = QFontMetricsF(f)
    icon = height * 0.62
    width = 6 + icon + 4 + metrics.horizontalAdvance(text) + 9
    img = QImage(round(width * ratio), round(height * ratio), QImage.Format.Format_ARGB32_Premultiplied)
    img.setDevicePixelRatio(ratio)
    img.fill(Qt.GlobalColor.transparent)
    p = QPainter(img)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setRenderHint(QPainter.RenderHint.TextAntialiasing)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor(CURRENT.border if gone else CURRENT.show))
    p.drawRoundedRect(QRectF(0, 0, width, height), height / 2, height / 2)
    ink = QColor(CURRENT.mute if gone else CURRENT.on_show)
    _crosshair(p, QPointF(6 + icon / 2, height / 2), icon / 2, ink)
    p.setPen(ink)
    p.setFont(f)
    p.drawText(QRectF(6 + icon + 4, 0, width, height), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, text)
    p.end()
    return img


@lru_cache(maxsize=256)
def _pill_data(text: str, theme: str, ratio: float, gone: bool = False) -> tuple[str, int, int]:
    from PySide6.QtCore import QBuffer, QByteArray

    img = pill_image(text, ratio, gone=gone)
    data = QByteArray()
    buf = QBuffer(data)
    buf.open(QBuffer.OpenModeFlag.WriteOnly)
    img.save(buf, "PNG")
    return (base64.b64encode(bytes(data)).decode("ascii"), round(img.width() / ratio),
            round(img.height() / ratio))


def pill_html(href: str, text: str, ratio: float = 2.0, gone: str | None = None) -> str:
    """``<a href><img></a>``: the pill in rich text (a data URI, so any QTextBrowser or QLabel shows it) linking to
    ``href``. The label stays in the image's alt text, so a copy of the conversation keeps it. ``gone`` (why it no
    longer applies) draws it gray, the reason in its tooltip; a click still says why."""
    text = " ".join(text.split())[:60] or "Show me"
    from PySide6.QtGui import QGuiApplication

    title = f' title="{html_lib.escape("No longer applies: " + gone)}"' if gone else ""
    if QGuiApplication.instance() is None:  # no fonts to draw with (a card rendered outside the app): the words
        return (f'<a href="{html_lib.escape(href)}"{title} style="color:{CURRENT.mute if gone else CURRENT.show}; '
                f'text-decoration:none">⌖ {html_lib.escape(text)}</a>')
    b64, w, h = _pill_data(text, CURRENT.name, ratio, bool(gone))
    return (f'<a href="{html_lib.escape(href)}"{title} style="text-decoration:none">'
            f'<img src="data:image/png;base64,{b64}" width="{w}" height="{h}" alt="⌖ {html_lib.escape(text)}"'
            f'{title} style="vertical-align:middle"></a>')


def pill_links(html: str, ratio: float = 2.0, gone: dict[str, str] | None = None) -> str:
    """Every ``gusset:view/<id>`` link in ``html`` (the agent's words, a card) drawn as a pill; gray for an id in
    ``gone`` (its Show me no longer applies to the model, by id, with the reason)."""
    from ..scratchpad import link_target

    def one(m: re.Match) -> str:
        label = re.sub(r"<[^>]+>", "", m.group(2))
        href = html_lib.unescape(m.group(1))
        target = link_target(href)
        return pill_html(href, html_lib.unescape(label), ratio, (gone or {}).get(target[1]) if target else None)

    return LINK.sub(one, html)

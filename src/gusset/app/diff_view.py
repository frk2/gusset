"""Controls shared by task diffs and part-version comparisons."""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView,
    QButtonGroup,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QSlider,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from .theme import CURRENT, srgb_hex

MODES = (("overlay", "Overlay"), ("side", "Side by side"), ("before", "Before"), ("after", "After"))
STYLE = """
QWidget#diffBar { background: $accent_tint; border-bottom: 1px solid $accent_soft; }
QWidget#diffBar QLabel { background: transparent; font-size: 12px; }
QFrame#diffList { background: $surface_alt; border: none; border-left: 1px solid $border_soft; }
QFrame#diffList QLabel#diffCount { color: $mute; font-size: 11px; background: transparent; }
QFrame#diffList QLabel#diffHint { color: $mute; font-size: 11px; background: transparent; }
QListWidget#diffItems { background: $surface_alt; border: none; color: $text; font-size: 12px; outline: none; }
QListWidget#diffItems::item { padding: 4px 6px; border-bottom: 1px solid $border_soft; }
QListWidget#diffItems::item:hover { background: $surface; }
QListWidget#diffItems::item:selected { background: $accent_soft; color: $text; }
"""
KIND_COLOR = {"added": "added", "removed": "removed", "changed": "changed", "unexplained": "unlisted"}
KIND_WORD = {"added": "added", "removed": "removed", "changed": "changed or moved",
             "unexplained": "no note explains it"}
LIST_WIDTH = 270


class DiffBar(QWidget):
    """The bar above the viewport while a diff is shown."""

    modeChanged = Signal(str)
    contextChanged = Signal(float)  # how see-through the rest of the assembly is (0 solid .. 1 hidden)
    versionsPicked = Signal(int, int)  # from, to
    markupRequested = Signal()
    exitRequested = Signal()

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("diffBar")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(10, 3, 8, 3)
        layout.setSpacing(4)
        self.title = QLabel("")
        self.title.setObjectName("diffTitle")
        layout.addWidget(self.title)
        self.from_box = QComboBox(objectName="diffFrom")
        self.to_box = QComboBox(objectName="diffTo")
        self.arrow = QLabel("→")
        for box, name in ((self.from_box, "Before version"), (self.to_box, "After version")):
            box.setAccessibleName(name)
            box.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToContents)
        self._versions: tuple[int | None, int | None] = (None, None)
        for w in (self.from_box, self.arrow, self.to_box):
            layout.addWidget(w)
        self.from_box.activated.connect(lambda _: self._picked(self.from_box))
        self.to_box.activated.connect(lambda _: self._picked(self.to_box))
        layout.addSpacing(10)
        self.mode_group = QButtonGroup(self)
        self.mode_group.setExclusive(True)
        self.mode_buttons: dict[str, QToolButton] = {}
        for key, text in MODES:
            btn = QToolButton(text=text, checkable=True, objectName=f"diffMode_{key}")
            btn.clicked.connect(lambda _=False, k=key: self.modeChanged.emit(k))
            self.mode_group.addButton(btn)
            self.mode_buttons[key] = btn
            layout.addWidget(btn)
        self.mode_buttons["overlay"].setChecked(True)
        self.mode_buttons["overlay"].setToolTip("Green is added material. Red is removed material.")
        self.mode_buttons["before"].setToolTip("Space flips Before and After")
        layout.addSpacing(10)
        layout.addWidget(QLabel("Assembly"))
        self.context = QSlider(Qt.Orientation.Horizontal, objectName="diffContext")
        self.context.setRange(0, 100)
        self.context.setValue(15)
        self.context.setFixedWidth(90)
        self.context.setToolTip("How much of the rest of the assembly shows around the part")
        self.context.valueChanged.connect(lambda v: self.contextChanged.emit(1.0 - v / 100.0))
        layout.addWidget(self.context)
        self.context_label = QLabel("15 %")
        self.context.valueChanged.connect(lambda v: self.context_label.setText(f"{v} %"))
        layout.addWidget(self.context_label)
        layout.addStretch(1)
        self.markup = QToolButton(text="✎ Mark up", objectName="diffMarkup")
        self.markup.setToolTip("Freeze this view and circle or point at what should change")
        self.markup.clicked.connect(self.markupRequested.emit)
        layout.addWidget(self.markup)
        self.exit = QToolButton(text="Exit diff", objectName="diffExit")
        self.exit.clicked.connect(self.exitRequested.emit)
        layout.addWidget(self.exit)

    def set_mode(self, mode: str) -> None:
        if mode in self.mode_buttons:
            self.mode_buttons[mode].setChecked(True)

    def set_title(self, text: str) -> None:
        self.title.setText(text)

    def set_whole_task(self, on: bool, *, additions_only: bool = False) -> None:
        for key, button in self.mode_buttons.items():
            button.setVisible(not additions_only and (key != "side" or not on))
        self.exit.setText("Exit review" if additions_only else "Exit diff")

    def set_versions(self, versions: list[dict[str, Any]], a: int | None, b: int | None) -> None:
        """Version pickers (hidden for a task's diff, whose two sides are the project and the staged copy)."""
        self._versions = a, b
        shown = a is not None and b is not None and len(versions) > 1
        for box, pick in ((self.from_box, a), (self.to_box, b)):
            box.blockSignals(True)
            box.clear()
            for v in versions:
                label = v.get("label")
                details = [f"v{v['v']}", "opened" if label == "as opened" else label]
                box.addItem(" · ".join(x for x in details if x), v["v"])
                state = v.get("state")
                tooltip = " · ".join(x for x in (
                    state if state in ("current", "undone") else None,
                    v.get("title"), str(v.get("when") or "")[:16].replace("T", " "),
                ) if x)
                box.setItemData(box.count() - 1, tooltip, Qt.ItemDataRole.ToolTipRole)
            if pick is not None:
                box.setCurrentIndex(max(0, box.findData(pick)))
            box.blockSignals(False)
            details = box.currentData(Qt.ItemDataRole.ToolTipRole)
            box.setToolTip(" · ".join(x for x in (box.accessibleName(), box.currentText(), details) if x))
            box.setVisible(shown)
        self.arrow.setVisible(shown)

    def _picked(self, changed: QComboBox) -> None:
        a, b = self.from_box.currentData(), self.to_box.currentData()
        if a == b:  # picking the opposite endpoint reverses the comparison
            old_a, old_b = self._versions
            if changed is self.from_box:
                b = old_a
            else:
                a = old_b
        for box, v in zip((self.from_box, self.to_box), self._versions, strict=True):
            box.setCurrentIndex(box.findData(v))  # keep the bar in sync with the view until the diff is ready
        if a is not None and b is not None and (a, b) != self._versions:
            self.versionsPicked.emit(a, b)


def bubble_icon(label: str, kind: str, size: int = 20, ratio: float = 1.0) -> QIcon:
    """A change's numbered bubble as the viewport draws it: its kind's colour, the number on it."""
    pix = QPixmap(round(size * ratio), round(size * ratio))
    pix.setDevicePixelRatio(ratio)
    pix.fill(Qt.GlobalColor.transparent)
    rgb = CURRENT.diff[KIND_COLOR.get(kind, "changed")]
    fill = QColor(srgb_hex(rgb))
    p = QPainter(pix)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(fill)
    p.drawEllipse(QRectF(0.5, 0.5, size - 1, size - 1))
    light = 0.2126 * rgb[0] + 0.7152 * rgb[1] + 0.0722 * rgb[2] > 0.35
    inks = sorted((QColor(CURRENT.text), QColor(CURRENT.surface)), key=lambda c: c.lightness())
    p.setPen(inks[0] if light else QColor(CURRENT.on_accent))
    font = QFont(p.font())
    font.setBold(True)
    font.setPixelSize(max(8, round(size * (0.52 if len(label) < 2 else 0.44))))
    p.setFont(font)
    p.drawText(QRectF(0, 0, size, size), Qt.AlignmentFlag.AlignCenter, label)
    p.end()
    return QIcon(pix)


class DiffList(QFrame):
    """The diff's changes beside the viewport: one row per note, numbered as the report and the viewport's
    bubbles number them. A click shows that change alone (``picked`` with its key); All changes, or Esc in the
    viewport, goes back to every change (``picked`` with None). The opened row shows its whole note."""

    picked = Signal(object)  # a change's key, or None: every change

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("diffList")
        self.setFixedWidth(LIST_WIDTH)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        head = QHBoxLayout()
        head.setContentsMargins(10, 6, 6, 6)
        self.count = QLabel("", objectName="diffCount")
        head.addWidget(self.count)
        head.addStretch(1)
        self.all = QToolButton(text="All changes", objectName="diffAll")
        self.all.setToolTip("Every change, numbered (Esc)")
        self.all.clicked.connect(lambda: self.picked.emit(None))
        head.addWidget(self.all)
        layout.addLayout(head)
        self.list = QListWidget(objectName="diffItems")
        self.list.setWordWrap(True)
        self.list.setIconSize(QSize(20, 20))
        self.list.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.list.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.list.currentItemChanged.connect(self._current)
        self.list.itemClicked.connect(self._clicked)
        layout.addWidget(self.list, 1)
        self.hint = QLabel("Click a change to zoom to it · ↑ ↓ step", objectName="diffHint")
        self.hint.setContentsMargins(10, 5, 10, 6)
        self.hint.setWordWrap(True)
        layout.addWidget(self.hint)
        self.items: list[dict[str, Any]] = []
        self.focus: str | None = None
        self._quiet = False

    def set_items(self, items: list[dict[str, Any]]) -> None:
        self.items = items
        self.focus = None
        self._quiet = True
        self.list.clear()
        ratio = self.devicePixelRatioF()
        for it in items:
            row = QListWidgetItem(bubble_icon(it["label"], it["kind"], 20, ratio), "")
            row.setData(Qt.ItemDataRole.UserRole, it["key"])
            row.setToolTip(f"{it['label']} · {it['text'] or KIND_WORD.get(it['kind'], '')} ({KIND_WORD[it['kind']]})")
            self.list.addItem(row)
        self.list.setCurrentRow(-1)
        self._quiet = False
        self._texts()

    def set_focus(self, key: str | None) -> None:
        """Mark the change shown alone (None: every change) without emitting ``picked``."""
        self.focus = key
        self._quiet = True
        row = next((i for i, it in enumerate(self.items) if it["key"] == key), -1)
        self.list.setCurrentRow(row)
        if row < 0:
            self.list.clearSelection()
        self._quiet = False
        self._texts()
        if row >= 0:
            self.list.scrollToItem(self.list.item(row))

    def step(self, by: int) -> None:
        """The next or previous change (↑ ↓ from the viewport)."""
        if not self.items:
            return
        row = self.list.currentRow()
        row = (0 if by > 0 else len(self.items) - 1) if row < 0 else max(0, min(len(self.items) - 1, row + by))
        self.list.setCurrentRow(row)

    def _current(self, current: QListWidgetItem | None, _previous=None) -> None:
        if self._quiet or current is None:
            return
        key = current.data(Qt.ItemDataRole.UserRole)
        if key != self.focus:
            self.focus = key
            self._texts()
            self.picked.emit(key)

    def _clicked(self, item: QListWidgetItem) -> None:
        key = item.data(Qt.ItemDataRole.UserRole)
        if key != self.focus:  # a click on the opened row again keeps it
            self._current(item)

    def _texts(self) -> None:
        """One line per change, the opened one in full."""
        n = len(self.items)
        at = next((i for i, it in enumerate(self.items) if it["key"] == self.focus), None)
        self.count.setText(f"{at + 1} of {n}" if at is not None else f"{n} change{'s' if n != 1 else ''}")
        self.all.setVisible(at is not None)
        self.hint.setText("Esc: every change · ↑ ↓ step" if at is not None else "Click a change to zoom to it · ↑ ↓ step")
        width = max(60, self.list.viewport().width() - self.list.iconSize().width() - 24)
        metrics = self.list.fontMetrics()
        for i, it in enumerate(self.items):
            text = it["text"] or KIND_WORD.get(it["kind"], "")
            if i != at:
                text = metrics.elidedText(text, Qt.TextElideMode.ElideRight, width)
            self.list.item(i).setText(text)

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._texts()

"""The bar and the list shared by a task's scratchpad (its staged changes), an applied task's Changes and a part's
⇄ Versions: the list numbers each change and has a Show me pill for each, and a scratchpad's list also has the
agent's own Show me's."""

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

from .showme import ShowMeButton, crosshair_icon
from .theme import CURRENT, srgb_hex

MODES = (("overlay", "Overlay"), ("side", "Side by side"), ("before", "Before"), ("after", "After"))
STYLE = """
QWidget#diffBar { background: $accent_tint; border-bottom: 1px solid $accent_soft; }
QWidget#diffBar QLabel { background: transparent; font-size: 12px; }
QFrame#diffList { background: $surface_alt; border: none; border-left: 1px solid $border_soft; }
QFrame#diffList QLabel#diffCount { color: $mute; font-size: 11px; background: transparent; }
QFrame#diffList QLabel#diffListTitle { color: $text; font-size: 12px; background: transparent; }
QFrame#diffList QLabel#diffHint { color: $mute; font-size: 11px; background: transparent; }
QListWidget#diffItems { background: $surface_alt; border: none; color: $text; font-size: 12px; outline: none; }
QListWidget#diffItems::item { padding: 0; border-bottom: 1px solid $border_soft; }
QListWidget#diffItems::item:hover { background: $surface; }
QListWidget#diffItems::item:selected { background: $accent_soft; color: $text; }
QFrame#diffList QLabel#diffSection { color: $mute; font-size: 10px; font-weight: 600; background: transparent; }
QFrame#diffList QLabel#diffRowText { background: transparent; color: $text; font-size: 12px; }
QWidget#diffBar QLabel#scratchTag { background: $show; color: $on_show; border-radius: ${radius_sm}px; padding: 1px 7px;
                                   font-weight: 600; }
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
        self.tag = QLabel("Diff", objectName="scratchTag")
        self.tag.hide()
        layout.addWidget(self.tag)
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
        self.context_name = QLabel("Assembly")
        layout.addWidget(self.context_name)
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
        self.exit = QToolButton(text="Exit changes", objectName="diffExit")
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
        if self.tag.isHidden():  # not isVisible(): the bar itself may not be shown yet
            self.exit.setText("Exit review" if additions_only else "Exit changes")

    def set_scratchpad(self, on: bool, *, compare: bool = True) -> None:
        """A task agent's scratchpad (``on``): its Diff (the Diff tag and Hide diff); ``compare`` False before it stages
        anything: no Overlay, Before, After or Assembly slider. (The main agent's Show me's have no bar: their list
        beside the viewport has the title and Hide, ``DiffList.set_head``.)"""
        self.tag.setText("Diff")
        self.tag.setVisible(on)
        self.exit.setText("Hide diff ✕" if on else "Exit changes")
        self.exit.setToolTip("Back to the view you had (Esc)" if on else "")
        for w in (*self.mode_buttons.values(), self.context_name, self.context, self.context_label):
            w.setVisible(compare)
        self.markup.setVisible(compare or not on)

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


def show_icon(size: int = 20, ratio: float = 1.0) -> QIcon:
    """An agent's Show me in the list: the crosshair on the Show me blue."""
    pix = QPixmap(round(size * ratio), round(size * ratio))
    pix.setDevicePixelRatio(ratio)
    pix.fill(Qt.GlobalColor.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor(CURRENT.show))
    p.drawEllipse(QRectF(0.5, 0.5, size - 1, size - 1))
    p.drawPixmap(round(size * 0.2), round(size * 0.2), crosshair_icon(round(size * 0.6), ratio).pixmap(
        round(size * 0.6), round(size * 0.6)))
    p.end()
    return QIcon(pix)


ROW_MIN = 32  # a row: its bubble and its pill with their margins


class _Row(QWidget):
    """One row of the list: its bubble, its words and its Show me pill (hidden on the row that is showing)."""

    def __init__(self, icon: QIcon, key: str, on_show, parent: QWidget | None = None):
        super().__init__(parent)
        self.key = key
        layout = QHBoxLayout(self)
        layout.setContentsMargins(8, 5, 8, 5)
        layout.setSpacing(7)
        self.icon = QLabel()
        self.icon.setPixmap(icon.pixmap(20, 20))
        self.icon.setFixedSize(20, 20)
        layout.addWidget(self.icon, 0, Qt.AlignmentFlag.AlignTop)
        self.text = QLabel("", objectName="diffRowText")
        self.text.setTextFormat(Qt.TextFormat.RichText)
        self.text.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        layout.addWidget(self.text, 1)
        self.pill = ShowMeButton("Show me")
        self.pill.clicked.connect(lambda: on_show(self.key))
        layout.addWidget(self.pill, 0, Qt.AlignmentFlag.AlignTop)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)


class DiffList(QFrame):
    """The changes beside the viewport: one row per note, numbered as the report and the viewport's bubbles number
    them, then (in a scratchpad) the agent's Show me's. Each row has a Show me pill; a click on it or on the row shows
    that change or view alone (``picked`` with its key: a change's, or ``view:<id>``); All changes, or Esc in the
    viewport, goes back to every change (``picked`` with None). The opened row shows its whole note."""

    picked = Signal(object)  # a change's key, "view:<id>", or None: every change
    hideRequested = Signal()  # its Hide ✕ (the main agent's Show me's, which have no diff bar above the viewport)

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("diffList")
        self.setFixedWidth(LIST_WIDTH)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self.title = QLabel("", objectName="diffListTitle")
        self.title.setContentsMargins(10, 7, 10, 0)
        self.title.setWordWrap(True)
        self.title.hide()
        layout.addWidget(self.title)
        head = QHBoxLayout()
        head.setContentsMargins(10, 6, 6, 6)
        self.count = QLabel("", objectName="diffCount")
        head.addWidget(self.count)
        head.addStretch(1)
        self.all = QToolButton(text="All changes", objectName="diffAll")
        self.all.setToolTip("Every change, numbered (Esc)")
        self.all.clicked.connect(lambda: self.picked.emit(None))
        head.addWidget(self.all)
        self.hide_button = QToolButton(text="Hide ✕", objectName="diffListHide")
        self.hide_button.setToolTip("Back to the view you had (Esc)")
        self.hide_button.clicked.connect(self.hideRequested.emit)
        self.hide_button.hide()
        head.addWidget(self.hide_button)
        layout.addLayout(head)
        self.list = QListWidget(objectName="diffItems")
        self.list.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.list.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.list.currentItemChanged.connect(self._current)
        self.list.itemClicked.connect(self._clicked)
        layout.addWidget(self.list, 1)
        self.hint = QLabel("", objectName="diffHint")
        self.hint.setContentsMargins(10, 5, 10, 6)
        self.hint.setWordWrap(True)
        layout.addWidget(self.hint)
        self.items: list[dict[str, Any]] = []  # the changes (taskdiff.change_items)
        self.views: list[dict[str, Any]] = []  # the agent's Show me's (a scratchpad's views)
        self.rows: list[tuple[str, QListWidgetItem, _Row]] = []  # every row that can be shown, in order
        self.focus: str | None = None
        self._quiet = False

    def set_head(self, title: str | None = None, hide: bool = False) -> None:
        """The list's own head when no diff bar is above the viewport (the main agent's Show me's): ``title`` (rich
        text) over the rows and its Hide ✕; None and False for a diff, whose bar has both."""
        self.title.setText(title or "")
        self.title.setVisible(bool(title))
        self.hide_button.setVisible(hide)

    def set_items(self, items: list[dict[str, Any]], views: list[dict[str, Any]] | None = None) -> None:
        self.items = items
        self.views = list(views or [])
        self.focus = None
        self._quiet = True
        self.list.clear()
        self.rows = []
        ratio = self.devicePixelRatioF()
        if self.views and items:
            self._section("STAGED CHANGES")
        for it in items:
            tip = f"{it['label']} · {it['text'] or KIND_WORD.get(it['kind'], '')} ({KIND_WORD[it['kind']]})"
            self._row(it["key"], bubble_icon(it["label"], it["kind"], 20, ratio), tip)
        if self.views:
            self._section("FROM THE AGENT")
            for v in self.views:
                self._row(f"view:{v['id']}", show_icon(20, ratio), v.get("text") or v["label"])
        self.list.setCurrentRow(-1)
        self._quiet = False
        self._texts()

    def _section(self, title: str) -> None:
        item = QListWidgetItem("")
        item.setFlags(Qt.ItemFlag.NoItemFlags)
        label = QLabel(title, objectName="diffSection")
        label.setContentsMargins(10, 8, 10, 2)
        item.setSizeHint(label.sizeHint())
        self.list.addItem(item)
        self.list.setItemWidget(item, label)

    def _row(self, key: str, icon: QIcon, tip: str) -> None:
        item = QListWidgetItem("")
        item.setData(Qt.ItemDataRole.UserRole, key)
        item.setToolTip(tip)
        row = _Row(icon, key, self._pill)
        self.list.addItem(item)
        self.list.setItemWidget(item, row)
        self.rows.append((key, item, row))

    def _pill(self, key: str) -> None:
        item = next((i for k, i, _ in self.rows if k == key), None)
        if item is not None:
            self.list.setCurrentItem(item)

    def keys(self) -> list[str]:
        return [k for k, _, _ in self.rows]

    def set_focus(self, key: str | None) -> None:
        """Mark the change or view shown alone (None: every change) without emitting ``picked``."""
        self.focus = key
        self._quiet = True
        item = next((i for k, i, _ in self.rows if k == key), None)
        if item is None:
            self.list.setCurrentRow(-1)
            self.list.clearSelection()
        else:
            self.list.setCurrentItem(item)
        self._quiet = False
        self._texts()
        if item is not None:
            self.list.scrollToItem(item)

    def step(self, by: int) -> None:
        """The next or previous change (↑ ↓ from the viewport)."""
        keys = self.keys()
        if not keys:
            return
        at = keys.index(self.focus) if self.focus in keys else -1
        at = (0 if by > 0 else len(keys) - 1) if at < 0 else max(0, min(len(keys) - 1, at + by))
        self._pill(keys[at])

    def _current(self, current: QListWidgetItem | None, _previous=None) -> None:
        if self._quiet or current is None:
            return
        key = current.data(Qt.ItemDataRole.UserRole)
        if key is not None and key != self.focus:
            self.focus = key
            self._texts()
            self.picked.emit(key)

    def _clicked(self, item: QListWidgetItem) -> None:
        key = item.data(Qt.ItemDataRole.UserRole)
        if key is not None and key != self.focus:  # a click on the opened row again keeps it
            self._current(item)

    def _texts(self) -> None:
        """One line per row, the opened one in full; the opened row's pill makes way."""
        import html

        n = len(self.items)
        keys = self.keys()
        at = keys.index(self.focus) if self.focus in keys else None
        what = "change" if not self.views or self.items else "Show me"
        total = len(keys) if not self.items else n
        if at is not None and self.focus in {i["key"] for i in self.items}:
            self.count.setText(f"{at + 1} of {n}")  # the changes come first
        elif at is not None:
            self.count.setText("Show me")
        else:
            self.count.setText(f"{total} {what}{'s' if total != 1 else ''}" if total else "Nothing staged yet")
        self.all.setText("All changes" if self.items else "Back")
        self.all.setVisible(at is not None)
        self.hint.setText("Esc: back · ↑ ↓ step" if at is not None else "Show me: glide there, the rest see-through"
                          " · ↑ ↓ step")
        width = max(60, self.list.viewport().width() - 20 - 7 - 16 - 8 - 76)
        metrics = self.list.fontMetrics()
        views = {f"view:{v['id']}": v for v in self.views}
        changes = {it["key"]: it for it in self.items}
        for i, (key, item, row) in enumerate(self.rows):
            opened = i == at
            if key in views:
                v = views[key]
                head = html.escape(v["label"])
                body = v.get("text") or ""
                if opened:
                    extra = f'<br><span style="color:{CURRENT.mute}">{html.escape(body)}</span>' if body else ""
                    text = f"<b>{head}</b>{extra}"
                else:
                    text = f"<b>{html.escape(metrics.elidedText(v['label'], Qt.TextElideMode.ElideRight, width))}</b>"
            else:
                it = changes[key]
                words = it["text"] or KIND_WORD.get(it["kind"], "")
                text = html.escape(words if opened else metrics.elidedText(words, Qt.TextElideMode.ElideRight,
                                                                            width))
            row.text.setWordWrap(opened)
            row.text.setText(text)
            row.pill.setVisible(not opened)
            full = max(120, self.list.viewport().width())
            row.setFixedWidth(full)
            row.layout().activate()
            tall = row.layout().heightForWidth(full) if row.layout().hasHeightForWidth() else -1
            item.setSizeHint(QSize(full, max(tall, row.layout().minimumSize().height(), ROW_MIN) + 1))

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._texts()

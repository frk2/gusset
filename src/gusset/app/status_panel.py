"""The Status tab: a running log of what Gusset, the kernel (OCCT, build123d) and the agents are doing, and every
error (``gusset.activity``).

The panel never takes part in the work it shows. Any thread adds entries to the activity log; a 200 ms timer on the
UI thread takes the new ones in one batch into a table model, and the view paints only the rows on screen. The top
line says what runs now and for how long. A row's traceback or printed output shows under the list when the row is
selected. While the tab is not shown, errors that arrive count on the tab (``unseenChanged``) until it is opened.
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

from PySide6.QtCore import (
    QAbstractTableModel,
    QModelIndex,
    QPersistentModelIndex,
    QSortFilterProxyModel,
    Qt,
    QTimer,
    Signal,
)
from PySide6.QtGui import QColor, QFontDatabase, QGuiApplication
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QSplitter,
    QTreeView,
    QVBoxLayout,
    QWidget,
)

from ..activity import LOG, MAX_ENTRIES, RANK, ActivityLog, Entry
from .theme import ACCENT, DISABLED, ERROR, OK, WARN

DRAIN_MS = 200
# the level menu: its label and the lowest level it shows
FILTERS = (("Info", "info"), ("Errors and warnings", "warn"), ("Verbose (OCCT, build123d debug)", "debug"))
LEVEL_COLORS = {"error": ERROR, "warn": WARN, "ok": OK, "debug": DISABLED}
COLUMNS = ("Time", "Level", "Source", "Message")
_Index = QModelIndex | QPersistentModelIndex


def clock(t: float) -> str:
    return time.strftime("%H:%M:%S", time.localtime(t)) + f".{int(t * 1000) % 1000:03d}"


def entry_text(e: Entry) -> str:
    """One entry as plain text (Copy, Save…): its row, then its detail indented."""
    text = f"{clock(e.time)}  {e.level:<5}  {e.source:<9}  {e.message}"
    if e.detail:
        text += "\n" + "\n".join("    " + line for line in e.detail.rstrip().splitlines())
    return text


def elapsed(seconds: float) -> str:
    if seconds < 60:
        return f"{seconds:.1f} s"
    return f"{int(seconds // 60)} min {int(seconds % 60):02d} s"


class StatusModel(QAbstractTableModel):
    def __init__(self, cap: int = MAX_ENTRIES) -> None:
        super().__init__()
        self.cap = cap
        self.rows: list[Entry] = []
        self._colors = {level: QColor(c) for level, c in LEVEL_COLORS.items()}

    def rowCount(self, parent: _Index = QModelIndex()) -> int:  # noqa: B008, N802 - Qt's signature
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent: _Index = QModelIndex()) -> int:  # noqa: B008, N802
        return 0 if parent.isValid() else len(COLUMNS)

    def headerData(self, section: int, orientation: Qt.Orientation, role: int = Qt.ItemDataRole.DisplayRole) -> Any:  # noqa: N802
        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.DisplayRole:
            return COLUMNS[section]
        return None

    def data(self, index: _Index, role: int = Qt.ItemDataRole.DisplayRole) -> Any:
        if not index.isValid():
            return None
        e = self.rows[index.row()]
        col = index.column()
        if role == Qt.ItemDataRole.DisplayRole:
            if col == 0:
                return clock(e.time)
            if col == 1:
                return e.level
            if col == 2:
                return e.source
            first = e.message.split("\n", 1)[0]
            return first + ("  ⋯" if e.detail or "\n" in e.message else "")
        if role == Qt.ItemDataRole.ForegroundRole:
            color = self._colors.get(e.level)
            if color is not None and (col in (1, 3) or e.level == "debug"):
                return color
            return None
        if role == Qt.ItemDataRole.ToolTipRole and col == 3:
            return e.message if len(e.message) > 80 or "\n" in e.message else None
        if role == Qt.ItemDataRole.UserRole:
            return e
        return None

    def append(self, entries: list[Entry]) -> None:
        if not entries:
            return
        if len(entries) > self.cap:
            entries = entries[-self.cap:]
        drop = len(self.rows) + len(entries) - self.cap
        if drop > 0:
            self.beginRemoveRows(QModelIndex(), 0, drop - 1)
            del self.rows[:drop]
            self.endRemoveRows()
        first = len(self.rows)
        self.beginInsertRows(QModelIndex(), first, first + len(entries) - 1)
        self.rows.extend(entries)
        self.endInsertRows()

    def clear(self) -> None:
        self.beginResetModel()
        self.rows.clear()
        self.endResetModel()


class LevelFilter(QSortFilterProxyModel):
    def __init__(self) -> None:
        super().__init__()
        self.min_rank = RANK["info"]

    def set_min_level(self, level: str) -> None:
        self.beginFilterChange()
        self.min_rank = RANK[level]
        self.endFilterChange(QSortFilterProxyModel.Direction.Rows)

    def filterAcceptsRow(self, row: int, parent: _Index) -> bool:  # noqa: N802
        model = self.sourceModel()
        return RANK[model.rows[row].level] >= self.min_rank  # type: ignore[attr-defined]


class StatusPanel(QWidget):
    """The Status tab. ``verboseChanged`` asks the kernel for build123d's debug records (the Verbose filter);
    ``unseenChanged`` counts the errors that arrived while the tab was not shown."""

    verboseChanged = Signal(bool)
    unseenChanged = Signal(int)

    def __init__(self, log: ActivityLog | None = None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("statusPanel")
        self.log = log or LOG
        self._seq = 0
        self.unseen = 0
        outer = QVBoxLayout(self)
        outer.setContentsMargins(10, 6, 10, 4)
        outer.setSpacing(4)

        bar = QHBoxLayout()
        bar.setSpacing(6)
        self.now_dot = QLabel("●")
        self.now_label = QLabel("Idle")
        self.now_label.setObjectName("statusNow")
        self.now_label.setTextFormat(Qt.TextFormat.PlainText)
        self.now_label.setMinimumWidth(40)
        bar.addWidget(self.now_dot)
        bar.addWidget(self.now_label, 1)
        self.level = QComboBox()
        self.level.setObjectName("statusLevel")
        # The longest filter name must not set the whole window's minimum width at large text sizes.
        self.level.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.level.setMinimumContentsLength(10)
        for label, level in FILTERS:
            self.level.addItem(label, level)
        self.level.setToolTip("Which rows show. Verbose also asks the kernel for build123d's debug records.")
        self.level.currentIndexChanged.connect(self._on_level)
        bar.addWidget(self.level)
        self.copy_button = QPushButton("Copy")
        self.copy_button.setToolTip("Copy the rows shown, with their details")
        self.copy_button.clicked.connect(self.copy)
        self.save_button = QPushButton("Save…")
        self.save_button.setToolTip("Save the rows shown, with their details, to a text file")
        self.save_button.clicked.connect(self._save_dialog)
        self.clear_button = QPushButton("Clear")
        self.clear_button.clicked.connect(self.clear)
        for b in (self.copy_button, self.save_button, self.clear_button):
            bar.addWidget(b)
        outer.addLayout(bar)

        self.model = StatusModel()
        self.proxy = LevelFilter()
        self.proxy.setSourceModel(self.model)
        self.view = QTreeView()
        self.view.setObjectName("statusLog")
        self.view.setModel(self.proxy)
        self.view.setRootIsDecorated(False)
        self.view.setUniformRowHeights(True)
        self.view.setItemsExpandable(False)
        self.view.setAllColumnsShowFocus(True)
        self.view.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.view.setTextElideMode(Qt.TextElideMode.ElideRight)
        header = self.view.header()
        header.setStretchLastSection(True)
        header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        fm = self.view.fontMetrics()
        for col, sample in enumerate(("00:00:00.000", "error", "build123d")):
            header.resizeSection(col, fm.horizontalAdvance(sample) + 24)
        self.view.selectionModel().currentRowChanged.connect(self._on_row)

        self.detail = QPlainTextEdit()
        self.detail.setObjectName("statusDetail")
        self.detail.setReadOnly(True)
        self.detail.setFont(QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont))
        self.detail.setLineWrapMode(QPlainTextEdit.LineWrapMode.WidgetWidth)
        self.detail.hide()
        self.split = QSplitter(Qt.Orientation.Vertical)
        self.split.addWidget(self.view)
        self.split.addWidget(self.detail)
        self.split.setStretchFactor(0, 3)
        self.split.setStretchFactor(1, 2)
        outer.addWidget(self.split, 1)

        self.timer = QTimer(self, interval=DRAIN_MS)
        self.timer.timeout.connect(self.drain)
        self.timer.start()
        self._show_now()

    # ------------------------------------------------------------- the log
    def drain(self) -> None:
        """Take the log's new entries (one batch), keep the view at the bottom if it was there, count errors."""
        if self.log.seq != self._seq:
            entries = self.log.since(self._seq)
            self._seq = self.log.seq
            if entries:
                sb = self.view.verticalScrollBar()
                at_end = sb.value() >= sb.maximum() - 2
                self.model.append(entries)
                if at_end:
                    self.view.scrollToBottom()
                errors = sum(1 for e in entries if e.level == "error")
                if errors and not self.isVisible():
                    self.unseen += errors
                    self.unseenChanged.emit(self.unseen)
        self._show_now()

    def _show_now(self) -> None:
        now = self.log.now()
        if now is None:
            text, color = "Idle", OK
        else:
            what, secs = now
            text, color = f"{what[:1].upper()}{what[1:]} · {elapsed(secs)}", ACCENT
        if text != self.now_label.text():
            self.now_label.setText(text)
            self.now_label.setToolTip(text)
            self.now_dot.setStyleSheet(f"color: {color}")

    def showEvent(self, event) -> None:  # noqa: N802 - Qt's name
        super().showEvent(event)
        self.drain()
        if self.unseen:
            self.unseen = 0
            self.unseenChanged.emit(0)

    # ------------------------------------------------------------- actions
    def _on_level(self, _index: int) -> None:
        level = self.level.currentData()
        self.proxy.set_min_level(level)
        self.verboseChanged.emit(level == "debug")
        self.view.scrollToBottom()

    def set_level(self, level: str) -> None:
        self.level.setCurrentIndex(next(i for i, (_, lv) in enumerate(FILTERS) if lv == level))

    def shown_entries(self) -> list[Entry]:
        return [self.proxy.index(r, 0).data(Qt.ItemDataRole.UserRole) for r in range(self.proxy.rowCount())]

    def text(self) -> str:
        return "\n".join(entry_text(e) for e in self.shown_entries()) + "\n"

    def copy(self) -> None:
        QGuiApplication.clipboard().setText(self.text())

    def save(self, path: str | Path) -> Path:
        path = Path(path)
        path.write_text(self.text(), encoding="utf-8")
        return path

    def _save_dialog(self) -> None:
        name, _ = QFileDialog.getSaveFileName(self, "Save the Status log", "gusset-status.log",
                                              "Log files (*.log *.txt);;All files (*)")
        if name:
            self.save(name)

    def clear(self) -> None:
        self.drain()
        self.log.clear()
        self.model.clear()
        self.detail.hide()
        if self.unseen:
            self.unseen = 0
            self.unseenChanged.emit(0)

    def _on_row(self, current: QModelIndex, _previous: QModelIndex) -> None:
        e = current.data(Qt.ItemDataRole.UserRole) if current.isValid() else None
        if e is None or not (e.detail or "\n" in e.message or len(e.message) > 120):
            self.detail.hide()
            return
        self.detail.setPlainText(e.message + ("\n\n" + e.detail.rstrip() if e.detail else ""))
        self.detail.show()
        row = QPersistentModelIndex(current)
        # the row stays in sight above its detail, once the detail has taken its room
        QTimer.singleShot(0, lambda: row.isValid() and self.view.scrollTo(QModelIndex(row)))

"""The Tasks tab beside Agent: every task the agent ran, newest first, and the selected one's record."""

from __future__ import annotations

import html
from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt, QUrl, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from .task_buttons import TaskReviewBrowser
from .task_report import STATUS_COLOR, STATUS_TEXT, task_card_html
from .theme import MUTE


def handle_link(url: QUrl, on_task) -> None:
    """A link in a task card: ``task:<action>:<id>`` goes to ``on_task(action, id)``; others open outside."""
    text = url.toString()
    if text.startswith("task:"):
        _, action, task_id = text.split(":", 2)
        on_task(action, task_id)
        return
    from PySide6.QtGui import QDesktopServices

    QDesktopServices.openUrl(url)


class TasksPanel(QWidget):
    actionRequested = Signal(str, str)  # action (approve, changes, reject, preview, chat), task id
    autoApplyChanged = Signal(bool)

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("tasksPanel")
        self.tasks: list[dict[str, Any]] = []
        self.task_dir: Path | None = None
        self.busy = False
        self.empty = QLabel("No tasks yet. When you ask the agent to change the project, it stages the "
                            "change as a task for you to review here and in the chat.")
        self.empty.setWordWrap(True)
        self.empty.setStyleSheet(f"color:{MUTE}; padding:8px")
        self.list = QListWidget(objectName="taskList")
        self.list.currentRowChanged.connect(self._show_current)
        self.detail = TaskReviewBrowser(objectName="taskDetail")
        self.detail.setOpenLinks(False)
        self.detail.anchorClicked.connect(lambda url: handle_link(url, self.actionRequested.emit))
        self.detail.reviewAction.connect(self.actionRequested)
        split = QSplitter(Qt.Orientation.Vertical)
        split.addWidget(self.list)
        split.addWidget(self.detail)
        split.setStretchFactor(0, 1)
        split.setStretchFactor(1, 3)
        self.auto_apply = QCheckBox("Apply agent tasks without asking", objectName="autoApply")
        self.auto_apply.setToolTip("Off: each task waits for your Approve. On: Gusset applies a task when the agent's "
                                   "turn ends; it is still recorded here and undoable.")
        self.auto_apply.toggled.connect(self.autoApplyChanged.emit)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.addWidget(self.empty)
        layout.addWidget(split, 1)
        layout.addWidget(self.auto_apply)
        self.split = split
        self.set_tasks([], None)

    def set_tasks(self, tasks: list[dict[str, Any]], task_dir: Path | None, select: str | None = None) -> None:
        current = select or self.current_id()
        self.tasks, self.task_dir = list(tasks), task_dir
        self.list.blockSignals(True)
        self.list.clear()
        for t in self.tasks:
            revs = t.get("revisions") or []
            parts = sorted({e["name"] for r in revs[-1:] for e in r.get("parts", [])})
            item = QListWidgetItem(f"{t['id']} · {t['title']}\n{STATUS_TEXT.get(t['status'], t['status'])}"
                                   f"{' · ' + ', '.join(parts[:4]) if parts else ''}")
            item.setData(Qt.ItemDataRole.UserRole, t["id"])
            item.setToolTip(t.get("request") or t["title"])
            item.setForeground(_brush(STATUS_COLOR.get(t["status"], MUTE)) if t["status"] in ("proposed", "changes")
                               else item.foreground())
            self.list.addItem(item)
        self.list.blockSignals(False)
        self.empty.setVisible(not self.tasks)
        self.split.setVisible(bool(self.tasks))
        ids = [t["id"] for t in self.tasks]
        self.list.setCurrentRow(ids.index(current) if current in ids else (0 if ids else -1))
        self._show_current()

    def current_id(self) -> str | None:
        item = self.list.currentItem()
        return item.data(Qt.ItemDataRole.UserRole) if item else None

    def select(self, task_id: str) -> None:
        for i in range(self.list.count()):
            if self.list.item(i).data(Qt.ItemDataRole.UserRole) == task_id:
                self.list.setCurrentRow(i)
                return

    def set_busy(self, busy: bool) -> None:
        self.busy = busy
        self._show_current()

    def _show_current(self, *_: Any) -> None:
        tid = self.current_id()
        task = next((t for t in self.tasks if t["id"] == tid), None)
        if task is None or self.task_dir is None:
            self.detail.set_report_html("")
            return
        width = max(240, self.detail.viewport().width() - 16)
        card = task_card_html(task, self.task_dir / task["id"], width, busy=self.busy, history=True,
                              buttons=self.detail.review_buttons)
        chat = f'<p><a href="task:chat:{html.escape(tid)}">Show in chat</a></p>'
        self.detail.set_report_html(card + chat)

    def detail_text(self) -> str:
        return self.detail.toPlainText()


def _brush(color: str):
    from PySide6.QtGui import QBrush, QColor

    return QBrush(QColor(color))

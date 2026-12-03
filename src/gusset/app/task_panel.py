"""The Tasks tab beside Agent: every task the agent ran, newest first, and the selected one's record.

Each row shows the task's number and title (wrapped to the panel), its status, when it started and the parts it
touched, with Diff and Revert to buttons. A Revert to the user made (a ``revert`` history step) gets a row of its
own. Clicking a row highlights its parts in the viewport (``partsClicked``).
"""

from __future__ import annotations

import datetime as dt
import html
from pathlib import Path
from typing import Any

from PySide6.QtCore import QSize, Qt, QUrl, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from ..history import live_after
from ..taskdiff import additions_only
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


def when_text(iso: str | None, now: dt.datetime | None = None) -> str:
    """A task's time for its row: "Today 1:55 PM", "Yesterday 2:02 PM", "Nov 28, 9:14 AM", or with the year
    when it is not this year ("Nov 28 2025, 9:14 AM"). Shown in the local time zone."""
    if not iso:
        return ""
    try:
        t = dt.datetime.fromisoformat(iso)
    except ValueError:
        return ""
    now = now or dt.datetime.now().astimezone()
    if t.tzinfo is not None and now.tzinfo is not None:
        t = t.astimezone(now.tzinfo)
    clock = f"{t.hour % 12 or 12}:{t.minute:02d} {'AM' if t.hour < 12 else 'PM'}"
    days = (now.date() - t.date()).days
    if days == 0:
        return f"Today {clock}"
    if days == 1:
        return f"Yesterday {clock}"
    day = f"{t:%b} {t.day}"
    return f"{day}, {clock}" if t.year == now.year else f"{day} {t.year}, {clock}"


def task_parts(task: dict[str, Any]) -> list[str]:
    """The parts and components a task's latest revision touched (not the deleted ones), and the assembly
    instances its assembly changes name: what clicking the task highlights."""
    revs = task.get("revisions") or []
    if not revs:
        return []
    rev = revs[-1]
    names = sorted({e["name"] for e in rev.get("parts") or [] if e.get("status") != "deleted"})
    for c in (rev.get("assembly") or {}).get("changes") or []:
        for inst in c.get("instances") or []:
            if inst not in names:
                names.append(inst)
    return names


def _has_diff(task: dict[str, Any]) -> bool:
    rev = (task.get("revisions") or [None])[-1]
    return bool(rev and (rev.get("parts") or (rev.get("assembly") or {}).get("changes")))


def revert_entries(steps: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The applied Revert to steps of the project's history (``History.steps``), as list entries."""
    out = []
    for st in steps:
        if st.get("kind") != "revert" or not st.get("applied"):
            continue
        target = (st.get("info") or {}).get("revert_to") or f"step {(st.get('info') or {}).get('step', '?')}"
        files = [f["path"] for f in st.get("files", [])]
        parts = sorted({Path(f).stem for f in files if f.startswith("parts/") and f.endswith(".py")})
        out.append({"kind": "revert", "id": f"step-{st['id']}", "step": st["id"], "title": f"Reverted to {target}",
                    "status": "revert", "created": st.get("when"), "files": files, "parts": parts, "target": target})
    return out


def _sort_key(entry: dict[str, Any]) -> tuple[float, int]:
    try:
        t = dt.datetime.fromisoformat(entry.get("created") or "").timestamp()
    except ValueError:
        t = 0.0
    return (t, int(entry.get("n") or entry.get("step") or 0))


def entry_parts(entry: dict[str, Any]) -> list[str]:
    return list(entry.get("parts") or []) if entry.get("kind") == "revert" else task_parts(entry)


class TaskRow(QWidget):
    """One task in the list: its number and title wrapped to the panel, then its status, time and parts,
    then its buttons."""

    actionRequested = Signal(str, str)

    def __init__(self, task: dict[str, Any], now: dt.datetime | None = None, revert: str | None = None,
                 parent: QWidget | None = None):
        """``revert``: None for no Revert to button, else "" (enabled) or why it is disabled."""
        super().__init__(parent)
        self.setObjectName("taskRow")
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        status = task["status"]
        dim = status in ("rejected", "undone", "failed")
        self.setProperty("dim", dim)
        tid = task["id"]
        is_revert = task.get("kind") == "revert"
        lead = "↺" if is_revert else html.escape(tid)
        title = QLabel(f'<span style="color:{MUTE}; font-weight:400">{lead}</span>&nbsp; '
                       f"<b>{html.escape(task['title'])}</b>", objectName="taskRowTitle")
        title.setTextFormat(Qt.TextFormat.RichText)
        title.setWordWrap(True)
        color = STATUS_COLOR.get(status, MUTE)
        bits = [when_text(task.get("created"), now)]
        parts = entry_parts(task)
        if is_revert and not parts:
            bits.append(f"{len(task['files'])} file(s)")
        if parts:
            bits.append(", ".join(parts[:4]) + (f" +{len(parts) - 4}" if len(parts) > 4 else ""))
        badge = "REVERT" if is_revert else STATUS_TEXT.get(status, status).upper()
        meta = QLabel(f'<span style="color:{color}; font-size:10px; font-weight:700; letter-spacing:0.7px">'
                      f"{html.escape(badge)}</span>&nbsp; "
                      f'<span style="color:{MUTE}">{html.escape(" · ".join(b for b in bits if b))}</span>',
                      objectName="taskRowMeta")
        meta.setTextFormat(Qt.TextFormat.RichText)
        meta.setWordWrap(True)
        for label in (title, meta):
            label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        outer = QHBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        self.bar = QWidget(objectName="taskRowBar")  # the accent stripe of the selected row
        self.bar.setFixedWidth(3)
        self.bar.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        outer.addWidget(self.bar)
        layout = QVBoxLayout()
        layout.setContentsMargins(9, 8, 8, 8)
        layout.setSpacing(2)
        outer.addLayout(layout, 1)
        layout.addWidget(title)
        layout.addWidget(meta)
        self.buttons: dict[str, QPushButton] = {}
        actions = []
        if not is_revert and _has_diff(task):
            actions.append(("taskdiff", "View additions" if additions_only(task["revisions"][-1]) else "Diff"))
        if revert is not None:
            actions.append(("revert", "Revert to…"))
        if actions:
            bar = QHBoxLayout()
            bar.setContentsMargins(0, 4, 0, 0)
            bar.setSpacing(6)
            for action, text in actions:
                b = QPushButton(text, objectName="taskReviewButton")
                b.setProperty("action", action)
                b.setCursor(Qt.CursorShape.PointingHandCursor)
                b.clicked.connect(lambda _=False, a=action: self.actionRequested.emit(a, tid))
                if action == "revert":
                    b.setEnabled(not revert)
                    b.setToolTip(revert or f"Put the project back as it was right after {tid}, as one undoable step")
                bar.addWidget(b)
                self.buttons[action] = b
            bar.addStretch(1)
            layout.addLayout(bar)
        self.title, self.meta = title, meta
        state = "Revert" if is_revert else STATUS_TEXT.get(status, status)
        self.text = f"{lead if is_revert else tid} · {task['title']}\n{state} · " + " · ".join(b for b in bits if b)
        if dim:
            from PySide6.QtWidgets import QGraphicsOpacityEffect

            fade = QGraphicsOpacityEffect(title)
            fade.setOpacity(0.6)
            title.setGraphicsEffect(fade)

    def set_selected(self, selected: bool) -> None:
        self.bar.setProperty("selected", selected)
        self.bar.style().unpolish(self.bar)
        self.bar.style().polish(self.bar)


class TaskList(QListWidget):
    """The task rows; each row's height follows the panel's width, so titles wrap instead of running off."""

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("taskList")
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollMode(QListWidget.ScrollMode.ScrollPerPixel)
        self.setUniformItemSizes(False)

    def selectionChanged(self, selected, deselected) -> None:  # noqa: N802
        super().selectionChanged(selected, deselected)
        for i in range(self.count()):
            row = self.itemWidget(self.item(i))
            if row is not None:
                row.set_selected(self.item(i).isSelected())

    def fit_rows(self) -> None:
        width = self.viewport().width()
        for i in range(self.count()):
            item = self.item(i)
            row = self.itemWidget(item)
            if row is not None:
                item.setSizeHint(QSize(width, row.heightForWidth(width) if row.hasHeightForWidth()
                                       else row.sizeHint().height()))

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self.fit_rows()


class TasksPanel(QWidget):
    actionRequested = Signal(str, str)  # action (approve, changes, reject, preview, chat, taskdiff), task id
    partsClicked = Signal(str, list)  # the user picked a row: its id and the parts to highlight
    autoApplyChanged = Signal(bool)

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("tasksPanel")
        self.tasks: list[dict[str, Any]] = []
        self.entries: list[dict[str, Any]] = []  # the rows: tasks and reverts, newest first
        self.history: list[dict[str, Any]] = []
        self.task_dir: Path | None = None
        self.busy = False
        self.empty = QLabel("No tasks yet. When you ask the agent to change the project, it stages the "
                            "change as a task for you to review here and in the chat.")
        self.empty.setWordWrap(True)
        self.empty.setStyleSheet(f"color:{MUTE}; padding:8px")
        self.list = TaskList()
        self.list.currentRowChanged.connect(self._show_current)
        self.list.itemClicked.connect(self._picked)
        self.list.currentItemChanged.connect(self._keyboard_pick)
        self.detail = TaskReviewBrowser(objectName="taskDetail")
        self.detail.setOpenLinks(False)
        self.detail.anchorClicked.connect(lambda url: handle_link(url, self.actionRequested.emit))
        self.detail.reviewAction.connect(self.actionRequested)
        split = QSplitter(Qt.Orientation.Vertical)
        split.addWidget(self.list)
        split.addWidget(self.detail)
        split.setStretchFactor(0, 1)
        split.setStretchFactor(1, 1)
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

    def set_tasks(self, tasks: list[dict[str, Any]], task_dir: Path | None, select: str | None = None,
                  history: list[dict[str, Any]] | None = None) -> None:
        """``history``: the project's history steps (``History.steps``), for the reverts' rows and which tasks can
        be reverted to."""
        current = select or self.current_id()
        self.tasks, self.task_dir = list(tasks), task_dir
        if history is not None:
            self.history = list(history)
        self.entries = sorted(self.tasks + revert_entries(self.history), key=_sort_key, reverse=True)
        self._fill()
        ids = [e["id"] for e in self.entries]
        self.list.blockSignals(True)
        self.list.setCurrentRow(ids.index(current) if current in ids else (0 if ids else -1))
        self.list.blockSignals(False)
        self._show_current()

    def _revert_state(self, task: dict[str, Any]) -> str | None:
        """None: no Revert to on this task; "": enabled; else why it is disabled."""
        if task.get("kind") == "revert" or task["status"] not in ("applied", "reverted") or task.get("step") is None:
            return None
        live, after = live_after(self.history)
        kinds = {s["id"]: s.get("kind") for s in self.history}
        changes = lambda ids: {i for i in ids if kinds.get(i) != "revert"}  # noqa: E731
        if task["step"] not in after or changes(after[task["step"]]) == changes(live):
            return None  # undone in the history, or the project is as it was right after it
        if self.busy:
            return "The agent is working; revert when it is done"
        if any(t["status"] in ("open", "proposed", "changes") for t in self.tasks):
            return "A task waits for review; approve or reject it first"
        return ""

    def _fill(self) -> None:
        bar = self.list.verticalScrollBar().value()
        self.list.blockSignals(True)
        self.list.clear()
        now = dt.datetime.now().astimezone()
        for e in self.entries:
            item = QListWidgetItem()
            item.setData(Qt.ItemDataRole.UserRole, e["id"])
            item.setToolTip(e.get("request") or e["title"])
            row = TaskRow(e, now, revert=self._revert_state(e))
            row.actionRequested.connect(self.actionRequested)
            item.setData(Qt.ItemDataRole.AccessibleTextRole, row.text)
            self.list.addItem(item)
            self.list.setItemWidget(item, row)
        self.list.fit_rows()
        self.list.blockSignals(False)
        self.list.verticalScrollBar().setValue(bar)
        self.empty.setVisible(not self.entries)
        self.split.setVisible(bool(self.entries))

    def row(self, index: int) -> TaskRow | None:
        item = self.list.item(index)
        return self.list.itemWidget(item) if item else None

    def row_text(self, index: int) -> str:
        """Row ``index`` as plain text (its title, status, time and parts)."""
        row = self.row(index)
        return row.text if row else ""

    def current_id(self) -> str | None:
        item = self.list.currentItem()
        return item.data(Qt.ItemDataRole.UserRole) if item else None

    def select(self, task_id: str) -> None:
        for i in range(self.list.count()):
            if self.list.item(i).data(Qt.ItemDataRole.UserRole) == task_id:
                self.list.setCurrentRow(i)
                self.list.scrollToItem(self.list.item(i))
                return

    def set_busy(self, busy: bool) -> None:
        self.busy = busy
        for i in range(self.list.count()):
            row = self.row(i)
            button = row.buttons.get("revert") if row else None
            if button is not None:
                why = self._revert_state(self.entries[i])
                button.setEnabled(not why)
                button.setToolTip(why or button.toolTip())
        self._show_current()

    def entry(self, entry_id: str | None) -> dict[str, Any] | None:
        return next((e for e in self.entries if e["id"] == entry_id), None)

    def _picked(self, item: QListWidgetItem | None) -> None:
        e = self.entry(item.data(Qt.ItemDataRole.UserRole)) if item is not None else None
        if e is not None:
            self.partsClicked.emit(e["id"], entry_parts(e))

    def _keyboard_pick(self, item: QListWidgetItem | None, _previous: Any = None) -> None:
        # arrow keys move the selection: highlight like a click (a click already emits through itemClicked)
        from PySide6.QtWidgets import QApplication

        if item is not None and self.list.hasFocus() and not QApplication.mouseButtons():
            self._picked(item)

    def _show_current(self, *_: Any) -> None:
        tid = self.current_id()
        task = self.entry(tid)
        if task is not None and task.get("kind") == "revert":
            self.detail.set_report_html(revert_html(task))
            return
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


def revert_html(entry: dict[str, Any]) -> str:
    """The record of a Revert to: when, what it went back to and the files it wrote."""
    files = "".join(f"<li>{html.escape(f)}</li>" for f in entry["files"])
    return (f'<p><b>{html.escape(entry["title"])}</b> <span style="color:{MUTE}">· '
            f'{html.escape(when_text(entry.get("created")))}</span></p>'
            f'<p style="color:{MUTE}">The project went back to how it was right after {html.escape(entry["target"])}. '
            "Edit ▸ Undo (Ctrl+Z) takes the revert back while it is the newest step.</p>"
            f"<p>Files written back:</p><ul>{files}</ul>")

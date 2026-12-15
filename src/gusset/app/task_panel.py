"""The Tasks tab beside Agent: every task the agent ran, newest first, with expandable records.

Each row shows the task's number and title (wrapped to the panel), its status, when it started and the parts it
touched. Actions live inside the expanded record. A Revert to the user made (a ``revert`` history step) gets a
row of its own. Clicking a row toggles its record and highlights its parts in the viewport (``partsClicked``).
"""

from __future__ import annotations

import datetime as dt
import html
import math
from collections.abc import Callable
from pathlib import Path
from typing import Any

from PySide6.QtCore import QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QStyledItemDelegate,
    QVBoxLayout,
    QWidget,
)

from ..history import live_after
from ..tasks import OPEN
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


class InlineTaskDetail(TaskReviewBrowser):
    """Fit the rich report to its row so the task list is the only scroll area."""

    heightChanged = Signal()

    def __init__(self, report: Callable[[TaskReviewBrowser, int], str]):
        super().__init__(objectName="taskDetail")
        self.report = report
        self._report_width = 0
        self.setOpenLinks(False)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.document().documentLayout().documentSizeChanged.connect(self._fit_document)

    def refresh(self) -> None:
        self._report_width = max(240, self.viewport().width() - 16)
        self.set_report_html(self.report(self, self._report_width))
        self._fit_document()

    def _fit_document(self, *_: Any) -> None:
        height = math.ceil(self.document().size().height()) + 2 * self.frameWidth()
        if self.minimumHeight() != height:
            self.setFixedHeight(height)
            self.heightChanged.emit()

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        if self._report_width != max(240, self.viewport().width() - 16):
            self.refresh()


class TaskRow(QWidget):
    """A task summary and, when expanded, its record and actions."""

    def __init__(self, task: dict[str, Any], now: dt.datetime | None = None, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("taskRow")
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        status = task["status"]
        dim = status in ("rejected", "undone", "failed")
        self.setProperty("dim", dim)
        tid = task["id"]
        self.entry_id = tid
        self.detail: InlineTaskDetail | None = None
        is_revert = task.get("kind") == "revert"
        lead = "↺" if is_revert else html.escape(tid)
        self._title_html = (f'<span style="color:{MUTE}; font-weight:400">{lead}</span>&nbsp; '
                            f"<b>{html.escape(task['title'])}</b>")
        title = QLabel(self._disclosure_title(False), objectName="taskRowTitle")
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
        meta = QLabel(f'<span style="color:{color}; font-size:small; font-weight:700; letter-spacing:0.7px">'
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
        self.title, self.meta = title, meta
        self.content = layout
        state = "Revert" if is_revert else STATUS_TEXT.get(status, status)
        self.text = f"{lead if is_revert else tid} · {task['title']}\n{state} · " + " · ".join(b for b in bits if b)
        if dim:
            from PySide6.QtWidgets import QGraphicsOpacityEffect

            fade = QGraphicsOpacityEffect(title)
            fade.setOpacity(0.6)
            title.setGraphicsEffect(fade)

    def _disclosure_title(self, expanded: bool) -> str:
        arrow = "▾" if expanded else "▸"
        return f'<span style="color:{MUTE}">{arrow}</span>&nbsp; {self._title_html}'

    def set_detail(self, detail: InlineTaskDetail | None) -> None:
        if self.detail is not None:
            self.content.removeWidget(self.detail)
            self.detail.hide()
            self.detail.deleteLater()
        self.detail = detail
        self.title.setText(self._disclosure_title(detail is not None))
        if detail is not None:
            self.content.addWidget(detail)
            detail.show()

    def set_selected(self, selected: bool) -> None:
        self.bar.setProperty("selected", selected)
        self.bar.style().unpolish(self.bar)
        self.bar.style().polish(self.bar)


class TaskRowDelegate(QStyledItemDelegate):
    def updateEditorGeometry(self, editor, option, index) -> None:  # noqa: N802
        # Index widgets are complete rows, not in-place text editors. The Windows
        # style insets editors, making the title narrower than the row's height was measured for.
        editor.setGeometry(option.rect)


class TaskList(QListWidget):
    """The task rows; each row's height follows the panel's width, so titles wrap instead of running off."""

    toggleRequested = Signal(QListWidgetItem)

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("taskList")
        self.setItemDelegate(TaskRowDelegate(self))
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
                size = QSize(width, row.heightForWidth(width) if row.hasHeightForWidth()
                             else row.sizeHint().height())
                if item.sizeHint() != size:
                    item.setSizeHint(size)

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self.fit_rows()

    def keyPressEvent(self, event) -> None:  # noqa: N802
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space) and self.currentItem():
            self.toggleRequested.emit(self.currentItem())
            event.accept()
        else:
            super().keyPressEvent(event)


class TasksPanel(QWidget):
    actionRequested = Signal(str, str)  # action (approve, changes, reject, preview, chat, taskdiff), task id
    partsClicked = Signal(str, list)  # the user picked a row: its id and the parts to highlight
    autoApplyChanged = Signal(bool)

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("tasksPanel")
        self.tasks: list[dict[str, Any]] = []
        self.entries: list[dict[str, Any]] = []  # the rows: tasks and reverts, newest first
        self._shown: tuple | None = None  # what the rows were last drawn from
        self.history: list[dict[str, Any]] = []
        self.task_dir: Path | None = None
        self.busy = False
        self.empty = QLabel("No tasks yet. When you ask the agent to change the project, it stages the "
                            "change as a task for you to review here and in the chat.")
        self.empty.setWordWrap(True)
        self.empty.setStyleSheet(f"color:{MUTE}; padding:8px")
        # the rows are built when they are first shown or read (``list``): the panel is often hidden behind the
        # Agent tab, and building a project's rows took a twentieth of a second as it opened
        self._pending_keep: bool | None = None  # a fill is due: whether it keeps the expanded row
        self._pending_current: str | None = None  # the row it selects
        # whether the panel's dock tab is the one showing (``set_on_screen``); None: follow ``isVisible`` (Qt keeps a
        # dock behind another tab "visible", only moved off screen, so the window says)
        self.on_screen: bool | None = None
        self._list = TaskList()
        self._list.itemClicked.connect(self._schedule_toggle)
        self._list.itemDoubleClicked.connect(self._open_conversation)
        self._list.toggleRequested.connect(self._toggle)
        self._list.currentItemChanged.connect(self._keyboard_pick)
        self._click_timer = QTimer(self, singleShot=True, timerType=Qt.TimerType.PreciseTimer)
        self._click_timer.timeout.connect(self._toggle_clicked)
        self._clicked_id: str | None = None
        self.expanded: TaskRow | None = None
        self.auto_apply = QCheckBox("Apply agent tasks without asking", objectName="autoApply")
        self.auto_apply.setToolTip("Off: each task waits for your Approve. On: Gusset applies a task when the agent's "
                                   "turn ends; it is still recorded here and undoable.")
        self.auto_apply.toggled.connect(self.autoApplyChanged.emit)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.addWidget(self.empty)
        layout.addWidget(self._list, 1)
        layout.addWidget(self.auto_apply)
        self.set_tasks([], None)

    def set_tasks(self, tasks: list[dict[str, Any]], task_dir: Path | None, select: str | None = None,
                  history: list[dict[str, Any]] | None = None) -> None:
        """``history``: the project's history steps (``History.steps``), for the reverts' rows and which tasks can
        be reverted to."""
        same_project = task_dir == self.task_dir
        if not same_project:
            self._click_timer.stop()
        current = select or (self.current_id() if same_project else None)
        self.tasks, self.task_dir = list(tasks), task_dir
        if history is not None:
            self.history = list(history)
        entries = sorted(self.tasks + revert_entries(self.history), key=_sort_key, reverse=True)
        # the window refreshes this list after every build and preview switch: rebuilding its rows when nothing
        # changed costs the UI thread a tenth of a second or more on a project with many tasks
        shown = (task_dir, entries, self.history, self.busy)
        self.entries = entries
        if shown != self._shown:
            self._shown = shown
            pending = self._pending_keep
            self._pending_keep = same_project if pending is None else pending and same_project
        if self._pending_keep is not None:
            self._pending_current = current
            if self.isVisible() and self.on_screen is not False:
                self._sync()
            return
        self._select_row(current)

    def set_on_screen(self, on: bool) -> None:
        """The window's word whether the panel's dock tab shows (``QDockWidget.visibilityChanged``)."""
        self.on_screen = on
        if on:
            self._sync()

    @property
    def list(self) -> TaskList:
        """The rows, built now if they are due."""
        self._sync()
        return self._list

    def _sync(self) -> None:
        if self._pending_keep is None:
            return
        keep, self._pending_keep = self._pending_keep, None
        self._fill(keep_expanded=keep)
        self._select_row(self._pending_current)

    def _select_row(self, current: str | None) -> None:
        ids = [e["id"] for e in self.entries]
        self._list.blockSignals(True)
        self._list.setCurrentRow(ids.index(current) if current in ids else (0 if ids else -1))
        self._list.blockSignals(False)

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        if self.on_screen is not False:
            self._sync()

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
        if any(t["status"] in OPEN for t in self.tasks):
            return "A task waits for review; approve or reject it first"
        return ""

    def _fill(self, *, keep_expanded: bool) -> None:
        bar = self.list.verticalScrollBar().value()
        expanded_id = self.expanded.entry_id if keep_expanded and self.expanded is not None else None
        self.expanded = None
        self.list.blockSignals(True)
        self.list.clear()
        now = dt.datetime.now().astimezone()
        for e in self.entries:
            item = QListWidgetItem()
            item.setData(Qt.ItemDataRole.UserRole, e["id"])
            hint = "Click to expand or collapse"
            if e.get("kind") != "revert":
                hint += " · Double-click to open conversation"
            item.setToolTip(f'{hint}\n{e.get("request") or e["title"]}')
            item.setData(Qt.ItemDataRole.AccessibleDescriptionRole, hint)
            row = TaskRow(e, now)
            item.setData(Qt.ItemDataRole.AccessibleTextRole, row.text)
            self.list.addItem(item)
            self.list.setItemWidget(item, row)
            if e["id"] == expanded_id:
                self._expand(row)
        self.list.fit_rows()
        self.list.blockSignals(False)
        self.list.verticalScrollBar().setValue(bar)
        self.empty.setVisible(not self.entries)
        self.list.setVisible(bool(self.entries))

    def row(self, index: int) -> TaskRow | None:
        item = self.list.item(index)
        return self.list.itemWidget(item) if item else None

    def row_text(self, index: int) -> str:
        """Row ``index`` as plain text (its title, status, time and parts)."""
        row = self.row(index)
        return row.text if row else ""

    def current_id(self) -> str | None:
        if self._pending_keep is not None:
            return self._pending_current
        item = self._list.currentItem()
        return item.data(Qt.ItemDataRole.UserRole) if item else None

    def select(self, task_id: str) -> None:
        self._click_timer.stop()
        for i in range(self.list.count()):
            if self.list.item(i).data(Qt.ItemDataRole.UserRole) == task_id:
                self.list.setCurrentRow(i)
                self._expand(self.row(i))
                self.list.scrollToItem(self.list.item(i))
                return

    def set_busy(self, busy: bool) -> None:
        self.busy = busy
        if self.expanded is not None and self.expanded.detail is not None:  # rows not built yet: nothing to refresh
            self.expanded.detail.refresh()

    def entry(self, entry_id: str | None) -> dict[str, Any] | None:
        return next((e for e in self.entries if e["id"] == entry_id), None)

    def _picked(self, item: QListWidgetItem | None) -> None:
        e = self.entry(item.data(Qt.ItemDataRole.UserRole)) if item is not None else None
        if e is not None:
            self.partsClicked.emit(e["id"], entry_parts(e))

    def _toggle(self, item: QListWidgetItem) -> None:
        self._click_timer.stop()
        row = self.list.itemWidget(item)
        self._expand(None if row is self.expanded else row)
        self._picked(item)

    def _schedule_toggle(self, item: QListWidgetItem) -> None:
        # A single click can move the clicked row. Wait until it can't be the first
        # half of a double-click before reflowing the list underneath the pointer.
        self._clicked_id = item.data(Qt.ItemDataRole.UserRole)
        self._click_timer.start(QApplication.doubleClickInterval())
        self._picked(item)

    def _toggle_clicked(self) -> None:
        for i, entry in enumerate(self.entries):
            if entry["id"] == self._clicked_id:
                row = self.row(i)
                self._expand(None if row is self.expanded else row)
                return

    def _open_conversation(self, item: QListWidgetItem) -> None:
        entry = self.entry(item.data(Qt.ItemDataRole.UserRole))
        if entry is not None and entry.get("kind") != "revert":
            self._click_timer.stop()
            self.actionRequested.emit("chat", entry["id"])

    def _keyboard_pick(self, item: QListWidgetItem | None, _previous: Any = None) -> None:
        # arrow keys move the selection: highlight like a click (a click already emits through itemClicked)
        if item is not None and self.list.hasFocus() and not QApplication.mouseButtons():
            self._picked(item)

    def _expand(self, row: TaskRow | None) -> None:
        if row is self.expanded:
            return
        if self.expanded is not None:
            self.expanded.set_detail(None)
        self.expanded = row
        if row is not None:
            entry = self.entry(row.entry_id)
            if entry is not None:
                detail = InlineTaskDetail(lambda browser, width: self._report(entry, browser, width))
                detail.anchorClicked.connect(lambda url: handle_link(url, self.actionRequested.emit))
                detail.reviewAction.connect(self.actionRequested)
                detail.heightChanged.connect(self.list.fit_rows, Qt.ConnectionType.QueuedConnection)
                row.set_detail(detail)
                detail.refresh()
        self.list.fit_rows()

    def _report(self, entry: dict[str, Any], browser: TaskReviewBrowser, width: int) -> str:
        if entry.get("kind") == "revert":
            return revert_html(entry)
        if self.task_dir is None:
            return ""

        def buttons(tid: str, actions: list[tuple[str, str]]) -> str:
            reason = self._revert_state(entry)
            if reason is None:
                return browser.review_buttons(tid, actions)
            tooltip = reason or f"Put the project back as it was right after {tid}, as one undoable step"
            return browser.review_buttons(tid, [*actions, ("revert", "Revert to…")],
                                          states={"revert": (not reason, tooltip)})

        return task_card_html(entry, self.task_dir / entry["id"], width, busy=self.busy, history=True,
                              buttons=buttons)

    @property
    def detail(self) -> InlineTaskDetail | None:
        self._sync()
        return self.expanded.detail if self.expanded is not None else None

    def detail_text(self) -> str:
        return self.detail.toPlainText() if self.detail is not None else ""


def revert_html(entry: dict[str, Any]) -> str:
    """The record of a Revert to: what it went back to and the files it wrote."""
    files = "".join(f"<li>{html.escape(f)}</li>" for f in entry["files"])
    return (f'<p style="color:{MUTE}">The project went back to how it was right after {html.escape(entry["target"])}. '
            "Edit ▸ Undo (Ctrl+Z) takes the revert back while it is the newest step.</p>"
            f"<p>Files written back:</p><ul>{files}</ul>")

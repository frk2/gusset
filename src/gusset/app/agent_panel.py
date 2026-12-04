"""Agent panel: streamed conversation, selection chips and the message box."""

from __future__ import annotations

import html
import json
import re
from itertools import count
from pathlib import Path
from typing import Any

from PySide6.QtCore import QRect, QSignalBlocker, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QKeyEvent, QTextDocument
from PySide6.QtWidgets import (
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLayout,
    QPlainTextEdit,
    QPushButton,
    QSizePolicy,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from .. import topology
from ..agent.cli import ModelOption
from ..agent.stream import AgentEvent, short_tool_name
from .task_buttons import TaskReviewBrowser
from .theme import ACCENT, BORDER, CHROME, ERROR, MUTE, NOTICE_BG, NOTICE_BORDER, OK, SURFACE_ALT


class FlowLayout(QLayout):
    """Lays chips out left to right, wrapping to new lines."""

    def __init__(self, parent: QWidget | None = None, spacing: int = 4):
        super().__init__(parent)
        self._items = []
        self._spacing = spacing
        self.setContentsMargins(0, 0, 0, 0)

    def addItem(self, item) -> None:  # noqa: N802
        self._items.append(item)

    def count(self) -> int:
        return len(self._items)

    def itemAt(self, i: int):  # noqa: N802
        return self._items[i] if 0 <= i < len(self._items) else None

    def takeAt(self, i: int):  # noqa: N802
        return self._items.pop(i) if 0 <= i < len(self._items) else None

    def hasHeightForWidth(self) -> bool:  # noqa: N802
        return True

    def heightForWidth(self, width: int) -> int:  # noqa: N802
        return self._layout(QRect(0, 0, width, 0), apply=False)

    def setGeometry(self, rect: QRect) -> None:  # noqa: N802
        super().setGeometry(rect)
        self._layout(rect, apply=True)

    def sizeHint(self) -> QSize:  # noqa: N802
        return self.minimumSize()

    def minimumSize(self) -> QSize:  # noqa: N802
        size = QSize()
        for item in self._items:
            size = size.expandedTo(item.minimumSize())
        return size

    def _layout(self, rect: QRect, apply: bool) -> int:
        x, y, line = rect.x(), rect.y(), 0
        for item in self._items:
            hint = item.sizeHint()
            if x + hint.width() > rect.right() and line > 0:
                x, y, line = rect.x(), y + line + self._spacing, 0
            if apply:
                item.setGeometry(QRect(x, y, hint.width(), hint.height()))
            x += hint.width() + self._spacing
            line = max(line, hint.height())
        return y + line - rect.y()


class ChipArea(QWidget):
    """Holds the chips; grows to fit however many rows they wrap into."""

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.flow = FlowLayout(self)

    def refit(self) -> None:
        self.setFixedHeight(max(0, self.flow.heightForWidth(max(1, self.width()))))

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self.refit()


class MessageBox(QPlainTextEdit):
    submitted = Signal()

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and not (
            event.modifiers() & Qt.KeyboardModifier.ShiftModifier
        ):
            self.submitted.emit()
            return
        super().keyPressEvent(event)


def _markdown_html(text: str) -> str:
    doc = QTextDocument()
    doc.setMarkdown(text)
    body = doc.toHtml()
    start, end = body.find("<body"), body.rfind("</body>")
    if start >= 0 and end > start:
        body = body[body.find(">", start) + 1 : end]
    return body


_TABLE_SEP = re.compile(r"^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$")


def _cells(line: str) -> list[str]:
    line = line.strip()
    if line.startswith("|"):
        line = line[1:]
    if line.endswith("|") and not line.endswith("\\|"):
        line = line[:-1]
    return [c.strip().replace("\\|", "|") for c in re.split(r"(?<!\\)\|", line)]


def split_tables(text: str) -> list[tuple[str, Any]]:
    """The text as ("md", text) and ("table", (header, rows)) pieces: a Markdown table is a row
    of cells, a separator row of dashes, and the rows under it."""
    lines = text.split("\n")
    out: list[tuple[str, Any]] = []
    buf: list[str] = []
    i = 0
    while i < len(lines):
        if ("|" in lines[i] and i + 1 < len(lines) and _TABLE_SEP.match(lines[i + 1])
                and lines[i].count("|") >= 1):
            header = _cells(lines[i])
            rows = []
            j = i + 2
            while j < len(lines) and "|" in lines[j] and lines[j].strip():
                rows.append(_cells(lines[j]))
                j += 1
            if buf:
                out.append(("md", "\n".join(buf)))
                buf = []
            out.append(("table", (header, rows)))
            i = j
            continue
        buf.append(lines[i])
        i += 1
    if buf:
        out.append(("md", "\n".join(buf)))
    return out


def _inline(text: str) -> str:
    """Escaped cell text with **bold**, *italic* and `code`."""
    t = html.escape(text)
    t = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", t)
    t = re.sub(r"(?<![\w*])\*(?!\s)(.+?)(?<!\s)\*(?![\w*])", r"<i>\1</i>", t)
    return re.sub(r"`([^`]+)`", r"<code>\1</code>", t)


def table_html(header: list[str], rows: list[list[str]], width: int | None, advance=None) -> tuple[str, str]:
    """A Markdown table as HTML that stays readable in a narrow panel: a table whose cells do not
    wrap when its columns fit the width, otherwise a list (one item per row: the first cell in
    bold, then "header: value" for the others). Returns (html, "table" | "list")."""
    ncol = max([len(header)] + [len(r) for r in rows])
    header = header + [""] * (ncol - len(header))
    rows = [r + [""] * (ncol - len(r)) for r in rows]
    if advance is None:
        def advance(s: str) -> int:
            return 7 * len(s)
    cols = [max(advance(re.sub(r"[*`]", "", row[c])) for row in [header, *rows]) + 14 for c in range(ncol)]
    if width is None or sum(cols) <= width:
        head = "".join(f'<th align="left" style="white-space:nowrap; background:{CHROME}">{_inline(h)}</th>'
                       for h in header)
        body = "".join("<tr>" + "".join(f'<td style="white-space:nowrap">{_inline(c)}</td>' for c in r) + "</tr>"
                       for r in rows)
        return (f'<table cellspacing="0" cellpadding="4" border="1" style="border-collapse:collapse; '
                f'border-color:{BORDER}; margin:4px 0">{"<tr>" + head + "</tr>" if any(header) else ""}{body}</table>',
                "table")
    items = []
    for r in rows:
        first = _inline(r[0])
        rest = " · ".join(f'<span style="color:{MUTE}">{_inline(h)}:</span> {_inline(v)}'
                          for h, v in zip(header[1:], r[1:], strict=True) if v)
        items.append(f"<li><b>{first}</b>{'<br>' + rest if rest else ''}</li>")
    return f'<ul style="margin:4px 0 4px -16px">{"".join(items)}</ul>', "list"


def markdown_html(text: str, width: int | None = None, advance=None) -> str:
    """Markdown as HTML for the transcript; tables become a no-wrap table that fits ``width``
    (pixels), or a list when it does not (see ``table_html``)."""
    parts = []
    for kind, piece in split_tables(text):
        if kind == "md":
            if piece.strip():
                parts.append(_markdown_html(piece))
        else:
            parts.append(table_html(*piece, width, advance)[0])
    return "".join(parts)


def setup_html(help_: dict[str, Any]) -> str:
    """The setup card's text: the steps with their commands in monospace, and each link shown as
    its URL (a click opens it in the user's browser)."""
    out = [f"<b>{html.escape(help_['title'])}</b>"]
    for n, step in enumerate(help_.get("steps", []), 1):
        out.append(f"<div style='margin-top:6px'>{n}. {html.escape(step['text'])}</div>")
        if step.get("command"):
            out.append(f"<div style='font-family:monospace; background:{SURFACE_ALT}; padding:3px 6px'>"
                       f"{html.escape(step['command'])}</div>")
    links = help_.get("links") or []
    if links:
        out.append("<div style='margin-top:6px'>"
                   + "<br>".join(f"{html.escape(label)}: <a href='{html.escape(url)}'>{html.escape(url)}</a>"
                                 for label, url in links) + "</div>")
    if help_.get("note"):
        out.append(f"<div style='margin-top:6px; color:{MUTE}'>{html.escape(help_['note'])}</div>")
    return "".join(out)


class SetupCard(QFrame):
    """Shown in the agent panel while Claude Code is missing or signed out."""

    recheckRequested = Signal()

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("claudeSetup")
        self.setStyleSheet(f"QFrame#claudeSetup {{ background:{NOTICE_BG}; border:1px solid {NOTICE_BORDER}; "
                           "border-radius:6px; }")
        self.text = QLabel()
        self.text.setObjectName("claudeSetupText")
        self.text.setWordWrap(True)
        self.text.setTextFormat(Qt.TextFormat.RichText)
        self.text.setOpenExternalLinks(True)
        self.text.setTextInteractionFlags(Qt.TextInteractionFlag.TextBrowserInteraction)
        self.recheck = QPushButton("Check again")
        self.recheck.setObjectName("claudeRecheck")
        self.recheck.clicked.connect(self._on_recheck)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 8, 10, 8)
        lay.addWidget(self.text)
        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(self.recheck)
        lay.addLayout(row)
        self.help: dict[str, Any] | None = None

    def show_help(self, help_: dict[str, Any] | None) -> None:
        self.help = help_
        self.recheck.setEnabled(True)
        self.recheck.setText("Check again")
        if not help_ or help_.get("state") == "ok":
            self.hide()
            return
        self.text.setText(setup_html(help_))
        self.show()

    def _on_recheck(self) -> None:
        self.recheck.setEnabled(False)
        self.recheck.setText("Checking…")
        self.recheckRequested.emit()


class AgentPanel(QWidget):
    sendRequested = Signal(str)
    stopRequested = Signal()
    newChatRequested = Signal()
    chipRemoved = Signal(str)  # reference id
    turnOptionsChanged = Signal(str, str)  # model, effort (empty means Claude's default)
    taskAction = Signal(str, str)  # a task card's action and task id

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("agentPanel")
        self.entries: list[dict[str, Any]] = []
        self._tool_links = count()
        self._streaming_index: int | None = None
        self._streamed = False
        self.chip_refs: list[dict[str, Any]] = []
        self._models: dict[str, ModelOption] = {}
        self._busy = False

        self.status = QLabel("Checking Claude Code…")
        self.status.setObjectName("agentStatus")
        self.status.setWordWrap(True)
        self.new_chat = QToolButton(text="New chat")
        self.new_chat.clicked.connect(self._on_new_chat)
        header = QHBoxLayout()
        header.addWidget(self.status, 1)
        header.addWidget(self.new_chat)

        self.transcript = TaskReviewBrowser(objectName="transcript")
        self.transcript.setOpenLinks(False)  # tool and task links are handled here; others open outside
        self.transcript.anchorClicked.connect(self._on_link)
        self.transcript.reviewAction.connect(self.taskAction)
        self.task_root: Path | None = None  # tasks/ of the open project (the cards' pictures)

        self.chips = ChipArea()
        self.chips.setObjectName("chips")
        self.chip_layout = self.chips.flow
        self.chips.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)

        options = QHBoxLayout()
        self.model_choice = QComboBox(objectName="agentModel", accessibleName="Claude model")
        self.effort_choice = QComboBox(objectName="agentEffort", accessibleName="Claude effort")
        for name, combo, width in (("Model", self.model_choice, 11), ("Effort", self.effort_choice, 7)):
            label = QLabel(name, objectName="agentOptionLabel")
            label.setBuddy(combo)
            combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
            combo.setMinimumContentsLength(width)
            options.addWidget(label)
            options.addWidget(combo)
        options.addStretch(1)
        self.set_turn_options(())
        self.model_choice.currentIndexChanged.connect(self._on_model_choice)
        self.effort_choice.currentIndexChanged.connect(self._emit_turn_options)

        self.input = MessageBox()
        self.input.setObjectName("agentInput")
        self.input.setPlaceholderText("Ask Gusset…  (Enter sends, Shift+Enter for a new line)")
        self.input.setFixedHeight(76)
        self.input.submitted.connect(self._on_send)
        self.send_button = QPushButton("Send")
        self.send_button.setObjectName("sendButton")
        self.send_button.clicked.connect(self._on_send)

        box = QFrame()
        box.setObjectName("inputBox")
        box_layout = QVBoxLayout(box)
        box_layout.setContentsMargins(8, 6, 8, 6)
        box_layout.setSpacing(4)
        box_layout.addWidget(self.chips)
        box_layout.addLayout(options)
        box_layout.addWidget(self.input)
        row = QHBoxLayout()
        self.hint = QLabel("Selections are sent with your message.")
        self.hint.setStyleSheet(f"color:{MUTE}; font-size:11px")
        row.addWidget(self.hint, 1)
        row.addWidget(self.send_button)
        box_layout.addLayout(row)

        from .bridge_panels import VariantCards

        self.variants = VariantCards()
        self.setup = SetupCard()
        self.setup.hide()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.addLayout(header)
        layout.addWidget(self.setup)
        layout.addWidget(self.transcript, 1)
        layout.addWidget(self.variants)
        layout.addWidget(box)

        self._render_timer = QTimer(self, singleShot=True, interval=40)
        self._render_timer.timeout.connect(self._render)
        self.set_chips([])

    # --------------------------------------------------------------- status
    def set_status(self, ok: bool, message: str, help_: dict[str, Any] | None = None) -> None:
        color = OK if ok else ERROR
        self.status.setText(f'<span style="color:{color}">●</span> {html.escape(message)}')
        self.setup.show_help(help_)
        if not ok and help_ is None and not (self.entries and self.entries[-1].get("text") == message):
            self.add_entry("error", message)

    def set_busy(self, busy: bool) -> None:
        if busy and not self._busy:
            self._turn_start = len(self.entries)
        elif not busy and self._busy:
            # a task card shown during the turn moves below the agent's reply, where the user reads on
            start = getattr(self, "_turn_start", len(self.entries))
            cards = [e for e in self.entries[start:] if e["role"] == "task"]
            if cards:
                rest = [e for e in self.entries[start:] if e["role"] != "task"]
                self.entries[start:] = rest + cards
                self._streaming_index = None
        self._busy = busy
        if any(e["role"] == "task" for e in self.entries):
            self._render_timer.start()  # review buttons wait for the turn to end
        self._update_turn_options()
        self.send_button.setText("Stop" if busy else "Send")
        self.send_button.setProperty("busy", busy)

    # ------------------------------------------------------------ turn options
    def set_turn_options(self, models: tuple[ModelOption, ...], model: str = "", effort: str = "") -> None:
        self._models = {option.value: option for option in models}
        with QSignalBlocker(self.model_choice):
            self.model_choice.clear()
            self.model_choice.addItem("Default", "")
            for option in models:
                if option.value != "default":
                    self.model_choice.addItem(option.label, option.value)
            self.model_choice.setCurrentIndex(max(0, self.model_choice.findData(model)))
        self._set_effort_choices(effort)

    def turn_options(self) -> tuple[str, str]:
        return self.model_choice.currentData(), self.effort_choice.currentData()

    def _set_effort_choices(self, effort: str) -> None:
        option = self._models.get(self.model_choice.currentData() or "default")
        with QSignalBlocker(self.effort_choice):
            self.effort_choice.clear()
            self.effort_choice.addItem("Default", "")
            for level in option.effort_levels if option else ():
                self.effort_choice.addItem(level.capitalize(), level)
            self.effort_choice.setCurrentIndex(max(0, self.effort_choice.findData(effort)))
        self._update_turn_options()

    def _update_turn_options(self) -> None:
        has_models = self.model_choice.count() > 1
        has_effort = self.effort_choice.count() > 1
        self.model_choice.setEnabled(has_models and not self._busy)
        self.effort_choice.setEnabled(has_effort and not self._busy)
        unavailable = "Model and effort choices are not available from Claude Code."
        self.model_choice.setToolTip("Claude model for the next turn. Default uses Claude Code's settings."
                                     if has_models else unavailable)
        self.effort_choice.setToolTip("Reasoning effort for the next turn. Default uses Claude Code's settings."
                                      if has_effort else "No effort overrides reported for this model."
                                      if self._models else unavailable)

    def _on_model_choice(self) -> None:
        self._set_effort_choices(self.effort_choice.currentData())
        self._emit_turn_options()

    def _emit_turn_options(self) -> None:
        self.turnOptionsChanged.emit(*self.turn_options())

    # ---------------------------------------------------------------- chips
    def set_chips(self, refs: list[dict[str, Any]]) -> None:
        self.chip_refs = list(refs)
        while self.chip_layout.count():
            item = self.chip_layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        for ref in refs:
            chip = QToolButton()
            chip.setObjectName("chip")
            chip.setText(f"{topology.label(ref)}  ✕")
            chip.setToolTip(json.dumps(ref, indent=1))
            chip.clicked.connect(lambda _=False, rid=ref.get("id"): self.chipRemoved.emit(rid))
            self.chip_layout.addWidget(chip)
            chip.show()  # a hidden widget has no size hint, and refit() below needs it
        self.chips.setVisible(bool(refs))
        self.chips.refit()
        self.hint.setText(f"{len(refs)} selected · sent with your message" if refs else "Select bodies, faces or edges to point at them.")

    # ----------------------------------------------------------- transcript
    def add_entry(self, role: str, text: str, **extra: Any) -> None:
        self.entries.append({"role": role, "text": text, **extra})
        self._render_timer.start()

    def show_task(self, task: dict[str, Any]) -> None:
        """Add a task's card for its latest revision, or update the card already there. A new revision gets
        its own card; the earlier ones say they were revised."""
        revs = task.get("revisions") or []
        rev = revs[-1]["rev"] if revs else 0
        mine = [e for e in self.entries if e["role"] == "task" and e["task"]["id"] == task["id"]]
        for e in mine:
            if e["rev"] == 0:
                e["rev"] = rev  # the card shown while the agent staged becomes the first revision's
        for e in mine:
            e["superseded"] = e["rev"] != rev
        current = next((e for e in mine if e["rev"] == rev), None)
        if current is None:
            self.entries.append({"role": "task", "text": f"{task['id']}: {task['title']}", "task": task, "rev": rev})
        else:
            current.update(task=task, text=f"{task['id']}: {task['title']}")
        for e in mine:
            if e["rev"] != rev:
                e["task"] = task
        self._streaming_index = None
        self._render_timer.start()

    def _on_link(self, url) -> None:
        link = url.toString()
        if link.startswith("gusset-tool:"):
            entry = next((e for e in self.entries if e.get("tool_link") == link), None)
            if entry is not None:
                entry["expanded"] = not entry.get("expanded", False)
                self._render(follow_tail=False)
            return

        from .task_panel import handle_link

        handle_link(url, self.taskAction.emit)

    def scroll_to_task(self, task_id: str) -> None:
        self._render()
        self.transcript.scrollToAnchor(f"task-{task_id}")

    def _on_send(self) -> None:
        if self.send_button.property("busy"):
            self.stopRequested.emit()
            return
        text = self.input.toPlainText().strip()
        if not text:
            return
        self.input.clear()
        self.sendRequested.emit(text)

    def _on_new_chat(self) -> None:
        self.entries.clear()
        self._render()
        self.newChatRequested.emit()

    def on_event(self, ev: AgentEvent) -> None:
        if ev.kind == "message_start":
            self._streamed = False
            self._streaming_index = None
        elif ev.kind == "text_delta":
            if self._streaming_index is None:
                self.entries.append({"role": "assistant", "text": ""})
                self._streaming_index = len(self.entries) - 1
            self.entries[self._streaming_index]["text"] += ev.text
            self._streamed = True
            self._render_timer.start()
        elif ev.kind == "text":
            if not self._streamed:
                self.add_entry("assistant", ev.text)
            self._streaming_index = None
        elif ev.kind == "tool_use":
            args = ev.data.get("input") or {}
            brief = ", ".join(f"{k}={v!r}" for k, v in args.items() if k != "code" and v is not None)
            if "code" in args:
                brief = (brief + ", " if brief else "") + f"code=<{len(str(args['code']).splitlines())} lines>"
            name = short_tool_name(ev.text)
            self.add_entry("tool", f"{name}({brief})", tool_id=ev.data.get("id"), tool_name=name,
                           tool_link=f"gusset-tool:{next(self._tool_links)}")
            self._streaming_index = None
        elif ev.kind == "tool_result":
            for entry in reversed(self.entries):
                if entry["role"] == "tool" and entry.get("tool_id") == ev.data.get("id"):
                    entry["result"] = "error" if ev.data.get("is_error") else "ok"
                    entry["detail"] = ev.text[:300]
                    break
            self._render_timer.start()
        elif ev.kind == "result":
            self._streaming_index = None
            if ev.data.get("is_error"):
                self.add_entry("error", ev.text or f"The turn ended with an error ({ev.data.get('subtype')}).")
            else:
                secs = (ev.data.get("duration_ms") or 0) / 1000
                self.add_entry("info", f"done in {secs:.1f} s")
        elif ev.kind == "error":
            self.add_entry("error", ev.text)
        elif ev.kind == "init":
            tools = ev.data.get("tools") or []
            servers = {s.get("name"): s.get("status") for s in ev.data.get("mcp_servers") or []}
            if servers.get("gusset") not in (None, "connected"):
                self.add_entry("error", f"Gusset tools failed to load in Claude Code ({servers.get('gusset')}).")
            elif tools:
                self.add_entry("info", f"{ev.data.get('model')} · {len(tools)} Gusset tools")

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        if any("|" in e["text"] for e in self.entries if e["role"] == "assistant") or any(
                e["role"] == "task" for e in self.entries):
            self._render_timer.start()  # tables become lists (or tables again) at the new width

    def _render(self, *, follow_tail: bool = True) -> None:
        from PySide6.QtGui import QFontMetrics

        fm = QFontMetrics(self.transcript.font())
        width = self.transcript.viewport().width() - 24
        parts = []
        for e in self.entries:
            role, text = e["role"], e["text"]
            if role == "user":
                chips = "".join(
                    f'<span style="color:{ACCENT}">[{html.escape(topology.label(r))}]</span> ' for r in e.get("refs", [])
                )
                parts.append(
                    f'<table width="100%" cellpadding="7" style="background:{CHROME}; margin-top:8px"><tr><td>'
                    f"{chips}{html.escape(text).replace(chr(10), '<br>')}</td></tr></table>"
                )
            elif role == "assistant":
                parts.append(f'<div style="margin-top:6px">{markdown_html(text, width, fm.horizontalAdvance)}</div>')
            elif role == "tool":
                parts.append(self._tool_html(e))
            elif role == "task":
                parts.append(self._task_html(e, width))
            elif role == "error":
                parts.append(f'<div style="color:{ERROR}; margin-top:6px">{html.escape(text).replace(chr(10), "<br>")}</div>')
            else:
                parts.append(f'<div style="color:{MUTE}; font-size:11px; margin-top:4px">{html.escape(text)}</div>')
        bar = self.transcript.verticalScrollBar()
        at_tail = follow_tail and bar.value() == bar.maximum()
        scroll = bar.value()
        updates_enabled = self.transcript.updatesEnabled()
        if updates_enabled:
            self.transcript.setUpdatesEnabled(False)
        try:
            # Replacing the HTML resets the scroll position. Qt also lays out long documents
            # lazily and posts the final scrollbar range on a timer. Use the finished height
            # now so the browser and its review buttons only paint at the restored position.
            self.transcript.set_report_html("".join(parts))
            height = self.transcript.document().size().toSize().height()
            bar.setMaximum(max(0, height - self.transcript.viewport().height()))
            bar.setValue(bar.maximum() if at_tail else scroll)
        finally:
            if updates_enabled:
                self.transcript.setUpdatesEnabled(True)

    def _tool_html(self, e: dict[str, Any]) -> str:
        result = e.get("result")
        mark, color = {"ok": ("✓", OK), "error": ("✗", ERROR)}.get(result, ("…", MUTE))
        name, link = e["tool_name"], e["tool_link"]
        expanded = e.get("expanded", False)
        arrow = "▾" if expanded else "▸"
        args = html.escape(e["text"][len(name):]) if expanded else ""
        detail = ""
        if expanded and e.get("detail"):
            preview = html.escape(e["detail"]).replace("\n", "<br>")
            detail = f'<br><span style="color:{ERROR if result == "error" else MUTE}">{preview}</span>'
        return (
            f'<div style="color:{MUTE}; font-family:monospace; font-size:11px; margin-top:4px">'
            f'<span style="color:{color}">{mark}</span> '
            f'<a href="{link}" style="color:{ACCENT}; text-decoration:none">{arrow} {html.escape(name)}</a>'
            f'{args}{detail}</div>'
        )

    def _task_html(self, e: dict[str, Any], width: int) -> str:
        from .task_report import task_card_html

        task = e["task"]
        anchor = f'<a name="task-{html.escape(task["id"])}"></a>'
        if self.task_root is None:
            return anchor
        revs = task.get("revisions") or []
        if e.get("superseded"):
            later = revs[-1]["rev"] if revs else "?"
            return (f'{anchor}<div style="color:{MUTE}; margin-top:6px">▸ {html.escape(task["id"])} rev {e["rev"]}: '
                    f'{html.escape(task["title"])} · revised as rev {later} below</div>')
        idx = next((i for i, r in enumerate(revs) if r["rev"] == e["rev"]), -1)
        return anchor + task_card_html(task, self.task_root / task["id"], width, busy=self._busy, rev_index=idx,
                                       buttons=self.transcript.review_buttons)

    def transcript_text(self) -> str:
        return "\n".join(f"{e['role']}: {e['text']}" for e in self.entries)

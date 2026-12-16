"""Agent panel: the main agent's (dispatcher's) and each task agent's streamed conversation (a task's brief card
opens it), selection chips and the one-line message box."""

from __future__ import annotations

import html
import json
import re
from itertools import count
from pathlib import Path
from typing import Any

from PySide6.QtCore import QEvent, QPointF, QRect, QSignalBlocker, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QKeyEvent, QPainter, QTextDocument
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLayout,
    QPlainTextEdit,
    QPushButton,
    QSizePolicy,
    QStackedLayout,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from .. import topology
from ..activity import LOG
from ..agent.backends import DEFAULT as DEFAULT_AGENT
from ..agent.backends import LABELS as AGENT_LABELS
from ..agent.cli import ModelOption
from ..agent.stream import AgentEvent, short_tool_name
from ..scratchpad import link_target
from . import motion
from .showme import pill_html, pill_links
from .task_buttons import TaskReviewBrowser
from .theme import (
    ACCENT,
    BORDER,
    CHROME,
    ERROR,
    MUTE,
    NOTICE_BG,
    NOTICE_BORDER,
    OK,
    SURFACE_ALT,
)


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
    """One line high; it grows with what is typed, up to ``MAX_LINES``, then scrolls."""

    submitted = Signal()
    escaped = Signal()  # Esc: the box has no use for it; while Mark up is on, the window undoes the last region
    MAX_LINES = 6

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setLineWrapMode(QPlainTextEdit.LineWrapMode.WidgetWidth)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.document().setDocumentMargin(2)
        self.textChanged.connect(self._fit)
        self._fit()

    def changeEvent(self, event) -> None:  # noqa: N802
        super().changeEvent(event)
        if event.type() == QEvent.Type.FontChange:
            self._fit()

    def _fit(self) -> None:
        lines = max(1, min(self.MAX_LINES, int(self.document().size().height())))  # wrapped lines (plain text)
        if self.document().isEmpty() and self.viewport().width() > 0:
            # Qt wraps the placeholder too, but it is not in the document's line count.
            width = max(1, self.viewport().width() - int(2 * self.document().documentMargin()))
            bounds = self.fontMetrics().boundingRect(0, 0, width, 0, Qt.TextFlag.TextWordWrap, self.placeholderText())
            # One line can measure a pixel more than the font's height (rounding), so compare with 1.5 lines.
            lines = 2 if bounds.height() > 1.5 * self.fontMetrics().height() else 1
        frame = 2 * (self.frameWidth() + int(self.document().documentMargin())) + 4
        self.setFixedHeight(lines * self.fontMetrics().lineSpacing() + frame)

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._fit()  # wrapping changes with the width

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and not (
            event.modifiers() & Qt.KeyboardModifier.ShiftModifier
        ):
            self.submitted.emit()
            return
        if event.key() == Qt.Key.Key_Escape:
            self.escaped.emit()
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
    """Escaped cell text with **bold**, *italic*, `code` and [links](url)."""
    t = html.escape(text)
    t = re.sub(r"\[([^\]]+)\]\(([^)\s]+)\)", r'<a href="\2">\1</a>', t)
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
    """Shown in the agent panel while the agent CLI (Claude Code, Codex or Antigravity) is missing or signed out."""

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


DISPATCHER = ""  # the dispatcher's conversation id; a task's conversation is its task id


class Conversation:
    """One agent's conversation: the dispatcher's, or a task agent's (``id`` is the task's)."""

    def __init__(self, conv_id: str):
        self.id = conv_id
        self.entries: list[dict[str, Any]] = []
        self.streaming_index: int | None = None
        self.streamed = False
        self.busy = False
        self.first_tool = True


class _ActivityDots(QWidget):
    """Decorative working indicator. Its timer runs only while the dots are visible."""

    def __init__(self):
        super().__init__(objectName="agentActivityDots")
        self.setFixedSize(23, 12)
        self._phase = 0
        self._timer = QTimer(self, interval=180)
        self._timer.timeout.connect(self._advance)

    def _advance(self) -> None:
        self._phase = (self._phase + 1) % 3
        self.update()

    def showEvent(self, event) -> None:  # noqa: N802 - Qt API
        super().showEvent(event)
        self._phase = 0
        if motion.enabled():
            self._timer.start()

    def hideEvent(self, event) -> None:  # noqa: N802 - Qt API
        self._timer.stop()
        super().hideEvent(event)

    def paintEvent(self, event) -> None:  # noqa: N802 - Qt API
        with QPainter(self) as painter:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setPen(Qt.PenStyle.NoPen)
            for i in range(3):
                painter.setBrush(QColor(ACCENT if not self._timer.isActive() or i == self._phase else MUTE))
                painter.drawEllipse(QPointF(3.5 + 8 * i, self.height() / 2), 2.5, 2.5)


def markup_label(regions: list[str]) -> str:
    """The pill's words for Mark up's regions: "Markup region 1", "Markup regions 1, 2"."""
    return f"Markup region{'s' if len(regions) > 1 else ''} {', '.join(regions)}"


class AgentPanel(QWidget):
    """The Agent dock: the dispatcher's conversation (the main agent, with the open tasks listed above it) or a task
    agent's (its brief task card at the top, its part cards in it). ``current`` is the one shown."""

    sendRequested = Signal(str)
    stopRequested = Signal()
    newChatRequested = Signal()
    chipRemoved = Signal(str)  # reference id
    markupRemoved = Signal()  # the Mark up pill's ✕: leave Mark up
    turnOptionsChanged = Signal(str, str)  # model, effort (empty means the agent CLI's default)
    agentChanged = Signal(str)  # the agent CLI the user picked for the main agent and new tasks ("claude", "codex"…)
    agentOptionsShown = Signal()  # the options row opened: the window checks the CLIs not checked yet
    taskAction = Signal(str, str)  # a task card's action and task id
    conversationChanged = Signal(str)  # the conversation shown: "" (the dispatcher) or a task id
    scratchpadRequested = Signal(str)  # a "Show ›" link on an agent's card: "" (the main agent's) or a task id
    diffHideRequested = Signal()  # the review bar's Hide diff
    scratchpadLinkClicked = Signal(str, str, str)  # conversation, kind (view), target: gusset:view/<target>

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("agentPanel")
        self.convs: dict[str, Conversation] = {DISPATCHER: Conversation(DISPATCHER)}
        self.current = DISPATCHER
        self.tasks: dict[str, dict[str, Any]] = {}  # the task records the cards show, by id
        self.open_tasks: list[dict[str, Any]] = []  # the dispatcher's list
        self._tool_links = count()
        self.chip_refs: list[dict[str, Any]] = []
        self.markup_regions: list[str] = []  # Mark up's regions, by number, named by the pill in the message box
        self.markup_pill: QToolButton | None = None
        self._models: dict[str, ModelOption] = {}

        # Parented now: the stack below shows its current page, and a parentless page would go on the desktop as a
        # window of its own for a moment (the dock then lost Gusset's icon; tests/ui/test_startup_ui.py).
        self.status = QLabel("Checking Claude Code…", self)
        self.status.setObjectName("agentStatus")
        self.status.setWordWrap(True)
        self.working = QWidget(self)
        working = QHBoxLayout(self.working)
        working.setContentsMargins(0, 0, 0, 0)
        working.addWidget(_ActivityDots())
        working.addWidget(QLabel("Working…", objectName="agentWorking"), 1)
        self._status_stack = QStackedLayout()
        self._status_stack.addWidget(self.status)
        self._status_stack.addWidget(self.working)
        self.new_chat = QToolButton(text="New chat")
        self.new_chat.clicked.connect(self._on_new_chat)
        header = QHBoxLayout()
        header.addLayout(self._status_stack, 1)
        header.addWidget(self.new_chat)

        self.back = QToolButton(text="‹ Main agent", objectName="agentBack")
        self.back.setToolTip("The main agent: it answers and starts a task agent for each change")
        self.back.clicked.connect(lambda: self.show_conversation(DISPATCHER))
        self.crumb = QLabel("", objectName="agentCrumb")
        self.crumb.setTextFormat(Qt.TextFormat.RichText)
        self.crumb.setWordWrap(True)
        self.scratchpads: set[str] = set()  # the conversations whose agent wrote its Show me's ("" the main agent's)
        self.diff_shown: str | None = None  # the conversation whose diff (or the main agent's Show me's) is showing
        # each conversation's Show me's that no longer apply to the model (id: why): their pills are gray
        self.gone_links: dict[str, dict[str, str]] = {}
        crumb = QHBoxLayout()
        crumb.addWidget(self.back)
        crumb.addWidget(self.crumb, 1)

        # A task conversation's review bar: Approve, Reject and Diff stay in reach however far the conversation
        # scrolls; Diff shows the task's diff in the viewport and, while it shows, reads Hide diff
        self.review_bar = QFrame(objectName="taskReviewBar")
        bar = QHBoxLayout(self.review_bar)
        bar.setContentsMargins(6, 4, 6, 4)
        bar.setSpacing(6)
        self.review_bar_buttons: dict[str, QPushButton] = {}
        tips = {"approve": "Apply the task to the project as one undoable step",
                "reject": "Close the task: the project does not change",
                "taskdiff": "Every change the task stages, as a diff in the viewport (Esc hides it)"}
        for action, label in (("approve", "Approve"), ("reject", "Reject"), ("taskdiff", "Diff")):
            button = QPushButton(label, objectName="taskReviewButton")
            button.setProperty("primary", action == "approve")
            button.setProperty("action", action)
            button.setToolTip(tips[action])
            button.clicked.connect(lambda _=False, a=action: self._review_bar_clicked(a))
            bar.addWidget(button)
            self.review_bar_buttons[action] = button
        self.review_bar_buttons["taskdiff"].setCheckable(True)
        self.review_status = QLabel("", objectName="taskReviewStatus")
        self.review_status.setTextFormat(Qt.TextFormat.RichText)
        bar.addStretch(1)
        bar.addWidget(self.review_status)
        self.review_bar.hide()

        self.transcript = TaskReviewBrowser(objectName="transcript")
        self.transcript.setOpenLinks(False)  # tool and task links are handled here; others open outside
        self.transcript.anchorClicked.connect(self._on_link)
        self.transcript.reviewAction.connect(self.taskAction)
        self.task_root: Path | None = None  # tasks/ of the open project (the cards' pictures)

        self.chips = ChipArea()
        self.chips.setObjectName("chips")
        self.chip_layout = self.chips.flow
        self.chips.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)

        self.options = QWidget(objectName="agentOptions")  # shown by the model button
        options = QHBoxLayout(self.options)
        options.setContentsMargins(0, 0, 0, 0)
        self.agent_choice = QComboBox(objectName="agentCli", accessibleName="Agent")
        for name, text in AGENT_LABELS.items():
            self.agent_choice.addItem(text, name)
        self.agent_choice.setToolTip("The agent CLI for the main agent and new tasks, signed in with your own plan. "
                                     "A task keeps the agent it started with.")
        self.agent_states: dict[str, str] = {}  # an agent CLI that cannot run now: why ("not installed")
        self.model_choice = QComboBox(objectName="agentModel", accessibleName="Claude model")
        self.effort_choice = QComboBox(objectName="agentEffort", accessibleName="Claude effort")
        for name, combo, width in (("Agent", self.agent_choice, 9), ("Model", self.model_choice, 11),
                                   ("Effort", self.effort_choice, 7)):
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
        self.agent_choice.currentIndexChanged.connect(self._on_agent_choice)

        self.options.hide()

        self.input = MessageBox()
        self.input.setObjectName("agentInput")
        self.input.submitted.connect(self._on_send)
        self.input.setToolTip("Enter sends, Shift+Enter starts a new line. Select bodies, faces or edges in the "
                              "view to point at them: they are sent with your message.")
        self.model_button = QToolButton(objectName="agentModelButton", checkable=True)
        self.model_button.setToolTip("Model and effort for the next turn")
        self.model_button.toggled.connect(self._toggle_options)
        self.send_button = QPushButton("Send")
        self.send_button.setObjectName("sendButton")
        self.send_button.clicked.connect(self._on_send)

        box = QFrame()
        box.setObjectName("inputBox")
        box_layout = QVBoxLayout(box)
        box_layout.setContentsMargins(8, 4, 6, 4)
        box_layout.setSpacing(4)
        box_layout.addWidget(self.chips)
        box_layout.addWidget(self.options)
        row = QHBoxLayout()
        row.setSpacing(6)
        row.addWidget(self.input, 1)
        row.addWidget(self.model_button, 0, Qt.AlignmentFlag.AlignBottom)
        row.addWidget(self.send_button, 0, Qt.AlignmentFlag.AlignBottom)
        box_layout.addLayout(row)

        from .bridge_panels import VariantCards

        self.variants = VariantCards()
        self.setup = SetupCard()
        self.setup.hide()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.addLayout(header)
        layout.addWidget(self.setup)
        layout.addLayout(crumb)
        layout.addWidget(self.review_bar)
        layout.addWidget(self.transcript, 1)
        layout.addWidget(self.variants)
        layout.addWidget(box)

        self._render_timer = QTimer(self, singleShot=True, interval=40)
        self._render_timer.timeout.connect(self._render)
        self.set_chips([])
        self._update_header()
        self._update_turn_options()

    # -------------------------------------------------------- conversations
    @property
    def conv(self) -> Conversation:
        return self.convs[self.current]

    @property
    def entries(self) -> list[dict[str, Any]]:
        """The shown conversation's entries."""
        return self.conv.entries

    @entries.setter
    def entries(self, value: list[dict[str, Any]]) -> None:
        self.conv.entries = value

    def conversation(self, conv_id: str) -> Conversation:
        if conv_id not in self.convs:
            self.convs[conv_id] = Conversation(conv_id)
        return self.convs[conv_id]

    def show_conversation(self, conv_id: str) -> None:
        """Show the dispatcher's conversation ("") or a task's."""
        self.conversation(conv_id)
        changed = conv_id != self.current
        self.current = conv_id
        self._update_header()
        self._update_busy_state()
        self._render(follow_tail=True, force_tail=changed)
        if changed:
            self.conversationChanged.emit(conv_id)

    def drop_conversation(self, conv_id: str) -> None:
        if conv_id and conv_id in self.convs:
            del self.convs[conv_id]
            if self.current == conv_id:
                self.show_conversation(DISPATCHER)

    def set_scratchpad(self, conv_id: str, title: str | None, *, views: list[dict[str, Any]] | None = None,
                       shown: str | None = None) -> None:
        """A conversation's scratchpad was written (its title and views: a card in the conversation) or released
        (None)."""
        if title is None:
            self.scratchpads.discard(conv_id)
        else:
            self.scratchpads.add(conv_id)
            c = self.conversation(conv_id)
            c.entries = [e for e in c.entries if e["role"] != "scratchpad"]  # one card: the latest page
            what = "Diff" if conv_id else "Show me's"  # a task's, else the main agent's
            c.entries.append({"role": "scratchpad", "text": f"{what}: {title}", "title": title,
                              "views": [{"id": v["id"], "label": v.get("label") or v["id"]} for v in views or []]})
            c.streaming_index = None
            if conv_id == self.current:
                self._render_timer.start()
        if shown is not None:
            self.set_diff_shown(shown)

    def set_gone_links(self, conv_id: str, gone: dict[str, str]) -> None:
        """The Show me's of a conversation that no longer apply to the model (the window checks them after each
        change): their pills turn gray, and back to blue when they apply again."""
        if self.gone_links.get(conv_id, {}) == gone:
            return
        self.gone_links[conv_id] = dict(gone)
        if conv_id == self.current:
            self._render_timer.start()

    def has_scratchpad(self, conv_id: str) -> bool:
        """Every open task's conversation has its diff (what it staged); the main agent's once it writes Show me's."""
        from ..tasks import OPEN

        task = self.tasks.get(conv_id) if conv_id else None
        return conv_id in self.scratchpads or (task is not None and task.get("status") in OPEN)

    def set_diff_shown(self, conv_id: str | None) -> None:
        """Whose diff the viewport shows (a task id, "" the main agent's Show me's, None: none): the review bar's
        Diff reads Hide diff on that task's conversation."""
        self.diff_shown = conv_id
        self._update_review_bar()

    def _review_bar_clicked(self, action: str) -> None:
        if not self.current:
            return
        if action == "taskdiff" and self.diff_shown == self.current:
            self.diffHideRequested.emit()
        else:
            self.taskAction.emit(action, self.current)
        self._update_review_bar()  # a click toggles a checkable button: the window's answer sets it

    def _update_header(self) -> None:
        task = self.tasks.get(self.current) if self.current else None
        self.back.setVisible(bool(self.current))
        self.new_chat.setVisible(not self.current)
        if self.current:
            title = html.escape(task["title"]) if task else ""
            self.crumb.setText(f"<b>{html.escape(self.current)}</b> · {title} "
                               f'<span style="color:{MUTE}">· its agent\'s conversation</span>')
            self.input.setPlaceholderText(f"Reply to {self.current}'s agent…")
        else:
            n = len(self.open_tasks)
            self.crumb.setText(f"<b>Main agent</b> <span style=\"color:{MUTE}\">· answers and starts a task for each "
                               f"change{f' · {n} open' if n else ''}</span>")
            self.input.setPlaceholderText("Ask Gusset…")
        if hasattr(self, "_render_timer"):
            self._render_timer.start()

    def set_open_tasks(self, tasks: list[dict[str, Any]]) -> None:
        """The open tasks the dispatcher's conversation lists above it (newest first)."""
        self.open_tasks = list(tasks)
        for t in tasks:
            self.tasks[t["id"]] = t
        self._update_header()

    def _top_html(self, width: int) -> str:
        """What opens the shown conversation: a task's brief card, or the dispatcher's list of open tasks. It
        scrolls with the conversation, so the conversation keeps the panel's height."""
        from .task_report import PINNED_ACTIONS, STATUS_COLOR, STATUS_TEXT, task_card_html

        if self.current:
            task = self.tasks.get(self.current)
            if task is None or self.task_root is None:
                return ""
            return task_card_html(task, self.task_root / task["id"], width, busy=self.convs[self.current].busy,
                                  buttons=self.transcript.review_buttons, pinned=PINNED_ACTIONS)
        rows = []
        for t in self.open_tasks:
            conv = self.convs.get(t["id"])
            state = "agent working" if conv and conv.busy else STATUS_TEXT.get(t["status"], t["status"])
            color = OK if conv and conv.busy else STATUS_COLOR.get(t["status"], MUTE)
            parts = ", ".join(e["name"] for e in ((t.get("revisions") or [{}])[-1].get("parts") or []))
            rows.append(f'<tr><td><a href="task:chat:{html.escape(t["id"])}" style="color:{ACCENT}; '
                        f'text-decoration:none"><b>{html.escape(t["id"])}</b> {html.escape(t["title"])}</a><br>'
                        f'<span style="color:{color}; font-size:small">{html.escape(state)}</span>'
                        f'<span style="color:{MUTE}; font-size:small">{" · " + html.escape(parts) if parts else ""}'
                        "</span></td></tr>")
        if not rows:
            return ""
        return (f'<table width="100%" cellspacing="0" cellpadding="4" style="border:1px solid {BORDER}; '
                f'margin-bottom:6px">' + "".join(rows) + "</table>")

    def _update_review_bar(self) -> None:
        """The pinned review bar shows the task's Approve, Reject and Diff (when it offers them; Diff reads Hide diff
        while the task's diff shows) and the task's status; the dispatcher's conversation, and a task with none of
        them, has no bar."""
        from .task_report import STATUS_COLOR, review_actions, status_label

        task = self.tasks.get(self.current) if self.current else None
        busy = self.convs[self.current].busy if task else False
        actions = dict(review_actions(task, busy)) if task else {}
        shown = bool(self.current) and self.diff_shown == self.current
        for action, button in self.review_bar_buttons.items():
            if action in actions:
                label = actions[action]
                if action == "taskdiff":
                    label = "Hide " + label.removeprefix("View ").lower() if shown else label
                    button.setChecked(shown)
                button.setText(label)
            button.setVisible(action in actions)
        if task:
            state, color = ("agent working", OK) if busy else (status_label(task),
                                                               STATUS_COLOR.get(task["status"], MUTE))
            self.review_status.setText(f'<span style="color:{color}">{html.escape(state)}</span>')
        self.review_bar.setVisible(any(a in actions for a in self.review_bar_buttons))

    # --------------------------------------------------------------- status
    def set_status(self, ok: bool, message: str, help_: dict[str, Any] | None = None) -> None:
        color = OK if ok else ERROR
        self.status.setText(f'<span style="color:{color}">●</span> {html.escape(message)}')
        self.setup.show_help(help_)
        conv = self.convs[DISPATCHER]
        if not ok and help_ is None and not (conv.entries and conv.entries[-1].get("text") == message):
            self.add_entry("error", message, conv=DISPATCHER)

    def set_busy(self, busy: bool, conv_id: str = DISPATCHER) -> None:
        conv = self.conversation(conv_id)
        if busy and not conv.busy:
            conv.first_tool = True
        conv.busy = busy
        if conv_id == self.current:
            self._update_busy_state()
            self._render_timer.start()  # cards' buttons wait for the turn to end
        if conv_id != self.current and not self.current:
            self._render_timer.start()  # the dispatcher's list shows which task agents are working

    def is_busy(self, conv_id: str | None = None) -> bool:
        return self.conversation(self.current if conv_id is None else conv_id).busy

    def _update_busy_state(self) -> None:
        self._status_stack.setCurrentWidget(self.working if self.conv.busy else self.status)
        self._update_turn_options()

    # ------------------------------------------------------------ turn options
    def _toggle_options(self, shown: bool) -> None:
        self.options.setVisible(shown)
        if shown:
            QApplication.instance().installEventFilter(self)
            self.agentOptionsShown.emit()
        else:
            QApplication.instance().removeEventFilter(self)

    def hideEvent(self, event) -> None:  # noqa: N802
        self.model_button.setChecked(False)
        super().hideEvent(event)

    def eventFilter(self, obj, event) -> bool:  # noqa: N802
        """While the picker is open, let outside clicks through and take Esc before viewport shortcuts."""
        kind = event.type()
        if kind == QEvent.Type.MouseButtonPress and isinstance(obj, QWidget):
            # A label's press can bubble past the row. A combo's list is a separate popup window.
            pos = event.globalPosition().toPoint()
            popup = QApplication.activePopupWidget()
            inside = [self.options, self.model_button]
            if popup and self.options.isAncestorOf(popup.parentWidget()):
                inside.append(popup)
            if not any(w.rect().contains(w.mapFromGlobal(pos)) for w in inside):
                self.model_button.setChecked(False)
        elif (kind in (QEvent.Type.ShortcutOverride, QEvent.Type.KeyPress) and event.key() == Qt.Key.Key_Escape
              and isinstance(obj, QWidget) and obj.window() is self.window() and not QApplication.activePopupWidget()):
            event.accept()
            if kind == QEvent.Type.KeyPress:
                self.model_button.setChecked(False)
            return True
        return False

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

    def agent_name(self) -> str:
        """The agent CLI picked for the main agent and new tasks."""
        return self.agent_choice.currentData() or DEFAULT_AGENT

    def set_agent(self, name: str) -> None:
        with QSignalBlocker(self.agent_choice):
            self.agent_choice.setCurrentIndex(max(0, self.agent_choice.findData(name)))
        self._update_turn_options()

    def set_agent_state(self, name: str, problem: str | None) -> None:
        """An agent CLI's state in the Agent list: its name, and why it cannot run now ("not installed")."""
        if problem:
            self.agent_states[name] = problem
        else:
            self.agent_states.pop(name, None)
        i = self.agent_choice.findData(name)
        if i >= 0:
            self.agent_choice.setItemText(i, AGENT_LABELS[name] + (f" — {problem}" if problem else ""))

    def _on_agent_choice(self) -> None:
        self._update_turn_options()
        self.agentChanged.emit(self.agent_name())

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
        busy = self.conv.busy if hasattr(self, "convs") else False
        if hasattr(self, "model_button"):
            model, effort = self.model_choice.currentText(), self.effort_choice.currentText()
            text = "Default model" if not self.model_choice.currentData() else model
            if self.effort_choice.currentData():
                text += f" · {effort}"
            agent = self.agent_name()
            # Claude Code's button says only its model, as it always has; another CLI's names the CLI when its model is
            # the default (a chosen model's own name says whose it is, and the button stays short)
            if agent != DEFAULT_AGENT and not self.model_choice.currentData():
                text = f"{AGENT_LABELS[agent]} · {text}"
            self.model_button.setText(text + " ▾")
            self.model_button.setToolTip(f"{AGENT_LABELS[agent]} · {model if self.model_choice.currentData() else 'default model'}"
                                         + (f" · {effort}" if self.effort_choice.currentData() else "")
                                         + ": the agent, model and effort for the next turn")
        has_models = self.model_choice.count() > 1
        has_effort = self.effort_choice.count() > 1
        self.model_choice.setEnabled(has_models and not busy)
        self.effort_choice.setEnabled(has_effort and not busy)
        self.agent_choice.setEnabled(not (self.convs[DISPATCHER].busy if hasattr(self, "convs") else False))
        agent = self.agent_name()
        who = AGENT_LABELS[agent]
        model_word = "Claude model" if agent == DEFAULT_AGENT else f"{who} model"
        unavailable = f"Model and effort choices are not available from {who}."
        self.model_choice.setAccessibleName(model_word)
        self.effort_choice.setAccessibleName("Claude effort" if agent == DEFAULT_AGENT else f"{who} effort")
        self.model_choice.setToolTip(f"{model_word} for the next turn. Default uses {who}'s settings."
                                     if has_models else unavailable)
        self.effort_choice.setToolTip(f"Reasoning effort for the next turn. Default uses {who}'s settings."
                                      if has_effort else "No effort overrides reported for this model."
                                      if self._models else unavailable)
        if hasattr(self, "send_button"):
            self.send_button.setText("Stop" if busy else "Send")
            self.send_button.setProperty("busy", busy)

    def _on_model_choice(self) -> None:
        self._set_effort_choices(self.effort_choice.currentData())
        self._emit_turn_options()

    def _emit_turn_options(self) -> None:
        self._update_turn_options()
        self.turnOptionsChanged.emit(*self.turn_options())

    # ---------------------------------------------------------------- chips
    def set_markup(self, regions: list[str]) -> None:
        """Mark up's pill: its regions by number, in drawing order (none: no pill). Send sends them with the
        message."""
        self.markup_regions = list(regions)
        self.set_chips(self.chip_refs)

    def set_chips(self, refs: list[dict[str, Any]]) -> None:
        self.chip_refs = list(refs)
        while self.chip_layout.count():
            item = self.chip_layout.takeAt(0)
            if item.widget():
                item.widget().hide()  # out of the layout now: until it is deleted it would still paint where it was
                item.widget().deleteLater()
        self.markup_pill = None
        if self.markup_regions:
            self.markup_pill = pill = QToolButton()
            pill.setObjectName("markupPill")
            pill.setText(f"✎ {markup_label(self.markup_regions)}  ✕")
            pill.setToolTip("The regions you drew on the model, numbered in drawing order: Send sends them with your "
                            "message. ✕ leaves Mark up.")
            pill.clicked.connect(lambda _=False: self.markupRemoved.emit())
            pill.setParent(self.chips)
            pill.ensurePolished()  # its style's bold font sizes it before the layout measures it
            self.chip_layout.addWidget(pill)
            pill.show()
        for ref in refs:
            chip = QToolButton()
            chip.setObjectName("chip")
            chip.setText(f"{topology.label(ref)}  ✕")
            chip.setToolTip(json.dumps(ref, indent=1))
            chip.clicked.connect(lambda _=False, rid=ref.get("id"): self.chipRemoved.emit(rid))
            chip.setParent(self.chips)
            chip.ensurePolished()
            self.chip_layout.addWidget(chip)
            chip.show()  # a hidden widget has no size hint, and refit() below needs it
        self.chips.setVisible(bool(refs) or bool(self.markup_regions))
        self.chips.refit()

    # ----------------------------------------------------------- transcript
    def add_entry(self, role: str, text: str, conv: str | None = None, log_source: str = "agent",
                  **extra: Any) -> None:
        """Add an entry to a conversation (the shown one by default). An error also goes to the Status tab's log
        (``gusset.activity``), from ``log_source``."""
        if role == "error":
            LOG.error(log_source, text if not conv else f"{conv}: {text}")
        c = self.conversation(self.current if conv is None else conv)
        if role == "user" and not c.busy:
            c.first_tool = True
        c.entries.append({"role": role, "text": text, **extra})
        if c.id == self.current:
            self._render_timer.start()

    def show_task(self, task: dict[str, Any]) -> None:
        """A task changed: its card at the top of its conversation shows it, and its agent's part cards in
        the conversation show their latest state (a card the agent showed again moves to the end)."""
        self.tasks[task["id"]] = task
        conv = self.conversation(task["id"])
        cards = task.get("cards") or {}
        wanted = [("part", name, c.get("seq", 0)) for name, c in (cards.get("parts") or {}).items()]
        if cards.get("ready"):
            wanted.append(("ready", "", cards["ready"].get("seq", 0)))
        wanted += [("position", name, c.get("seq", 0)) for name, c in (cards.get("positions") or {}).items()]
        wanted += [("interference", key, c.get("seq", 0)) for key, c in (cards.get("interferences") or {}).items()]
        wanted += [("modify", name, c.get("seq", 0)) for name, c in (cards.get("modify") or {}).items()
                   if not c.get("by_user")]  # the user's own Modify… is their message, not a card
        for kind, name, seq in sorted(wanted, key=lambda w: w[2]):
            have = next((e for e in conv.entries if e["role"] == "card" and e["card"] == kind and e["part"] == name),
                        None)
            if have is not None and have.get("seq") == seq:
                continue
            if have is not None:
                conv.entries.remove(have)
            label = {"part": "Part card", "ready": "Ready parts", "position": "Position asked",
                     "interference": "Overlap asked", "modify": "Modify a bought part asked"}[kind]
            conv.entries.append({"role": "card", "card": kind, "part": name, "seq": seq,
                                 "text": f"{label}: {name}".rstrip(": ")})
            conv.streaming_index = None
        if task["id"] == self.current:
            self._update_header()
            self._render_timer.start()
        elif not self.current:
            self._render_timer.start()

    def _on_link(self, url) -> None:
        link = url.toString()
        if link.startswith("gusset-scratchpad:"):
            self.scratchpadRequested.emit(link.partition(":")[2])
            return
        if (target := link_target(link)) is not None:  # gusset:view/<id> (a Show me pill) in the agent's words
            self.scratchpadLinkClicked.emit(self.current, *target)
            return
        if link.startswith("gusset-tool:"):
            # The group's link and expansion state belong to its first call.
            entry = next((e for e in self.entries if e.get("tool_link") == link), None)
            if entry is not None:
                entry["expanded"] = not entry.get("expanded", False)
                self._render(follow_tail=False)
            return

        from .task_panel import handle_link

        handle_link(url, self.taskAction.emit)

    def scroll_to_task(self, task_id: str) -> None:
        """Show a task's conversation, its card at the top."""
        self.show_conversation(task_id)

    def _on_send(self) -> None:
        if self.send_button.property("busy"):
            self.stopRequested.emit()
            return
        text = self.input.toPlainText().strip()
        if not text and not self.markup_regions:
            return
        self.input.clear()
        self.sendRequested.emit(text)

    def _on_new_chat(self) -> None:
        self.convs[DISPATCHER] = Conversation(DISPATCHER)
        if self.current == DISPATCHER:
            self._render()
        self.newChatRequested.emit()

    def on_event(self, ev: AgentEvent, conv_id: str = DISPATCHER) -> None:
        c = self.conversation(conv_id)
        shown = conv_id == self.current
        if ev.kind == "message_start":
            c.streamed = False
            c.streaming_index = None
        elif ev.kind == "text_delta":
            if c.streaming_index is None:
                c.entries.append({"role": "assistant", "text": ""})
                c.streaming_index = len(c.entries) - 1
            c.entries[c.streaming_index]["text"] += ev.text
            c.streamed = True
            if shown:
                self._render_timer.start()
        elif ev.kind == "text":
            if not c.streamed:
                self.add_entry("assistant", ev.text, conv=conv_id)
            c.streaming_index = None
        elif ev.kind == "tool_use":
            args = ev.data.get("input") or {}
            brief = ", ".join(f"{k}={v!r}" for k, v in args.items() if k != "code" and v is not None)
            if "code" in args:
                brief = (brief + ", " if brief else "") + f"code=<{len(str(args['code']).splitlines())} lines>"
            name = short_tool_name(ev.text)
            self.add_entry("tool", f"{name}({brief})", conv=conv_id, tool_id=ev.data.get("id"), tool_name=name,
                           tool_link=f"gusset-tool:{next(self._tool_links)}", group_start=c.first_tool)
            c.first_tool = False
            c.streaming_index = None
        elif ev.kind == "tool_result":
            for entry in reversed(c.entries):
                if entry["role"] == "tool" and entry.get("tool_id") == ev.data.get("id"):
                    entry["result"] = "error" if ev.data.get("is_error") else "ok"
                    entry["detail"] = ev.text[:300]
                    break
            if shown:
                self._render_timer.start()
        elif ev.kind == "result":
            c.streaming_index = None
            if ev.data.get("is_error"):
                self.add_entry("error", ev.text or f"The turn ended with an error ({ev.data.get('subtype')}).",
                               conv=conv_id)
            else:
                secs = (ev.data.get("duration_ms") or 0) / 1000
                self.add_entry("info", f"done in {secs:.1f} s", conv=conv_id)
        elif ev.kind == "error":
            self.add_entry("error", ev.text, conv=conv_id)
        elif ev.kind == "init":
            tools = ev.data.get("tools") or []
            servers = {s.get("name"): s.get("status") for s in ev.data.get("mcp_servers") or []}
            if servers.get("gusset") not in (None, "connected"):
                self.add_entry("error", f"Gusset tools failed to load in Claude Code ({servers.get('gusset')}).",
                               conv=conv_id)
            elif tools:
                self.add_entry("info", f"{ev.data.get('model')} · {len(tools)} Gusset tools", conv=conv_id)
            elif agent := ev.data.get("agent"):  # Codex and Antigravity: which CLI and model this conversation runs in
                self.add_entry("info", f"{agent} · {ev.data.get('model') or 'default model'}", conv=conv_id)

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._render_timer.start()  # cards and tables reflow to the new width

    def _render(self, *, follow_tail: bool = True, force_tail: bool = False) -> None:
        from PySide6.QtGui import QFontMetrics

        self._update_review_bar()
        fm = QFontMetrics(self.transcript.font())
        width = self.transcript.viewport().width() - 24
        top = self._top_html(width)
        parts = [top] if top else []
        groups = self._tool_groups()
        for e in self.entries:
            role, text = e["role"], e["text"]
            if role == "user":
                chips = "".join(
                    f'<span style="color:{ACCENT}">[{html.escape(label)}]</span> '
                    for label in ([markup_label(e["markup"])] if e.get("markup") else [])
                    + [topology.label(r) for r in e.get("refs", [])]
                )
                who = (f'<span style="color:{MUTE}; font-size:small">{html.escape(e["from"])}</span><br>'
                       if e.get("from") else "")
                parts.append(
                    f'<table width="100%" cellpadding="7" style="background:{CHROME}; margin-top:8px"><tr><td>'
                    f"{who}{chips}{html.escape(text).replace(chr(10), '<br>')}</td></tr></table>"
                )
            elif role == "assistant":
                words = pill_links(markdown_html(text, width, fm.horizontalAdvance),  # its Show me links: pills
                                   gone=self.gone_links.get(self.current))
                parts.append(f'<div style="margin-top:6px">{words}</div>')
            elif role == "tool":
                if tools := groups.get(e["tool_link"]):
                    parts.append(self._tool_group_html(tools))
            elif role == "card":
                parts.append(self._card_html(e, width))
            elif role == "scratchpad":
                parts.append(self._scratchpad_html(e))
            elif role == "task":
                continue  # the task's card opens its conversation
            elif role == "error":
                parts.append(f'<div style="color:{ERROR}; margin-top:6px">{html.escape(text).replace(chr(10), "<br>")}</div>')
            else:
                parts.append(f'<div style="color:{MUTE}; font-size:small; margin-top:4px">{html.escape(text)}</div>')
        bar = self.transcript.verticalScrollBar()
        at_tail = force_tail or (follow_tail and bar.value() == bar.maximum())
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

    def _tool_groups(self) -> dict[str, list[dict[str, Any]]]:
        """Index each turn's calls by its first call, even with text or cards in between."""
        groups: dict[str, list[dict[str, Any]]] = {}
        tools: list[dict[str, Any]] = []
        after_user = True
        for e in self.entries:
            if e["role"] == "user":
                after_user = True  # older saved chats have only user messages to mark turn boundaries
            elif e["role"] == "tool":
                if not tools or e.get("group_start", after_user):
                    tools = groups[e["tool_link"]] = []
                tools.append(e)
                after_user = False
        return groups

    def _tool_group_html(self, tools: list[dict[str, Any]]) -> str:
        first = tools[0]
        expanded = first.get("expanded", False)
        arrow = "▾" if expanded else "▸"
        label = f"{len(tools)} tool call{'s' if len(tools) != 1 else ''}"
        failed = sum(e.get("result") == "error" for e in tools)
        errors = f' <span style="color:{ERROR}">· {failed} failed</span>' if failed else ""
        return (
            f'<p style="font-size:small; margin-top:4px; margin-bottom:4px">'
            f'<a href="{first["tool_link"]}" style="color:{ACCENT}; text-decoration:none">{arrow} {label}</a>'
            f'{errors}</p>'
            + ("".join(self._tool_html(e) for e in tools) if expanded else "")
        )

    def _tool_html(self, e: dict[str, Any]) -> str:
        result = e.get("result")
        mark, color = {"ok": ("✓", OK), "error": ("✗", ERROR)}.get(result, ("…", MUTE))
        detail = ""
        if e.get("detail"):
            preview = html.escape(e["detail"]).replace("\n", "<br>")
            detail = f'<br><span style="color:{ERROR if result == "error" else MUTE}">{preview}</span>'
        return (
            f'<p style="color:{MUTE}; font-family:monospace; font-size:small; '
            f'margin-top:4px; margin-bottom:4px; margin-left:12px">'
            f'<span style="color:{color}">{mark}</span> {html.escape(e["text"])}{detail}</p>'
        )

    def _scratchpad_html(self, e: dict[str, Any]) -> str:
        """The card the agent's latest scratchpad leaves in its conversation: a task's "Diff updated" with Show diff,
        the main agent's "Show me's updated" with Show, and its Show me's (gray when they no longer apply)."""
        what, show = ("Diff", "Show diff ›") if self.current else ("Show me's", "Show ›")
        gone = self.gone_links.get(self.current) or {}
        views = " ".join(pill_html(f"gusset:view/{v['id']}", v["label"], gone=gone.get(v["id"]))
                         for v in e.get("views") or [])
        views = f'<br>{views}' if views else ""
        if not self.has_scratchpad(self.current):  # its Show me's still show on the project, or are gray
            return (f'<div style="color:{MUTE}; font-size:small; margin-top:6px">▣ {what}: '
                    f'{html.escape(e.get("title") or "")} (released){views}</div>')
        return (f'<table width="100%" cellpadding="7" style="background:{SURFACE_ALT}; border:1px solid {BORDER};'
                f' margin-top:8px"><tr><td><b>▣ {what} updated</b><br>'
                f'<span style="color:{MUTE}">{html.escape(e.get("title") or "")}</span><br>'
                f'<a href="gusset-scratchpad:{html.escape(self.current)}" style="color:{ACCENT}; font-weight:600; '
                f'text-decoration:none">{show}</a>{views}</td></tr></table>')

    def _card_html(self, e: dict[str, Any], width: int) -> str:
        from .task_report import (
            interference_card_html,
            modify_card_html,
            part_card_html,
            position_card_html,
            ready_card_html,
        )

        task = self.tasks.get(self.current)
        if task is None or self.task_root is None:
            return ""
        cards = task.get("cards") or {}
        busy = self.conv.busy
        if e["card"] == "position":
            card = (cards.get("positions") or {}).get(e["part"])
            return position_card_html(task, card, width, buttons=self.transcript.review_buttons,
                                      busy=busy) if card else ""
        if e["card"] == "interference":
            card = (cards.get("interferences") or {}).get(e["part"])
            return interference_card_html(task, card, width, buttons=self.transcript.review_buttons,
                                          busy=busy) if card else ""
        if e["card"] == "modify":
            card = (cards.get("modify") or {}).get(e["part"])
            return modify_card_html(task, card, width, buttons=self.transcript.review_buttons,
                                    busy=busy) if card else ""
        if e["card"] == "ready":
            card = cards.get("ready")
            return ready_card_html(task, card, self.task_root / task["id"], width,
                                   buttons=self.transcript.review_buttons, busy=busy) if card else ""
        card = (cards.get("parts") or {}).get(e["part"])
        return part_card_html(task, card, self.task_root / task["id"], width,
                              buttons=self.transcript.review_buttons, busy=busy) if card else ""

    def transcript_text(self, conv_id: str | None = None) -> str:
        """A conversation's entries as text (every conversation's, the dispatcher's first, with ``"*"``)."""
        if conv_id == "*":
            return "\n".join(f"{e['role']}: {e['text']}" for c in self.convs.values() for e in c.entries)
        entries = self.conversation(self.current if conv_id is None else conv_id).entries
        return "\n".join(f"{e['role']}: {e['text']}" for e in entries)

    def saved_entries(self, conv_id: str) -> list[dict[str, Any]]:
        """A task conversation's entries as they are saved with the task (no live tool links)."""
        out = []
        for e in self.conversation(conv_id).entries:
            if e["role"] in ("user", "assistant", "tool", "error", "info", "card", "scratchpad"):
                out.append({k: v for k, v in e.items() if k not in ("expanded", "tool_link")})
        return out

    def load_entries(self, conv_id: str, entries: list[dict[str, Any]]) -> None:
        """A task's saved conversation, when it is first shown in this session."""
        c = self.conversation(conv_id)
        if c.entries:
            return
        for e in entries:
            e = dict(e)
            if e.get("role") == "tool":
                e["tool_link"] = f"gusset-tool:{next(self._tool_links)}"
            c.entries.append(e)
        if conv_id == self.current:
            self._render_timer.start()

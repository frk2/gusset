"""Native review buttons in a rich-text chat or task record."""

from PySide6.QtCore import QEvent, Qt, Signal
from PySide6.QtGui import QImage, QTextCursor
from PySide6.QtWidgets import QPushButton, QTextBrowser, QWidget


class TaskReviewBrowser(QTextBrowser):
    """Keep the report selectable and its links intact. Transparent inline images reserve space
    for real buttons, so the document still handles wrapping and scrolling the card as a unit.
    """

    reviewAction = Signal(str, str)

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self._buttons: dict[str, QPushButton] = {}
        self._positions: dict[str, QTextCursor] = {}
        self._spacer = QImage(1, 1, QImage.Format.Format_ARGB32)
        self._spacer.fill(Qt.GlobalColor.transparent)

    def review_buttons(self, task: str, actions: list[tuple[str, str]], *,
                       states: dict[str, tuple[bool, str]] | None = None) -> str:
        """Reserve space for each action, with optional (enabled, tooltip) state by action."""
        spaces = []
        for action, label in actions:
            name = f"task-button:{task}/{action}"
            button = self._buttons.get(name)
            if button is None:
                button = QPushButton(label, self.viewport(), objectName="taskReviewButton")
                button.setProperty("primary", action == "approve")
                button.setProperty("action", action)
                button.clicked.connect(lambda checked=False, a=action, t=task: self.reviewAction.emit(a, t))
                button.installEventFilter(self)
                self._buttons[name] = button
            if states and action in states:
                enabled, tooltip = states[action]
                button.setEnabled(enabled)
                button.setToolTip(tooltip)
            button.ensurePolished()
            button.adjustSize()
            spaces.append(f'<img src="{name}" width="{button.width()}" height="{button.height() + 4}">')
        return " ".join(spaces)

    def set_report_html(self, report: str) -> None:
        self._positions.clear()
        self.setHtml(report)
        if not self._buttons:
            return
        doc = self.document()
        block = doc.begin()
        while block.isValid():
            for it in block:
                fragment = it.fragment()
                fmt = fragment.charFormat()
                if fmt.isImageFormat() and (name := fmt.toImageFormat().name()) in self._buttons:
                    cursor = QTextCursor(doc)
                    cursor.setPosition(fragment.position())
                    self._positions[name] = cursor
            block = block.next()
        for name in self._buttons.keys() - self._positions.keys():
            button = self._buttons.pop(name)
            button.hide()
            button.deleteLater()
        previous = self
        for name in self._positions:
            button = self._buttons[name]
            QWidget.setTabOrder(previous, button)
            previous = button
        self._place_buttons()

    def _place_buttons(self) -> None:
        for name, cursor in self._positions.items():
            button = self._buttons[name]
            rect = self.cursorRect(cursor)
            button.move(rect.left(), rect.bottom() - button.height() - 1)
            button.show()

    def loadResource(self, type_, url):  # noqa: N802
        if url.scheme() == "task-button":
            return self._spacer
        return super().loadResource(type_, url)

    def scrollContentsBy(self, dx, dy) -> None:  # noqa: N802
        super().scrollContentsBy(dx, dy)
        self._place_buttons()

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._place_buttons()

    def eventFilter(self, watched, event) -> bool:  # noqa: N802
        if event.type() == QEvent.Type.FocusIn and isinstance(watched, QPushButton):
            bar = self.verticalScrollBar()
            if watched.y() < 0:
                bar.setValue(bar.value() + watched.y())
            elif watched.geometry().bottom() >= self.viewport().height():
                bar.setValue(bar.value() + watched.geometry().bottom() - self.viewport().height() + 1)
        return super().eventFilter(watched, event)

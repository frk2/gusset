"""Modify… on a bought component: the user chooses to have a bought part machined or turned to fit.

The process panel offers it on a bought component ("Only when no made part can do it: Modify…"). The dialog says what
it costs, asks what the maker should change and by which process, and the window sends that to a task's agent as the
user's request; the click is the user's Allow for that component in that task (``TaskManager.grant_modify``), so the
agent's ``modify_bought`` takes it (decided with Faraz on 2026-12-09, Scratchpad "Modified bought parts", Q3 A).
"""

from __future__ import annotations

import html

from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QLabel,
    QPlainTextEdit,
    QVBoxLayout,
    QWidget,
)

from .theme import MUTE, WARN

PROCESSES = (("machined", "Machined (cut, drill, tap, mill a flat)"), ("turned", "Turned (turn down, groove, bore)"))


class ModifyBoughtDialog(QDialog):
    """What the maker should do to a bought part: the request the agent turns into a modified bought part."""

    def __init__(self, component: str, label: str, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("modifyBoughtDialog")
        self.setWindowTitle("Modify a bought part")
        self.component = component
        layout = QVBoxLayout(self)
        head = QLabel(f"<b>{html.escape(component)}</b>&nbsp;&nbsp;<span style='color:{MUTE}'>"
                      f"{html.escape(label)}</span>")
        layout.addWidget(head)
        cost = QLabel(f"<span style='color:{WARN}'>This costs a purchase plus a machining job.</span> "
                      f"<span style='color:{MUTE}'>The agent changes the made parts instead whenever one can do "
                      "it; choose this only when none can.</span>")
        cost.setWordWrap(True)
        layout.addWidget(cost)
        form = QFormLayout()
        self.request = QPlainTextEdit()
        self.request.setObjectName("modifyRequest")
        self.request.setPlaceholderText("What should change? e.g. cut to 280 mm; two 5.5 mm holes through, 40 mm "
                                        "from each end")
        self.request.setFixedHeight(72)
        form.addRow("Changes", self.request)
        self.process = QComboBox()
        self.process.setObjectName("modifyProcess")
        for key, text in PROCESSES:
            self.process.addItem(text, key)
        form.addRow("Process", self.process)
        layout.addLayout(form)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        self.ok = buttons.addButton("Ask the agent", QDialogButtonBox.ButtonRole.AcceptRole)
        self.ok.setObjectName("modifyAsk")
        self.ok.setEnabled(False)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.request.textChanged.connect(lambda: self.ok.setEnabled(bool(self.text())))
        self.resize(460, self.sizeHint().height())

    def text(self) -> str:
        return " ".join(self.request.toPlainText().split())

    def process_kind(self) -> str:
        return str(self.process.currentData())

    def message(self) -> str:
        """The request as the agent's message: the user's choice, which allows it in this task."""
        how = "machined" if self.process_kind() == "machined" else "turned"
        return (f"Modify the bought part {self.component} ({how}): {self.text()}\n\n"
                f"I chose this with Modify…, so modifying {self.component} is allowed in this task. Follow the "
                "gusset:gusset-modified-bought skill: modify_bought, keeping the joints on its frames.")

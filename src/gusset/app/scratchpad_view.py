"""The scratchpad's bar (``gusset.scratchpad``): above the viewport while an agent's scratchpad is shown, whose it is,
the model the viewport shows (staged, the project, a proposal or a diff) and Hide.

The agent explains its scratchpad in its own conversation, where ``gusset:view/<id>`` and ``gusset:model/<id>``
links move the camera and switch the model.
"""

from __future__ import annotations

import html as html_lib
from typing import Any

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QHBoxLayout, QLabel, QSizePolicy, QToolButton, QWidget

from .theme import MUTE


class ScratchpadBar(QWidget):
    """Above the viewport: whose scratchpad it is, the model it shows, and Hide."""

    hideRequested = Signal()
    modelRequested = Signal(str)  # a model to show: staged, project or a proposal's id

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("scratchpadBar")
        self.label = QLabel("", objectName="scratchpadTitle")
        self.label.setTextFormat(self.label.textFormat().RichText)
        self.label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.models = QWidget()
        self._models = QHBoxLayout(self.models)
        self._models.setContentsMargins(0, 0, 0, 0)
        self._models.setSpacing(4)
        self.hide_button = QToolButton(text="Hide scratchpad ✕", objectName="scratchpadHide")
        self.hide_button.setToolTip("Back to the view you had (Esc)")
        self.hide_button.clicked.connect(self.hideRequested)
        row = QHBoxLayout(self)
        row.setContentsMargins(10, 4, 8, 4)
        row.setSpacing(8)
        tag = QLabel("Scratchpad", objectName="scratchpadTag")
        row.addWidget(tag)
        row.addWidget(self.label, 1)
        row.addWidget(self.models)
        row.addWidget(self.hide_button)

    def set_record(self, owner: str, record: dict[str, Any], model: str | None) -> None:
        """Show ``owner``'s scratchpad (the main agent's, or a task's) with ``model`` the one in the viewport."""
        who = "the main agent" if owner == "main" else f"{owner}'s agent"
        self.label.setText(f"<b>{html_lib.escape(record.get('title') or '')}</b> "
                           f'<span style="color:{MUTE}">· from {html_lib.escape(who)}</span>')
        while self._models.count():
            item = self._models.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        choices = []
        if owner != "main":
            choices.append(("staged", "Staged"))
        choices.append(("project", "Project"))
        choices += [(p["id"], f"{p['id']} · {p.get('label') or p['id']}") for p in record.get("proposals") or []]
        diff = (record.get("model") or {}).get("diff")
        if diff:
            choices.insert(0, (f"diff:{diff}", f"Diff {diff}"))
        if len(choices) < 2 and not record.get("proposals"):
            self.models.hide()
            return
        for key, text in choices:
            b = QToolButton(text=text, checkable=True, objectName="scratchpadModel")
            b.setChecked(key == model)
            b.setToolTip("Proposal: built on a scratch copy, not staged" if key not in ("staged", "project")
                         and not key.startswith("diff:") else "")
            b.clicked.connect(lambda _=False, k=key: self.modelRequested.emit(k))
            self._models.addWidget(b)
        self.models.show()

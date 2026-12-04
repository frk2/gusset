"""Controls shared by task diffs and part-version comparisons."""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QButtonGroup,
    QComboBox,
    QHBoxLayout,
    QLabel,
    QSlider,
    QToolButton,
    QWidget,
)

MODES = (("overlay", "Overlay"), ("side", "Side by side"), ("before", "Before"), ("after", "After"))
STYLE = """
QWidget#diffBar { background: $accent_tint; border-bottom: 1px solid $accent_soft; }
QWidget#diffBar QLabel { background: transparent; font-size: 12px; }
"""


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
        layout.addWidget(QLabel("Assembly"))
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
        self.exit = QToolButton(text="Exit diff", objectName="diffExit")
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
        self.exit.setText("Exit review" if additions_only else "Exit diff")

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

"""The viewer's diff mode: the bar above the viewport and the side list of versions and changes.

A part diff shows one part where the assembly puts it, the rest of the assembly see-through and not pickable,
added material in green and removed material in red, with a numbered pin on each change
(``ViewerCore.set_diff``). The bar switches between Overlay, Side by side, Before and After (Space flips
Before and After), sets how much of the assembly shows, marks up the view and exits. The side list shows the
part's versions (pick any two) and the changes with their pins.

A task's diff can show one part or the whole task (the bar's Part and Whole task): every part the task touched,
before and after, each in a dashed outline naming it, the instances the assembly added, removed or moved, the rest
of the assembly dimmed, and brief callouts numbered as in the report. Its side list shows the task's parts
(click one for its own diff); the notes are on the model.
"""

from __future__ import annotations

import html
from typing import Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QButtonGroup,
    QComboBox,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QSlider,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from ..versions import version_spec  # noqa: F401 - the window builds version diffs with it
from .theme import DISABLED, MUTE, WARN

MODES = (("overlay", "Overlay"), ("side", "Side by side"), ("before", "Before"), ("after", "After"))
STYLE = """
QWidget#diffBar { background: $accent_tint; border-bottom: 1px solid $accent_soft; }
QWidget#diffBar QLabel { background: transparent; font-size: 12px; }
QWidget#diffSide { background: $surface_alt; border-left: 1px solid $border_soft; }
QWidget#diffSide QLabel { font-size: 11px; color: $mute; }
QListWidget#diffVersions, QListWidget#diffChanges { background: $surface; border: 1px solid $border_soft; font-size: 12px; }
"""


class DiffBar(QWidget):
    """The bar above the viewport while a diff is shown."""

    modeChanged = Signal(str)
    contextChanged = Signal(float)  # how see-through the rest of the assembly is (0 solid .. 1 hidden)
    versionsPicked = Signal(int, int)  # from, to
    scopeChanged = Signal(str)  # part or task: one part of a task, or the whole task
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
        self.scope_group = QButtonGroup(self)
        self.scope_group.setExclusive(True)
        self.scope_buttons: dict[str, QToolButton] = {}
        for key, text in (("part", "Part"), ("task", "Whole task")):
            btn = QToolButton(text=text, checkable=True, objectName=f"diffScope_{key}")
            btn.clicked.connect(lambda _=False, k=key: self.scopeChanged.emit(k))
            self.scope_group.addButton(btn)
            self.scope_buttons[key] = btn
            layout.addWidget(btn)
        self.scope_buttons["part"].setToolTip("The part alone, in place")
        self.scope_buttons["task"].setToolTip("Every part the task touched and its assembly changes; the rest dimmed")
        self.from_box = QComboBox(objectName="diffFrom")
        self.to_box = QComboBox(objectName="diffTo")
        self.arrow = QLabel("→")
        for box in (self.from_box, self.to_box):
            box.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToContents)
            box.setMinimumContentsLength(9)
        for w in (self.from_box, self.arrow, self.to_box):
            layout.addWidget(w)
        self.from_box.activated.connect(self._picked)
        self.to_box.activated.connect(self._picked)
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

    def set_scope(self, scope: str | None) -> None:
        """Part or Whole task, for a task's diff; hidden for a diff between two versions. Side by side is for one
        part."""
        for key, btn in self.scope_buttons.items():
            btn.setVisible(scope is not None)
            btn.setChecked(key == scope)
        self.mode_buttons["side"].setVisible(scope != "task")

    def set_versions(self, versions: list[dict[str, Any]], a: int | None, b: int | None) -> None:
        """Version pickers (hidden for a task's diff, whose two sides are the project and the staged copy)."""
        shown = a is not None and b is not None and len(versions) > 1
        for box, pick in ((self.from_box, a), (self.to_box, b)):
            box.blockSignals(True)
            box.clear()
            for v in versions:
                box.addItem(f"v{v['v']} · {v.get('label', '')}", v["v"])
            if pick is not None:
                box.setCurrentIndex(max(0, box.findData(pick)))
            box.blockSignals(False)
            box.setVisible(shown)
        self.arrow.setVisible(shown)

    def _picked(self, *_: Any) -> None:
        a, b = self.from_box.currentData(), self.to_box.currentData()
        if a is not None and b is not None and a != b:
            self.versionsPicked.emit(int(a), int(b))


class DiffSide(QWidget):
    """Navigation beside the viewport, plus the change list for standalone version comparisons."""

    versionClicked = Signal(int)
    partClicked = Signal(str)  # a whole-task diff's part: show its own diff

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("diffSide")
        self.setFixedWidth(230)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(4)
        self.versions_label = QLabel("VERSIONS")
        layout.addWidget(self.versions_label)
        self.versions = QListWidget(objectName="diffVersions")
        self.versions.itemClicked.connect(self._clicked)
        layout.addWidget(self.versions, 2)
        self.hint = QLabel("Click a version to compare it with the one before; pick any two above.")
        self.hint.setWordWrap(True)
        layout.addWidget(self.hint)
        self.changes_label = QLabel("CHANGES")
        layout.addWidget(self.changes_label)
        self.changes = QListWidget(objectName="diffChanges")
        self.changes.setWordWrap(True)
        layout.addWidget(self.changes, 3)
        self.legend = QLabel("")
        self.legend.setWordWrap(True)
        self.legend.setTextFormat(Qt.TextFormat.RichText)
        layout.addWidget(self.legend)

    def _clicked(self, item: QListWidgetItem) -> None:
        data = item.data(Qt.ItemDataRole.UserRole)
        if isinstance(data, str):
            self.partClicked.emit(data)
        elif data is not None:
            self.versionClicked.emit(int(data))

    def set_parts(self, parts: list[dict[str, Any]]) -> None:
        """A whole-task diff: the parts the task touched in the list where a part's versions go."""
        self.versions_label.setText("PARTS")
        self.versions.clear()
        for p in parts:
            item = QListWidgetItem(p["label"])
            item.setData(Qt.ItemDataRole.UserRole, p["name"])
            item.setToolTip(f"Show {p['name']}'s own diff")
            self.versions.addItem(item)
        self.versions_label.setVisible(bool(parts))
        self.versions.setVisible(bool(parts))
        self.hint.setText("Click a part to see its own diff.")
        self.hint.setVisible(bool(parts))

    def set_versions(self, versions: list[dict[str, Any]], a: int | None, b: int | None) -> None:
        self.versions_label.setText("VERSIONS")
        self.hint.setText("Click a version to compare it with the one before; pick any two above.")
        self.versions.clear()
        for v in reversed(versions):
            mark = "  ◀ after" if v["v"] == b else ("  ◀ before" if v["v"] == a else "")
            state = {"current": " · current", "undone": " · undone"}.get(v.get("state"), "")
            item = QListWidgetItem(f"v{v['v']}  {v.get('label', '')}{state}{mark}\n{v.get('title', '')}")
            item.setData(Qt.ItemDataRole.UserRole, v["v"])
            item.setToolTip(f"{v.get('title', '')} · {str(v.get('when', ''))[:16].replace('T', ' ')}")
            if v.get("state") == "undone":
                from PySide6.QtGui import QBrush, QColor

                item.setForeground(QBrush(QColor(DISABLED)))
            self.versions.addItem(item)
        self.versions_label.setVisible(bool(versions))
        self.versions.setVisible(bool(versions))
        self.hint.setVisible(len(versions) > 1)

    def set_changes(self, groups: list[dict[str, Any]] | None, legend: str) -> None:
        self.setFixedWidth(176 if groups is None else 230)
        self.legend.setText(f'<span style="color:{MUTE}">{html.escape(legend)}</span>' if legend else "")
        self.changes_label.setVisible(groups is not None)
        self.changes.setVisible(groups is not None)
        self.changes.clear()
        if groups is None:
            return  # task notes are drawn on the model
        for g in groups:
            pin = str(g.get("pin", "?"))
            where = f"{g['part']}: " if g.get("part") else ""
            item = QListWidgetItem(f"{pin}  {where}{g.get('text', '')}")
            if pin == "?":
                from PySide6.QtGui import QBrush, QColor

                item.setForeground(QBrush(QColor(WARN)))
            self.changes.addItem(item)
        if not groups:
            self.changes.addItem(QListWidgetItem("No change in the part's shape"))


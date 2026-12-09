"""Settings → Skills: the user's own skills for Gusset's agent, and Gusset's built-in ones.

The user's skills (``skills.py``: ``<config>/skills/<name>/SKILL.md``, ``user:<name>``) are theirs in every project.
The agent adds and changes them in a task the user approves; this page lists them, shows each one's text, opens
their folder and removes one (a setting, like removing an added maker: no project change). Gusset has no manual
edits, so there is no editor here: the user asks the agent. A folder that is not loaded (a built-in skill's name,
which takes precedence, or a broken SKILL.md) is shown in the warning colour with the reason. Built-in skills are
listed read-only below the user's.
"""

from __future__ import annotations

import shutil
from collections.abc import Callable
from typing import Any

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QBrush, QColor, QDesktopServices
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSplitter,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
)

from .. import skills
from .theme import MUTE, WARN

ROLE = Qt.ItemDataRole.UserRole


class SkillSettingsDialog(QDialog):
    """Settings → Skills (see the module docstring)."""

    def __init__(self, parent=None, open_url: Callable[[QUrl], Any] | None = None):
        super().__init__(parent)
        self.setObjectName("skillSettings")
        self.setWindowTitle("Skills")
        self.resize(900, 560)
        self.open_url = open_url or QDesktopServices.openUrl
        lay = QVBoxLayout(self)
        intro = QLabel("Skills tell Gusset's agent how you like things done. Yours load in every project: ask the "
                       "agent to add or change one, and it does so in a task you approve. Gusset's built-in skills "
                       "take precedence over yours.")
        intro.setWordWrap(True)
        lay.addWidget(intro)
        split = QSplitter(Qt.Orientation.Horizontal)
        self.tree = QTreeWidget()
        self.tree.setObjectName("skillsTree")
        self.tree.setColumnCount(2)
        self.tree.setHeaderLabels(("Skill", "Description"))
        self.tree.setRootIsDecorated(False)
        self.tree.setUniformRowHeights(False)
        self.tree.setWordWrap(True)
        self.tree.header().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self.tree.header().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.tree.itemSelectionChanged.connect(self._selected)
        split.addWidget(self.tree)
        self.text = QPlainTextEdit()
        self.text.setObjectName("skillText")
        self.text.setReadOnly(True)
        self.text.setPlaceholderText("Select a skill to read it.")
        split.addWidget(self.text)
        split.setSizes([520, 380])
        lay.addWidget(split, 1)
        row = QHBoxLayout()
        self.folder = QPushButton("Open folder")
        self.folder.setObjectName("openSkillsFolder")
        self.folder.setToolTip(str(skills.user_dir()))
        self.folder.clicked.connect(self.open_folder)
        row.addWidget(self.folder)
        row.addStretch(1)
        self.remove = QPushButton("Remove")
        self.remove.setObjectName("removeSkill")
        self.remove.setEnabled(False)
        self.remove.setToolTip("Remove one of your skills from every project")
        self.remove.clicked.connect(lambda: self.remove_selected())
        row.addWidget(self.remove)
        lay.addLayout(row)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.reject)
        lay.addWidget(buttons)
        self.refresh()

    # ---------------------------------------------------------------- contents
    def refresh(self) -> None:
        self.tree.clear()
        mine = skills.user_skills()
        head = QTreeWidgetItem(self.tree, [f"Yours — {skills.user_dir()}", ""])
        self._heading(head)
        if not mine:
            empty = QTreeWidgetItem(self.tree, ["", "None yet. Ask the agent: “make a skill: always …”"])
            empty.setForeground(1, QBrush(QColor(MUTE)))
            empty.setFlags(Qt.ItemFlag.NoItemFlags)
        for s in mine:
            item = QTreeWidgetItem(self.tree, [s["name"], s["description"] if s["loaded"] else
                                               f"⚠ Not loaded: {s['why']}"])
            item.setData(0, ROLE, s)
            item.setToolTip(0, s["skill"] if s["loaded"] else s["why"])
            item.setToolTip(1, s["description"] or s.get("why", ""))
            if not s["loaded"]:
                for col in (0, 1):
                    item.setForeground(col, QBrush(QColor(WARN)))
        head = QTreeWidgetItem(self.tree, ["Built-in — read-only", ""])
        self._heading(head)
        for s in skills.builtins().values():
            item = QTreeWidgetItem(self.tree, [s["name"], s["description"]])
            item.setData(0, ROLE, s)
            item.setToolTip(0, s["skill"])
            item.setToolTip(1, s["description"])
        self.text.clear()
        self.remove.setEnabled(False)

    def _heading(self, item: QTreeWidgetItem) -> None:
        item.setFirstColumnSpanned(True)
        item.setFlags(Qt.ItemFlag.ItemIsEnabled)
        item.setForeground(0, QBrush(QColor(MUTE)))
        font = item.font(0)
        font.setBold(True)
        item.setFont(0, font)

    def selected(self) -> dict[str, Any] | None:
        items = self.tree.selectedItems()
        return items[0].data(0, ROLE) if items else None

    def select(self, name: str, builtin: bool | None = None) -> bool:
        for i in range(self.tree.topLevelItemCount()):
            item = self.tree.topLevelItem(i)
            s = item.data(0, ROLE)
            if s and s["name"] == name and (builtin is None or bool(s.get("builtin")) == builtin):
                self.tree.setCurrentItem(item)
                return True
        return False

    def _selected(self) -> None:
        s = self.selected()
        if not s:
            self.text.clear()
            self.remove.setEnabled(False)
            return
        head = f"{s['skill']}" + ("" if s.get("loaded", True) else f"  (not loaded: {s['why']})")
        self.text.setPlainText(f"{head}\n{s['path']}\n\n{s['text']}")
        self.remove.setEnabled(not s.get("builtin"))
        self.remove.setText(f"Remove {s['name']}" if not s.get("builtin") else "Remove")

    # ---------------------------------------------------------------- actions
    def open_folder(self) -> None:
        d = skills.user_dir()
        d.mkdir(parents=True, exist_ok=True)
        self.open_url(QUrl.fromLocalFile(str(d)))

    def remove_selected(self, confirm: bool = True) -> bool:
        s = self.selected()
        if not s or s.get("builtin"):
            return False
        if confirm:
            box = QMessageBox(self)
            box.setIcon(QMessageBox.Icon.Question)
            box.setWindowTitle(f"Remove {s['name']}?")
            box.setText(f"Remove your skill {s['name']}? Gusset's agent stops using it in every project.")
            yes = box.addButton("Remove", QMessageBox.ButtonRole.DestructiveRole)
            box.addButton(QMessageBox.StandardButton.Cancel)
            box.exec()
            if box.clickedButton() is not yes:
                return False
        try:
            done = skills.remove(s["name"])
        except (OSError, shutil.Error) as exc:
            QMessageBox.warning(self, "Skills", f"Could not remove {s['name']}: {exc}")
            return False
        self.refresh()
        return done

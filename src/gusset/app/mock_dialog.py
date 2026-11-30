"""Mock parts in the app: asking the agent for one, and locking one down.

``MockDialog`` (the selection bar's "Mock…") asks what goes at the selected attach points, what it
will become (a bought part, a made part of a process, or not sure) and its mass, and the window sends
that to the agent as a "Mock: ..." request with the selection: the agent designs the mock around the
attach points (``new_mock``).

``LockDownDialog`` (the process panel's "Lock down…" on a mock) replaces a mock with what was chosen:
a bought component the project has (a catalog component or an imported STEP; "Find a part…" opens the
Components panel to get one), each mock attach point mapped to one of its frames and its size compared
with the mock's (``lock_mock``: one undoable step), or a made part of a process, which the agent rebuilds
through the process's builder with a maker it compares.
"""

from __future__ import annotations

import html
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QButtonGroup,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QRadioButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ..assembly.bom import PROCESS_NAMES
from .panels import MUTE

BECOMES = (("bought", "Bought part"), ("made", "Made part"), ("either", "Not sure"))


def _size_text(size: list[float] | None) -> str:
    return " × ".join(f"{v:.0f}" for v in size) + " mm" if size else "–"


class MockDialog(QDialog):
    """What goes at the selected attach points: the request the agent designs a mock part from."""

    def __init__(self, refs: list[dict[str, Any]], labels: list[str], text: str = "",
                 parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("mockDialog")
        self.setWindowTitle("Mock part")
        self.refs = list(refs)
        layout = QVBoxLayout(self)
        where = ", ".join(labels[:3]) + (" …" if len(labels) > 3 else "")
        title = QLabel(f"<b>Mock part at {html.escape(where)}</b>")
        title.setTextFormat(Qt.TextFormat.RichText)
        layout.addWidget(title)
        note = QLabel("A stand-in for a part whose vendor or maker is not chosen yet. The agent designs it "
                      "around these attach points; lock it down later.")
        note.setWordWrap(True)
        note.setStyleSheet(f"color:{MUTE}")
        layout.addWidget(note)
        form = QFormLayout()
        self.what = QPlainTextEdit(text)
        self.what.setObjectName("mockWhat")
        self.what.setPlaceholderText("Gear pump driven through the coupler, about 40 × 40 × 60 mm, two M4 feet")
        self.what.setFixedHeight(72)
        form.addRow("What goes here?", self.what)
        row = QHBoxLayout()
        self.becomes = QButtonGroup(self)
        self.buttons: dict[str, QRadioButton] = {}
        for key, label in BECOMES:
            b = QRadioButton(label)
            b.setObjectName(f"mockBecomes_{key}")
            self.becomes.addButton(b)
            self.buttons[key] = b
            row.addWidget(b)
            if key == "made":  # its process, right beside it
                self.process = QComboBox()
                self.process.setObjectName("mockProcess")
                for kind, name in PROCESS_NAMES.items():
                    self.process.addItem(name, kind)
                row.addWidget(self.process)
        row.addStretch(1)
        self.buttons["bought"].setChecked(True)
        self.becomes.buttonToggled.connect(lambda *_: self.process.setEnabled(self.buttons["made"].isChecked()))
        self.process.setEnabled(False)
        box = QWidget()
        box.setLayout(row)
        form.addRow("Becomes", box)
        attach = QLabel("<br>".join(html.escape(t) + (" · <i>places it</i>" if i == 0 else "")
                                    for i, t in enumerate(labels)))
        attach.setTextFormat(Qt.TextFormat.RichText)
        form.addRow("Attach points", attach)
        self.mass = QDoubleSpinBox()
        self.mass.setObjectName("mockMass")
        self.mass.setRange(0.0, 1000.0)
        self.mass.setDecimals(3)
        self.mass.setSuffix(" kg")
        self.mass.setSpecialValueText("not known")
        form.addRow("Mass", self.mass)
        layout.addLayout(form)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        self.ask = buttons.addButton("Ask agent to design", QDialogButtonBox.ButtonRole.AcceptRole)
        self.ask.setObjectName("mockAsk")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.resize(520, self.sizeHint().height())

    def values(self) -> dict[str, Any]:
        becomes = next(k for k, b in self.buttons.items() if b.isChecked())
        if becomes == "made":
            becomes = self.process.currentData()
        return {"what": self.what.toPlainText().strip(), "becomes": becomes,
                "mass": round(self.mass.value(), 3) or None}

    def message(self) -> str:
        """The request the agent gets (after "Mock: "), with the selection as its attach points."""
        v = self.values()
        becomes = {"bought": "a bought part", "either": "not decided (bought or made)"}.get(
            v["becomes"], f"a made {PROCESS_NAMES.get(v['becomes'], v['becomes'])} part")
        what = v["what"] or "a mock part attached at the selection"
        bits = [what if what.endswith((".", "!", "?")) else what + ".", f"Becomes: {becomes}."]
        if v["mass"]:
            bits.append(f"Mass about {v['mass']:g} kg.")
        bits.append(f"Attach points: the {len(self.refs)} selected item(s); the first places it.")
        return " ".join(bits)


class LockDownDialog(QDialog):
    """Lock a mock down: to a bought component (frames mapped, size compared) or to a made part (the
    agent rebuilds it)."""

    def __init__(self, service, part: str, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("lockDownDialog")
        self.setWindowTitle(f"Lock down · {part}")
        self.service = service
        self.part = part
        item = service.results.get(part) or {}
        self.prov = item.get("provenance") or {}
        self.mock_frames = sorted(item.get("frames") or {})
        self.mock_size = ((item.get("metrics") or {}).get("bbox") or {}).get("size")
        self.choice: str | None = None  # "bought" (lock_mock args in .lock_args) or "made" (.made_process)
        self.rows: list[dict[str, Any]] = []
        layout = QVBoxLayout(self)
        head = QLabel(f"<b>{html.escape(part)}</b> · {html.escape(self.prov.get('description') or '')}<br>"
                      f'<span style="color:{MUTE}">mock · {_size_text(self.mock_size)} · attach points '
                      f'{html.escape(", ".join(self.mock_frames))}</span>')
        head.setTextFormat(Qt.TextFormat.RichText)
        head.setWordWrap(True)
        layout.addWidget(head)
        row = QHBoxLayout()
        self.to_bought = QRadioButton("Bought component")
        self.to_bought.setObjectName("lockBought")
        self.to_made = QRadioButton("Made part")
        self.to_made.setObjectName("lockMade")
        row.addWidget(self.to_bought)
        row.addWidget(self.to_made)
        row.addStretch(1)
        layout.addLayout(row)

        # bought: the project's components, their size against the mock's, and the frame map
        self.bought_box = QWidget()
        bl = QVBoxLayout(self.bought_box)
        bl.setContentsMargins(0, 0, 0, 0)
        self.table = QTableWidget(0, 3)
        self.table.setObjectName("lockCandidates")
        self.table.setHorizontalHeaderLabels(["Component", "Size (mm)", "vs mock"])
        self.table.verticalHeader().hide()
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.table.itemSelectionChanged.connect(self._on_candidate)
        bl.addWidget(self.table)
        self.find = QPushButton("Find a part…")
        self.find.setObjectName("lockFind")
        self.find.setToolTip("Open Components: search the catalog, import a STEP or open a vendor; the part then "
                             "appears here")
        bl.addWidget(self.find, 0, Qt.AlignmentFlag.AlignLeft)
        self.map_form = QFormLayout()
        self.map: dict[str, QComboBox] = {}
        for f in self.mock_frames:
            combo = QComboBox()
            combo.setObjectName(f"lockMap_{f}")
            self.map[f] = combo
            combo.currentIndexChanged.connect(self._mode)
            self.map_form.addRow(f"{f} →", combo)
        bl.addLayout(self.map_form)
        layout.addWidget(self.bought_box)

        # made: the process; the agent compares makers and rebuilds it through the builder
        self.made_box = QWidget()
        ml = QFormLayout(self.made_box)
        ml.setContentsMargins(0, 0, 0, 0)
        self.process = QComboBox()
        self.process.setObjectName("lockProcess")
        for kind, name in PROCESS_NAMES.items():
            self.process.addItem(name, kind)
        becomes = self.prov.get("becomes")
        if becomes in PROCESS_NAMES:
            self.process.setCurrentIndex(list(PROCESS_NAMES).index(becomes))
        ml.addRow("Process", self.process)
        hint = QLabel("The agent compares the makers for it, rebuilds the part with the process's builder and keeps "
                      "its attach points, so its joints still hold. You choose the maker.")
        hint.setWordWrap(True)
        hint.setStyleSheet(f"color:{MUTE}")
        ml.addRow(hint)
        layout.addWidget(self.made_box)

        self.status = QLabel()
        self.status.setObjectName("lockStatus")
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        self.go = buttons.addButton("Lock down", QDialogButtonBox.ButtonRole.AcceptRole)
        self.go.setObjectName("lockGo")
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.to_bought.toggled.connect(self._mode)
        if becomes in PROCESS_NAMES:
            self.to_made.setChecked(True)
        else:
            self.to_bought.setChecked(True)
        self.refresh()
        self._mode()
        self.resize(560, 440)

    # ------------------------------------------------------------- candidates
    def candidates(self) -> list[dict[str, Any]]:
        """The project's bought components that built, with their frames and size."""
        out = []
        for c in self.service.project.components:
            item = self.service.results.get(c.name) or {}
            if not item.get("ok"):
                continue
            size = ((item.get("metrics") or {}).get("bbox") or {}).get("size")
            out.append({"name": c.name, "frames": sorted(item.get("frames") or {}), "size": size,
                        "description": (item.get("provenance") or {}).get("description", "")})
        return out

    def refresh(self, select: str | None = None) -> None:
        current = select or self.selected()
        self.rows = self.candidates()
        self.table.setRowCount(len(self.rows))
        for r, c in enumerate(self.rows):
            name = QTableWidgetItem(c["name"])
            name.setToolTip(c["description"])
            self.table.setItem(r, 0, name)
            self.table.setItem(r, 1, QTableWidgetItem(_size_text(c["size"]).replace(" mm", "")))
            self.table.setItem(r, 2, QTableWidgetItem(self._against(c["size"])))
            if c["name"] == current:
                self.table.selectRow(r)
        if not self.rows:
            self.status.setText("No bought component yet: Find a part… to search the catalog or import its STEP.")
        self._on_candidate()

    def _against(self, size: list[float] | None) -> str:
        """The component's size against the mock's: the largest difference, side by side in size order."""
        if not size or not self.mock_size:
            return "–"
        d = [round(b - a, 1) for a, b in zip(sorted(self.mock_size), sorted(size), strict=True)]
        worst = max(d, key=abs)
        return "same size" if abs(worst) < 0.05 else f"{worst:+g} mm"

    def selected(self) -> str | None:
        rows = self.table.selectionModel().selectedRows() if self.table.selectionModel() else []
        return self.rows[rows[0].row()]["name"] if rows and rows[0].row() < len(self.rows) else None

    def select(self, name: str) -> None:
        for r, c in enumerate(self.rows):
            if c["name"] == name:
                self.table.selectRow(r)

    def _on_candidate(self) -> None:
        name = self.selected()
        frames = next((c["frames"] for c in self.rows if c["name"] == name), [])
        for f, combo in self.map.items():
            combo.clear()
            combo.addItem("choose a frame…", None)
            for fr in frames:
                combo.addItem(fr, fr)
            if f in frames:
                combo.setCurrentIndex(frames.index(f) + 1)
        self._mode()

    def _mode(self) -> None:
        bought = self.to_bought.isChecked()
        self.bought_box.setVisible(bought)
        self.made_box.setVisible(not bought)
        if bought:
            ready = self.selected() is not None and all(c.currentData() for c in self.map.values())
            self.go.setText("Lock down")
            self.go.setEnabled(ready)
            if self.rows:
                self.status.setText("" if ready else "Choose the component and the frame that takes each attach point.")
        else:
            self.go.setText("Ask agent to make it")
            self.go.setEnabled(True)
            self.status.setText("")

    def frame_map(self) -> dict[str, str]:
        return {f: c.currentData() for f, c in self.map.items() if c.currentData()}

    def _accept(self) -> None:
        if self.to_bought.isChecked():
            self.choice = "bought"
            self.lock_args = {"part": self.part, "component": self.selected(), "frame_map": self.frame_map()}
        else:
            self.choice = "made"
            self.made_process = self.process.currentData()
        self.accept()

    def made_message(self) -> str:
        process = PROCESS_NAMES.get(self.made_process, self.made_process)
        return (f"Lock down the mock {self.part} as a made {process} part: compare the makers for it "
                f"(compare_makers with the process and a material), tell me which you recommend and why, then "
                f"rewrite parts/{self.part}.py as made(by=..., process=...) with the {process} builder, keeping "
                f"its FRAMES ({', '.join(self.mock_frames)}) so its joints still hold, and fix its DFM.")

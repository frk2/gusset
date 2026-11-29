"""Main window, layout A: model tree left, viewport centre with the process/DFM
panel under it, agent panel docked right."""

from __future__ import annotations

import tomllib
from pathlib import Path
from typing import Any

from PySide6.QtCore import QSettings, Qt
from PySide6.QtGui import QAction, QActionGroup, QKeySequence
from PySide6.QtWidgets import (
    QDockWidget,
    QFileDialog,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QMainWindow,
    QMessageBox,
    QSplitter,
    QToolBar,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from ..agent.prompt import compose_message
from ..project import PROJECT_FILE
from .agent_panel import AgentPanel
from .agent_session import AgentSession
from .controller import AppController
from .panels import DfmPanel, ModelTree
from .scene import flat_variant
from .viewer import OCCViewerWidget

STYLE = """
QMainWindow, QWidget { background: #f6f5f2; color: #1d1f24; font-size: 13px; }
QToolBar { background: #efede8; border: 0; border-bottom: 1px solid #d8d5cd; spacing: 4px; padding: 3px; }
QToolButton { border: 1px solid transparent; border-radius: 5px; padding: 3px 8px; background: transparent; }
QToolButton:hover { border-color: #d8d5cd; background: #ffffff; }
QToolButton:checked { border-color: #2f6fde; color: #2f6fde; background: #ffffff; }
QDockWidget::title { background: #efede8; padding: 5px 8px; border-bottom: 1px solid #d8d5cd;
                     font-size: 11px; color: #6b6860; text-transform: uppercase; }
QTreeWidget#modelTree { background: #faf9f6; border: 0; }
QTreeWidget#modelTree::item:selected { background: #e6eefc; color: #1d1f24; }
QWidget#processPanel { background: #ffffff; border-top: 1px solid #d8d5cd; }
QWidget#processPanel QLabel { background: #ffffff; }
QTreeWidget#dfmFindings { background: #ffffff; border: 1px solid #e6e3dc; font-size: 12px; }
QTreeWidget#dfmFindings::item { padding: 2px 0; }
QTreeWidget#dfmFindings::item:selected { background: #e6eefc; color: #1d1f24; }
QHeaderView::section { background: #f6f5f2; border: 0; border-bottom: 1px solid #e6e3dc; padding: 2px 6px;
                       font-size: 11px; color: #6b6860; }
QWidget#agentPanel { background: #fbfcff; }
QTextBrowser#transcript { background: #fbfcff; border: 0; }
QFrame#inputBox { background: #ffffff; border: 1px solid #2f6fde; border-radius: 8px; }
QPlainTextEdit#agentInput { background: #ffffff; border: 0; }
QToolButton#chip { border: 1px solid #2f6fde; color: #2f6fde; background: #eef3fd; border-radius: 9px;
                   padding: 1px 8px; font-size: 11px; }
QPushButton#sendButton { border: 1px solid #2f6fde; color: #2f6fde; background: #fff; border-radius: 6px;
                         padding: 3px 14px; font-weight: 600; }
QWidget#viewBar { background: #faf9f6; border-bottom: 1px solid #d8d5cd; }
QWidget#viewBar QToolButton { font-size: 11px; padding: 1px 7px; border: 1px solid #d8d5cd; background: #fff; }
QWidget#viewBar QToolButton:checked { border-color: #2f6fde; color: #2f6fde; }
QStatusBar { background: #efede8; color: #6b6860; }
QSplitter::handle { background: #d8d5cd; }
"""


class MainWindow(QMainWindow):
    def __init__(self, controller: AppController | None = None):
        super().__init__()
        self.setWindowTitle("Gusset")
        self.setStyleSheet(STYLE)
        self.resize(1480, 900)
        self.controller = controller or AppController(self)
        self.session = AgentSession(self)
        self.items: dict[str, dict[str, Any]] = {}
        self.scene_items: list = []
        self.flat_view: set[str] = set()
        self.last_highlight: dict[str, Any] | None = None
        self._first_load = True

        # viewport + view bar
        self.viewer = OCCViewerWidget()
        self.controller.viewer = self.viewer
        self.view_bar = self._build_view_bar()
        viewport = QWidget()
        vlayout = QVBoxLayout(viewport)
        vlayout.setContentsMargins(0, 0, 0, 0)
        vlayout.setSpacing(0)
        vlayout.addWidget(self.view_bar)
        vlayout.addWidget(self.viewer, 1)

        self.process_panel = DfmPanel()
        self.center = QSplitter(Qt.Orientation.Vertical)
        self.center.addWidget(viewport)
        self.center.addWidget(self.process_panel)
        self.center.setStretchFactor(0, 5)
        self.center.setStretchFactor(1, 2)
        self.center.setSizes([620, 250])
        self.setCentralWidget(self.center)

        self.tree = ModelTree()
        self.tree_dock = self._dock("Model", self.tree, Qt.DockWidgetArea.LeftDockWidgetArea, 260)
        self.agent = AgentPanel()
        self.agent_dock = self._dock("Agent", self.agent, Qt.DockWidgetArea.RightDockWidgetArea, 380)
        self.resizeDocks([self.tree_dock, self.agent_dock], [260, 380], Qt.Orientation.Horizontal)

        self._build_toolbar()
        self.kernel_label = QLabel("")
        self.gl_label = QLabel("")
        self.statusBar().addPermanentWidget(self.kernel_label)
        self.statusBar().addPermanentWidget(self.gl_label)

        # wiring
        c = self.controller
        c.projectOpened.connect(self._on_project_opened)
        c.resultsReady.connect(self._on_results)
        c.busyChanged.connect(self._on_busy)
        c.errorRaised.connect(self._on_error)
        c.selectionChanged.connect(self.agent.set_chips)
        c.selectionChanged.connect(self._on_selection_changed)
        c.toolCalled.connect(lambda tool: self.statusBar().showMessage(f"agent: {tool}", 4000))
        self.viewer.selectionChanged.connect(c.set_selection)
        self.viewer.ready.connect(self._on_viewer_ready)
        self.tree.itemActivated_.connect(self._on_tree_activated)
        self.process_panel.findingActivated.connect(self.show_finding)
        self.agent.sendRequested.connect(self.send_message)
        self.agent.stopRequested.connect(self.session.stop)
        self.agent.newChatRequested.connect(self.session.reset)
        self.agent.chipRemoved.connect(c.remove_from_selection)
        self.session.event.connect(self.agent.on_event)
        self.session.busyChanged.connect(self.agent.set_busy)
        self.session.statusChanged.connect(lambda s: self.agent.set_status(s.ok, s.message))
        self.session.control_env = c.control.env()
        self.session.refresh_status()

    # --------------------------------------------------------------- building
    def _dock(self, title: str, widget: QWidget, area, width: int) -> QDockWidget:
        dock = QDockWidget(title, self)
        dock.setObjectName(f"dock_{title.lower()}")
        dock.setWidget(widget)
        dock.setFeatures(QDockWidget.DockWidgetFeature.DockWidgetMovable)
        dock.setMinimumWidth(width - 60)
        self.addDockWidget(area, dock)
        return dock

    def _build_toolbar(self) -> None:
        bar = QToolBar("Main")
        bar.setObjectName("mainToolbar")
        bar.setMovable(False)
        self.addToolBar(bar)
        title = QLabel("  <b>GUSSET</b>  ")
        bar.addWidget(title)
        self.project_label = QLabel("")
        bar.addWidget(self.project_label)
        bar.addSeparator()
        self.act_open = QAction("Open…", self, shortcut=QKeySequence.StandardKey.Open, triggered=self.choose_project)
        self.act_new = QAction("New project…", self, triggered=self.new_project)
        self.act_regen = QAction("Regenerate", self, shortcut=QKeySequence("Ctrl+R"), triggered=lambda: self.controller.regen_async())
        for act in (self.act_open, self.act_new, self.act_regen):
            bar.addAction(act)
        file_menu = self.menuBar().addMenu("&File")
        file_menu.addAction(self.act_new)
        file_menu.addAction(self.act_open)
        file_menu.addAction(self.act_regen)
        file_menu.addSeparator()
        file_menu.addAction(QAction("Quit", self, shortcut=QKeySequence.StandardKey.Quit, triggered=self.close))

    def _build_view_bar(self) -> QWidget:
        bar = QWidget()
        bar.setObjectName("viewBar")
        layout = QHBoxLayout(bar)
        layout.setContentsMargins(8, 4, 8, 4)
        layout.setSpacing(4)
        self.filter_buttons: dict[str, QToolButton] = {}
        for kind, label in (("body", "Bodies"), ("face", "Faces"), ("edge", "Edges")):
            btn = QToolButton(text=label, checkable=True)
            btn.setObjectName(f"filter_{kind}")
            btn.setChecked(self.viewer.core.filters[kind] if self.viewer.core else kind != "edge")
            btn.toggled.connect(lambda on, k=kind: self.viewer.set_filter(k, on))
            layout.addWidget(btn)
            self.filter_buttons[kind] = btn
        self.selection_label = QLabel("")
        self.selection_label.setStyleSheet("color:#6b6860; font-size:11px; padding-left:8px")
        self.selection_label.setMinimumWidth(self.selection_label.fontMetrics().horizontalAdvance("99 selected") + 16)
        layout.addWidget(self.selection_label)
        clear = QToolButton(text="Clear")
        clear.clicked.connect(self.viewer.clear_selection)
        clear.clicked.connect(self.viewer.clear_highlight)
        layout.addWidget(clear)
        layout.addSpacing(10)
        self.flat_button = QToolButton(text="Flat pattern", checkable=True)
        self.flat_button.setObjectName("flat_toggle")
        self.flat_button.setToolTip("Show the selected sheet metal part as its flat blank with bend lines")
        self.flat_button.setEnabled(False)
        self.flat_button.toggled.connect(self.set_flat_view)
        layout.addWidget(self.flat_button)
        layout.addStretch(1)
        group = QActionGroup(self)
        for name in ("fit", "iso", "front", "top", "right"):
            btn = QToolButton(text=name.capitalize() if name != "iso" else "ISO")
            btn.setObjectName(f"view_{name}")
            if name == "fit":
                btn.clicked.connect(lambda: self.viewer.core and self.viewer.core.fit())
            else:
                btn.clicked.connect(lambda _=False, n=name: self.viewer.core and self.viewer.core.set_view(n))
            layout.addWidget(btn)
        del group
        return bar

    # ---------------------------------------------------------------- project
    def open_project(self, root: str | Path) -> None:
        root = Path(root)
        self._first_load = True
        self.controller.open_project(root)
        QSettings("Gusset", "Gusset").setValue("last_project", str(root.resolve()))

    def choose_project(self) -> None:
        path = QFileDialog.getExistingDirectory(self, "Open Gusset project")
        if path:
            if not (Path(path) / PROJECT_FILE).is_file():
                QMessageBox.warning(self, "Gusset", f"{path} has no {PROJECT_FILE}.")
                return
            self.open_project(path)

    def new_project(self) -> None:
        path = QFileDialog.getExistingDirectory(self, "Choose an empty folder for the new project")
        if not path:
            return
        name, ok = QInputDialog.getText(self, "New project", "Project name:", text=Path(path).name)
        if not ok or not name.strip():
            return
        root = Path(path)
        if (root / PROJECT_FILE).exists():
            QMessageBox.warning(self, "Gusset", f"{path} already has a {PROJECT_FILE}.")
            return
        safe = name.replace('"', "'").strip()
        (root / PROJECT_FILE).write_text(f'[project]\nname = "{safe}"\nunits = "mm"\n', encoding="utf-8")
        tomllib.loads((root / PROJECT_FILE).read_text(encoding="utf-8"))
        (root / "parts").mkdir(exist_ok=True)
        (root / "components").mkdir(exist_ok=True)
        self.open_project(root)

    def _on_project_opened(self, service) -> None:
        self.project_label.setText(f"{service.project.name}  ·  {service.root}")
        self.setWindowTitle(f"Gusset — {service.project.name}")
        self.session.project_root = service.root
        self.session.reset()
        self.tree.set_items([])
        self.flat_view.clear()
        self.process_panel.show_item(None)

    def _on_results(self, event: dict[str, Any]) -> None:
        old = set(self.items)
        self.items = {i["name"]: i for i in event["items"]}
        self.tree.set_items(event["items"])
        new = set(self.items)
        self.scene_items = event["scene"]
        self.flat_view &= {n for n, i in self.items.items() if i.get("flat")}
        self._display(fit=self._first_load or bool(new - old))
        self._first_load = False
        errors = [i for i in event["items"] if not i.get("ok")]
        changed = event.get("changed") or []
        current = self.process_panel.property("item")
        focus = changed[0] if len(changed) == 1 else current
        if focus in self.items:
            self._show_item(focus)
        msg = f"Built {len(changed)} item(s) in {event.get('seconds', 0):.1f} s"
        if errors:
            msg += f" · {len(errors)} with errors"
        self.statusBar().showMessage(msg, 8000)

    def _on_busy(self, busy: bool, message: str) -> None:
        self.kernel_label.setText(message if busy else "kernel ready")

    def _on_error(self, message: str) -> None:
        self.statusBar().showMessage(message.splitlines()[0], 15000)
        self.agent.add_entry("error", message)

    def _on_viewer_ready(self) -> None:
        info = self.viewer.core.gl_info() if self.viewer.core else {}
        self.gl_label.setText(f"  {info.get('GLdevice', 'OpenGL')} · GL {info.get('GLversion', '?').split(' ')[0]}  ")
        self.gl_info = info

    def _on_tree_activated(self, name: str) -> None:
        self._show_item(name)
        self.viewer.select_body(name)

    def _on_selection_changed(self, refs: list[dict[str, Any]]) -> None:
        n = len(refs)
        self.selection_label.setText(f"{n} selected" if n else "")
        if refs:
            name = refs[-1]["component"]
            self._show_item(name)
            self.tree.select_name(name)

    def _show_item(self, name: str) -> None:
        self.process_panel.setProperty("item", name)
        item = self.items.get(name)
        self.process_panel.show_item(item)
        has_flat = bool(item and item.get("ok") and item.get("flat"))
        self.flat_button.blockSignals(True)
        self.flat_button.setEnabled(has_flat)
        self.flat_button.setChecked(name in self.flat_view)
        self.flat_button.blockSignals(False)

    # ----------------------------------------------------------- DFM / views
    def _display(self, fit: bool = False) -> None:
        items = [flat_variant(i, self.items[i.name]) if i.name in self.flat_view else i for i in self.scene_items]
        self.viewer.set_items(items, fit=fit)
        self.last_highlight = None

    def set_flat_view(self, on: bool, name: str | None = None) -> None:
        """Show (or fold back) a sheet metal part's flat pattern in the viewport."""
        name = name or self.process_panel.property("item")
        item = self.items.get(name or "")
        if not item or not item.get("flat"):
            return
        if on:
            self.flat_view.add(name)
        else:
            self.flat_view.discard(name)
        self._display(fit=not on)
        if on and self.viewer.core is not None:
            self.viewer.core.fit_to([name])
        self._show_item(name)
        if on:
            flat = item["flat"]
            w, h = flat.get("size", [0, 0])
            self.statusBar().showMessage(f"{name}: flat pattern {w:g} × {h:g} mm, {flat.get('bends', 0)} bend(s) "
                                         "(dashed lines are bend centre lines)", 8000)

    def show_finding(self, finding: dict[str, Any]) -> int:
        """Highlight a DFM finding's faces and edges in the viewer."""
        refs = finding.get("refs") or []
        parts = sorted({r["component"] for r in refs})
        if any(p in self.flat_view for p in parts):
            self.flat_view -= set(parts)
            self._display()
            if parts:
                self._show_item(parts[0])
        if refs:
            self.viewer.clear_selection()  # the selection colour would hide the highlight
        shown = self.viewer.highlight(refs, finding.get("severity", "error"))
        self.last_highlight = finding
        rule = finding.get("rule", "")
        if shown:
            self.statusBar().showMessage(f"{rule}: {shown} face(s)/edge(s) highlighted", 8000)
        else:
            self.statusBar().showMessage(f"{rule}: applies to the whole part (nothing to highlight)", 8000)
        return shown

    # ------------------------------------------------------------------ agent
    def send_message(self, text: str) -> None:
        refs = list(self.controller.selection)
        self.agent.add_entry("user", text, refs=refs)
        self.session.send(compose_message(text, refs))

    def closeEvent(self, event) -> None:  # noqa: N802
        self.session.stop()
        self.viewer.release()
        self.controller.shutdown()
        super().closeEvent(event)

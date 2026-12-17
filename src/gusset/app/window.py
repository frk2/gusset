"""Main window, layout A: model tree left, viewport centre with the process/DFM
panel under it, agent panel docked right."""

from __future__ import annotations

import re
import tomllib
from collections.abc import Callable
from html import escape as html_escape
from pathlib import Path
from typing import Any

from PySide6.QtCore import QEvent, QSize, Qt, QTimer
from PySide6.QtGui import QAction, QActionGroup, QCursor, QKeySequence
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDockWidget,
    QFileDialog,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QMainWindow,
    QMenu,
    QMessageBox,
    QSizePolicy,
    QSplitter,
    QTabBar,
    QTabWidget,
    QToolBar,
    QToolButton,
    QVBoxLayout,
    QWidget,
    QWidgetAction,
)

from .. import runtime, vendors
from ..agent.backends import backend, split_session
from ..agent.backends import label as agent_label
from ..agent.cli import quick_effort
from ..agent.prompt import (
    ADD_MAKER_PREFIX,
    compose_add_maker,
    compose_dispatch,
    compose_feedback,
    compose_message,
    compose_rebuild,
    compose_shortcut,
    compose_step_import,
    compose_task_message,
    compose_task_start,
    task_note,
)
from ..assembly import joins
from ..assembly.holds import not_grounded_text
from ..assembly.references import BUILTIN
from ..assembly.suggest import suggest
from ..history import HistoryError
from ..project import PROJECT_FILE, shared_cache_dir
from ..scratchpad import MAIN as SCRATCH_MAIN
from ..tasks import OPEN, TASKS_DIR, TaskError
from ..vendors.base import VendorError
from ..versions import version_spec
from . import motion, visibility
from .agent_panel import AgentPanel
from .agent_session import AgentChecker, AgentSession
from .annotation_keys import REFERENCE_KIND, REFERENCE_KINDS, related_keys
from .assembly_panels import Animator, AssemblyPanel, JointsPanel, MateBar, pairs_text
from .bridge_panels import SelectionBar
from .components_panel import ComponentsPanel, DropZone, ImportDialog
from .controller import AppController
from .diff_view import STYLE as DIFF_STYLE
from .diff_view import DiffBar, DiffBubble, DiffList
from .icons import action_icon, brand_icon
from .panels import DfmPanel, ModelTree, provenance_detail
from .part_drag import PartDrag
from .scene import flat_variant, loose_names
from .settings import (
    SETTING_AGENT,
    SETTING_QUICK,
    SETTING_READY,
    agent_option_keys,
    app_settings,
    saved_agent,
    saved_agent_options,
)
from .task_panel import TasksPanel, task_parts
from .theme import CURRENT, ERROR, MUTE, ON_ACCENT, SETTING_DARK, Theme, desktop_text_size, qss
from .turns import next_turn
from .viewport import MARKS, OCCViewerWidget

STYLE_TEMPLATE = """
QMainWindow, QWidget { background: $window; color: $text; font-size: 13px; }
QWidget[smallText="true"], QLabel#selectionHint, QWidget#viewBar QLabel, QToolButton#showMe { font-size: 11px; }
QLabel#statusBadge { font-size: 10px; }
QToolBar { background: $chrome; border: 0; border-bottom: 1px solid $border; spacing: 3px; padding: 5px; }
QToolBar QWidget#brandLockup, QToolBar QLabel { background: transparent; }
QToolBar QLabel#brand { color: $brand; letter-spacing: 1px; font-weight: 700; }
QToolBar::separator { width: 1px; margin: 4px 6px; background: $border; }
QToolBar QToolButton#qt_toolbar_ext_button { padding: 0; }
QToolBar QToolButton:disabled { color: $disabled; }
QToolButton { border: 1px solid transparent; border-radius: ${radius}px; padding: 3px 8px; background: transparent; }
QToolButton:hover { border-color: $border; background: $surface; }
QToolButton:checked { border-color: $accent; color: $accent; background: $surface; }
QDockWidget::title { background: $chrome; padding: 5px 8px; border-bottom: 1px solid $border;
                     font-size: 11px; color: $mute; text-transform: uppercase; }
QTreeWidget#modelTree { background: $surface_alt; border: 0; selection-background-color: transparent; outline: 0; }
QTreeWidget#modelTree QLabel { background: transparent; }
QWidget#processPanel { background: $surface; border-top: 1px solid $border; }
QWidget#processPanel QLabel { background: $surface; }
QTreeWidget#dfmFindings { background: $surface; border: 1px solid $border_soft; font-size: 12px; }
QTreeWidget#dfmFindings::item { padding: 2px 0; }
QTreeWidget#dfmFindings::item:selected { background: $accent_soft; color: $text; }
QHeaderView::section { background: $window; border: 0; border-bottom: 1px solid $border_soft; padding: 2px 6px;
                       font-size: 11px; color: $mute; }
QWidget#agentPanel { background: $agent_bg; }
QTextBrowser#transcript { background: $agent_bg; border: 0; }
QFrame#inputBox { background: $surface; border: 1px solid $accent; border-radius: 8px; }
QPlainTextEdit#agentInput { background: $surface; border: 0; }
QLabel#agentOptionLabel { background: transparent; color: $mute; font-size: 11px; }
QToolButton#agentModelButton { background: transparent; border: 0; color: $mute; font-size: 11px; padding: 3px 4px; }
QToolButton#agentModelButton:hover, QToolButton#agentModelButton:checked { color: $accent; }
QFrame#inputBox QComboBox:disabled { color: $disabled; }
QToolButton#chip { border: 1px solid $accent; color: $accent; background: $accent_tint; border-radius: 9px;
                   padding: 1px 8px; font-size: 11px; }
QToolButton#markupPill { border: 1px solid $accent; color: $on_accent; background: $accent; border-radius: 9px;
                         padding: 1px 8px; font-size: 11px; font-weight: 600; }
QPushButton#sendButton { border: 1px solid $accent; color: $accent; background: $surface; border-radius: 6px;
                         padding: 3px 14px; font-weight: 600; }
QPushButton#taskReviewButton { border: 1px solid $border; border-radius: ${radius}px; padding: 3px 7px;
                               background: $surface; }
QPushButton#taskReviewButton:hover, QPushButton#taskReviewButton:focus { border-color: $accent; }
QPushButton#taskReviewButton:pressed, QPushButton#taskReviewButton:checked { background: $accent_soft;
                                                                           border-color: $accent; }
QPushButton#taskReviewButton[primary="true"] { border-color: $accent; color: $on_accent; background: $accent;
                                              font-weight: 600; }
QPushButton#taskReviewButton[primary="true"]:hover, QPushButton#taskReviewButton[primary="true"]:focus,
QPushButton#taskReviewButton[primary="true"]:pressed { border-color: $text; background: $accent_hover; }
QFrame#taskReviewBar { background: $surface_alt; border: 1px solid $border_soft; border-radius: ${radius}px; }
QFrame#taskReviewBar QLabel { background: transparent; font-size: 11px; }
QWidget#viewBar { background: $surface_alt; border-bottom: 1px solid $border; }
QWidget#viewBar QToolButton { font-size: 11px; padding: 1px 7px; border: 1px solid $border; background: $surface; }
QWidget#viewBar QToolButton:checked { border-color: $accent; color: $accent; }
QWidget#viewBar QToolButton#references_toggle { padding-right: 17px; }
QMenu#referencesMenu { padding: 4px 0; }
QMenu#referencesMenu QCheckBox { background: transparent; padding: 5px 16px 5px 10px; spacing: 8px; }
QMenu#referencesMenu QCheckBox:hover { background: $accent_tint; }
QMenu#referencesMenu QCheckBox:disabled { color: $disabled; }
QWidget#viewBar QToolButton#references_toggle::menu-button { border-left: 1px solid $border; width: 15px; }
QWidget#viewBar QToolButton#references_toggle:checked::menu-button { border-left-color: $accent; }
QWidget#taskBanner { background: $accent_tint; border-bottom: 1px solid $accent_soft; }
QWidget#taskBanner[previewing="true"] { background: $notice_bg; border-bottom: 1px solid $notice_border; }
QWidget#taskBanner QLabel { background: transparent; font-size: 12px; }
QWidget#taskBanner QToolButton { font-size: 11px; padding: 1px 8px; border: 1px solid $accent; color: $accent;
                                 background: $surface; border-radius: ${radius_sm}px; }
QWidget#tasksPanel { background: $agent_bg; }
QTextBrowser#taskDetail { background: $agent_bg; border: 0; }
QListWidget#taskList { background: $surface; border: 1px solid $border_soft; font-size: 13px; outline: 0; }
QListWidget#taskList::item { padding: 0; border-bottom: 1px solid $border_soft; }
QListWidget#taskList::item:hover { background: $surface_alt; }
QListWidget#taskList::item:selected { background: $accent_soft; color: $text; }
QWidget#taskRow, QWidget#taskRow QLabel { background: transparent; }
QWidget#taskRowBar { background: transparent; }
QWidget#taskRowBar[selected="true"] { background: $accent; }
QPushButton#taskReviewButton:disabled { color: $disabled; }
QStatusBar { background: $chrome; color: $mute; }
QSplitter::handle { background: $border; }
QTabWidget#bottomTabs::pane { border: 0; border-top: 1px solid $border; background: $surface; }
QTabBar::tab { background: $chrome; border: 1px solid $border; border-bottom: 0; padding: 3px 12px; font-size: 11px;
               color: $mute; margin-right: 2px; border-top-left-radius: 5px; border-top-right-radius: 5px; }
QTabBar::tab:selected { background: $surface; color: $text; }
QWidget#assemblyPanel, QWidget#jointsPanel { background: $surface; }
QTreeWidget#assemblyFindings { background: $surface; border: 1px solid $border_soft; font-size: 12px; }
QTreeWidget#assemblyFindings::item:selected { background: $accent_soft; color: $text; }
"""
# The Ubuntu theme's additions (Yaru-like): rounder corners, soft hover tints, flat menus, thin
# scroll bars, an orange primary action and an orange line on the selected tab.
UBUNTU_TEMPLATE = """
QMenuBar { background: $chrome; border-bottom: 1px solid $border_soft; }
QMenuBar::item { padding: 4px 10px; border-radius: ${radius_sm}px; background: transparent; }
QMenuBar::item:selected { background: $accent_soft; }
QMenu { background: $surface; border: 1px solid $border; padding: 4px; }
QMenu::item { padding: 5px 22px 5px 16px; border-radius: ${radius_sm}px; }
QMenu::item:selected { background: $accent_soft; color: $text; }
QMenu::item:disabled { color: $disabled; }
QMenu::separator { height: 1px; background: $border_soft; margin: 4px 6px; }
QToolTip { background: $surface; color: $text; border: 1px solid $border; padding: 4px 6px; }
QWidget#viewBar QLabel, QStatusBar QLabel { background: transparent; }
QToolButton { padding: 3px 9px; }
QToolButton:pressed { background: $accent_soft; }
QPushButton { border: 1px solid $border; border-radius: ${radius}px; padding: 3px 12px; background: $surface; }
QPushButton:hover { border-color: $accent; }
QPushButton:pressed { background: $accent_soft; }
QPushButton:disabled { color: $disabled; border-color: $border_soft; }
QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox { border: 1px solid $border; border-radius: ${radius}px; padding: 2px 6px;
                                                 background: $surface; selection-background-color: $accent; }
QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus { border-color: $accent; }
QSlider::groove:horizontal { height: 4px; background: $border; border-radius: 2px; }
QSlider::sub-page:horizontal { background: $accent; border-radius: 2px; }
QSlider::handle:horizontal { background: $surface; border: 1px solid $accent; width: 14px; margin: -6px 0; border-radius: 8px; }
QScrollBar:vertical { background: transparent; width: 10px; margin: 2px; }
QScrollBar:horizontal { background: transparent; height: 10px; margin: 2px; }
QScrollBar::handle:vertical, QScrollBar::handle:horizontal { background: $border; border-radius: 3px; min-height: 24px;
                                                             min-width: 24px; }
QScrollBar::handle:vertical:hover, QScrollBar::handle:horizontal:hover { background: $mute; }
QScrollBar::add-line, QScrollBar::sub-line { width: 0; height: 0; }
QScrollBar::add-page, QScrollBar::sub-page { background: transparent; }
QDockWidget::title { padding: 6px 8px; }
QTreeWidget#dfmFindings::item:hover, QTreeWidget#assemblyFindings::item:hover { background: $accent_tint; }
QTreeWidget#dfmFindings, QTreeWidget#assemblyFindings { border-radius: ${radius}px; }
QFrame#inputBox { border-radius: ${radius_lg}px; }
QPlainTextEdit#agentInput { selection-background-color: $accent; }
QPushButton#sendButton { color: $on_accent; background: $accent; border-radius: ${radius}px; }
QPushButton#sendButton:hover { background: $accent_hover; border-color: $accent_hover; }
QPushButton#sendButton:disabled { color: $disabled; background: $surface; border-color: $border_soft; }
QWidget#viewBar QToolButton { padding: 1px 8px; }
QWidget#viewBar QToolButton:hover { border-color: $accent; }
QWidget#viewBar QToolButton:checked { background: $accent_tint; }
QTabBar::tab { padding: 4px 12px; border-top-left-radius: ${radius}px; border-top-right-radius: ${radius}px; }
QTabBar::tab:hover { color: $text; }
QTabBar::tab:selected { border-top: 2px solid $accent; }
"""


def style_sheet(theme: Theme | None = None, text_size: float = 13) -> str:
    theme = theme or CURRENT
    out = qss(STYLE_TEMPLATE, theme) + qss(DIFF_STYLE, theme)
    if theme.family == "ubuntu":
        out += qss(UBUNTU_TEMPLATE, theme)
    # The sheet's sizes are relative to its 13px body. Always start from the template, so rounding
    # a small label on one key press cannot change the next step or the reset.
    return re.sub(r"font-size: (\d+)px", lambda m: f"font-size: {round(int(m[1]) * text_size / 13)}px", out)


STYLE = style_sheet()
SETTING_ZOOM = "interface/zoom"
SETTING_COSMETICS = "view/cosmetics"  # the view bar's Cosmetics toggle (weld beads, threads)
SETTING_ANNOTATIONS = "view/annotations"  # the view bar's Dimensions toggle (dimensions, constraints)
# the selection row with nothing selected (the row keeps its height: the viewport under it never resizes with a pick)
SELECTION_HINT = "Click a part to select it  ·  Ctrl+click adds or removes  ·  drag turns the view, Shift+drag pans"
SHOW_ME_LEAST = 0.15  # an agent's Show me frames at least this share of its parts' size (``show_me``)
ROW_FOCUS = "row:"  # the Show me key of a model tree row's double-click focus (``focus_row``): "row:" + its name
SETTING_REFERENCES = "view/references"  # the view bar's Reference toggle (datums, reference geometry, primary planes)
# and its ▾ menu's items, each "view/references/<kind>" (annotations.REFERENCE_KINDS), with their icons
REFERENCE_ICONS = {"primary": "primary", "planes": "plane", "axes": "axis", "points": "points", "datums": "datums"}


class ViewBar(QWidget):
    """The view bar: its pills show their icon beside their name. When the viewport is too narrow for every name,
    pills show only their icon (named in its tooltip), one at a time in ``drop`` order (the least used first) and
    only as many as it takes, so the bar never makes the window wider than the screen."""

    def __init__(self):
        super().__init__()
        self.pills: list[QToolButton] = []
        self.drop: list[QToolButton] = []  # which pills lose their name first (the rest after, in bar order)
        self._widths: tuple[int, int, dict[int, int]] | None = None  # (names, icons only, each pill's saving)

    @staticmethod
    def _named(btn: QToolButton, on: bool) -> None:
        style = Qt.ToolButtonStyle.ToolButtonTextBesideIcon if on else Qt.ToolButtonStyle.ToolButtonIconOnly
        if btn.toolButtonStyle() != style:
            btn.setToolButtonStyle(style)

    def order(self) -> list[QToolButton]:
        return self.drop + [b for b in self.pills if b not in self.drop]

    def widths(self) -> tuple[int, int, dict[int, int]]:
        """The bar's width with every name and with icons only, and what each pill saves without its name (its
        layout's, at the current style and font)."""
        if self._widths is None:
            self.ensurePolished()
            shown = {id(b): b.toolButtonStyle() for b in self.pills}
            saving = {}
            for btn in self.pills:
                self._named(btn, True)
                full = btn.sizeHint().width()
                self._named(btn, False)
                saving[id(btn)] = max(full - btn.sizeHint().width(), 0)
                self._named(btn, True)
            self.layout().invalidate()
            names = self.layout().sizeHint().width()
            self._widths = (names, names - sum(saving.values()), saving)
            for btn in self.pills:
                btn.setToolButtonStyle(shown[id(btn)])
        return self._widths

    def fit(self, width: int) -> None:
        """Drop names, least used first, until the bar fits ``width``; the rest keep theirs."""
        names, _icons, saving = self.widths()
        short = names - width
        for btn in self.order():
            self._named(btn, short <= 0)
            short -= saving[id(btn)]
        self.layout().invalidate()

    def minimumSizeHint(self) -> QSize:  # noqa: N802 - Qt's name
        return QSize(self.widths()[1], super().minimumSizeHint().height())

    def sizeHint(self) -> QSize:  # noqa: N802 - Qt's name
        return QSize(self.widths()[0], super().sizeHint().height())

    def changeEvent(self, event) -> None:  # noqa: N802 - Qt's name
        if event.type() in (QEvent.Type.StyleChange, QEvent.Type.FontChange):
            self._widths = None  # measured again at the next layout
        super().changeEvent(event)

    def resizeEvent(self, event) -> None:  # noqa: N802 - Qt's name
        self.fit(event.size().width())
        super().resizeEvent(event)


class MenuCheck(QCheckBox):
    """A check box that is a whole menu row (the Reference ▾ menu's items): its box shows whether it is on (a
    menu item with an icon draws no check mark), a click anywhere on the row toggles it, and the menu stays open
    for the next."""

    def hitButton(self, pos) -> bool:  # noqa: N802 - Qt's name
        return self.rect().contains(pos)


AFTER_OPEN_MS = 3000  # the window's background reads start by then if the view has not started (``_after_open``)


def _builtin_or_end(key: str) -> bool:
    """A primary plane, the Origin or a line's end: selected like a reference, but neither renamed nor deleted."""
    from ..assembly.references import BUILTIN

    kind, _, name = key.partition(":")
    return kind == "reference" and (name in BUILTIN or "/" in name)


class MainWindow(QMainWindow):
    def __init__(self, controller: AppController | None = None):
        super().__init__()
        self.setWindowTitle(f"Gusset {runtime.VERSION}")
        self.desktop_size = desktop_text_size()
        zoom = app_settings().value(SETTING_ZOOM, 100, type=int)
        self.interface_zoom = zoom if zoom in range(80, 201, 10) else 100
        self.setStyleSheet(style_sheet(text_size=self.desktop_size * self.interface_zoom / 100))
        self.resize(1480, 900)
        self.controller = controller or AppController(self)
        self.pair: dict[str, Any] | None = None  # two references selected: what the selection bar relates (constrain.py)
        self.symmetric_pending = False  # the pair's Symmetric…: the next click on a plane, axis or line adds it
        # the main agent (the dispatcher): its process stays between turns while agents are kept ready
        self.session = AgentSession(self, keep_alive=app_settings().value(SETTING_READY, True, type=bool))
        self.session.backend = saved_agent()  # the agent picker's CLI
        self.cli_status: dict[str, Any] = {}  # each agent CLI's last check (CliStatus), by name
        self.agent_checker = AgentChecker(self)
        self.agent_checker.checked.connect(lambda name, status: self._on_agent_checked(name, status))
        self._agents_checking: set[str] = set()
        self._spare: AgentSession | None = None  # a task agent started ahead of the next new task
        self._spares = 0
        self.task_sessions: dict[str, AgentSession] = {}  # each task's agent, by task id
        self._task_queue: dict[str, list[tuple[str, str]]] = {}  # turns waiting for a task's agent: message, request
        self._wrapping: set[str] = set()  # task agents whose ended turn Gusset is still proposing
        self._preparing: set[str] = set()  # Mark up regions being saved before they go to a task (or "": the main agent)
        self._dispatch_message = ""  # the user's message of the dispatcher's turn (a task it starts gets it)
        self._dispatch_shown: tuple[str, list[dict[str, Any]]] = ("", [])
        self._dispatch_markup: list[str] = []  # the Mark up regions sent with it, by number
        self.items: dict[str, dict[str, Any]] = {}
        self.scene_items: list = []
        self.flat_view: set[str] = set()
        self.last_highlight: dict[str, Any] | None = None
        self._first_load = True
        self._partial_shown = False  # the viewport shows a build so far (_show_partial); the rest still builds
        self.assembly: dict[str, Any] | None = None
        self.preview: dict[str, dict[str, float]] = {}  # joint values shown but not yet in assembly.py
        self.loose: set[str] = set()  # parts and components not instanced in the assembly
        self.loose_shown: set[str] = set()  # the ones shown beside the assembly (the one being worked on)
        self.hidden: set[str] = set()  # what the user hid one at a time (``visibility``), from .gusset/view.json
        # Isolate's part and the part keys to restore (possibly none when only annotations need filtering).
        self.isolated: dict[str, Any] | None = None
        # while a diff is shown it hides parts on its own: the model's hidden keys and Isolate, back when it ends
        self._model_view: tuple[set[str], dict[str, Any] | None] | None = None
        self.last_bridge: dict[str, Any] | None = None
        self.controller.preview_overrides = self.preview
        self.animator = Animator(self._animate_step)
        from .staged import StageMotion

        self.stage_motion = StageMotion(self)
        self._staged_tasks: set[str] = set()
        self._pending_diffs: set[str] = set()

        # viewport + view bar
        self.viewer = OCCViewerWidget()
        self.controller.viewer = self.viewer
        from .busy_gear import BusyGear

        self.busy_gear = BusyGear(self.viewer)  # turns in the viewport's corner while the kernel or an agent works
        self.view_bar = self._build_view_bar()
        self.mate_bar = MateBar(self)  # the Mate card, a popup under the selection bar's Mate chip
        from .dimension_tool import MeasureBar
        from .reference_tool import ReferenceBar

        self.reference_bar = ReferenceBar()  # Point, Axis and Plane (app/reference_tool.py)
        self.reference_bar.hide()
        self.measure_bar = MeasureBar()
        self.measure_bar.hide()
        self.measuring = False  # the Dimension tool's picking runs for the Measure tool
        self.selection_bar = SelectionBar()
        sel_row = QWidget()
        sel_row.setObjectName("selectionRow")
        sel_layout = QHBoxLayout(sel_row)
        sel_layout.setContentsMargins(10, 4, 10, 4)
        sel_layout.addStretch(1)
        sel_layout.addWidget(self.selection_bar)
        # With nothing selected the row keeps its height and says how to select: showing and hiding it resized the
        # OCCT viewport under it, so each pick and each click on empty space moved the model 20 px and drew it three
        # times as the GL window resized (150 ms on llvmpipe).
        self.selection_hint = QLabel(SELECTION_HINT)
        self.selection_hint.setObjectName("selectionHint")
        self.selection_hint.setStyleSheet(f"color:{MUTE}")
        # cut off in a narrow window rather than widen it: its width is not the window's minimum
        self.selection_hint.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        sel_layout.addWidget(self.selection_hint)
        sel_layout.addStretch(1)
        self.selection_row = sel_row
        # its width is never the window's minimum: a wide bar (a pair's buttons and the Mate chip) widened the window
        # or squeezed its docks, so the viewport resized at a pick; the bar squeezes its own text instead (fit)
        sel_row.setMinimumWidth(1)
        sel_row.hide()  # until a project is open (_sync_selection_row)
        motion.fade_on_show(self.selection_bar)
        motion.fade_on_show(self.measure_bar)
        viewport = QWidget()
        vlayout = QVBoxLayout(viewport)
        vlayout.setContentsMargins(0, 0, 0, 0)
        vlayout.setSpacing(0)
        # the shown scratchpad (gusset.scratchpad): its owner, record and spec; it uses the diff's bar and list
        self.scratch: dict[str, Any] | None = None
        self.showing_me: dict[str, Any] | None = None  # the Show me on the model now (``show_me``), until Esc
        self._scratch_timer = QTimer(self, singleShot=True, interval=700)
        self._scratch_timer.timeout.connect(self.refresh_scratchpad)
        vlayout.addWidget(self.view_bar)
        self.task_banner = self._build_task_banner()
        vlayout.addWidget(self.task_banner)
        self.diff_bar = DiffBar()
        self.diff_bar.hide()
        vlayout.addWidget(self.diff_bar)
        vlayout.addWidget(sel_row)
        vlayout.addWidget(self.measure_bar)
        vlayout.addWidget(self.reference_bar)
        view_row = QWidget(objectName="viewRow")
        row_layout = QHBoxLayout(view_row)
        row_layout.setContentsMargins(0, 0, 0, 0)
        row_layout.setSpacing(0)
        row_layout.addWidget(self.viewer, 1)
        self.diff_bubble = DiffBubble(self)
        self.diff_list = DiffList()  # a diff's changes, numbered, beside the viewport (app/diff_view.py)
        self.diff_list.hide()
        row_layout.addWidget(self.diff_list)
        vlayout.addWidget(view_row, 1)
        self.diff: dict[str, Any] | None = None  # the diff shown in the viewer: part, task or versions, mode
        self.moved_note = ""  # the components the last solve's constraints moved, in words (``_glide_moved``)
        self._build_diff_wiring(viewport)

        self.process_panel = DfmPanel()
        from .maker_dialog import MakersPanel

        self.makers_panel = MakersPanel(self.controller)
        self.assembly_panel = AssemblyPanel()
        self.joints_panel = JointsPanel()
        self.bottom_tabs = QTabWidget()
        self.bottom_tabs.setObjectName("bottomTabs")
        self.bottom_tabs.addTab(self.process_panel, "Process / DFM")
        self.bottom_tabs.addTab(self.makers_panel, "Manufacturers")
        self.bottom_tabs.addTab(self.assembly_panel, "Assembly checks")
        self.bottom_tabs.addTab(self.joints_panel, "Joints")
        self._build_status_tab()
        motion.fade_tabs(self.bottom_tabs)
        self.center = QSplitter(Qt.Orientation.Vertical)
        self.center.addWidget(viewport)
        self.center.addWidget(self.bottom_tabs)
        self.center.setStretchFactor(0, 5)
        self.center.setStretchFactor(1, 2)
        self.center.setSizes([620, 250])
        self.setCentralWidget(self.center)

        self.tree = ModelTree()
        self.diff_list.set_thumbnails(self.tree.thumbs)
        self.tree.thumbs.kernel = self.controller.kernel  # each part's thumbnail beside its name renders there
        self.tree_dock = self._dock("Model", self.tree, Qt.DockWidgetArea.LeftDockWidgetArea, 260)
        self.agent = AgentPanel()
        self.agent_dock = self._dock("Agent", self.agent, Qt.DockWidgetArea.RightDockWidgetArea, 380)
        self.tasks_panel = TasksPanel()
        self.tasks_dock = self._dock("Tasks", self.tasks_panel, Qt.DockWidgetArea.RightDockWidgetArea, 380)
        self.components = ComponentsPanel(read_vendors=False)  # read once the window is open (_after_open)
        self.components.set_kernel(self.controller.kernel)  # the built-in catalog's images render there
        self.components_dock = self._dock("Components", self.components, Qt.DockWidgetArea.RightDockWidgetArea, 380)
        from .bom_panel import BomPanel

        self.bom_panel = BomPanel()  # the bill of materials by maker and vendor (app/bom_panel.py)
        self.bom_dock = self._dock("BOM", self.bom_panel, Qt.DockWidgetArea.RightDockWidgetArea, 380)
        self.tabifyDockWidget(self.agent_dock, self.tasks_dock)
        self.tabifyDockWidget(self.tasks_dock, self.components_dock)
        self.tabifyDockWidget(self.components_dock, self.bom_dock)
        self.agent_dock.raise_()
        # behind the Agent tab: Tasks builds its rows, Components reads the keyring and BOM reads its prices when their
        # tab shows
        for dock, panel in ((self.tasks_dock, self.tasks_panel), (self.components_dock, self.components),
                            (self.bom_dock, self.bom_panel)):
            panel.on_screen = False
            dock.visibilityChanged.connect(panel.set_on_screen)
        QTimer.singleShot(0, self._unelide_dock_tabs)
        self.resizeDocks([self.tree_dock, self.agent_dock], [self._tree_width(), 380], Qt.Orientation.Horizontal)
        self.setAcceptDrops(True)  # STEP files dropped anywhere on the window are imported

        self._build_toolbar()
        self.kernel_label = QLabel("")
        self.gl_label = QLabel("")
        self.statusBar().addPermanentWidget(self.kernel_label)
        self.statusBar().addPermanentWidget(self.gl_label)

        # wiring
        c = self.controller
        c.projectOpened.connect(self._on_project_opened)
        c.resultsReady.connect(self._on_results)
        c.stagedModelRequested.connect(self._show_staged_model)
        c.busyChanged.connect(self._on_busy)
        c.errorRaised.connect(self._on_error)
        c.selectionChanged.connect(self.agent.set_chips)
        c.selectionChanged.connect(self._on_selection_changed)
        c.toolCalled.connect(lambda tool: self.statusBar().showMessage(f"agent: {tool}", 4000))
        c.agentChanged.connect(self._agent_staged)
        self.viewer.selectionChanged.connect(c.set_selection)
        self.viewer.sceneClicked.connect(self._on_scene_clicked)
        self.viewer.ready.connect(self._on_viewer_ready)
        self.tree.itemActivated_.connect(self._on_tree_activated)
        self.tree.instanceActivated.connect(self._on_instance_activated)
        self.tree.jointActivated.connect(self._on_joint_activated)
        self.tree.rowFocused.connect(self.focus_row)
        self.tree.pressed.connect(self.end_row_focus)
        self.process_panel.findingActivated.connect(self.show_finding)
        self.process_panel.makerChangeRequested.connect(self.show_makers)
        self.makers_panel.agent_ready = self.shortcut_ready
        self.makers_panel.useRequested.connect(lambda p, m, n: self.send_shortcut(
            f"Make {p} with {n}", "set_maker", {"part": p, "maker": m}, "maker"))
        self.makers_panel.checkRequested.connect(lambda p, m, n, q: self.send_shortcut(
            f"Check {p} at {n}", "maker_step", {"part": p, "maker": m}, "maker_quote"))
        self.makers_panel.addRequested.connect(self.ask_add_maker)
        self.process_panel.stockRefreshRequested.connect(lambda m: self.refresh_stock([m]))
        self.assembly_panel.findingActivated.connect(self.show_assembly_finding)
        self.joints_panel.previewChanged.connect(self.preview_joint)
        self.joints_panel.keepRequested.connect(self.keep_pose)
        self.joints_panel.resetRequested.connect(self.reset_pose)
        self.joints_panel.animateToggled.connect(self.animate_joint)
        self.mate_bar.mateRequested.connect(self.mate)
        self.measure_bar.dismissed.connect(lambda: self.act_measure.setChecked(False))
        self.viewer.dimensionPicked.connect(self._on_dimension_pick)
        self.viewer.dimensionCancelled.connect(self._show_pick_hint)
        self.viewer.draftChanged.connect(self._draft_hint)
        self.viewer.draftEntered.connect(self.add_draft)
        self.viewer.draftMenuRequested.connect(self.draft_menu)
        self.viewer.dimensionMoved.connect(self.move_dimension)
        self.part_drag = PartDrag(self)  # Ctrl-drag a component through its degrees of freedom
        self.viewer.componentDragStarted.connect(self.part_drag.start)
        self.viewer.componentDragged.connect(self.part_drag.move)
        self.viewer.componentDropped.connect(self.part_drag.drop)
        self.viewer.componentDragCancelled.connect(self.part_drag.cancel)
        self.viewer.dimensionEditRequested.connect(self.start_value_edit)
        self.viewer.dimensionValueEntered.connect(self._value_entered)
        self.tree.annotationMenuRequested.connect(self.annotation_menu)
        self.viewer.annotationMenuRequested.connect(self.annotation_menu)
        self.tree.sceneMenuRequested.connect(self.scene_menu)
        self.viewer.sceneMenuRequested.connect(self.scene_menu)
        self.tree.visibilityToggled.connect(self.toggle_visibility)
        self.tree.unisolateRequested.connect(self.unisolate)
        # H hides the selection, in the viewport and the tree only (never typed into the agent's message box)
        self.act_hide = QAction("Hide selection", self, shortcut=QKeySequence("H"), triggered=self.hide_selection)
        self.act_hide.setShortcutContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        self.viewer.addAction(self.act_hide)
        self.tree.addAction(self.act_hide)
        self.tree.annotationDeleteRequested.connect(self.delete_annotation)
        self.viewer.annotationDeleteRequested.connect(self.delete_annotation)
        self.viewer.annotationClicked.connect(self._on_mark_clicked)
        self.tree.annotationActivated.connect(self._on_annotation_activated)
        self.reference_bar.changed.connect(self._on_reference_edited)
        self.reference_bar.addRequested.connect(self.add_reference)
        self.reference_bar.geoAddRequested.connect(self._geo_add)
        self.reference_bar.dismissed.connect(self._reference_dismissed)
        self.reference_bar.leaveRequested.connect(self.leave_reference_plane)
        self.reference_bar.alongChanged.connect(self._on_reference_along)
        self.viewer.referencePicked.connect(self._on_reference_pick)
        self.viewer.referencePlaced.connect(self.place_reference)
        self.viewer.referenceCancelled.connect(self._reference_escape)
        self.viewer.referenceHovered.connect(self._on_line_hover)
        self.viewer.lineFinished.connect(self.add_line_chain)
        self.selection_bar.bridgeRequested.connect(self.request_bridge)
        self.selection_bar.mockRequested.connect(self.request_mock)
        self.process_panel.mockLockRequested.connect(self.show_lock_down)
        self.process_panel.mockReviseRequested.connect(self.revise_mock)
        self.process_panel.geometryUseRequested.connect(self.use_geometry)
        self.process_panel.rebuildRequested.connect(self.start_rebuild)
        self.process_panel.modifyRequested.connect(self.request_modify)
        self.process_panel.boughtShowRequested.connect(self.show_bought)
        self.process_panel.urlRequested.connect(self.open_external)
        self.selection_bar.mateRequested.connect(lambda: self.mate_bar.open_below(self.selection_bar.mate_chip))
        self.mate_bar.changed.connect(self._sync_mate_chip)
        self.selection_bar.askRequested.connect(lambda: self.agent.input.setFocus())
        self.selection_bar.constrainRequested.connect(self.constrain_pair)
        self.selection_bar.symmetricRequested.connect(self.start_symmetric)
        self.selection_bar.dimensionRequested.connect(self.dimension_pair)
        c.bridgeProposed.connect(self._on_bridge_proposed)
        c.bridgeApplied.connect(self._on_bridge_applied)
        c.bridgeState.connect(self._on_bridge_state)
        c.historyChanged.connect(self._refresh_history)
        self.components.dropInRequested.connect(self.drop_in)
        self.components.placeRequested.connect(lambda name: self.drop_in(name, {}))
        self.components.importRequested.connect(self.import_step_file)
        self.components.addToLibraryRequested.connect(self.add_to_library)
        self.components.vendorFetchRequested.connect(self.fetch_vendor_part)
        self.bom_panel.instanceActivated.connect(self._on_instance_activated)
        self.bom_panel.pricesRequested.connect(self.fetch_bom_prices)
        self.components.vendorSearchRequested.connect(self.search_vendor_api)
        self.components.vendorSettingsRequested.connect(self.show_vendor_settings)
        self.components.refetchRequested.connect(self.refetch_model)
        self.components.unsubscribeRequested.connect(self.unsubscribe_vendor_part)
        self.components.hitDropRequested.connect(self.drop_in_hit)
        self.components.hitOpenRequested.connect(self.open_hit)
        self._vendor_parts: set[tuple[str, str, str]] | None = None
        c.consent_prompt = self.ask_live_consent
        self.agent.variants.previewChanged.connect(self.preview_variant)
        self.agent.variants.applyRequested.connect(self.apply_variant)
        c.taskEvent.connect(self._on_task_event)
        c.previewChanged.connect(self._on_preview_changed)
        self.agent.taskAction.connect(self.task_action)
        self.tasks_panel.actionRequested.connect(self.task_action)
        self.tasks_panel.partsClicked.connect(self.highlight_parts)
        self.tasks_panel.autoApplyChanged.connect(self._save_auto_apply)
        auto = app_settings().value("agent/auto_apply", False, type=bool)
        self.tasks_panel.auto_apply.setChecked(auto)
        c.set_auto_apply(auto)
        # the Import STEP dialog's "Rebuild from first principles": the user's last choice
        self.rebuild_import = app_settings().value("import/rebuild", True, type=bool)
        self._rebuild_after_import = False
        self.session.busyChanged.connect(lambda busy: self.agent.set_busy(busy, ""))
        self.session.busyChanged.connect(self._on_agent_busy)
        self.agent.sendRequested.connect(self.send_message)
        self.agent.stopRequested.connect(self.stop_agent)
        self.agent.newChatRequested.connect(self.session.reset)
        self.agent.newChatRequested.connect(lambda: QTimer.singleShot(0, self._prewarm_agents))
        # on the pool: an agent writing its scratchpad holds the scratchpads' lock while it builds the proposals
        self.agent.newChatRequested.connect(lambda: c.scratchpads is not None and c.run_async(
            c.scratchpads.release, SCRATCH_MAIN, busy="Clearing the main agent's Show me's…"))
        self.agent.turnOptionsChanged.connect(self._save_agent_options)
        self.agent.set_agent(self.session.backend)
        self.agent.status.setText(f"Checking {self.session.label}…")
        if self.session.backend != "claude":
            self.agent.set_turn_options((), *saved_agent_options(self.session.backend))
        self.agent.agentChanged.connect(self._save_agent_cli)
        self.agent.agentOptionsShown.connect(self._check_agents)
        self.agent.chipRemoved.connect(c.remove_from_selection)
        self.agent.conversationChanged.connect(self._on_conversation)
        c.taskMessage.connect(self._on_task_message)
        c.scratchpadChanged.connect(self._on_scratchpad_changed)
        self.agent.scratchpadRequested.connect(lambda conv: self.show_scratchpad(conv or SCRATCH_MAIN))
        self.agent.diffHideRequested.connect(self._leave_bar)
        self.agent.scratchpadLinkClicked.connect(
            lambda conv, kind, target: self.scratchpad_link(kind, target, conv or SCRATCH_MAIN))
        # the shown conversation's Show me links, checked against the model after each change: gray when gone
        self._link_check = QTimer(self)
        self._link_check.setSingleShot(True)
        self._link_check.setInterval(300)
        self._link_check.timeout.connect(self.check_show_me_links)
        self.agent.conversationChanged.connect(lambda _c: self._link_check.start())
        c.scratchpadChanged.connect(lambda *_a: self._link_check.start())
        c.resultsReady.connect(lambda _ev: self._link_check.start())
        self.session.event.connect(lambda ev: self.agent.on_event(ev, ""))
        self.session.statusChanged.connect(self._on_cli_status)
        self.agent.setup.recheckRequested.connect(self.session.refresh_status)
        self.session.control_env = c.control.env()
        self.session.refresh_status()

    # --------------------------------------------------------------- building
    def _unelide_dock_tabs(self) -> None:
        """The tabbed docks' titles (Agent, Tasks, Components) in full: the tab bar sizes its tabs with the
        style sheet's smaller font and would otherwise cut them to "Ag…"."""
        from PySide6.QtWidgets import QTabBar

        for bar in self.findChildren(QTabBar):
            if bar.parent() is self:
                bar.setElideMode(Qt.TextElideMode.ElideNone)

    def _dock(self, title: str, widget: QWidget, area, width: int) -> QDockWidget:
        dock = QDockWidget(title, self)
        dock.setObjectName(f"dock_{title.lower()}")
        dock.setWidget(widget)
        dock.setFeatures(QDockWidget.DockWidgetFeature.DockWidgetMovable)
        dock.setMinimumWidth(width - 60)
        self.addDockWidget(area, dock)
        return dock

    def _tree_width(self) -> int:
        # Leave the thumbnail and eye column alone. The name and details need room to grow.
        return 260 + max(0, round(self.desktop_size * self.interface_zoom / 100) - 13) * 14

    def _zoom_interface(self, step: int) -> None:
        zoom = max(80, min(200, self.interface_zoom + step)) if step else 100
        if zoom == self.interface_zoom:
            return
        tree_extra = self.tree_dock.width() - self._tree_width()
        self.interface_zoom = zoom
        settings = app_settings()
        if zoom == 100:
            settings.remove(SETTING_ZOOM)
        else:
            settings.setValue(SETTING_ZOOM, zoom)
        self.zoom_menu.setTitle(f"Interface size ({zoom}%)")
        self.setStyleSheet(style_sheet(text_size=self.desktop_size * zoom / 100))
        self.resizeDocks([self.tree_dock], [max(200, self._tree_width() + tree_extra)], Qt.Orientation.Horizontal)
        self._size_toolbar()
        self.tree.refit_text()
        if self.tasks_panel.on_screen:
            self.tasks_panel.list.fit_rows()
        self.agent.chips.refit()
        self.selection_label.setMinimumWidth(self.selection_label.fontMetrics().horizontalAdvance("99 selected") + 16)
        self.view_bar.fit(self.view_bar.width())
        self._sync_selection_row()
        self.selection_bar.fit()
        self.statusBar().showMessage(f"Interface size  {zoom}%", 1800)

    def _size_toolbar(self) -> None:
        side = round(18 * self.interface_zoom / 100)
        self.main_toolbar.setIconSize(QSize(side, side))

    def _build_toolbar(self) -> None:
        self.main_toolbar = bar = QToolBar("Main")
        bar.setObjectName("mainToolbar")
        bar.setMovable(False)
        self._size_toolbar()
        bar.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.addToolBar(bar)
        brand = QWidget(objectName="brandLockup")
        lockup = QHBoxLayout(brand)
        lockup.setContentsMargins(5, 0, 3, 0)
        lockup.setSpacing(6)
        mark = QLabel()
        mark.setPixmap(brand_icon().pixmap(QSize(24, 24), self.devicePixelRatioF()))
        lockup.addWidget(mark)
        lockup.addWidget(QLabel("GUSSET", objectName="brand"))
        bar.addWidget(brand)
        bar.addSeparator()
        self.act_open = QAction(action_icon("open"), "Open…", self, shortcut=QKeySequence.StandardKey.Open,
                                triggered=self.choose_project)
        self.act_new = QAction(action_icon("new"), "New project…", self, triggered=self.new_project)
        self.act_regen = QAction(action_icon("regenerate"), "Regenerate", self, shortcut=QKeySequence("Ctrl+R"),
                                 triggered=lambda: self.controller.regen_async())
        for act in (self.act_open, self.act_new, self.act_regen):
            bar.addAction(act)
        bar.addSeparator()
        # Import STEP: a made or bought STEP file into the project (the Components panel's file picker, too)
        self.act_import_step = QAction(action_icon("import"), "Import STEP…", self,
                                       triggered=lambda: self.components._choose_file())
        self.act_import_step.setObjectName("importStep")
        self.act_import_step.setIconText("Import STEP")
        self.act_import_step.setToolTip("Import a STEP file as made parts or a bought component")
        bar.addAction(self.act_import_step)
        bar.widgetForAction(self.act_import_step).setObjectName("import_step_button")
        file_menu = self.menuBar().addMenu("&File")
        file_menu.addAction(self.act_new)
        file_menu.addAction(self.act_open)
        file_menu.addAction(self.act_regen)
        self.examples_menu = file_menu.addMenu("Open example")
        self.examples_menu.setIcon(action_icon("examples"))
        project_icon = action_icon("project")
        for example in runtime.example_projects():
            self.examples_menu.addAction(QAction(project_icon, example.name, self,
                                                 triggered=lambda _=False, n=example.name: self.open_example(n)))
        self.examples_menu.setEnabled(bool(self.examples_menu.actions()))
        file_menu.addSeparator()
        file_menu.addAction(QAction(action_icon("quit"), "Quit", self, shortcut=QKeySequence.StandardKey.Quit,
                                    triggered=self.close))
        self.act_undo = QAction(action_icon("undo"), "Undo", self, shortcut=QKeySequence("Ctrl+Z"), triggered=self.undo)
        self.act_redo = QAction(action_icon("redo"), "Redo", self, shortcut=QKeySequence("Ctrl+Shift+Z"),
                                triggered=self.redo)
        # Keep the toolbar labels fixed while Edit describes the next history step.
        for act in (self.act_undo, self.act_redo):
            act.setIconText(act.text())
            act.setToolTip(act.text())
            act.setEnabled(False)
        edit_menu = self.menuBar().addMenu("&Edit")
        edit_menu.addAction(self.act_undo)
        edit_menu.addAction(self.act_redo)
        bar.addSeparator()
        bar.addAction(self.act_undo)
        bar.addAction(self.act_redo)
        bar.addSeparator()
        # the Dimension tool: a tool, so on the main toolbar (the view bar only changes what is shown)
        self.act_dimension = QAction(action_icon("dimension"), "Dimension", self, checkable=True,
                                     shortcut=QKeySequence("D"))
        self.act_dimension.setObjectName("dimensionTool")
        self.act_dimension.setToolTip("Add a dimension or constraint: hover snaps to vertices, midpoints, centres, "
                                      "axes and faces; pick two (or one round face or edge for its diameter) (D; Esc "
                                      "clears the picks)")
        self.act_dimension.toggled.connect(self.set_dimension_tool)
        bar.addAction(self.act_dimension)
        self.dimension_button = bar.widgetForAction(self.act_dimension)
        self.dimension_button.setObjectName("dimension_tool")
        # the Measure tool: the same picks, the value only; nothing is saved
        self.act_measure = QAction(action_icon("measure"), "Measure", self, checkable=True, shortcut=QKeySequence("R"))
        self.act_measure.setObjectName("measureTool")
        self.act_measure.setToolTip("Measure a distance, angle or diameter: pick as with Dimension; nothing is saved "
                                    "(R, a ruler; Esc clears the picks)")
        self.act_measure.toggled.connect(self.set_measure_tool)
        bar.addAction(self.act_measure)
        self.measure_button = bar.widgetForAction(self.act_measure)
        self.measure_button.setObjectName("measure_tool")
        self.act_components = QAction(action_icon("components"), "Components", self, shortcut=QKeySequence("Ctrl+Shift+K"),
                                      triggered=self.show_components)
        self.act_components.setToolTip("Find a bought part in the catalog, McMaster or My library (Ctrl+Shift+K)")
        # no Insert menu: everything it held is on the toolbar or in the Components panel; the window keeps the
        # Components shortcut
        self.addAction(self.act_components)
        self._build_reference_actions(bar)
        settings_menu = self.menuBar().addMenu("&Settings")
        self.act_vendor_settings = QAction(action_icon("vendors"), "Vendors…", self,
                                           triggered=lambda: self.show_vendor_settings(None))
        settings_menu.addAction(self.act_vendor_settings)
        self.act_maker_settings = QAction(action_icon("manufacturers"), "Manufacturers…", self,
                                          triggered=lambda: self.show_maker_settings(None))
        settings_menu.addAction(self.act_maker_settings)
        self.act_skill_settings = QAction(action_icon("skills"), "Skills…", self, triggered=self.show_skill_settings)
        self.act_skill_settings.setToolTip("Your own skills for Gusset's agent, in every project, and Gusset's "
                                           "built-in ones")
        settings_menu.addAction(self.act_skill_settings)
        from .stock import StockRefresher

        self.stock = StockRefresher(self, service_getter=lambda: self.controller.service)
        self.stock.started.connect(self._on_stock_started)
        self.stock.finished.connect(self._on_stock_refreshed)
        self.act_refresh_stock = QAction(action_icon("stock"), "Refresh all maker stock", self,
                                         triggered=lambda: self.refresh_stock(None))
        self.act_refresh_stock.setObjectName("refreshAllStock")
        self.act_refresh_stock.setToolTip("Download every maker's current sheet and tube stock for the DFM checks "
                                          "(OSH Cut, RMFG, SendCutSend), from their public sources")
        settings_menu.addAction(self.act_refresh_stock)
        settings_menu.addSeparator()
        # the on/off settings carry no icon: Fusion draws an icon in place of a menu item's check box, so the
        # icon would hide whether the setting is on
        self.act_dark = QAction("Dark mode", self, checkable=True)
        self.act_dark.setObjectName("darkMode")
        self.act_dark.setChecked(CURRENT.dark)
        self.act_dark.setToolTip("Dark or light panels and viewport (from the next start)")
        self.act_dark.toggled.connect(self._save_dark_mode)
        settings_menu.addAction(self.act_dark)
        self.zoom_menu = settings_menu.addMenu(action_icon("text_size"), f"Interface size ({self.interface_zoom}%)")
        # Do not also bind Ctrl+Shift+=. On a US keyboard xcb would then match Ctrl++ twice.
        for label, icon, step, keys in (
            ("Larger", "larger", 10, ["Ctrl++", "Ctrl+=", "Ctrl+Shift++"]),
            ("Smaller", "smaller", -10, ["Ctrl+-"]),
            ("Reset to desktop size", "reset_size", 0, ["Ctrl+0"]),
        ):
            action = self.zoom_menu.addAction(action_icon(icon), label)
            action.setShortcuts([QKeySequence(key) for key in keys])
            action.triggered.connect(lambda _checked=False, delta=step: self._zoom_interface(delta))
        settings_menu.addSeparator()
        self.act_quick_dispatch = QAction("Quick main agent", self, checkable=True)
        self.act_quick_dispatch.setObjectName("quickDispatch")
        self.act_quick_dispatch.setChecked(app_settings().value(SETTING_QUICK, True, type=bool))
        self.act_quick_dispatch.setToolTip("The main agent hands your requests to task agents at low effort on your "
                                           "model, so a new task starts sooner; task agents keep your model and "
                                           "effort")
        self.act_quick_dispatch.toggled.connect(self._save_quick_dispatch)
        settings_menu.addAction(self.act_quick_dispatch)
        self.act_agents_ready = QAction("Keep agents ready", self, checkable=True)
        self.act_agents_ready.setObjectName("agentsReady")
        self.act_agents_ready.setChecked(app_settings().value(SETTING_READY, True, type=bool))
        self.act_agents_ready.setToolTip("Keep the main agent's Claude Code running and one task agent started ahead "
                                         "of the next task (about 300 MB of memory each), so a request starts "
                                         "about 2 seconds sooner")
        self.act_agents_ready.toggled.connect(self._save_agents_ready)
        settings_menu.addAction(self.act_agents_ready)
        # first start (no stock yet) or stock older than the setting: in the background once the window is open
        self._opened = False
        QTimer.singleShot(AFTER_OPEN_MS, self, self._after_open)  # the view never started (no OpenGL): all the same
        help_menu = self.menuBar().addMenu("&Help")
        self.act_claude_setup = QAction(action_icon("terminal"), f"Set up {self.session.label}…", self,
                                        triggered=self.show_claude_setup)
        self.act_about = QAction(action_icon("about"), "About Gusset", self, triggered=self.show_about)
        help_menu.addAction(self.act_claude_setup)
        help_menu.addSeparator()
        help_menu.addAction(self.act_about)
        self._build_markup_actions(bar)

    def _save_dark_mode(self, on: bool) -> None:
        """Settings ▸ Dark mode: saved for the next start (the theme's colours are fixed while Gusset runs)."""
        app_settings().setValue(SETTING_DARK, bool(on))
        now = "dark" if on else "light"
        self.statusBar().showMessage(f"Gusset opens in {now} mode from the next start" if on != CURRENT.dark
                                     else f"Gusset is in {now} mode", 8000)

    def _build_view_bar(self) -> QWidget:
        bar = ViewBar()
        bar.setObjectName("viewBar")
        layout = QHBoxLayout(bar)
        layout.setContentsMargins(8, 4, 8, 4)
        layout.setSpacing(4)
        self.filter_buttons: dict[str, QToolButton] = {}
        def pill(text: str, icon: str, checkable: bool = True) -> QToolButton:
            """A view bar pill: its icon beside its name, the icon in the accent colour while it is on."""
            btn = QToolButton(text=text, checkable=checkable)
            btn.setIcon(action_icon(icon, checked=checkable))
            btn.setIconSize(QSize(14, 14))
            btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
            bar.pills.append(btn)
            return btn

        for kind, label, icon in (("body", "Bodies", "bodies"), ("face", "Faces", "faces"), ("edge", "Edges", "edges"),
                                  ("vertex", "Vertices", "vertices")):
            btn = pill(label, icon)
            btn.setObjectName(f"filter_{kind}")
            btn.setChecked(self.viewer.core.filters[kind] if self.viewer.core else kind in ("body", "face"))
            btn.toggled.connect(lambda on, k=kind: self.viewer.set_filter(k, on))
            layout.addWidget(btn)
            self.filter_buttons[kind] = btn
        self.selection_label = QLabel("")
        self.selection_label.setStyleSheet(f"color:{MUTE}; padding-left:8px")
        self.selection_label.setMinimumWidth(self.selection_label.fontMetrics().horizontalAdvance("99 selected") + 16)
        layout.addWidget(self.selection_label)
        clear = pill("Clear", "clear", checkable=False)
        clear.clicked.connect(self.viewer.clear_selection)
        clear.clicked.connect(self.viewer.clear_highlight)
        layout.addWidget(clear)
        layout.addSpacing(10)
        self.flat_button = pill("Flat pattern", "flat")
        self.flat_button.setObjectName("flat_toggle")
        self.flat_button.setToolTip("Show the selected sheet metal part as its flat blank with bend lines")
        self.flat_button.setEnabled(False)
        self.flat_button.toggled.connect(self.set_flat_view)
        layout.addWidget(self.flat_button)
        self.glyph_button = pill("Joint axes", "joints")
        self.glyph_button.setObjectName("glyph_toggle")
        self.glyph_button.setToolTip("Draw each joint's axis and frame")
        self.glyph_button.toggled.connect(lambda on: self.viewer.core and self.viewer.core.set_glyphs_visible(on))
        self.glyph_button.toggled.connect(lambda _on: self.refresh_eyes())
        layout.addWidget(self.glyph_button)
        self.cosmetics_button = pill("Cosmetics", "cosmetics")
        self.cosmetics_button.setObjectName("cosmetics_toggle")
        self.cosmetics_button.setToolTip("Draw cosmetics: weld beads on welded joints and threads on tapped holes, "
                                         "screws and nuts (only drawn: never part of a part, its checks or its "
                                         "STEP) (Ctrl+Shift+W)")
        self.cosmetics_button.setShortcut(QKeySequence("Ctrl+Shift+W"))
        self.cosmetics_button.setChecked(app_settings().value(SETTING_COSMETICS, True, type=bool))
        self.cosmetics_button.toggled.connect(self.set_cosmetics_visible)
        layout.addWidget(self.cosmetics_button)
        self.annotations_button = pill("Dimensions", "dimension")
        self.annotations_button.setObjectName("annotations_toggle")
        self.annotations_button.setToolTip("Draw dimensions and constraints (a target or constraint that no longer "
                                           "holds turns red) (Ctrl+Shift+D)")
        self.annotations_button.setShortcut(QKeySequence("Ctrl+Shift+D"))
        self.annotations_button.setChecked(app_settings().value(SETTING_ANNOTATIONS, True, type=bool))
        self.annotations_button.toggled.connect(self.set_annotations_visible)
        layout.addWidget(self.annotations_button)
        self.references_button = pill("Reference", "reference")
        self.references_button.setObjectName("references_toggle")
        self.references_button.setToolTip("Draw reference geometry: points, axes and planes (yours and the parts' "
                                          "datums) and the primary planes at the origin (Ctrl+Shift+R); ▾ picks "
                                          "which kinds")
        self.references_button.setShortcut(QKeySequence("Ctrl+Shift+R"))
        self.references_button.setChecked(app_settings().value(SETTING_REFERENCES, True, type=bool))
        self.references_button.toggled.connect(self.set_references_visible)
        # ▾: each kind of reference geometry on its own, greyed out while Reference is off
        self.references_menu = QMenu(self.references_button)
        self.references_menu.setObjectName("referencesMenu")
        self.reference_kind_actions: dict[str, MenuCheck] = {}
        for kind, label in REFERENCE_KINDS.items():
            box = MenuCheck(label)
            box.setObjectName(f"reference_kind_{kind}")
            box.setIcon(action_icon(REFERENCE_ICONS[kind]))
            box.setChecked(app_settings().value(f"{SETTING_REFERENCES}/{kind}", True, type=bool))
            box.toggled.connect(lambda on, k=kind: self.set_reference_kind_visible(k, on))
            row = QWidgetAction(self.references_menu)
            row.setDefaultWidget(box)
            self.references_menu.addAction(row)
            self.reference_kind_actions[kind] = box
        self.references_button.setMenu(self.references_menu)
        self.references_button.setPopupMode(QToolButton.ToolButtonPopupMode.MenuButtonPopup)
        self._grey_reference_kinds(self.references_button.isChecked())
        layout.addWidget(self.references_button)
        layout.addSpacing(10)
        layout.addStretch(1)
        bar.drop = [clear, self.flat_button, self.glyph_button, self.cosmetics_button, self.filter_buttons["vertex"],
                    self.filter_buttons["edge"], self.filter_buttons["face"], self.filter_buttons["body"]]
        for btn in bar.pills:  # named in its tooltip, for when the bar is too narrow for the names
            btn.setToolTip(f"{btn.text()}: {btn.toolTip()}" if btn.toolTip() else btn.text())
        return bar

    def set_cosmetics_visible(self, on: bool) -> None:
        """Show or hide every cosmetic (weld beads, threads); remembered across sessions."""
        app_settings().setValue(SETTING_COSMETICS, bool(on))
        if self.viewer.core is not None:
            self.viewer.core.set_cosmetics_visible(on)

    def set_references_visible(self, on: bool) -> None:
        """Show or hide reference geometry: datums, the assembly's points, axes and planes and the primary planes;
        remembered across sessions."""
        app_settings().setValue(SETTING_REFERENCES, bool(on))
        self._grey_reference_kinds(on)
        if self.viewer.core is not None:
            self.viewer.core.set_references_visible(on)
        self.refresh_eyes()

    def _grey_reference_kinds(self, on: bool) -> None:
        """The Reference ▾ menu's items: greyed out while Reference is off (each keeps its own on or off)."""
        for act in self.reference_kind_actions.values():
            act.setEnabled(bool(on))

    def set_reference_kind_visible(self, kind: str, on: bool) -> None:
        """Show or hide one kind of reference geometry (the Reference ▾ menu: primary planes, planes, axes, points
        and lines, part datums); remembered across sessions."""
        app_settings().setValue(f"{SETTING_REFERENCES}/{kind}", bool(on))
        if self.viewer.core is not None:
            self.viewer.core.set_reference_kind_visible(kind, on)
        self.refresh_eyes()

    def set_annotations_visible(self, on: bool) -> None:
        """Show or hide datums, dimensions and constraints; remembered across sessions."""
        app_settings().setValue(SETTING_ANNOTATIONS, bool(on))
        if self.viewer.core is not None:
            self.viewer.core.set_annotations_visible(on)
        self.refresh_eyes()

    # ------------------------------------------------------- dimensions by hand
    def set_dimension_tool(self, on: bool) -> None:
        """The Dimension tool: the user picks what to dimension or constrain. Adding one is direct, one undoable
        step (a dimension never changes geometry); only a driving dimension's new value goes to the agent. It needs
        no part: in an empty project it dimensions the reference geometry (the origin, the primary planes and the
        user's own points, axes, planes and lines)."""
        refused = self._annotation_refusal("Dimensions") if on else None
        if refused:
            self.act_dimension.blockSignals(True)
            self.act_dimension.setChecked(False)
            self.act_dimension.blockSignals(False)
            self.statusBar().showMessage(refused, 8000)
            return
        if on:
            self.set_reference_tool(None)
            if self.act_measure.isChecked():
                self.act_measure.setChecked(False)
            self.mate_bar.withdraw()
            self.selection_bar.hide()
            self.show_annotations("the Dimension tool")
        self.viewer.set_dimension_mode(on)
        self._show_pick_hint()
        self._sync_selection_row()

    def set_measure_tool(self, on: bool) -> None:
        """The Measure tool: the Dimension tool's picks, and what they measure in the Measure bar and the viewport.
        It saves nothing, so it needs no assembly: it measures whatever the viewport shows, also only the reference
        geometry of an empty project."""
        if on and (self.viewer.core is None or self.controller.service is None):
            self.act_measure.blockSignals(True)
            self.act_measure.setChecked(False)
            self.act_measure.blockSignals(False)
            self.statusBar().showMessage("Nothing to measure: open or start a project first", 8000)
            return
        if on:
            if self.act_dimension.isChecked():
                self.act_dimension.setChecked(False)
            self.set_reference_tool(None)
            self.mate_bar.withdraw()
            self.selection_bar.hide()
            self.measure_bar.show_hint()
        else:
            self.measure_bar.hide()
        self.measuring = on
        self.viewer.set_dimension_mode(on)
        self._show_pick_hint()
        self._sync_selection_row()

    def _set_hint(self, text: str | None) -> None:
        core = self.viewer.core
        if core is not None:
            core.set_hint(text)
            core.redraw()

    def _show_pick_hint(self) -> None:
        """The Dimension tool's hint in the viewport's corner, with nothing picked (none for Measure: its bar says)."""
        core = self.viewer.core
        if core is None:
            return
        if self.measuring:
            self.measure_bar.show_hint()
            self._set_hint(None)
        elif core.dimension_mode:
            self._set_hint("Dimension: pick two of a vertex, midpoint, centre, axis, face or datum, or one round face  ·  "
                           "Esc clears  ·  D ends")
        else:
            self._set_hint(None)

    def _draft_hint(self) -> None:
        """The hint while a dimension is placed and typed (``dimension_tool.Draft``)."""
        core = self.viewer.core
        draft = core.snapper.draft if core is not None else None
        if draft is None:
            self._show_pick_hint()
            return
        menu = "right-click: name, tolerance, driving"
        if draft.phase == "place":
            self._set_hint(f"{draft.kind.capitalize()}: move to place it, click to set  ·  {menu}  ·  Enter adds  ·  "
                           "Esc cancels")
        else:
            value = "type the value, " if draft.driving else ""
            self._set_hint(f"{draft.kind.capitalize()}: {value}drag to move  ·  {menu}  ·  Enter adds  ·  Esc cancels")

    def show_annotations(self, why: str) -> None:
        """Turn the view bar's Dimensions display on (the Dimension tool, an added dimension): with it off, a new
        dimension would be saved but never drawn."""
        if not self.annotations_button.isChecked():
            self.annotations_button.setChecked(True)
            self.statusBar().showMessage(f"Dimensions shown for {why} (the view bar's Dimensions, Ctrl+Shift+D)", 8000)

    def clear_dimension_picks(self) -> None:
        """Clear the picks; the bar goes back to saying what to pick while the tool is on."""
        core = self.viewer.core
        if core is not None:
            core.snapper.clear()
            core.redraw()
        if core is not None and core.dimension_mode:
            self._show_pick_hint()
        else:
            self.measure_bar.hide()

    def _annotation_names(self) -> set[str]:
        asm = self.assembly or {}
        ann = asm.get("annotations") or {}
        return ({i["name"] for i in asm.get("instances", [])} | {j["name"] for j in asm.get("joints", [])}
                | {d["name"] for d in ann.get("dimensions") or []} | {c["name"] for c in ann.get("constraints") or []}
                | {r["name"] for r in ann.get("references") or []} | set(BUILTIN))

    def _on_dimension_pick(self, target: dict[str, Any]) -> None:
        from .dimension_tool import Draft, describe, draft_geometry, next_name, offer, tolerances

        core = self.viewer.core
        if core is None:
            return
        if self.measuring:
            self._on_measure_pick()
            return
        if target["component"] and not self._instance_info(target["component"]):
            core.snapper.clear()
            core.redraw()
            self._show_pick_hint()
            self.statusBar().showMessage(f"{target['component']} is not in the assembly: dimensions are between its "
                                         "components", 8000)
            return
        picks = list(core.snapper.picks)
        what = offer(picks, tolerances(), self._moving())
        dim = what.get("dimension")
        geo = draft_geometry(picks, dim) if dim else None
        if geo is None:
            core.snapper.draw()
            if len(picks) == 1:
                self._set_hint(f"{describe(picks[0])}: pick a second vertex, point, edge, face, axis or datum  ·  "
                               "Esc clears")
            else:
                why = what.get("error") or "nothing to measure between these"
                self._set_hint(f"{' and '.join(describe(p) for p in picks)}: {why}  ·  pick again  ·  Esc clears")
            core.redraw()
            return
        # the dimension follows the cursor from where it is now; a click places it, Enter adds it
        core.snapper.draft = Draft(picks, dim, geo, next_name(dim["kind"], self._annotation_names()))
        pos = self.viewer.mapFromGlobal(QCursor.pos())
        r = self.viewer.devicePixelRatioF()
        if self.viewer.rect().contains(pos):
            core.snapper.place_draft(int(pos.x() * r), int(pos.y() * r))
        core.snapper.draw()
        core.redraw()
        self._draft_hint()

    def _on_measure_pick(self) -> None:
        """A Measure pick: what the picks measure, in the bar and as a dashed line with its value; nothing saved."""
        from .dimension_tool import fmt, offer, tolerances

        core = self.viewer.core
        picks = list(core.snapper.picks)
        what = offer(picks, tolerances())
        dim = what.get("dimension") or {}
        core.snapper.preview = ({"points": dim["points"], "text": fmt(dim["value"], dim["unit"])}
                                if dim.get("points") else None)
        core.snapper.draw()
        core.redraw()
        self.measure_bar.show_for(picks, what)

    def _on_annotation_activated(self, key: str) -> None:
        """A row of the model tree's REFERENCES, DIMENSIONS or CONSTRAINTS section: its datum, reference, dimension or
        constraint is selected, as a click on it in the viewport selects it (drawn in the pick colour, in the agent's
        selection; Delete deletes a dimension, constraint or reference; a constraint lights what it relates); with the
        Dimension tool on, a datum or reference is a pick."""
        core = self.viewer.core
        if core is None:
            return
        if not core.dimension_mode or key.startswith(("dimension:", "constraint:")):
            self.select_annotation(key)
            return
        if not key.startswith(("datum:", "reference:")):
            return
        if key.startswith("reference:"):
            from .reference_tool import reference_target, shown_references

            found = dict(shown_references(core)).get(key.split(":", 1)[1])
            target = reference_target(key.split(":", 1)[1], found) if found else None
        else:
            inst, _, name = key.split(":", 1)[1].partition("/")
            target = core.snapper.datum_target(inst, name)
        if target is not None:
            core.snapper.pick(target)
            core.snapper.draw()
            core.redraw()
            self._on_dimension_pick(target)

    def add_dimension(self, spec: dict[str, Any], after: Callable[[], None] | None = None,
                      on_added: Callable[[dict[str, Any]], None] | None = None) -> None:
        """A dimension into assembly.py (the Dimension tool's Enter, a pair's Distance… or Angle…), one undoable step
        (no agent: no geometry changes); ``spec["at"]``, where its value sits, in its first ref's component's
        coordinates."""
        service = self.controller.service
        if service is None:
            return
        kind = spec["kind"]
        kind = None if kind == ("distance" if spec.get("b") else "diameter") else kind
        what = "driving" if spec.get("value") is not None else "variable"

        def done(out: dict[str, Any]) -> None:
            d = out.get("dimension") or {}
            self.show_annotations("the new dimension")
            self.statusBar().showMessage(f"Added {what} dimension {spec['name']}: {d.get('text', '?')} (drag its value to "
                                         "move it, double-click to change it, right-click for more)" + self._moved_suffix(), 8000)
            self.clear_dimension_picks()
            if after is not None:
                after()
            if on_added is not None:
                on_added(out)

        self.controller.run_async(service.add_dimension, spec["name"], spec["a"], spec.get("b"), kind=kind,
                                  value=spec.get("value"), tol=spec.get("tol"), at=spec.get("at"), direct=True,
                                  busy="Adding the dimension…", on_done=done)

    def add_draft(self) -> None:
        """Enter on the Dimension tool's draft: add it where it was placed. A driving one holds what it measures; a
        value typed that differs is its new value: on the assembly's own reference geometry it is saved as typed (the
        solver moves the reference), else it is the agent's change after the dimension is added, as Edit value… sets
        one (``edit_dimension_value``)."""
        from .dimension_tool import anchor_instance, ref_of

        core = self.viewer.core
        draft = core.snapper.draft if core is not None else None
        if draft is None:
            return
        typed = draft.edit.value() if draft.driving else None
        if draft.driving and typed is None:
            self.statusBar().showMessage(f"{draft.edit.text!r} is not a number: type the value, or Esc", 8000)
            return
        refs = [ref_of(p) for p in draft.picks]
        at = None
        if draft.place is not None:
            at = [round(v, 2) for v in core.to_local(anchor_instance(draft.picks), draft.place)]
        new_value = typed if draft.driving and draft.edit.changed() else None
        # a value typed on a dimension of something the solver moves (the assembly's own reference geometry, a
        # component with freedom left) places it: no part changes, so it is saved as typed (one step; refused if the
        # component cannot move so it holds); on fixed parts it is the agent's change, after
        from .constrain import moves

        moving = self._moving()
        floats = moves(draft.picks, moving)
        value = (new_value if new_value is not None and floats else round(draft.dim["value"], 4)) if draft.driving \
            else None
        if floats:
            new_value = None
        spec = {"name": draft.name, "kind": draft.kind, "a": refs[0], "b": refs[1] if len(refs) > 1 else None,
                "value": value, "tol": draft.tol if draft.driving else None, "at": at}
        core.snapper.draft = None  # added: the kernel's draws it from now
        core.snapper.draw()
        core.redraw()

        def added(out: dict[str, Any]) -> None:
            if new_value is not None:
                self.edit_dimension_value(spec["name"], new_value, out.get("dimension"))

        self.add_dimension(spec, on_added=added)

    def draft_menu(self, pos) -> QMenu | None:
        """Right-click with a draft dimension: Name…, its tolerance (the default and the ISO 2768-1 classes at its
        size), Driving or Variable, Cancel."""
        from .dimension_tool import tolerance_choices, tolerances

        core = self.viewer.core
        draft = core.snapper.draft if core is not None else None
        if draft is None:
            return None
        menu = QMenu(self)
        menu.setObjectName("draftMenu")
        menu.addAction(f"Name… ({draft.name})", self._name_draft).setObjectName("draftName")
        tol_menu = menu.addMenu("Tolerance")
        tol_menu.setObjectName("draftTolerance")
        tol_menu.setEnabled(draft.driving)
        default = tolerances()
        group = QActionGroup(tol_menu)
        for choice in tolerance_choices(draft.kind, draft.size(), default):
            act = tol_menu.addAction(choice["label"])
            act.setCheckable(True)
            act.setEnabled(choice["tol"] is not None)
            act.setChecked(choice.get("default", False) if draft.tol is None else (
                choice["tol"] is not None and not choice.get("default") and abs(choice["tol"] - draft.tol) < 1e-9))
            group.addAction(act)
            act.triggered.connect(lambda _=False, t=choice["tol"], dflt=choice.get("default", False):
                                  self._set_draft(tol=None if dflt else t))
        menu.addSeparator()
        for label, driving in (("Driving", True), ("Variable (display only)", False)):
            act = menu.addAction(label, lambda d=driving: self._set_draft(driving=d))
            act.setCheckable(True)
            act.setChecked(draft.driving == driving)
        menu.addSeparator()
        menu.addAction("Cancel (Esc)", self.clear_dimension_picks)
        if pos is not None:
            menu.popup(pos)
        return menu

    def _set_draft(self, **changes: Any) -> None:
        core = self.viewer.core
        draft = core.snapper.draft if core is not None else None
        if draft is None:
            return
        for key, value in changes.items():
            setattr(draft, key, value)
        core.snapper.draw_draft()
        core.redraw()
        self._draft_hint()
        self.viewer.setFocus()

    def _name_draft(self, name: str | None = None) -> bool:
        """Name… on the draft's menu: a name not used in the assembly (lowercase letters, digits and _)."""
        from ..assembly.model import NAME_RE

        core = self.viewer.core
        draft = core.snapper.draft if core is not None else None
        if draft is None:
            return False
        if name is None:
            name, ok = QInputDialog.getText(self, "Name the dimension", "Name (lowercase letters, digits and _):",
                                            text=draft.name)
            if not ok:
                return False
        name = name.strip()
        if not NAME_RE.match(name) or (name != draft.name and name in self._annotation_names()):
            self.statusBar().showMessage(f"{name!r}: a name is lowercase letters, digits and _, starting with a letter, "
                                         "and not one the assembly uses", 8000)
            return False
        self._set_draft(name=name)
        return True

    def move_dimension(self, name: str, world: list[float]) -> None:
        """A saved dimension's tag dragged and left at ``world``: its new place in assembly.py (``at=``, in its first
        ref's component's coordinates), one undoable step, nothing it measures changed."""
        service = self.controller.service
        core = self.viewer.core
        d = self._annotation("dimensions", name)
        if service is None or core is None or not d or not d.get("anchors"):
            return
        at = [round(v, 2) for v in core.to_local(d["anchors"][0][0], world)]
        self.controller.run_async(service.place_dimension, name, at, busy=f"Moving {name}…",
                                  on_done=lambda _out: self.statusBar().showMessage(
                                      f"Moved {name} (Undo, Ctrl+Z, puts it back)", 6000))

    def start_value_edit(self, name: str) -> bool:
        """Type dimension ``name``'s value on its tag in the viewport (a double-click on it, or Edit value…): Enter
        sets it (``_value_entered``), Esc leaves it. Whether it is drawn to type on."""
        from .dimension_tool import ValueEdit

        core = self.viewer.core
        d = self._annotation("dimensions", name)
        if core is None or not d or f"dimension:{name}" in self.hidden or name not in core.annotations.drawn[
                "dimensions"]:
            return False
        value = d.get("target", d.get("value"))
        if value is None:
            return False
        core.annotations.editing = {"name": name, "edit": ValueEdit(float(value), d.get("unit", "mm"))}
        core.annotations.draw()
        core.redraw()
        self.viewer.setFocus()
        self.statusBar().showMessage(f"{name}: type its value, Enter sets it, Esc leaves it", 8000)
        return True

    def _value_entered(self, name: str, value: float) -> None:
        """Enter on a dimension's value typed in the viewport: the value it holds already changes nothing; a variable
        one's measured value makes it driving; any other is a new value (``edit_dimension_value``)."""
        d = self._annotation("dimensions", name)
        service = self.controller.service
        if not d or service is None:
            return
        if "target" in d and abs(d["target"] - value) < 1e-9:
            return
        if "target" not in d and d.get("value") is not None and abs(round(d["value"], 4) - value) < 1e-9:
            self.controller.run_async(service.set_dimension, name, busy="Making it driving…")
            return
        self.edit_dimension_value(name, value)

    def constrain_pair(self, kind: str, name: str) -> None:
        """A constraint from the selection bar between the two selected references (a symmetric one: the two and
        their mirror, three selected): straight into assembly.py, one undoable step and no agent (the Dimension tool's
        way); the solver moves the reference so it holds, and one that over-defines it is refused and undone."""
        service = self.controller.service
        pair = self.pair
        if service is None or not pair or len(pair["refs"]) != (3 if kind == "symmetric" else 2):
            return
        a, b = pair["refs"][:2]
        about = pair["refs"][2] if kind == "symmetric" else None
        opt = next((c for c in (pair.get("offer") or {}).get("constraints") or [] if c["kind"] == kind), {})
        label = opt.get("label", kind)
        keep = [r["id"] for r in self.selection_bar.refs]
        what = f" about {pair['names'][2]}" if about is not None else ""
        if opt.get("agent"):  # two fixed things that do not hold it now: the agent changes the model (a shortcut)
            args = {"name": name, "kind": kind, "a": a, "b": b, **({"about": about} if about is not None else {})}
            self.send_shortcut(f"Make {pair['names'][0]} {label.lower()} {pair['names'][1]}{what}: add constraint "
                               f"{name} and change the model so it holds", "add_constraint", args, "constraint",
                               refs=self.selection_bar.refs)
            return

        def done(out: dict[str, Any]) -> None:
            self.show_annotations("the new constraint")
            self.statusBar().showMessage(f"Added constraint {name}: {pair['names'][0]} {label.lower()} "
                                         f"{pair['names'][1]}{what} (Undo, Ctrl+Z, takes it back)" + self._moved_suffix(), 8000)
            self._reselect(keep)

        self.controller.run_async(service.add_constraint, name, kind, a, b, about=about, direct=True,
                                  busy="Adding the constraint…", on_done=done)

    def start_symmetric(self) -> None:
        """The pair's Symmetric…: the next click on a plane, axis or line (a primary plane, a reference, a part's
        datum) is the mirror, and the constraint is added at once (Scratchpad mockup "Symmetric constraint", Q2 A).
        Esc, or a click on anything else, cancels."""
        core = self.viewer.core
        if core is None or not self.pair or len(self.pair["refs"]) != 2:
            return
        self.symmetric_pending = True
        core.mirror_pick = True
        core.set_mark_hover(None)
        core.context.MoveTo(-10000, -10000, core.view, False)
        core.redraw()
        self.selection_bar.show_mirror_prompt()

    def _add_symmetric(self, got: dict[str, Any]) -> None:
        from .bridge_panels import _next_name

        if got["existing"].get("symmetric"):
            self.statusBar().showMessage(f"{got['existing']['symmetric']} already holds them symmetric about "
                                         f"{got['names'][2]}", 8000)
        elif not (got.get("offer") or {}).get("constraints"):
            self.statusBar().showMessage(f"{got['names'][0]} and {got['names'][1]} are not symmetric about "
                                         f"{got['names'][2]}, and none of them can move", 8000)
        else:
            self.constrain_pair("symmetric", _next_name("symmetric", self._annotation_names()))

    def dimension_pair(self, spec: dict[str, Any]) -> None:
        """A driving distance or angle from the selection bar between the two selected references: the value places
        the reference (no agent, one undoable step)."""
        pair = self.pair
        if not pair or len(pair["refs"]) != 2:
            return
        keep = [r["id"] for r in self.selection_bar.refs]
        dim = next((d for d in (pair.get("offer") or {}).get("dimensions") or [] if d["kind"] == spec["kind"]), None)
        from .constrain import moves
        from .dimension_tool import tolerances

        tol = tolerances()["constraint_angle" if spec["kind"] == "angle" else "constraint_distance"]
        if dim is not None and not moves(self.selection_bar.refs, self._moving()) and abs(
                spec["value"] - dim["value"]) > tol:
            # nothing the solver moves, and a new value: the agent changes the model so it holds (as Edit value…)
            unit = "°" if spec["kind"] == "angle" else " mm"
            self.send_shortcut(f"Set the {spec['kind']} {pair['names'][0]} ↔ {pair['names'][1]} to {spec['value']:g}"
                               f"{unit}: add dimension {spec['name']} and change the model so it holds",
                               "add_dimension", {"name": spec["name"], "a": pair["refs"][0], "b": pair["refs"][1],
                                                 "kind": spec["kind"], "value": spec["value"]}, "dimension",
                               refs=self.selection_bar.refs)
            return
        self.add_dimension({"name": spec["name"], "kind": spec["kind"], "a": pair["refs"][0], "b": pair["refs"][1],
                            "value": spec["value"], "tol": None}, after=lambda: self._reselect(keep))

    def _reselect(self, keys: list[str]) -> None:
        """After an add from the selection bar: while the pair is still what is selected, show it again with what the
        new solve says (the constraint now added, where the references moved). A selection made meanwhile stays."""
        core = self.viewer.core
        if core is None:
            return
        parts = [k.split("/") for k in keys if ":" not in k]  # a part's face, edge or vertex: component/topology/n
        if parts and core.marks == [k for k in keys if ":" in k] and not any(
                r.get("topology") in ("face", "edge", "vertex", "body") for r in core.selection()):
            # the scene shown again after the add cleared the bodies' selection: the pair's faces, edges, vertices back
            for name, topo, index in parts:
                core.select_sub(name, topo, int(index))
            core.context.UpdateCurrentViewer()
        if [r.get("id") for r in core.selection()] != keys:
            return
        self.viewer._sync_marks()
        self.viewer.selectionChanged.emit(core.selection())

    def _annotation(self, table: str, name: str) -> dict[str, Any] | None:
        ann = (self.assembly or {}).get("annotations") or {}
        return next((x for x in ann.get(table) or [] if x["name"] == name), None)

    def annotation_menu(self, key: str, pos) -> QMenu | None:
        """Right-click on a dimension, constraint, reference or datum (on it in the viewport, its row in the model
        tree): make a dimension driving or variable, edit its value (a shortcut: the agent changes the model to hold
        it), rename or remove it. A datum is in its part's code: renaming or deleting one that nothing uses is a
        shortcut to the agent."""
        kind, _, name = key.partition(":")
        service = self.controller.service
        if service is None or kind not in ("dimension", "constraint", "reference", "datum"):
            return None
        menu = QMenu(self)
        menu.setObjectName("annotationMenu")
        self._hide_action(menu, key)
        if _builtin_or_end(key):  # the Origin, a primary plane, a line's end: Hide, nothing else
            if pos is not None:
                menu.popup(pos)
            return menu
        menu.addSeparator()
        if kind == "datum":
            return self._datum_menu(menu, key, pos)
        if kind == "dimension":
            d = self._annotation("dimensions", name) or {}
            unit = "°" if d.get("unit") == "deg" else " mm"
            if d.get("status") == "reference" or "target" not in d:
                if d.get("value") is not None:
                    menu.addAction(f"Make driving (hold {d['value']:g}{unit})",
                                   lambda: self.controller.run_async(service.set_dimension, name,
                                                                     busy="Making it driving…"))
            else:
                menu.addAction("Edit value…", lambda: self.start_value_edit(name) or self.edit_dimension_value(name))
                menu.addAction("Make variable (display only)",
                               lambda: self.controller.run_async(service.set_dimension, name, variable=True,
                                                                 busy="Making it variable…"))
        from ..assembly.references import named

        unnamed = kind == "reference" and not named(name)
        menu.addAction("Name…" if unnamed else "Rename…", lambda: self.rename_annotation(name))
        delete = menu.addAction("Delete", lambda: self.delete_annotation(key))
        delete.setShortcut(QKeySequence.StandardKey.Delete)  # shown in the menu; the tree and the viewport take the key
        delete.setShortcutVisibleInContextMenu(True)
        if pos is not None:
            menu.popup(pos)
        return menu

    # ------------------------------------------------------------------ hide and show
    def _hidden_marks(self) -> set[str]:
        """Layer part focus over the user's eyes, without saving it or changing Show all hidden's count."""
        hidden = {k for k in self.hidden if not k.startswith(("part:", "section:"))}
        names = (self.showing_me or {}).get("focus_parts")
        if self.isolated is not None:
            names = [self.isolated["name"]]
        if names and self.diff is None:
            related = related_keys((self.assembly or {}).get("annotations"), names)
            keep = {self.tree.chain_rows.get(k, k) for k in related}
            # Loose parts have datums on their scene items even without an assembly.
            marks = set(self.tree.dim_labels)
            for item in self.scene_items:
                keys = {f"datum:{item.name}/{d}" for d in item.datums}
                marks.update(keys)
                if item.name in names:
                    keep.update(keys)
            hidden.update(marks - keep)
        return hidden

    def _hidden_parts(self) -> bool:
        return any(k.startswith("part:") or k == visibility.PARTS for k in self.hidden)

    def _view_root(self) -> Path | None:
        service = self.controller.project_service  # the project's, also while a task's sandbox is open
        return service.root if service is not None else None

    def hide_key(self, key: str) -> str:
        """What hiding ``key`` hides: a reference line's end or segment, its line (its chain's row)."""
        if key.startswith("reference:") and "/" in key:
            key = key.split("/", 1)[0]
        core = self.viewer.core
        return (core.annotations.chain_key(key) or key) if core is not None else key

    def hide_label(self, key: str) -> str:
        """A hidden thing's name as menus say it: "bracket", "pivot", "Top"."""
        from ..assembly.references import PRIMARY

        kind, _, name = self.hide_key(key).partition(":")
        if kind == "reference" and name in PRIMARY:
            return PRIMARY[name]["label"]
        if kind == "reference" and name == "origin":
            return "Origin"
        return name.split("/", 1)[-1] if kind == "datum" else name

    def set_hidden(self, keys: set[str], *, isolation_changed: bool = False) -> None:
        """Hide exactly ``keys`` (``visibility``'s): saved in the project's .gusset/view.json, the viewport and the
        tree's eyes updated. Never a project change: no undo step, nothing sent to the agent."""
        keys = set(keys)
        if keys == self.hidden and not isolation_changed:
            return
        parts = any(k.startswith("part:") or k == visibility.PARTS for k in keys ^ self.hidden)
        self.hidden = keys
        if parts and not isolation_changed and self.isolated is not None and not self.isolated["hid"] & keys:
            self.isolated = None  # nothing Isolate hid is hidden any more
        if self.diff is None:  # a diff's own hidden parts last only while it shows
            visibility.save(self._view_root(), keys)
        core = self.viewer.core
        if core is not None:
            core.set_hidden(self._hidden_marks(), redraw=False)
            if parts and self.diff is None:
                self._display()  # the parts left out of the scene, or back in it
            elif parts:
                self._apply_diff()  # the diff's builds and the scene's parts it hides, or shows again
            else:
                core.redraw()
            self.viewer._sync_marks()
            self.viewer.selectionChanged.emit(core.selection())
        self.refresh_eyes()

    def hide(self, keys) -> None:
        self.set_hidden(self.hidden | {self.hide_key(k) for k in keys})

    def show_hidden(self, keys) -> None:
        self.set_hidden(self.hidden - {self.hide_key(k) for k in keys})

    def show_all_hidden(self) -> None:
        """Everything hidden one at a time comes back (the view-bar pills stay as they are)."""
        isolated = self.isolated is not None
        self.isolated = None
        self.set_hidden(set(), isolation_changed=isolated)

    def hidden_count(self) -> int:
        """How many things in the model are hidden one at a time (the PARTS section's eye counts as one)."""
        return len(self.hidden & (set(self.tree.eye_rows()) | self._part_keys()))

    def _part_keys(self) -> set[str]:
        """Every part's hide key: the tree's parts, and in a diff the instances it draws (a removed one too)."""
        keys = {k for k in self.tree.eye_rows() if k.startswith("part:")}
        for b in ((self.diff or {}).get("spec") or {}).get("bodies") or []:
            if b.get("instance"):
                keys.add(f"part:{b['instance']}")
        return keys

    def _diff_user_hidden(self) -> list[str]:
        """The instances the user hid in the diff (``set_diff``'s ``user_hidden``)."""
        names = {k.partition(":")[2] for k in self._part_keys() | self.hidden if k.startswith("part:")}
        return sorted(n for n in names if visibility.part_hidden(self.hidden, n))

    def isolate(self, name: str) -> None:
        """Only this part shows: every other part is hidden (right-click → Unisolate brings back what it hid; in a
        diff, the diff's parts)."""
        others = {k for k in self._part_keys() if k != f"part:{name}"}
        hid = (others - self.hidden) | (self.isolated["hid"] if self.isolated is not None else set())
        self.isolated = {"name": name, "hid": hid - {f"part:{name}"}}
        self.set_hidden((self.hidden - {f"part:{name}", visibility.PARTS}) | others, isolation_changed=True)
        self.statusBar().showMessage(f"{name} isolated: {len(others)} other part{'s' if len(others) != 1 else ''} "
                                     "hidden (right-click → Unisolate)", 8000)

    def unisolate(self) -> None:
        """Show again the parts Isolate hid (what was hidden before it stays hidden)."""
        if self.isolated is None:
            return
        name, hid = self.isolated["name"], self.isolated["hid"]
        self.isolated = None
        self.set_hidden(self.hidden - hid, isolation_changed=True)
        self.statusBar().showMessage(f"{name} no longer isolated", 4000)

    def toggle_visibility(self, key: str) -> None:
        """A click on a tree row's eye: hide or show it. A section's eye is its view-bar pill (JOINTS: Joint axes,
        REFERENCES: Reference, DIMENSIONS and CONSTRAINTS: Dimensions), the big switch: each thing hidden under it
        stays hidden when it comes back. PARTS has no pill: its eye hides every part the same way."""
        pills = {"section:joints": self.glyph_button, "section:references": self.references_button,
                 "section:dimensions": self.annotations_button, "section:constraints": self.annotations_button}
        if key in pills:
            pills[key].toggle()
            return
        if key in self.hidden:
            self.show_hidden([key])
        else:
            self.hide([key])

    def hide_selection(self) -> None:
        """H: hide what is selected (the parts of the picked bodies, faces and edges, and the picked datums,
        references, dimensions, constraints and joint glyphs)."""
        core = self.viewer.core
        if core is None:
            return
        keys = {f"part:{r['component']}" for r in core.selection()
                if r.get("topology") not in MARKS and r.get("component")} | set(core.marks)
        if keys:
            self.hide(keys)
            names = ", ".join(sorted(self.hide_label(k) for k in keys))
            self.statusBar().showMessage(f"Hidden: {names} (right-click → Show all hidden, or the tree's eye)", 6000)

    def _hide_action(self, menu: QMenu, key: str) -> None:
        act = menu.addAction(action_icon("hide"), f"Hide {self.hide_label(key)}", lambda: self.hide([key]))
        act.setShortcut(QKeySequence("H"))  # shown in the menu; the viewport and the tree take the key
        act.setShortcutVisibleInContextMenu(True)

    def scene_menu(self, key: str, pos) -> QMenu | None:
        """Right-click on a part or a joint's glyph (in the viewport or its tree row): Hide, Isolate (a part), Show all
        hidden; on nothing: Show all hidden, when something is."""
        menu = QMenu(self)
        menu.setObjectName("sceneMenu")
        kind, _, name = key.partition(":")
        same = self.isolated is not None and key == f"part:{self.isolated['name']}"
        if self.isolated is not None and not same:
            menu.addAction(action_icon("isolate"), f"Unisolate {self.isolated['name']}", self.unisolate)
            menu.addSeparator()
        if kind in ("part", "joint") and name:
            self._hide_action(menu, key)
            if same:
                menu.addAction(action_icon("isolate"), "Unisolate", self.unisolate)
            elif kind == "part":
                menu.addAction(action_icon("isolate"), f"Isolate {name}", lambda: self.isolate(name))
            menu.addSeparator()
        n = self.hidden_count()
        if not n and menu.isEmpty():
            menu.deleteLater()
            return None
        show = menu.addAction(action_icon("show"), f"Show all hidden ({n})", self.show_all_hidden)
        show.setEnabled(bool(n))
        if pos is not None:
            menu.popup(pos)
        return menu

    def refresh_eyes(self) -> None:
        """Each tree row's eye: crossed out when hidden, greyed while its view-bar pill (or Reference ▾ kind, or the
        PARTS eye) hides its whole kind."""
        if not hasattr(self, "references_button"):  # the view bar is not made yet
            return
        self.tree.set_isolated(self.isolated["name"] if self.isolated else None)
        refs = {r["name"]: r for r in ((self.assembly or {}).get("annotations") or {}).get("references") or []}
        pills = {"joint": (self.glyph_button, "Joint axes"), "dimension": (self.annotations_button, "Dimensions"),
                 "constraint": (self.annotations_button, "Dimensions"),
                 "datum": (self.references_button, "Reference"), "reference": (self.references_button, "Reference")}
        sections = {"section:joints": pills["joint"], "section:references": pills["reference"],
                    "section:dimensions": pills["dimension"], "section:constraints": pills["constraint"]}
        for key in self.tree.eye_rows():
            kind, _, name = key.partition(":")
            if kind == "section":
                pill, label = sections.get(key, (None, ""))
                if pill is None:
                    hidden = key in self.hidden
                    tip = "Show every part (each keeps its own eye)" if hidden else "Hide every part"
                else:
                    hidden = not pill.isChecked()
                    tip = (f"{label} in the view bar: {'off' if hidden else 'on'}. Click to turn it "
                           f"{'on' if hidden else 'off'} (each row keeps its own eye)")
                self.tree.set_eye(key, hidden, False, tip)
                continue
            hidden = key in self.hidden
            off, why = False, ""
            if kind == "part" and visibility.PARTS in self.hidden:
                off, why = True, "PARTS is hidden (its eye)"
            elif kind in pills:
                pill, label = pills[kind]
                kind_item = ("primary" if name in BUILTIN else
                             "datums" if kind == "datum" else
                             REFERENCE_KIND.get((refs.get(name) or {}).get("kind", ""), "") if kind == "reference"
                             else "")
                box = self.reference_kind_actions.get(kind_item)
                if not pill.isChecked():
                    off, why = True, f"{label} is off in the view bar"
                elif box is not None and not box.isChecked():
                    off, why = True, f"{box.text()} is off in Reference ▾"
            verb = "Show" if hidden else "Hide"
            tip = f"{verb} {self.hide_label(key)} in the viewport" + (f" ({why}: it shows when that is on)" if off
                                                                        else "")
            self.tree.set_eye(key, hidden, off, tip)

    def _datum(self, key: str) -> dict[str, Any] | None:
        """A datum's entry (``datum:<instance>/<name>``): its instance, source part or component, name and kind."""
        inst, _, name = key.partition(":")[2].partition("/")
        ann = (self.assembly or {}).get("annotations") or {}
        return next((d for d in ann.get("datums") or [] if d["instance"] == inst and d["name"] == name), None)

    def datum_users(self, key: str) -> list[str]:
        """The joints, dimensions and constraints in assembly.py that use this datum (on any instance of its part)."""
        from ..assembly import datums

        d, service = self._datum(key), self.controller.service
        if d is None or service is None or not service.has_assembly():
            return []
        try:
            return datums.users(service._source_text(), d["source"], d["name"])
        except Exception:  # noqa: BLE001 - an assembly.py that does not parse: the agent's tool says why
            return []

    def _datum_menu(self, menu: QMenu, key: str, pos) -> QMenu | None:
        d = self._datum(key)
        if d is None:
            return None
        used = self.datum_users(key)
        if used:
            note = menu.addAction(f"Used by {', '.join(used)}")
            note.setEnabled(False)
        rename = menu.addAction("Rename…", lambda: self.rename_datum(key))
        delete = menu.addAction("Delete", lambda: self.delete_annotation(key))
        delete.setShortcut(QKeySequence.StandardKey.Delete)
        delete.setShortcutVisibleInContextMenu(True)
        for action in (rename, delete):
            action.setEnabled(not used)
            if used:
                action.setToolTip(f"{d['name']} is used by {', '.join(used)}: remove or change those first")
        menu.setToolTipsVisible(True)
        if pos is not None:
            menu.popup(pos)
        return menu

    def rename_datum(self, key: str, new_name: str | None = None) -> bool:
        """Rename a datum nothing uses: a shortcut, the agent renames its DATUMS entry (``rename_datum``)."""
        d = self._datum(key)
        if d is None:
            return False
        used = self.datum_users(key)
        if used:
            self.statusBar().showMessage(f"{d['name']} is used by {', '.join(used)}: remove or change those first",
                                         8000)
            return False
        if new_name is None:
            new_name, ok = QInputDialog.getText(self, f"Rename {d['name']}", f"New name for datum {d['name']} of "
                                                f"{d['source']}:", text=d["name"])
            if not ok:
                return False
        new_name = new_name.strip()
        if not new_name or new_name == d["name"]:
            return False
        return self.send_shortcut(f"Rename datum {d['name']} of {d['source']} to {new_name}", "rename_datum",
                                  {"part": d["source"], "name": d["name"], "new_name": new_name}, "datum")

    def select_annotation(self, key: str | None) -> None:
        """Select a datum, reference, dimension, constraint or joint (its key; its tree row), as a click on it in the
        viewport does: drawn in the pick colour, its row selected, in the selection the agent gets, and Delete deletes
        a dimension, constraint or reference. None: select none of them."""
        core = self.viewer.core
        if key and not key.startswith("joint:"):
            self.end_show_me()  # picking another row ends a joint's Show me, as a part's row does
            self.viewer.clear_highlight()
        if key:
            self.viewer.select_mark(key)
        elif core is not None and core.marks:
            core.set_marks([])
            core.redraw()
            self.viewer._sync_marks()
            self.viewer.selectionChanged.emit(core.selection())
        self._on_mark_clicked(key)

    def _on_mark_clicked(self, key: str | None) -> None:
        """A datum, reference, dimension, constraint or joint was selected (its key; None: a click elsewhere): its
        row in the model tree, and what it is in the status bar; a joint's Show me (its two components)."""
        if not key:
            return
        self.tree.select_annotation(key)
        kind, _, name = key.partition(":")
        if kind == "joint":
            self._show_joint(name)
            return
        if self.pair is not None and len(self.pair["names"]) == 2:
            self.statusBar().showMessage(f"{' and '.join(self.pair['names'])}: pick a constraint in the bar below; "
                                         "a click on empty space clears", 8000)
            return
        if kind == "datum":
            inst, _, datum = name.partition("/")
            self.statusBar().showMessage(f"Datum {datum} of {inst}: selected for the agent; right-click to rename or "
                                         "delete it; click a reference to constrain them", 8000)
            return
        if _builtin_or_end(key):
            self.tree.select_annotation(key.split("/", 1)[0])
            self.statusBar().showMessage(f"{(self.pair or {}).get('names', [name])[0]}: selected; click another "
                                         "reference, datum, plane, the Origin, or a part's face, edge or vertex to "
                                         "constrain them", 8000)
            return
        what = f"{kind.capitalize()} {name}"
        if kind == "reference":
            from ..assembly.references import named, title

            lines = core.annotations.chain_lines(key) if (core := self.viewer.core) is not None else []
            ref = self._annotation("references", name) or {}
            label = name if named(name) else None
            if len(lines) > 1:
                what = f"Line {label or ''} of {len(lines)} segments".replace("  ", " ")
            elif label is None:
                what = f"{title(ref.get('kind', 'reference'))} ({name})"
        self.statusBar().showMessage(f"{what}: selected for the agent; Delete deletes it, right-click for more",
                                     8000)

    def delete_annotation(self, key: str) -> None:
        """Delete a dimension, constraint or reference point, axis or plane (with what measures to it), the user's or the
        agent's: one undoable step (Undo brings it back). A datum belongs to its part's code: one that nothing uses is
        deleted by the agent (a shortcut, in a task the user reviews)."""
        kind, _, name = key.partition(":")
        service = self.controller.service
        if service is None:
            return
        if kind == "datum":  # in its part's code: a shortcut, the agent removes its DATUMS entry
            d = self._datum(key)
            used = self.datum_users(key) if d else []
            if d is None or used:
                if d is not None:
                    self.statusBar().showMessage(f"{d['name']} is used by {', '.join(used)}: remove or change those "
                                                 "first", 8000)
                return
            self.send_shortcut(f"Delete datum {d['name']} of {d['source']}", "remove_datum",
                               {"part": d["source"], "name": d["name"]}, "datum")
            return
        if kind not in ("dimension", "constraint", "reference"):
            return
        if _builtin_or_end(key):
            self.statusBar().showMessage(f"{name.replace('/', ' ')} cannot be deleted: "
                                         + ("select the line to delete it" if "/" in name else
                                            "the Origin and the primary planes are built in"), 8000)
            return

        names = [name]
        core = self.viewer.core
        if kind == "reference" and core is not None:  # a chain of lines: all of them, one undoable step
            names = [r["name"] for r in core.annotations.chain_lines(key)] or [name]
        what = f"the line of {len(names)} segments" if len(names) > 1 else f"{kind} {name}"

        def done(_out: dict[str, Any]) -> None:
            if self.viewer.selected_annotation == key:
                self.select_annotation(None)
            self.statusBar().showMessage(f"Deleted {what} (Undo, Ctrl+Z, brings it back)", 8000)

        self.controller.run_async(service.remove, names if len(names) > 1 else name, busy=f"Deleting {name}…",
                                  on_done=done)

    def edit_dimension_value(self, name: str, value: float | None = None, d: dict[str, Any] | None = None) -> bool:
        """A driving dimension's new value. On one that places the assembly's reference geometry (its ``drives``),
        it acts directly: the reference moves, no part changes. Otherwise it is a shortcut: the agent sets it and
        changes the model so it holds, in a task the user reviews. ``d``: the dimension as measured (else the
        assembly's)."""
        d = d or self._annotation("dimensions", name)
        if d is None:
            return False
        unit = "°" if d.get("unit") == "deg" else " mm"
        direct = bool(d.get("drives"))
        if value is None:
            what = (f"{', '.join(d['drives'])} moves so it holds" if direct else
                    "the agent changes the model so it holds")
            value, ok = QInputDialog.getDouble(self, f"Edit {name}", f"{name} ({unit.strip()}): {what}",
                                               float(d.get("target", d.get("value", 0.0))), -1e6, 1e6, 4)
            if not ok:
                return False
        if direct:
            service = self.controller.service
            if service is None:
                return False
            self.controller.run_async(service.set_dimension, name, value, busy=f"Setting {name}…",
                                      on_done=lambda _out: self.statusBar().showMessage(
                                          f"{name} = {value:g}{unit}: {', '.join(d['drives'])} moved", 8000))
            return True
        return self.send_shortcut(f"Set {name} to {value:g}{unit}: change the model so it holds", "set_dimension",
                                  {"name": name, "value": value}, "dimension")

    def rename_annotation(self, name: str, new_name: str | None = None) -> None:
        service = self.controller.service
        if service is None:
            return
        if new_name is None:
            from ..assembly.references import named

            ref = self._annotation("references", name)
            if ref is not None and not named(name):  # an unnamed reference: its name box starts empty
                what = "line" if ref.get("chain") else ref.get("kind", "reference")
                new_name, ok = QInputDialog.getText(self, f"Name this {what}", "Name (shown in the viewport):")
            else:
                new_name, ok = QInputDialog.getText(self, f"Rename {name}", "New name:", text=name)
            if not ok or not new_name.strip() or new_name.strip() == name:
                return
        self.controller.run_async(service.rename_annotation, name, new_name.strip(), busy="Renaming…")

    # ------------------------------------------------------- reference geometry
    def _build_reference_actions(self, bar: QToolBar) -> None:
        """Point, Axis, Plane and Line on the main toolbar: the assembly's reference geometry, each placed
        from a primary plane (app/reference_tool.py)."""
        bar.addSeparator()
        self.reference_actions: dict[str, QAction] = {}
        tips = {"point": "Add reference points: pick a primary plane (the view turns square to it), then each click "
                         "adds a point, snapped to what crosses the plane; they float on it until dimensions place them",
                "axis": "Add reference axes: pick a primary plane (the view turns square to it), then each click adds "
                        "an axis square to it or in it, snapped to what crosses the plane; dimensions place them",
                "plane": "Add a reference plane: pick a primary plane; it floats parallel to it (or tilting) until "
                         "dimensions place it",
                "line": "Draw reference lines: pick a primary plane (the view turns square to it), then click point "
                        "after point, each click a line to the next; a point snaps to what crosses the plane and "
                        "stays joined to it; double-click ends. Dimensions place the lines"}
        for kind in ("point", "axis", "plane", "line"):
            act = QAction(action_icon(kind), kind.capitalize(), self, checkable=True)
            act.setObjectName(f"reference_{kind}")
            act.setToolTip(tips[kind] + " (Esc ends)")
            act.toggled.connect(lambda on, k=kind: self.set_reference_tool(k if on else None, toggled=k))
            bar.addAction(act)
            bar.widgetForAction(act).setObjectName(f"reference_{kind}_button")
            self.reference_actions[kind] = act
        self.reference_kind: str | None = None

    def set_reference_tool(self, kind: str | None, toggled: str | None = None) -> None:
        """Point, Axis or Plane on (``kind``) or off. On, the primary planes show (the view bar's Reference) and are
        the first pick; adding a reference is direct, one undoable step, and never changes a part."""
        actions = getattr(self, "reference_actions", {})
        if kind is None and toggled is not None and toggled != self.reference_kind:
            return  # another tool's action unchecked as this one turned on
        refused = self._annotation_refusal("Reference geometry") if kind is not None else None
        if refused:
            self.statusBar().showMessage(refused, 8000)
            kind = None
        was, self.reference_kind = getattr(self, "reference_kind", None), kind
        from .reference_tool import SKETCH

        core = self.viewer.core
        keep = (kind in SKETCH and was in SKETCH and core is not None and core.reftool.plane is not None)
        for k, act in actions.items():
            if act.isChecked() != (k == kind):
                act.blockSignals(True)
                act.setChecked(k == kind)
                act.blockSignals(False)
        if kind is not None:
            for act in (self.act_dimension, self.act_measure):  # one tool at a time
                if act.isChecked():
                    act.setChecked(False)
            if self.markup_active():
                self.cancel_markup()
            self.mate_bar.withdraw()
            self.selection_bar.hide()
            if not self.references_button.isChecked():
                self.references_button.setChecked(True)  # the primary planes are the first pick
            for shown in ("primary", REFERENCE_KIND[kind]):  # and the kind it adds shows as it is added
                if not self.reference_kind_actions[shown].isChecked():
                    self.reference_kind_actions[shown].setChecked(True)
        else:
            self.reference_bar.hide()
        if kind != was and (self.viewer.core is not None or kind is not None):  # off when off keeps the selection
            if was == "line":
                self.viewer.finish_line()  # a chain being drawn is written before the tool changes
            self.viewer.set_reference_mode(kind, keep_plane=keep)
        if kind is not None:
            self._show_reference_state()
        self._sync_selection_row()

    def _show_reference_state(self) -> None:
        """The Reference bar as the tool stands: what to pick, or what a click does on the locked plane."""
        kind, core = self.reference_kind, self.viewer.core
        tool = core.reftool if core is not None else None
        if kind is None:
            return
        if tool is not None and tool.from_geometry and (tool.geo or tool.geo_hover is not None):
            self.reference_bar.show_geo(tool.geo, tool.geo_hover)  # Axis from geometry
        elif tool is None or tool.plane is None:
            self.reference_bar.show_hint(kind, self._annotation_names())
        elif kind == "line":
            self.reference_bar.show_chain(tool.spec, tool.snap, tool.basis)
        elif kind in ("point", "axis"):
            from .reference_tool import held_join

            snap = tool.snap
            held = snap is None or held_join(kind, tool.along, tool.basis, snap) is not None
            self.reference_bar.show_place(kind, tool.basis, tool.along, snap, held)

    def leave_reference_plane(self) -> bool:
        """Leave the locked plane (Esc, the bar's chip): a chain being drawn is written first; the planes come back,
        the view turns back, and the tool picks a plane again. Whether one was locked."""
        self.viewer.finish_line()
        left = self.viewer.leave_plane()
        if left:
            self._show_reference_state()
            self.viewer.setFocus()
        return left

    def _on_reference_along(self, along: str) -> None:
        core = self.viewer.core
        if core is not None:
            core.reftool.along = along
            core.reftool.draw()
            core.redraw()
            self._show_reference_state()

    def place_reference(self, spec: dict[str, Any]) -> None:
        """A click with Point or Axis on the locked plane: one more, unnamed, held coincident with what it snapped
        to, into assembly.py as one undoable step (``add_reference``; no agent: it never changes a part). The tool
        and its plane stay."""
        service = self.controller.service
        if service is None:
            return
        from ..assembly.references import on_label, on_text

        kind, on = spec["kind"], spec["on"]
        if on is None:
            self._show_reference_state()  # Axis from geometry: nothing is held now

        def done(out: dict[str, Any]) -> None:
            if on is None:  # Axis from geometry: its constraints hold it
                self.statusBar().showMessage(f"Added axis {out.get('name')}, {spec['label']}", 8000)
                return
            held = f", coincident with {spec['label']}" if out.get("constraints") else ""
            self.statusBar().showMessage(f"Added {kind} {out.get('name')} on {on_label(on)}{held}: add dimensions to "
                                         "place it", 8000)

        self.controller.run_async(service.add_reference, None, kind, None if on is None else on_text(on),
                                  near=spec["near"], along=spec.get("along"), joins=spec.get("joins") or None,
                                  busy=f"Adding a {kind}…", on_done=done)

    def _geo_add(self) -> None:
        """The Reference bar's Add with one edge held (Axis from geometry): the axis along it, or a circle's on its
        axis."""
        core = self.viewer.core
        spec = core.reftool.geo_add() if core is not None else None
        if spec is not None:
            core.redraw()
            self._show_reference_state()
            self.place_reference(spec)

    def _annotation_refusal(self, what: str) -> str | None:
        """Why the Dimension, Point, Axis, Plane or Line tool cannot start, or None. A project with no part (no
        assembly.py yet) can: the first one added creates assembly.py. Only an assembly.py that does not run stops
        them, since every addition re-solves it."""
        if self.controller.service is None:
            return f"{what}: open or start a project first"
        asm = self.assembly
        if asm and not asm.get("ok"):
            return f"{what}: assembly.py does not run; fix it first ({(asm.get('error') or '').splitlines()[0][:80]})"
        return None

    def _reference_escape(self) -> None:
        """Esc in the viewport steps back: Line ends the chain it is drawing (written when it has a line); else the
        locked plane is left (the view turns back); else the tool ends."""
        if self.viewer.finish_line():
            return
        core = self.viewer.core
        if core is not None and core.reftool.drop_geo():  # Axis from geometry: let go of what is held
            core.redraw()
            self._show_reference_state()
            return
        if not self.leave_reference_plane():
            self.set_reference_tool(None)

    def _reference_dismissed(self) -> None:
        """The bar's ✕ (or Esc in it): Line's chain is written first, then the tool ends."""
        self.viewer.finish_line()
        self.set_reference_tool(None)

    def _on_line_hover(self) -> None:
        """What the cursor snaps to changed (Point, Axis, Line on the locked plane): the bar says it."""
        core = self.viewer.core
        if (core is not None and core.reftool.kind in ("point", "axis", "line") and self.reference_bar.isVisible()):
            self._show_reference_state()

    def add_line_chain(self, spec: dict[str, Any]) -> None:
        """Line's chain ended: its lines, each end joined to the next start and each point held where it snapped,
        into assembly.py as one undoable step (``add_polyline``; no agent: it never changes a part). The tool stays
        on for the next chain."""
        service = self.controller.service
        self._on_line_hover()
        if service is None:
            return
        joins = [{"at": j["at"], "to": j["to"]} for j in spec.get("joins") or []]
        from ..assembly.references import on_label, on_text

        n = len(spec["points"]) - 1
        on = spec["on"]

        def done(out: dict[str, Any]) -> None:
            held = len(out.get("constraints") or []) - (n - 1)
            joined = f", {held} point{'s' if held != 1 else ''} joined" if held else ""
            self.statusBar().showMessage(f"Added {', '.join(out.get('lines') or [])} on {on_label(on)}{joined}: "
                                         "add dimensions to place them", 8000)

        self.controller.run_async(service.add_polyline, on_text(on), spec["points"], joins=joins,
                                  busy=f"Adding {n} line{'s' if n != 1 else ''}…", on_done=done)

    def _on_reference_pick(self, spec: dict[str, Any]) -> None:
        """A primary plane picked and locked: Plane's values in the bar (the viewport previews it); Point, Axis and
        Line say what a click does now. Line: the chain's next point."""
        if spec["kind"] != "plane":
            self._show_reference_state()
            return
        self.reference_bar.show_for(spec, self._annotation_names())
        self._on_reference_edited(self.reference_bar.values() or spec, self.reference_bar.name.text().strip())

    def _on_reference_edited(self, spec: dict[str, Any], name: str) -> None:
        core = self.viewer.core
        if core is not None and core.reftool.kind:
            core.reftool.set_spec(spec, name)
            core.redraw()

    def add_reference(self, spec: dict[str, Any]) -> None:
        """The Reference bar's Add: the point, axis or plane into assembly.py, one undoable step (no agent: it never
        changes a part). The tool stays on for the next one."""
        service = self.controller.service
        if service is None:
            return
        from ..assembly.references import on_label, on_text

        name, kind = spec["name"], spec["kind"]
        if name in self._annotation_names():
            self.statusBar().showMessage(f"The name {name!r} is already used in the assembly: choose another", 8000)
            return

        def done(out: dict[str, Any]) -> None:
            free = (out.get("reference") or {}).get("free")
            self.statusBar().showMessage(f"Added {kind} {name} on {on_label(spec['on'])}, floating ({free} DOF free): "
                                         "add dimensions to place it", 8000)
            if self.reference_kind:
                core = self.viewer.core
                if core is not None:
                    core.reftool.clear()  # Plane leaves its plane: the next pick starts again
                    core.show_sketch_plane()
                    core.redraw()
                self.reference_bar.show_hint(self.reference_kind, self._annotation_names() | {name})
                focus = self.focusWidget()
                if focus is None or not focus.isVisible() or self.reference_bar.isAncestorOf(focus):
                    self.viewer.setFocus()  # Add is hidden again: Esc and the next pick go to the viewport

        self.controller.run_async(service.add_reference, name, kind, on_text(spec["on"]), near=spec.get("near"),
                                  along=spec.get("along"), about=spec.get("about"),
                                  busy=f"Adding {kind} {name}…", on_done=done)

    # ---------------------------------------------------------------- project
    def open_project(self, root: str | Path) -> None:
        root = Path(root)
        self._first_load = True
        self._partial_shown = False
        self.tree.thumbs.cache_dir = shared_cache_dir(root.resolve())  # the tree's part thumbnails are kept there
        self.controller.open_project(root)
        app_settings().setValue("last_project", str(root.resolve()))

    def refresh_stock(self, makers: list[str] | None = None) -> bool:
        """Refresh makers' stock in the background (every maker when None)."""
        if self.stock.running:
            self.statusBar().showMessage("Maker stock is already being refreshed…", 5000)
            return False
        return self.stock.start(makers)

    def _on_stock_started(self, makers: list[str]) -> None:
        from ..processes import data

        names = ", ".join(data.maker_table(m).get("name", m) for m in makers)
        self.statusBar().showMessage(f"Refreshing maker stock ({names})…", 120000)
        for dlg in self.findChildren(QDialog, "manufacturerSettings"):
            dlg.refresh()

    def _on_stock_refreshed(self, info: dict) -> None:
        from .stock import summary

        self.statusBar().showMessage(summary(info), 30000)
        changed = {m for m, r in info.get("stock", {}).items() if r.get("changed")}
        service = self.controller.service
        if changed and service is not None and not info.get("regenerated"):
            # the download landed before the project was open or while its first build ran: rebuild now
            used = {(i.get("provenance") or {}).get("maker") for i in service.results.values()}
            if changed & used:  # (a build still running when it landed rebuilds itself: "stock_changed")
                self.controller.regen_async()
        for dlg in self.findChildren(QDialog, "manufacturerSettings"):
            dlg.refresh()

    def _on_cli_status(self, status) -> None:
        """The main agent's CLI checked: the panel's status, setup card and model list are that CLI's."""
        name = self.session.backend
        self._agent_checked(name, status)
        self.agent.set_status(status.ok, status.message, backend(name).setup_help(status))
        self.agent.set_turn_options(status.models, *saved_agent_options(name))
        if self._spare is not None and self._spare.backend == name:
            self._spare.status = status
        self._apply_turn_options()
        self._update_shortcuts()

    def _agent_checked(self, name: str, status) -> None:
        """An agent CLI's status, for the sessions that run in it and the picker's list."""
        self.cli_status[name] = status
        for sess in self.task_sessions.values():
            if sess.backend == name:
                sess.status = status
        help_ = backend(name).setup_help(status)
        problem = {"missing": "not installed", "signed_out": "not signed in"}.get(help_.get("state"))
        self.agent.set_agent_state(name, problem)

    def _check_agents(self) -> None:
        """The agent picker opened: check the CLIs Gusset has not checked yet (installed, signed in, models)."""
        from ..agent.backends import NAMES

        for name in NAMES:
            if name != self.session.backend and name not in self.cli_status and name not in self._agents_checking:
                self._agents_checking.add(name)
                self.agent_checker.check(name)

    def _on_agent_checked(self, name: str, status) -> None:
        self._agents_checking.discard(name)
        if name != self.session.backend:  # (the main agent's own check updates the panel)
            self._agent_checked(name, status)

    def _save_agent_cli(self, name: str) -> None:
        """The agent picker: the CLI of the main agent and new tasks. The main agent's conversation starts again in it
        (a conversation cannot move between CLIs); a running task keeps its agent."""
        app_settings().setValue(SETTING_AGENT, name)
        self._drop_spare()
        sess = self.session
        if sess.backend != name:
            if not sess.busy:
                sess.shutdown()
            sess.backend = name
            if sess.session_id:
                sess.session_id = None
                self.agent.add_entry("info", f"The main agent is now {agent_label(name)}: a new conversation.", conv="")
            sess.status = self.cli_status.get(name)
        self.act_claude_setup.setText(f"Set up {agent_label(name)}…")
        if sess.status is not None:
            self._on_cli_status(sess.status)
        else:
            self.agent.status.setText(f"Checking {agent_label(name)}…")
            self.agent.setup.show_help(None)
            self.agent.set_turn_options((), *saved_agent_options(name))
            self._apply_turn_options()
            self._update_shortcuts()
        sess.refresh_status()

    def _save_agent_options(self, model: str, effort: str) -> None:
        settings = app_settings()
        model_key, effort_key = agent_option_keys(self.agent.agent_name())
        settings.setValue(model_key, model)
        settings.setValue(effort_key, effort)
        self._apply_turn_options()

    def _turn_options_for(self, name: str) -> tuple[str, str]:
        """The model and effort for an agent in CLI ``name``: the picker's when it is the picked CLI, else that CLI's
        saved ones (a task that keeps another CLI)."""
        return self.agent.turn_options() if name == self.agent.agent_name() else saved_agent_options(name)

    def _apply_turn_options(self) -> None:
        """The model and effort of each agent's next turn: the user's choice, but the main agent routes at low effort
        when Quick main agent is on. A spare task agent started with other options starts again."""
        model, effort = self._turn_options_for(self.session.backend)
        status = self.session.status
        quick = quick_effort(status.models if status else (), model) if self.act_quick_dispatch.isChecked() else None
        self.session.model, self.session.effort = model, quick or effort
        for sess in self.task_sessions.values():
            sess.model, sess.effort = self._turn_options_for(sess.backend)
        model, effort = self.agent.turn_options()
        spare = self._spare
        if spare is not None and ((spare.model, spare.effort) != (model, effort) or spare.stale_skills
                                  or spare.backend != self.agent.agent_name()):
            self._drop_spare()  # (or it loaded the user's skills before they changed)
        if not self.session.busy and self.session.started and not self.session.ready:
            self.session.shutdown()  # an idle main agent started with the old options
        QTimer.singleShot(0, self._prewarm_agents)

    def _save_quick_dispatch(self, on: bool) -> None:
        app_settings().setValue(SETTING_QUICK, bool(on))
        self._apply_turn_options()

    def _save_agents_ready(self, on: bool) -> None:
        app_settings().setValue(SETTING_READY, bool(on))
        self.session.keep_alive = bool(on)
        if not on:
            self._drop_spare()
            if not self.session.busy:
                self.session.shutdown()
        QTimer.singleShot(0, self._prewarm_agents)

    def _prewarm_agents(self) -> None:
        """With Keep agents ready on: the main agent's process started before the user's next message, and one task
        agent started for the next new task (``_turn_session`` gives it to that task). Each needs the CLI signed in
        and a project open; a process that exits waits for the next message. Never after the window closed: the CLI's
        status can arrive late, and a process started then would outlive the window."""
        if self.controller.closed or not self.act_agents_ready.isChecked() or self.controller.service is None:
            return
        self.session.prestart()
        if self._spare is not None and not self._spare.started:
            self._drop_spare()  # its process ended while it waited
        if self._spare is not None:
            return
        self._spares += 1
        spare = AgentSession(self, agent=f"spare-{self._spares}")
        spare.backend = self.agent.agent_name()
        spare.status, spare.project_root, spare.control_env = self.cli_status.get(spare.backend), \
            self.session.project_root, self.session.control_env
        spare.model, spare.effort = self.agent.turn_options()
        if spare.prestart():
            self._spare = spare
        else:
            spare.deleteLater()

    def _drop_spare(self) -> None:
        spare, self._spare = self._spare, None
        if spare is not None:
            spare.shutdown()
            spare.deleteLater()

    def _turn_session(self, tid: str) -> AgentSession:
        """The session that runs a task agent's turn: a new task takes the spare task agent, already started (the
        app routes the spare's calls to the task: ``AppController.agent_alias``); another spare starts."""
        sess = self.task_session(tid)
        spare = self._spare
        if (spare is None or sess.session_id or sess.busy or sess.started
                or not spare.ready or (spare.model, spare.effort, spare.backend) != (sess.model, sess.effort,
                                                                                     sess.backend)):
            return sess
        self._spare = None
        self.controller.agent_alias[spare.agent] = tid
        spare.agent = tid
        spare.setParent(self)
        self._wire_task_session(spare, tid)
        self.task_sessions[tid] = spare
        sess.deleteLater()
        QTimer.singleShot(0, self._prewarm_agents)
        return spare

    def show_claude_setup(self) -> None:
        """Help ▸ Set up <the agent CLI>: the agent panel's setup card, checked again now."""
        self.agent_dock.show()
        self.agent_dock.raise_()
        self.session.refresh_status()
        status = self.session.status
        if status is not None and status.ok and backend(self.session.backend).setup_help(status)["state"] == "ok":
            self.statusBar().showMessage(f"{status.message} — the agent is ready", 8000)

    def about_html(self) -> str:
        import html as _html
        import platform

        gl = getattr(self, "gl_info", {}) or {}
        where = runtime.install_dir()
        lic = runtime.licenses_dir()
        rows = [("Version", runtime.VERSION), ("License", "GPL-3.0-or-later"),
                ("Build", "installed" if runtime.frozen() else "from source"),
                ("Location", str(where) if where else str(runtime.resource_root())),
                ("OpenGL", f"{gl.get('GLdevice', 'not started yet')} · {gl.get('GLversion', '')}".strip(" ·")),
                ("System", f"{platform.system()} {platform.release()}"),
                (self.session.label, self.session.status.message if self.session.status else "checking…")]
        body = "".join(f"<tr><td style='color:{MUTE}; padding-right:10px'>{_html.escape(k)}</td>"
                       f"<td>{_html.escape(v)}</td></tr>" for k, v in rows)
        lic_line = (f"<p>Third-party components and their licenses: "
                    f"<a href='{(lic / 'licenses.md').as_uri()}'>{_html.escape(str(lic / 'licenses.md'))}</a></p>"
                    if lic else "")
        own = (lic / "LICENSE") if lic and (lic / "LICENSE").is_file() else runtime.resource_root() / "LICENSE"
        gpl = ("<p>Gusset is free software under the GNU General Public License, version 3 or (at your option) any "
               "later version (GPL-3.0-or-later), and comes with ABSOLUTELY NO WARRANTY. "
               + (f"<a href='{own.as_uri()}'>License text</a>. " if own.is_file() else "")
               + "Its source ships with the installers (licenses/source).</p>")
        return (f"<h3>Gusset {runtime.VERSION}</h3><p>Agent-first CAD for functional mechanisms, built on "
                f"build123d and Open CASCADE.</p><table>{body}</table>{gpl}{lic_line}"
                "<p>The agent is your own Claude Code subscription; Gusset never asks for an API key.</p>")

    def show_about(self) -> None:
        box = QMessageBox(self)
        box.setWindowTitle("About Gusset")
        box.setTextFormat(Qt.TextFormat.RichText)
        box.setText(self.about_html())
        box.setTextInteractionFlags(Qt.TextInteractionFlag.TextBrowserInteraction)
        box.open()
        self._about_box = box

    def open_example(self, name: str) -> Path | None:
        """Copy a bundled example to Documents/Gusset/examples and open the copy (the installed
        examples are read-only, and a project keeps its caches and history in its own folder)."""
        try:
            dest = runtime.copy_example(name)
        except OSError as exc:
            QMessageBox.warning(self, "Gusset", f"Could not copy the example {name}: {exc}")
            return None
        self.statusBar().showMessage(f"Opened a copy of the example {name} in {dest}", 10000)
        self.open_project(dest)
        return dest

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
        self.stage_motion.stop()
        self._staged_tasks.clear()
        self._pending_diffs.clear()
        self.end_row_focus()
        self.hide_scratchpad()
        if self.diff is not None:
            self.exit_diff()
        self.setWindowTitle(f"Gusset {runtime.VERSION} — {service.project.name} · {service.root}")
        self.hidden = visibility.load(service.root)
        self.isolated = None
        if self.viewer.core is not None:
            self.viewer.core.set_hidden(self._hidden_marks(), redraw=False)
        self.session.project_root = service.root
        self.components.project_root = service.root  # Import STEP's file picker opens here
        self.session.reset()
        self.session.shutdown()  # its process ran in the old project
        self._drop_spare()
        self.controller.agent_alias.clear()
        for sess in self.task_sessions.values():
            sess.shutdown()
            sess.deleteLater()
        self.task_sessions.clear()
        self._task_queue.clear()
        self._wrapping.clear()
        self.agent.convs = {"": self.agent.convs[""]}
        self.agent.tasks.clear()
        pads = self.controller.scratchpads
        self.agent.scratchpads = {"" if a == SCRATCH_MAIN else a for a in (pads.agents() if pads else [])}
        self.agent.current = ""
        self.tree.set_model([], None)
        self.refresh_eyes()
        self.flat_view.clear()
        self.process_panel.show_item(None)
        self.makers_panel.cache.clear()
        self.makers_panel.set_items({})
        self.makers_panel.show_part(None)
        self.assembly_panel.set_assembly(None)
        self.joints_panel.set_assembly(None)
        self.mate_bar.withdraw()
        self.selection_bar.hide()
        self._sync_selection_row()  # (it stays: hiding it here and showing it again resized the viewport twice)
        self.loose_shown.clear()
        self.agent.variants.clear()
        self.viewer.set_ghost(None)
        self._vendor_parts = None
        self._refresh_history()
        self.agent.task_root = self._task_root()
        self._refresh_tasks()
        tasks = self.controller.tasks
        for tid in reversed(tasks.open_ids if tasks else []):  # tasks left open by an earlier session
            task = self._task(tid)
            if task is not None:
                self._ensure_chat(tid)
                self.agent.show_task(task)
        self._sync_open_tasks()
        self.agent.show_conversation("")
        self._update_task_banner()
        self._update_shortcuts()
        QTimer.singleShot(0, self._prewarm_agents)  # once the CLI is known to be signed in (else at its status)

    def _glide_moved(self, before: dict[str, Any] | None, after: dict[str, Any] | None,
                     skip: set[str] = frozenset()) -> None:
        """Components its dimensions and constraints moved in this solve (``layout.py``) glide from where they were
        to where the solver put them, and the status bar says how far (decided with Faraz on 2026-12-08, Scratchpad
        mockup "Constraints move components", Q3 A)."""
        from PySide6.QtCore import QEasingCurve, QVariantAnimation

        from ..assembly import pose

        self.moved_note = ""
        if not before or not after or not before.get("ok") or not after.get("ok") or self.diff is not None:
            return
        old = {i["name"]: i for i in before.get("instances") or [] if i.get("placement")}
        moves: dict[str, tuple[Any, Any]] = {}
        words = []
        for inst in after.get("instances") or []:
            prev = old.get(inst["name"])
            if prev is None or not inst.get("placement") or prev.get("moved") == inst.get("moved") \
                    or inst["name"] in skip:
                continue  # not one its constraints moved (an edit of assembly.py moves it without a glide), or one
                # that the staged diff shows joining (app/staged.py)
            a, b = pose.from_list(prev["placement"]), pose.from_list(inst["placement"])
            way = self._how_far(a, b)
            if way["mm"] < 1e-4 and way["deg"] < 1e-4:
                continue
            moves[inst["name"]] = (a, b)
            words.append(f"{inst['name']} moved {way['mm']:.4g} mm"
                         + (f", turned {way['deg']:.3g}°" if way["deg"] >= 0.01 else ""))
        if not moves:
            return
        self.moved_note = "; ".join(words)
        self.statusBar().showMessage(f"{self.moved_note} by its dimensions and constraints (Undo, Ctrl+Z, puts it "
                                     "back)", 8000)
        core = self.viewer.core
        if core is None or not motion.enabled():
            return
        old_glide = getattr(self, "_glide", None)
        if old_glide is not None:
            old_glide.stop()
        anim = QVariantAnimation(self)
        anim.setDuration(motion.CAMERA_MS + 80)
        anim.setStartValue(0.0)
        anim.setEndValue(1.0)
        anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        anim.valueChanged.connect(lambda t: core.set_placements({n: pose.between(a, b, float(t))
                                                                 for n, (a, b) in moves.items()}))
        core.set_placements({n: a for n, (a, _b) in moves.items()})
        self._glide = anim
        anim.start()

    def _moved_suffix(self) -> str:
        """`` · bracket moved 42 mm`` when the solve that came with an add moved components (said once)."""
        note, self.moved_note = self.moved_note, ""
        return f" · {note}" if note else ""

    @staticmethod
    def _how_far(a: Any, b: Any) -> dict[str, float]:
        from ..assembly.layout import moved

        t = a.TranslationPart()
        return moved(a, b, [t.X(), t.Y(), t.Z()])

    def _moving(self) -> dict[str, int] | None:
        """The components with freedom left (the kernel's ``annotations["moving"]``): their geometry moves."""
        return ((self.assembly or {}).get("annotations") or {}).get("moving")

    def _show_partial(self, event: dict[str, Any]) -> None:
        """A build's results so far, while a slow part or component still builds (``ProjectService.regen``'s
        ``progress``): only the viewport shows them. The tree, checks and BOM wait for the whole build."""
        asm = event.get("assembly") if (event.get("assembly") or {}).get("ok") else None
        self.loose = set(loose_names(event["items"], asm))
        self.loose_shown &= self.loose
        old = {i.name for i in self.scene_items}
        self.scene_items = event["scene"]
        placed = [i["name"] for i in (asm or {}).get("instances", []) if i.get("placement")]
        if self._first_load and not self._partial_shown:
            self._display(fit=placed or True, assembly=asm)  # the first look: framed at once, as a whole build is
        else:
            self._display(assembly=asm)
            if self._first_load and {i.name for i in self.scene_items} - old:
                if placed:  # more of it: the camera glides out to take it in
                    self.viewer.fit_to(placed)
                else:
                    self.viewer.fit()
        self._partial_shown = True
        waiting = (event.get("partial") or {}).get("waiting") or []
        total = (event.get("partial") or {}).get("total") or 0
        done = max(0, total - len(waiting))
        more = f" and {len(waiting) - 1} more" if len(waiting) > 1 else ""
        self.statusBar().showMessage(f"Built {done} of {total} so far · building {waiting[0]}{more}…" if waiting
                                     else f"Built {done} of {total} so far…", 60000)

    def _on_results(self, event: dict[str, Any]) -> None:
        if event.get("partial"):
            self._show_partial(event)
            return
        partial, self._partial_shown = self._partial_shown, False
        old = set(self.items)
        self.items = {i["name"]: i for i in event["items"]}
        self.makers_panel.set_items(self.items)
        self.loose = set(loose_names(event["items"], event.get("assembly")))
        changed = event.get("changed") or []
        if len(changed) == 1 and changed[0] in self.loose:
            self.loose_shown = {changed[0]}  # the part being worked on shows beside the assembly
        self.loose_shown &= self.loose
        before = self.assembly
        self.assembly = event.get("assembly")
        self.tree.set_model(event["items"], self.assembly)
        self.refresh_eyes()
        self.components.set_project_components(event["items"])
        service, asm, results = self.controller.service, self.assembly, dict(self.items)
        self.bom_panel.set_source((lambda: service.bom_view(asm, results)) if service is not None else None)
        self._vendor_state(first=self._first_load)
        self._refresh_history()
        self.animator.stop()
        self.joints_panel.stop_animations()
        self.preview.clear()
        self.assembly_panel.set_assembly(self.assembly)
        self.joints_panel.set_assembly(self.assembly)
        first = self._first_load
        hidden = self.loose - self.loose_shown
        new = (set(self.items) | {i.name for i in event["scene"]}) - hidden
        old |= {i.name for i in self.scene_items}
        self.scene_items = event["scene"]
        self.flat_view &= {n for n, i in self.items.items() if i.get("flat")}
        fit: bool | list[str] = first or bool(new - old)
        if first and self.assembly and self.assembly.get("ok"):
            fit = [i["name"] for i in self.assembly["instances"]]  # the assembly, not loose parts
        if self.stage_motion.playing or (event.get("staged") and not first):
            fit = False
        # the rest of a first build whose start is shown already: the camera glides
        glide = bool(fit) and first and partial
        if first and partial and not new - old:
            glide = fit = False  # nothing new since the build so far: the camera stays where the user put it
        self._display(fit=False if glide else fit)
        if glide and fit is True:
            self.viewer.fit()
        elif glide:
            self.viewer.fit_to(fit)
        if not first and self.part_drag.state == "idle":
            self._glide_moved(before, self.assembly, skip=self.stage_motion.hidden)
        self.part_drag.reapply()  # a build that lands mid-drag leaves the dragged parts where the drag has them
        self._first_load = False
        self._update_checks_tab()
        scratch = self.scratch
        if scratch is not None and not first and event.get("source") == f"task:{scratch['owner']}":
            self._scratch_timer.start()  # its agent staged more: compare again once the builds settle
        elif self.showing_me is not None and self.diff is None:
            self.showing_me["redo"]()  # the same Show me on the new build
        errors = [i for i in event["items"] if not i.get("ok") and not i.get("missing_model")]
        if event.get("stock_changed") and not self.stock.running:
            QTimer.singleShot(0, self.controller.regen_async)  # built with stock older than what is here now
        notes = dict(event.get("stock_notes") or {})
        new_notes = {p: m for p, m in notes.items() if self.process_panel.stock_notes.get(p) != m}
        self.process_panel.stock_notes = notes
        current = self.process_panel.property("item")
        focus = changed[0] if len(changed) == 1 else current
        if focus in self.items:
            self._show_item(focus, switch=len(changed) == 1)
        elif current and current not in self.items:
            self._show_item(None, switch=False)  # the part is gone (an undo removed it): clear the panel
        elif current in self.items:
            self._show_item(current, switch=False)  # rebuilt: show its new DFM results
        self._drop_stale_selection()
        msg = f"Built {len(changed)} item(s) in {event.get('seconds', 0):.1f} s"
        if errors:
            msg += f" · {len(errors)} with errors"
        asm = self.assembly
        if asm and asm.get("ok"):
            msg += (f" · assembly {len(asm['instances'])} components, {asm['dof']['total']} DOF, "
                    f"{asm['summary']['errors']} error(s)")
            if asm.get("pending"):
                msg += f" · checking interference of {pairs_text(asm['pending']['pairs'])}…"
        elif asm:
            msg += " · assembly.py failed"
        if new_notes:  # a maker's stock refresh changed a gauge a part uses
            part, note = next(iter(new_notes.items()))
            msg += f" · {part}: {note}" + (f" (+{len(new_notes) - 1} more)" if len(new_notes) > 1 else "")
        self.statusBar().showMessage(msg, 20000 if new_notes else 8000)

    def _drop_stale_selection(self) -> None:
        """After a rebuild (an undo or redo, an edit), forget selected faces and bodies of
        components that no longer exist, and the Mate card's."""
        names = set(self.items) | {i.name for i in self.scene_items}
        sel = self.controller.selection
        core = self.viewer.core

        def kept(r: dict[str, Any]) -> bool:
            if r.get("topology") in MARKS:  # a datum, dimension or joint: while the rebuilt assembly still has it
                return core is None or core.mark_ref(r["id"]) is not None
            return r.get("component") in names

        keep = [r for r in sel if kept(r)]
        if len(keep) != len(sel):
            self.controller.set_selection(keep)
        self._update_related(keep)  # the rebuilt assembly's dimensions, constraints and references
        if self.pair is not None and core is not None and not self.symmetric_pending:  # the bar shows the new solve
            self._update_selection_bar(core.selection())
        if self.mate_bar.offered and any(r.get("component") not in names for r in self.mate_bar.refs):
            self.mate_bar.withdraw()

    def _update_checks_tab(self) -> None:
        asm = self.assembly
        idx = self.bottom_tabs.indexOf(self.assembly_panel)
        if not asm or not asm.get("ok"):
            self.bottom_tabs.setTabText(idx, "Assembly checks")
            return
        e, w = asm["summary"]["errors"], asm["summary"]["warnings"]
        mark = f"✗ {e}" if e else (f"⚠ {w}" if w else "✓")
        self.bottom_tabs.setTabText(idx, f"Assembly checks {mark}")

    def _build_status_tab(self) -> None:
        """The Status tab (app/status_panel.py): the running log, and a count of unseen errors on its tab."""
        from .status_panel import StatusPanel

        self.status_panel = StatusPanel()
        index = self.bottom_tabs.addTab(self.status_panel, "Status")
        self.status_badge = QLabel("")
        self.status_badge.setObjectName("statusBadge")
        self.status_badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.status_badge.setStyleSheet(
            f"background: {ERROR}; color: {ON_ACCENT}; border-radius: 7px; padding: 0 4px;"
            " font-weight: bold;")
        self.status_badge.setMinimumHeight(14)
        self.status_badge.setMinimumWidth(14)
        self.status_badge.setToolTip("Errors since you last opened the Status tab")
        self.bottom_tabs.tabBar().setTabButton(index, QTabBar.ButtonPosition.RightSide, self.status_badge)
        self.status_badge.hide()  # the tab bar shows a tab's button: hidden until an error is unseen

        def unseen(n: int) -> None:
            self.status_badge.setText(str(n))
            self.status_badge.setVisible(n > 0)

        self.status_panel.unseenChanged.connect(unseen)
        self.status_panel.verboseChanged.connect(lambda on: setattr(self.controller.kernel, "verbose", on))

    def _on_busy(self, busy: bool, message: str) -> None:
        self.kernel_label.setText(message if busy else "kernel ready")

    def _on_error(self, message: str) -> None:
        self.statusBar().showMessage(message.splitlines()[0], 15000)
        self.agent.add_entry("error", message, log_source="app")

    def _after_open(self) -> None:
        """Once the window is open (the view's first frame, or ``AFTER_OPEN_MS``): read the vendors' API status from
        the OS keyring and find the makers' stock that is due, each on a thread. Started as the window was made,
        they held the GIL and Python's import lock beside its build and the project's opening (the keyring's
        first use imports its backends, which look for libraries with ldconfig and gcc)."""
        if self._opened:
            return
        self._opened = True
        self.components.read_vendors()
        self.stock.start_due()

    def _on_viewer_ready(self) -> None:
        next_turn(self._after_open)
        core = self.viewer.core
        if core is not None:
            core.set_glyphs_visible(self.glyph_button.isChecked(), redraw=False)
            core.set_cosmetics_visible(self.cosmetics_button.isChecked(), redraw=False)
            core.set_annotations_visible(self.annotations_button.isChecked(), redraw=False)
            core.annotations.primary_planes = True  # the app's viewport draws them, for Point, Axis and Plane
            core.annotations.hidden = self._hidden_marks()
            for kind, act in self.reference_kind_actions.items():
                core.annotations.reference_kinds[kind] = act.isChecked()
            core.set_references_visible(self.references_button.isChecked(), redraw=False)
            self.viewer.update()  # one redraw for the four, at the next paint (each redrew the view as it opened)
        info = core.gl_info() if core else {}
        self.gl_label.setText(f"  {info.get('GLdevice', 'OpenGL')} · GL {info.get('GLversion', '?').split(' ')[0]}  ")
        self.gl_info = info

    def _on_tree_activated(self, name: str) -> None:
        self.end_show_me()
        self.viewer.clear_highlight()  # picking another row ends a joint's highlight
        if name in self.loose and name not in self.loose_shown:
            self.loose_shown = {name}  # open it beside the assembly
            self._display()
            if self.viewer.core is not None:
                self.viewer.fit_to([name])
            self.statusBar().showMessage(f"{name} is not in the assembly; shown beside it", 6000)
        self._show_item(name)
        self.viewer.select_body(name)

    def _on_scene_clicked(self) -> None:
        self.end_row_focus()  # a click anywhere in the viewport: the parts' own look again
        if not self.viewer.selection():  # empty space: the tree's row goes too (a pick selects its own row)
            self.tree.clear_pick()
            if self.showing_me is not None and self.showing_me.get("key") is None:
                self.end_show_me()  # a joint's, check's or finding's Show me ends as its highlight did

    def _on_selection_changed(self, refs: list[dict[str, Any]]) -> None:
        n = len(refs)
        self.selection_label.setText(f"{n} selected" if n else "")
        if refs:
            last = refs[-1]
            if last.get("topology") in MARKS:  # a datum, reference, dimension, constraint or joint
                self.tree.select_annotation(last["id"])
            else:
                name = last["component"]
                self._show_item(last.get("source", name))
                self.tree.select_name(name)
        self._update_related(refs)
        self._update_mate(refs)
        self._update_selection_bar(refs)
        self._update_drop_target(refs)

    def _update_related(self, refs: list[dict[str, Any]]) -> None:
        """A component selected (its row in the model tree, or a click on it in the viewport: its face, edge or vertex
        counts too): what relates to it (its datums, the references on it, the dimensions and constraints with an end
        on it and what they tie it to) lit in the viewport, one step stronger as under the cursor, and its rows tinted
        light blue in the tree.
        Only lit: none of it joins the agent's selection. Decided with Faraz on 2026-12-08 (Scratchpad mockup
        "Related items for a clicked component": B; A in light blue; A)."""
        names = [r["component"] for r in refs if r.get("component") and r.get("topology") not in MARKS
                 and r.get("view") != "flat pattern"]
        keys = related_keys((self.assembly or {}).get("annotations"), names) if names else []
        self.tree.set_related(keys)
        self.viewer.set_part_related(keys)

    def _update_selection_bar(self, refs: list[dict[str, Any]]) -> None:
        """'N selected · Bridge · Mate · Ask…' while something is selected; Bridge needs two or more
        components of the assembly (bodies, or faces or edges of them)."""
        self.pair = None
        pending, self.symmetric_pending = self.symmetric_pending, False
        core = self.viewer.core
        if core is not None:
            core.mirror_pick = False
        if not refs:
            self.selection_bar.hide()
            self._sync_selection_row()
            return
        # the hint goes before the bar shows: both in the row at once made it 1045 px wide for a moment, and the window
        # grew (or its docks shrank) to fit it, so the viewport widened at a pick
        self.selection_hint.hide()
        from .constrain import is_pair, offer

        if is_pair(refs, mirror=pending) and core is not None:  # reference geometry: what relates two of them (or three: symmetric)
            ann = (self.assembly or {}).get("annotations") or {}
            got = offer(core, refs, ann)
            if got is not None:
                self.pair = got
                shown = got.get("ordered") or refs
                self.selection_bar.show_pair(shown, got["names"], got["offer"], got["existing"],
                                             self._annotation_names())
                self._sync_selection_row()
                if pending and len(refs) == 3:  # Symmetric…'s mirror clicked: add it at once
                    self._add_symmetric(got)
                return
            if pending and len(refs) == 3:
                self.statusBar().showMessage("Not symmetric: nothing of the three can move, and they are not "
                                             "symmetric now", 8000)
        # a dimension, constraint, reference or joint is no component: Bridge and Mock take only the components'
        comps = {r["component"] for r in refs if r.get("component")}
        asm_ok = bool(self.assembly and self.assembly.get("ok"))
        instanced = asm_ok and all(self._instance_info(c) for c in comps)
        flat = any(r.get("view") == "flat pattern" for r in refs)
        can = asm_ok and instanced and len(comps) >= 2 and not flat
        can_mock = asm_ok and instanced and bool(comps) and not flat  # attach points on components of the assembly
        if not asm_ok:
            why = "Bridge needs an assembly"
        elif not instanced:
            bad = sorted(c for c in comps if not self._instance_info(c))
            why = f"{', '.join(bad)} not in the assembly: bridge connects components only"
        elif len(comps) < 2:
            why = "select a second component to bridge"
        else:
            why = f"{len(comps)} components"
        self.selection_bar.show_for(refs, can, why, can_mock)
        self._sync_selection_row()

    def _sync_mate_chip(self) -> None:
        """The selection bar's Mate chip says the joint the Mate card offers, while it offers one."""
        self.selection_bar.set_mate(self.mate_bar.combo.currentData() if self.mate_bar.offered else None)

    def _sync_selection_row(self) -> None:
        """The selection row shows while a project is open, at one height: the selection bar, or with nothing selected
        the hint in its place, so a pick or a click on empty space never resizes the viewport under it. The Dimension
        tool keeps it, blank (its hint is in the viewport's corner: the model does not move as it turns on); Measure,
        Point, Axis, Plane and Line show their own bar in its place."""
        core = self.viewer.core
        tool_bar = bool(getattr(self, "reference_kind", None)) or self.measuring
        dimension = core is not None and core.dimension_mode
        m = self.selection_row.layout().contentsMargins()
        self.selection_row.setFixedHeight(self.selection_bar.row_height() + m.top() + m.bottom())  # as styled now
        self.selection_hint.setVisible(self.selection_bar.isHidden() and not dimension)
        self.selection_row.setVisible(self.controller.service is not None and not tool_bar)

    def _on_instance_activated(self, name: str) -> None:
        self.end_show_me()
        self.viewer.clear_highlight()
        instance = self._instance_info(name)
        if instance is not None:
            self._show_item(instance["source"])
        self.viewer.select_body(name)

    def _on_joint_activated(self, name: str) -> None:
        """A joint's row in the model tree: the joint is selected, as a click on its glyph selects it."""
        if self._joint(name) is not None:
            self.select_annotation(f"joint:{name}")

    def _show_joint(self, name: str) -> None:
        """A selected joint: Show me its two components (the rest see-through, what it joins said); its slider if it
        moves."""
        j = self._joint(name)
        if j is None:
            return
        if j.get("dof"):
            self.bottom_tabs.setCurrentWidget(self.joints_panel)
            frame = self.joints_panel.frames.get(name)
            if frame is not None:
                self.joints_panel.scroll.ensureWidgetVisible(frame)
        self.show_joint(name, keep_selection=True)

    def show_joint(self, name: str, glide: bool = False, keep_selection: bool = False) -> bool:
        """Show me a joint: its two components as they are, the rest see-through, and what it is on the model.
        ``keep_selection``: the joint was selected (its glyph in the pick colour, in the agent's selection): it stays."""
        j = self._joint(name)
        if j is None:
            return False
        names = [j[s]["instance"] for s in ("a", "b") if (j.get(s) or {}).get("instance")]
        what = f"{name}: {j['type']} {j['a'].get('label')} ↔ {j['b'].get('label')}"
        notes = [{"text": what, "at": {"component": names[-1], "topology": "body"}}] if names else []
        return self.show_me(name, names=names, notes=notes, glide=glide, text=what, keep_selection=keep_selection)

    # --------------------------------------------------------------- assembly
    def focus_row(self, kind: str, name: str) -> bool:
        """A double-click on a row of the model tree: fly in to what it is (a part, an instance, a joint, a datum,
        reference, dimension or constraint) as a part joining in the staged diff does (app/flyin.py: as close,
        iso to its face, what is in its way see-through), the row's selection kept. A joint, or a part a joint
        places: iso to the face it joins, from the side its part comes in from; else its largest flat face (a
        datum, dimension or constraint: of the parts it is on). The next click in the viewport or the tree, or Esc,
        puts the parts' look back (``end_row_focus``); the camera stays."""
        from . import flyin

        core = self.viewer.ensure_core()
        subject, joint = None, None
        if kind == "joint":
            j = self._joint(name)
            names = [j[s]["instance"] for s in ("a", "b") if j and (j.get(s) or {}).get("instance")]
            joint = name
        elif kind == "annotation":
            names = self._mark_parts(name)
            frame = core.mark_box(name)
            if frame is not None:  # a point datum is a point: frame it with some of what it is on around it
                around = core.focus_box(names)
                least = 20.0 if around is None else max(20.0, 0.15 * around.SquareExtent() ** 0.5)
                frame.Enlarge(max(0.0, least - frame.SquareExtent() ** 0.5) / 2.0)
            subject = flyin.as_box(frame)
            if subject is None:
                return False
        else:
            names = [i.name for i in core.items_for(name)]
        plan = flyin.plan_on(core, self.assembly, names, subject=subject, joint=joint)
        if plan is None:
            return False
        label = name.split(":", 1)[1] if kind == "annotation" else name
        return self.show_me(label, names=names, key=ROW_FOCUS + name, keep_selection=True, fly=plan,
                            focus_parts=names if kind in ("part", "instance") else (),
                            text=f"seen iso to its {plan.face}")

    def end_row_focus(self) -> bool:
        """End a model tree row's double-click focus (``focus_row``), if one is on: the parts' own look again."""
        if not str((self.showing_me or {}).get("key") or "").startswith(ROW_FOCUS):
            return False
        return self.end_show_me()

    def _mark_parts(self, key: str) -> list[str]:
        """The instances a datum, reference, dimension or constraint is on (its key): they stay as they are while
        the rest of the model turns see-through."""
        ann = (self.assembly or {}).get("annotations") or {}
        kind, _, name = key.partition(":")
        if kind == "datum":
            return [name.partition("/")[0]]
        if kind == "reference":
            found = next((r for r in ann.get("references") or [] if r.get("name") == name.partition("/")[0]), None)
            on = (found or {}).get("on")
            return [on["instance"]] if isinstance(on, dict) and on.get("instance") else []
        if kind in ("dimension", "constraint"):
            found = next((x for x in ann.get(kind + "s") or [] if x.get("name") == name), None)
            return sorted({t["instance"] for t in (found or {}).get("targets") or [] if t.get("instance")})
        return []

    def _joint(self, name: str) -> dict[str, Any] | None:
        return next((j for j in (self.assembly or {}).get("joints", []) if j["name"] == name), None)

    def _instance_info(self, name: str) -> dict[str, Any] | None:
        return next((i for i in (self.assembly or {}).get("instances", []) if i["name"] == name), None)

    def _update_mate(self, refs: list[dict[str, Any]]) -> None:
        """Offer the Mate card (the selection bar's chip) when faces, edges or bodies on two different components are
        selected."""
        picks = [r for r in refs if r.get("topology") in ("face", "edge", "body")]
        if not (self.assembly and self.assembly.get("ok") and len(picks) == 2
                and picks[0]["component"] != picks[1]["component"]
                and all(self._instance_info(r["component"]) for r in picks)):
            self.mate_bar.withdraw()
            return
        a, b = picks
        ia, ib = self._instance_info(a["component"]), self._instance_info(b["component"])
        joint_type, why = suggest(a, b, ia.get("provenance"), ib.get("provenance"))
        pa, pb = ia.get("provenance") or {}, ib.get("provenance") or {}
        join = None if joins.exempt(pa, pb) else joins.suggest(pa, pb, (a["component"], b["component"]))
        self.mate_bar.show_for(picks, joint_type, why, join)

    def mate(self, joint_type: str) -> None:
        """Mate is a shortcut: ask the agent to add the joint the Mate card offers between the two selected
        faces or edges (or to fasten the screw into the hole), as a task the user reviews."""
        from .. import topology

        refs = list(self.mate_bar.refs)
        if self.controller.service is None or len(refs) != 2:
            return
        a, b = refs
        ia, ib = self._instance_info(a["component"]), self._instance_info(b["component"])
        # the side already connected to ground stays put; the other one moves onto it
        if ia and ib and (ia.get("floating") and not ib.get("floating") or ib.get("ground")):
            a, b, ia, ib = b, a, ib, ia
        self.mate_bar.withdraw()
        self.viewer.clear_selection()

        def side(r: dict[str, Any]) -> Any:
            return {"component": r["component"], "topology": r["topology"], "index": r.get("index")}

        if joint_type == "fasten":
            from ..assembly.suggest import is_fastener

            screw, hole = (a, b) if is_fastener((ia or {}).get("provenance")) else (b, a)
            self.send_shortcut(f"Mate: fasten {screw['component']} into {topology.label(hole)}", "fasten",
                               {"screw": screw["component"], "hole": side(hole)}, "mate", [screw, hole])
            return
        # a rigid joint says how it is held: the Mate card's "Held by" choice goes with it
        join = self.mate_bar.join() if joint_type == "rigid" else None
        held = f", {join['kind']}" if join else ""
        self.send_shortcut(f"Mate: {joint_type} joint{held} {topology.label(a)} ↔ {topology.label(b)}", "add_joint",
                           {"type": joint_type, "a": side(a), "b": side(b), **({"join": join} if join else {})},
                           "mate", [a, b])

    # -------------------------------------------------------------- shortcuts
    def shortcut_ready(self) -> tuple[bool, str]:
        """Whether a shortcut (Mate, Use, Keep pose, Lock down, Use <maker>) can go to the agent now, and if not
        why. Gusset has no manual edits: without the agent these buttons are off."""
        status = self.session.status
        if self.controller.service is None:
            return False, "open a project first"
        if status is None:
            return False, f"the agent does this: checking for {self.session.label}…"
        if not status.ok:
            return False, f"the agent does this: {status.message}"
        tid = self.shortcut_task()
        if tid and self.task_session(tid).busy:
            return False, f"{tid}'s agent is working: wait for its turn to end"
        return True, ""

    def send_shortcut(self, title: str, tool: str, args: dict[str, Any], kind: str,
                      refs: list[dict[str, Any]] | None = None, task_id: str | None = None) -> bool:
        """Send a UI shortcut straight to a task's agent: the change the user chose as one exact tool call,
        staged in a task (``task_id``, the shown or previewed open task, or a new one titled ``title``) that the
        user reviews like any other."""
        ok, why = self.shortcut_ready()
        if ok and task_id and self.task_session(task_id).busy:
            ok, why = False, f"{task_id}'s agent is working: wait for its turn to end"
        if not ok:
            self.statusBar().showMessage(why, 8000)
            return False
        refs = list(refs or [])
        sent = self._send_to_task(title, lambda task: compose_shortcut(title, tool, args, kind, refs, task=task), refs,
                                  task_id=task_id)
        if sent:
            self.statusBar().showMessage(f"asked the agent: {title}", 6000)
        return sent

    def _update_shortcuts(self) -> None:
        ok, why = self.shortcut_ready()
        self.mate_bar.set_agent(ok, why)
        self.selection_bar.set_agent(ok, why)
        self.agent.variants.set_agent(ok, why)
        self.joints_panel.set_agent(ok, why)
        if self.makers_panel.rows:
            self.makers_panel._selected()  # Use <maker> follows whether the agent can take it

    def preview_joint(self, name: str, values: dict[str, float]) -> None:
        """Pose the viewport at new joint values at once (pose math in this process)."""
        from ..assembly import pose

        if not self.assembly or not self.assembly.get("ok"):
            return
        self.preview[name] = dict(values)
        self.viewer.set_placements(pose.repose(self.assembly, self.preview))

    def keep_pose(self, name: str, values: dict[str, float]) -> None:
        """Keep pose (a shortcut): ask the agent to write the joint's shown value into assembly.py. The
        sliders only pose the view."""
        j = self._joint(name)
        if j is None or self.animator.running:
            return
        kw: dict[str, Any] = {"angle": values.get("angle"), "position": values.get("position")}
        if j["type"] == "ball":
            kw = {"angles": [values.get(k, 0.0) for k in ("rx", "ry", "rz")]}
        args = {"name": name, **{k: v for k, v in kw.items() if v is not None}}
        shown = ", ".join(f"{k} {v:g}{'°' if k in ('angle', 'rx', 'ry', 'rz') else ' mm'}" for k, v in values.items())
        self.send_shortcut(f"Keep pose: {name} at {shown}", "set_joint_value", args, "pose")

    def reset_pose(self, name: str) -> None:
        """Reset: the joint back to its value in assembly.py."""
        from ..assembly import pose

        j = self._joint(name)
        self.preview.pop(name, None)
        self.viewer.set_placements(pose.repose(self.assembly or {}, self.preview))
        if j is not None:
            self.joints_panel.set_values(name, j["values"], settle=True)

    def animate_joint(self, name: str, on: bool) -> None:
        from ..assembly import pose

        j = self._joint(name)
        if not on or j is None:
            if self.animator.joint and self.animator.joint["name"] == name:
                self.animator.stop()
                self.preview.pop(name, None)
                self.viewer.set_placements(pose.repose(self.assembly or {}, self.preview))
                self.joints_panel.set_values(name, j["values"] if j else {})
            return
        for other, button in self.joints_panel.animate_buttons.items():
            if other != name and button.isChecked():
                button.blockSignals(True)
                button.setChecked(False)
                button.blockSignals(False)
        self.animator.start(j)
        self.statusBar().showMessage(f"animating {name} over its limits", 4000)

    def _animate_step(self, name: str, values: dict[str, float]) -> None:
        self.joints_panel.set_values(name, values)
        self.preview_joint(name, values)

    def show_assembly_finding(self, finding: dict[str, Any]) -> int:
        """Highlight an assembly check's faces and components (and pose a motion collision)."""
        from ..assembly import pose

        refs = list(finding.get("refs") or [])
        if finding.get("value") and finding.get("joint"):
            self.preview_joint(finding["joint"], finding["value"])
            self.joints_panel.set_values(finding["joint"], finding["value"])
        elif self.preview:
            self.preview.clear()
            self.viewer.set_placements(pose.repose(self.assembly or {}, {}))
        if not refs and finding.get("joint"):
            j = self._joint(finding["joint"]) or {}
            refs = [{"component": j[s]["instance"], "topology": "body", "id": f"{j[s]['instance']}/body"}
                    for s in ("a", "b") if (j.get(s) or {}).get("instance")]
        if not refs and finding.get("rule") == "assembly.dof":
            moving = {s["child"] for s in (self.assembly or {}).get("tree", [])
                      if (self._joint(s["joint"]) or {}).get("dof")}
            refs = [{"component": n, "topology": "body", "id": f"{n}/body"} for n in sorted(moving)]
        return self._show_finding_refs(finding, refs)

    def _show_finding_refs(self, finding: dict[str, Any], refs: list[dict[str, Any]]) -> int:
        """Show me a DFM or assembly finding: what it is about as it is (the rest see-through), its faces and edges on
        top in its severity's colour, its message on the model. Returns how many faces, edges and bodies it names
        that are shown."""
        from .theme import srgb_hex
        from .viewer import HIGHLIGHT

        core = self.viewer.ensure_core()
        names = sorted({r["component"] for r in refs})
        shown_names = [n for n in names if core.items_for(n)]
        faces = [r for r in refs if r.get("topology") in ("face", "edge")]
        rule = finding.get("rule", "")
        self.last_highlight = finding
        if not shown_names:
            self.end_show_me()
            self.viewer.clear_highlight()
            self.statusBar().showMessage(f"{rule}: applies to the whole part (nothing to show)" if not refs else
                                         f"{rule}: {', '.join(names)} not in the view", 8000)
            return 0
        message = finding.get("message") or finding.get("title") or rule
        at = faces[0] if faces else {"component": shown_names[0], "topology": "body"}
        severity = finding.get("severity", "error")
        color = srgb_hex(HIGHLIGHT.get(severity, HIGHLIGHT["error"]))
        self.show_me(rule, names=shown_names, refs=faces, notes=[{"text": message, "at": at}], color=color,
                     key=f"finding:{rule}", text=message)
        return len(core.highlights) + sum(1 for r in refs if r.get("topology") == "body" and r["component"]
                                          in shown_names)

    def _show_item(self, name: str | None, switch: bool = True) -> None:
        here = self.bottom_tabs.currentWidget()
        if switch and name in self.items and here not in (self.process_panel, self.makers_panel):
            if not (here is self.joints_panel and self.animator.running):
                self.bottom_tabs.setCurrentWidget(self.process_panel)
        self.process_panel.setProperty("item", name)
        item = self.items.get(name)
        self.process_panel.fits = list((self.assembly or {}).get("fits") or [])
        self.process_panel.show_item(item)
        self.makers_panel.show_part(name, item)
        self.act_versions.setEnabled(bool(item and item.get("kind") == "part"))
        has_flat = bool(item and item.get("ok") and item.get("flat"))
        self.flat_button.blockSignals(True)
        self.flat_button.setEnabled(has_flat)
        self.flat_button.setChecked(name in self.flat_view)
        self.flat_button.blockSignals(False)

    # ---------------------------------------------------------------- catalog
    def show_components(self) -> None:
        """Ctrl+Shift+K: the Components panel, with the search box focused."""
        self.components_dock.show()
        self.components_dock.raise_()
        self.components.search_box.setFocus()
        self.components.search_box.selectAll()

    def _update_drop_target(self, refs: list[dict[str, Any]]) -> None:
        """Drop in mates with the last selected face, edge or body of an assembly component."""
        from .. import topology

        pick = next((r for r in reversed(refs) if r.get("topology") in ("face", "edge")
                     and self._instance_info(r["component"])), None)
        if pick is None:
            self.components.set_target(None)
            return
        self.components.set_target(pick, topology.label(pick))

    def drop_in(self, entry_id: str, choices: dict[str, Any], size: str | None = None) -> None:
        """Drop a catalog entry, a My library entry ("lib:<name>") or a project component in, mated
        with the selected face when there is one (one history step)."""
        service = self.controller.service
        if service is None:
            return
        ref = self.components.target_ref
        target = ({"component": ref["component"], "topology": ref["topology"], "index": ref.get("index")}
                  if ref else None)
        self.viewer.clear_selection()
        self.controller.run_async(service.place, entry_id, size=size, choices=choices or None, target=target,
                                  busy="Dropping in…", on_done=self._on_placed)
        self.statusBar().showMessage(f"dropping in {entry_id}…", 6000)

    def drop_in_hit(self, hit: dict[str, Any]) -> None:
        """Drop in a part another catalog found, the way its catalog says (``drop``): a catalog or My library
        entry, a STEP file (imported with the part's product page), or the vendor's API (which keeps it too)."""
        drop = hit.get("drop") or {}
        if drop.get("entry"):
            self.drop_in(drop["entry"], drop.get("choices") or {}, drop.get("size"))
        elif drop.get("step"):
            prefill = {"vendor": hit.get("vendor") or "own", "part_number": hit.get("part_number"),
                       "description": hit.get("title"), "page_url": hit.get("url"),
                       "filename": Path(drop["step"]).name}
            self.import_step_file(drop["step"], prefill={k: v for k, v in prefill.items() if v})
        elif drop.get("vendor_cad") and hit.get("part_number"):
            self.fetch_vendor_part(drop["vendor_cad"], hit["part_number"])

    def open_hit(self, hit: dict[str, Any]) -> None:
        """Open a part's exact product page in the user's own browser."""
        url = hit.get("url")
        if url:
            self.open_external(url)

    def open_external(self, url: str) -> None:
        from PySide6.QtCore import QUrl
        from PySide6.QtGui import QDesktopServices

        QDesktopServices.openUrl(QUrl(url))  # the user's own browser (app/external.py routes it)

    def _on_placed(self, out: dict[str, Any]) -> None:
        self.last_placed = out
        j = out.get("joint")
        title = (out.get("entry") or {}).get("title") or out["component"]
        msg = f"Dropped in {title} as {out['placed']}"
        if j:
            msg += f": {j['type']} — {j['why']}"
        asm = out.get("assembly") or {}
        if asm:
            msg += f" · {asm.get('dof')} DOF · {not_grounded_text(asm.get('floating') or [], asm.get('holds') or {})}"
        self.agent.add_entry("info", msg)
        self.statusBar().showMessage(msg, 12000)

    def import_step_file(self, path: str, values: dict[str, Any] | None = None,
                         prefill: dict[str, Any] | None = None, staged: bool = False) -> None:
        """Route a STEP to bought import or to a made-part agent task."""
        service = self.controller.service
        if service is None:
            QMessageBox.information(self, "Gusset", "Open a project first.")
            return
        if values is None:
            taken = {c.name for c in service.project.components} | {p.name for p in service.project.parts}
            ready, why = self.shortcut_ready()
            dialog = ImportDialog(path, taken=taken, parent=self, prefill=prefill,
                                  agent_available=ready, agent_reason=why, rebuild=self.rebuild_import,
                                  on_rebuild=self._save_import_rebuild)
            self.import_dialog = dialog
            if dialog.exec() != QDialog.DialogCode.Accepted:
                if staged:
                    Path(path).unlink(missing_ok=True)
                return
            values = dialog.values()
        values = {k: v for k, v in values.items() if k != "path"}
        rebuild = bool(values.pop("rebuild", False))
        if values.pop("kind", None) == "made":
            if staged:  # a staged vendor download never leaves the bought-component path
                Path(path).unlink(missing_ok=True)
                return
            ready, why = self.shortcut_ready()
            if not ready:
                self.statusBar().showMessage(why, 8000)
                return
            source = Path(path).resolve()
            title = f"Import {source.name} as made parts"
            if self._send_to_task(title, lambda task: compose_step_import(source, task=task, rebuild=rebuild)):
                self.statusBar().showMessage(f"Asked the agent to inspect {source.name}…", 8000)
            return
        ref = self.components.target_ref
        target = ({"component": ref["component"], "topology": ref["topology"], "index": ref.get("index")}
                  if ref else None)

        def run() -> dict[str, Any]:
            try:
                return service.import_step(path, **values, place={"target": target})
            finally:
                if staged:
                    Path(path).unlink(missing_ok=True)

        self._rebuild_after_import = rebuild
        self.controller.run_async(run, busy=f"Importing {Path(path).name}…", on_done=self._on_imported)
        self.statusBar().showMessage(f"importing {Path(path).name}…", 8000)

    # --------------------------------------------------------------- vendors
    def fetch_vendor_part(self, vendor: str, part_number: str) -> None:
        """Get STEP by part number from the vendor (McMaster: mcmaster-cli), imported and dropped in as one step."""
        service = self.controller.service
        if service is None:
            return
        ref = self.components.target_ref
        target = ({"component": ref["component"], "topology": ref["topology"], "index": ref.get("index")}
                  if ref else None)
        self.controller.run_async(lambda: service.vendor_fetch_cad(vendor, part_number, by_agent=False,
                                                                   place={"target": target}),
                                  busy=f"Fetching {part_number}…", on_done=self._on_imported)

    def fetch_bom_prices(self) -> None:
        """The BOM tab's Get prices: look up its bought parts' vendor part numbers on a thread, then show the prices."""
        service = self.controller.service
        if service is None:
            self.bom_panel.set_fetching(False)
            return

        def run() -> dict[str, Any]:
            try:
                return service.bom_fetch_prices()
            except Exception as exc:  # noqa: BLE001 - said in the status bar; the button comes back
                return {"looked_up": 0, "errors": [str(exc) or type(exc).__name__]}

        def done(result: dict[str, Any]) -> None:
            self.bom_panel.set_fetching(False)
            self.bom_panel.refresh()
            errors = result.get("errors") or []
            msg = f"Prices: looked up {result.get('looked_up', 0)} part(s)"
            if errors:
                msg += f" · {len(errors)} failed: {errors[0]}"
                from ..activity import LOG

                LOG.warn("app", f"Get prices: {len(errors)} part(s) failed", "\n".join(errors))
            self.statusBar().showMessage(msg, 10000)

        self.controller.run_async(run, busy="Getting prices…", on_done=done)

    def search_vendor_api(self, vendor: str, query: str) -> None:
        sec = self.components.vendor_sections.get(vendor)
        if not query or sec is None:
            return

        def run() -> list[dict[str, Any]]:
            v = vendors.require(vendor)
            v.require("search", by_agent=False)
            return [p.to_dict() for p in v.search(query, 8)]

        self.controller.run_async(run, busy=f"Searching {vendor}…", on_done=sec.set_results)

    def ask_live_consent(self, maker_name: str, part: str | None) -> bool:
        from .maker_dialog import ask_live_consent

        return ask_live_consent(self, maker_name, part)

    def show_makers(self, part: str | None = None) -> None:
        """"Compare makers →": the Manufacturers tab, every maker ranked for the part; Use <maker> asks the agent
        to switch it."""
        if part is not None:
            self.makers_panel.show_part(part, self.items.get(part))
        self.bottom_tabs.setCurrentWidget(self.makers_panel)

    def makers_refresh(self) -> None:
        """The makers changed (one added or removed): the Manufacturers tab forgets its comparisons."""
        self.makers_panel.cache.clear()
        name = self.process_panel.property("item")
        self.makers_panel.part = None
        self.makers_panel.show_part(name, self.items.get(name) if name else None)

    def ask_add_maker(self) -> None:
        """"+ Add manufacturer…": the user names a maker; the agent researches it and proposes it as a task."""
        from .maker_dialog import AddMakerDialog

        ok, why = self.shortcut_ready()
        if not ok:
            self.statusBar().showMessage(why, 8000)
            return
        dialog = AddMakerDialog(self)
        self.add_maker_dialog = dialog
        dialog.accepted.connect(lambda: self.send_add_maker(dialog.text()))
        dialog.open()

    def send_add_maker(self, query: str) -> bool:
        query = query.strip()
        ok, why = self.shortcut_ready()
        if not query or not ok:
            if why:
                self.statusBar().showMessage(why, 8000)
            return False
        title = f"{ADD_MAKER_PREFIX}{query}"
        sent = self._send_to_task(title, lambda task: compose_add_maker(query, task=task))
        if sent:
            self.statusBar().showMessage(f"asked the agent: {title}", 6000)
        return sent

    def show_maker_settings(self, select: str | None = None) -> None:
        from .maker_dialog import ManufacturerSettingsDialog

        dialog = ManufacturerSettingsDialog(self, controller=self.controller, select=select)
        self.maker_settings_dialog = dialog
        dialog.exec()
        self.makers_refresh()

    def show_skill_settings(self) -> None:
        from .skills_dialog import SkillSettingsDialog

        dialog = SkillSettingsDialog(self)
        self.skill_settings_dialog = dialog
        dialog.exec()
        self._apply_turn_options()  # a skill removed: agents load the rest from their next message

    def show_vendor_settings(self, vendor: str | None = None) -> None:
        from .vendor_settings import VendorSettingsDialog

        dialog = VendorSettingsDialog(self, select=vendor)
        self.vendor_settings_dialog = dialog
        dialog.exec()
        self.components.refresh_vendors()
        self._vendor_state(first=True)

    def refetch_model(self, component: str) -> None:
        service = self.controller.service
        if service is None:
            return

        def done(out: dict[str, Any]) -> None:
            if out.get("browse"):
                self.open_external(out["browse"])
                self.statusBar().showMessage(f"{component}: download its STEP on the page that opened and drop it into "
                                             "the Components panel", 12000)
            else:
                self._on_imported(out)

        self.controller.run_async(lambda: service.refetch_model(component), busy=f"Re-fetching {component}…",
                                  on_done=done)

    def unsubscribe_vendor_part(self, vendor: str, part_number: str) -> None:
        service = self.controller.service
        if service is None:
            return

        def done(out: dict[str, Any]) -> None:
            text = out.get("text") or f"Released {part_number}"
            self.agent.add_entry("info", text)
            self.statusBar().showMessage(text, 8000)

        self.controller.run_async(lambda: service.vendor_unsubscribe(vendor, part_number),
                                  busy=f"Unsubscribing {part_number}…", on_done=done)

    def _vendor_state(self, first: bool = False) -> None:
        """Vendor notices after a build: missing vendor models (offer a re-fetch) and parts that left
        the project with an API subscription (offer to release it)."""
        service = self.controller.service
        if service is None:
            return
        try:
            missing = service.missing_vendor_models()
            parts = {(c["vendor"], c["part_number"], c["component"]) for c in service.vendor_components()
                     if c["part_number"]}
        except Exception:  # noqa: BLE001 - notices must never break a build's display
            return
        self.components.show_missing_models(missing)
        if missing and first:
            names = ", ".join(m["component"] for m in missing)
            self.statusBar().showMessage(f"Vendor models missing (git-ignored): {names}. Components panel → Re-fetch.",
                                         15000)
        if self._vendor_parts is not None:
            now = {(v, pn) for v, pn, _ in parts}
            for vid, pn, comp in sorted(self._vendor_parts):
                if (vid, pn) in now:
                    continue
                v = vendors.get(vid)
                try:
                    subscribed = v is not None and pn in v.subscriptions()
                except VendorError:
                    subscribed = False
                if subscribed:
                    self.components.offer_unsubscribe(vid, pn, comp)
        self._vendor_parts = parts

    def _on_imported(self, out: dict[str, Any]) -> None:
        # The build can refresh the panel before the import transaction commits its undo step.
        self._refresh_history()
        self.last_import = out
        info = out.get("file") or {}
        spec = ", ".join(f"{k} {v}" for k, v in (out.get("spec") or {}).items() if k in ("bore", "od", "width", "thread"))
        msg = (f"Imported {info.get('file', '')} as {out['component']} ({info.get('solids')} solid(s), file units "
               f"{', '.join(info.get('file_units') or ['?'])}{', healed' if info.get('healed') else ''}) · frames "
               f"{', '.join(out.get('frames') or {})}" + (f" · spec {spec}" if spec else ""))
        if out.get("fetched"):
            v = vendors.get(out["fetched"]["vendor"])
            msg = f"Fetched {out['fetched']['part_number']} from {v.name if v else out['fetched']['vendor']} · " + msg
        if out.get("refetched"):
            msg = f"{out['component']}'s model is back · " + msg
        self.agent.add_entry("info", msg)
        if out.get("placed"):
            self._on_placed(out["placed"])
        self.components.show_library_message("", error=False)
        self.statusBar().showMessage(msg, 12000)
        rebuild, self._rebuild_after_import = self._rebuild_after_import, False
        if rebuild and out.get("component") and not out.get("refetched"):  # the dialog's Rebuild box
            self.start_rebuild(out["component"], background=True)

    def _is_component(self, name: str) -> bool:
        service = self.controller.service
        return service is not None and any(c.name == name for c in service.project.components)

    def start_rebuild(self, name: str, background: bool = False) -> str | None:
        """Ask a task's agent to rebuild a STEP-imported part or component from first principles (Gusset uses the
        rebuild only when it matches the STEP). After a bought STEP import (``background``) it is a new task and the
        user's view stays where it is; the user's Rebuild click goes to the open task, as a shortcut does."""
        tasks = self.controller.tasks
        ready, why = self.shortcut_ready()
        if tasks is None or not ready:
            if not background:
                self.statusBar().showMessage(why, 8000)
            return None
        component = self._is_component(name)
        title = f"Rebuild {name} from first principles"
        if not background:
            sent = self._send_to_task(title, lambda task: compose_rebuild(name, component, task=task))
            return self.shortcut_task() if sent else None
        try:
            tid = tasks.start(title, title)["id"]
        except TaskError as exc:
            self.statusBar().showMessage(str(exc), 8000)
            return None
        self.agent.add_entry("user", title, conv=tid)
        self._send_task(tid, compose_rebuild(name, component, task=self._task(tid)), title)
        self.statusBar().showMessage(f"{tid}: the agent is rebuilding {name} from first principles", 8000)
        return tid

    def use_geometry(self, name: str, use: str) -> bool:
        """Use STEP / Use rebuild (a shortcut): the agent switches the part's or component's geometry."""
        label = "the STEP" if use == "step" else "its rebuild"
        return self.send_shortcut(f"Use {label} for {name}", "set_part_geometry", {"part": name, "use": use},
                                  "geometry")

    def add_to_library(self, component: str) -> None:
        service = self.controller.service
        if service is None:
            return
        try:
            out = service.my_library("add", component, replace=True)
        except Exception as exc:  # the refusal (McMaster) is shown in the panel, with the reason
            self.components.show_library_message(str(exc))
            self.statusBar().showMessage(str(exc).split(". ")[0], 10000)
            return
        self.components.refresh_library()
        self.components.show_library_message(f"Added {component} to My library as {out['name']}.", error=False)

    def dragEnterEvent(self, event) -> None:  # noqa: N802
        if DropZone.step_paths(event.mimeData()):
            event.acceptProposedAction()

    def dropEvent(self, event) -> None:  # noqa: N802
        paths = DropZone.step_paths(event.mimeData())
        if paths:
            event.acceptProposedAction()
            for p in paths:
                self.import_step_file(p)

    # ------------------------------------------------------------------ bridge
    def request_bridge(self) -> None:
        """Bridge from the selection bar: send the selection to the agent as a bridge request, with
        what the user typed (if anything) as the requirement."""
        refs = list(self.controller.selection)
        text = self.agent.input.toPlainText().strip()
        self.agent.input.clear()
        shown = "Bridge: " + (text or "bridge the selected components with a new part")
        self._send_to_task("Bridge the selection", lambda task: compose_message(text, refs, bridge=True, task=task),
                           refs, shown)
        self.statusBar().showMessage("asked the agent to bridge the selection", 6000)

    # ------------------------------------------------------------------- mock
    def request_mock(self) -> None:
        """Mock… from the selection bar: ask what goes at the selected attach points, then send the agent a
        mock request with the selection (it designs the mock part around them)."""
        from .. import topology
        from .mock_dialog import MockDialog

        refs = list(self.controller.selection)
        if not refs:
            return
        text = self.agent.input.toPlainText().strip()
        dialog = MockDialog(refs, [topology.label(r) for r in refs], text, self)
        self.mock_dialog = dialog
        if dialog.exec() != MockDialog.DialogCode.Accepted:
            return
        self.agent.input.clear()
        message = dialog.message()
        self._send_to_task("Mock: " + message[:60], lambda task: compose_message(message, refs, mock=True, task=task),
                           refs, "Mock: " + message)
        self.statusBar().showMessage("asked the agent for a mock part at the selection", 6000)

    def show_lock_down(self, part: str) -> None:
        """A mock's Lock down…: to a bought component the project has, or to a made part. Both go to the agent
        (the bought one as a shortcut for lock_mock), as a task the user reviews."""
        from .mock_dialog import LockDownDialog

        service = self.controller.service
        if service is None:
            return
        ok, why = self.shortcut_ready()
        if not ok:
            self.statusBar().showMessage(f"Lock down: {why}", 8000)
            return
        dialog = LockDownDialog(service, part, self)
        self.lock_dialog = dialog
        dialog.find.clicked.connect(lambda: self._find_for_mock(dialog))
        if dialog.exec() != LockDownDialog.DialogCode.Accepted:
            return
        if dialog.choice == "made":
            message = dialog.made_message()
            self._send_to_task(f"Lock down the mock {part}", lambda task: message + task_note(task), shown=message)
            return

        args = dict(dialog.lock_args)
        self.send_shortcut(f"Lock down the mock {args['part']} to {args['component']}", "lock_mock", args, "lock_down")

    def _find_for_mock(self, dialog) -> None:
        """Find a part… in the lock-down dialog: Components, searched for the mock's description."""
        words = " ".join((dialog.prov.get("description") or dialog.part).replace(",", " ").split()[:4])
        dialog.reject()
        self.show_components()
        self.components.search_box.setText(words)
        self.statusBar().showMessage(f"find the part that replaces {dialog.part}: drop it in or import its STEP, then "
                                     "Lock down… again", 12000)

    def revise_mock(self, part: str) -> None:
        self.agent.input.setPlainText(f"Revise the mock {part}: ")
        self.agent.input.setFocus()
        cursor = self.agent.input.textCursor()
        cursor.movePosition(cursor.MoveOperation.End)
        self.agent.input.setTextCursor(cursor)

    def _on_bridge_proposed(self, proposal: dict[str, Any]) -> None:
        self.last_bridge = proposal
        self.viewer.set_ghost(None)
        self.agent.variants.set_proposal(proposal)
        ok = sum(1 for v in proposal["variants"] if v.get("ok"))
        self.statusBar().showMessage(f"bridge {proposal['id']}: {len(proposal['variants'])} variant(s), {ok} without "
                                     "problems; hover a card to see its ghost", 10000)

    def _variant(self, letter: str | None) -> dict[str, Any] | None:
        prop = self.agent.variants.proposal or {}
        return next((v for v in prop.get("variants", []) if v["letter"] == letter), None)

    def preview_variant(self, letter: str | None) -> None:
        """Show a variant's ghost (the new part, its screws, the bridged parts' new holes)."""
        v = self._variant(letter)
        self.viewer.set_ghost(v.get("ghost") if v else None)
        if v and v.get("ghost"):
            self.statusBar().showMessage(f"{letter}: {v.get('description')} · {v.get('mass_g')} g · flexes "
                                         f"{v.get('flex_mm')} mm {v.get('flex_case') or ''} under "
                                         f"{self.agent.variants.proposal['context']['load']['force']} N", 6000)

    def apply_variant(self, bridge: str, letter: str) -> None:
        """Use on a variant card (a shortcut): the agent applies it in a task the user reviews."""
        card = self.agent.variants.cards.get(letter)
        what = (card.variant.get("description") or card.variant.get("template") or "") if card else ""
        self.send_shortcut(f"Use bridge variant {letter}" + (f": {what}" if what else ""), "apply_bridge",
                           {"variant": letter, "bridge": bridge}, "bridge")

    def _on_bridge_applied(self, report: dict[str, Any]) -> None:
        self.agent.variants.mark_applied(report["applied"])
        self.viewer.set_ghost(None)
        self.loose_shown.discard(report["part"])
        if report["part"] in self.items:
            self._show_item(report["part"])
            self.bottom_tabs.setCurrentWidget(self.process_panel)
        c = report["checks"]
        inter = len(c["interference"]) + len(c["motion_interference"])
        dfm = report["dfm"].get(report["part"], {})
        tasks = self.controller.tasks
        where = (f"Staged {report['applied']} in {tasks.open_id}" if tasks is not None and tasks.open_id
                 else f"Applied {report['applied']}")
        msg = (f"{where}: {report['part']} ({report.get('tag')}) · DFM {dfm.get('errors', 0)} error(s), "
               f"{dfm.get('warnings', 0)} warning(s) · {inter} interference · {c['dof']} DOF · "
               f"{not_grounded_text(c['floating'], c.get('holds') or {})}")
        self.agent.add_entry("info", msg)
        self.statusBar().showMessage(msg, 15000)

    def _sync_variant_cards(self) -> None:
        """A task that used a variant was rejected: the cards show what the project has applied."""
        prop = self.agent.variants.proposal
        tasks = self.controller.tasks
        if not prop or tasks is None:
            return
        live = tasks.service.applied_bridges()
        self.agent.variants.set_applied(next((letter for uid, letter in live if uid == prop.get("uid")), None))

    def _on_bridge_state(self, state: dict[str, Any]) -> None:
        """After undo or redo: the cards show which variant is applied now; an undone apply makes
        every card appliable again (the proposal is still valid)."""
        prop = self.agent.variants.proposal
        if not prop or prop["id"] not in state:
            return
        before = self.agent.variants.applied()
        letter = state[prop["id"]]
        self.agent.variants.set_applied(letter)
        if before and not letter:
            self.statusBar().showMessage(f"bridge {before} undone: its variants can be applied again", 8000)

    # ----------------------------------------------------------------- history
    def _refresh_history(self) -> None:
        service = self.controller.service
        try:
            summary = service.history_summary(limit=0) if service else {}
        except HistoryError:  # a task's sandbox closed after this refresh was queued: its files are gone
            project = self.controller.project_service
            summary = project.history_summary(limit=0) if project is not None and project is not service else {}
        for verb, act in (("undo", self.act_undo), ("redo", self.act_redo)):
            step = summary.get(verb)
            label = act.iconText()
            act.setEnabled(bool(summary.get(f"can_{verb}")))
            act.setText(label + " " + step.replace("&", "&&") if step else label)
        self._refresh_tasks()  # Tasks shows the project's task and revert history

    def undo(self) -> None:
        service = self.controller.service
        if service is not None:
            self.controller.run_async(service.undo, busy="Undoing…")

    def redo(self) -> None:
        service = self.controller.service
        if service is not None:
            self.controller.run_async(service.redo, busy="Redoing…")

    # ----------------------------------------------------------- DFM / views
    def _display(self, fit: bool | list[str] = False, assembly: dict[str, Any] | None = None) -> None:
        """Show the build in the viewport in one pass (``fit``: everything, or the named items). ``assembly``: a
        build so far's (``_show_partial``), else the window's."""
        hidden = self.loose - self.loose_shown
        mine = self.hidden if self.diff is None else set()  # a diff shows every part a task touched
        items = [flat_variant(i, self.items[i.source]) if i.source in self.flat_view else i for i in self.scene_items
                 if not (i.placement is None and i.name in hidden) and not visibility.part_hidden(mine, i.name)]
        assembly = self.assembly if assembly is None else assembly
        asm = assembly if (assembly or {}).get("ok") else {}
        core = self.viewer.core
        if core is not None:
            # A relation can span the isolated part and another body. Keep its other end in place
            # without putting the body back in the scene or making it pickable.
            hid = self.isolated["hid"] if self.isolated and self.diff is None else set()
            core.annotations.isolated_placements = {i.name: i.placement for i in self.scene_items
                                                    if i.placement is not None and f"part:{i.name}" in hid}
            core.annotations.hidden = self._hidden_marks()
        self.viewer.set_scene(items, joints=asm.get("joints", []), cosmetics=asm.get("cosmetics", []),
                              annotations=asm.get("annotations"), fit=fit)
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
            self.viewer.fit_to([name])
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
        return self._show_finding_refs(finding, refs)

    # ------------------------------------------------------------------ agent
    def send_message(self, text: str) -> None:
        """The message box: to the shown task's agent, or to the main agent (the dispatcher), which answers or
        hands the request to a task agent. While Mark up has regions, Send sends them with the message."""
        if self.markup_active() and self.viewer.core.markup.marks:
            self.send_markup(text)
            return
        self._dispatch_markup = []
        refs = list(self.controller.selection)
        tasks = self.controller.tasks
        tid = self.agent.current
        if tid and tasks is not None and tasks.is_open(tid):
            self.agent.add_entry("user", text, refs=refs, conv=tid)
            self.controller.turn_selection[tid] = refs
            self._send_task(tid, compose_message(text, refs, task=self._task(tid)), text)
            return
        if tid:
            self.statusBar().showMessage(f"{tid} is closed: the main agent starts a new task for this", 8000)
            self.agent.show_conversation("")
        self.agent.add_entry("user", text, refs=refs, conv="")
        self._dispatch_message = compose_message(text, refs)
        self._dispatch_shown = (text, refs)
        self._send(compose_dispatch(text, refs, self._open_lines()), text)

    def _open_lines(self) -> list[dict[str, Any]]:
        tasks = self.controller.tasks
        if tasks is None:
            return []
        out = []
        for tid in tasks.open_ids:
            try:
                out.append(self.controller._task_line(tasks.get(tid)) | {"id": tid})
            except Exception:  # noqa: BLE001 - a task file being rewritten: left out this time
                continue
        return out

    def _send(self, message: str, request: str) -> bool:
        """Start a turn of the main agent (the dispatcher); ``request`` is what the user asked (a task it starts is
        titled after it)."""
        self.controller.begin_turn(request)
        return self.session.send(message)

    def _task(self, tid: str | None) -> dict[str, Any] | None:
        tasks = self.controller.tasks
        if tasks is None or not tid:
            return None
        try:
            return tasks.public(tasks.get(tid))
        except Exception:  # noqa: BLE001 - a task file being rewritten: no note this time
            return None

    def task_session(self, tid: str) -> AgentSession:
        """A task agent's session (made on first use, resuming the task's Claude session)."""
        sess = self.task_sessions.get(tid)
        if sess is not None:
            return sess
        sess = AgentSession(self, agent=tid)
        task = self._task(tid)
        sess.session_id = (task or {}).get("session_id")
        # a task keeps the CLI its conversation began in; a new one starts in the picked CLI
        sess.backend = split_session(sess.session_id)[0] if sess.session_id else self.agent.agent_name()
        sess.status = self.cli_status.get(sess.backend)
        sess.project_root = self.session.project_root
        sess.control_env = self.session.control_env
        sess.model, sess.effort = self._turn_options_for(sess.backend)
        self._wire_task_session(sess, tid)
        self.task_sessions[tid] = sess
        return sess

    def _wire_task_session(self, sess: AgentSession, tid: str) -> None:
        sess.event.connect(lambda ev, t=tid: self.agent.on_event(ev, t))
        sess.busyChanged.connect(lambda busy, t=tid: self._on_task_busy(t, busy))

    def _send_task(self, tid: str, message: str, request: str) -> bool:
        """Start a turn of a task's agent, or queue it behind the turn it is in (or the dispatcher's)."""
        sess = self.task_session(tid)
        if sess.busy or tid in self._task_queue or tid in self._wrapping:
            self._task_queue.setdefault(tid, []).append((message, request))
            return True
        self.controller.begin_turn(request, tid)
        ok = self._turn_session(tid).send(message)
        if not ok and self.controller.tasks is not None:
            self.controller.tasks.active.discard(tid)
        return ok

    def _on_task_message(self, tid: str, text: str, kind: str) -> None:
        """The dispatcher started a task (``kind`` "start") or passed the user's message on to an open one: the
        task's agent gets it at once, while the dispatcher finishes its turn (queued behind the task agent's own
        turn)."""
        task = self._task(tid)
        if task is None:
            return
        shown, refs = self._dispatch_shown
        message = (compose_task_start if kind == "start" else compose_task_message)(self._dispatch_message, text, task)
        self.agent.show_task(task)
        self.controller.turn_selection[tid] = list(refs)
        self.agent.add_entry("user", shown, conv=tid, refs=refs, markup=self._dispatch_markup,
                             **{"from": "You, via the main agent"})
        if text:
            self.agent.add_entry("info", f"Main agent: {text}", conv=tid)
        self._task_queue.setdefault(tid, []).append((message, shown or task["title"]))
        self._sync_open_tasks()
        self._flush_task_queue(tid)

    def _flush_task_queue(self, only: str | None = None) -> None:
        for tid in list(self._task_queue if only is None else [only]):
            queue = self._task_queue.get(tid)
            if not queue or self.task_session(tid).busy or tid in self._wrapping:
                continue
            message, request = queue.pop(0)
            if not queue:
                del self._task_queue[tid]
            tasks = self.controller.tasks
            if tasks is None or not tasks.is_open(tid):
                self._task_queue.pop(tid, None)
                continue
            self.controller.begin_turn(request, tid)
            if not self._turn_session(tid).send(message):
                tasks.active.discard(tid)

    def agents_busy(self) -> bool:
        return self.session.busy or any(s.busy for s in self.task_sessions.values())

    def agents_idle(self) -> bool:
        """No agent is working or waiting to start, and every task agent's turn has been wrapped up."""
        tasks = self.controller.tasks
        return not self.agents_busy() and not self._task_queue and not self._wrapping and not self._preparing \
            and not (tasks is not None and tasks.turn_active)

    def _on_agent_busy(self, busy: bool) -> None:
        """The dispatcher's turn started or ended (a task it started or messaged began already; anything still
        queued goes now)."""
        if not busy:
            self._flush_task_queue()
        self._on_any_busy()

    def _on_task_busy(self, tid: str, busy: bool) -> None:
        self.agent.set_busy(busy, tid)
        if not busy:
            tasks = self.controller.tasks
            sess = self.task_sessions.get(tid)
            if tasks is not None and tasks.task_dir(tid).is_dir():
                tasks.save_chat(tid, self.agent.saved_entries(tid))
            self._wrapping.add(tid)
            # the session is recorded on the pool: another task's work can hold the task manager for many seconds
            self.controller.end_turn(tid, on_done=lambda _r, t=tid: self._wrapped(t),
                                     session_id=sess.session_id if sess is not None else None)
        self._on_any_busy()

    def _wrapped(self, tid: str) -> None:
        self._wrapping.discard(tid)
        self._flush_task_queue(tid)

    def _on_any_busy(self) -> None:
        busy = self.agents_busy()
        self.busy_gear.set_agent(busy)
        self.tasks_panel.set_busy(busy)
        self.act_markup.setEnabled(not self.session_for_current().busy)
        self._sync_open_tasks()
        self._update_task_banner()
        self._update_shortcuts()

    def session_for_current(self) -> AgentSession:
        tid = self.agent.current
        return self.task_session(tid) if tid else self.session

    def stop_agent(self) -> None:
        """Stop: the shown conversation's agent (and the turns queued for it)."""
        tid = self.agent.current
        if tid:
            self._task_queue.pop(tid, None)
        self.session_for_current().stop()

    def _sync_open_tasks(self) -> None:
        tasks = self.controller.tasks
        self.agent.set_open_tasks([t for t in (self._task(tid) for tid in (tasks.open_ids if tasks else [])) if t])

    def _on_conversation(self, conv_id: str) -> None:
        """The user opened a task's conversation: the viewport previews that task (while it is open); the main
        agent's: the viewport shows the project again."""
        tasks = self.controller.tasks
        if conv_id and tasks is not None:
            self._ensure_chat(conv_id)
            if tasks.is_open(conv_id) and self.controller.preview_id != conv_id:
                self.controller.set_preview(conv_id)
        elif not conv_id and self.controller.previewing:
            self.controller.set_preview(None)
        self.act_markup.setEnabled(not self.session_for_current().busy)
        self._update_task_banner()
        self._update_shortcuts()

    def _ensure_chat(self, tid: str) -> None:
        """A task's saved conversation, loaded the first time it is shown in this session."""
        tasks = self.controller.tasks
        if tasks is not None and not self.agent.conversation(tid).entries:
            self.agent.load_entries(tid, tasks.load_chat(tid))

    def open_conversation(self, tid: str) -> None:
        """Show a task's conversation (its card at the top) in the Agent dock."""
        self._ensure_chat(tid)
        task = self._task(tid)
        if task is not None:
            self.agent.show_task(task)
        self.agent_dock.show()
        self.agent_dock.raise_()
        self.agent.show_conversation(tid)

    def _send_to_task(self, title: str, compose, refs: list[dict[str, Any]] | None = None, shown: str | None = None,
                      task_id: str | None = None) -> bool:
        """A UI shortcut or a request made from the UI goes straight to a task's agent: ``task_id``, else the
        shown conversation's open task, else the previewed one, else a new task titled ``title``. ``compose`` makes
        the message from the task's record."""
        tasks = self.controller.tasks
        if tasks is None:
            return False
        tid = task_id or self.shortcut_task()
        if tid is None:
            try:
                tid = tasks.start(title, shown or title)["id"]
            except TaskError as exc:
                self.statusBar().showMessage(str(exc), 8000)
                return False
        self.open_conversation(tid)
        self.controller.turn_selection[tid] = list(refs or [])
        self.agent.add_entry("user", shown or title, conv=tid, refs=list(refs or []))
        return self._send_task(tid, compose(self._task(tid)), shown or title)

    def shortcut_task(self) -> str | None:
        """The open task a shortcut goes to: the shown conversation's, else the previewed one (None: a new task)."""
        tasks = self.controller.tasks
        if tasks is None:
            return None
        for tid in (self.agent.current, self.controller.preview_id):
            if tid and tasks.is_open(tid):
                return tid
        return None

    # ------------------------------------------------------------------ tasks
    def _open_task(self) -> dict[str, Any] | None:
        """The open task the banner is about: the previewed one, else the shown conversation's, else the newest."""
        tasks = self.controller.tasks
        if tasks is None:
            return None
        for tid in (self.controller.preview_id, self.agent.current, tasks.open_id):
            if tid and tasks.is_open(tid):
                return self._task(tid)
        return None

    def _task_root(self) -> Path | None:
        service = self.controller.project_service
        return service.root / TASKS_DIR if service else None

    def _refresh_tasks(self, select: str | None = None) -> None:
        tasks = self.controller.tasks
        service = self.controller.project_service
        try:
            steps = service.history.steps() if service else []
        except Exception:  # noqa: BLE001 - an unreadable history log: no revert rows
            steps = []
        self.tasks_panel.set_tasks([tasks.public(t) for t in tasks.tasks()] if tasks else [], self._task_root(),
                                   select=select, history=steps)

    def _build_task_banner(self) -> QWidget:
        bar = QWidget()
        bar.setObjectName("taskBanner")
        bar.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        layout = QHBoxLayout(bar)
        layout.setContentsMargins(10, 3, 10, 3)
        self.task_banner_label = QLabel("")
        self.task_banner_label.setObjectName("taskBannerLabel")
        self.task_review_button = QToolButton(text="Review", objectName="taskReview")
        self.task_review_button.clicked.connect(lambda: self.task_action("chat", (self._open_task() or {}).get("id", "")))
        layout.addWidget(self.task_banner_label, 1)
        layout.addWidget(self.task_review_button)
        bar.hide()
        return bar

    def _update_task_banner(self) -> None:
        task = self._open_task()
        if task is None:
            self.task_banner.hide()
            return
        previewing = self.controller.previewing
        tasks = self.controller.tasks
        others = len(tasks.open_ids) - 1 if tasks else 0
        what = {"open": "its agent is staging it", "proposed": "waiting for your review", "blocked": "waiting for a fix",
                "changes": "you asked for changes"}.get(task["status"], task["status"])
        if previewing:
            text = f"<b>Previewing {task['id']}</b> · {html_escape(task['title'])} · not applied ({what})"
        else:
            text = f"<b>{task['id']}</b> is open · {html_escape(task['title'])} · {what}"
        if others > 0:
            text += f" · {others} more open"
        self.task_banner_label.setText(text)
        self.task_banner.setProperty("previewing", previewing)
        self.task_banner.style().unpolish(self.task_banner)
        self.task_banner.style().polish(self.task_banner)
        self.task_banner.show()

    def _agent_staged(self, task: str, tool: str) -> None:
        """Open once per task. Respect Hide diff and leave background tasks in the background."""
        if not self.has_scratchpad(task):
            return
        if task != self.controller.preview_id:
            if task not in self._staged_tasks:
                self._pending_diffs.add(task)
            return
        animate = tool not in ("", "collect_group") and not self.showing_me
        if self.scratch and self.scratch["owner"] == task:
            self.scratch["animate"] = animate or self.scratch.get("animate", False)
            self._staged_tasks.add(task)
            self._scratch_timer.start(100)
        elif task not in self._staged_tasks and self.scratch is None and self.diff is None:
            self._staged_tasks.add(task)
            # A loose component can be about to replace an assembly instance.
            # Keep the assembly framed when the Diff panel first appears.
            self.show_scratchpad(task, refit=not self.assembly)
            if self.scratch:
                self.scratch["animate"] = animate

    def _on_preview_changed(self, on: bool) -> None:
        self.stage_motion.stop()
        tid = self.controller.preview_id
        if self.scratch is not None and self.scratch["owner"] != tid:
            self.hide_scratchpad()  # the user previews another model: the scratchpad's makes way
        if on and tid and self.agent.current != tid:  # previewing a task shows its agent's conversation
            self._ensure_chat(tid)
            task = self._task(tid)
            if task is not None:
                self.agent.show_task(task)
            self.agent.show_conversation(tid)
        if tid in self._pending_diffs:
            self._pending_diffs.remove(tid)
            self._agent_staged(tid, "")
        self._update_task_banner()
        self._refresh_history()
        self.statusBar().showMessage("Showing the task's staged project: edits here join the task" if on else
                                     "Showing the project", 6000)

    def _on_task_event(self, kind: str, task: dict[str, Any]) -> None:
        self.agent.task_root = self._task_root()
        if kind == "reverted":
            self._refresh_tasks(select=task["id"])
            self.statusBar().showMessage(f"Reverted to {task['id']} as one step (Ctrl+Z undoes it)", 8000)
            return
        if kind == "discarded":
            self.agent.drop_conversation(task["id"])
            sess = self.task_sessions.pop(task["id"], None)
            if sess is not None:
                sess.stop()
                sess.deleteLater()
        else:
            self.agent.show_task(task)
            if kind == "card" and self.controller.tasks is not None:
                self.controller.tasks.save_chat(task["id"], self.agent.saved_entries(task["id"]))
        self._sync_open_tasks()
        if kind in ("rejected", "discarded"):
            self._sync_variant_cards()
        if kind == "applied" and task.get("revisions") and task["revisions"][-1].get("makers"):
            self.makers_refresh()  # a maker the user approved: compare again with it
        if kind == "applied" and task.get("revisions") and task["revisions"][-1].get("skills"):
            self._apply_turn_options()  # the user's skills changed: agents load them from their next message
        self._refresh_tasks(select=task["id"])
        self._update_task_banner()
        if self.scratch is not None and self.scratch["owner"] == task["id"]:
            if kind in ("applied", "rejected", "discarded"):
                self.hide_scratchpad()  # the task's scratchpad goes with it
            elif kind == "proposed":
                self.refresh_scratchpad()  # numbered as its card now
        msg = {"opened": f"{task['id']}: staging the agent's changes in a copy of the project",
               "proposed": f"{task['id']} is ready for your review",
               "applied": (f"Applied {task['id']} as one step (Ctrl+Z undoes it)" if task.get("step") or not
                           ((task.get("revisions") or [{}])[-1].get("makers")
                            or (task.get("revisions") or [{}])[-1].get("skills")) else
                           f"Applied {task['id']}: your skills changed (Settings → Skills)" if
                           (task.get("revisions") or [{}])[-1].get("skills") else
                           f"Applied {task['id']}: the manufacturer is saved for you (Settings → Manufacturers "
                           "removes it)"),
               "rejected": f"Rejected {task['id']}: the project did not change"}.get(kind)
        if kind == "changed" and task["status"] in ("applied", "undone", "reverted"):
            msg = f"{task['id']} {task['status']}"
        if msg:
            self.statusBar().showMessage(msg, 8000)

    def _on_task_approved(self, result: dict[str, Any]) -> None:
        """A successful Approve closes the task's conversation: the Agent tab shows the main agent's again."""
        if self.agent.current == result["task"]:
            self.agent.show_conversation("")
            self.agent_dock.show()
            self.agent_dock.raise_()

    def task_action(self, action: str, task_id: str) -> None:
        """Handle an action from the chat card or Tasks (taskdiff, revert and the review actions)."""
        tasks = self.controller.tasks
        if tasks is None or not task_id:
            return
        if action in ("option", "material", "optdiff", "geometry"):
            self.card_action(action, task_id)
        elif action in ("position_allow", "position_joint"):
            self.answer_position(task_id, action == "position_allow")
        elif action in ("overlap_allow", "overlap_fix"):
            self.answer_interference(task_id, action == "overlap_allow")
        elif action in ("modify_allow", "modify_other"):
            self.answer_modify(task_id, action == "modify_allow")
        elif action == "approve":
            self.controller.run_async(tasks.apply, task_id, busy=f"Applying {task_id}…", on_done=self._on_task_approved)
        elif action == "reject":
            self.controller.run_async(tasks.reject, task_id, busy=f"Rejecting {task_id}…")
        elif action == "show":
            self.tasks_dock.show()
            self.tasks_dock.raise_()
            self.tasks_panel.select(task_id)
        elif action == "chat":
            self.open_conversation(task_id)
        elif action == "taskdiff":  # an open task's Diff (what it stages); a closed one's Changes
            if tasks.is_open(task_id):
                self.show_scratchpad(task_id)
            else:
                self.show_task_diff(task_id)
        elif action == "showme" and "/" in task_id:  # a part's Show me on the task card
            tid, part = task_id.split("/", 1)
            then = lambda: self._focus_part(part)  # noqa: E731
            if tasks.is_open(tid):
                self.show_scratchpad(tid, then=then)
            else:
                self.show_task_diff(tid, then=then)
        elif action == "revert":
            self.revert_to_task(task_id)
        elif action in ("diff", "markup") and "/" in task_id:
            tid, part = task_id.split("/", 1)
            then = (lambda: self.mark_up(tid if tasks.is_open(tid) else None)) if action == "markup" else None
            self.show_part_diff(part, task=tid, then=then)

    def answer_position(self, ref: str, allow: bool) -> bool:
        """The user's answer on a position card (``ref`` is ``T-n/component``): Allow records their yes in the task and
        sends the agent fix_position at the position they saw (a shortcut); Use a joint tells the agent to join it.
        Only this click answers it: the agent has no tool that does."""
        from ..agent.prompt import compose_message

        tasks = self.controller.tasks
        try:
            tid, component = ref.split("/", 1)
            card = ((tasks.get(tid).get("cards") or {}).get("positions") or {})[component]
        except (ValueError, KeyError, TaskError, AttributeError) as exc:
            self.statusBar().showMessage(f"no position card {ref}: {exc}", 8000)
            return False
        ok, why = self.shortcut_ready()
        if ok and self.task_session(tid).busy:
            ok, why = False, f"{tid}'s agent is working: wait for its turn to end"
        if not ok:
            self.statusBar().showMessage(why, 8000)
            return False
        tasks.answer_position(tid, component, allow)
        at, rotate = card["at"], card["rotate"]
        if allow:
            where = "(" + ", ".join(f"{float(v):g}" for v in at) + ")"
            return self.send_shortcut(f"Allow: fix {component} in place at {where}", "fix_position",
                                      {"component": component, "at": at, "rotate": rotate}, "position", task_id=tid)
        title = f"Use a joint for {component}, not a position"
        text = (f"{title}: join it by a face, frame or edge of what should hold it (add_joint, fasten or place), or "
                "ask me what should hold it.")
        return self._send_to_task(title, lambda task: compose_message(text, [], task=task), task_id=tid)

    def answer_interference(self, ref: str, allow: bool) -> bool:
        """The user's answer on an interference card (``ref`` is ``T-n/a/b``): Allow records their yes in the task (the
        pair may overlap up to the volume the card showed) and tells the agent to propose; Fix the overlap tells it to
        fix the geometry. Only this click answers it: the agent has no tool that does."""
        from ..agent.prompt import compose_message

        tasks = self.controller.tasks
        try:
            tid, pair = ref.split("/", 1)
            card = ((tasks.get(tid).get("cards") or {}).get("interferences") or {})[pair]
        except (ValueError, KeyError, TaskError, AttributeError) as exc:
            self.statusBar().showMessage(f"no interference card {ref}: {exc}", 8000)
            return False
        ok, why = self.shortcut_ready()
        if ok and self.task_session(tid).busy:
            ok, why = False, f"{tid}'s agent is working: wait for its turn to end"
        if not ok:
            self.statusBar().showMessage(why, 8000)
            return False
        tasks.answer_interference(tid, pair, allow)
        a, b = card["components"]
        if allow:
            title = f"Allow: {a} and {b} may overlap"
            text = (f"{title} (up to {float(card['volume']):.2f} mm³) in this task, as you asked. Their interference "
                    "no longer blocks it: run check_assembly, then propose_task with a note on the overlap and why.")
        else:
            title = f"Fix the overlap of {a} and {b}"
            text = (f"{title}: change the geometry or the joints so they no longer overlap, check_assembly, then "
                    "propose the task; or ask me if you cannot.")
        return self._send_to_task(title, lambda task: compose_message(text, [], task=task), task_id=tid)

    def answer_modify(self, ref: str, allow: bool) -> bool:
        """The user's answer on a modify card (``ref`` is ``T-n/component``): Allow records their yes in the task (the
        agent's modify_bought takes it from then on) and tells the agent; Find another way tells it to change the made
        parts instead. Only this click answers it: the agent has no tool that does."""
        from ..agent.prompt import compose_message

        tasks = self.controller.tasks
        try:
            tid, component = ref.split("/", 1)
            card = ((tasks.get(tid).get("cards") or {}).get("modify") or {})[component]
        except (ValueError, KeyError, TaskError, AttributeError) as exc:
            self.statusBar().showMessage(f"no modify card {ref}: {exc}", 8000)
            return False
        ok, why = self.shortcut_ready()
        if ok and self.task_session(tid).busy:
            ok, why = False, f"{tid}'s agent is working: wait for its turn to end"
        if not ok:
            self.statusBar().showMessage(why, 8000)
            return False
        tasks.answer_modify(tid, component, allow)
        if allow:
            title = f"Allow: modify {component}"
            changes = "; ".join(card.get("changes") or [])
            text = (f"{title} ({card.get('label') or 'the bought part'}): {changes}. I allow it in this task: load the "
                    "gusset:gusset-modified-bought skill and make it with modify_bought.")
        else:
            title = f"Find another way than modifying {component}"
            text = (f"{title}: keep {component} as it is bought, and change the made parts (or choose another catalog "
                    "part) instead. Ask me if you see no way.")
        return self._send_to_task(title, lambda task: compose_message(text, [], task=task), task_id=tid)

    def request_modify(self, component: str) -> bool:
        """Modify… on a bought component's process panel: the user chooses to have it machined or turned to fit. The
        dialog asks what changes; the request goes to a task's agent, and the click is the user's Allow for that
        component in that task."""
        from ..agent.prompt import compose_message
        from .modify_dialog import ModifyBoughtDialog

        tasks = self.controller.tasks
        item = self.items.get(component) or {}
        prov = item.get("provenance") or {}
        if tasks is None or prov.get("kind") != "bought":
            return False
        ok, why = self.shortcut_ready()
        if not ok:
            self.statusBar().showMessage(why, 8000)
            return False
        dlg = ModifyBoughtDialog(component, provenance_detail(prov), self)
        if dlg.exec() != QDialog.DialogCode.Accepted or not dlg.text():
            return False
        title = f"Modify {component}"
        tid = self.shortcut_task()
        if tid is None:
            try:
                tid = tasks.start(title, title)["id"]
            except TaskError as exc:
                self.statusBar().showMessage(str(exc), 8000)
                return False
        tasks.grant_modify(tid, component, dlg.text())
        text = dlg.message()
        return self._send_to_task(title, lambda task: compose_message(text, [], task=task), task_id=tid)

    def show_bought(self, component: str) -> None:
        """Show the bought part a modified bought part starts from: its row, its panel, beside the assembly."""
        if component not in self.items:
            self.statusBar().showMessage(f"{component} is not built", 6000)
            return
        self.tree.select_name(component)
        self._on_tree_activated(component)

    def card_action(self, action: str, ref: str) -> None:
        """A click on a task agent's card (``ref`` is ``T-n/part/k``): Show me opens that option's changes in the
        viewport; Use (an option) and a material are shortcuts to the task's agent (Gusset has no manual edits)."""
        tasks = self.controller.tasks
        try:
            tid, part, index = ref.rsplit("/", 2)
            k = int(index)
            task = tasks.get(tid)
        except (ValueError, TaskError, AttributeError) as exc:
            self.statusBar().showMessage(str(exc), 8000)
            return
        cards = task.get("cards") or {}
        if action == "optdiff":
            try:
                spec = tasks.option_spec(tid, part, k)
            except TaskError as exc:
                self.statusBar().showMessage(str(exc), 8000)
                return
            label = cards["parts"][part]["options"][k]["label"]
            title = (f"<b>Option {chr(65 + k)} · {html_escape(part)}</b> · {html_escape(label)} · {tid}: "
                     + ("new part" if spec.get("additions_only") else "as drawn → this option"))
            self._enter_diff({"part": part, "task": tid, "rev": None, "a": None, "b": None, "scope": "part",
                              "option": k}, spec, title, [])
            return
        if action == "option":
            opt = ((cards.get("parts") or {}).get(part) or {}).get("options", [])[k]
            self.send_shortcut(f"Use option {chr(65 + k)} for {part}: {opt['label']}", "use_part_option",
                               {"part": part, "option": k}, "part_option", task_id=tid)
        elif action == "material":
            row = next(r for r in (cards.get("ready") or {}).get("parts", []) if r["part"] == part)
            material = row["materials"][k]["material"]
            self.send_shortcut(f"Make {part} from {material}", "set_material", {"part": part, "material": material},
                               "material", task_id=tid)
        elif action == "geometry":  # the ready card's Use STEP (0) / Use rebuild (1)
            use = "step" if k == 0 else "rebuild"
            label = "the STEP" if use == "step" else "its rebuild"
            self.send_shortcut(f"Use {label} for {part}", "set_part_geometry", {"part": part, "use": use},
                               "geometry", task_id=tid)

    def highlight_parts(self, label: str, names: list[str]) -> None:
        """A row in Tasks was clicked: highlight every part, component and instance it touched."""
        if self.viewer.core is None or self.diff is not None:
            return
        seen = [n for n in names if self.viewer.core.items_for(n)]
        if not names:
            self.end_show_me()
            self.statusBar().showMessage(f"{label} changed no parts", 6000)
        elif not seen:
            self.statusBar().showMessage(f"{label}: {', '.join(names)} not in the view", 6000)
        else:
            self.show_me(label, names=seen, key=f"task:{label}", text=", ".join(seen))

    def highlight_task(self, task_id: str) -> None:
        tasks = self.controller.tasks
        if tasks is not None:
            self.highlight_parts(task_id, task_parts(tasks.get(task_id)))

    def revert_to_task(self, task_id: str, confirm: bool = True) -> None:
        """Revert to: put the project back as it was right after ``task_id``, as one undoable step, once the user
        confirms what it takes back."""
        tasks = self.controller.tasks
        if tasks is None:
            return
        if self.agents_busy():
            self.statusBar().showMessage("An agent is working; revert when it is done", 6000)
            return
        try:
            if tasks.open_id is not None:
                raise RuntimeError(f"{tasks.open_id} waits for review; approve or reject it first")
            plan = tasks.revert_plan(task_id)
        except Exception as exc:  # noqa: BLE001 - said in the status bar
            self.statusBar().showMessage(str(exc), 8000)
            return
        if not plan["files"]:
            self.statusBar().showMessage(f"Nothing changed since {task_id}", 6000)
            return
        if confirm and not self._confirm_revert(plan):
            return
        self.controller.run_async(tasks.revert_to, task_id, busy=f"Reverting to {task_id}…")

    def _confirm_revert(self, plan: dict[str, Any]) -> bool:
        tid = plan["task"]
        later = plan["tasks"] + plan["steps"]
        what = (", ".join(later[:6]) + (f" and {len(later) - 6} more" if len(later) > 6 else "")) if later else \
            "the changes made since"
        files = plan["files"]
        text = (f"This takes back {what}, in {len(files)} file{'s' if len(files) != 1 else ''}: "
                + ", ".join(files[:8]) + (" …" if len(files) > 8 else "") + ".")
        if plan["outside"]:
            text += "\n\nChanged outside Gusset since, and overwritten: " + ", ".join(plan["outside"]) + "."
        box = QMessageBox(self)
        box.setStyleSheet("QLabel#qt_msgbox_informativelabel { min-width: 380px; }")
        box.setWindowTitle("Revert to " + tid)
        box.setText(f"Revert the project to just after {tid}?")
        box.setInformativeText(text + "\n\nOne step in the history: Edit ▸ Undo (Ctrl+Z) brings them back. "
                               "Later tasks stay in Tasks, marked Reverted.")
        revert = box.addButton("Revert", QMessageBox.ButtonRole.AcceptRole)
        box.addButton(QMessageBox.StandardButton.Cancel)
        box.setDefaultButton(revert)
        self.revert_box = box
        box.exec()
        return box.clickedButton() is revert

    def _build_markup_actions(self, bar: QToolBar) -> None:
        """Mark up and Versions on the main toolbar, after Undo and Redo (with the Dimension tool's action, when it is
        on the toolbar, in the same group)."""
        if not getattr(self, "act_dimension", None):
            bar.addSeparator()
        self.act_markup = QAction(action_icon("markup"), "Mark up", self, checkable=True, shortcut=QKeySequence("M"))
        self.act_markup.setObjectName("markup")
        self.act_markup.setToolTip("Draw on the model, right in the view, then say what to change in the agent chat "
                                   "(on an open task's conversation: request changes) (M; Esc undoes the last mark, and "
                                   "leaves when there is none)")
        self.act_markup.toggled.connect(lambda on: self.mark_up() if on else self.cancel_markup())
        bar.addAction(self.act_markup)
        self.markup_button = bar.widgetForAction(self.act_markup)
        self.markup_button.setObjectName("markupButton")
        self.act_versions = QAction(action_icon("versions"), "Versions", self, triggered=lambda: self.show_versions())
        self.act_versions.setObjectName("versions")
        self.act_versions.setToolTip("The selected part's versions: what each change did to its shape, in green and red")
        self.act_versions.setEnabled(False)
        bar.addAction(self.act_versions)
        self.versions_button = bar.widgetForAction(self.act_versions)
        self.versions_button.setObjectName("versionsButton")
        self.agent.markupRemoved.connect(self.cancel_markup)
        self.agent.conversationChanged.connect(lambda _c: self.markup_active() and self._markup_hint())
        self.agent.input.escaped.connect(lambda: self.markup_active() and self.markup_escape())
        self.viewer.markupChanged.connect(self._on_markup_changed)
        # the Dimension and Measure tools and Mark up all take the viewport's clicks: one at a time
        for act in (self.act_dimension, self.act_measure):
            act.toggled.connect(lambda on: on and self.markup_active() and self.cancel_markup())
        self.act_markup.toggled.connect(lambda on: on and self.set_reference_tool(None))

    def markup_active(self) -> bool:
        return self.viewer.core is not None and self.viewer.core.markup_mode

    def markup_target(self) -> str | None:
        """The task Mark up's regions go to: the open task whose conversation the chat shows (None: the main agent, as
        a new request)."""
        tasks = self.controller.tasks
        tid = self.agent.current
        return tid if tid and tasks is not None and tasks.is_open(tid) else None

    def mark_up(self, task_id: str | None = None) -> bool:
        """Mark up: the pen in the viewport. Regions are drawn over the live view and named by a pill in the agent
        chat; its Send sends them with the message: to ``task_id`` (or the open task), whose conversation it shows, or
        to the main agent as a new request. Returns whether the pen is on."""
        task_id = task_id or self.shortcut_task()
        if self.viewer.core is None or (self.task_session(task_id) if task_id else self.session).busy:
            self._check_markup(False)
            if self.viewer.core is not None:
                self.statusBar().showMessage("The agent is working; mark up when its turn ends", 6000)
            return False
        for act in (self.act_dimension, self.act_measure):  # off: Mark up takes the viewport's clicks
            if act.isChecked():
                act.setChecked(False)
        if self.markup_active():
            self.viewer.markup_clear()  # marking for another target (a report picture, another task)
        if task_id and self.agent.current != task_id:
            self.open_conversation(task_id)  # the chat that sends the regions is the task's
        self._check_markup(True)
        self.viewer.set_markup_mode(True)
        self.agent.set_markup([])
        self.agent.input.setFocus(Qt.FocusReason.OtherFocusReason)
        return True

    def _check_markup(self, on: bool) -> None:
        self.act_markup.blockSignals(True)
        self.act_markup.setChecked(on)
        self.act_markup.blockSignals(False)

    def _on_markup_changed(self) -> None:
        core = self.viewer.core
        on = core is not None and core.markup_mode
        self.agent.set_markup(core.markup.labels() if on else [])
        if on:
            self._markup_hint()

    def _markup_hint(self) -> None:
        """What to do in Mark up, in the status bar while it is on (it has no bar or panel of its own): who the regions
        go to, how many there are, and what Esc does."""
        n = len(self.viewer.core.markup.marks)
        task_id = self.markup_target()
        who = f"Mark up for {task_id}" if task_id else "Mark up"
        what = (f"{n} region{'s' if n > 1 else ''}, the view held · say what to change in the chat · Esc undoes the "
                "last region" if n else "Drag on the model to draw, then say what to change in the chat · Esc leaves")
        self._markup_message = f"{who}: {what}"
        self.statusBar().showMessage(self._markup_message)

    def markup_escape(self) -> None:
        """Esc in Mark up: undo the last region; with none left, leave Mark up."""
        if self.viewer.core.markup.marks:
            self.viewer.markup_undo()
        else:
            self.cancel_markup()

    def cancel_markup(self) -> None:
        """Leave Mark up: the regions and the chat's pill go, the view can move again."""
        self._check_markup(False)
        self.agent.set_markup([])
        if self.markup_active():
            self.viewer.set_markup_mode(False)
        if self.statusBar().currentMessage() == getattr(self, "_markup_message", None):
            self.statusBar().clearMessage()

    def send_markup(self, note: str = "") -> dict[str, Any] | None:
        """The chat's Send while Mark up has regions: find what lies under each line (and inside each loop) in this
        view, render the view with the regions for the agent's picture, leave Mark up, and send the message and the
        regions (once saved, on the pool) to the task whose conversation is shown, or to the main agent as a new
        request. Returns the message, regions and picture being sent (None when nothing was)."""
        from .markup import sample_points

        core = self.viewer.core
        if not self.markup_active() or not core.markup.marks:
            return None
        task_id = self.markup_target()
        if (self.task_session(task_id) if task_id else self.session).busy:
            self.agent.input.setPlainText(note)  # kept for when the turn ends
            self.statusBar().showMessage("The agent is working; send your regions when its turn ends", 6000)
            return None
        marks = [dict(m) for m in core.markup.marks]
        for m in marks:
            m["refs"] = core.pick_refs(sample_points(m))
        png, _ratio = self.viewer.frame_png()
        self.cancel_markup()
        data = {"note": note, "marks": marks, "image": png}
        tasks = self.controller.tasks
        if tasks is None:
            self._send_feedback(task_id, note, marks, data, None)
            return data
        # saved on the pool: the task manager's lock can be held for many seconds by a task's work (a proposal, a
        # sandbox being built), and the UI thread never waits for it; the message goes when it is saved
        key = task_id or ""
        self._preparing.add(key)

        def save() -> Any:
            try:
                return tasks.request_changes(task_id, note, marks, png)
            except Exception as exc:  # noqa: BLE001 - the task closed meanwhile: said in the status bar
                return exc

        def saved(feedback: Any) -> None:
            self._preparing.discard(key)
            if isinstance(feedback, Exception):
                self.statusBar().showMessage(str(feedback), 8000)
                return
            self._send_feedback(task_id, note, marks, data, feedback)

        self.controller.run_async(save, busy="Saving your regions…", on_done=saved)
        return data

    def _send_feedback(self, task_id: str | None, note: str, marks: list[dict[str, Any]], data: dict[str, Any],
                       feedback: dict[str, Any] | None) -> None:
        """The regions are saved (``request_changes``): send them to the task's agent, or to the main agent."""
        from .agent_panel import markup_label

        task = self._task(task_id) if task_id else None
        message = compose_feedback(feedback or data, task)
        regions = [m["label"] for m in marks]
        shown = note or (f"Changes requested on {task_id}" if task_id else "Look at the regions I marked")
        if task is not None:
            self.agent.add_entry("user", shown, conv=task["id"], markup=regions)
            self._refresh_tasks(select=task["id"])
            self._send_task(task["id"], message, note or f"{shown}: {markup_label(regions)}")
        else:
            self.agent.show_conversation("")
            self.agent.add_entry("user", shown, conv="", markup=regions)
            self._dispatch_message, self._dispatch_shown, self._dispatch_markup = message, (shown, []), regions
            self._send(message, note or shown)

    # ------------------------------------------------------------------ diff
    def _build_diff_wiring(self, viewport: QWidget) -> None:
        from PySide6.QtGui import QKeySequence, QShortcut

        bar = self.diff_bar
        bar.modeChanged.connect(self.set_diff_mode)
        bar.contextChanged.connect(self._set_diff_context)
        bar.versionsPicked.connect(lambda a, b: self.diff and self.show_part_diff(self.diff["part"], a=a, b=b))
        bar.markupRequested.connect(self._diff_markup)
        bar.exitRequested.connect(self._leave_bar)
        self.diff_list.picked.connect(self._list_picked)
        self.diff_list.hideRequested.connect(self.hide_scratchpad)
        flip = QShortcut(QKeySequence(Qt.Key.Key_Space), viewport, context=Qt.ShortcutContext.WidgetWithChildrenShortcut)
        flip.activated.connect(self.flip_diff)
        for key, by in ((Qt.Key.Key_Down, 1), (Qt.Key.Key_Up, -1)):
            step = QShortcut(QKeySequence(key), self.viewer, context=Qt.ShortcutContext.WidgetShortcut)
            step.activated.connect(lambda by=by: (self.diff is not None or self.scratch is not None)
                                   and self.diff_list.step(by))
        leave = QShortcut(QKeySequence(Qt.Key.Key_Escape), viewport, context=Qt.ShortcutContext.WidgetWithChildrenShortcut)
        leave.activated.connect(self._escape)

    def _escape(self) -> None:
        """Esc in the viewport (a shortcut there, so it reaches no widget's key handler): cancel a Ctrl-drag (the
        component goes back), else close the Mate card (the chip and the picks stay), else undo Mark up's last region (leave Mark up when there is none), else end a
        Show me, else end Line's chain, else end Point, Axis, Plane or Line, else clear the Dimension tool's picks, else go from one change of a
        diff back to all of them, else hide the scratchpad or leave the changes, else clear the selection."""
        if self.viewer.cancel_component_drag():
            pass
        elif self.mate_bar.isVisible():
            self.mate_bar.dismiss()
        elif self.markup_active():
            self.markup_escape()
        elif self.end_show_me():
            pass
        elif self.reference_kind:
            self._reference_escape()
        elif self.viewer.core is not None and self.viewer.core.dimension_mode and self.viewer.core.snapper.picks:
            self.clear_dimension_picks()
        elif self.diff and self.diff.get("focus") is not None:
            self.focus_change(None)
        elif self.scratch is not None:
            self.hide_scratchpad()
        elif self.diff:
            self.exit_diff()
        elif self.viewer.core is not None and self.viewer.core.dimension_mode:
            self.clear_dimension_picks()
        else:
            self.viewer.clear_selection()

    def show_versions(self, name: str | None = None) -> None:
        """⇄ Versions: the shown part's last change, with the version pickers in the diff bar."""
        name = name or self.process_panel.property("item")
        item = self.items.get(name or "")
        if not item or item.get("kind") != "part":
            self.statusBar().showMessage("Select a part to see its versions", 5000)
            return
        self.show_part_diff(name)

    def show_part_diff(self, part: str, task: str | None = None, rev: int | None = None, a: int | None = None,
                       b: int | None = None, then=None) -> None:
        """Show one part's diff in place, the rest of the assembly see-through: a task's (the project against
        the task's staged build) or between two of the part's versions (default: the current one and the one
        before). ``then`` runs once it is shown (the report's pictures open straight into markup)."""
        service = self.controller.project_service
        tasks = self.controller.tasks
        if service is None or self.viewer.core is None:
            return
        if task:
            try:
                spec = tasks.diff_spec(task, part, rev)
                status = tasks.get(task)["status"]
            except Exception as exc:  # noqa: BLE001 - an old task without a diff
                self.statusBar().showMessage(str(exc), 8000)
                return
            open_task = status in OPEN and tasks.is_open(task)
            if open_task and self.controller.preview_id != task:
                self.controller.set_preview(task)
            what = "the project → staged" if open_task else "before → after"
            title = (f"<b>New part · {html_escape(part)}</b> · {task} rev {spec.get('rev')}"
                     if spec.get("additions_only") else
                     f"<b>Changes to {html_escape(part)}</b> · {task} rev {spec.get('rev')}: {what}")
            self._enter_diff({"part": part, "task": task, "rev": spec.get("rev"), "a": None, "b": None,
                              "scope": "part"}, spec, title, [], then)
            return
        store = service.versions
        if store is None or (len(store.timeline(part)) < 2 and a is None):
            self.statusBar().showMessage(f"{part} has one version so far: when a change is applied to it, its "
                                         "versions and their diffs appear here", 8000)
            return
        provenance = (self.items.get(part) or {}).get("provenance") or {}

        def done(raw: dict[str, Any]) -> None:
            spec = version_spec(raw, provenance)
            va, vb = raw["before"], raw["after"]
            title = f"<b>Changes to {html_escape(part)}</b>"
            if not spec["groups"]:
                title += " · No shape change"
            self._enter_diff({"part": part, "task": None, "rev": None, "a": va["v"], "b": vb["v"]}, spec, title,
                             store.timeline(part), then)

        self.controller.run_async(store.diff, service.kernel, part, a, b, busy=f"Comparing versions of {part}…",
                                  on_done=done)

    def show_task_diff(self, task: str, rev: int | None = None, then=None) -> None:
        """Show a whole task's diff: every part it touched before and after where the assembly puts it, the
        instances the assembly added, removed or moved, and the assembly's changes as pins numbered as in the
        report; the rest of the assembly dimmed. An open task is previewed, so the rest is its staged project."""
        tasks = self.controller.tasks
        if tasks is None or self.viewer.core is None:
            return
        try:
            spec = tasks.task_diff_spec(task, rev)
            status = tasks.get(task)["status"]
        except Exception as exc:  # noqa: BLE001 - a task with nothing proposed
            self.statusBar().showMessage(str(exc), 8000)
            return
        open_task = status in OPEN and tasks.is_open(task)
        if open_task and self.controller.preview_id != task:
            self.controller.set_preview(task)
        n = len(spec["parts"])
        extra = sum(1 for g in spec["groups"] if g.get("part") == "assembly")
        label = "Additions · " if spec["additions_only"] else "Changes · "
        what = f"{n} part{'s' if n != 1 else ''}" + (f", {extra} in assembly" if extra else "")
        self._enter_diff({"part": None, "task": task, "rev": spec["rev"], "a": None, "b": None, "scope": "task"},
                         spec, f"<b>{label}{html_escape(task)}</b> rev {spec['rev']} · {what}", [], then)

    def _enter_diff(self, state: dict[str, Any], spec: dict[str, Any], title: str,
                    timeline: list[dict[str, Any]], then=None, views: list[dict[str, Any]] | None = None,
                    refit: bool = True) -> None:
        core = self.viewer.core
        if core is None:
            return
        self.showing_me = None  # set_diff puts the look back
        first = self.diff is None
        if first:
            self._diff_camera = core.camera()
        new_only = bool(spec.get("additions_only"))
        previous = self.diff or {}
        mode = previous.get("mode", "overlay") if not previous.get("spec", {}).get("additions_only") else "overlay"
        if new_only:
            mode = "after"
        if mode == "side" and state.get("scope") == "task":
            mode = "overlay"  # side by side is for one part
        context = (self.diff or {}).get("context", 1.0 - self.diff_bar.context.value() / 100.0)
        model_parts = self._hidden_parts()
        self.diff = dict(state, mode=mode, context=context, spec=spec, focus=None)
        if first:  # the diff hides parts on its own, from none: the model's hidden parts wait for its end
            self._model_view = (self.hidden, self.isolated)
            self.hidden = {k for k in self.hidden if not (k.startswith("part:") or k == visibility.PARTS)}
            self.isolated = None
            self.refresh_eyes()
            core.set_hidden(self._hidden_marks(), redraw=False)
        if first and model_parts:
            self._display()  # the parts the user hid are back for the diff
        from ..taskdiff import change_items

        self.diff_list.set_head(None, False)  # the diff bar has the title and Hide
        old_items = self.diff_list.items
        refresh = state.get("scratch") and previous.get("task") == state.get("task")
        if not refresh:
            self.stage_motion.stop()
        self.diff_list.set_items(change_items(spec), views=views)
        self.diff_list.setVisible(bool(self.diff_list.rows))
        self.diff_bar.set_scratchpad(bool(state.get("scratch")), compare=True)
        if state.get("scope") == "task" and state.get("task"):
            self.agent.set_diff_shown(state["task"])  # the task's review bar: Hide diff
        self.diff_bar.set_title(title)
        self.diff_bar.set_mode(mode)
        self.diff_bar.set_whole_task(state.get("scope") == "task", additions_only=new_only)
        self.diff_bar.set_versions(timeline, state.get("a"), state.get("b"))
        self.diff_bar.show()
        self.viewer.clear_selection()
        if refresh:
            self.stage_motion.rebind()
        self._apply_diff(fit=refit and not self.stage_motion.playing)
        if state.get("scratch"):
            if self.scratch.pop("animate", False):
                self.stage_motion.stage(previous if refresh else {}, old_items)
            self.statusBar().showMessage("Diff: Show me on a change or the agent's notes; Esc hides it", 6000)
        else:
            self.statusBar().showMessage("Review: Esc or Exit review returns to the model" if new_only else
                                         "Changes: Space flips before and after, Esc returns to the model", 6000)
        if then is not None:
            QTimer.singleShot(150, then)

    def _apply_diff(self, fit: bool = False) -> None:
        core = self.viewer.core
        if core is None or self.diff is None:
            return
        d = self.diff
        context = 1.0 if d["mode"] == "side" else d["context"]  # side by side: the two builds alone
        core.set_diff(dict(d["spec"], mode=d["mode"], context=context, bubbles=True, focus=d.get("focus"),
                           user_hidden=self._diff_user_hidden()), redraw=not fit)
        if fit:
            core.fit_diff(margin=0.2)

    def focus_change(self, key: str | None) -> None:
        """Show one change of the diff alone (``key``, from the list): the camera glides to frame it, its material and
        the instances it is about in its colour, no bubbles. None: every change again, numbered, the whole diff in
        view."""
        core = self.viewer.core
        if core is None or self.diff is None:
            return
        self.end_show_me()
        self.stage_motion.stop()
        if key and self.diff["scope"] == "task":
            lines = [c for it in self.diff_list.items for c in it["children"]
                     if c["name"] and key in (it["key"], c["key"])]
            if lines:
                if not self.diff["spec"].get("additions_only"):
                    self.diff["mode"] = "overlay"
                    self.diff_bar.set_mode("overlay")
                self.stage_motion.manual = True
                if self.stage_motion.enqueue(lines):
                    return
                self.stage_motion.manual = False
        if self.diff.get("focus") == key:
            return
        self.diff["focus"] = key
        self.diff_list.set_focus(key)
        start = core.camera()
        d = self.diff
        context = 1.0 if d["mode"] == "side" else d["context"]
        core.set_diff(dict(d["spec"], mode=d["mode"], context=context, bubbles=True, focus=key,
                           user_hidden=self._diff_user_hidden()), redraw=False)
        # one change alone: a fly-in as every one (app/flyin.py), iso to the face of the joint that places what it
        # is about, else to their largest flat face, the parts in its way see-through
        from . import flyin

        box = flyin.as_box(core.diff_focus_box) if key is not None else None
        plan = flyin.plan_on(core, self.assembly, core.diff_focus_about, subject=box) if box is not None else None
        if plan is not None:
            self.viewer.fly_to(plan.camera, lambda k: flyin.fade(core, plan.in_the_way, k))
            return
        core.fit_diff(redraw=False, margin=0.2)
        self.viewer._glide_from(start)

    def set_diff_mode(self, mode: str) -> None:
        if self.diff is None or self.diff["spec"].get("additions_only"):
            return
        self.stage_motion.stop(keep_selection=True)
        refit = (mode == "side") != (self.diff["mode"] == "side")
        self.diff["mode"] = mode
        self.diff_bar.set_mode(mode)
        self._apply_diff(fit=refit and not self.stage_motion.playing)

    def flip_diff(self) -> None:
        """Space: Before and After in place."""
        if self.diff is not None:
            self.set_diff_mode("before" if self.diff["mode"] != "before" else "after")

    def _set_diff_context(self, transparency: float) -> None:
        if self.diff is not None:
            self.diff["context"] = transparency
            self._apply_diff()

    def _diff_markup(self) -> None:
        """Mark up the diff: on an open task's diff, changes to that task; otherwise a new request."""
        tasks = self.controller.tasks
        tid = (self.diff or {}).get("task")
        self.mark_up(tid if tid and tasks is not None and tasks.open_id == tid else None)

    def _show_staged_model(self) -> None:
        if self.scratch is not None:
            self.hide_scratchpad()
        elif self.diff is not None:
            self.exit_diff()

    def exit_diff(self, keep_camera: bool = False) -> None:
        self.stage_motion.stop()
        if self.markup_active():
            self.cancel_markup()  # the marks marked the diff's view
        core = self.viewer.core
        self.showing_me = None
        self.diff = None
        if self._model_view is not None:  # the model's hidden parts and Isolate again; other things hidden stay
            model, isolated = self._model_view
            self._model_view = None
            self.hidden = ({k for k in model if k.startswith("part:") or k == visibility.PARTS}
                           | {k for k in self.hidden if not (k.startswith("part:") or k == visibility.PARTS)})
            self.isolated = isolated
            visibility.save(self._view_root(), self.hidden)
            self.refresh_eyes()
        self.diff_bar.hide()
        self.diff_list.hide()
        if self.scratch is None:
            self.agent.set_diff_shown(None)
        if core is not None:
            core.set_hidden(self._hidden_marks(), redraw=False)
            core.set_diff(None, redraw=False)
            if self._hidden_parts():
                self._display()  # hidden again, as before the diff
            cam = getattr(self, "_diff_camera", None)
            if cam is not None and not keep_camera:
                core.view.Camera().Copy(cam)
            core.redraw()

    # ------------------------------------------------------------ scratchpad
    def _on_scratchpad_changed(self, owner: str, record: dict[str, Any] | None) -> None:
        """An agent wrote its scratchpad (a card in its conversation; a shown one refreshes) or it was released
        (its task was applied or rejected, or New chat)."""
        conv = "" if owner == SCRATCH_MAIN else owner
        self.agent.set_scratchpad(conv, record["title"] if record else None,
                                  views=record.get("views") if record else None)
        if self.scratch is None or self.scratch["owner"] != owner:
            return
        if record is None and owner == SCRATCH_MAIN:
            self.hide_scratchpad()
            self.statusBar().showMessage("The main agent's Show me's were released", 8000)
        else:
            self.refresh_scratchpad()

    def scratchpad_record(self, owner: str) -> dict[str, Any]:
        """A scratchpad's title and Show me's (a task's scratchpad shows its staged model with or without them)."""
        pads = self.controller.scratchpads
        return (pads.get(owner) if pads is not None else None) or {}

    def has_scratchpad(self, owner: str) -> bool:
        tasks = self.controller.tasks
        if owner == SCRATCH_MAIN:
            return bool(self.scratchpad_record(owner))
        return tasks is not None and tasks.is_open(owner)

    def show_scratchpad(self, owner: str, then=None, *, refit: bool = True) -> None:
        """Show an agent's scratchpad: a task's staged changes coloured as a diff (green added, red removed, orange
        changed) with the rest of its staged model around them, or the project for the main agent's; the Show me's
        of both in the list beside the viewport. ``then`` runs once it is shown."""
        if not self.has_scratchpad(owner):
            self.statusBar().showMessage("That task is closed: its diff went with it" if owner != SCRATCH_MAIN
                                         else "The main agent has no Show me's", 6000)
            return
        if self.scratch is None and self.diff is not None:
            self.exit_diff()
        self.end_show_me()
        scratch = {"owner": owner, "record": self.scratchpad_record(owner), "spec": None}
        self.scratch = scratch
        self.agent.set_diff_shown("" if owner == SCRATCH_MAIN else owner)
        if owner == SCRATCH_MAIN:
            self.controller.show_source("project")
            self._show_scratch(scratch, None, then)
            return
        if self.controller.preview_id != owner:
            self.controller.set_preview(owner)
        self.controller.run_async(self.controller.scratch_spec, owner, busy=f"Comparing what {owner} staged…",
                                  on_done=lambda spec: self._show_scratch(scratch, spec, then, refit=refit))

    def refresh_scratchpad(self) -> None:
        """The shown scratchpad again (its agent staged more, wrote its Show me's again, or proposed), keeping the
        mode and the change or Show me that was open."""
        scratch = self.scratch
        if scratch is None:
            return
        owner = scratch["owner"]
        if not self.has_scratchpad(owner):
            self.hide_scratchpad()
            return
        scratch["record"] = self.scratchpad_record(owner)
        keep = (self.showing_me or {}).get("key") or (self.diff or {}).get("focus")

        def again() -> None:
            if keep and keep in self.diff_list.keys() and not self.stage_motion.selected:
                self.diff_list.set_focus(None)
                self._list_picked(keep)

        if owner == SCRATCH_MAIN:
            self._show_scratch(scratch, None, again, refit=False)
            return
        self.controller.run_async(self.controller.scratch_spec, owner, busy=f"Comparing what {owner} staged…",
                                  on_done=lambda spec: self._show_scratch(scratch, spec, again, refit=False))

    def _show_scratch(self, scratch: dict[str, Any], spec: dict[str, Any] | None, then=None,
                      refit: bool = True) -> None:
        if self.scratch is not scratch:
            return  # hidden, or another one opened while it compared
        owner, record = scratch["owner"], scratch["record"]
        scratch["spec"] = spec
        views = record.get("views") or []
        title = html_escape(record.get("title") or (self._task(owner) or {}).get("title") or owner)
        who = "the main agent · the project" if owner == SCRATCH_MAIN else owner
        if spec is not None:
            what = "proposed" if spec.get("proposed") else "staged, not proposed"
            if spec.get("additions_only"):
                what = f"additions · {what}"
            state = {"part": None, "task": owner, "rev": spec.get("rev"), "a": None, "b": None, "scope": "task",
                     "scratch": True}
            self._enter_diff(state, spec, f"<b>{title}</b> · {who} · {what}", [], then, views=views, refit=refit)
            return
        if self.diff is not None:
            self.exit_diff(keep_camera=True)
        if owner == SCRATCH_MAIN:  # nothing to compare: no diff bar, the list beside the viewport has its title and Hide
            self.diff_bar.set_scratchpad(False)
            self.diff_bar.hide()
            self.diff_list.set_head(f"<b>{title}</b>", True)
        else:
            self.diff_bar.set_scratchpad(True, compare=False)
            self.diff_bar.set_title(f"<b>{title}</b> · {who} · nothing staged yet")
            self.diff_bar.set_versions([], None, None)
            self.diff_bar.show()
            self.diff_list.set_head(None, False)
        self.diff_list.set_items([], views=views)
        self.diff_list.setVisible(bool(views))
        if then is not None:
            QTimer.singleShot(0, then)

    def hide_scratchpad(self) -> None:
        """Back to what the viewport showed before (the previewed task or the project)."""
        scratch = self.scratch
        if scratch is None:
            return
        self.stage_motion.stop()
        self.scratch = None
        self.end_show_me()
        self.agent.set_diff_shown(None)
        if self.diff is not None:
            self.exit_diff()
        self.diff_bar.set_scratchpad(False)
        self.diff_bar.hide()
        self.diff_list.set_head(None, False)
        self.diff_list.hide()
        self.controller.show_source(None)

    def _leave_bar(self) -> None:
        """The bar's Hide diff or Exit changes, and the review bar's Hide diff."""
        if self.scratch is not None:
            self.hide_scratchpad()
        else:
            self.exit_diff()

    def scratchpad_link(self, kind: str, target: str, owner: str | None = None) -> None:
        """A Show me link in an agent's conversation (``owner``'s; default: the shown scratchpad's):
        ``gusset:view/<id>`` shows the scratchpad if it is not shown, then that Show me. A link in an older reply
        finds its Show me too: one a later scratchpad dropped, on the scratchpad's model, or a released task's, on
        the project; its faces and edges are found again on the model as it is now (``focus_view``)."""
        owner = owner or (self.scratch or {}).get("owner")
        pads = self.controller.scratchpads
        found = pads.find_view(owner, target) if owner and pads is not None and kind == "view" else None
        if found is None:
            self.statusBar().showMessage(f"No Show me {target!r} in this conversation", 6000)
            return
        view, _current = found
        if self.has_scratchpad(owner):
            if self.scratch is None or self.scratch["owner"] != owner:
                self.show_scratchpad(owner, then=lambda: self.focus_view(view))
            else:
                self.focus_view(view)
            return
        # its task was applied or rejected: the Show me on the project as it is now
        if self.scratch is not None:
            self.hide_scratchpad()
        if self.diff is not None:
            self.exit_diff()
        if self.controller.preview_id is not None:
            self.controller.set_preview(None)
            QTimer.singleShot(0, lambda: self.focus_view(view))
        else:
            self.focus_view(view)

    def check_show_me_links(self) -> None:
        """Check the shown conversation's Show me's against the model (off the UI thread): the pills of those whose
        parts, faces or edges are gone turn gray (``AgentPanel.set_gone_links``)."""
        pads = self.controller.scratchpads
        conv = self.agent.current or ""
        owner = conv or SCRATCH_MAIN
        if pads is None or not pads.all_views(owner):
            self.agent.set_gone_links(conv, {})
            return
        self.controller.run_quiet(pads.gone_links, owner, on_done=lambda gone: self.agent.set_gone_links(conv, gone))

    def _focus_part(self, part: str) -> None:
        """Show me one part of the shown changes: its first change in the list, else the part itself."""
        spec = (self.diff or {}).get("spec") or {}
        bodies = spec.get("bodies") or []
        for key, it in ((i["key"], i) for i in self.diff_list.items):
            for child in it["children"]:
                if any(b < len(bodies) and bodies[b].get("part") == part for b in child["bodies"]):
                    self._list_picked(child["key"])
                    return
            if any(b < len(bodies) and bodies[b].get("part") == part for b in it.get("bodies") or []):
                self.diff_list.set_focus(None)
                self._list_picked(key)
                return
        self.show_me(part, names=[part], text=f"{part} in this task")

    def _list_picked(self, key: str | None) -> None:
        """A row (or its Show me pill) in the list beside the viewport: a change, or one of the agent's Show me's."""
        if key and key.startswith("view:"):
            view = next((v for v in ((self.scratch or {}).get("record") or {}).get("views") or []
                         if f"view:{v['id']}" == key), None)
            if view is not None:
                self.focus_view(view)
            return
        self.focus_change(key)

    def focus_view(self, view: dict[str, Any]) -> bool:
        """Show me one of the agent's points of interest: the camera glides there, everything it does not name turns
        see-through (a staged change keeps its colour), its faces and edges are drawn on top, and its notes and
        measured dimensions sit on the geometry."""
        from ..scratchpad import refresh_view

        key = f"view:{view['id']}"
        label = view.get("label") or view["id"]
        view, gone = refresh_view(view, self.viewer.ensure_core().lookup)  # its faces found again after a rebuild
        if gone:
            self.statusBar().showMessage(f"{label}: no longer applies: {gone}", 8000)
            self._link_check.start()  # its pill turns gray
            return False
        if self.diff is not None and self.diff.get("focus") is not None:
            self.diff["focus"] = None
            self._apply_diff()
        self.stage_motion.stop()
        shown = self.show_me(view.get("label") or view["id"], names=view.get("parts") or [],
                             refs=view.get("refs") or [], notes=view.get("notes") or [],
                             dimensions=view.get("dimensions") or [], point=view.get("point"), size=view.get("size"),
                             key=key, text=view.get("text", ""), fly_in=True)
        if shown:
            self.diff_list.set_focus(key)
        return shown

    # ----------------------------------------------------------------- Show me
    def show_me(self, label: str, names=(), refs=(), notes=(), dimensions=(), point=None, size=None,
                direction=None, key: str | None = None, text: str = "", color: str | None = None,
                glide: bool = True, keep_selection: bool = False, fade: float | None = None, frame=None,
                fly=None, fly_in: bool = False, focus_parts=()) -> bool:
        """Show me (``app/showme.py``), the same from every pill: glide the camera to what it names, the other parts
        see-through (``fade``: how much; Show me's own by default), its faces and edges on top (``color``: a finding's
        severity, else the Show me blue), its notes and measured dimensions on the geometry. ``frame``: a box to
        glide to instead of what it names. ``fly`` (app/flyin.py's ``FlyIn``): fly in there instead, only what is in
        its way see-through. ``fly_in``: the fly-in onto what it shows (``flyin.plan_on``, as a diff's change: iso to
        the face of the joint that places it, else its largest flat face). focus_parts limits annotations during part focus.
        Esc, or the next Show me, puts the view back."""
        from . import flyin
        from .viewer import SHOW_ME_FADE

        core = self.viewer.ensure_core()
        if not keep_selection:  # (a selected joint's Show me keeps the joint selected, for the agent)
            self.viewer.clear_selection()  # the selection colour would hide what it points at
        if (self.showing_me or {}).get("fly") is not None and not self.stage_motion.playing:
            core.clear_see_through(redraw=False)  # the last fly-in's way
        fly_in = fly_in and fly is None
        fade = 0.0 if fly is not None or fly_in else fade  # a fly-in: only what is in its way, below
        result = core.show_me(list(names), list(refs), list(notes), list(dimensions), point, size, redraw=False,
                              color=color, fade=SHOW_ME_FADE if fade is None else fade)
        box = frame if frame is not None else result["box"]
        if fly_in and box is not None:
            # as a diff's change: what it marks (its faces, notes, dimensions) framed, at least SHOW_ME_LEAST of its
            # parts' size so a small face is seen with what is around it; its parts choose the face to look at and
            # are never in its own way. Without marks, its parts.
            on = dict.fromkeys([*names, *(r.get("component", "") for r in refs)])
            on = [i.name for n in on if n for i in core.items_for(n)]
            subject = flyin.as_box(result.get("marks")) or flyin.as_box(box)
            least = max(20.0, SHOW_ME_LEAST * flyin.size_of(flyin.as_box(box)))
            if flyin.size_of(subject) < least:
                subject = flyin.grown(subject, (least - flyin.size_of(subject)) / (2 * 3 ** 0.5))
            fly = flyin.plan_on(core, self.assembly, on, subject=subject)
        if box is None and fly is None:
            core.clear_show_me()
            self.statusBar().showMessage(f"{label}: not in the model shown", 6000)
            return False
        was_focused = (self.showing_me or {}).get("focus_parts")
        self.showing_me = {"key": key, "label": label, "fly": fly, "focus_parts": focus_parts,
                           "redo": lambda: self.show_me(
            label, names, refs, notes, dimensions, point, size, None, key, text, color, glide=False,
            keep_selection=keep_selection, fade=fade, fly=fly, focus_parts=focus_parts)}
        if focus_parts or was_focused:
            core.set_hidden(self._hidden_marks(), redraw=False)

        def way(k: float) -> None:
            flyin.fade(core, fly.in_the_way, k)

        if fly is not None and glide:
            self.viewer.fly_to(fly.camera, way)
        elif fly is not None:
            way(1.0)
            core.redraw()
        elif glide:
            self.viewer.glide(lambda c: c.focus(box, direction, redraw=False))
        else:
            core.redraw()
        bits = [label] + ([text] if text else []) + [m["text"] + (f" {m['label']}" if m["label"] else "")
                                                     for m in result["measured"]]
        if result["missing"]:
            bits.append("not shown: " + "; ".join(result["missing"]))
        self.statusBar().showMessage(" · ".join(bits), 10000)
        return True

    def end_show_me(self) -> bool:
        """Esc on a Show me: the parts' own look again (a diff's numbered bubbles too); the camera stays."""
        if self.showing_me is None:
            return False
        key, fly = self.showing_me.get("key"), self.showing_me.get("fly")
        focused = self.showing_me.get("focus_parts")
        self.showing_me = None
        core = self.viewer.core
        if core is not None:
            if focused:
                core.set_hidden(self._hidden_marks(), redraw=False)
            if fly is not None and not self.stage_motion.playing:
                core.clear_see_through(redraw=False)  # a fly-in's way: their finish again
            core.clear_show_me(redraw=self.diff is None)
            if self.diff is not None:
                self._apply_diff()
        if key and self.diff_list.focus == key:
            self.diff_list.set_focus(None)
        return True

    def _save_import_rebuild(self, on: bool) -> None:
        app_settings().setValue("import/rebuild", bool(on))
        self.rebuild_import = bool(on)

    def _save_auto_apply(self, on: bool) -> None:
        app_settings().setValue("agent/auto_apply", bool(on))
        self.controller.set_auto_apply(on)

    def closeEvent(self, event) -> None:  # noqa: N802
        self.stage_motion.stop()
        self.components.shutdown()
        self.tree.thumbs.shutdown()
        self.animator.stop()
        self.session.shutdown()
        self._drop_spare()
        tasks = self.controller.tasks
        for tid, sess in self.task_sessions.items():
            sess.shutdown()
            if tasks is not None and tasks.task_dir(tid).is_dir():
                tasks.save_chat(tid, self.agent.saved_entries(tid))
        self.viewer.release()
        self.controller.shutdown()
        super().closeEvent(event)

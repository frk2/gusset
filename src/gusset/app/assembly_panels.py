"""Assembly UI: the checks panel (DOF, what holds each component, loops, interference), the joints panel with a
slider per joint value and an animate action, and the Mate card."""

from __future__ import annotations

import html
from typing import Any

from PySide6.QtCore import QPoint, Qt, QTimer, Signal
from PySide6.QtGui import QBrush, QColor
from PySide6.QtWidgets import (
    QComboBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QScrollArea,
    QSlider,
    QToolButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ..assembly.holds import holds_of
from ..assembly.model import JOIN_KINDS
from ..assembly.suggest import JOINT_CHOICES
from .panels import ERROR_COLOR, MUTE, SEVERITY_STYLE, joint_sides_text, joint_value_text
from .showme import PILL_ROW, SHOW_ME_COLUMN, add_show_me
from .theme import ACCENT, ACCENT_TINT, BORDER_SOFT, OK, ON_ACCENT, SURFACE_ALT, WARN

CHECK_RULES = [
    ("assembly.joint_target", "Joints connect components"),
    ("assembly.frame_lost", "Joint frames found"),
    ("assembly.limits", "Joint values within limits"),
    ("assembly.floating", "Connected to ground"),
    ("assembly.loop", "Loops close"),
    ("assembly.interference", "No interference at the current pose"),
    ("assembly.motion_interference", "No interference over the range of motion"),
]


def floating_count_text(asm: dict[str, Any]) -> str:
    """``2 floating`` or ``nothing floating``: only what nothing holds, as in the model tree (holds.py); one that
    dimensions or constraints partly hold, or that is joined to a floating one, has its own finding."""
    holds = holds_of(asm)
    alone = [n for n in asm.get("floating") or [] if holds.get(n, {"kind": "floating"})["kind"] == "floating"]
    return f"{len(alone)} floating" if alone else "nothing floating"


def pairs_text(n: int) -> str:
    return f"{n} pair" if n == 1 else f"{n} pairs"


class AssemblyPanel(QWidget):
    """DOF and the assembly checks' results; clicking one emits ``findingActivated``."""

    findingActivated = Signal(object)

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("assemblyPanel")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 6, 10, 4)
        layout.setSpacing(4)
        self.header = QLabel()
        self.header.setTextFormat(Qt.TextFormat.RichText)
        self.header.setWordWrap(True)
        layout.addWidget(self.header)
        self.findings = QTreeWidget()
        self.findings.setObjectName("assemblyFindings")
        self.findings.setColumnCount(4)
        self.findings.setHeaderLabels([*["Check", "Result", "Measured"], ""])
        self.findings.setRootIsDecorated(False)
        self.findings.setUniformRowHeights(True)
        self.findings.setColumnWidth(0, 230)
        self.findings.header().setStretchLastSection(False)
        self.findings.header().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.findings.header().setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        self.findings.header().setSectionResizeMode(3, QHeaderView.ResizeMode.Fixed)
        self.findings.setColumnWidth(3, SHOW_ME_COLUMN)
        self.findings.itemClicked.connect(self._on_clicked)
        self.findings.itemActivated.connect(self._on_clicked)
        layout.addWidget(self.findings, 1)
        self.rows: list[dict[str, Any]] = []
        self.assembly: dict[str, Any] | None = None
        self.set_assembly(None)

    def set_assembly(self, asm: dict[str, Any] | None) -> None:
        self.assembly = asm
        self.findings.clear()
        self.rows = []
        if asm is None:
            self.header.setText(f'<span style="color:{MUTE}">No assembly.py yet: add components and joints (the '
                                "agent's add_component and add_joint, or select two faces and Mate).</span>")
            self.findings.hide()
            return
        if not asm.get("ok"):
            err = html.escape(asm.get("error") or "assembly.py failed").replace("\n", "<br>")
            tb = html.escape(asm.get("traceback") or "").replace("\n", "<br>")
            self.header.setText(f'<span style="color:{ERROR_COLOR}">✗ {err}</span>'
                                + (f'<br><span style="color:{ERROR_COLOR}; font-family:monospace">{tb}</span>' if tb else ""))
            self.findings.hide()
            return
        self.findings.show()
        s = asm["summary"]
        dof = asm["dof"]
        moving = [f"{n} {d}" for n, d in dof["joints"].items() if d]
        inter = [f for f in asm["findings"] if f["rule"] in ("assembly.interference", "assembly.motion_interference")
                 and f["severity"] != "info"]  # a screw's thread or a press fit's overlap is info, not interference
        pressed = any(f["rule"] == "assembly.fit" for f in asm["findings"])
        pending = asm.get("pending") or {}  # the first look at a build: some pairs are still being checked
        lead = (f'<b style="color:{ERROR_COLOR}">{s["errors"]} error(s)</b>' if s["errors"] else
                f'<b style="color:{MUTE}">checking…</b>' if pending else
                f'<b style="color:{WARN}">no errors</b>' if s["warnings"] else f'<b style="color:{OK}">all checks pass</b>')
        inter_text = (f"checking interference of {pairs_text(pending['pairs'])}…" if pending else
                      "interference found" if inter else "no interference (press fits overlap as fitted)" if pressed
                      else "no interference")
        self.header.setText(
            f'<b>Assembly</b>&nbsp;&nbsp;{len(asm["instances"])} components · '
            f'{len(asm["joints"])} joints · <b>{dof["total"]} DOF</b>'
            + (f' <span style="color:{MUTE}">({", ".join(moving)})</span>' if moving else "")
            + f'<br>{lead}<span style="color:{MUTE}"> · {s["warnings"]} warning(s) · '
            f'{inter_text}'
            f'{", sampled over " + str(sum(m["samples"] for m in asm.get("motion", []))) + " poses" if asm.get("motion") else ""}'
            f' · {floating_count_text(asm)}</span>')
        for f in asm["findings"]:
            mark, color = SEVERITY_STYLE[f["severity"]]
            row = QTreeWidgetItem([f"{mark}  {f['rule']}", f["message"], self._measure(f)])
            row.setForeground(0, QBrush(QColor(color)))
            row.setToolTip(1, f["message"])
            row.setData(0, Qt.ItemDataRole.UserRole, len(self.rows))
            row.setSizeHint(3, PILL_ROW)  # every row as tall as a pill: the table's rows are one height
            self.findings.addTopLevelItem(row)
            if f.get("refs") or f.get("joint") or f["rule"] == "assembly.dof":
                add_show_me(self.findings, row, lambda f=f: self.findingActivated.emit(f))
            self.rows.append(f)
        fired = {f["rule"] for f in asm["findings"] if f["severity"] in ("error", "warning")}
        waiting = set(pending.get("rules") or ())
        passed = [title for rule, title in CHECK_RULES if rule not in fired and rule not in waiting]
        if pending:
            row = QTreeWidgetItem(["…  Checking", f"Interference of {pairs_text(pending['pairs'])} not known yet: "
                                   "checking now (OCCT's Common)", ""])
            row.setForeground(0, QBrush(QColor(MUTE)))
            row.setForeground(1, QBrush(QColor(MUTE)))
            self.findings.addTopLevelItem(row)
        if passed:
            row = QTreeWidgetItem([f"✓  {len(passed)} checks pass", ", ".join(passed), ""])
            row.setForeground(0, QBrush(QColor(OK)))
            row.setForeground(1, QBrush(QColor(MUTE)))
            row.setToolTip(1, "\n".join(passed))
            self.findings.addTopLevelItem(row)

    @staticmethod
    def _measure(f: dict[str, Any]) -> str:
        if "measured" not in f:
            return ""
        v = f["measured"]
        text = f"{v:g}" if isinstance(v, (int, float)) else str(v)
        return f"{text} {f.get('unit', '')}".strip()

    def _on_clicked(self, row: QTreeWidgetItem, _col: int = 0) -> None:
        index = row.data(0, Qt.ItemDataRole.UserRole)
        if index is not None:
            self.findingActivated.emit(self.rows[int(index)])

    def activate(self, index: int) -> None:
        self._on_clicked(self.findings.topLevelItem(index))

    def index_of(self, rule: str) -> int:
        return next(i for i, f in enumerate(self.rows) if f["rule"] == rule)

    def toPlainText(self) -> str:  # noqa: N802
        from PySide6.QtGui import QTextDocument

        doc = QTextDocument()
        doc.setHtml(self.header.text())
        rows = [" | ".join(self.findings.topLevelItem(i).text(c) for c in range(3))
                for i in range(self.findings.topLevelItemCount())]
        return doc.toPlainText() + "\n" + "\n".join(rows)


# ------------------------------------------------------------------------------ joints

SCALE = {"angle": 2, "position": 10, "rx": 2, "ry": 2, "rz": 2}  # slider steps per degree / mm
UNIT = {"angle": "°", "position": " mm", "rx": "°", "ry": "°", "rz": "°"}


class JointSlider(QWidget):
    """One joint value: a slider over its limits and the value as text."""

    moved = Signal(str, float)  # key, value
    released = Signal(str, float)

    def __init__(self, key: str, lo: float, hi: float, value: float, parent: QWidget | None = None):
        super().__init__(parent)
        self.key, self.lo, self.hi = key, lo, hi
        self.scale = SCALE.get(key, 10)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        name = QLabel(key)
        name.setMinimumWidth(56)
        name.setProperty("smallText", True)
        name.setStyleSheet(f"color:{MUTE}")
        layout.addWidget(name)
        self.slider = QSlider(Qt.Orientation.Horizontal)
        self.slider.setObjectName(f"slider_{key}")
        self.slider.setRange(0, max(1, round((hi - lo) * self.scale)))
        self.slider.setTracking(True)
        layout.addWidget(self.slider, 1)
        self.label = QLabel()
        self.label.setMinimumWidth(86)
        self.label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        layout.addWidget(self.label)
        limits = QLabel(f"{lo:g}..{hi:g}{UNIT.get(key, '')}")
        limits.setProperty("smallText", True)
        limits.setStyleSheet(f"color:{MUTE}")
        layout.addWidget(limits)
        self.set_value(value)
        self.slider.valueChanged.connect(lambda _v: self.moved.emit(self.key, self.value()))
        self.slider.sliderReleased.connect(lambda: self.released.emit(self.key, self.value()))

    def value(self) -> float:
        return round(self.lo + self.slider.value() / self.scale, 4)

    def set_value(self, v: float, emit: bool = False) -> None:
        self.slider.blockSignals(not emit)
        self.slider.setValue(round((min(max(v, self.lo), self.hi) - self.lo) * self.scale))
        self.slider.blockSignals(False)
        self.label.setText(f"{self.value():g}{UNIT.get(self.key, '')}")

    def _refresh(self) -> None:
        self.label.setText(f"{self.value():g}{UNIT.get(self.key, '')}")


class JointsPanel(QWidget):
    """A row per movable joint: a slider for each value and an Animate toggle.

    ``previewChanged`` fires while a slider moves (the window re-poses the viewport at once). A slider
    only poses the view: once a joint is posed away from its value in assembly.py its row shows Keep pose
    (``keepRequested``: the window asks the agent to save the pose, a shortcut task) and Reset
    (``resetRequested``: back to the saved value)."""

    previewChanged = Signal(str, dict)
    keepRequested = Signal(str, dict)
    resetRequested = Signal(str)
    animateToggled = Signal(str, bool)
    jointSelected = Signal(str)

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("jointsPanel")
        outer = QVBoxLayout(self)
        outer.setContentsMargins(10, 6, 10, 4)
        self.header = QLabel()
        self.header.setTextFormat(Qt.TextFormat.RichText)
        self.header.setWordWrap(True)
        outer.addWidget(self.header)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        outer.addWidget(self.scroll, 1)
        self.body = QWidget()
        self.grid = QVBoxLayout(self.body)
        self.grid.setContentsMargins(0, 0, 0, 0)
        self.grid.setSpacing(6)
        self.scroll.setWidget(self.body)
        self.sliders: dict[str, dict[str, JointSlider]] = {}
        self.animate_buttons: dict[str, QToolButton] = {}
        self.frames: dict[str, QFrame] = {}
        self.values: dict[str, dict[str, float]] = {}
        self.saved: dict[str, dict[str, float]] = {}  # each joint's value in assembly.py
        self.keep_buttons: dict[str, QToolButton] = {}
        self.reset_buttons: dict[str, QToolButton] = {}
        self.agent_ok, self.agent_why = True, ""
        self.set_assembly(None)

    def set_assembly(self, asm: dict[str, Any] | None) -> None:
        while self.grid.count():
            w = self.grid.takeAt(0).widget()
            if w is not None:
                w.deleteLater()
        self.sliders, self.animate_buttons, self.frames, self.values = {}, {}, {}, {}
        self.saved, self.keep_buttons, self.reset_buttons = {}, {}, {}
        if not asm or not asm.get("ok"):
            self.header.setText(f'<span style="color:{MUTE}">No joints yet.</span>')
            return
        movable = [j for j in asm["joints"] if j.get("dof")]
        tree = {s["joint"] for s in asm.get("tree", [])}
        self.header.setText(f"<b>Joints</b> <span style=\"color:{MUTE}\">· {len(movable)} movable of "
                            f"{len(asm['joints'])} · drag a slider to pose the view; Keep pose asks the agent to "
                            "save it</span>")
        for j in movable:
            box = QFrame()
            box.setObjectName(f"joint_{j['name']}")
            box.setStyleSheet(f"QFrame {{ background:{SURFACE_ALT}; border:1px solid {BORDER_SOFT}; border-radius:6px; }}"
                              " QLabel { border:0; background:transparent; }")
            lay = QGridLayout(box)
            lay.setContentsMargins(8, 4, 8, 4)
            title = QLabel(f"<b>{html.escape(j['name'])}</b>&nbsp; <span style=\"color:{ACCENT}; font-size:small; "
                           f"font-weight:700\">{j['type'].upper()}</span>&nbsp; <span style=\"color:{MUTE}\">"
                           f"{html.escape(joint_sides_text(j))} · {j['dof']} DOF</span>")
            title.setTextFormat(Qt.TextFormat.RichText)
            lay.addWidget(title, 0, 0)
            anim = QToolButton(text="▶ Animate", checkable=True)
            anim.setObjectName(f"animate_{j['name']}")
            buttons = QHBoxLayout()
            buttons.setSpacing(4)
            reset = QToolButton(text="Reset")
            reset.setObjectName(f"reset_{j['name']}")
            reset.setToolTip("Back to the value in assembly.py")
            reset.clicked.connect(lambda _c=False, n=j["name"]: self.resetRequested.emit(n))
            keep = QToolButton(text="Keep pose")
            keep.setObjectName(f"keep_{j['name']}")
            keep.setStyleSheet(f"QToolButton {{ color:{ACCENT}; font-weight:600; }}")
            keep.clicked.connect(lambda _c=False, n=j["name"]: self.keepRequested.emit(n, dict(self.values[n])))
            for b in (reset, keep):
                b.hide()
                buttons.addWidget(b)
            buttons.addWidget(anim)
            lay.addLayout(buttons, 0, 1, alignment=Qt.AlignmentFlag.AlignRight)
            self.keep_buttons[j["name"]], self.reset_buttons[j["name"]] = keep, reset
            held = j.get("held", 0)
            usable = j["name"] in tree and j.get("status") == "ok" and held < j["dof"]
            self.sliders[j["name"]] = {}
            self.values[j["name"]] = dict(j["values"])
            self.saved[j["name"]] = dict(j["values"])
            for row, (key, (lo, hi)) in enumerate(j["limits"].items(), start=1):
                s = JointSlider(key, lo, hi, j["values"].get(key, lo))
                s.setEnabled(usable)
                s.moved.connect(lambda k, v, n=j["name"]: self._moved(n, k, v))
                s.released.connect(lambda k, v, n=j["name"]: self._released(n, k, v))
                lay.addWidget(s, row, 0, 1, 2)
                self.sliders[j["name"]][key] = s
            by = ", ".join(j.get("held_by") or [])
            if held and usable:  # partly held: what is left still poses; the solve puts the rest back
                note = QLabel(f'<span style="color:{MUTE}">{held} of {j["dof"]} DOF held by {html.escape(by)}</span>')
                note.setObjectName(f"held_{j['name']}")
                lay.addWidget(note, len(j["limits"]) + 1, 0, 1, 2)
            if not usable:
                why = {"loop_ok": "closes a loop: follows the other joints", "loop": "closes a loop that does not fit",
                       "unreached": "not connected to ground"}.get(j.get("status"), j.get("error") or "not solved")
                if j.get("status") == "ok" and held >= j["dof"]:
                    why = f"held by {by}: its dimensions and constraints set it"
                note = QLabel(f'<span style="color:{MUTE}">{html.escape(why)}</span>')
                lay.addWidget(note, len(j["limits"]) + 1, 0, 1, 2)
                anim.setEnabled(False)
            anim.toggled.connect(lambda on, n=j["name"]: self.animateToggled.emit(n, on))
            self.animate_buttons[j["name"]] = anim
            self.frames[j["name"]] = box
            self.grid.addWidget(box)
        self.grid.addStretch(1)

    def _moved(self, name: str, key: str, value: float) -> None:
        self.sliders[name][key]._refresh()
        self.values[name][key] = value
        self.previewChanged.emit(name, dict(self.values[name]))

    def _released(self, name: str, key: str, value: float) -> None:
        self.values[name][key] = value
        self._sync_keep(name)

    def posed(self, name: str) -> bool:
        """Whether the joint is shown away from its value in assembly.py."""
        saved = self.saved.get(name, {})
        return any(abs(v - saved.get(k, v)) > 1e-6 for k, v in self.values.get(name, {}).items())

    def _sync_keep(self, name: str) -> None:
        if name not in self.keep_buttons:
            return
        posed = self.posed(name)
        self.keep_buttons[name].setVisible(posed)
        self.reset_buttons[name].setVisible(posed)
        self.keep_buttons[name].setEnabled(self.agent_ok)
        self.keep_buttons[name].setToolTip("Ask the agent to save this pose in assembly.py (a task you approve)"
                                           if self.agent_ok else self.agent_why)

    def set_agent(self, ok: bool, why: str = "") -> None:
        """Keep pose goes to the agent: off (with the reason as its tooltip) while it cannot take a request."""
        self.agent_ok, self.agent_why = ok, why
        for name in self.keep_buttons:
            self._sync_keep(name)

    def set_values(self, name: str, values: dict[str, float], settle: bool = False) -> None:
        """Show values without emitting (animation, results); ``settle`` shows Keep pose if they differ
        from assembly.py's."""
        for key, v in values.items():
            if key in self.sliders.get(name, {}):
                self.sliders[name][key].set_value(v)
                self.values[name][key] = v
        if settle:
            self._sync_keep(name)

    def drag(self, name: str, key: str, value: float, release: bool = True) -> None:
        """Programmatic slider drag (tests and scripted evidence)."""
        s = self.sliders[name][key]
        s.set_value(value, emit=True)
        if release:
            self._released(name, key, s.value())

    def stop_animations(self) -> None:
        for b in self.animate_buttons.values():
            if b.isChecked():
                b.setChecked(False)

    def text(self) -> str:
        return "\n".join(f"{n}: " + ", ".join(f"{k}={s.value():g}" for k, s in sl.items())
                         for n, sl in self.sliders.items())


class Animator:
    """Sweeps one joint through its limits and back (or round, for a full turn) on a timer."""

    def __init__(self, on_step, period_ms: int = 33, seconds: float = 4.0):
        self.on_step = on_step
        self.timer = QTimer()
        self.timer.setInterval(period_ms)
        self.timer.timeout.connect(self._tick)
        self.joint: dict[str, Any] | None = None
        self.t = 0.0
        self.steps = max(2, int(seconds * 1000 / period_ms))
        self.ticks = 0

    def start(self, joint: dict[str, Any]) -> None:
        self.joint = joint
        self.t = 0.0
        self.ticks = 0
        self.timer.start()

    def stop(self) -> None:
        self.timer.stop()
        self.joint = None

    @property
    def running(self) -> bool:
        return self.timer.isActive()

    def values_at(self, t: float) -> dict[str, float]:
        j = self.joint or {}
        out = dict(j.get("values", {}))
        for key, (lo, hi) in j.get("limits", {}).items():
            span = hi - lo
            if key in ("angle",) and span >= 360 - 1e-9:
                out[key] = lo + (t % 1.0) * span
            else:
                phase = t % 2.0
                out[key] = lo + span * (phase if phase <= 1 else 2 - phase)
        return out

    def _tick(self) -> None:
        if self.joint is None:
            return
        self.ticks += 1
        self.t += 1.0 / self.steps
        self.on_step(self.joint["name"], self.values_at(self.t))


# --------------------------------------------------------------------------------- mate


CARD_PX = 380  # the Mate card's text width


class MateBar(QFrame):
    """The Mate card, offered when faces, edges or bodies on two components are selected: the selection bar's chip
    ("Mate: Rigid ▾") says the suggested joint and drops this card down over the model (``open_below``) with the
    reason, the joint type, how a rigid joint is held and Mate. Mate is a shortcut: the window asks the agent to add
    the joint, as a task the user reviews. A popup, never a row of the viewport's column: a row there resized the OCCT
    viewport at each such pick and its clearing (decided with Faraz on 2026-12-09, "Mate bar: options" A)."""

    mateRequested = Signal(str)  # joint type
    changed = Signal()  # offered or withdrawn, or another joint type chosen: the chip follows
    dismissed = Signal()

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent, Qt.WindowType.Popup)
        self.setObjectName("mateBar")
        self.setStyleSheet(f"QFrame#mateBar {{ background:{ACCENT_TINT}; border:1px solid {ACCENT}; }}"
                           " QLabel { background:transparent; }")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(8)
        self.label = QLabel()
        self.label.setTextFormat(Qt.TextFormat.RichText)
        self.label.setWordWrap(True)  # a long reason wraps: the card stays the width of its controls or CARD_PX
        self.label.setMinimumWidth(CARD_PX)
        layout.addWidget(self.label)
        row = QHBoxLayout()
        row.setSpacing(6)
        self.combo = QComboBox()
        self.combo.setObjectName("mateType")
        for t in JOINT_CHOICES:
            self.combo.addItem(t.capitalize(), t)
        row.addWidget(self.combo)
        # a rigid joint says how it is held; welded needs the weld's edge among the selection
        self.held = QComboBox()
        self.held.setObjectName("mateHeld")
        for kind in JOIN_KINDS:
            self.held.addItem(f"Held by: {kind.capitalize()}", kind)
        row.addWidget(self.held)
        row.addStretch(1)
        self.button = QPushButton("Mate")
        self.button.setObjectName("mateButton")
        self.button.setStyleSheet(f"QPushButton {{ border:1px solid {ACCENT}; color:{ON_ACCENT}; background:{ACCENT}; "
                                  "border-radius:5px; padding:3px 14px; font-weight:600; }")
        self.button.clicked.connect(lambda: self.mateRequested.emit(self.combo.currentData()))
        row.addWidget(self.button)
        layout.addLayout(row)
        self.combo.currentIndexChanged.connect(self._sync_held)
        self.combo.currentIndexChanged.connect(lambda *_: self.offered and self.changed.emit())
        self.offered = False  # a Mate is offered for the selection (the chip shows); the card shows on its click
        self.suggested: str | None = None
        self.refs: list[dict[str, Any]] = []
        self.join_hint: dict[str, Any] | None = None

    def show_for(self, refs: list[dict[str, Any]], suggestion: str, why: str,
                 join: dict[str, Any] | None = None) -> None:
        """``join``: the join to offer for a rigid joint ({"kind", "why", ...}), None when the two
        need none (a nut, washer or set screw on a side, or a mock part)."""
        from .. import topology

        self.refs = list(refs)
        self.suggested = suggestion
        self.join_hint = join
        idx = self.combo.findData(suggestion)
        self.combo.setCurrentIndex(max(0, idx))
        for i in range(self.combo.count()):
            t = self.combo.itemData(i)
            self.combo.setItemText(i, t.capitalize() + ("  (suggested)" if t == suggestion else ""))
        has_edge = self._weld_edge() is not None
        model = self.held.model()
        for i in range(self.held.count()):
            kind = self.held.itemData(i)
            item = model.item(i)
            item.setEnabled(kind != "welded" or has_edge)
            item.setToolTip("select the edge the weld runs along as one of the two" if kind == "welded"
                            and not has_edge else "")
            self.held.setItemText(i, f"Held by: {kind.capitalize()}"
                                  + ("  (suggested)" if join and kind == join.get("kind") else ""))
        if join:
            self.held.setCurrentIndex(max(0, self.held.findData(join["kind"])))
        a, b = (html.escape(topology.label(r)) for r in refs[:2])
        held = (f"<br>Held: <b>{html.escape(join['kind'])}</b> — {html.escape(join.get('why', ''))}"
                if join and suggestion == "rigid" else "")
        self.label.setText(f"<b>Mate</b>&nbsp; {a} ↔ {b}<br><span style=\"color:{MUTE}; font-size:small\">"
                           f"Suggested: <b>{suggestion}</b> — {html.escape(why)}{held}</span>")
        self._sync_held()
        self.offered = True
        self.changed.emit()

    def withdraw(self) -> None:
        """No Mate for the selection now: the card closes and the chip goes."""
        self.hide()
        was, self.offered = self.offered, False
        if was:
            self.changed.emit()

    def open_below(self, anchor: QWidget) -> None:
        """Drop the card down under ``anchor`` (the chip), its right edge at the chip's, on the anchor's screen."""
        if not self.offered:
            return
        self.adjustSize()
        at = anchor.mapToGlobal(QPoint(anchor.width() - self.width(), anchor.height() + 4))
        screen = (anchor.screen() or self.screen()).availableGeometry()
        at.setX(max(screen.left(), min(at.x(), screen.right() - self.width())))
        at.setY(max(screen.top(), min(at.y(), screen.bottom() - self.height())))
        self.move(at)
        self.show()

    def _sync_held(self, *_: Any) -> None:
        self.held.setVisible(self.combo.currentData() == "rigid" and self.join_hint is not None)
        if self.isVisible():
            self.adjustSize()

    def _weld_edge(self) -> dict[str, Any] | None:
        return next((r for r in self.refs if r.get("topology") == "edge"), None)

    def join(self) -> dict[str, Any] | None:
        """The join the bar gives a rigid joint, or None (another joint type, or none needed)."""
        if self.combo.currentData() != "rigid" or self.join_hint is None:
            return None
        kind = self.held.currentData()
        if kind == "welded":
            edge = self._weld_edge()
            return {"kind": "welded", "edge": {"component": edge["component"], "topology": "edge",
                                                "index": edge.get("index")}} if edge else None
        if kind == "clamped":
            hint = self.join_hint if self.join_hint.get("kind") == "clamped" else {}
            return {"kind": "clamped", "clamps": list(hint.get("clamps") or [])}
        return {"kind": kind}

    def set_agent(self, ok: bool, why: str = "") -> None:
        """Mate goes to the agent: off, with the reason as its tooltip, while the agent cannot take it."""
        self.button.setEnabled(ok)
        self.button.setToolTip("Ask the agent to add this joint (a task you approve)" if ok else why)

    def dismiss(self) -> None:
        """The card closes; the chip stays while the picks do."""
        self.hide()
        self.dismissed.emit()

    def choose(self, joint_type: str) -> None:
        self.combo.setCurrentIndex(self.combo.findData(joint_type))

    def text(self) -> str:
        from PySide6.QtGui import QTextDocument

        doc = QTextDocument()
        doc.setHtml(self.label.text())
        held = f" | {self.held.currentText()}" if self.held.isVisibleTo(self) else ""
        return doc.toPlainText() + " | " + self.combo.currentText() + held


__all__ = ["AssemblyPanel", "JointsPanel", "MateBar", "Animator", "joint_value_text", "ERROR_COLOR"]

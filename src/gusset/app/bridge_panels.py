"""Bridge UI: the selection bar ("2 selected · Bridge · Mock… · Ask…", and the Mate chip for two components; for two things a constraint relates "line_1 ↔
Top plane · ∥ Parallel · ⊥ Perpendicular · ≡ In plane · ↔ Distance…") and the variant cards the agent panel shows after
``propose_bridge`` (letter, process, description, mass, flex; hover or click shows the ghost, Use asks the agent to
apply it in a task)."""

from __future__ import annotations

import html
import re
from typing import Any

from PySide6.QtCore import QEvent, Qt, Signal
from PySide6.QtGui import QFontMetrics
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from . import motion
from .panels import ERROR_COLOR, MUTE, tag_html
from .scene import TAG_COLORS, tag_group
from .theme import ACCENT, ACCENT_TINT, BORDER, BORDER_SOFT, DISABLED, OK, ON_ACCENT, SURFACE, TEXT, WARN

PROCESS_NAMES = {"sheet_metal": "Sheet metal", "machined": "Machined", "printed": "Printed", "tube": "Tube",
                 "turned": "Turned", "cast": "Cast"}


PAIR_NAMES_PX = 300  # the pair's names in the selection bar, at most (elided in the middle; whole in the tooltip)
NAMES_MIN_PX = 80  # and at least, when the bar is short of room: its buttons are never cut short


class _Names(QLabel):
    """The selection bar's first words, bold ("2 selected", or a pair's names): elided in the middle to the width the
    bar leaves them, so in a narrow viewport the names give way and the buttons after them stay whole."""

    def __init__(self):
        super().__init__()
        font = self.font()
        font.setBold(True)
        self.setFont(font)
        self.full = ""

    def set_names(self, text: str) -> None:
        self.full = text
        self._fit()
        self.updateGeometry()

    def text(self) -> str:  # noqa: D102 - the whole names, as set
        return f"<b>{html.escape(self.full)}</b>"

    def sizeHint(self):  # noqa: N802
        hint = super().sizeHint()
        hint.setWidth(self.fontMetrics().horizontalAdvance(self.full) + 2)
        return hint

    def minimumSizeHint(self):  # noqa: N802
        hint = super().minimumSizeHint()
        hint.setWidth(min(NAMES_MIN_PX, self.sizeHint().width()))
        return hint

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._fit()

    def _fit(self) -> None:
        shown = self.fontMetrics().elidedText(self.full, Qt.TextElideMode.ElideMiddle, max(self.width(), 1))
        if shown != super().text():
            super().setText(shown)


def _squeezable(b: QPushButton, full: str, short: str) -> None:
    """A selection-bar button that shows ``short`` when the bar is short of room (``SelectionBar.fit``)."""
    b.setProperty("full", full)
    b.setProperty("short", short)
    _squeeze(b, False)


def _squeeze(b: QPushButton, on: bool) -> None:
    want = b.property("short" if on else "full")
    if not want:
        return
    if QPushButton.text(b) != want:
        QPushButton.setText(b, want)
    b.ensurePolished()  # the bar's style sheet (its padding) first
    b.setMinimumWidth(b.sizeHint().width())  # never cut short: the bar squeezes its text instead


def _short(text: str) -> str:
    """A pair button's symbol, and its ✓ or ↗ ("⊥ Perpendicular ↗" -> "⊥ ↗")."""
    words = text.split()
    return " ".join(words[:1] + [w for w in words[-1:] if len(words) > 1 and w in ("✓", "↗")])


class _MateChip(QPushButton):
    """The selection bar's Mate chip: "Mate: Rigid ▾", or "Mate ▾" when the bar is short of room (the card says the
    joint). ``text()`` is the whole text either way."""

    def set_joint(self, joint_type: str) -> None:
        full = f"Mate: {joint_type.capitalize()} ▾"
        _squeezable(self, full, "Mate ▾")
        self.setToolTip(f"{full.rstrip(' ▾')}: the suggested joint, why, and how it is held (the agent adds it, a "
                        "task you approve)")

    def text(self) -> str:  # noqa: D102
        return self.property("full") or super().text()


class SelectionBar(QFrame):
    """Shown while something is selected: how many, and Bridge / Mock… / Ask… for it. For two things a constraint
    relates (the assembly's references, a line's end, a primary plane, the Origin, a part's datum, face, edge or vertex)
    it offers only what relates them: their constraints and a distance or angle (``show_pair``; decided with Faraz on
    2026-12-08, "Constrain any two" Q4 B: no Bridge, Mock or Ask). Either way, when the picks are faces, edges or bodies
    of two components the bar ends with the Mate chip ("Mate: Rigid ▾", ``set_mate``) that drops the Mate card down."""

    bridgeRequested = Signal()
    mockRequested = Signal()
    mateRequested = Signal()  # the Mate chip clicked: the window drops the Mate card down under it
    askRequested = Signal()
    constrainRequested = Signal(str, str)  # kind, name
    symmetricRequested = Signal()  # Symmetric…: the next click picks the mirror
    dimensionRequested = Signal(dict)  # {"name", "kind", "value"}

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("selectionBar")
        self.setStyleSheet(
            f"QFrame#selectionBar {{ background:{SURFACE}; border:1px solid {BORDER}; border-radius:14px; }}"
            f" QLabel {{ background:transparent; color:{TEXT}; }}"
            f" QPushButton {{ border:1px solid {BORDER}; border-radius:11px; padding:2px 12px; background:{SURFACE}; }}"
            f" QPushButton:hover {{ border-color:{ACCENT}; }}"
            f" QPushButton:disabled {{ color:{DISABLED}; border-color:{BORDER_SOFT}; }}"
            f" QPushButton#bridgeButton:enabled, QPushButton#mateChip {{ border-color:{ACCENT}; color:{ON_ACCENT};"
            f" background:{ACCENT}; font-weight:600; }}")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(12, 3, 6, 3)
        layout.setSpacing(6)
        self.count = _Names()
        layout.addWidget(self.count)
        self.bridge = QPushButton("Bridge")
        self.bridge.setObjectName("bridgeButton")
        self.bridge.setToolTip("Ask the agent for a new part that holds these components together (2–3 variants)")
        self.bridge.clicked.connect(self.bridgeRequested)
        self.mock = QPushButton("Mock…")
        self.mock.setObjectName("mockButton")
        self.mock.setToolTip("Ask the agent for a mock part here: a stand-in, designed around the selected attach "
                             "points, for a part whose vendor or maker is not chosen yet")
        self.mock.clicked.connect(self.mockRequested)
        self.ask = QPushButton("Ask…")
        self.ask.setObjectName("askButton")
        self.ask.setToolTip("Ask the agent about the selection")
        self.ask.clicked.connect(self.askRequested)
        for b in (self.bridge, self.mock, self.ask):
            layout.addWidget(b)
        # two references: a button per constraint of the pair, a distance or angle (its value typed in), and Ask…
        self.pair_box = QWidget()
        self.pair_box.setObjectName("pairBox")
        self.pair_row = QHBoxLayout(self.pair_box)
        self.pair_row.setContentsMargins(0, 0, 0, 0)
        self.pair_row.setSpacing(4)
        layout.insertWidget(1, self.pair_box)
        self.value = QLineEdit()
        self.value.setObjectName("pairValue")
        self.value.setFixedWidth(72)
        self.value.returnPressed.connect(self._add_dimension)
        self.add = QPushButton("Add")
        self.add.setObjectName("pairAdd")
        self.add.setStyleSheet(f"QPushButton {{ border:1px solid {ACCENT}; color:{ON_ACCENT}; background:{ACCENT}; "
                               "font-weight:600; }")
        self.add.clicked.connect(self._add_dimension)
        self.unit = QLabel()
        self.unit.setObjectName("pairUnit")
        layout.insertWidget(2, self.value)
        layout.insertWidget(3, self.unit)
        layout.insertWidget(4, self.add)
        self.pair_buttons: dict[str, QPushButton] = {}
        self.pair: dict[str, Any] | None = None  # what show_pair shows
        self.dimension: dict[str, Any] | None = None  # the distance or angle being typed
        self.used: set[str] = set()
        self.why = QLabel()
        self.why.setProperty("smallText", True)
        self.why.setStyleSheet(f"color:{MUTE}")
        layout.addWidget(self.why, 1)
        self.mate_chip = _MateChip()
        self.mate_chip.setObjectName("mateChip")
        self.mate_chip.clicked.connect(self.mateRequested)
        self.mate_chip.hide()
        layout.addWidget(self.mate_chip)
        self.refs: list[dict[str, Any]] = []
        self.can = (False, "", False)
        self.agent_ok, self.agent_why = True, ""
        self.hide()

    def show_for(self, refs: list[dict[str, Any]], can_bridge: bool, why: str, can_mock: bool = False) -> None:
        self.refs = list(refs)
        self._pair_mode(False)
        if not refs:
            self.hide()
            return
        self.count.set_names(f"{len(refs)} selected")
        self.count.setToolTip("")
        self.can = (can_bridge, why, can_mock)
        self._apply()
        self.show()
        self.fit()

    def show_pair(self, refs: list[dict[str, Any]], names: list[str], offer: dict[str, Any] | None,
                  existing: dict[str, str], used: set[str], why: str = "") -> None:
        """Geometry a constraint relates selected: one (``offer`` None) says to pick a second; two offer the
        constraints of the pair (``measure.pair_offer``: a tick where one holds now; one already in assembly.py,
        ``existing`` kind -> its name, shown as added; one between fixed things that does not hold, ``agent``, dashed
        with ↗: the agent changes the model so it holds) and a distance or angle. ``names`` are the picks in words."""
        self.refs, self.used = list(refs), set(used)
        self.pair = {"names": list(names), "offer": offer, "existing": dict(existing)}
        self._pair_mode(True)
        for b in self.pair_buttons.values():
            b.deleteLater()
        self.pair_buttons = {}
        self.dimension = None
        for w in (self.value, self.unit, self.add):
            w.hide()
        if offer is None:
            self.count.set_names(names[0])
            self.count.setToolTip("")
            self.why.setText(html.escape(why or "selected · click another reference, datum, plane, the Origin, or a "
                                                "part's face, edge or vertex to constrain them"))
            self.show()
            return
        about = f" about {names[2]}" if len(names) > 2 else ""
        full = f"{names[0]} ↔ {names[1]}{about}"
        short = re.sub(r" \([a-z_ ]+\)(?= ↔| about|$)", "", full)  # a face's or edge's type: the buttons say it
        font = self.count.font()
        font.setBold(True)
        short = QFontMetrics(font).elidedText(short, Qt.TextElideMode.ElideMiddle, round(PAIR_NAMES_PX))
        self.count.set_names(short)
        self.count.setToolTip(full)
        for opt in offer.get("constraints") or []:
            kind = opt["kind"]
            done = existing.get(kind)
            text = f"{opt['symbol']} {opt['label']}"
            b = QPushButton(f"{opt['symbol']} {done}" if done else text + (" ✓" if opt.get("holds") else
                                                                            " ↗" if opt.get("agent") else ""))
            b.setObjectName(f"pair_{kind}")
            if done:
                b.setEnabled(False)
                b.setToolTip(f"{done} already holds them {opt['label'].lower()}")
                b.setStyleSheet(f"QPushButton:disabled {{ color:{OK}; border-color:{OK}; }}")
            elif opt.get("agent"):
                b.setToolTip(f"Not {opt['label'].lower()} now, and parts never move by hand: ask the agent to add "
                             f"the constraint ({kind}) and change the model so it holds, in a task you review")
                b.setStyleSheet(f"QPushButton {{ border-style:dashed; color:{MUTE}; }}"
                                f" QPushButton:hover {{ border-color:{ACCENT}; color:{TEXT}; }}")
            else:
                fixed = "it holds now: the model must keep it" if not any(
                    r.get("topology") == "reference" and not r.get("builtin") for r in self.refs) else \
                    "the reference moves so it holds" + (" (it holds now)" if opt.get("holds") else "")
                b.setToolTip(f"Add a {opt['label'].lower()} constraint ({kind}): {fixed}")
                if opt.get("holds"):
                    b.setStyleSheet(f"QPushButton {{ border-color:{OK}; }}")
            if not done:
                b.clicked.connect(lambda _=False, k=kind: self.constrainRequested.emit(k, _next_name(k, self.used)))
            self.pair_row.addWidget(b)
            self.pair_buttons[kind] = b
        sym = offer.get("symmetric")
        if sym and len(names) == 2:  # three picks: the mirror is clicked after
            b = QPushButton(f"{sym['symbol']} {sym['label']}")
            b.setObjectName("pair_symmetric")
            b.setToolTip("Symmetric: then click the plane, axis or line the two mirror about (it is added at once)")
            b.clicked.connect(self.symmetricRequested)
            self.pair_row.addWidget(b)
            self.pair_buttons["symmetric"] = b
        for dim in offer.get("dimensions") or []:
            kind = dim["kind"]
            b = QPushButton("↔ Distance…" if kind == "distance" else "∠ Angle…")
            b.setObjectName(f"pair_{kind}")
            b.setToolTip(f"A driving {kind}: type its value, Add places the reference")
            b.clicked.connect(lambda _=False, d=dim: self.start_dimension(d))
            self.pair_row.addWidget(b)
            self.pair_buttons[kind] = b
        for b in self.pair_buttons.values():
            _squeezable(b, b.text(), _short(b.text()))
        if not self.pair_buttons:
            self.why.setText(html.escape(why or "both are fixed: nothing to constrain"))
        else:
            self.why.setText(html.escape(why))
        self.show()
        self.fit()

    def show_mirror_prompt(self) -> None:
        """Symmetric… clicked: the pair's other buttons go, and the bar asks for the mirror."""
        for kind, b in self.pair_buttons.items():
            b.setVisible(kind == "symmetric")
            if kind == "symmetric":
                b.setEnabled(False)
                text = b.property("full").rstrip("…")
                _squeezable(b, text, _short(text))
                b.setStyleSheet(f"QPushButton:disabled {{ border-color:{ACCENT}; color:{ON_ACCENT}; "
                                f"background:{ACCENT}; }}")
        for w in (self.value, self.unit, self.add):
            w.hide()
        self.why.setText("about: click a plane, axis or line (Esc cancels)")
        self.fit()

    def start_dimension(self, dim: dict[str, Any]) -> None:
        """Distance… or Angle…: its value (the measured one) to type, and Add."""
        self.dimension = dict(dim)
        for kind, b in self.pair_buttons.items():
            b.setVisible(kind == dim["kind"])
        self.value.setText(f"{dim['value']:.3f}".rstrip("0").rstrip("."))
        self.unit.setText("mm" if dim["kind"] == "distance" else "°")
        for w in (self.value, self.unit, self.add):
            w.show()
        self.why.setText("")
        self.fit()
        self.value.setFocus()
        self.value.selectAll()

    def _add_dimension(self) -> None:
        if self.dimension is None:
            return
        try:
            value = float(self.value.text())
        except ValueError:
            self.value.setFocus()
            return
        kind = self.dimension["kind"]
        self.dimensionRequested.emit({"name": _next_name(kind, self.used), "kind": kind, "value": value})

    def row_height(self) -> int:
        """The bar's height whatever it shows (its buttons, or a pair's value box and Add), as styled now: the
        selection row keeps it, also with nothing selected."""
        tallest = 0
        for w in (self.count, self.bridge, self.mate_chip, self.value, self.add, self.why):
            w.ensurePolished()
            tallest = max(tallest, w.sizeHint().height())
        self.ensurePolished()
        m = self.layout().contentsMargins()
        return tallest + m.top() + m.bottom() + 2 * self.frameWidth()

    def _pair_mode(self, on: bool) -> None:
        self.pair_box.setVisible(on)
        for b in (self.bridge, self.mock, self.ask):
            b.setVisible(not on)
        if not on:
            self.pair = None
            for w in (self.value, self.unit, self.add):
                w.hide()

    def set_mate(self, joint_type: str | None) -> None:
        """The Mate chip: the joint the Mate card offers now ("Mate: Rigid ▾"), or None (no Mate for the picks)."""
        if joint_type:
            self.mate_chip.set_joint(joint_type)
        self.mate_chip.setVisible(bool(joint_type))
        self.fit()

    def fit(self) -> None:
        """Fit the row the bar is in, never widen it (and so the window, whose docks then gave way and the viewport
        resized): the names give way first (``_Names``), then the Mate chip says only "Mate ▾", then the pair's
        buttons from the right show only their symbols (their tooltips say the rest)."""
        row = self.parentWidget()
        if row is None or row.layout() is None or self.isHidden():
            return
        m = row.layout().contentsMargins()
        room = row.width() - m.left() - m.right()
        squeezable = [self.mate_chip, *reversed(list(self.pair_buttons.values()))]
        for b in squeezable:
            _squeeze(b, False)
        for b in squeezable:
            if self._min_width() <= room:
                break
            if b.isVisibleTo(self):
                _squeeze(b, True)

    def _min_width(self) -> int:
        """The bar's least width as it shows now, from its widgets (the layouts' cached sizes lag a text change; and
        never through ``QLayout.itemAt``, whose items' wrappers outlive them and crashed a later deferred delete)."""
        def least(w: QWidget) -> int:
            return max(w.minimumWidth(), w.minimumSizeHint().width())

        def row(widgets, layout) -> int:
            shown = [w for w in widgets if w.isVisibleTo(self)]
            m = layout.contentsMargins()
            return (sum(row(self.pair_buttons.values(), self.pair_row) if w is self.pair_box else least(w)
                        for w in shown) + layout.spacing() * max(0, len(shown) - 1) + m.left() + m.right())

        parts = (self.count, self.pair_box, self.value, self.unit, self.add, self.bridge, self.mock, self.ask, self.why,
                 self.mate_chip)
        return row(parts, self.layout()) + 2 * self.frameWidth()

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        row = self.parentWidget()
        if row is not None and not getattr(self, "_follows", False):
            self._follows = True
            row.installEventFilter(self)  # the row's width: fit() again
        self.fit()

    def eventFilter(self, obj, event) -> bool:  # noqa: N802
        if event.type() == QEvent.Type.Resize and obj is self.parentWidget():
            self.fit()
        return False

    def set_agent(self, ok: bool, why: str = "") -> None:
        """Bridge and Mock… go to the agent: off, with the reason, while it cannot take a request."""
        self.agent_ok, self.agent_why = ok, why
        self._apply()

    def _apply(self) -> None:
        can_bridge, why, can_mock = self.can
        self.bridge.setEnabled(can_bridge and self.agent_ok)
        self.mock.setEnabled(can_mock and self.agent_ok)
        if self.pair is not None:  # two references: their constraints act directly, no agent
            return
        shown = why if self.agent_ok or not (can_bridge or can_mock) else self.agent_why
        self.why.setText(html.escape(shown))

    def text(self) -> str:
        mate = [self.mate_chip.text()] if self.mate_chip.isVisibleTo(self) else []
        if self.pair is not None:
            return " · ".join([self.count.text(), *(b.text() for b in self.pair_buttons.values() if b.isVisible()),
                               self.why.text(), *mate])
        return " · ".join([f"{self.count.text()} · Bridge{'' if self.bridge.isEnabled() else ' (off)'} · "
                           f"Mock…{'' if self.mock.isEnabled() else ' (off)'} · Ask… {self.why.text()}", *mate])


def _next_name(prefix: str, used: set[str]) -> str:
    n = 1
    while f"{prefix}_{n}" in used:
        n += 1
    return f"{prefix}_{n}"


def _fmt_mass(g: float | None) -> str:
    if g is None:
        return "–"
    return f"{g:.0f} g" if g >= 10 else f"{g:.1f} g"


def _fmt_flex(mm: float | None, case: str | None = None) -> str:
    """'flexes 0.30 mm sideways': the worst load case's deflection."""
    if mm is None:
        return "flex –"
    if mm < 0.001:
        text = f"flexes {mm * 1000:.2f} µm"
    elif mm < 0.1:
        text = f"flexes {mm:.3f} mm"
    else:
        text = f"flexes {mm:.2f} mm"
    return f"{text} {case}" if case else text


def _cases_tip(variant: dict[str, Any]) -> str:
    """Every load case's deflection, for the flex label's tooltip."""
    st = variant.get("stiffness") or {}
    rows = list(st.get("cases") or []) + ([st["weakest_horizontal"]] if st.get("weakest_horizontal") else [])
    if not rows:
        return ""
    return "FE estimate under " + str(st.get("load", "")) + "\n" + "\n".join(
        f"{r.get('label', r['name'])}: {r['deflection']:.4g} mm" for r in rows)


class VariantCard(QFrame):
    hovered = Signal(str)
    left = Signal(str)
    clicked = Signal(str)
    applyRequested = Signal(str)

    def __init__(self, variant: dict[str, Any], parent: QWidget | None = None):
        super().__init__(parent)
        self.variant = variant
        self.letter = variant["letter"]
        self.setObjectName("variantCard")
        self.setProperty("selected", False)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setMouseTracking(True)
        tag = variant.get("tag") or "BOUGHT"
        color = TAG_COLORS[tag_group(tag)]
        self.setStyleSheet(
            f"QFrame#variantCard {{ background:{SURFACE}; border:1px solid {BORDER_SOFT}; border-radius:8px; }}"
            f"QFrame#variantCard[selected=\"true\"] {{ border:2px solid {ACCENT}; background:{ACCENT_TINT}; }}"
            f"QFrame#variantCard:hover {{ border-color:{ACCENT}; }} QLabel {{ background:transparent; }}")
        row = QHBoxLayout(self)
        row.setContentsMargins(8, 6, 8, 6)
        row.setSpacing(8)
        badge = QLabel(self.letter)
        badge.setObjectName("variantLetter")
        badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        badge.setMinimumSize(26, 26)
        badge.setStyleSheet(f"background:{color}; color:white; border-radius:13px; font-weight:700")
        row.addWidget(badge, 0, Qt.AlignmentFlag.AlignTop)
        body = QVBoxLayout()
        body.setSpacing(1)
        process = PROCESS_NAMES.get(variant.get("process") or "", variant.get("process") or "")
        maker = variant.get("maker")
        head = QLabel(f"{tag_html(tag)}&nbsp; <b>{html.escape(process)}</b>"
                      + (f"<span style='color:{MUTE}'> · {html.escape(maker)}</span>" if maker else ""))
        head.setTextFormat(Qt.TextFormat.RichText)
        body.addWidget(head)
        desc = variant.get("description") or variant.get("error") or ""
        self.desc = QLabel(html.escape(desc))
        self.desc.setTextFormat(Qt.TextFormat.RichText)
        self.desc.setWordWrap(True)
        body.addWidget(self.desc)
        self.status = QLabel()
        self.status.setTextFormat(Qt.TextFormat.RichText)
        self.status.setWordWrap(True)
        self.status.setProperty("smallText", True)
        body.addWidget(self.status)
        row.addLayout(body, 1)
        right = QVBoxLayout()
        right.setSpacing(2)
        self.mass = QLabel(f"<b>{_fmt_mass(variant.get('mass_g'))}</b>")
        self.mass.setAlignment(Qt.AlignmentFlag.AlignRight)
        self.flex = QLabel(_fmt_flex(variant.get("flex_mm"), variant.get("flex_case")))
        self.flex.setToolTip(_cases_tip(variant))
        self.flex.setAlignment(Qt.AlignmentFlag.AlignRight)
        self.flex.setProperty("smallText", True)
        self.flex.setStyleSheet(f"color:{MUTE}")
        self.apply = QPushButton("Use")
        self.apply.setObjectName("applyButton")
        self.apply.setStyleSheet(f"QPushButton {{ border:1px solid {ACCENT}; color:{ACCENT}; background:{SURFACE}; border-radius:5px;"
                                 f" padding:2px 10px; font-weight:600; }} QPushButton:disabled {{ color:{DISABLED};"
                                 f" border-color:{BORDER_SOFT}; }}")
        self.apply.setMinimumWidth(self.apply.fontMetrics().horizontalAdvance("Applied") + 28)
        self.apply.clicked.connect(lambda: self.applyRequested.emit(self.letter))
        self.apply.setToolTip(f"Ask the agent to apply {self.letter} (a task you approve)")
        self.agent_ok = True
        self.others_applied = False
        self.apply.setEnabled(bool(variant.get("files")))
        for w in (self.mass, self.flex):
            right.addWidget(w)
        right.addStretch(1)
        right.addWidget(self.apply, 0, Qt.AlignmentFlag.AlignRight)
        row.addLayout(right)
        self._render_status()

    def _render_status(self) -> None:
        v = self.variant
        bits = []
        dfm = v.get("dfm") or {}
        if v.get("error"):
            bits.append(f'<span style="color:{ERROR_COLOR}">✗ {html.escape(v["error"][:140])}</span>')
        elif dfm.get("errors"):
            bits.append(f'<span style="color:{ERROR_COLOR}">✗ DFM {dfm["errors"]} error(s)</span>')
        elif dfm.get("warnings"):
            bits.append(f'<span style="color:{WARN}">⚠ DFM {dfm["warnings"]} warning(s)</span>')
        elif dfm:
            bits.append(f'<span style="color:{OK}">✓ DFM</span>')
        if v.get("interference"):
            bits.append(f'<span style="color:{ERROR_COLOR}">✗ {len(v["interference"])} interference</span>')
        elif v.get("checks"):
            bits.append(f'<span style="color:{OK}">✓ no interference</span>')
        screws = [f for f in v.get("fasteners") or [] if f.get("kind") != "pem"]
        if screws:
            bits.append(html.escape(", ".join(f"{f['qty']}× {f['size']}×{f['length']}" for f in screws)))
        if v.get("applied"):
            bits.append(f'<b style="color:{ACCENT}">applied</b>')
        self.status.setText(" · ".join(bits))

    def set_selected(self, on: bool) -> None:
        self.setProperty("selected", on)
        self.style().unpolish(self)
        self.style().polish(self)

    def mark_applied(self) -> None:
        self.set_applied(True)

    def set_applied(self, on: bool, others_applied: bool = False) -> None:
        """This variant is applied (button "Applied", off), or not: then Use is on unless another
        variant of the proposal is applied (undoing that apply makes every card usable again)."""
        self.variant["applied"] = on
        self.others_applied = others_applied
        self.apply.setText("Applied" if on else "Use")
        self._enable()
        self._render_status()

    def set_agent(self, ok: bool, why: str = "") -> None:
        self.agent_ok = ok
        self.apply.setToolTip(f"Ask the agent to apply {self.letter} (a task you approve)" if ok else why)
        self._enable()

    def _enable(self) -> None:
        on = bool(self.variant.get("applied"))
        self.apply.setEnabled(not on and not self.others_applied and self.agent_ok and bool(self.variant.get("files")))

    def enterEvent(self, event) -> None:  # noqa: N802
        self.hovered.emit(self.letter)
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        self.left.emit(self.letter)
        super().leaveEvent(event)

    def mousePressEvent(self, event) -> None:  # noqa: N802
        self.clicked.emit(self.letter)
        super().mousePressEvent(event)


class VariantCards(QFrame):
    """The cards of the latest bridge proposal, above the message box."""

    previewChanged = Signal(object)  # letter or None: which ghost to show
    applyRequested = Signal(str, str)  # bridge id, letter

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("variantCards")
        self.setStyleSheet("QFrame#variantCards { background:transparent; } QLabel { background:transparent; }")
        self.layout_ = QVBoxLayout(self)
        self.layout_.setContentsMargins(0, 4, 0, 4)
        self.layout_.setSpacing(5)
        top = QHBoxLayout()
        self.title = QLabel()
        self.title.setTextFormat(Qt.TextFormat.RichText)
        self.title.setWordWrap(True)
        top.addWidget(self.title, 1)
        close = QToolButton(text="✕")
        close.setToolTip("Hide the variants")
        close.clicked.connect(self.clear)
        top.addWidget(close, 0, Qt.AlignmentFlag.AlignTop)
        self.layout_.addLayout(top)
        self.cards: dict[str, VariantCard] = {}
        self.proposal: dict[str, Any] | None = None
        self.pinned: str | None = None
        self.hovering: str | None = None
        self.agent_ok, self.agent_why = True, ""
        self.hide()
        motion.fade_on_show(self)

    def set_proposal(self, proposal: dict[str, Any] | None) -> None:
        for card in self.cards.values():
            self.layout_.removeWidget(card)
            card.deleteLater()
        self.cards = {}
        self.proposal = proposal
        self.pinned = self.hovering = None
        if not proposal:
            self.hide()
            self.previewChanged.emit(None)
            return
        ctx = proposal.get("context") or {}
        pair = (ctx.get("pairs") or [{}])[0]
        load = (ctx.get("load") or {}).get("force")
        self.title.setText(
            f"<b>Bridge</b> {html.escape(', '.join(ctx.get('supported', [])))} → {html.escape(str(ctx.get('support')))}"
            f'<span style="color:{MUTE}; font-size:small"> · gap {pair.get("gap", "?")} mm'
            + (f" · worst flex under {load:g} N down or sideways (FE estimate)" if load else "") + "</span>")
        for v in proposal["variants"]:
            card = VariantCard(v)
            card.hovered.connect(self._hover)
            card.left.connect(self._leave)
            card.clicked.connect(self.pin)
            card.applyRequested.connect(lambda letter: self.applyRequested.emit(self.proposal["id"], letter))
            card.set_agent(self.agent_ok, self.agent_why)
            self.layout_.addWidget(card)
            self.cards[v["letter"]] = card
        self.show()

    def set_agent(self, ok: bool, why: str = "") -> None:
        """Use goes to the agent: off while it cannot take a request."""
        self.agent_ok, self.agent_why = ok, why
        for c in self.cards.values():
            c.set_agent(ok, why)

    def _hover(self, letter: str) -> None:
        self.hovering = letter
        self.previewChanged.emit(letter)

    def _leave(self, letter: str) -> None:
        if self.hovering == letter:
            self.hovering = None
            self.previewChanged.emit(self.pinned)

    def pin(self, letter: str | None) -> None:
        """Click: keep this variant's ghost shown (click again to drop it)."""
        self.pinned = None if self.pinned == letter else letter
        for k, c in self.cards.items():
            c.set_selected(k == self.pinned)
        self.previewChanged.emit(self.pinned)

    def mark_applied(self, letter: str) -> None:
        self.set_applied(letter)
        self.pinned = None
        for c in self.cards.values():
            c.set_selected(False)

    def set_applied(self, letter: str | None) -> None:
        """Show which variant is applied now (None after its apply was undone)."""
        for k, c in self.cards.items():
            c.set_applied(k == letter, others_applied=letter is not None and k != letter)

    def applied(self) -> str | None:
        return next((k for k, c in self.cards.items() if c.variant.get("applied")), None)

    def clear(self) -> None:
        self.set_proposal(None)

    def text(self) -> str:
        from PySide6.QtGui import QTextDocument

        def plain(s: str) -> str:
            d = QTextDocument()
            d.setHtml(s)
            return d.toPlainText()

        lines = [plain(self.title.text())]
        for k, c in self.cards.items():
            lines.append(f"{k} · {plain(c.desc.text())} · {plain(c.mass.text())} · {c.flex.text()} · {plain(c.status.text())}")
        return "\n".join(lines)

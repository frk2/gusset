"""The bar and the list shared by a task's scratchpad (its staged changes), an applied task's Changes and a part's
⇄ Versions: the list numbers each change and has a Show me pill for each, and a scratchpad's list also has the
agent's own Show me's."""

from __future__ import annotations

import html
import re
from typing import Any

from PySide6.QtCore import QEvent, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView,
    QButtonGroup,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QSizePolicy,
    QSlider,
    QTextBrowser,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from .showme import ShowMeButton, crosshair_icon
from .theme import CURRENT, srgb_hex

MODES = (("overlay", "Overlay"), ("side", "Side by side"), ("before", "Before"), ("after", "After"))
STYLE = """
QWidget#diffBar { background: $accent_tint; border-bottom: 1px solid $accent_soft; }
QWidget#diffBar QLabel { background: transparent; font-size: 12px; }
QTextBrowser#diffBubble { background: $surface_alt; color: $text; border: 1px solid $border;
                         border-radius: 10px; padding: 9px; font-size: 13px; }
QFrame#diffList { background: $surface_alt; border: none; border-left: 1px solid $border_soft; }
QFrame#diffList QLabel#diffCount { color: $mute; font-size: 11px; background: transparent; }
QFrame#diffList QLabel#diffListTitle { color: $text; font-size: 12px; background: transparent; }
QFrame#diffList QLabel#diffHint { color: $mute; font-size: 11px; background: transparent; }
QListWidget#diffItems { background: $surface_alt; border: none; color: $text; font-size: 12px; outline: none; }
QListWidget#diffItems::item { padding: 0; border-bottom: 1px solid $border_soft; }
QListWidget#diffItems::item:hover { background: $surface; }
QListWidget#diffItems::item:selected { background: $accent_soft; color: $text; }
QFrame#diffList QLabel#diffRowText { background: transparent; color: $text; font-size: 12px; }
QPushButton#diffMember { border: none; background: transparent; border-radius: 4px; padding: 0; }
QPushButton#diffMember:hover, QPushButton#diffMember:focus { background: $surface; }
QPushButton#diffMember:checked { background: $accent_tint; }
QWidget#diffBar QLabel#scratchTag { background: $show; color: $on_show; border-radius: ${radius_sm}px; padding: 1px 7px;
                                   font-weight: 600; }
"""
KIND_COLOR = {"added": "added", "removed": "removed", "changed": "changed", "unexplained": "unlisted"}
KIND_WORD = {"added": "added", "removed": "removed", "changed": "changed or moved",
             "unexplained": "no note explains it"}
LIST_WIDTH = 270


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
        self.tag = QLabel("Diff", objectName="scratchTag")
        self.tag.hide()
        layout.addWidget(self.tag)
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
        self.context_name = QLabel("Assembly")
        layout.addWidget(self.context_name)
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
        self.exit = QToolButton(text="Exit changes", objectName="diffExit")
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
        if self.tag.isHidden():  # not isVisible(): the bar itself may not be shown yet
            self.exit.setText("Exit review" if additions_only else "Exit changes")

    def set_scratchpad(self, on: bool, *, compare: bool = True) -> None:
        """A task agent's scratchpad (``on``): its Diff (the Diff tag and Hide diff); ``compare`` False before it stages
        anything: no Overlay, Before, After or Assembly slider. (The main agent's Show me's have no bar: their list
        beside the viewport has the title and Hide, ``DiffList.set_head``.)"""
        self.tag.setText("Diff")
        self.tag.setVisible(on)
        self.exit.setText("Hide diff ✕" if on else "Exit changes")
        self.exit.setToolTip("Back to the view you had (Esc)" if on else "")
        for w in (*self.mode_buttons.values(), self.context_name, self.context, self.context_label):
            w.setVisible(compare)
        self.markup.setVisible(compare or not on)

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


def bubble_icon(label: str, kind: str, size: int = 20, ratio: float = 1.0) -> QIcon:
    """A change's numbered bubble as the viewport draws it: its kind's colour, the number on it."""
    pix = QPixmap(round(size * ratio), round(size * ratio))
    pix.setDevicePixelRatio(ratio)
    pix.fill(Qt.GlobalColor.transparent)
    rgb = CURRENT.diff[KIND_COLOR.get(kind, "changed")]
    fill = QColor(srgb_hex(rgb))
    p = QPainter(pix)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(fill)
    p.drawEllipse(QRectF(0.5, 0.5, size - 1, size - 1))
    light = 0.2126 * rgb[0] + 0.7152 * rgb[1] + 0.0722 * rgb[2] > 0.35
    inks = sorted((QColor(CURRENT.text), QColor(CURRENT.surface)), key=lambda c: c.lightness())
    p.setPen(inks[0] if light else QColor(CURRENT.on_accent))
    font = QFont(p.font())
    font.setBold(True)
    font.setPixelSize(max(8, round(size * (0.52 if len(label) < 2 else 0.44))))
    p.setFont(font)
    p.drawText(QRectF(0, 0, size, size), Qt.AlignmentFlag.AlignCenter, label)
    p.end()
    return QIcon(pix)


def show_icon(size: int = 20, ratio: float = 1.0) -> QIcon:
    """An agent's Show me in the list: the crosshair on the Show me blue."""
    pix = QPixmap(round(size * ratio), round(size * ratio))
    pix.setDevicePixelRatio(ratio)
    pix.fill(Qt.GlobalColor.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor(CURRENT.show))
    p.drawEllipse(QRectF(0.5, 0.5, size - 1, size - 1))
    p.drawPixmap(round(size * 0.2), round(size * 0.2), crosshair_icon(round(size * 0.6), ratio).pixmap(
        round(size * 0.6), round(size * 0.6)))
    p.end()
    return QIcon(pix)


ROW_MIN = 32  # a row: its bubble and its pill with their margins


def _wrap(text: str) -> str:
    # Give long, unbroken identifiers a line break opportunity on a narrow panel.
    return html.escape(re.sub(r"(\S{16})(?=\S)", r"\1" + "\u200b", text))


def _words() -> QLabel:
    label = QLabel("", objectName="diffRowText")
    label.setTextFormat(Qt.TextFormat.RichText)
    label.setWordWrap(True)
    label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Minimum)
    label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
    return label


def _vendor_name(vendor: str) -> str:
    """A vendor's own name ("McMaster-Carr"), its id when no addon has it."""
    try:
        from ..vendors import registry

        found = registry.get(vendor)
    except Exception:  # noqa: BLE001 - an addon that fails to load: its id will do
        found = None
    return getattr(found, "name", None) or vendor


def _n(v: Any) -> str:
    """A number as the Diff writes it: 1.6, 30, 3.175."""
    try:
        return f"{float(v):g}"
    except (TypeError, ValueError):
        return str(v)


def details_of(provenance: dict[str, Any] | None) -> str:
    """A part's sizes in short, for its name in the Diff (asked for by Faraz on 2026-12-10: "numerical part details
    too (m6, length, bore, etc) as part of its name"): a catalog part's own label ("M12 × 30", "12 mm × 400"; a
    bearing's bore × OD × width too), a STEP's thread and length or its box, a made part's stock ("1.6 mm sheet",
    "Ø25.4 × 3.175 tube", "Ø12 bar", "85 × 65 × 10 block"); empty when none is known."""
    prov = provenance or {}
    lib = prov.get("library") or {}
    spec = prov.get("spec") or {}
    text = ""
    if lib:
        try:
            from ..catalog.index import entry_for_library

            entry = entry_for_library(lib)
            if entry is not None:
                params = lib.get("params") or {}
                chosen = {k: v for k, v in params.items() if k in entry.variable}
                chosen.update({k: v for k, v in (lib.get("options") or {}).items() if k in entry.variable})
                text = entry.title(chosen)
                vals = entry.values(chosen)
                if entry.category == "bearing" and all(vals.get(k) is not None for k in ("bore", "od", "width")):
                    text = f"{text}, {_n(vals['bore'])} × {_n(vals['od'])} × {_n(vals['width'])}"
        except Exception:  # noqa: BLE001 - a catalog that does not know it: its own numbers below
            text = ""
    thread = str(spec.get("thread") or "")
    if not text and re.fullmatch(r"M\d+(\.\d+)?", thread) and spec.get("length"):
        text = f"{thread} × {_n(spec['length'])}"
    elif not text and isinstance(spec.get("bbox"), list) and len(spec["bbox"]) == 3:
        text = " × ".join(_n(v) for v in spec["bbox"])
    elif not text and prov.get("kind") == "made":
        process = prov.get("process")
        if process == "sheet_metal" and prov.get("thickness"):
            text = f"{_n(prov['thickness'])} mm sheet"
        elif process == "tube" and prov.get("size"):
            shape = "Ø" if prov.get("profile", "round") == "round" else "□"
            text = f"{shape}{_n(prov['size'])} × {_n(prov.get('wall'))} tube" if prov.get("wall") else \
                f"{shape}{_n(prov['size'])} tube"
        elif process == "turned" and prov.get("bar_diameter"):
            text = f"Ø{_n(prov['bar_diameter'])} bar"
        elif process == "machined" and isinstance(prov.get("stock"), list) and len(prov["stock"]) == 3:
            text = " × ".join(_n(v) for v in prov["stock"]) + " block"
    if not text and prov.get("kind") == "bought":  # a vendor's own words: "M6 x 1 mm Thread, 20 mm Long"
        words = " ".join(str(prov.get("description") or "").split())
        found = re.search(r"\bM(\d+(?:\.\d+)?)\b", words)
        long = re.search(r"(\d+(?:\.\d+)?) mm Long", words)
        text = " × ".join(x for x in (f"M{found.group(1)}" if found else "", long.group(1) if long else "") if x)
    return text.replace(" x ", " × ").strip()


def made_by(provenance: dict[str, Any] | None) -> str:
    """Who makes or sells a part, for the Diff (asked for by Faraz on 2026-12-10: "and the vendor or maker of the
    part"): a made part's maker and material ("OSH Cut · 6063-T52"), a bought part's vendor and part number
    ("McMaster-Carr 91251A540"; a catalog part: who it is ordered from), a STEP of the user's own, a mock's "Mock: not
    decided"; empty when none is known."""
    prov = provenance or {}
    kind = prov.get("kind")
    if kind == "mock":
        return "Mock: source not decided"
    if kind in ("made", "modified"):
        maker = prov.get("maker_name") or prov.get("maker") or ""
        return " · ".join(x for x in (str(maker), str(prov.get("material") or "")) if x)
    if kind == "bought":
        vendor = str(prov.get("vendor") or "")
        if vendor == "library":
            order = ((prov.get("library") or {}).get("order_as") or {}).get("vendor")
            return f"Catalog part · from {_vendor_name(order)}" if order else "Catalog part"
        if vendor == "own":
            return "Your own STEP"
        return f"{_vendor_name(vendor)} {prov.get('part_number') or ''}".strip()
    return ""


def brief(child):
    """One short edit. The full measurements and wording stay in the bubble."""
    if not child.get("name"):
        return child["text"]
    if child["kind"] != "changed":
        return child["kind"].capitalize()
    words = child["text"].partition(" · ")[2] or "Changed"
    parts = words.split(" · ")
    first = next((p for p in parts if "→" in p), parts[0])
    return first if len(first) <= 52 else first[:49].rstrip() + "…"


class DiffBubble(QTextBrowser):
    """A scrollable explanation above the status bar, out of the camera's way."""

    def __init__(self, window):
        super().__init__(window, objectName="diffBubble")
        # The native OCCT viewport would otherwise paint over longer explanations
        # where they extend above the bottom dock, even after raise_().
        self.setAttribute(Qt.WidgetAttribute.WA_NativeWindow)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setAccessibleName("Part details")
        self.hide()
        window.installEventFilter(self)

    def eventFilter(self, obj, event):  # noqa: N802
        if obj is self.parentWidget() and event.type() == QEvent.Type.Resize and self.isVisible():
            self._place()
        return super().eventFilter(obj, event)

    def _place(self):
        window = self.parentWidget()
        width = min(354, window.width() - 24)
        self.document().setTextWidth(width - 40)
        height = min(int(window.height() * 0.43), int(self.document().size().height()) + 26)
        self.setGeometry(12, window.height() - window.statusBar().height() - height - 12, width, height)

    def explain(self, child, *, refresh=False):
        scroll = self.verticalScrollBar().value() if refresh else 0
        prov = child["provenance"]
        order = (prov.get("library") or {}).get("order_as") or {}
        number = prov.get("part_number") or order.get("part_number")
        vendor = made_by(prov).removeprefix("Catalog part · from ")
        if number:
            vendor = vendor.removesuffix(f" {number}")
        size = details_of(prov)
        if not size and prov.get("spec"):
            size = " · ".join(f"{k} {v}" for k, v in prov["spec"].items() if v is not None and v != "")
        if not size and child.get("box"):
            lo, hi = child["box"]
            size = " × ".join(f"{b - a:.4g}" for a, b in zip(lo, hi, strict=True)) + " mm"
        name = child["name"] or child["text"]
        color = srgb_hex(CURRENT.diff[child["kind"]])
        lines = [f'<b style="font-size:15px">{_wrap(name)}</b> &nbsp;'
                 f'<b style="color:{color}">{child["kind"].capitalize()}</b>']
        info = " · ".join(str(x) for x in (number, vendor, size) if x)
        if info:
            lines.append(f'<span style="color:{CURRENT.mute}">{_wrap(info)}</span>')
        seen = {name, child["reason"], *child["joints"], *child["constraints"]}
        for note in [prov.get("description"), *child["notes"]]:
            if note and note not in seen and not note.startswith(("New component ", "New part ")):
                lines.append(_wrap(note))
                seen.add(note)
        if child["reason"]:
            lines.append("<b>Why</b> &nbsp;" + _wrap(child["reason"]))
        for key in ("joints", "constraints"):
            if child[key]:
                lines.append(f"<b>{key.capitalize()}</b><br>" + "<br>".join(map(_wrap, child[key])))
        self.setHtml("".join(f'<p style="margin:0 0 5px">{line}</p>' for line in lines))
        self.show()  # lay out the text with the actual font and padding on the first turn
        self._place()
        self.verticalScrollBar().setValue(scroll)
        self.raise_()


class _Member(QPushButton):
    """One part or assembly edit, with its own fly-in independent of the group."""

    def __init__(self, child, thumbs, picked):
        from . import look

        super().__init__(objectName="diffMember")
        self.key = child["key"]
        self.setAccessibleName(child["text"])
        self.setCheckable(True)
        self.setEnabled(bool(child["targets"] or child["subjects"]))
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.clicked.connect(lambda checked=False, key=self.key: picked(key))
        layout = QHBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)
        layout.setSpacing(6)
        self.picture = QLabel()
        self.picture.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.picture.setFixedSize(32, 32)
        self.picture.setStyleSheet(f"background: {CURRENT.mute}; border-radius: 4px;")
        self.picture.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self.picture, 0, Qt.AlignmentFlag.AlignTop)
        prov = child["provenance"]
        self.image_key = None
        if thumbs and child["brep"]:
            self.image_key, img = thumbs.request(child["brep_hash"], child["brep"], look.finish(prov))
            if img:
                self.picture.setPixmap(QPixmap.fromImage(img))
        if not self.image_key:
            self.picture.setPixmap(crosshair_icon(15, self.devicePixelRatioF(), CURRENT.show).pixmap(15, 15))
        self.text = _words()
        color = srgb_hex(CURRENT.diff[child["kind"]])
        name = child.get("name")
        words = f"<b>{_wrap(name)}</b> · " if name else ""
        words += f'<span style="color:{color}">{_wrap(brief(child))}</span>'
        self.text.setText(words)
        layout.addWidget(self.text, 1)
        self.setToolTip("Replay " + child["text"])


class _Row(QWidget):
    """The group's purpose, its Show me pill and each of its changes."""

    def __init__(self, icon: QIcon, key: str, on_show, parent: QWidget | None = None):
        super().__init__(parent)
        self.key = key
        self.members = []
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 7, 8, 7)
        layout.setSpacing(4)
        head = QHBoxLayout()
        head.setSpacing(7)
        self.icon = QLabel()
        self.icon.setPixmap(icon.pixmap(20, 20))
        self.icon.setFixedSize(20, 20)
        head.addWidget(self.icon, 0, Qt.AlignmentFlag.AlignTop)
        self.text = _words()
        head.addWidget(self.text, 1)
        self.pill = ShowMeButton("Show me")
        self.pill.clicked.connect(lambda: on_show(self.key))
        head.addWidget(self.pill, 0, Qt.AlignmentFlag.AlignTop)
        layout.addLayout(head)
        self.description = _words()
        self.description.hide()
        layout.addWidget(self.description)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)


class DiffList(QFrame):
    """Numbered purposes and their individual parts, followed by independent Show me views.
    A click sends a group, member or view key. All changes or Esc restores the overview."""

    picked = Signal(object)  # a change's key, "view:<id>", or None: every change
    hideRequested = Signal()  # its Hide ✕ (the main agent's Show me's, which have no diff bar above the viewport)

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("diffList")
        self.setFixedWidth(LIST_WIDTH)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self.title = QLabel("", objectName="diffListTitle")
        self.title.setContentsMargins(10, 7, 10, 0)
        self.title.setWordWrap(True)
        self.title.hide()
        layout.addWidget(self.title)
        head = QHBoxLayout()
        head.setContentsMargins(10, 6, 6, 6)
        self.count = QLabel("", objectName="diffCount")
        head.addWidget(self.count)
        head.addStretch(1)
        self.all = QToolButton(text="All changes", objectName="diffAll")
        self.all.setToolTip("Every change, numbered (Esc)")
        self.all.clicked.connect(lambda: self.picked.emit(None))
        head.addWidget(self.all)
        self.hide_button = QToolButton(text="Hide ✕", objectName="diffListHide")
        self.hide_button.setToolTip("Back to the view you had (Esc)")
        self.hide_button.clicked.connect(self.hideRequested.emit)
        self.hide_button.hide()
        head.addWidget(self.hide_button)
        layout.addLayout(head)
        self.list = QListWidget(objectName="diffItems")
        self.list.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.list.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.list.currentItemChanged.connect(self._current)
        self.list.itemClicked.connect(self._clicked)
        layout.addWidget(self.list, 1)
        self.hint = QLabel("", objectName="diffHint")
        self.hint.setContentsMargins(10, 5, 10, 6)
        self.hint.setWordWrap(True)
        layout.addWidget(self.hint)
        self.thumbs = None
        self.parents = {}
        self.items: list[dict[str, Any]] = []  # the changes (taskdiff.change_items)
        self.views: list[dict[str, Any]] = []  # the agent's Show me's (a scratchpad's views)
        self.rows: list[tuple[str, QListWidgetItem, _Row]] = []  # every row that can be shown, in order
        self.focus: str | None = None
        self._quiet = False

    def set_head(self, title: str | None = None, hide: bool = False) -> None:
        """The list's own head when no diff bar is above the viewport (the main agent's Show me's): ``title`` (rich
        text) over the rows and its Hide ✕; None and False for a diff, whose bar has both."""
        self.title.setText(title or "")
        self.title.setVisible(bool(title))
        self.hide_button.setVisible(hide)

    def set_thumbnails(self, thumbs) -> None:
        self.thumbs = thumbs
        thumbs.ready.connect(self._thumbnail)

    def _thumbnail(self, key, image):
        for _, _, row in self.rows:
            for button in row.members:
                if button.image_key == key:
                    button.picture.setPixmap(QPixmap.fromImage(image))

    def set_items(self, items: list[dict[str, Any]], views: list[dict[str, Any]] | None = None) -> None:
        self.items = items
        self.views = list(views or [])
        self.focus = None
        self._quiet = True
        self.list.clear()
        self.rows = []
        ratio = self.devicePixelRatioF()
        self.parents = {}
        remaining = list(self.views)
        for it in items:
            tip = f"{it['label']} · {it['text'] or KIND_WORD.get(it['kind'], '')} ({KIND_WORD[it['kind']]})"
            self._row(it["key"], bubble_icon(it["label"], it["kind"], 20, ratio), tip)
            row = self.rows[-1][2]
            for child in it.get("children", []):
                button = _Member(child, self.thumbs, self._member)
                self.parents[button.key] = it["key"]
                row.members.append(button)
                row.layout().addWidget(button)
                # The list is already visible on a live refresh. Qt otherwise waits
                # until the next event to show new children and omits their height.
                button.show()
            for v in list(remaining):
                if v["label"] == it.get("reason"):
                    if v.get("text") and v["text"] != it.get("reason"):
                        row.description.setText(_wrap(v["text"]))
                        row.description.show()
                    self.parents["view:" + v["id"]] = it["key"]
                    remaining.remove(v)
                    break
        for v in remaining:
            self._row(f"view:{v['id']}", show_icon(20, ratio), v.get("text") or v["label"])
        self.list.setCurrentRow(-1)
        self._quiet = False
        self._texts()

    def _member(self, key):
        self.set_focus(key)
        self.picked.emit(key)

    def _row(self, key: str, icon: QIcon, tip: str) -> None:
        item = QListWidgetItem("")
        item.setData(Qt.ItemDataRole.UserRole, key)
        item.setToolTip(tip)
        row = _Row(icon, key, self._pill)
        self.list.addItem(item)
        self.list.setItemWidget(item, row)
        self.rows.append((key, item, row))

    def _pill(self, key: str) -> None:
        item = next((i for k, i, _ in self.rows if k == key), None)
        if item is not None:
            if self.list.currentItem() is item:
                self.picked.emit(key)
            else:
                self.list.setCurrentItem(item)

    def keys(self) -> list[str]:
        return [k for k, _, _ in self.rows]

    def set_focus(self, key: str | None) -> None:
        """Mark the change or view shown alone (None: every change) without emitting ``picked``."""
        self.focus = key
        key = self.parents.get(key, key)
        self._quiet = True
        item = next((i for k, i, _ in self.rows if k == key), None)
        if item is None:
            self.list.setCurrentRow(-1)
            self.list.clearSelection()
        else:
            self.list.setCurrentItem(item)
        self._quiet = False
        self._texts()
        if item is not None:
            self.list.scrollToItem(item)

    def step(self, by: int) -> None:
        """The next or previous change (↑ ↓ from the viewport)."""
        keys = self.keys()
        if not keys:
            return
        focus = self.parents.get(self.focus, self.focus)
        at = keys.index(focus) if focus in keys else -1
        at = (0 if by > 0 else len(keys) - 1) if at < 0 else max(0, min(len(keys) - 1, at + by))
        self._pill(keys[at])

    def _current(self, current: QListWidgetItem | None, _previous=None) -> None:
        if self._quiet or current is None:
            return
        key = current.data(Qt.ItemDataRole.UserRole)
        if key is not None and key != self.focus:
            self.focus = key
            self._texts()
            self.picked.emit(key)

    def _clicked(self, item: QListWidgetItem) -> None:
        key = item.data(Qt.ItemDataRole.UserRole)
        if key is not None and key != self.focus:  # a click on the opened row again keeps it
            self._current(item)

    def _texts(self) -> None:
        """Fit the entire purpose and all member details, including with the scrollbar visible."""
        n = len(self.items)
        keys = self.keys()
        focus = self.parents.get(self.focus, self.focus)
        at = keys.index(focus) if focus in keys else None
        what = "change" if not self.views or self.items else "Show me"
        total = len(keys) if not self.items else n
        if at is not None and focus in {i["key"] for i in self.items}:
            self.count.setText(f"{at + 1} of {n}")  # the changes come first
        elif at is not None:
            self.count.setText("Show me")
        else:
            self.count.setText(f"{total} {what}{'s' if total != 1 else ''}" if total else "Nothing staged yet")
        self.all.setText("All changes" if self.items else "Back")
        self.all.setVisible(at is not None)
        self.hint.setText("Esc to go back · ↑ ↓ step" if at is not None else
                          "Click a part to replay · ↑ ↓ step" if self.items else "Show me · ↑ ↓ step")
        views = {f"view:{v['id']}": v for v in self.views}
        changes = {it["key"]: it for it in self.items}
        full = max(120, self.list.width() - self.list.verticalScrollBar().sizeHint().width())
        for key, item, row in self.rows:
            opened = key == self.focus
            if key in views:
                v = views[key]
                text = f"<b>{_wrap(v['label'])}</b>"
                if opened and v.get("text"):
                    text += f'<br><span style="color:{CURRENT.mute}">{_wrap(v["text"])}</span>'
            else:
                it = changes[key]
                reason = it.get("reason") or it["text"] or KIND_WORD.get(it["kind"], "")
                if row.members and len(reason) > 68:
                    reason = reason[:65].rsplit(" ", 1)[0] + "…"
                text = _wrap(reason)
                if row.members:
                    text = f"<b>{text}</b>"
            row.text.setText(text)
            row.pill.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonIconOnly if full < 250 else
                                        Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
            row.pill.setVisible(not opened)
            row.setFixedWidth(full)
            for button in row.members:
                button.setChecked(button.key == self.focus)
                button.setFixedHeight(max(40, button.text.heightForWidth(max(40, full - 62)) + 10))
            row.layout().activate()
            tall = row.layout().heightForWidth(full)
            item.setSizeHint(QSize(full, max(tall, row.layout().minimumSize().height(), ROW_MIN) + 2))

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._texts()

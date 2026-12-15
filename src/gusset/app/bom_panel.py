"""The BOM tab, beside Components in the right dock: every line of the bill of materials grouped by who it is ordered
from (a maker for made parts, a vendor for bought ones, "No vendor" for the user's own parts, "To be decided" for
mocks), each group with its piece count, lead time and the total of the prices Gusset has.

The view comes from ``ProjectService.bom_view`` (``assembly/bom.py``): a made part's cached live quote at OSH Cut or
RMFG, a bought part's looked-up vendor price; "—" where Gusset has no number, and the total says how many lines it
leaves out ("+ N unpriced"). A quote for another quantity, or from before the part changed, is scaled and shown as
an estimate (≈, amber). Opening or refreshing the tab reads files only; Get prices (the user's click) looks up the
bought parts that have a vendor part number. A double-click selects the line's component in the view. The tab
builds its rows only while it shows (``set_on_screen``), from the last build.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from PySide6.QtCore import QModelIndex, QPersistentModelIndex, QRect, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QGuiApplication, QPainter
from PySide6.QtWidgets import (
    QAbstractItemView,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ..assembly import bom
from .theme import DISABLED, MUTE, WARN

DETAIL = Qt.ItemDataRole.UserRole + 1  # a row's second line (muted)
ROW = Qt.ItemDataRole.UserRole + 2  # the BOM line (dict) or group
COLUMNS = ("Part", "Qty", "Total")
KIND_WORDS = {"maker": "made", "vendor": "bought", "none": "your own parts", "mock": "mock parts, not decided"}
_Index = QModelIndex | QPersistentModelIndex


def what_text(r: dict[str, Any]) -> str:
    """What a line is, in a few words: process, material and stock; a part number or the order term; ..."""
    if r["kind"] == "made":
        return " · ".join(x for x in (r["process"], r["material"], r["stock"]) if x)
    if r["kind"] == "hardware":
        return f"{r['part_number']} pressed into {r['instances']}"
    if r["kind"] == "mock":
        return " · ".join(x for x in (r["order_ref"], r["stock"]) if x)
    if r.get("buy_pn"):
        return r["buy_pn"] + (f" · {r['description']}" if r.get("description") else "")
    ref = r.get("order_ref") or ""
    if ref and r.get("supplier") and ref.startswith(r["supplier"]):
        ref = "search: " + ref[len(r["supplier"]):].strip()
    return ref or r.get("description") or r.get("generator") or ""


def total_text(price: dict[str, Any] | None, included: bool = False) -> str:
    if included:
        return "in part"
    if not price:
        return "—"
    return ("≈ " if price.get("estimate") else "") + bom.money(price["total"])


class TwoLineDelegate(QStyledItemDelegate):
    """A row's text with its muted second line (``DETAIL``) under it, elided to the column."""

    def sizeHint(self, option: QStyleOptionViewItem, index: _Index) -> QSize:  # noqa: N802
        size = super().sizeHint(option, index)
        if index.data(DETAIL):
            size.setHeight(size.height() + QFontMetrics(self._small(option.font)).height() + 2)
        return size

    @staticmethod
    def _small(font: QFont) -> QFont:
        small = QFont(font)
        if font.pixelSize() > 0:
            small.setPixelSize(round(font.pixelSize() * 0.85))
        else:
            small.setPointSizeF(max(7.0, font.pointSizeF() - 1.0))
        small.setItalic(False)
        small.setBold(False)
        return small

    def paint(self, painter: QPainter, option: QStyleOptionViewItem, index: _Index) -> None:
        detail = index.data(DETAIL)
        if not detail:
            super().paint(painter, option, index)
            return
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        text, opt.text = opt.text, ""
        style = opt.widget.style() if opt.widget else QGuiApplication.style()
        style.drawControl(QStyle.ControlElement.CE_ItemViewItem, opt, painter, opt.widget)
        rect = style.subElementRect(QStyle.SubElement.SE_ItemViewItemText, opt, opt.widget).adjusted(2, 1, -2, -1)
        fm = QFontMetrics(opt.font)
        small = self._small(opt.font)
        sm = QFontMetrics(small)
        painter.save()
        painter.setFont(opt.font)
        fg = index.data(Qt.ItemDataRole.ForegroundRole)
        painter.setPen(fg.color() if fg is not None else opt.palette.text().color())
        top = QRect(rect.left(), rect.top(), rect.width(), fm.height())
        painter.drawText(top, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                         fm.elidedText(text, Qt.TextElideMode.ElideRight, rect.width()))
        painter.setFont(small)
        painter.setPen(QColor(MUTE))
        low = QRect(rect.left(), top.bottom() + 1, rect.width(), sm.height())
        painter.drawText(low, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                         sm.elidedText(detail, Qt.TextElideMode.ElideRight, rect.width()))
        painter.restore()


class BomPanel(QWidget):
    """See the module docstring."""

    instanceActivated = Signal(str)  # a line's first component instance: select it in the view
    pricesRequested = Signal()  # Get prices: the window looks the vendor part numbers up on a thread

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("bomPanel")
        self.on_screen: bool | None = None  # whether its dock tab shows (``set_on_screen``); None: when shown
        self.source: Callable[[], dict[str, Any]] | None = None
        self.dirty = False
        self.view: dict[str, Any] = bom.groups([])
        self.fetching = False

        outer = QVBoxLayout(self)
        outer.setContentsMargins(8, 8, 8, 8)
        outer.setSpacing(6)
        top = QHBoxLayout()
        top.setSpacing(6)
        self.summary = QLabel("")
        self.summary.setObjectName("bomSummary")
        self.summary.setWordWrap(True)
        top.addWidget(self.summary, 1)
        self.prices_button = QPushButton("Get prices")
        self.prices_button.setObjectName("bomGetPrices")
        self.prices_button.clicked.connect(self._get_prices)
        top.addWidget(self.prices_button, 0, Qt.AlignmentFlag.AlignTop)
        self.copy_button = QPushButton("Copy CSV")
        self.copy_button.setObjectName("bomCopy")
        self.copy_button.setToolTip("Copy the bill of materials as CSV, to paste into a spreadsheet")
        self.copy_button.clicked.connect(self.copy_csv)
        top.addWidget(self.copy_button, 0, Qt.AlignmentFlag.AlignTop)
        outer.addLayout(top)

        self.tree = QTreeWidget()
        self.tree.setObjectName("bomTree")
        self.tree.setColumnCount(len(COLUMNS))
        self.tree.setHeaderLabels(list(COLUMNS))
        self.tree.setRootIsDecorated(True)
        self.tree.setUniformRowHeights(False)
        self.tree.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.tree.setItemDelegateForColumn(0, TwoLineDelegate(self.tree))
        head = self.tree.header()
        head.setStretchLastSection(False)
        head.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        head.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        head.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        for col in (1, 2):
            self.tree.headerItem().setTextAlignment(col, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.tree.itemDoubleClicked.connect(self._activated)
        outer.addWidget(self.tree, 1)

        self.total = QLabel("")
        self.total.setObjectName("bomTotal")
        self.total.setWordWrap(True)
        outer.addWidget(self.total)
        self.set_view(self.view)

    # ------------------------------------------------------------------ data
    def set_source(self, source: Callable[[], dict[str, Any]] | None) -> None:
        """Where the view comes from (the last build); read now if the tab shows, else when it next does."""
        self.source = source
        self.dirty = True
        if self.on_screen is not False:
            self.refresh()

    def set_on_screen(self, on: bool) -> None:
        self.on_screen = on
        if on and self.dirty:
            self.refresh()

    def refresh(self) -> None:
        self.dirty = False
        self.set_view(self.source() if self.source is not None else bom.groups([]))

    def set_fetching(self, on: bool) -> None:
        self.fetching = on
        self._sync_button()

    def lines(self) -> list[dict[str, Any]]:
        return [r for g in self.view["groups"] for r in g["rows"]]

    def lookups(self) -> list[dict[str, Any]]:
        """The lines Get prices looks up: bought parts with a vendor part number."""
        return [r for r in self.lines() if r.get("buy_pn")]

    # ------------------------------------------------------------------ view
    def set_view(self, view: dict[str, Any]) -> None:
        self.view = view
        tree = self.tree
        tree.clear()
        right = Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        for g in view["groups"]:
            gi = QTreeWidgetItem([g["name"], str(g["qty"]), self._group_total(g)])
            font = QFont()
            font.setBold(True)
            for col in range(3):
                gi.setFont(col, font)
            gi.setTextAlignment(1, right)
            gi.setTextAlignment(2, right)
            lines = f"{g['lines']} line{'s' if g['lines'] != 1 else ''}"
            gi.setData(0, DETAIL, " · ".join(x for x in (KIND_WORDS.get(g["kind"], ""), lines,
                                                         f"lead time: {g['lead']}" if g["lead"] else "") if x))
            gi.setData(0, ROW, {"group": g["name"]})
            if g["estimate"]:
                gi.setForeground(2, QColor(WARN))
            elif not g["priced"]:
                gi.setForeground(2, QColor(DISABLED))
            gi.setToolTip(0, self._group_tip(g))
            gi.setToolTip(2, self._group_tip(g))
            tree.addTopLevelItem(gi)
            for r in g["rows"]:
                p = r.get("price")
                it = QTreeWidgetItem([r["name"], str(r["qty"]), total_text(p, bool(r.get("included")))])
                it.setTextAlignment(1, right)
                it.setTextAlignment(2, right)
                detail = [what_text(r)]
                if p:
                    detail.append(p["unit_text"])
                    if p.get("lead") and p["lead"] != g["lead"]:
                        detail.append(p["lead"])
                it.setData(0, DETAIL, " · ".join(x for x in detail if x) or " ")
                it.setData(0, ROW, r)
                if p is None:
                    it.setForeground(2, QColor(DISABLED))
                elif p.get("estimate"):
                    it.setForeground(2, QColor(WARN))
                if r["kind"] == "mock":
                    italic = QFont()
                    italic.setItalic(True)
                    it.setFont(0, italic)
                    it.setForeground(0, QColor(MUTE))
                tip = self._row_tip(r, g)
                for col in range(3):
                    it.setToolTip(col, tip)
                gi.addChild(it)
            gi.setExpanded(True)
        n = view["lines"]
        if not n:
            self.summary.setText("No bill of materials yet: it lists the assembly's components once the assembly builds."
                                 if not view.get("error") else f"The assembly does not build: {view['error']}")
            self.total.setText("")
        else:
            self.summary.setText(f"<b>{n} line{'s' if n != 1 else ''} · {view['qty']} pieces</b> · "
                                 f"{view['suppliers']} supplier{'s' if view['suppliers'] != 1 else ''}")
            self.total.setText(self._total_text(view))
        self._sync_button()

    def _group_total(self, g: dict[str, Any]) -> str:
        if not g["priced"]:
            return "—"
        return ("≈ " if g["estimate"] else "") + bom.money(g["total"]) + (" +" if g["unpriced"] else "")

    @staticmethod
    def _group_tip(g: dict[str, Any]) -> str:
        if not g["priced"]:
            return f"{g['name']}: no prices yet"
        text = f"{g['name']}: {bom.money(g['total'])} for {g['priced']} of {g['lines']} lines"
        if g["unpriced"]:
            text += f"; {g['unpriced']} line(s) without a price are not in it"
        if g["estimate"]:
            text += "; includes estimates (≈)"
        return text

    @staticmethod
    def _row_tip(r: dict[str, Any], g: dict[str, Any]) -> str:
        p = r.get("price")
        rows = [f"{r['name']} × {r['qty']} · {g['name']}", what_text(r)]
        if r.get("order_ref") and r["kind"] in ("bought", "hardware"):
            rows.append(f"Order: {r['order_ref']}")
        if p:
            rows.append(f"{p['unit_text']} → {total_text(p)}" + (f" ({p['packs']} packs)" if p.get("packs") else ""))
            rows.append(p["note"])
        elif r.get("included"):
            rows.append(f"{g['name']} prices the hardware it presses in with the part")
        elif r["kind"] == "made":
            rows.append("No price yet: Check live (OSH Cut, RMFG, Arthan) or Get quote in the Manufacturers tab")
        elif r["kind"] == "mock":
            rows.append("A mock part: lock it down before ordering")
        elif r.get("buy_pn"):
            rows.append("No price yet: Get prices looks it up")
        elif r["kind"] == "bought" and r.get("supplier_kind") == "vendor":
            rows.append("Ordered by search term: no part number, so no price")
        lead = (p or {}).get("lead") or g["lead"]
        if lead:
            rows.append(f"Lead time: {lead}")
        if r["kind"] != "hardware" and r.get("instances"):
            rows.append(f"Instances: {r['instances']}")
        return "\n".join(x for x in rows if x)

    @staticmethod
    def _total_text(view: dict[str, Any]) -> str:
        if not view["priced"]:
            text = "<b>Total:</b> no prices yet"
        else:
            text = f"<b>Total: {'≈ ' if view['estimate'] else ''}{bom.money(view['total'])}</b>"
            text += f" for {view['priced']} of {view['lines']} lines"
        if view["unpriced"]:
            text += f" · <span style='color:{MUTE}'>+ {view['unpriced']} without a price</span>"
        if view.get("days"):
            text += f" · longest quoted lead time {view['days']} business days"
        return text

    def _sync_button(self) -> None:
        wanted = self.lookups()
        names = sorted({r["supplier"] for r in wanted})
        b = self.prices_button
        b.setEnabled(bool(wanted) and not self.fetching)
        b.setText("Getting prices…" if self.fetching else "Get prices")
        if wanted:
            b.setToolTip(f"Look up {len(wanted)} part(s) at {', '.join(names)} by part number for their price "
                         "(a few seconds each)")
        else:
            b.setToolTip("No bought part has a vendor part number to look up; a part ordered by search term has "
                         "no price")

    # --------------------------------------------------------------- actions
    def _get_prices(self) -> None:
        if self.lookups() and not self.fetching:
            self.set_fetching(True)
            self.pricesRequested.emit()

    def _activated(self, item: QTreeWidgetItem, _column: int) -> None:
        r = item.data(0, ROW) or {}
        if r.get("kind") in ("made", "bought", "unknown", "mock") and r.get("instances"):
            self.instanceActivated.emit(r["instances"].split()[0])

    def copy_csv(self) -> None:
        QGuiApplication.clipboard().setText(bom.to_csv(self.lines()))

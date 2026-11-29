"""Model tree (with provenance tags) and the process/DFM panel."""

from __future__ import annotations

import html
from typing import Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QLabel, QTextBrowser, QTreeWidget, QTreeWidgetItem, QWidget

from .scene import TAG_COLORS, tag_group

ERROR_COLOR = "#b3261e"
MUTE = "#6b6860"


def provenance_detail(prov: dict[str, Any]) -> str:
    """One line describing where a part comes from, as the tree shows it."""
    if not prov:
        return ""
    if prov.get("kind") == "bought":
        lib = prov.get("library")
        if lib:
            order = lib.get("order_as") or {}
            hint = order.get("part_number") or order.get("search")
            text = f"library · {lib.get('size')}"
            return f"{text} · order {order.get('vendor', '')} {hint}".strip() if hint else text
        pn = prov.get("part_number")
        return f"{prov.get('vendor')} {pn}" if pn else str(prov.get("vendor"))
    process = prov.get("process")
    mat = prov.get("material", "")
    if process == "sheet_metal":
        text = f"{mat} · {prov.get('thickness')} mm"
        return text + (f" · r{prov['bend_radius']}" if prov.get("bend_radius") else "")
    if process == "machined":
        text = f"{mat} · {prov.get('axes', 3)}-axis · Ø{prov.get('min_tool_diameter')} tool"
        return text
    if process == "turned":
        return f"{mat} · Ø{prov.get('bar_diameter')} bar"
    if process == "printed":
        return f"{mat} · {prov.get('technology')} · {prov.get('layer_height')} mm layers"
    return mat


def tag_html(tag: str) -> str:
    color = TAG_COLORS[tag_group(tag)]
    return f'<span style="color:{color}; font-size:10px; font-weight:700; letter-spacing:1px">{html.escape(tag)}</span>'


class ModelTree(QTreeWidget):
    """Parts and components, each with its provenance tag and a one-line source."""

    itemActivated_ = Signal(str)  # name

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setHeaderHidden(True)
        self.setColumnCount(1)
        self.setIndentation(12)
        self.setRootIsDecorated(False)
        self.setObjectName("modelTree")
        self.parts_root = QTreeWidgetItem(["PARTS"])
        self.components_root = QTreeWidgetItem(["COMPONENTS"])
        for root in (self.parts_root, self.components_root):
            root.setFlags(Qt.ItemFlag.ItemIsEnabled)
            self.addTopLevelItem(root)
            root.setExpanded(True)
        self.rows: dict[str, QTreeWidgetItem] = {}
        self.labels: dict[str, QLabel] = {}
        self.itemSelectionChanged.connect(self._on_selection)

    def set_items(self, items: list[dict[str, Any]]) -> None:
        for root in (self.parts_root, self.components_root):
            root.takeChildren()
        self.rows.clear()
        self.labels.clear()
        for item in items:
            parent = self.parts_root if item["kind"] == "part" else self.components_root
            row = QTreeWidgetItem([""])
            row.setData(0, Qt.ItemDataRole.UserRole, item["name"])
            parent.addChild(row)
            label = QLabel(self._row_html(item))
            label.setTextFormat(Qt.TextFormat.RichText)
            label.setContentsMargins(2, 3, 2, 3)
            label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            error = item.get("error")
            row.setToolTip(0, error or provenance_detail(item.get("provenance") or {}))
            self.setItemWidget(row, 0, label)
            row.setSizeHint(0, label.sizeHint())
            self.rows[item["name"]] = row
            self.labels[item["name"]] = label
        self.parts_root.setText(0, f"PARTS  ({self.parts_root.childCount()})")
        self.components_root.setText(0, f"COMPONENTS  ({self.components_root.childCount()})")

    @staticmethod
    def _row_html(item: dict[str, Any]) -> str:
        prov = item.get("provenance") or {}
        name = html.escape(item["name"])
        tag = prov.get("tag")
        head = f"<b>{name}</b>&nbsp;&nbsp;{tag_html(tag) if tag else ''}"
        if not item.get("ok"):
            err = html.escape((item.get("error") or "error").splitlines()[0])
            if len(err) > 70:
                err = err[:67] + "…"
            return f'{head}<br><span style="color:{ERROR_COLOR}">✗ {err}</span>'
        detail = html.escape(provenance_detail(prov))
        return f'{head}<br><span style="color:{MUTE}">{detail}</span>'

    def tag_of(self, name: str) -> str:
        label = self.labels.get(name)
        return label.text() if label else ""

    def select_name(self, name: str) -> None:
        row = self.rows.get(name)
        if row is not None:
            self.blockSignals(True)
            self.setCurrentItem(row)
            self.blockSignals(False)

    def _on_selection(self) -> None:
        row = self.currentItem()
        name = row.data(0, Qt.ItemDataRole.UserRole) if row else None
        if name:
            self.itemActivated_.emit(name)


class ProcessPanel(QTextBrowser):
    """The active part's process, provenance, build status and metrics.

    The DFM rules for each process arrive in M2; this panel already shows where
    they will go.
    """

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("processPanel")
        self.setOpenExternalLinks(False)
        self.show_item(None)

    def show_item(self, item: dict[str, Any] | None) -> None:
        if item is None:
            self.setHtml(f'<p style="color:{MUTE}">Select a part to see its process and checks.</p>')
            return
        prov = item.get("provenance") or {}
        tag = prov.get("tag", "")
        rows = [f'<b style="font-size:13px">{html.escape(item["name"])}</b>&nbsp;&nbsp;{tag_html(tag) if tag else ""}'
                f'&nbsp;&nbsp;<span style="color:{MUTE}">{html.escape(provenance_detail(prov))}</span>']
        if prov.get("description"):
            rows.append(f'<span style="color:{MUTE}">{html.escape(prov["description"])}</span>')
        checks = []
        if item.get("ok"):
            checks.append(("ok", "provenance valid"))
            m = item.get("metrics") or {}
            size = " × ".join(f"{v:g}" for v in (m.get("bbox") or {}).get("size", []))
            checks.append(("ok" if m.get("valid") else "warn", "valid solid" if m.get("valid") else "shape is not a valid solid"))
            rows.append(
                f'<span style="color:{MUTE}">volume {m.get("volume", 0) / 1000:.2f} cm³ · bbox {size} mm · '
                f'{m.get("faces")} faces · {m.get("solids")} solid(s)</span>'
            )
        else:
            kind = item.get("error_kind", "")
            checks.append(("err", f"{'provenance' if kind == 'provenance' else 'build'} error: {item.get('error')}"))
            if item.get("traceback"):
                checks.append(("err", item["traceback"]))
        for warning in item.get("warnings", []):
            checks.append(("warn", warning))
        if prov.get("kind") == "made":
            checks.append(("todo", f"{tag.lower()} DFM rules arrive in M2"))
        marks = {"ok": ("✓", "#3d7a3a"), "warn": ("⚠", "#c96f1c"), "err": ("✗", ERROR_COLOR), "todo": ("·", MUTE)}
        for kind, text in checks:
            mark, color = marks[kind]
            body = html.escape(text).replace("\n", "<br>")
            rows.append(f'<span style="color:{color}">{mark}</span> {body}')
        if item.get("log"):
            rows.append(f'<pre style="color:{MUTE}">{html.escape(item["log"][-1500:])}</pre>')
        self.setHtml("<br>".join(rows))

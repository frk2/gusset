"""Model tree (with provenance tags) and the process/DFM panel."""

from __future__ import annotations

import html
from typing import Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QLabel, QTreeWidget, QTreeWidgetItem, QWidget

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
    if process == "tube":
        size = prov.get("size")
        if prov.get("profile") == "round":
            dims = f"Ø{size:g}"
        elif isinstance(size, list):
            dims = " × ".join(f"{v:g}" for v in size)
        else:
            dims = f"{size:g} sq" if size else "custom"
        wall = f" × {prov['wall']:g} wall" if prov.get("wall") else ""
        return f"{mat} · {prov.get('profile')} tube {dims}{wall}"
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
        badge = dfm_badge_html(item.get("dfm_summary"))
        if badge:
            head += f"&nbsp;&nbsp;{badge}"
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


SEVERITY_STYLE = {
    "error": ("✗", ERROR_COLOR),
    "warning": ("⚠", "#c96f1c"),
    "info": ("ℹ", "#2f6fde"),
}


def dfm_badge_html(summary: dict[str, int] | None) -> str:
    """Error / warning counts as the tree shows them, or a check mark when clean."""
    if not summary:
        return ""
    bits = []
    if summary.get("errors"):
        bits.append(f'<span style="color:{ERROR_COLOR}; font-weight:700">✗ {summary["errors"]}</span>')
    if summary.get("warnings"):
        bits.append(f'<span style="color:#c96f1c; font-weight:700">⚠ {summary["warnings"]}</span>')
    if not bits:
        bits.append('<span style="color:#3d7a3a; font-weight:700">✓ DFM</span>')
    return "&nbsp;&nbsp;".join(bits)


def process_info_line(prov: dict[str, Any], info: dict[str, Any]) -> str:
    """One line of process facts from the builder: flat size, setups, bar, orientation."""
    if not info:
        return ""
    kind = prov.get("process")
    if kind == "sheet_metal":
        w, h = info.get("flat_size", [0, 0])
        hw = info.get("hardware") or []
        text = f"flat {w:.2f} × {h:.2f} mm · {len(info.get('bends', []))} bend(s) · K {info.get('k_factor', 0):g}"
        if info.get("gauge"):
            text += f" · gauge {info['gauge']}"
        if hw:
            text += " · " + ", ".join(f"{x['quantity']}× {x['part_number']}" for x in hw)
        return text
    if kind == "tube":
        stock = info.get("stock") or "not a stock tube"
        return (f"cut length {info.get('cut_length', 0):.1f} mm · {len(info.get('bends', []))} bend(s) · "
                f"{len(info.get('features', []))} laser cut(s) · {stock}")
    if kind == "machined":
        setups = ", ".join(f"{s['name']} {s['approach']}" for s in info.get("setups", []))
        stock = " × ".join(f"{v:g}" for v in info.get("stock", []))
        return f"stock {stock} mm · setups: {setups or 'none'} · {len(info.get('tools', []))} tool(s)"
    if kind == "turned":
        return (f"Ø{info.get('max_diameter', 0):g} max × {info.get('length', 0):g} long from Ø{info.get('bar_diameter', 0):g} "
                f"bar · {len(info.get('grooves', []))} groove(s) · {len(info.get('cross_holes', []))} cross hole(s)")
    if kind == "printed":
        size = " × ".join(f"{v:g}" for v in info.get("print_size", []))
        up = ", ".join(f"{v:g}" for v in info.get("build_direction", []))
        return (f"build direction ({up}) · {size} mm on {info.get('printer', '')} · "
                f"supports {'on' if info.get('supports') else 'off'}")
    return ""


class DfmPanel(QWidget):
    """The active part's process and its DFM results, by severity.

    Clicking a result emits ``findingActivated`` with it, and the window highlights its
    faces and edges in the viewer.
    """

    findingActivated = Signal(object)  # the finding dict (with refs)

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        from PySide6.QtWidgets import QVBoxLayout

        self.setObjectName("processPanel")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 6, 10, 4)
        layout.setSpacing(4)
        self.header = QLabel()
        self.header.setObjectName("dfmHeader")
        self.header.setTextFormat(Qt.TextFormat.RichText)
        self.header.setWordWrap(True)
        self.header.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self.header)
        self.findings = QTreeWidget()
        self.findings.setObjectName("dfmFindings")
        self.findings.setColumnCount(3)
        self.findings.setHeaderLabels(["Rule", "Result", "Measured / limit"])
        self.findings.setRootIsDecorated(False)
        self.findings.setUniformRowHeights(True)
        self.findings.setAlternatingRowColors(False)
        self.findings.setColumnWidth(0, 210)
        self.findings.header().setStretchLastSection(False)
        from PySide6.QtWidgets import QHeaderView

        self.findings.header().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.findings.header().setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        self.findings.itemClicked.connect(self._on_clicked)
        self.findings.itemActivated.connect(self._on_clicked)
        layout.addWidget(self.findings, 1)
        self.item: dict[str, Any] | None = None
        self.rows: list[dict[str, Any]] = []
        self.show_item(None)

    def show_item(self, item: dict[str, Any] | None) -> None:
        self.item = item
        self.findings.clear()
        self.rows = []
        if item is None:
            self.header.setText(f'<span style="color:{MUTE}">Select a part to see its process and DFM results.</span>')
            self.findings.hide()
            return
        prov = item.get("provenance") or {}
        tag = prov.get("tag", "")
        head = (f'<b style="font-size:13px">{html.escape(item["name"])}</b>&nbsp;&nbsp;{tag_html(tag) if tag else ""}'
                f'&nbsp;&nbsp;<span style="color:{MUTE}">{html.escape(provenance_detail(prov))}</span>')
        lines = [head]
        if item.get("ok"):
            m = item.get("metrics") or {}
            size = " × ".join(f"{v:g}" for v in (m.get("bbox") or {}).get("size", []))
            facts = (f'volume {m.get("volume", 0) / 1000:.2f} cm³ · bbox {size} mm · {m.get("faces")} faces'
                     + ("" if m.get("valid") else " · <b>not a valid solid</b>"))
            info = process_info_line(prov, item.get("process_info") or {})
            lines.append(f'<span style="color:{MUTE}">{html.escape(info + " · ") if info else ""}{facts}</span>')
            summary = item.get("dfm_summary")
            if summary is not None:
                lines.append(self._summary_html(summary))
        else:
            kind = item.get("error_kind", "build")
            label = {"provenance": "provenance error", "builder": "builder error"}.get(kind, "build error")
            err = html.escape(item.get("error") or "").replace("\n", "<br>")
            lines.append(f'<span style="color:{ERROR_COLOR}">✗ {label}: {err}</span>')
            if item.get("traceback"):
                lines.append(f'<span style="color:{ERROR_COLOR}; font-family:monospace">'
                             f'{html.escape(item["traceback"]).replace(chr(10), "<br>")}</span>')
        for warning in item.get("warnings", []):
            lines.append(f'<span style="color:#c96f1c">⚠ {html.escape(warning)}</span>')
        if item.get("dfm_error"):
            lines.append(f'<span style="color:{ERROR_COLOR}">✗ {html.escape(item["dfm_error"])}</span>')
        self.header.setText("<br>".join(lines))
        findings = item.get("dfm") or []
        self.findings.setVisible(bool(item.get("ok")))
        from PySide6.QtGui import QBrush, QColor

        for f in findings:
            mark, color = SEVERITY_STYLE[f["severity"]]
            row = QTreeWidgetItem([f"{mark}  {f['rule']}", f["message"], self._measure(f)])
            row.setForeground(0, QBrush(QColor(color)))
            refs = len(f.get("refs") or [])
            row.setToolTip(1, f"{f.get('title', '')}: {f['message']}" + (f"\n{refs} face(s)/edge(s): click to show"
                                                                          if refs else ""))
            row.setData(0, Qt.ItemDataRole.UserRole, len(self.rows))
            self.findings.addTopLevelItem(row)
            self.rows.append(f)
        if item.get("ok") and prov.get("process"):
            from ..processes.rules import rules_for

            fired = {f["rule"] for f in findings}
            passed = [r.title for r in rules_for(prov["process"]) if r.id not in fired]
            if passed:
                row = QTreeWidgetItem([f"✓  {len(passed)} rules pass", ", ".join(passed), ""])
                row.setForeground(0, QBrush(QColor("#3d7a3a")))
                row.setForeground(1, QBrush(QColor(MUTE)))
                row.setToolTip(1, "\n".join(passed))
                self.findings.addTopLevelItem(row)

    @staticmethod
    def _summary_html(summary: dict[str, int]) -> str:
        e, w, i = summary.get("errors", 0), summary.get("warnings", 0), summary.get("info", 0)
        if e:
            lead = f'<b style="color:{ERROR_COLOR}">DFM: {e} error(s)</b>'
        elif w:
            lead = '<b style="color:#c96f1c">DFM: no errors</b>'
        else:
            lead = '<b style="color:#3d7a3a">DFM: clean</b>'
        return f'{lead}<span style="color:{MUTE}"> · {w} warning(s) · {i} note(s)</span>'

    @staticmethod
    def _measure(f: dict[str, Any]) -> str:
        def show(v):
            return f"{v:g}" if isinstance(v, (int, float)) else str(v)

        unit = f.get("unit", "")
        unit = f" {unit}" if unit and unit not in ("x D", "L/D") else (f" {unit}" if unit else "")
        if "measured" in f and "limit" in f:
            return f"{show(f['measured'])} / {show(f['limit'])}{unit}"
        if "measured" in f:
            return f"{show(f['measured'])}{unit}"
        return ""

    def _on_clicked(self, row: QTreeWidgetItem, _col: int = 0) -> None:
        index = row.data(0, Qt.ItemDataRole.UserRole)
        if index is None:
            return
        self.findingActivated.emit(self.rows[int(index)])

    def activate(self, index: int) -> None:
        """Programmatic click on the ``index``-th finding (tests and scripted evidence)."""
        self._on_clicked(self.findings.topLevelItem(index))

    def toPlainText(self) -> str:  # noqa: N802 - mirrors QTextBrowser for callers and tests
        rows = []
        for i in range(self.findings.topLevelItemCount()):
            it = self.findings.topLevelItem(i)
            rows.append(" | ".join(it.text(c) for c in range(3)))
        from PySide6.QtGui import QTextDocument

        doc = QTextDocument()
        doc.setHtml(self.header.text())
        return doc.toPlainText() + "\n" + "\n".join(rows)


ProcessPanel = DfmPanel

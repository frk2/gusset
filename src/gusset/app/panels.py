"""Model tree (with provenance tags) and the process/DFM panel."""

from __future__ import annotations

import html
from typing import Any

from PySide6.QtCore import QModelIndex, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QIcon, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QLabel, QStyle, QStyleOptionViewItem, QTreeWidget, QTreeWidgetItem, QWidget

from .scene import TAG_COLORS, tag_group
from .theme import ACCENT, ACCENT_HOVER, ACCENT_SOFT, ACCENT_TINT, BORDER_SOFT, DISABLED, ERROR, MUTE, OK, TEXT, WARN

ERROR_COLOR = ERROR
AMBER = WARN
MISSING_MODEL = "model not downloaded"  # git-ignored vendor CAD on a clone: Re-fetch in the Components panel


def provenance_detail(prov: dict[str, Any]) -> str:
    """One line describing where a part comes from, as the tree shows it."""
    if not prov:
        return ""
    if prov.get("kind") == "mock":
        return "undecided · " + mock_becomes_text(prov.get("becomes"))
    if prov.get("kind") == "bought":
        lib = prov.get("library")
        if lib:
            order = lib.get("order_as") or {}
            hint = order.get("part_number") or order.get("search")
            title = lib.get("size")
            try:
                from ..catalog.index import entry_for_library

                e = entry_for_library(lib)
                if e is not None:
                    choice = dict(lib.get("options") or {})
                    if "length" in (lib.get("params") or {}):
                        choice["length"] = lib["params"]["length"]
                    title = e.title({k: v for k, v in choice.items() if k in e.variable or k in e.defaults})
            except Exception:  # noqa: BLE001 - an old or unknown generator: show its size
                pass
            text = f"catalog · {title}"
            vendor = {"mcmaster": "McMaster"}.get(order.get("vendor", ""), order.get("vendor", ""))
            return f"{text} · order: {vendor} \"{hint}\"" if hint else text
        pn = prov.get("part_number")
        if prov.get("vendor") == "mcmaster":
            return f"McMaster {pn} · your download, this project only"
        if prov.get("vendor") == "own":
            return "own part · STEP"
        return f"{prov.get('vendor')} {pn} · STEP" if pn else f"{prov.get('vendor')} · STEP"
    maker = prov.get("maker_name") or prov.get("maker")
    text = _made_detail(prov)
    return f"{maker} · {text}" if maker else text


def maker_chip_html(prov: dict[str, Any], link: bool = False) -> str:
    """The maker of a made part as a chip; ``link`` makes it the "change maker" link."""
    name = prov.get("maker_name") or prov.get("maker")
    if not name:
        return ""
    body = html.escape(name)
    from . import theme

    style = (f"border:1px solid {theme.BORDER}; border-radius:8px; padding:0 5px; color:{theme.TEXT}; "
             f"text-decoration:none; background:{theme.SURFACE}")
    if link:
        return f'<a href="maker:change" style="{style}">{body} ▾</a>'
    return f'<span style="{style}">{body}</span>'


def _made_detail(prov: dict[str, Any]) -> str:
    text = _made_process_detail(prov)
    return f"{text} · from {prov['imported']}" if prov.get("imported") else text


def _made_process_detail(prov: dict[str, Any]) -> str:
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


def mock_becomes_text(becomes: str | None) -> str:
    """What a mock part becomes when it is locked down, as the tree and panel say it."""
    from ..assembly.bom import PROCESS_NAMES

    if becomes in (None, "either"):
        return "bought or made"
    if becomes == "bought":
        return "becomes bought"
    return f"becomes {PROCESS_NAMES.get(becomes, becomes)}"


def mock_chip_html() -> str:
    """A mock's "Undecided ▾" chip: the process panel's link to Lock down."""
    from . import theme

    style = (f"border:1px dashed {TAG_COLORS['MOCK']}; border-radius:8px; padding:0 5px; "
             f"color:{TAG_COLORS['MOCK']}; text-decoration:none; background:{theme.SURFACE}")
    return f'<a href="mock:lock" style="{style}">Undecided ▾</a>'


def tag_html(tag: str) -> str:
    color = TAG_COLORS[tag_group(tag)]
    return f'<span style="color:{color}; font-size:10px; font-weight:700; letter-spacing:1px">{html.escape(tag)}</span>'


JOINT_LABELS = {"rigid": "RIGID", "revolute": "REVOLUTE", "linear": "LINEAR", "cylindrical": "CYLINDRICAL",
                "ball": "BALL"}


def joint_value_text(j: dict[str, Any]) -> str:
    v = j.get("values") or {}
    t = j.get("type")
    if j.get("fasten"):
        return "fastened"
    if t == "revolute":
        return f"{v.get('angle', 0):g}°"
    if t == "linear":
        return f"{v.get('position', 0):g} mm"
    if t == "cylindrical":
        return f"{v.get('angle', 0):g}°, {v.get('position', 0):g} mm"
    if t == "ball":
        return f"({v.get('rx', 0):g}°, {v.get('ry', 0):g}°, {v.get('rz', 0):g}°)"
    return "fixed"


def joint_sides_text(j: dict[str, Any]) -> str:
    a, b = j.get("a") or {}, j.get("b") or {}
    return f"{a.get('instance') or a.get('label', '?')} ↔ {b.get('instance') or b.get('label', '?')}"


_SECTION_ICON_SIZE = 24
_SECTION_GLYPHS = {
    "ASSEMBLY": "M4 8l8-4 8 4-8 4z M4 12l8 4 8-4 M4 16l8 4 8-4",
    "JOINTS": "M10 10l4 4 M11 8a3 3 0 1 1-6 0 3 3 0 0 1 6 0z M19 16a3 3 0 1 1-6 0 3 3 0 0 1 6 0z",
    "PARTS": "M12 4l7 4v8l-7 4-7-4V8z M5 8l7 4 7-4 M12 12v8",
    "COMPONENTS": "M5 5h5v5H5z M14 5h5v5h-5z M5 14h5v5H5z M14 14h5v5h-5z",
    "NOT IN ASSEMBLY": "M10 5H6a1 1 0 0 0-1 1v12a1 1 0 0 0 1 1h12a1 1 0 0 0 1-1v-4 M11 13l8-8 M14 5h5v5",
    "HISTORY": "M5 5v5h5 M5 10a7 7 0 1 1 1 7 M12 8v4l3 2",
}


def _section_icon(glyph: str) -> QIcon:
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24">'
           f'<rect x="1" y="1" width="22" height="22" rx="5" fill="{ACCENT_SOFT}"/>'
           f'<path d="{glyph}" fill="none" stroke="{ACCENT_HOVER}" stroke-width="1.65" '
           f'stroke-linecap="round" stroke-linejoin="round"/></svg>')
    # Render a high-DPI pixmap so the native tree can size and position the icon.
    pixmap = QPixmap(_SECTION_ICON_SIZE * 2, _SECTION_ICON_SIZE * 2)
    pixmap.fill(Qt.GlobalColor.transparent)
    renderer = QSvgRenderer(svg.encode())
    with QPainter(pixmap) as painter:
        renderer.render(painter)
    pixmap.setDevicePixelRatio(2)
    return QIcon(pixmap)


class ModelTree(QTreeWidget):
    """The assembly's component instances and joints, then the parts and components they come
    from, each with its provenance tag and a one-line source."""

    itemActivated_ = Signal(str)  # part or component name
    instanceActivated = Signal(str)  # instance name
    jointActivated = Signal(str)  # joint name
    historyActivated = Signal(int)  # history step id

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setHeaderHidden(True)
        self.setColumnCount(1)
        self.setIndentation(12)
        self.setIconSize(QSize(_SECTION_ICON_SIZE, _SECTION_ICON_SIZE))
        self.setMouseTracking(True)
        self.setObjectName("modelTree")
        self.assembly_root = QTreeWidgetItem(["ASSEMBLY"])
        self.joints_root = QTreeWidgetItem(["JOINTS"])
        self.parts_root = QTreeWidgetItem(["PARTS"])
        self.components_root = QTreeWidgetItem(["COMPONENTS"])
        self.loose_root = QTreeWidgetItem(["NOT IN ASSEMBLY"])
        self.history_root = QTreeWidgetItem(["HISTORY"])
        heading = QFont(self.font())
        heading.setPixelSize(12)
        heading.setBold(True)
        heading.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, 0.7)
        for root in (self.assembly_root, self.joints_root, self.parts_root, self.components_root, self.loose_root,
                     self.history_root):
            root.setFlags(Qt.ItemFlag.ItemIsEnabled)
            root.setFont(0, heading)
            root.setIcon(0, _section_icon(_SECTION_GLYPHS[root.text(0)]))
            root.setSizeHint(0, QSize(0, 44))
            self.addTopLevelItem(root)
            root.setExpanded(True)
        self.assembly_root.setHidden(True)
        self.joints_root.setHidden(True)
        self.loose_root.setHidden(True)
        self.history_root.setHidden(True)
        self.loose: set[str] = set()
        self.history_rows: dict[int, QTreeWidgetItem] = {}
        self.history_labels: dict[int, QLabel] = {}
        self.rows: dict[str, QTreeWidgetItem] = {}
        self.labels: dict[str, QLabel] = {}
        self.instance_rows: dict[str, QTreeWidgetItem] = {}
        self.joint_rows: dict[str, QTreeWidgetItem] = {}
        self.row_labels: dict[int, QLabel] = {}
        self.itemSelectionChanged.connect(self._on_selection)

    def drawRow(self, painter: QPainter, option: QStyleOptionViewItem, index: QModelIndex) -> None:
        # Paint across the viewport, including the branch gutter. The rich-text labels
        # sit over this paint and stay transparent so both lines share the same highlight.
        rect = option.rect
        state = QStyle.StateFlag
        if not index.parent().isValid():
            band = rect.adjusted(0, 5, 0, -5)
            painter.fillRect(band, QColor(ACCENT_TINT))
            painter.fillRect(band.x(), band.bottom(), band.width(), 1, QColor(BORDER_SOFT))
        elif self.selectionModel().isSelected(index):
            painter.fillRect(rect, QColor(ACCENT_SOFT))
            painter.fillRect(rect.x(), rect.y(), 3, rect.height(), QColor(ACCENT))
        elif option.state & state.State_MouseOver:
            painter.fillRect(rect, QColor(ACCENT_TINT))
        super().drawRow(painter, option, index)

    def _add_row(self, parent: QTreeWidgetItem, name: str, kind: str, html_text: str, tip: str) -> QTreeWidgetItem:
        row = QTreeWidgetItem([""])
        row.setData(0, Qt.ItemDataRole.UserRole, name)
        row.setData(0, Qt.ItemDataRole.UserRole + 1, kind)
        parent.addChild(row)
        label = QLabel(html_text)
        label.setTextFormat(Qt.TextFormat.RichText)
        label.setContentsMargins(4, 3, 4, 3)
        label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        row.setToolTip(0, tip)
        self.setItemWidget(row, 0, label)
        row.setSizeHint(0, label.sizeHint())
        return row

    def set_assembly(self, asm: dict[str, Any] | None) -> None:
        """Component instances (tag, source, grounded / floating) and joints (type, A ↔ B, value)."""
        for root in (self.assembly_root, self.joints_root):
            root.takeChildren()
        self.instance_rows.clear()
        self.joint_rows.clear()
        self.instance_labels: dict[str, QLabel] = {}
        self.joint_labels: dict[str, QLabel] = {}
        has = bool(asm)
        self.assembly_root.setHidden(not has)
        self.joints_root.setHidden(not has)
        if not asm:
            return
        if not asm.get("ok"):
            err = html.escape((asm.get("error") or "assembly.py failed").splitlines()[0])
            self._add_row(self.assembly_root, "", "error", f'<span style="color:{ERROR_COLOR}">✗ {err}</span>',
                          asm.get("error") or "")
            self.assembly_root.setText(0, "ASSEMBLY  (error)")
            self.joints_root.setText(0, "JOINTS")
            return
        for inst in asm["instances"]:
            prov = inst.get("provenance") or {}
            tag = inst.get("tag") or prov.get("tag", "")
            mark = ""
            if inst.get("ground"):
                mark = f'&nbsp;&nbsp;<span style="color:{OK}">⏚ grounded</span>'
            elif inst.get("floating"):
                mark = f'&nbsp;&nbsp;<span style="color:{WARN}; font-weight:700">⚠ floating</span>'
            head = f"<b>{html.escape(inst['name'])}</b>&nbsp;&nbsp;{tag_html(tag) if tag else ''}{mark}"
            detail = html.escape(inst["source"] + (" · " + provenance_detail(prov) if prov else ""))
            if inst.get("missing_model"):
                detail = (f'<span style="color:{AMBER}">⚠ {MISSING_MODEL} · Re-fetch in Components · '
                          f'{html.escape(inst["source"])}</span>')
            elif not inst.get("ok"):
                detail = f'<span style="color:{ERROR_COLOR}">✗ {html.escape(inst["source"])} does not build</span>'
            else:
                detail = f'<span style="color:{MUTE}">{detail}</span>'
            row = self._add_row(self.assembly_root, inst["name"], "instance", f"{head}<br>{detail}",
                                f"instance of {inst['source']}" + (f", placed by {inst['placed_by']}"
                                                                    if inst.get("placed_by") else ""))
            self.instance_rows[inst["name"]] = row
            self.instance_labels[inst["name"]] = self.itemWidget(row, 0)
        for j in asm["joints"]:
            kind = "FASTEN" if j.get("fasten") else JOINT_LABELS.get(j["type"], j["type"].upper())
            join, join_error = j.get("join"), j.get("join_error")
            if j["type"] == "rigid" and not j.get("fasten"):
                kind += f" · {join['kind'].upper()}" if join else " · NOT HELD" if join_error else ""
            color = ERROR_COLOR if join_error else ACCENT if j.get("dof") else MUTE
            head = (f'<b>{html.escape(j["name"])}</b>&nbsp;&nbsp;<span style="color:{color}; font-size:10px; '
                    f'font-weight:700; letter-spacing:1px">{kind}</span>')
            if j.get("dof"):
                head += f'&nbsp;<span style="color:{MUTE}; font-size:10px">{j["dof"]} DOF</span>'
            status = j.get("status")
            if status == "error" or j.get("error"):
                tail = f'<span style="color:{ERROR_COLOR}">✗ {html.escape((j.get("error") or "error")[:60])}</span>'
            elif join_error:
                tail = f'<span style="color:{ERROR_COLOR}">✗ {html.escape(join_error[:90])}</span>'
            else:
                note = {"loop": " · ✗ loop mismatch", "loop_ok": " · closes a loop", "unreached": " · not grounded"}
                tail = (f'<span style="color:{MUTE}">{html.escape(joint_sides_text(j))} · '
                        f'{html.escape(joint_value_text(j))}{note.get(status, "")}</span>')
            tip = f"{j['a'].get('label')} ↔ {j['b'].get('label')}"
            if j.get("join_label"):
                tip += f"\n{j['join_label']}"
            if join_error:
                tip += f"\n✗ {join_error}"
            row = self._add_row(self.joints_root, j["name"], "joint", f"{head}<br>{tail}", tip)
            self.joint_rows[j["name"]] = row
            self.joint_labels[j["name"]] = self.itemWidget(row, 0)
        mocks = sum(1 for i in asm["instances"] if (i.get("provenance") or {}).get("kind") == "mock")
        self.assembly_root.setText(0, f"ASSEMBLY  ({len(asm['instances'])} · {asm['dof']['total']} DOF"
                                      + (f" · {mocks} mock" if mocks else "") + ")")
        self.joints_root.setText(0, f"JOINTS  ({len(asm['joints'])})")

    def instance_text(self, name: str) -> str:
        label = getattr(self, "instance_labels", {}).get(name)
        return label.text() if label else ""

    def joint_text(self, name: str) -> str:
        label = getattr(self, "joint_labels", {}).get(name)
        return label.text() if label else ""

    def set_items(self, items: list[dict[str, Any]], loose: set[str] | None = None) -> None:
        """The parts and components; ``loose`` ones (not instanced in the assembly) go in the
        "Not in assembly" group, so they stay one click away without cluttering the assembly."""
        self.loose = set(loose or ())
        for root in (self.parts_root, self.components_root, self.loose_root):
            root.takeChildren()
        self.rows.clear()
        self.labels.clear()
        for item in items:
            parent = self.parts_root if item["kind"] == "part" else self.components_root
            if item["name"] in self.loose:
                parent = self.loose_root
            error = item.get("error")
            row = self._add_row(parent, item["name"], "part", self._row_html(item),
                                error or provenance_detail(item.get("provenance") or {}))
            self.rows[item["name"]] = row
            self.labels[item["name"]] = self.itemWidget(row, 0)
        self.parts_root.setText(0, f"PARTS  ({self.parts_root.childCount()})")
        self.components_root.setText(0, f"COMPONENTS  ({self.components_root.childCount()})")
        self.loose_root.setText(0, f"NOT IN ASSEMBLY  ({self.loose_root.childCount()})")
        self.loose_root.setHidden(not self.loose_root.childCount())

    def set_history(self, summary: dict[str, Any] | None) -> None:
        """History steps, newest first; undone ones (redo-able) are greyed."""
        self.history_root.takeChildren()
        self.history_rows.clear()
        self.history_labels.clear()
        steps = (summary or {}).get("steps") or []
        self.history_root.setHidden(not steps)
        for st in steps[:12]:
            mark = "⎌" if st["applied"] else "↷"
            color = TEXT if st["applied"] else DISABLED
            files = ", ".join(st["files"][:3]) + (" …" if len(st["files"]) > 3 else "")
            text = (f'<span style="color:{color}">{mark} <b>{st["id"]}</b> · {html.escape(st["title"])}</span><br>'
                    f'<span style="color:{MUTE}; font-size:10px">{html.escape(files)}'
                    f'{"" if st["applied"] else " · undone (Ctrl+Shift+Z redoes)"}</span>')
            row = self._add_row(self.history_root, str(st["id"]), "history", text,
                                f"{st['title']}\n{st.get('when', '')}\n" + "\n".join(st["files"]))
            self.history_rows[st["id"]] = row
            self.history_labels[st["id"]] = self.itemWidget(row, 0)
        n = (summary or {}).get("count", 0)
        self.history_root.setText(0, f"HISTORY  ({n} step{'s' if n != 1 else ''})")

    def history_text(self) -> str:
        from PySide6.QtGui import QTextDocument

        out = []
        for _id, label in self.history_labels.items():
            d = QTextDocument()
            d.setHtml(label.text())
            out.append(d.toPlainText())
        return "\n".join(out)

    @staticmethod
    def _row_html(item: dict[str, Any]) -> str:
        prov = item.get("provenance") or {}
        name = html.escape(item["name"])
        tag = prov.get("tag")
        head = f"<b>{name}</b>&nbsp;&nbsp;{tag_html(tag) if tag else ''}"
        if item.get("missing_model"):
            pn = prov.get("part_number") or ""
            return (f'{head}<br><span style="color:{AMBER}">⚠ {MISSING_MODEL}'
                    f'{" · " + html.escape(pn) if pn else ""} · Re-fetch in Components</span>')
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
        row = self.instance_rows.get(name) or self.rows.get(name)
        if row is not None:
            self.blockSignals(True)
            self.setCurrentItem(row)
            self.blockSignals(False)

    def _on_selection(self) -> None:
        row = self.currentItem()
        name = row.data(0, Qt.ItemDataRole.UserRole) if row else None
        kind = row.data(0, Qt.ItemDataRole.UserRole + 1) if row else None
        if not name:
            return
        if kind == "instance":
            self.instanceActivated.emit(name)
        elif kind == "joint":
            self.jointActivated.emit(name)
        elif kind == "history":
            self.historyActivated.emit(int(name))
        else:
            self.itemActivated_.emit(name)


SEVERITY_STYLE = {
    "error": ("✗", ERROR_COLOR),
    "warning": ("⚠", WARN),
    "info": ("ℹ", ACCENT),
}


def dfm_badge_html(summary: dict[str, int] | None) -> str:
    """Error / warning counts as the tree shows them, or a check mark when clean."""
    if not summary:
        return ""
    bits = []
    if summary.get("errors"):
        bits.append(f'<span style="color:{ERROR_COLOR}; font-weight:700">✗ {summary["errors"]}</span>')
    if summary.get("warnings"):
        bits.append(f'<span style="color:{WARN}; font-weight:700">⚠ {summary["warnings"]}</span>')
    if not bits:
        bits.append(f'<span style="color:{OK}; font-weight:700">✓ DFM</span>')
    return "&nbsp;&nbsp;".join(bits)


def process_info_line(prov: dict[str, Any], info: dict[str, Any]) -> str:
    """One line of process facts from the builder: flat size, setups, bar, orientation; for a part
    imported from STEP, what DFM could not check on the file."""
    text = _process_facts(prov, info)
    imp = (info or {}).get("imported") or {}
    if imp.get("not_checked_titles"):
        text += f" · not checked on the file: {', '.join(imp['not_checked_titles']).lower()}"
    return text


def _process_facts(prov: dict[str, Any], info: dict[str, Any]) -> str:
    if not info:
        return ""
    kind = prov.get("process")
    if kind == "sheet_metal":
        hw = info.get("hardware") or []
        if info.get("flat_size"):
            w, h = info["flat_size"]
            text = f"flat {w:.2f} × {h:.2f} mm · {len(info.get('bends', []))} bend(s) · K {info.get('k_factor', 0):g}"
        else:  # an imported bent part: the maker unfolds it
            text = f"{len(info.get('bends', []))} bend(s) found in the file, unfolded by the maker"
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
    makerChangeRequested = Signal(str)  # the part whose maker the user wants to change
    mockLockRequested = Signal(str)  # a mock part to lock down (to a bought component or a made part)
    mockReviseRequested = Signal(str)  # a mock part to ask the agent to change
    stockRefreshRequested = Signal(str)  # a maker whose stock is not downloaded: Refresh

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
        self.header.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse
                                            | Qt.TextInteractionFlag.LinksAccessibleByMouse)
        self.header.setOpenExternalLinks(False)
        self.header.linkActivated.connect(self._on_link)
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
        self.stock_notes: dict[str, str] = {}  # part -> a maker stock change it rebuilt with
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
        made = prov.get("kind") == "made" and prov.get("maker")
        mock = prov.get("kind") == "mock"
        detail = _made_detail(prov) if made else provenance_detail(prov)
        chip = f"&nbsp;&nbsp;{maker_chip_html(prov, link=item.get('kind') == 'part')}" if made else ""
        if mock:
            detail = mock_becomes_text(prov.get("becomes")) + (f" · {prov['mass']:g} kg" if prov.get("mass") else "")
            chip = f"&nbsp;&nbsp;{mock_chip_html()}" if item.get("ok") else ""
        head = (f'<b style="font-size:13px">{html.escape(item["name"])}</b>&nbsp;&nbsp;{tag_html(tag) if tag else ""}'
                f'{chip}&nbsp;&nbsp;<span style="color:{MUTE}">{html.escape(detail)}</span>')
        lines = [head]
        if mock and prov.get("description"):
            lines.append(f'<span style="color:{MUTE}">{html.escape(prov["description"])}</span>')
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
        elif item.get("missing_model"):
            lines.append(f'<span style="color:{AMBER}">⚠ {MISSING_MODEL}: {html.escape(item.get("error") or "")}</span>')
        else:
            kind = item.get("error_kind", "build")
            label = {"provenance": "provenance error", "builder": "builder error",
                     "mock": "mock part error"}.get(kind, "build error")
            err = html.escape(item.get("error") or "").replace("\n", "<br>")
            lines.append(f'<span style="color:{ERROR_COLOR}">✗ {label}: {err}</span>')
            if item.get("traceback"):
                lines.append(f'<span style="color:{ERROR_COLOR}; font-family:monospace">'
                             f'{html.escape(item["traceback"]).replace(chr(10), "<br>")}</span>')
        if mock and item.get("ok"):
            attach = ", ".join(item.get("frames") or {})
            lines.append(f'<span style="color:{MUTE}">attach points: {html.escape(attach)}</span>&nbsp;&nbsp;'
                         '<a href="mock:lock">Lock down…</a>&nbsp;&nbsp;<a href="mock:revise">Ask agent to revise</a>')
        for warning in item.get("warnings", []):
            lines.append(f'<span style="color:{WARN}">⚠ {html.escape(warning)}</span>')
        if item.get("dfm_error"):
            lines.append(f'<span style="color:{ERROR_COLOR}">✗ {html.escape(item["dfm_error"])}</span>')
        if self.stock_notes.get(item["name"]):
            lines.append(f'<span style="color:{WARN}">⚠ stock changed: {html.escape(self.stock_notes[item["name"]])}'
                         '</span>')
        findings = item.get("dfm") or []
        for action in dict.fromkeys(f["action"] for f in findings if f.get("action")):
            if action.startswith("refresh_stock:"):
                maker = action.split(":", 1)[1]
                name = prov.get("maker_name") if prov.get("maker") == maker else maker
                lines.append(f'<span style="color:{AMBER}">⚠ {html.escape(name or maker)}: catalog not downloaded'
                             f'</span>&nbsp;&nbsp;<a href="stock:refresh:{html.escape(maker)}">Refresh</a>')
        self.header.setText("<br>".join(lines))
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
            skipped = set(((item.get("process_info") or {}).get("imported") or {}).get("not_checked") or ())
            passed = [r.title for r in rules_for(prov["process"]) if r.id not in fired and r.id not in skipped]
            if skipped:
                titles = [r.title for r in rules_for(prov["process"]) if r.id in skipped]
                row = QTreeWidgetItem([f"–  {len(titles)} not checked", ", ".join(titles) + " (they need the "
                                       "part's operations; an imported file has none)", ""])
                row.setForeground(0, QBrush(QColor(MUTE)))
                row.setForeground(1, QBrush(QColor(MUTE)))
                row.setToolTip(1, "\n".join(titles))
                self.findings.addTopLevelItem(row)
            if passed:
                row = QTreeWidgetItem([f"✓  {len(passed)} rules pass", ", ".join(passed), ""])
                row.setForeground(0, QBrush(QColor(OK)))
                row.setForeground(1, QBrush(QColor(MUTE)))
                row.setToolTip(1, "\n".join(passed))
                self.findings.addTopLevelItem(row)

    @staticmethod
    def _summary_html(summary: dict[str, int]) -> str:
        e, w, i = summary.get("errors", 0), summary.get("warnings", 0), summary.get("info", 0)
        if e:
            lead = f'<b style="color:{ERROR_COLOR}">DFM: {e} error(s)</b>'
        elif w:
            lead = f'<b style="color:{WARN}">DFM: no errors</b>'
        else:
            lead = f'<b style="color:{OK}">DFM: clean</b>'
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

    def _on_link(self, href: str) -> None:
        if href == "maker:change" and self.item is not None:
            self.makerChangeRequested.emit(self.item["name"])
        elif href == "mock:lock" and self.item is not None:
            self.mockLockRequested.emit(self.item["name"])
        elif href == "mock:revise" and self.item is not None:
            self.mockReviseRequested.emit(self.item["name"])
        elif href.startswith("stock:refresh:"):
            self.stockRefreshRequested.emit(href.split(":", 2)[2])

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

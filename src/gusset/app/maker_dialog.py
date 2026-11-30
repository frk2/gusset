"""Choosing a part's manufacturer, and Settings → Manufacturers.

``MakerDialog`` (the maker chip's "Change…" in the process panel) ranks every maker for the part:
it builds the part at each one in staging (``ProjectService.compare_makers``) and shows a row per
maker with its stock, tooling, DFM there, how a price is had and its lead time; "Use <maker>"
rewrites the part's ``made(by=...)`` as one undoable step (``set_maker``).

``ManufacturerSettingsDialog`` lists the makers (what they make, where their data comes from), each
maker's stock (Stock: source, last updated, state, a Refresh per maker and Refresh all, the age after which
stock is refreshed on start) and edits the Homegrown shop: the user's machines from the templates in ``data/machines.toml``.
"""

from __future__ import annotations

import html
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtGui import QBrush, QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from . import theme
from .panels import AMBER, ERROR_COLOR, MUTE

OK_COLOR = theme.OK
VERDICT = {"ok": ("makes it", OK_COLOR), "check": ("check notes", AMBER), "no": ("cannot", ERROR_COLOR)}
QUOTE = {"live": "live quote (API)", "upload": "quote on its site", "none": "—"}


def _n(v: Any) -> str:
    return f"{round(float(v), 2):g}"


def _tooling_text(row: dict[str, Any]) -> str:
    t = row.get("tooling") or {}
    bits = []
    if "radius" in t:
        bits.append(f"r {_n(t['radius'])}")
    if t.get("k"):
        bits.append(f"K {_n(t['k'])}")
    if "min_flange" in t:
        bits.append(f"flange ≥ {_n(t['min_flange'])}")
    if "hole_to_bend" in t:
        bits.append(f"hole↔bend ≥ {_n(t['hole_to_bend'])}")
    if t.get("bend_radii"):
        bits.append("bends R" + ", R".join(_n(r) for r in t["bend_radii"]))
    if row.get("machines"):
        bits.append(", ".join(row["machines"]))
    if row.get("envelope"):
        bits.append("≤ " + " × ".join(f"{v:g}" for v in row["envelope"]))
    if row.get("build_volume"):
        bits.append("bed " + " × ".join(f"{v:g}" for v in row["build_volume"]))
    return " · ".join(bits)


def _dfm_text(row: dict[str, Any]) -> tuple[str, str]:
    d = row.get("dfm")
    if d is None:
        return ("", MUTE)
    if "error" in d:
        return ("does not build", ERROR_COLOR)
    if d.get("errors"):
        return (f"{d['errors']} error(s)", ERROR_COLOR)
    if d.get("warnings"):
        return (f"{d['warnings']} warning(s)", AMBER)
    return ("clean", OK_COLOR)


class MakerDialog(QDialog):
    """Rank the makers for one part and switch its maker (see the module docstring)."""

    COLUMNS = ("Maker", "Verdict", "DFM there", "Stock", "Its tooling / machines", "Notes", "Price", "Lead time")

    def __init__(self, controller, part: str, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("makerDialog")
        self.controller = controller
        self.part = part
        self.rows: list[dict[str, Any]] = []
        self.setWindowTitle(f"Manufacturer for {part}")
        self.resize(1080, 420)
        lay = QVBoxLayout(self)
        self.head = QLabel(f"Comparing makers for <b>{html.escape(part)}</b>: building it at each one…")
        self.head.setObjectName("makerDialogHead")
        self.head.setWordWrap(True)
        lay.addWidget(self.head)
        self.table = QTableWidget(0, len(self.COLUMNS))
        self.table.setObjectName("makerTable")
        self.table.setHorizontalHeaderLabels(self.COLUMNS)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        self.table.setWordWrap(False)
        self.table.setTextElideMode(Qt.TextElideMode.ElideRight)
        hdr = self.table.horizontalHeader()
        for i in range(5):
            hdr.setSectionResizeMode(i, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(5, QHeaderView.ResizeMode.Stretch)  # notes wrap
        for i, width in ((6, 150), (7, 170)):
            hdr.setSectionResizeMode(i, QHeaderView.ResizeMode.Interactive)
            self.table.setColumnWidth(i, width)
        self.table.itemSelectionChanged.connect(self._selected)
        lay.addWidget(self.table, 1)
        self.note = QLabel("")
        self.note.setObjectName("makerDialogNote")
        self.note.setWordWrap(True)
        self.note.setStyleSheet(f"color:{MUTE}")
        lay.addWidget(self.note)
        buttons = QHBoxLayout()
        buttons.addStretch(1)
        self.cancel = QPushButton("Cancel")
        self.cancel.clicked.connect(self.reject)
        self.use = QPushButton("Use…")
        self.use.setObjectName("makerUse")
        self.use.setDefault(True)
        self.use.setEnabled(False)
        self.use.clicked.connect(self._use)
        buttons.addWidget(self.cancel)
        buttons.addWidget(self.use)
        lay.addLayout(buttons)

    def start(self) -> None:
        service = self.controller.service
        if service is None:
            return
        self.controller.run_async(service.compare_makers, self.part, busy="Comparing makers…", on_done=self.show_rows)

    def show_rows(self, out: dict[str, Any]) -> None:
        self.rows = list(out.get("makers", []))
        ship = out.get("ship_to")
        self.head.setText(f"<b>{html.escape(self.part)}</b> · {html.escape(str(out.get('process', '')).replace('_', ' '))}"
                          f" · {html.escape(str(out.get('material', '')))}"
                          + (f" · ships to {html.escape(ship)}" if ship else "")
                          + f"<br><span style='color:{MUTE}'>Each maker's stock and tooling define the part: the "
                            "DFM column is the part built at that maker (nothing in parts/ changes until you "
                            "choose one).</span>")
        self.table.setRowCount(len(self.rows))
        current_row = 0
        for i, r in enumerate(self.rows):
            verdict, vcolor = VERDICT.get(r["verdict"], (r["verdict"], MUTE))
            dfm, dcolor = _dfm_text(r)
            name = r["name"] + ("  (current)" if r.get("current") else "")
            if r.get("current"):
                current_row = i
            stock = r.get("stock") or ""
            bits = list(r.get("notes") or ([r["reason"]] if r.get("reason") else []))
            for f in (r.get("dfm") or {}).get("findings", [])[:2]:
                if not ("not downloaded" in f and any("not downloaded" in b for b in bits)):
                    bits.append(f.split(": ", 1)[-1])
            notes = "; ".join(bits)
            cells = (name, verdict, dfm, stock, _tooling_text(r), notes,
                     QUOTE.get(r.get("quote", ""), r.get("quote", "")), r.get("lead_time", ""))
            for c, text in enumerate(cells):
                it = QTableWidgetItem(text)
                it.setToolTip(text)
                if c in (1, 2):
                    it.setForeground(QBrush(QColor(vcolor if c == 1 else dcolor)))
                self.table.setItem(i, c, it)
        if self.rows:
            self.table.selectRow(current_row)
        self.note.setText("Makes it · check: makes it, read the notes · cannot: not without changes. Prices: OSH Cut "
                          "and RMFG have quoting APIs (live prices come in the next release); the others quote on "
                          "their own site. Hover a cell for its full text.")

    def _selected(self) -> None:
        r = self.selected()
        if r is None:
            self.use.setEnabled(False)
            self.use.setText("Use…")
            return
        self.use.setText(f"Use {r['name']}")
        self.use.setEnabled(not r.get("current") and "does not make" not in (r.get("reason") or ""))

    def selected(self) -> dict[str, Any] | None:
        rows = self.table.selectionModel().selectedRows() if self.table.selectionModel() else []
        return self.rows[rows[0].row()] if rows else None

    def _use(self) -> None:
        r = self.selected()
        service = self.controller.service
        if r is None or service is None:
            return
        self.controller.run_async(service.set_maker, self.part, r["maker"], busy=f"Switching to {r['name']}…")
        self.accept()


class ShopPage(QWidget):
    """The Homegrown shop: the user's machines (template + name), saved to <config>/homegrown.toml."""

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        from ..makers.homegrown import load_shop, shop_path
        from ..processes import data

        self.templates = data.machine_templates()
        lay = QVBoxLayout(self)
        try:
            path = shop_path()
            doc = {}
            if path.is_file():
                import tomllib

                doc = tomllib.loads(path.read_text(encoding="utf-8"))
            self.entries = [dict(e) for e in doc.get("machine", [])]
            load_shop(path)
            err = ""
        except Exception as exc:  # noqa: BLE001 - an invalid shop file is shown, not fatal
            self.entries, err = [], str(exc)
        intro = QLabel("<b>Homegrown</b> · your own machines. Gusset checks Homegrown parts against them "
                       "(mill travel and axes, lathe swing and length, printer volume, brake width)."
                       f"<br><span style='color:{MUTE}'>Saved for every project in {html.escape(str(shop_path()))}. "
                       "A project's gusset.toml may carry its own [[homegrown.machine]] list instead.</span>"
                       + (f"<br><span style='color:{ERROR_COLOR}'>{html.escape(err)}</span>" if err else ""))
        intro.setWordWrap(True)
        lay.addWidget(intro)
        self.table = QTableWidget(0, 3)
        self.table.setObjectName("shopTable")
        self.table.setHorizontalHeaderLabels(("Name", "Machine", "Specification"))
        self.table.verticalHeader().setVisible(False)
        for col in (0, 1):
            self.table.horizontalHeader().setSectionResizeMode(col, QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        lay.addWidget(self.table, 1)
        row = QHBoxLayout()
        self.template = QComboBox()
        self.template.setObjectName("shopTemplate")
        for tid, t in self.templates.items():
            self.template.addItem(f"{t.get('name', tid)} ({t['kind']})", tid)
        self.name = QLineEdit()
        self.name.setPlaceholderText("name (optional)")
        add = QPushButton("Add machine")
        add.setObjectName("shopAdd")
        add.clicked.connect(self.add_machine)
        remove = QPushButton("Remove")
        remove.clicked.connect(self.remove_selected)
        row.addWidget(self.template, 2)
        row.addWidget(self.name, 1)
        row.addWidget(add)
        row.addWidget(remove)
        lay.addLayout(row)
        self.refresh()

    @staticmethod
    def spec(m: dict[str, Any]) -> str:
        k = m.get("kind")
        mm = lambda v: " × ".join(f"{float(x):g}" for x in v)  # noqa: E731
        if k == "mill":
            return f"{mm(m.get('travel', []))} mm travel · {m.get('axes', 3)}-axis · {'CNC' if m.get('cnc') else 'manual'}"
        if k == "lathe":
            return (f"Ø{float(m.get('swing', 0)):g} swing · {float(m.get('between_centers', 0)):g} mm between centres · "
                    f"Ø{float(m.get('spindle_bore', 0)):g} bore")
        if k == "printer":
            return f"{m.get('technology', 'FDM')} · {mm(m.get('volume', []))} mm"
        if k == "brake":
            return f"{float(m.get('width', 0)):g} mm wide · ≤ {float(m.get('max_thickness', 0)):g} mm · r {m.get('radius')}"
        if k == "cutter":
            return f"{m.get('process')} · {mm(m.get('bed', []))} mm bed · ≤ {float(m.get('max_thickness', 0)):g} mm"
        if k == "tube_bender":
            return f"≤ Ø{float(m.get('max_od', 0)):g} · R{', R'.join(f'{float(r):g}' for r in m.get('radii', []))}"
        return k or ""

    def resolved(self) -> list[dict[str, Any]]:
        from ..makers.homegrown import resolve

        return resolve(self.entries, "shop")

    def refresh(self) -> None:
        try:
            machines = self.resolved()
        except Exception:  # noqa: BLE001
            machines = [dict(e) for e in self.entries]
        self.table.setRowCount(len(machines))
        for i, m in enumerate(machines):
            tpl = self.templates.get(m.get("template", ""), {})
            for c, text in enumerate((m.get("name", m.get("id", "")), tpl.get("name", m.get("template", "")),
                                      self.spec(m))):
                self.table.setItem(i, c, QTableWidgetItem(str(text)))

    def add_machine(self, template: str | None = None, name: str | None = None) -> None:
        tid = template or self.template.currentData()
        base = (name or self.name.text().strip() or tid).lower()
        mid = "".join(ch if ch.isalnum() else "_" for ch in base).strip("_") or tid
        taken = {e.get("id") for e in self.entries}
        n, cand = 2, mid
        while cand in taken:
            cand, n = f"{mid}_{n}", n + 1
        entry = {"id": cand, "template": tid}
        if name or self.name.text().strip():
            entry["name"] = name or self.name.text().strip()
        self.entries.append(entry)
        self.name.clear()
        self.refresh()

    def remove_selected(self) -> None:
        rows = sorted({i.row() for i in self.table.selectedIndexes()}, reverse=True)
        for r in rows:
            if 0 <= r < len(self.entries):
                self.entries.pop(r)
        self.refresh()


def _local_date(iso: str) -> str:
    import datetime as dt

    try:
        return dt.datetime.fromisoformat(iso).astimezone().date().isoformat()
    except ValueError:
        return iso[:10]


STATE_COLOR = {"up to date": OK_COLOR, "stale": AMBER, "not downloaded": AMBER, "failed": ERROR_COLOR,
               "curated": MUTE, "refreshing": MUTE}


def stock_cells(st: dict[str, Any], running: bool = False) -> tuple[str, str, str]:
    """(last updated, state, tooltip) of one maker's stock for Settings ▸ Manufacturers."""
    state = st.get("state", "")
    if state == "curated":
        return (f"curated by Gusset, {st.get('curated') or '?'}", "curated · no download",
                "Gusset's own numeric limits, restated by hand from the maker's public page; its terms do not "
                "allow downloading it (docs/licenses.md)")
    updated = "—"
    if st.get("updated"):
        updated = f"{_local_date(st['updated'])} · {st.get('age') or ''}".rstrip(" ·")
    counts = (f"{st.get('materials', 0)} materials, {st.get('sheet', 0)} sheet gauges, {st.get('tube', 0)} tubes"
              if st.get("updated") else "")
    if running:
        return updated, "refreshing…", counts
    if state == "failed":
        return updated, f"failed: {st.get('error')}", f"The last good copy is kept. {counts}"
    if state == "not downloaded":
        reason = f" (failed: {st['error']})" if st.get("error") else ""
        return updated, f"not downloaded{reason}", "Refresh downloads it from the maker's public source"
    if state == "stale":
        return updated, "stale", f"Older than the setting below; refreshed on the next start. {counts}"
    return updated, state, counts


class StockPage(QWidget):
    """Every maker's stock: source, last updated, state; a Refresh per maker and Refresh all."""

    def __init__(self, dialog: ManufacturerSettingsDialog):
        super().__init__()
        from PySide6.QtWidgets import QSpinBox

        from ..makers import stock

        self.dialog = dialog
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel("No maker's stock ships with Gusset. Each maker's sheet and tube stock is downloaded "
                             "from its public source on first use and kept recent; a failed refresh keeps the "
                             "last good copy."))
        self.table = QTableWidget(0, 5)
        self.table.setObjectName("stockTable")
        self.table.setHorizontalHeaderLabels(("Maker", "Source", "Last updated", "State", ""))
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        h = self.table.horizontalHeader()
        for col in (0, 2, 4):
            h.setSectionResizeMode(col, QHeaderView.ResizeMode.ResizeToContents)
        h.setSectionResizeMode(1, QHeaderView.ResizeMode.Interactive)
        h.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        self.table.setColumnWidth(1, 300)
        self.table.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        lay.addWidget(self.table, 1)
        bar = QHBoxLayout()
        bar.addWidget(QLabel("Refresh stock older than"))
        self.max_age = QSpinBox()
        self.max_age.setObjectName("stockMaxAge")
        self.max_age.setRange(0, 365)
        self.max_age.setSuffix(" days")
        self.max_age.setSpecialValueText("never (only missing)")
        self.max_age.setValue(stock.settings()["max_age_days"])
        self.max_age.valueChanged.connect(self._set_age)
        bar.addWidget(self.max_age)
        bar.addWidget(QLabel("on start"))
        bar.addStretch(1)
        self.refresh_all = QPushButton("Refresh all")
        self.refresh_all.setObjectName("refreshAllStock")
        self.refresh_all.clicked.connect(lambda: self.request(None))
        bar.addWidget(self.refresh_all)
        lay.addLayout(bar)
        self.buttons: dict[str, QPushButton] = {}
        self.rows: dict[str, dict[str, Any]] = {}

    def _set_age(self, days: int) -> None:
        from ..makers import stock

        stock.set_max_age(int(days))
        self.dialog.refresh()

    def running(self) -> list[str]:
        r = getattr(self.dialog.parent(), "stock", None)
        return list(getattr(r, "running", []) or [])

    def request(self, maker: str | None) -> None:
        """Refresh one maker (or all): in the background through the window, else here and now."""
        window = self.dialog.parent()
        if window is not None and hasattr(window, "refresh_stock"):
            window.refresh_stock([maker] if maker else None)
        else:
            from ..makers import stock

            stock.refresh_many([maker] if maker else None)
        self.dialog.refresh()

    def refresh(self) -> None:
        from ..makers import stock

        sts = stock.statuses()
        running = set(self.running())
        order = [st["maker"] for st in sts]
        if order != list(self.rows):  # the makers changed (first fill, an addon): lay the rows out again
            for btn in self.buttons.values():
                btn.deleteLater()
            self.buttons = {}
            self.table.clearContents()
            self.table.setRowCount(len(sts))
            for i, st in enumerate(sts):
                if st.get("downloadable"):
                    btn = QPushButton("Refresh")
                    btn.setObjectName(f"refreshStock_{st['maker']}")
                    btn.setToolTip(f"Download {st.get('name')}'s stock now from {st.get('url')}")
                    btn.clicked.connect(lambda _=False, m=st["maker"]: self.request(m))
                    self.table.setCellWidget(i, 4, btn)
                    self.buttons[st["maker"]] = btn
                else:
                    self.table.setItem(i, 4, QTableWidgetItem("no download"))
        self.rows = {st["maker"]: st for st in sts}
        for i, st in enumerate(sts):
            updated, state, tip = stock_cells(st, st["maker"] in running)
            key = "refreshing" if st["maker"] in running else st.get("state", "")
            for c, text in enumerate((st.get("name", st["maker"]), st.get("url") or "", updated, state)):
                it = QTableWidgetItem(text)
                it.setToolTip(tip if c >= 2 else text)
                if c == 3:
                    it.setForeground(QBrush(QColor(STATE_COLOR.get(key, MUTE))))
                self.table.setItem(i, c, it)
            if st["maker"] in self.buttons:
                self.buttons[st["maker"]].setEnabled(not running)
        self.refresh_all.setEnabled(not running)


class ManufacturerSettingsDialog(QDialog):
    """Settings → Manufacturers (see the module docstring)."""

    def __init__(self, parent: QWidget | None = None, controller=None, select: str | None = None):
        super().__init__(parent)
        from ..makers import registry

        self.setObjectName("manufacturerSettings")
        self.controller = controller
        self.setWindowTitle("Manufacturers")
        self.resize(880, 520)
        lay = QVBoxLayout(self)
        self.tabs = QTabWidget()
        self.tabs.setObjectName("manufacturerTabs")
        lay.addWidget(self.tabs, 1)
        self.overview = QTableWidget(0, 6)
        self.overview.setObjectName("makersTable")
        self.overview.setHorizontalHeaderLabels(("Maker", "Makes", "Ships to", "Price", "Data", "Account"))
        self.overview.verticalHeader().setVisible(False)
        for col in range(5):
            self.overview.horizontalHeader().setSectionResizeMode(col, QHeaderView.ResizeMode.ResizeToContents)
        self.overview.horizontalHeader().setSectionResizeMode(5, QHeaderView.ResizeMode.Stretch)
        self.overview.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        page = QWidget()
        pl = QVBoxLayout(page)
        pl.addWidget(QLabel("A made part names its maker in its header, made(by=...). The maker's stock, tooling "
                            "and limits are the part's DFM; the agent compares them with compare_makers."))
        pl.addWidget(self.overview, 1)
        self.tabs.addTab(page, "Makers")
        self.stock = StockPage(self)
        self.tabs.addTab(self.stock, "Stock")
        self.shop = ShopPage()
        self.tabs.addTab(self.shop, "Homegrown")
        self.makers = list(registry.makers().values())
        self.refresh()
        if select == "homegrown":
            self.tabs.setCurrentWidget(self.shop)
        elif select == "stock":
            self.tabs.setCurrentWidget(self.stock)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Close)
        buttons.accepted.connect(self.save)
        buttons.rejected.connect(self.reject)
        lay.addWidget(buttons)

    def refresh(self) -> None:
        self.overview.setRowCount(len(self.makers))
        for i, m in enumerate(self.makers):
            st = m.stock_status()
            if not st.get("stock"):
                data = "machines" if m.kind == "homegrown" else "makers.toml (curated)"
            elif st.get("state") == "curated":
                data = f"curated · {st.get('curated') or '?'}"
            elif st.get("missing"):
                data = "not downloaded: Stock ▸ Refresh"
            else:
                data = f"{st.get('state')} · {_local_date(st['updated']) if st.get('updated') else '?'}"
            cells = (m.name, ", ".join(p.replace("_", " ") for p in m.processes), ", ".join(m.ships_to) or "—",
                     QUOTE.get(m.quote, m.quote), data, m.account or ("none needed to quote" if m.quote == "live" else ""))
            for c, text in enumerate(cells):
                it = QTableWidgetItem(text)
                it.setToolTip(m.terms if c == 0 else text)
                self.overview.setItem(i, c, it)
        self.stock.refresh()

    def save(self) -> None:
        from ..makers.homegrown import save_shop
        from ..processes import data

        machines = list(self.shop.entries)
        if self.controller is not None and self.controller.service is not None:
            self.controller.run_async(self.controller.service.save_homegrown_shop, machines,
                                      busy="Saving your shop…")
        else:
            save_shop(machines)
            data.clear_caches()
        self.accept()

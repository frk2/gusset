"""Choosing a part's manufacturer (the Manufacturers tab), and Settings → Manufacturers.

``MakersPanel``, the bottom panel's Manufacturers tab beside Process / DFM, ranks every maker for the selected
made part: it builds the part at each one in staging (``ProjectService.compare_makers``, when the tab is shown;
kept per part until the part changes) and shows a row per maker with its verdict, DFM there, stock, tooling, how
a price is had and its lead time; the selected maker's notes and live results go below the table. "Use <maker>"
is a shortcut: the agent rewrites the part's ``made(by=...)`` (``set_maker``) in a task the user reviews; it is
off for a maker at which the part has DFM errors. "+ Add manufacturer…" asks the agent to research a maker and
add it (``add_maker``, a task; approved, it is saved for the user). With no made part selected the tab lists the
makers the project can use and the parts each makes. For OSH Cut, RMFG and Arthan (reached by its REST API or,
the user's pick beside Check live for RMFG and Arthan, by the MCP server they set up in their agent CLI: then Check
live asks a task agent, or opens the maker's setup page when the server is missing),
"Check live" asks the maker itself (``maker_quote``: its DFM findings and a price per lead time;
the first time it asks whether this project may send geometry there) and "Prepare cart…" puts the
project's parts in a cart at the maker and opens its page, where the user checks out (Gusset never
does). For the makers that quote on their own site, "Get quote ↗" exports the files they take
(``quote_files``) and opens their upload page.

``ManufacturerSettingsDialog`` lists the makers (what they make, where their data comes from; a maker the user
added can be removed), each
maker's stock (Stock: source, last updated, state, a Refresh per maker and Refresh all, the age after which
stock is refreshed on start) and edits the Homegrown shop: the user's machines from the templates in ``data/machines.toml``.
"""

from __future__ import annotations

import html
from collections.abc import Callable
from typing import Any

from PySide6.QtCore import Qt, QUrl, Signal
from PySide6.QtGui import QBrush, QColor, QDesktopServices
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from ..makers.base import Maker
from . import theme
from .panels import AMBER, ERROR_COLOR, MUTE

OK_COLOR = theme.OK
VERDICT = {"ok": ("makes it", OK_COLOR), "check": ("check notes", AMBER), "no": ("cannot", ERROR_COLOR)}
QUOTE = {"live": "live quote", "upload": "quote on its site", "none": "—"}


REST_ONLY_WHY = {"oshcut": "OSH Cut's MCP server takes a file only inside a tool call, which an agent cannot send, so "
                           "Gusset reaches OSH Cut by its REST API"}


def connection_combo(maker: Maker, on_change: Callable[[], None] | None = None) -> QComboBox | None:
    """How Gusset reaches a live maker, the user's pick (``makers.mcp``: REST API or MCP server), for a table cell;
    None for a maker that is not live. Picking saves it for the user (every project); an MCP server not set up in any
    agent CLI says so (Check live then opens its setup page)."""
    from ..makers import mcp

    ways = mcp.connections(maker)
    if not ways:
        return None
    combo = QComboBox()
    combo.setObjectName(f"makerConnection_{maker.id}")
    st = mcp.status(maker, cli="")
    for way in ways:
        label = mcp.CONNECTION_LABELS.get(way, way)
        if way == "mcp" and st is not None and not st["configured"]:
            label += " · not set up"
        combo.addItem(label, way)
    combo.setCurrentIndex(max(0, combo.findData(mcp.connection(maker))))
    if len(ways) == 1:
        combo.setEnabled(False)
        combo.setToolTip(REST_ONLY_WHY.get(maker.id, f"Gusset reaches {maker.name} by its REST API"))
    else:
        where = (f"its MCP server is set up in {', '.join(st['clis'])}" if st and st["configured"]
                 else f"its MCP server is not set up in your agent CLI yet ({(st or {}).get('setup_url')})")
        combo.setToolTip(f"How Gusset reaches {maker.name}. REST API: Gusset sends the part to its API itself (it "
                         f"asks first, per project). MCP server: a task agent uses {maker.name}'s own MCP server, "
                         f"signed in as your agent CLI is; {where}. Saved for every project.")

    def picked(index: int) -> None:
        way = combo.itemData(index)
        if way and way != mcp.connection(maker):
            mcp.set_connection(maker, way)
            if on_change is not None:
                on_change()

    combo.activated.connect(picked)
    return combo


def _combo_width_text(combo: QComboBox | None) -> str:
    """The text under a cell's choice: its longest label plus room for the arrow, so the column sizes to the choice
    (a cell widget does not size its column); "—" for a maker without one."""
    if combo is None:
        return "—"
    return max((combo.itemText(i) for i in range(combo.count())), key=len) + "\u2003\u2003\u2003"


def _maker_processes(maker: Maker) -> tuple[str, str]:
    if maker.reference:
        label = f"{maker.reference['process']} (reference only)"
        return label, "\n".join((label, *maker.reference["materials"],
                                 f"{maker.reference['source']} · checked {maker.reference['checked']}"))
    label = ", ".join(p.replace("_", " ") for p in maker.processes)
    return label, label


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


def ask_live_consent(parent: QWidget | None, maker_name: str, part: str | None) -> bool:
    """Ask once per project and maker whether Gusset may send geometry to the maker's API (D4)."""
    what = f"<b>{html.escape(part)}</b>'s geometry (a STEP file) and its material" if part else \
        "the parts' geometry (STEP files) and their materials"
    box = QMessageBox(parent)
    box.setObjectName("liveConsent")
    box.setIcon(QMessageBox.Icon.Question)
    box.setWindowTitle(f"Send geometry to {maker_name}?")
    box.setTextFormat(Qt.TextFormat.RichText)
    box.setText(f"Gusset would send {what} to {html.escape(maker_name)}'s public API, so {html.escape(maker_name)} "
                "can check that it can make it and price it.")
    box.setInformativeText("Nothing is ordered, no account is made and nothing is paid. Your answer counts for "
                           f"this project and {html.escape(maker_name)} only; the agent cannot change it.")
    allow = box.addButton("Allow for this project", QMessageBox.ButtonRole.AcceptRole)
    box.addButton("Not now", QMessageBox.ButtonRole.RejectRole)
    box.setDefaultButton(allow)
    box.exec()
    return box.clickedButton() is allow


def _money(v: Any) -> str:
    return f"${float(v):,.2f}"


def _price_text(row: dict[str, Any]) -> str:
    if row.get("quote") != "live":
        return QUOTE.get(row.get("quote", ""), row.get("quote", ""))
    got = row.get("live")
    if not got:
        return "live · Check live"
    p = got.get("price") or {}
    if not p.get("total"):
        d = got.get("dfm") or {}
        text = f"no price: {d.get('errors', 0)} error(s)" if d.get("errors") else "no price"
    else:
        text = f"{_money(p['total'])} {str(p.get('name', '')).lower()}".strip() + (f" × {got['qty']}" if got.get("qty", 1) > 1 else "")
    return text + (" (stale)" if got.get("stale") else "")


def _notes_text(row: dict[str, Any]) -> str:
    """A row's notes and its first DFM findings there (the detail strip and the Maker cell's tooltip)."""
    bits = list(row.get("notes") or ([row["reason"]] if row.get("reason") else []))
    for f in (row.get("dfm") or {}).get("findings", [])[:2]:
        if not ("not downloaded" in f and any("not downloaded" in b for b in bits)):
            bits.append(f.split(": ", 1)[-1])
    return "; ".join(dict.fromkeys(bits))  # two holes too near a bend read the same: say it once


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


class MakersPanel(QWidget):
    """The Manufacturers tab beside Process / DFM (see the module docstring): every maker ranked for the selected
    made part, built there; with no made part selected, the makers this project can use."""

    COLUMNS = ("Maker", "Verdict", "DFM there", "Stock", "Its tooling / machines", "Price", "Lead time")
    PRICE = 5
    OVERVIEW = ("Maker", "Reached by", "Makes", "Where", "Data", "Parts here")

    useRequested = Signal(str, str, str)  # part, maker id, maker name: the window asks the agent (a shortcut)
    checkRequested = Signal(str, str, str, int)  # part, maker, name, quantity: a task agent checks it by MCP
    addRequested = Signal()  # "+ Add manufacturer…": the window asks for the maker and sends the agent

    def __init__(self, controller, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("makersPanel")
        # whether the agent can take the change now, and why not (the window sets it)
        self.agent_ready: Callable[[], tuple[bool, str]] = lambda: (True, "")
        self.controller = controller
        self.part: str | None = None
        self.item: dict[str, Any] | None = None
        self.items: dict[str, dict[str, Any]] = {}
        self.rows: list[dict[str, Any]] = []
        self.cache: dict[str, tuple[str, dict[str, Any]]] = {}  # part -> (its build's signature, compare_makers)
        self.running: str | None = None  # the part being compared now
        self._overview: tuple[str | None, dict[str, Any] | None] | None = None  # the list to show when visible
        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 6, 10, 4)
        lay.setSpacing(4)
        top = QHBoxLayout()
        self.head = QLabel("")
        self.head.setObjectName("makerDialogHead")
        self.head.setWordWrap(True)
        self.head.setTextFormat(Qt.TextFormat.RichText)
        top.addWidget(self.head, 1)
        self.again = QPushButton("↻ Compare again")
        self.again.setObjectName("makerCompareAgain")
        self.again.setToolTip("Build the part at every maker again")
        self.again.clicked.connect(lambda: self.start(force=True))
        self.add = QPushButton("+ Add manufacturer…")
        self.add.setObjectName("makerAdd")
        self.add.setToolTip("The agent looks the manufacturer up, works out what it makes and proposes it as a task; "
                            "approved, every project can use it")
        self.add.clicked.connect(self.addRequested.emit)
        top.addWidget(self.again, 0, Qt.AlignmentFlag.AlignTop)
        top.addWidget(self.add, 0, Qt.AlignmentFlag.AlignTop)
        lay.addLayout(top)
        self.table = QTableWidget(0, len(self.COLUMNS))
        self.table.setObjectName("makerTable")
        self.table.setHorizontalHeaderLabels(self.COLUMNS)
        self.overview = QTableWidget(0, len(self.OVERVIEW))
        self.overview.setObjectName("makerOverview")
        self.overview.setHorizontalHeaderLabels(self.OVERVIEW)
        for t in (self.table, self.overview):
            t.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
            t.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
            t.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
            t.verticalHeader().setVisible(False)
            t.setWordWrap(False)
            t.setTextElideMode(Qt.TextElideMode.ElideRight)
            lay.addWidget(t, 1)
        hdr = self.table.horizontalHeader()
        for i in range(3):
            hdr.setSectionResizeMode(i, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(4, QHeaderView.ResizeMode.Stretch)  # tooling: the rest of the width
        for i, width in ((3, 120), (5, 150), (6, 170)):  # long texts elide; the cell's tooltip has all of it
            hdr.setSectionResizeMode(i, QHeaderView.ResizeMode.Interactive)
            self.table.setColumnWidth(i, width)
        ohdr = self.overview.horizontalHeader()
        for i in range(len(self.OVERVIEW)):
            ohdr.setSectionResizeMode(i, QHeaderView.ResizeMode.ResizeToContents)
        ohdr.setSectionResizeMode(len(self.OVERVIEW) - 1, QHeaderView.ResizeMode.Stretch)
        self.table.itemSelectionChanged.connect(self._selected)
        self.detail = QLabel("")
        self.detail.setObjectName("makerLiveDetail")
        self.detail.setWordWrap(True)
        self.detail.setTextFormat(Qt.TextFormat.RichText)
        self.detail.setTextInteractionFlags(Qt.TextInteractionFlag.TextBrowserInteraction)
        self.detail.linkActivated.connect(self._on_link)
        lay.addWidget(self.detail)
        # opens the maker's page in the user's browser; tests replace it
        self.open_url = lambda url: QDesktopServices.openUrl(QUrl(url))
        self.live: dict[str, dict[str, Any]] = {}  # maker -> last maker_quote result for this part
        buttons = QHBoxLayout()
        self.via = QComboBox()  # how Gusset reaches the selected live maker: its REST API or its MCP server
        self.via.setObjectName("makerConnection")
        self.via.setToolTip("How Gusset reaches this maker. REST API: Gusset sends the part to the maker's API "
                            "itself (it asks first, per project). MCP server: a task agent uses the maker's MCP "
                            "server as you set it up in your agent CLI.")
        self.via.setVisible(False)
        self.via.activated.connect(self._via_changed)
        buttons.addWidget(self.via)
        self.check = QPushButton("Check live")
        self.check.setObjectName("makerCheckLive")
        self.check.setToolTip("The maker checks the part itself and prices it (OSH Cut, RMFG, Arthan)")
        self.check.clicked.connect(self._check_live)
        self.cart = QPushButton("Prepare cart…")
        self.cart.setObjectName("makerPrepareCart")
        self.cart.setToolTip("Put this project's parts in a cart at the maker and open its page. You check out "
                             "there; Gusset never does.")
        self.cart.clicked.connect(self._prepare_cart)
        self.getquote = QPushButton("Get quote ↗")
        self.getquote.setObjectName("makerGetQuote")
        self.getquote.setToolTip("Export the files the maker takes and open its upload page.")
        self.getquote.clicked.connect(self._get_quote)
        for b in (self.check, self.cart, self.getquote):
            b.setVisible(False)
            buttons.addWidget(b)
        buttons.addStretch(1)
        self.use = QPushButton("Use…")
        self.use.setObjectName("makerUse")
        self.use.setEnabled(False)
        self.use.clicked.connect(self._use)
        buttons.addWidget(self.use)
        self.buttons = QWidget()
        self.buttons.setLayout(buttons)
        buttons.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self.buttons)
        # It starts as the project's list shows it (the overview alone): with both tables in it, its minimum height was
        # 68 px taller until it first showed something, and the bottom tabs took it, so the viewport above them
        # resized at the first pick.
        for w in (self.table, self.again, self.buttons):
            w.hide()
        self.show_part(None)

    # ---------------------------------------------------------------- what it shows
    @staticmethod
    def _signature(item: dict[str, Any] | None) -> str:
        """What a comparison depends on: the part's build (its provenance, size and DFM)."""
        import json

        i = item or {}
        return json.dumps([i.get("ok"), i.get("provenance"), i.get("metrics"), i.get("dfm_summary"),
                           i.get("error")], sort_keys=True, default=str)

    @staticmethod
    def comparable(item: dict[str, Any] | None) -> bool:
        prov = (item or {}).get("provenance") or {}
        return bool(item and item.get("kind") == "part" and item.get("ok") and prov.get("kind") == "made")

    def set_items(self, items: dict[str, dict[str, Any]]) -> None:
        self.items = items

    def show_part(self, part: str | None, item: dict[str, Any] | None = None) -> None:
        """Show the makers for a made part (compared when the tab is visible; kept until the part changes), or the
        project's makers."""
        if part is not None and item is None:
            item = self.items.get(part)
        if not self.comparable(item):
            self.part, self.item = None, None
            self._overview = (part, item)
            if self.isVisible():  # a hidden tab builds its list when it is shown
                self._show_overview(part, item)
            return
        self._overview = None
        changed = part != self.part
        self.part, self.item = part, item
        if changed:
            self.live = {}
        cached = self.cache.get(part)
        if cached and cached[0] == self._signature(item):
            if changed or not self.rows:
                self.show_rows(cached[1])
            return
        self._comparing()
        if self.isVisible():
            self.start()

    def showEvent(self, event) -> None:  # noqa: N802 - Qt
        super().showEvent(event)
        if self._overview is not None:
            self._show_overview(*self._overview)
        if self.part is not None and self.running != self.part:
            cached = self.cache.get(self.part)
            if not (cached and cached[0] == self._signature(self.item)):
                self.start()

    def _comparing(self) -> None:
        self.table.show()
        self.overview.hide()
        self.again.show()
        self.table.setRowCount(0)
        self.rows = []
        self.buttons.show()
        self.use.setEnabled(False)
        self.use.setText("Use…")
        for b in (self.via, self.check, self.cart, self.getquote):
            b.setVisible(False)
        self.detail.setText("")
        self.head.setText(f"Comparing makers for <b>{html.escape(self.part or '')}</b>: building it at each one…")

    def _show_overview(self, part: str | None, item: dict[str, Any] | None) -> None:
        from ..makers import registry

        self.table.hide()
        self.again.hide()
        self.buttons.hide()
        self.detail.setText("")
        self.overview.show()
        self.rows = []
        prov = (item or {}).get("provenance") or {}
        if item is None:
            why = "Select a made part to compare the makers for it."
        elif prov.get("kind") == "mock":
            why = f"<b>{html.escape(part or '')}</b> is a mock: lock it down to a made part to choose its maker."
        elif item.get("kind") != "part" or prov.get("kind") != "made":
            why = f"<b>{html.escape(part or '')}</b> is bought: makers make made parts."
        else:
            why = f"<b>{html.escape(part or '')}</b> does not build; fix it to compare the makers."
        allowed = None
        service = self.controller.service if self.controller is not None else None
        if service is not None:
            allowed = service.maker_settings().get("allowed")
        makers = [m for m in registry.makers().values() if allowed is None or m.id in allowed]
        self.head.setText(f"{why}<br><span style='color:{MUTE}'>Manufacturers"
                          + (" (gusset.toml [makers] allowed)" if allowed is not None else "") + ".</span>")
        uses: dict[str, list[str]] = {}
        for name, it in sorted(self.items.items()):
            mk = ((it.get("provenance") or {}).get("maker"))
            if mk:
                uses.setdefault(mk, []).append(name)
        self.overview.setRowCount(len(makers))
        for i, m in enumerate(makers):
            st = m.stock_status()
            if m.origin == "added":
                data = f"added by you · {m.added}" if m.added else "added by you"
            elif not st.get("stock"):
                data = "your machines" if m.kind == "homegrown" else "curated"
            elif st.get("state") == "curated":
                data = "curated by Gusset"
            elif st.get("missing"):
                data = "stock not downloaded"
            else:
                data = f"stock {st.get('state')}"
            name = m.name + ("  (added)" if m.origin == "added" else "")
            processes, process_tip = _maker_processes(m)
            combo = connection_combo(m)
            cells = (name, _combo_width_text(combo), processes, m.location or "—", data,
                     ", ".join(uses.get(m.id, [])) or "—")
            for c, text in enumerate(cells):
                it = QTableWidgetItem(text)
                it.setToolTip(process_tip if c == 2 else text if c else (m.homepage or text))
                if c == 4 and m.origin == "added":
                    it.setForeground(QBrush(QColor(theme.ACCENT)))
                self.overview.setItem(i, c, it)
            if combo is not None:
                self.overview.setCellWidget(i, 1, combo)
            else:
                self.overview.removeCellWidget(i, 1)

    def start(self, force: bool = False) -> None:
        """Compare the makers for the shown part. One comparison runs at a time (they build in the same staging
        folders); when one ends and the tab shows a part (or a newer build of it) it has no result for, the next
        starts."""
        service = self.controller.service
        part = self.part
        if service is None or part is None:
            return
        if force:
            self.cache.pop(part, None)
            self._comparing()
        if self.running is not None:
            return  # the next starts when this one ends
        self.running = part
        sig = self._signature(self.item)

        def run() -> dict[str, Any]:
            try:
                return service.compare_makers(part)
            except Exception as exc:  # noqa: BLE001 - shown in the tab
                return {"part": part, "error": str(exc) or type(exc).__name__}

        def done(out: dict[str, Any]) -> None:
            self.running = None
            if out.get("error") and self.controller.service is not service:
                # it ran in a task's sandbox that the task's Approve or Reject removed: compare where things are now
                if self.part is not None and self.isVisible():
                    self.start()
                return
            if not out.get("error"):
                self.cache[part] = (sig, out)
            if self.part == part and self._signature(self.item) == sig:
                if out.get("error"):
                    self.head.setText(f"<span style='color:{ERROR_COLOR}'>Cannot compare makers for "
                                      f"{html.escape(part)}: {html.escape(out['error'])}</span>")
                else:
                    self.show_rows(out)
            elif self.part is not None and self.isVisible():
                cached = self.cache.get(self.part)
                if cached and cached[0] == self._signature(self.item):
                    self.show_rows(cached[1])
                else:
                    self.start()  # the part changed (or another was selected) while this one ran

        self.controller.run_async(run, busy="Comparing makers…", on_done=done)

    def show_rows(self, out: dict[str, Any]) -> None:
        from ..makers import registry

        self.table.show()
        self.overview.hide()
        self.again.show()
        self.buttons.show()
        self.rows = list(out.get("makers", []))
        ship = out.get("ship_to")
        self.head.setText(f"<b>{html.escape(str(out.get('part') or self.part))}</b> · "
                          f"{html.escape(str(out.get('process', '')).replace('_', ' '))}"
                          f" · {html.escape(str(out.get('material', '')))}"
                          + (f" · ships to {html.escape(ship)}" if ship else "")
                          + f" <span style='color:{MUTE}'>· built at each maker</span>")
        self.head.setToolTip("Each maker's stock and tooling define the part: DFM there is the part built at that "
                             "maker. Nothing in parts/ changes until you choose one.")
        self.table.setRowCount(len(self.rows))
        current_row = 0
        for i, r in enumerate(self.rows):
            verdict, vcolor = VERDICT.get(r["verdict"], (r["verdict"], MUTE))
            dfm, dcolor = _dfm_text(r)
            m = registry.get(r["maker"])
            name = r["name"] + ("  (current)" if r.get("current") else "") + (
                "  (added)" if m is not None and m.origin == "added" else "")
            if r.get("current"):
                current_row = i
            cells = (name, verdict, dfm, r.get("stock") or "", _tooling_text(r), _price_text(r),
                     r.get("lead_time", ""))
            for c, text in enumerate(cells):
                it = QTableWidgetItem(text)
                it.setToolTip(text + (f"\n{_notes_text(r)}" if c == 0 and _notes_text(r) else ""))
                if c in (1, 2):
                    it.setForeground(QBrush(QColor(vcolor if c == 1 else dcolor)))
                self.table.setItem(i, c, it)
        if self.rows:
            self.table.selectRow(current_row)
        self.table.setToolTip("Makes it · check: makes it, read the notes · cannot: not without changes. OSH Cut, "
                              "RMFG and Arthan check and price the part themselves (Check live), by their REST API "
                              "or their MCP server; the others quote on their own site (Get quote ↗).")

    def _selected(self) -> None:
        r = self.selected()
        makes = r is not None and "does not make" not in (r.get("reason") or "")
        live = makes and r.get("quote") == "live"
        ways = self._connections(r["maker"]) if live else []
        self.via.blockSignals(True)
        self.via.clear()
        for way in ways:
            self.via.addItem(self._via_label(way), way)
        self.via.setCurrentIndex(max(0, self.via.findData(self._connection(r["maker"]))))
        self.via.blockSignals(False)
        self.via.setVisible(len(ways) > 1)
        self.check.setVisible(bool(live))
        self.cart.setVisible(bool(live) and self._connection(r["maker"]) == "rest")
        self.getquote.setVisible(bool(makes and r.get("quote") == "upload"))
        if r is None:
            self.use.setEnabled(False)
            self.use.setText("Use…")
            self.detail.setText("")
            return
        if live:
            self.cart.setText(f"Prepare {r['name']} cart…")
        self.use.setText(f"Use {r['name']}")
        ok, why = self.agent_ready()
        errors = (r.get("dfm") or {}).get("errors") or 0
        blocked = r["verdict"] == "no" or errors or "error" in (r.get("dfm") or {})
        self.use.setEnabled(bool(not r.get("current") and makes and ok and not blocked))
        if r.get("current"):
            tip = f"{r['name']} makes {self.part} now"
        elif blocked:
            tip = (f"{self.part} would have {errors} DFM error(s) at {r['name']}" if errors
                   else f"{r['name']} cannot make {self.part}: {_notes_text(r) or 'see the notes'}")
        elif not ok:
            tip = why
        else:
            tip = f"Ask the agent to make {self.part} with {r['name']} (a task you approve)"
        self.use.setToolTip(tip)
        self.show_detail(r["maker"])

    # ------------------------------------------------------------------ live
    def _row(self, maker: str) -> dict[str, Any] | None:
        return next((r for r in self.rows if r["maker"] == maker), None)

    @staticmethod
    def _via_label(way: str) -> str:
        from ..makers import mcp

        return mcp.CONNECTION_LABELS.get(way, way)

    @staticmethod
    def _connections(maker: str) -> list[str]:
        from ..makers import mcp, registry

        m = registry.get(maker)
        return mcp.connections(m) if m is not None else []

    @staticmethod
    def _connection(maker: str) -> str | None:
        from ..makers import mcp, registry

        m = registry.get(maker)
        return mcp.connection(m) if m is not None else None

    @staticmethod
    def _mcp_status(maker: str) -> dict[str, Any] | None:
        """The maker's MCP server in the user's agent CLIs (any of them), or None when it has none."""
        from ..makers import mcp, registry

        m = registry.get(maker)
        return mcp.status(m, cli="") if m is not None else None

    def _via_changed(self, index: int) -> None:
        """The user picked how Gusset reaches the selected maker (saved for the user, every project)."""
        from ..makers import mcp, registry

        r = self.selected()
        m = registry.get(r["maker"]) if r is not None else None
        way = self.via.itemData(index)
        if m is None or not way:
            return
        mcp.set_connection(m, way)
        self._selected()

    def _consent(self, maker: str, name: str, part: str | None) -> bool:
        """True when this project may send geometry to the maker; asks the user the first time (and again
        after a "Not now", since they clicked)."""
        service = self.controller.service
        if service.live_consent().get(maker) is True:
            return True
        allowed = ask_live_consent(self, name, part)
        service.set_live_consent(maker, allowed)
        return allowed

    def show_detail(self, maker: str) -> None:
        """The selected maker below the table: where it is, its notes, then how a price is had (and the live
        check's result)."""
        r = self._row(maker)
        if r is None:
            return
        from ..makers import registry

        m = registry.get(maker)
        lead = f"<b>{html.escape(r['name'])}</b>"
        if m is not None and m.location:
            lead += f" <span style='color:{MUTE}'>· {html.escape(m.location)}</span>"
        notes = _notes_text(r)
        if notes:
            lead += f" <span style='color:{MUTE}'>· {html.escape(notes)}</span>"
        if m is not None and m.origin == "added":
            lead += f" <span style='color:{MUTE}'>· added by you" + (
                f" from <a href='{html.escape(m.sources[0])}'>its site</a>" if m.sources else "") + "</span>"
        price = self._price_detail(r, maker)
        self.detail.setText(lead + ("<br>" + price if price else ""))

    def _price_detail(self, r: dict[str, Any], maker: str) -> str:
        if r.get("quote") == "upload":
            return (f"{html.escape(r['name'])} quotes on its own site: Get quote ↗ exports the files it takes and "
                    "opens its upload page.")
        if r.get("quote") != "live":
            return ""
        got = self.live.get(maker) or r.get("live")
        name = html.escape(r["name"])
        if self._connection(maker) == "mcp":
            st = self._mcp_status(maker) or {}
            if st.get("configured"):
                state = (f"By its MCP server: Check live asks a task agent to check it with {name}'s own tools "
                         f"(set up in {html.escape(', '.join(st.get('clis') or []))})")
            else:
                state = (f"{name}'s MCP server is not set up in your agent CLI: "
                         f"<a href='{html.escape(st.get('setup_url') or '')}'>set it up ↗</a> or pick REST API")
        else:
            consent = self.controller.service.live_consent().get(maker) if self.controller.service else None
            state = {True: f"Live checks at {name} are on for this project · <a href='live:off'>turn off</a>",
                     False: f"Live checks at {name} are off for this project (Check live asks again)",
                     None: f"Check live sends the part to {name}'s API (it asks first)"}[consent]
        if not got:
            return f"<span style='color:{MUTE}'>{state}</span>"
        lines = []
        price = got.get("price") or {}
        when = str(got.get("at", ""))[:16].replace("T", " ")
        stale = f" <b style='color:{AMBER}'>stale: the part changed since; Check live again</b>" if got.get("stale") else ""
        head = f"<b>{html.escape(r['name'])}</b> checked it {html.escape(when)} UTC" + stale
        lines.append(head)
        if price.get("options"):
            opts = " · ".join(f"{html.escape(str(o.get('name')))} {_money(o['total'])}"
                              + (f" ({html.escape(str(o['lead_time']))})" if o.get("lead_time") else "")
                              + (f" (ships {html.escape(str(o['ship_date']))})" if o.get("ship_date") else "")
                              for o in price["options"])
            lines.append(f"Price for {got.get('qty', 1)}: {opts}. <span style='color:{MUTE}'>"
                         f"{html.escape(price.get('note', ''))}</span>")
        findings = got.get("findings") or []
        if findings:
            colors = {"error": ERROR_COLOR, "warning": AMBER, "info": MUTE}
            lines.append("<br>".join(f"<span style='color:{colors.get(f['severity'], MUTE)}'>{html.escape(f['severity'])}"
                                     f"</span> {html.escape(f['message'])}" for f in findings[:8])
                         + (f"<br>… {len(findings) - 8} more" if len(findings) > 8 else ""))
        else:
            lines.append(f"<span style='color:{OK_COLOR}'>{html.escape(r['name'])} found nothing to fix.</span>")
        if got.get("note"):
            lines.append(f"<span style='color:{MUTE}'>{html.escape(got['note'])}</span>")
        if got.get("review_url"):
            lines.append(f"<a href='{html.escape(got['review_url'])}'>{name}'s review page ↗</a>"
                         + ("" if price.get("options") else f" <span style='color:{MUTE}'>(Email us there to have a "
                                                            "machinist price it)</span>"))
        lines.append(f"<span style='color:{MUTE}'>{state}</span>")
        return "<br>".join(lines)

    def _on_link(self, href: str) -> None:
        r = self.selected()
        if href == "live:off" and r is not None and self.controller.service is not None:
            self.controller.service.set_live_consent(r["maker"], False)
            self.show_detail(r["maker"])
        elif href.startswith("http"):
            self.open_url(href)

    def _check_live(self) -> None:
        r = self.selected()
        service = self.controller.service
        if r is None or service is None or self.part is None:
            return
        maker = r["maker"]
        if self._connection(maker) == "mcp":  # a task agent checks it with the maker's MCP server (a shortcut)
            st = self._mcp_status(maker) or {}
            if not st.get("configured"):
                self.detail.setText(f"{html.escape(r['name'])}'s MCP server is not set up in your agent CLI (Claude "
                                    f"Code, Codex or Antigravity): add it from <a href='{html.escape(st.get('setup_url') or '')}'>"
                                    f"its setup page ↗</a>, or pick REST API.")
                if st.get("setup_url"):
                    self.open_url(st["setup_url"])
                return
            ok, why = self.agent_ready()
            if not ok:
                self.detail.setText(html.escape(why))
                return
            self.detail.setText(f"Asked a task agent to check {html.escape(self.part)} at {html.escape(r['name'])} "
                                "through its MCP server…")
            self.checkRequested.emit(self.part, maker, r["name"], 1)
            return
        if not self._consent(maker, r["name"], self.part):
            return

        def done(out: dict[str, Any]) -> None:
            self.live[maker] = out
            row = self._row(maker)
            if row is not None:
                p = out.get("price") or {}
                std = next((o for o in p.get("options") or [] if str(o.get("name", "")).lower() == "standard"),
                           (p.get("options") or [None])[0])
                row["live"] = {"at": out.get("at"), "stale": False, "qty": out.get("qty"), "dfm": out.get("dfm"),
                               "price": std, "note": out.get("note")}
                i = self.rows.index(row)
                self.table.setItem(i, self.PRICE, QTableWidgetItem(_price_text(row)))
            if self.selected() is not None and self.selected()["maker"] == maker:
                self.show_detail(maker)

        self.detail.setText(f"Asking {html.escape(r['name'])}…")
        self.controller.run_async(service.maker_quote, self.part, maker, busy=f"Checking at {r['name']}…",
                                  on_done=done)

    def _prepare_cart(self) -> None:
        r = self.selected()
        service = self.controller.service
        if r is None or service is None:
            return
        parts = service.cart_parts(r["maker"])["parts"]
        if not any(p["part"] == self.part for p in parts):
            parts.insert(0, {"part": self.part, "qty": 1})
        dlg = CartDialog(r["name"], parts, self)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        wanted = dlg.quantities()
        if not wanted or not self._consent(r["maker"], r["name"], None):
            return

        def done(out: dict[str, Any]) -> None:
            self.cart_result = out
            p = out.get("price") or {}
            total = " · ".join(f"{html.escape(str(o.get('name')))} {_money(o['total'])}" for o in p.get("options") or [])
            bits = [f"<b>{html.escape(r['name'])} cart ready</b>: "
                    f"<a href='{html.escape(out['cart_url'])}'>{html.escape(out['cart_url'])}</a>"]
            if total:
                bits.append(f"Total: {total}. <span style='color:{MUTE}'>{html.escape(p.get('note', ''))}</span>")
            if out.get("minimum_order"):
                bits.append(f"<span style='color:{AMBER}'>{html.escape(out['minimum_order'])}</span>")
            for link in (out.get("links") or [])[1:]:  # Arthan: a checkout link per part
                bits.append(f"{html.escape(link['part'])}: <a href='{html.escape(link['url'])}'>check out ↗</a>")
            for held in out.get("held") or []:
                bits.append(f"<span style='color:{AMBER}'>{html.escape(held['part'])}: "
                            f"{html.escape(held.get('note') or str(held.get('status')))}</span>")
            bits.append(f"<span style='color:{MUTE}'>{html.escape(out.get('note', ''))}</span>")
            self.detail.setText("<br>".join(bits))
            self.open_url(out["cart_url"])

        self.controller.run_async(service.prepare_cart, r["maker"], wanted, busy=f"Preparing the {r['name']} cart…",
                                  on_done=done)

    def _get_quote(self) -> None:
        r = self.selected()
        service = self.controller.service
        if r is None or service is None:
            return

        def done(out: dict[str, Any]) -> None:
            self.quote_result = out
            files = ", ".join(html.escape(f["name"]) for f in out["files"])
            acct = f"<br><span style='color:{MUTE}'>{html.escape(out['account'])}</span>" if out.get("account") else ""
            self.detail.setText(f"Exported {files} to <a href='{QUrl.fromLocalFile(out['folder']).toString()}'>"
                                f"{html.escape(out['folder'])}</a>. Upload them on "
                                f"<a href='{html.escape(out['url'])}'>{html.escape(out['maker_name'])}'s quote page</a>."
                                + acct)
            self.open_url(QUrl.fromLocalFile(out["folder"]).toString())
            self.open_url(out["url"])

        self.controller.run_async(service.quote_files, self.part, r["maker"], busy=f"Exporting for {r['name']}…",
                                  on_done=done)

    def selected(self) -> dict[str, Any] | None:
        rows = self.table.selectionModel().selectedRows() if self.table.selectionModel() else []
        return self.rows[rows[0].row()] if rows else None

    def _use(self) -> None:
        """A shortcut: the agent switches the maker in a task the user reviews."""
        r = self.selected()
        if r is None or self.part is None:
            return
        self.useRequested.emit(self.part, r["maker"], r["name"])


class AddMakerDialog(QDialog):
    """"+ Add manufacturer…": the user names a maker; the agent works out the rest and proposes it as a task."""

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("addMakerDialog")
        self.setWindowTitle("Add a manufacturer")
        lay = QVBoxLayout(self)
        intro = QLabel("The agent looks the manufacturer up, works out what it makes, its stock and limits, and "
                       "proposes it as a task. Approved, it is saved for you: every project can use it.")
        intro.setWordWrap(True)
        intro.setStyleSheet(f"color:{MUTE}")
        lay.addWidget(intro)
        lay.addWidget(QLabel("Name or website"))
        self.query = QLineEdit()
        self.query.setObjectName("addMakerQuery")
        self.query.setPlaceholderText("e.g. Xometry, or https://www.example-laser.com")
        lay.addWidget(self.query)
        box = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        self.ok = box.button(QDialogButtonBox.StandardButton.Ok)
        self.ok.setText("Ask agent")
        self.ok.setEnabled(False)
        self.query.textChanged.connect(lambda t: self.ok.setEnabled(bool(t.strip())))
        box.accepted.connect(self.accept)
        box.rejected.connect(self.reject)
        lay.addWidget(box)
        self.resize(460, self.sizeHint().height())

    def text(self) -> str:
        return self.query.text().strip()


class CartDialog(QDialog):
    """The parts going into a maker's cart, with their quantities (from the assembly; editable)."""

    def __init__(self, maker_name: str, parts: list[dict[str, Any]], parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("cartDialog")
        self.setWindowTitle(f"Prepare {maker_name} cart")
        lay = QVBoxLayout(self)
        intro = QLabel(f"Gusset puts these parts in a cart at {html.escape(maker_name)} and opens its page. You "
                       "choose lead time, finishing and shipping and check out there; Gusset never checks out or "
                       "pays. A quantity of 0 leaves the part out.")
        intro.setWordWrap(True)
        lay.addWidget(intro)
        form = QFormLayout()
        self.spins: dict[str, QSpinBox] = {}
        for p in parts:
            spin = QSpinBox()
            spin.setRange(0, 100000)
            spin.setValue(int(p.get("qty") or 1))
            spin.setObjectName(f"cartQty_{p['part']}")
            self.spins[p["part"]] = spin
            form.addRow(p["part"], spin)
        lay.addLayout(form)
        box = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        box.button(QDialogButtonBox.StandardButton.Ok).setText("Prepare cart")
        box.accepted.connect(self.accept)
        box.rejected.connect(self.reject)
        lay.addWidget(box)

    def quantities(self) -> dict[str, int]:
        return {k: s.value() for k, s in self.spins.items() if s.value() > 0}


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
               "curated": MUTE, "added": MUTE, "refreshing": MUTE}


def stock_cells(st: dict[str, Any], running: bool = False) -> tuple[str, str, str]:
    """(last updated, state, tooltip) of one maker's stock for Settings ▸ Manufacturers."""
    state = st.get("state", "")
    if state == "curated":
        return (f"curated by Gusset, {st.get('curated') or '?'}", "curated · no download",
                "Gusset's own numeric limits, restated by hand from the maker's public page; its terms do not "
                "allow downloading it (docs/licenses.md)")
    if state == "added":
        return (f"added by you, {st.get('added') or '?'}", "added · no download",
                "Numbers from the maker's public pages, researched by the agent; you approved them")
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
        self.overview = QTableWidget(0, 7)
        self.overview.setObjectName("makersTable")
        self.overview.setHorizontalHeaderLabels(("Maker", "Makes", "Ships to", "Price", "Data", "Reached by",
                                                 "Account"))
        self.overview.verticalHeader().setVisible(False)
        for col in range(6):
            self.overview.horizontalHeader().setSectionResizeMode(col, QHeaderView.ResizeMode.ResizeToContents)
        self.overview.horizontalHeader().setSectionResizeMode(6, QHeaderView.ResizeMode.Stretch)
        self.overview.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.overview.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.overview.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        page = QWidget()
        pl = QVBoxLayout(page)
        intro = QLabel("A made part names its maker in its header, made(by=...). The maker's stock, tooling and "
                       "limits are the part's DFM; the agent compares them with compare_makers. Makers you added "
                       "(the Manufacturers tab's + Add manufacturer…) are yours: every project can use them.")
        intro.setWordWrap(True)
        pl.addWidget(intro)
        pl.addWidget(self.overview, 1)
        row = QHBoxLayout()
        row.addStretch(1)
        self.remove = QPushButton("Remove added maker")
        self.remove.setObjectName("removeAddedMaker")
        self.remove.setEnabled(False)
        self.remove.setToolTip("Forget a maker you added; parts that name it stop building until they name another")
        self.remove.clicked.connect(self.remove_selected)
        row.addWidget(self.remove)
        pl.addLayout(row)
        self.overview.itemSelectionChanged.connect(self._overview_selected)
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

    def _overview_selected(self) -> None:
        m = self.selected_maker()
        self.remove.setEnabled(bool(m is not None and m.origin == "added"))
        self.remove.setText(f"Remove {m.name}" if m is not None and m.origin == "added" else "Remove added maker")

    def selected_maker(self):
        rows = self.overview.selectionModel().selectedRows() if self.overview.selectionModel() else []
        return self.makers[rows[0].row()] if rows and rows[0].row() < len(self.makers) else None

    def remove_selected(self, confirm: bool = True) -> None:
        from ..makers import added, registry
        from ..processes import data

        m = self.selected_maker()
        if m is None or m.origin != "added":
            return
        if confirm:
            box = QMessageBox(self)
            box.setIcon(QMessageBox.Icon.Question)
            box.setWindowTitle(f"Remove {m.name}?")
            box.setText(f"Remove {m.name} from your makers? Every project loses it; a part that names it does not "
                        "build until it names another maker.")
            yes = box.addButton("Remove", QMessageBox.ButtonRole.DestructiveRole)
            box.addButton(QMessageBox.StandardButton.Cancel)
            box.exec()
            if box.clickedButton() is not yes:
                return
        service = self.controller.service if self.controller is not None else None
        if service is not None:
            service.remove_added_maker(m.id)
        else:
            added.remove(m.id)
            data.clear_caches()
        self.makers = list(registry.makers().values())
        self.refresh()

    def refresh(self) -> None:
        self.overview.setRowCount(len(self.makers))
        for i, m in enumerate(self.makers):
            st = m.stock_status()
            if m.origin == "added":
                data = f"added by you · {m.added}" if m.added else "added by you"
            elif not st.get("stock"):
                data = "machines" if m.kind == "homegrown" else "makers.toml (curated)"
            elif st.get("state") == "curated":
                data = f"curated · {st.get('curated') or '?'}"
            elif st.get("missing"):
                data = "not downloaded: Stock ▸ Refresh"
            else:
                data = f"{st.get('state')} · {_local_date(st['updated']) if st.get('updated') else '?'}"
            processes, process_tip = _maker_processes(m)
            combo = connection_combo(m)
            cells = (m.name, processes, ", ".join(m.ships_to) or "—", QUOTE.get(m.quote, m.quote), data,
                     _combo_width_text(combo),
                     m.account or ("none needed to quote" if m.quote == "live" else ""))
            for c, text in enumerate(cells):
                it = QTableWidgetItem(text)
                it.setToolTip((m.terms or m.homepage) if c == 0 else process_tip if c == 1 else text)
                self.overview.setItem(i, c, it)
            if combo is not None:
                self.overview.setCellWidget(i, 5, combo)
            else:
                self.overview.removeCellWidget(i, 5)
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

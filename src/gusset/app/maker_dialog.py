"""Choosing a part's manufacturer, and Settings → Manufacturers.

``MakerDialog`` (the maker chip's "Change…" in the process panel) ranks every maker for the part:
it builds the part at each one in staging (``ProjectService.compare_makers``) and shows a row per
maker with its stock, tooling, DFM there, how a price is had and its lead time; "Use <maker>"
rewrites the part's ``made(by=...)`` as one undoable step (``set_maker``). For OSH Cut and RMFG,
"Check live" asks the maker itself (``maker_quote``: its DFM findings and a price per lead time;
the first time it asks whether this project may send geometry there) and "Prepare cart…" puts the
project's parts in a cart at the maker and opens its page, where the user checks out (Gusset never
does). For the makers that quote on their own site, "Get quote ↗" exports the files they take
(``quote_files``) and opens their upload page.

``ManufacturerSettingsDialog`` lists the makers (what they make, where their data comes from and
when it was fetched; SendCutSend's catalog is downloaded here, on the user's request) and edits the
Homegrown shop: the user's machines from the templates in ``data/machines.toml``.
"""

from __future__ import annotations

import html
from typing import Any

from PySide6.QtCore import Qt, QUrl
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
        self.detail = QLabel("")
        self.detail.setObjectName("makerLiveDetail")
        self.detail.setWordWrap(True)
        self.detail.setTextFormat(Qt.TextFormat.RichText)
        self.detail.setTextInteractionFlags(Qt.TextInteractionFlag.TextBrowserInteraction)
        self.detail.linkActivated.connect(self._on_link)
        lay.addWidget(self.detail)
        # opens the maker's page in the user's browser; tests replace it
        self.open_url = lambda url: QDesktopServices.openUrl(QUrl(url))
        self.live: dict[str, dict[str, Any]] = {}  # maker -> last maker_quote result in this dialog
        buttons = QHBoxLayout()
        self.check = QPushButton("Check live")
        self.check.setObjectName("makerCheckLive")
        self.check.setToolTip("The maker checks the part itself and prices it (OSH Cut, RMFG). Asks first.")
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
            cells = (name, verdict, dfm, stock, _tooling_text(r), notes, _price_text(r), r.get("lead_time", ""))
            for c, text in enumerate(cells):
                it = QTableWidgetItem(text)
                it.setToolTip(text)
                if c in (1, 2):
                    it.setForeground(QBrush(QColor(vcolor if c == 1 else dcolor)))
                self.table.setItem(i, c, it)
        if self.rows:
            self.table.selectRow(current_row)
        self.note.setText("Makes it · check: makes it, read the notes · cannot: not without changes. Prices: OSH Cut "
                          "and RMFG check and price the part themselves (Check live); the others quote on their own "
                          "site (Get quote ↗). Hover a cell for its full text.")

    def _selected(self) -> None:
        r = self.selected()
        makes = r is not None and "does not make" not in (r.get("reason") or "")
        live = makes and r.get("quote") == "live"
        self.check.setVisible(bool(live))
        self.cart.setVisible(bool(live))
        self.getquote.setVisible(bool(makes and r.get("quote") == "upload"))
        if r is None:
            self.use.setEnabled(False)
            self.use.setText("Use…")
            self.detail.setText("")
            return
        if live:
            self.cart.setText(f"Prepare {r['name']} cart…")
        self.use.setText(f"Use {r['name']}")
        self.use.setEnabled(not r.get("current") and makes)
        self.show_detail(r["maker"])

    # ------------------------------------------------------------------ live
    def _row(self, maker: str) -> dict[str, Any] | None:
        return next((r for r in self.rows if r["maker"] == maker), None)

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
        r = self._row(maker)
        if r is None:
            return
        if r.get("quote") == "upload":
            self.detail.setText(f"{html.escape(r['name'])} quotes on its own site: Get quote ↗ exports the files it "
                                "takes and opens its upload page.")
            return
        if r.get("quote") != "live":
            self.detail.setText("")
            return
        got = self.live.get(maker) or r.get("live")
        consent = self.controller.service.live_consent().get(maker) if self.controller.service else None
        state = {True: f"Live checks at {html.escape(r['name'])} are on for this project · "
                       "<a href='live:off'>turn off</a>",
                 False: f"Live checks at {html.escape(r['name'])} are off for this project (Check live asks again)",
                 None: f"Check live sends the part to {html.escape(r['name'])} (it asks first)"}[consent]
        if not got:
            self.detail.setText(f"<span style='color:{MUTE}'>{state}</span>")
            return
        lines = []
        price = got.get("price") or {}
        when = str(got.get("at", ""))[:16].replace("T", " ")
        stale = f" <b style='color:{AMBER}'>stale: the part changed since; Check live again</b>" if got.get("stale") else ""
        head = f"<b>{html.escape(r['name'])}</b> checked it {html.escape(when)} UTC" + stale
        lines.append(head)
        if price.get("options"):
            opts = " · ".join(f"{html.escape(str(o.get('name')))} {_money(o['total'])}"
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
        lines.append(f"<span style='color:{MUTE}'>{state}</span>")
        self.detail.setText("<br>".join(lines))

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
        if r is None or service is None or not self._consent(r["maker"], r["name"], self.part):
            return
        maker = r["maker"]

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
                self.table.setItem(i, 6, QTableWidgetItem(_price_text(row)))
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
        r = self.selected()
        service = self.controller.service
        if r is None or service is None:
            return
        self.controller.run_async(service.set_maker, self.part, r["maker"], busy=f"Switching to {r['name']}…")
        self.accept()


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
        bar = QHBoxLayout()
        bar.addStretch(1)
        self.update_scs = QPushButton("Update SendCutSend catalog")
        self.update_scs.setObjectName("updateSendCutSend")
        self.update_scs.setToolTip("Downloads SendCutSend's public agent catalog (sendcutsend-catalog.json and "
                                   "-specs.json) to this machine; SendCutSend's terms bar shipping it with Gusset.")
        self.update_scs.clicked.connect(self._update_scs)
        bar.addWidget(self.update_scs)
        pl.addLayout(bar)
        self.tabs.addTab(page, "Makers")
        self.shop = ShopPage()
        self.tabs.addTab(self.shop, "Homegrown")
        self.makers = list(registry.makers().values())
        self.refresh()
        if select == "homegrown":
            self.tabs.setCurrentWidget(self.shop)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Close)
        buttons.accepted.connect(self.save)
        buttons.rejected.connect(self.reject)
        lay.addWidget(buttons)

    def refresh(self) -> None:
        self.overview.setRowCount(len(self.makers))
        for i, m in enumerate(self.makers):
            st = m.stock_status()
            if not st.get("stock"):
                data = "machines" if m.kind == "homegrown" else "makers.toml"
            elif st.get("missing"):
                data = "not downloaded: Update"
            else:
                data = f"{'downloaded' if st.get('runtime') else 'built in'} · {st.get('fetched') or '?'}"
            cells = (m.name, ", ".join(p.replace("_", " ") for p in m.processes), ", ".join(m.ships_to) or "—",
                     QUOTE.get(m.quote, m.quote), data, m.account or ("none needed to quote" if m.quote == "live" else ""))
            for c, text in enumerate(cells):
                it = QTableWidgetItem(text)
                it.setToolTip(m.terms if c == 0 else text)
                self.overview.setItem(i, c, it)

    def _update_scs(self) -> None:
        from ..makers import sendcutsend
        from ..processes import data

        def run():
            if self.controller is not None and self.controller.service is not None:
                return self.controller.service.update_maker_data("sendcutsend")
            out = sendcutsend.update()
            data.clear_caches()
            return out

        if self.controller is not None:
            self.controller.run_async(run, busy="Updating SendCutSend's catalog…", on_done=lambda _o: self.refresh())
        else:
            run()
            self.refresh()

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

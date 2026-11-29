"""Components panel (Ctrl+Shift+K): search the built-in catalog and drop parts in, the McMaster
path where the user downloads the STEP themselves, the project's imported STEP components, and My
library.

Sections, as in the agreed mockup:

* BUILT-IN · PARAMETRIC · OFFLINE - ranked catalog results with size and specs, a choice (length,
  seals) and Drop in; the top result's McMaster order term as text.
* MCMASTER-CARR · YOU DOWNLOAD - "Search McMaster for this ↗" opens the user's own browser at a
  search URL (QDesktopServices); Gusset never requests mcmaster.com. A drop zone for STEP files
  (also "Choose STEP file…"); an opt-in Downloads watcher (off by default) that only offers new
  .step/.stp files and asks before importing.
* IN THIS PROJECT - STEP components the project imported: Drop in, Add to My library (refused
  for McMaster downloads, with the reason).
* MY LIBRARY - the user's own STEP parts across projects: Drop in copies one into the project.
"""

from __future__ import annotations

import html
from pathlib import Path
from typing import Any

from PySide6.QtCore import QFileSystemWatcher, QSettings, QStandardPaths, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from ..catalog import library, mcmaster
from ..catalog.search import search
from .panels import MUTE

STEP_SUFFIXES = (".step", ".stp")
SETTING_WATCH = "catalog/watch_downloads"
SPEC_ORDER = ("bore", "od", "width", "thread", "length", "shaft", "frame", "flange", "torque_nm", "slot",
              "load_dynamic_kn", "id", "cross_section", "head", "hole")
SPEC_LABEL = {"bore": "bore", "od": "OD", "width": "W", "thread": "", "length": "L", "shaft": "shaft",
              "frame": "NEMA", "flange": "flange", "torque_nm": "N·m", "slot": "slot", "load_dynamic_kn": "C kN",
              "id": "ID", "cross_section": "cs", "head": "head", "hole": "hole"}


def spec_text(specs: dict[str, Any], limit: int = 5) -> str:
    """'10×26×8 · C 4.75 kN' style text for a result row."""
    if all(k in specs for k in ("bore", "od", "width")):
        main = f"{specs['bore']:g}×{specs['od']:g}×{specs['width']:g}"
        rest = [f"C {specs['load_dynamic_kn']:g} kN"] if specs.get("load_dynamic_kn") else []
        return " · ".join([main, *rest])
    bits = []
    for k in SPEC_ORDER:
        v = specs.get(k)
        if v in (None, "") or k == "lengths":
            continue
        label = SPEC_LABEL.get(k, k)
        if isinstance(v, (int, float)):
            unit = "" if k in ("frame", "torque_nm", "load_dynamic_kn") else " mm"
            bits.append(f"{label} {v:g}{unit}".strip() if k != "torque_nm" else f"{v:g} N·m")
        else:
            bits.append(f"{label} {v}".strip())
        if len(bits) >= limit:
            break
    return " · ".join(bits)


def section_label(text: str) -> QLabel:
    lab = QLabel(text)
    lab.setObjectName("sectionLabel")
    lab.setStyleSheet(f"color:{MUTE}; font-size:10px; letter-spacing:1px; font-weight:600; padding-top:8px")
    return lab


class ResultRow(QFrame):
    dropRequested = Signal(str, dict)  # entry id, choices

    def __init__(self, result: dict[str, Any], primary: bool, parent: QWidget | None = None):
        super().__init__(parent)
        self.result = result
        self.setObjectName("resultRow")
        self.setStyleSheet("QFrame#resultRow { border-bottom:1px solid #e6e3dc; } QLabel { background:transparent; }")
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 4, 0, 4)
        row.setSpacing(6)
        text = QVBoxLayout()
        text.setSpacing(0)
        self.title = QLabel(f"<b>{html.escape(result['title'])}</b>&nbsp;<span style='color:{MUTE}'>"
                            f"{html.escape(spec_text(result.get('specs') or {}))}</span>")
        self.title.setTextFormat(Qt.TextFormat.RichText)
        self.title.setWordWrap(True)
        self.title.setToolTip(f"{result['description']}\n{result['id']}\norder as: McMaster "
                              f"\"{result['order_as']['search']}\"")
        self.family = QLabel(html.escape(result["family_title"]))
        self.family.setStyleSheet(f"color:{MUTE}; font-size:11px")
        text.addWidget(self.title)
        text.addWidget(self.family)
        row.addLayout(text, 1)
        self.choice_key = None
        self.choice = None
        choices = result.get("choices") or {}
        for key in ("length", "seal"):
            if key in choices and len(choices[key]) > 1:
                self.choice_key = key
                self.choice = QComboBox()
                self.choice.setObjectName(f"choice_{key}")
                for v in choices[key]:
                    self.choice.addItem(f"{v:g}" if isinstance(v, (int, float)) else str(v), v)
                current = (result.get("choices_used") or {}).get(key, (result.get("defaults") or {}).get(key))
                idx = self.choice.findData(current)
                self.choice.setCurrentIndex(max(idx, 0))
                self.choice.currentIndexChanged.connect(self._retitle)
                self.choice.setToolTip(key)
                row.addWidget(self.choice)
                break
        self.drop = QPushButton("Drop in")
        self.drop.setObjectName("dropInPrimary" if primary else "dropIn")
        self.drop.clicked.connect(lambda: self.dropRequested.emit(result["id"], self.choices()))
        row.addWidget(self.drop)

    def choices(self) -> dict[str, Any]:
        out = dict(self.result.get("choices_used") or {})
        if self.choice is not None:
            out[self.choice_key] = self.choice.currentData()
        return out

    def _retitle(self) -> None:
        from ..catalog.index import entry

        try:
            e = entry(self.result["id"])
            title = e.title(self.choices())
        except ValueError:
            return
        self.title.setText(f"<b>{html.escape(title)}</b>&nbsp;<span style='color:{MUTE}'>"
                           f"{html.escape(spec_text(e.spec_table(self.choices())))}</span>")


class DropZone(QFrame):
    filesDropped = Signal(list)

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("dropZone")
        self.setAcceptDrops(True)
        self.setStyleSheet("QFrame#dropZone { border:1.5px dashed #2f6fde; border-radius:8px; background:#f7f9fe; }"
                           "QFrame#dropZone[hover=\"true\"] { background:#e6eefc; } QLabel { background:transparent; }")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 8, 10, 8)
        lab = QLabel("Drop a STEP here, or Gusset picks it up from Downloads.<br><span style='font-size:11px'>"
                     "It asks for the part number and stores it in this project only.</span>")
        lab.setTextFormat(Qt.TextFormat.RichText)
        lab.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lab.setWordWrap(True)
        lab.setStyleSheet("color:#2f6fde")
        lay.addWidget(lab)

    @staticmethod
    def step_paths(mime) -> list[str]:
        # native paths (Qt gives forward slashes on Windows)
        return [str(Path(u.toLocalFile())) for u in mime.urls() if u.isLocalFile()
                and u.toLocalFile().lower().endswith(STEP_SUFFIXES)] if mime.hasUrls() else []

    def dragEnterEvent(self, event) -> None:  # noqa: N802
        if self.step_paths(event.mimeData()):
            self.setProperty("hover", True)
            self.style().polish(self)
            event.acceptProposedAction()

    def dragLeaveEvent(self, event) -> None:  # noqa: N802
        self.setProperty("hover", False)
        self.style().polish(self)

    def dropEvent(self, event) -> None:  # noqa: N802
        self.setProperty("hover", False)
        self.style().polish(self)
        paths = self.step_paths(event.mimeData())
        if paths:
            event.acceptProposedAction()
            self.filesDropped.emit(paths)


class ImportDialog(QDialog):
    """Asks for the vendor, part number and description of a STEP file (prefilled from a McMaster
    file name), and the component's name. McMaster files stay in this project."""

    VENDORS = (("McMaster-Carr", "mcmaster"), ("Another vendor", "other"), ("My own part", "own"))

    def __init__(self, path: str, taken: set[str] | None = None, parent: QWidget | None = None):
        super().__init__(parent)
        from ..catalog.tools import _slug

        self.setWindowTitle("Import STEP")
        self.setObjectName("importDialog")
        self.path = path
        guess = mcmaster.from_filename(path)
        form = QFormLayout(self)
        form.addRow(QLabel(f"<b>{html.escape(Path(path).name)}</b>"))
        self.vendor = QComboBox()
        for label, key in self.VENDORS:
            self.vendor.addItem(label, key)
        self.vendor.setCurrentIndex(0 if guess["part_number"] else 2)
        self.vendor_name = QLineEdit()
        self.vendor_name.setPlaceholderText("vendor name, e.g. misumi")
        self.part_number = QLineEdit(guess["part_number"] or "")
        self.part_number.setPlaceholderText("e.g. 91290A115")
        self.description = QLineEdit(guess["description"] or Path(path).stem)
        base = (f"mcmaster_{guess['part_number']}" if guess["part_number"] else guess["description"] or Path(path).stem)
        name = _slug(base)
        n = 1
        while taken and name in taken:
            n += 1
            name = f"{_slug(base)}_{n}"
        self.name = QLineEdit(name)
        self.url = QLabel()
        self.url.setStyleSheet(f"color:{MUTE}; font-size:11px")
        self.url.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.note = QLabel()
        self.note.setWordWrap(True)
        self.note.setStyleSheet(f"color:{MUTE}; font-size:11px")
        form.addRow("Vendor", self.vendor)
        form.addRow("Vendor name", self.vendor_name)
        form.addRow("Part number", self.part_number)
        form.addRow("Description", self.description)
        form.addRow("Component", self.name)
        form.addRow("Product page", self.url)
        form.addRow(self.note)
        self.error = QLabel()
        self.error.setStyleSheet("color:#b3261e")
        form.addRow(self.error)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Import")
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)
        self.buttons = buttons
        form.addRow(buttons)
        self.vendor.currentIndexChanged.connect(self._refresh)
        self.part_number.textChanged.connect(self._refresh)
        self._refresh()

    def _refresh(self) -> None:
        key = self.vendor.currentData()
        self.vendor_name.setEnabled(key == "other")
        pn = self.part_number.text().strip()
        if key == "mcmaster":
            self.url.setText(mcmaster.product_url(pn) if pn else "(from the part number)")
            self.note.setText("McMaster's terms: the model is for deciding whether to buy. It is stored in this "
                              "project only, never in a shared cache or My library.")
        else:
            self.url.setText("")
            self.note.setText("Stored in this project; add it to My library to use it in other projects.")

    def values(self) -> dict[str, Any]:
        key = self.vendor.currentData()
        vendor = {"mcmaster": "mcmaster", "own": "own"}.get(key) or (self.vendor_name.text().strip().lower() or "other")
        return {"path": self.path, "name": self.name.text().strip() or None, "vendor": vendor,
                "part_number": self.part_number.text().strip() or None,
                "description": self.description.text().strip() or None}

    def _accept(self) -> None:
        v = self.values()
        if v["vendor"] == "mcmaster" and not v["part_number"]:
            self.error.setText("A McMaster download needs its part number.")
            return
        if not v["description"]:
            self.error.setText("Give a short description.")
            return
        self.accept()


class ComponentsPanel(QWidget):
    """See the module docstring."""

    dropInRequested = Signal(str, dict)  # catalog entry id, choices
    placeRequested = Signal(str)  # a project component or "lib:<name>"
    importRequested = Signal(str)  # a STEP path (the window asks for the details)
    addToLibraryRequested = Signal(str)  # a project component

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("componentsPanel")
        self.rows: list[ResultRow] = []
        self.results: list[dict[str, Any]] = []
        self.project_rows: dict[str, QFrame] = {}
        self.library_rows: dict[str, QFrame] = {}
        self.opened_urls: list[str] = []  # what "Search McMaster" opened (tests read it)
        self.offered: list[str] = []  # Downloads files offered for import
        self._seen_downloads: set[str] = set()
        self.target_text = ""

        outer = QVBoxLayout(self)
        outer.setContentsMargins(8, 8, 8, 8)
        outer.setSpacing(4)
        self.search_box = QLineEdit()
        self.search_box.setObjectName("catalogSearch")
        self.search_box.setPlaceholderText("Search: deep groove bearing 10 mm bore sealed, M4 x 12 socket head, nema 17")
        self.search_box.setClearButtonEnabled(True)
        outer.addWidget(self.search_box)
        self.target = QLabel()
        self.target.setObjectName("dropTarget")
        self.target.setWordWrap(True)
        self.target.setStyleSheet(f"color:{MUTE}; font-size:11px")
        outer.addWidget(self.target)

        body = QWidget()
        self.body = QVBoxLayout(body)
        self.body.setContentsMargins(0, 0, 4, 0)
        self.body.setSpacing(2)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setWidget(body)
        outer.addWidget(scroll, 1)

        self.body.addWidget(section_label("BUILT-IN · PARAMETRIC · OFFLINE"))
        self.results_box = QVBoxLayout()
        self.results_box.setSpacing(0)
        self.body.addLayout(self.results_box)
        self.empty = QLabel()
        self.empty.setWordWrap(True)
        self.empty.setStyleSheet(f"color:{MUTE}; font-size:11px")
        self.body.addWidget(self.empty)
        self.order = QLabel()
        self.order.setObjectName("orderAs")
        self.order.setWordWrap(True)
        self.order.setStyleSheet(f"color:{MUTE}; font-size:11px; padding:2px 0 6px 0")
        self.body.addWidget(self.order)

        self.body.addWidget(section_label("MCMASTER-CARR · YOU DOWNLOAD"))
        mrow = QHBoxLayout()
        self.mcmaster_button = QPushButton("Search McMaster for this ↗")
        self.mcmaster_button.setObjectName("searchMcMaster")
        self.mcmaster_button.setFlat(True)
        self.mcmaster_button.setStyleSheet("QPushButton { color:#2f6fde; text-align:left; padding:2px 0; border:0; }"
                                           " QPushButton:disabled { color:#b8b5ad; }")
        self.mcmaster_button.setToolTip("Opens McMaster's search in your own browser. Gusset never fetches McMaster.")
        self.mcmaster_button.clicked.connect(self.search_mcmaster)
        mrow.addWidget(self.mcmaster_button)
        mrow.addStretch(1)
        hint = QLabel("opens your browser")
        hint.setStyleSheet(f"color:{MUTE}; font-size:11px")
        mrow.addWidget(hint)
        self.body.addLayout(mrow)
        self.drop_zone = DropZone()
        self.drop_zone.filesDropped.connect(lambda paths: [self.importRequested.emit(p) for p in paths])
        self.body.addWidget(self.drop_zone)
        frow = QHBoxLayout()
        self.choose_button = QPushButton("Choose STEP file…")
        self.choose_button.clicked.connect(self._choose_file)
        frow.addWidget(self.choose_button)
        frow.addStretch(1)
        self.body.addLayout(frow)
        self.watch = QCheckBox("Pick up new STEP files from Downloads (asks first)")
        self.watch.setObjectName("watchDownloads")
        self.watch.setStyleSheet("font-size:11px")
        self.body.addWidget(self.watch)
        self.offer = QFrame()
        self.offer.setObjectName("downloadOffer")
        self.offer.setStyleSheet("QFrame#downloadOffer { background:#fff6e5; border:1px solid #e7b98a; border-radius:6px; }"
                                 " QLabel { background:transparent; }")
        orow = QHBoxLayout(self.offer)
        orow.setContentsMargins(8, 4, 8, 4)
        self.offer_text = QLabel()
        self.offer_text.setWordWrap(True)
        orow.addWidget(self.offer_text, 1)
        self.offer_import = QPushButton("Import…")
        self.offer_import.clicked.connect(self._take_offer)
        self.offer_ignore = QPushButton("Ignore")
        self.offer_ignore.clicked.connect(self._drop_offer)
        orow.addWidget(self.offer_import)
        orow.addWidget(self.offer_ignore)
        self.offer.hide()
        self.body.addWidget(self.offer)

        self.body.addWidget(section_label("IN THIS PROJECT · STEP IMPORTS"))
        self.project_box = QVBoxLayout()
        self.project_box.setSpacing(0)
        self.body.addLayout(self.project_box)
        self.project_empty = QLabel("No imported STEP components yet.")
        self.project_empty.setStyleSheet(f"color:{MUTE}; font-size:11px")
        self.body.addWidget(self.project_empty)
        self.library_message = QLabel()
        self.library_message.setObjectName("libraryMessage")
        self.library_message.setWordWrap(True)
        self.library_message.setStyleSheet("font-size:11px; color:#b3261e")
        self.library_message.hide()
        self.body.addWidget(self.library_message)

        self.body.addWidget(section_label("MY LIBRARY"))
        self.library_box = QVBoxLayout()
        self.library_box.setSpacing(0)
        self.body.addLayout(self.library_box)
        self.library_empty = QLabel()
        self.library_empty.setWordWrap(True)
        self.library_empty.setStyleSheet(f"color:{MUTE}; font-size:11px")
        self.body.addWidget(self.library_empty)
        self.body.addStretch(1)

        self._timer = QTimer(self, singleShot=True, interval=150)
        self._timer.timeout.connect(self.run_search)
        self.search_box.textChanged.connect(lambda _t: self._timer.start())
        self.search_box.returnPressed.connect(self.run_search)

        self.watcher = QFileSystemWatcher(self)
        self.watcher.directoryChanged.connect(self._downloads_changed)
        settings = QSettings("Gusset", "Gusset")
        on = str(settings.value(SETTING_WATCH, "false")).lower() == "true"
        self.watch.setChecked(on)
        self.watch.toggled.connect(self.set_watch_downloads)
        self.set_watch_downloads(on, save=False)
        self.set_target(None)
        self.run_search()
        self.refresh_library()

    # ------------------------------------------------------------------ search
    def run_search(self) -> None:
        query = self.search_box.text().strip()
        for r in self.rows:
            self.results_box.removeWidget(r)
            r.deleteLater()
        self.rows = []
        self.results = search(query, limit=8) if query else []
        for i, res in enumerate(self.results):
            row = ResultRow(res, primary=i == 0)
            row.dropRequested.connect(self.dropInRequested)
            self.results_box.addWidget(row)
            self.rows.append(row)
        if not query:
            self.empty.setText("Type what you need: a bearing, a screw, a motor, an extrusion …")
            self.order.setText("")
        elif not self.results:
            self.empty.setText("Nothing in the built-in catalog. Search McMaster below, download the STEP and drop it here.")
            self.order.setText("")
        else:
            top = self.results[0]
            if top.get("unmatched"):
                self.empty.setText(f"No exact match ({html.escape(', '.join(top['unmatched']))}); the nearest are listed. "
                                   "For the exact part, search McMaster below and drop its STEP here.")
            else:
                self.empty.setText("")
            self.order.setText(f"Order as: McMaster search \"{html.escape(top['order_as']['search'])}\" · stored as text "
                               "in the BOM")
        self.mcmaster_button.setEnabled(bool(query))
        self.empty.setVisible(bool(self.empty.text()))

    def mcmaster_term(self) -> str:
        query = self.search_box.text().strip()
        top = self.results[0] if self.results else None
        return top["order_as"]["search"] if top and not top.get("unmatched") else query

    def search_mcmaster(self) -> None:
        """Open McMaster's search for the query in the user's own browser (never fetched by Gusset)."""
        term = self.mcmaster_term()
        if not term:
            return
        url = mcmaster.search_url(term)
        self.opened_urls.append(url)
        QDesktopServices.openUrl(QUrl(url))

    def result_text(self) -> str:
        return "\n".join(f"{r['title']} · {spec_text(r.get('specs') or {})} · {r['family_title']}" for r in self.results)

    # ------------------------------------------------------------------ target
    def set_target(self, ref: dict[str, Any] | None, label: str = "") -> None:
        """What Drop in mates the new part with (the selection's face, edge or frame)."""
        self.target_ref = ref
        self.target_text = label
        if ref:
            self.target.setText(f"Drop in mates with the selection: <b>{html.escape(label)}</b>")
        else:
            self.target.setText("Drop in adds it beside the assembly. Select a face of a component first to mate it there.")

    # ------------------------------------------------------------------ project and library
    def set_project_components(self, items: list[dict[str, Any]]) -> None:
        """The project's imported STEP components (with Drop in and Add to My library)."""
        for w in self.project_rows.values():
            self.project_box.removeWidget(w)
            w.deleteLater()
        self.project_rows = {}
        for item in items:
            prov = item.get("provenance") or {}
            if prov.get("kind") != "bought" or prov.get("library"):
                continue
            row = QFrame()
            row.setObjectName("projectRow")
            lay = QHBoxLayout(row)
            lay.setContentsMargins(0, 3, 0, 3)
            who = (f"McMaster {prov.get('part_number')}" if prov.get("vendor") == "mcmaster"
                   else f"{prov.get('vendor')} {prov.get('part_number') or ''}".strip())
            lab = QLabel(f"<b>{html.escape(item['name'])}</b> <span style='color:{MUTE}'>"
                         f"{html.escape(who)} · {html.escape(spec_text(prov.get('spec') or {}, 3))}</span>")
            lab.setTextFormat(Qt.TextFormat.RichText)
            lab.setWordWrap(True)
            lab.setToolTip(prov.get("description", ""))
            lay.addWidget(lab, 1)
            drop = QPushButton("Drop in")
            drop.setObjectName("projectDropIn")
            drop.clicked.connect(lambda _=False, n=item["name"]: self.placeRequested.emit(n))
            add = QPushButton("Add to library")
            add.setObjectName("addToLibrary")
            if prov.get("vendor") == "mcmaster":
                add.setToolTip("McMaster's terms keep its CAD in the project it was downloaded for: it cannot go into "
                               "My library")
            add.clicked.connect(lambda _=False, n=item["name"]: self.addToLibraryRequested.emit(n))
            lay.addWidget(drop)
            lay.addWidget(add)
            self.project_box.addWidget(row)
            self.project_rows[item["name"]] = row
        self.project_empty.setVisible(not self.project_rows)

    def show_library_message(self, text: str, error: bool = True) -> None:
        self.library_message.setStyleSheet(f"font-size:11px; color:{'#b3261e' if error else '#3d7a3a'}")
        self.library_message.setText(text)
        self.library_message.setVisible(bool(text))

    def refresh_library(self) -> None:
        for w in self.library_rows.values():
            self.library_box.removeWidget(w)
            w.deleteLater()
        self.library_rows = {}
        for e in library.entries():
            row = QFrame()
            row.setObjectName("libraryRow")
            lay = QHBoxLayout(row)
            lay.setContentsMargins(0, 3, 0, 3)
            when = f" (added {e['added']})" if e.get("added") else ""
            text = e.get("error") or f"{e.get('description', '')}{when}"
            lab = QLabel(f"<b>{html.escape(e['name'])}</b> <span style='color:{MUTE}'>{html.escape(text)}</span>")
            lab.setTextFormat(Qt.TextFormat.RichText)
            lab.setWordWrap(True)
            lay.addWidget(lab, 1)
            drop = QPushButton("Drop in")
            drop.setObjectName("libraryDropIn")
            drop.setEnabled(not e.get("error"))
            drop.clicked.connect(lambda _=False, n=e["name"]: self.placeRequested.emit(f"lib:{n}"))
            lay.addWidget(drop)
            self.library_box.addWidget(row)
            self.library_rows[e["name"]] = row
        self.library_empty.setText("" if self.library_rows else
                                   f"Your own STEP parts, for every project ({library.library_dir()}). Add one from "
                                   "IN THIS PROJECT above.")
        self.library_empty.setVisible(not self.library_rows)

    # ------------------------------------------------------------------ files
    def _choose_file(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Import a STEP file", str(Path.home()), "STEP (*.step *.stp *.STEP *.STP)")
        if path:
            self.importRequested.emit(path)

    @staticmethod
    def downloads_dir() -> Path:
        loc = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DownloadLocation)
        return Path(loc) if loc else Path.home() / "Downloads"

    def set_watch_downloads(self, on: bool, save: bool = True, folder: Path | None = None) -> None:
        """Opt-in: watch Downloads for new STEP files; only files that appear after it is turned on
        are offered, and only after asking."""
        if save:
            QSettings("Gusset", "Gusset").setValue(SETTING_WATCH, "true" if on else "false")
        if self.watcher.directories():
            self.watcher.removePaths(self.watcher.directories())
        if not on:
            self._drop_offer()
            return
        folder = folder or self.downloads_dir()
        if folder.is_dir():
            self._seen_downloads = {str(p) for p in folder.iterdir() if p.suffix.lower() in STEP_SUFFIXES}
            self.watcher.addPath(str(folder))

    def _downloads_changed(self, folder: str) -> None:
        if not self.watch.isChecked():
            return
        new = [p for p in sorted(Path(folder).iterdir(), key=lambda p: p.stat().st_mtime)
               if p.suffix.lower() in STEP_SUFFIXES and str(p) not in self._seen_downloads and p.is_file()]
        for p in new:
            self._seen_downloads.add(str(p))
            self.offered.append(str(p))
        if self.offered:
            self._show_offer()

    def _show_offer(self) -> None:
        path = self.offered[-1]
        self.offer_text.setText(f"New STEP in Downloads: <b>{html.escape(Path(path).name)}</b>. Import it into this project?")
        self.offer.show()

    def _take_offer(self) -> None:
        if self.offered:
            path = self.offered.pop()
            self.offer.hide()
            self.importRequested.emit(path)
            if self.offered:
                self._show_offer()

    def _drop_offer(self) -> None:
        self.offered.clear()
        self.offer.hide()

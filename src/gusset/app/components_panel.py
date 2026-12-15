"""Components panel (Ctrl+Shift+K): search every catalog at once and drop parts in, the vendors
(McMaster-Carr and addons: their search, lookup and STEP downloads), the project's imported STEP components,
and My library.

Sections, as in the agreed mockups:

* One group per catalog (``catalog/sources.py``), in the catalogs' order, each with its own results; every row
  starts with the part's image (56 px; ``ThumbLoader`` fills it in when ready, a placeholder until then or when
  there is none): a built-in entry's render from the kernel worker (cached in the user's cache folder), a local
  catalog part's image file or URL, a browser-mode agentic catalog's image the background browser fetched (in
  memory only); McMaster-Carr's rows keep the placeholder:
  - BD_WAREHOUSE · BUILT-IN · PARAMETRIC · OFFLINE - ranked catalog results with size and specs, a choice
    (length, seals) and Drop in; the top result's McMaster order term as text;
  - MY LIBRARY and the user's local catalogs - searched as the user types; each hit drops in (a catalog entry,
    a STEP file) or opens its exact product page;
  - catalogs searched on Enter, all at once, in the background: a vendor catalog (McMaster-Carr: McMaster's own
    search through mcmaster-cli) shows its parts with part number, price basis and specs, chips for the product
    families a broad search spans (a click shows that family's parts), value chips per spec column that narrow the
    family's rows in memory (``catalog/spec_filters.py``) and Get STEP by part number; an agentic
    catalog shows what its search agent is reading, Stop, then its parts. Each part has Open ↗ (its exact
    product page, in the user's own browser) and Drop in (the vendor's STEP download, or the catalog's entry or
    file). The catalogs the agent adds to the user's folder appear without a restart.
* One section per registered vendor (``gusset.vendors``) that no vendor catalog covers: the API status
  (Settings → Vendors) and, when the API is configured, "Get STEP" by part number; a vendor whose API searches
  lists its results. Notices: a vendor model missing from the
  project (git-ignored CAD) offers a re-fetch; a part that left the project offers to release its
  API subscription.
* STEP FILES - a drop zone for STEP files the user downloaded elsewhere (also "Choose STEP
  file…"); an opt-in Downloads watcher (off by default) that only offers new .step/.stp files and
  asks before importing.
* IN THIS PROJECT - STEP components the project imported: Drop in, Add to My library (refused,
  with the reason, for a vendor whose policy keeps its CAD in the project, such as McMaster).
* MY LIBRARY - the user's own STEP parts across projects: Drop in copies one into the project.
"""

from __future__ import annotations

import html
import threading
from pathlib import Path
from typing import Any

from PySide6.QtCore import QFileSystemWatcher, QObject, QPointF, QRectF, QStandardPaths, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QButtonGroup,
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

from .. import vendors
from ..catalog import library, spec_filters
from ..catalog.search import search
from ..vendors.base import ORIGIN_DROPPED, Vendor
from .agent_panel import FlowLayout
from .panels import MUTE
from .settings import app_settings
from .theme import (
    ACCENT,
    ACCENT_SOFT,
    ACCENT_TINT,
    BORDER_SOFT,
    ERROR,
    NOTICE_BG,
    NOTICE_BORDER,
    OK,
    ON_ACCENT,
    SURFACE_ALT,
    WARN,
)

STEP_SUFFIXES = (".step", ".stp")
THUMB = 56  # a result's image, px (logical)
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
    if not bits:  # a vendor's own columns (McMaster's "Thread Size", "Length"…): its names, in its order
        bits = [f"{k} {v}" for k, v in specs.items() if v not in (None, "")][:limit]
    return " · ".join(bits)


def _breakable(path: str) -> str:
    """A long path that may wrap after each separator (a zero-width space)."""
    return path.replace("/", "/\u200b").replace("\\", "\\\u200b")


def section_label(text: str) -> QLabel:
    lab = QLabel(text)
    lab.setObjectName("sectionLabel")
    lab.setWordWrap(True)  # wide fonts and a narrow dock: wrap at the " · "
    lab.setProperty("smallText", True)
    lab.setStyleSheet(f"color:{MUTE}; letter-spacing:1px; font-weight:600; padding-top:8px")
    return lab


class Thumb(QWidget):
    """A result's image at the left of its row: a placeholder (an outlined box) until ``ThumbLoader`` sets it, and
    for a part that has none (McMaster-Carr's, My library's)."""

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("resultThumb")
        self.setFixedSize(THUMB, THUMB)
        self.key: str | None = None
        self.image: QImage | None = None
        self.why = ""  # why there is no image (the tooltip)

    @property
    def has_image(self) -> bool:
        return self.image is not None

    def set_image(self, image: QImage | None, why: str = "") -> None:
        self.image = image
        self.why = why
        self.setToolTip(why)
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        box = QRectF(0.5, 0.5, THUMB - 1, THUMB - 1)
        frame = QPainterPath()
        frame.addRoundedRect(box, 5, 5)
        p.fillPath(frame, QColor(SURFACE_ALT))
        p.setPen(QPen(QColor(BORDER_SOFT), 1))
        p.drawPath(frame)
        if self.image is not None and not self.image.isNull():
            p.setClipPath(frame)
            img = self.image
            ratio = img.devicePixelRatio() or 1.0
            w, h = img.width() / ratio, img.height() / ratio  # logical size: at most THUMB, never enlarged
            k = min(1.0, (THUMB - 4) / max(w, 1), (THUMB - 4) / max(h, 1))
            p.drawImage(QRectF((THUMB - w * k) / 2, (THUMB - h * k) / 2, w * k, h * k), img)
        else:  # an outlined box, in the muted colour
            c = QColor(MUTE)
            c.setAlphaF(0.55)
            p.setPen(QPen(c, 1.2))
            m, s = THUMB / 2, THUMB * 0.2
            top = [QPointF(m, m - s), QPointF(m + s, m - s / 2), QPointF(m, m), QPointF(m - s, m - s / 2)]
            p.drawPolygon(top)
            p.drawLine(top[3], QPointF(m - s, m + s / 2))
            p.drawLine(top[1], QPointF(m + s, m + s / 2))
            p.drawLine(top[2], QPointF(m, m + s))
            p.drawLine(QPointF(m - s, m + s / 2), QPointF(m, m + s))
            p.drawLine(QPointF(m + s, m + s / 2), QPointF(m, m + s))
        p.end()


class ThumbLoader(QObject):
    """Fills the rows' images in the background, so the panel stays live: a built-in entry's render (the kernel
    worker; read from the user's cache when it was rendered before), a local catalog part's file or https image
    (``images.fetch``, kept in memory), an agentic catalog's image the background browser fetched (memory). One
    thread for the kernel's renders and one for files and downloads; a request whose rows are gone is skipped.
    Without a kernel (``set_kernel``) built-in rows keep the placeholder."""

    ready = Signal(str, QImage)
    failed = Signal(str, str)

    def __init__(self, parent: QObject | None = None):
        super().__init__(parent)
        import queue

        self.kernel = None
        self.ratio = 2.0  # rendered sharp for a 2x screen
        self.cache: dict[str, QImage] = {}
        self.failures: dict[str, str] = {}
        self.waiting: dict[str, list[Thumb]] = {}
        self.live: set[str] = set()  # keys a row still shows (read by the threads)
        self.pending: dict[str, tuple[str, Any]] = {}  # key -> (lane, job), queued or running
        self.queues = {"kernel": queue.Queue(), "io": queue.Queue()}
        self.threads: dict[str, Any] = {}
        self.closed = False
        self.ready.connect(self._ready)
        self.failed.connect(self._failed)

    # -------------------------------------------------------------- requests (UI thread)
    def show_builtin(self, thumb: Thumb, entry_id: str, choices: dict[str, Any]) -> None:
        from ..catalog import images

        try:
            path = images.thumbnail_path(entry_id, choices)
        except ValueError as exc:
            thumb.set_image(None, str(exc))
            return
        if path.is_file():
            self._show(thumb, f"file:{path}", "io", lambda: path.read_bytes())
            return
        if self.kernel is None:
            self._release(thumb)
            thumb.set_image(None, "")
            return
        kernel = self.kernel

        def render() -> bytes:
            kernel.catalog_thumbnail(entry_id, choices, path)
            return path.read_bytes()

        self._show(thumb, f"file:{path}", "kernel", render)

    def show_hit(self, thumb: Thumb, hit: dict[str, Any]) -> None:
        """A hit of a catalog other than the built-in one: its ``image`` (a file, a local catalog's URL, or an
        agentic catalog's image in memory), else the placeholder."""
        from ..catalog import images, sources

        image = str(hit.get("image") or "")
        if not image:
            self._release(thumb)
            thumb.set_image(None, "")
            return
        if not image.startswith("https://"):
            self._show(thumb, f"file:{image}", "io", lambda: images.local_file(image))
            return
        try:
            cat = sources.get(hit.get("catalog", ""))
        except sources.CatalogSourceError:
            cat = None
        if cat is not None and cat.kind == "local":  # the user's own catalog names the URL: fetch it, keep it in memory
            def download() -> bytes:
                import urllib.parse

                from ..catalog.browser_server import SiteRules

                data = images.recall(image)
                if data is None:
                    ua = images.robot_user_agent()
                    defaults = sources.agentic_defaults()
                    data, _kind = images.fetch(image, [urllib.parse.urlsplit(image).hostname or ""], ua,
                                               int(float(defaults.get("image_max_kb") or 768) * 1024),
                                               float(defaults.get("image_timeout_s") or 15), SiteRules(ua).allowed)
                    images.remember(image, data)
                return data

            self._show(thumb, f"url:{image}", "io", download)
            return

        def from_memory() -> bytes:  # an agentic catalog's image: its browser fetched it; never fetched again here
            data = images.recall(image)
            if data is None:
                raise images.ImageError("the image is no longer in memory")
            return data

        self._show(thumb, f"mem:{image}", "io", from_memory)

    def _show(self, thumb: Thumb, key: str, lane: str, job) -> None:
        self._release(thumb)
        thumb.key = key
        if key in self.cache:
            thumb.set_image(self.cache[key])
            return
        if key in self.failures:
            thumb.set_image(None, self.failures[key])
            return
        thumb.set_image(None, "")
        self.waiting.setdefault(key, []).append(thumb)
        self.live.add(key)
        if key in self.pending:
            return
        self.pending[key] = (lane, job)
        self._start(lane)
        self.queues[lane].put((key, job))

    def _release(self, thumb: Thumb) -> None:
        key = thumb.key
        if key is None:
            return
        rows = [t for t in self.waiting.get(key, []) if t is not thumb]
        if rows:
            self.waiting[key] = rows
        else:
            self.waiting.pop(key, None)
            self.live.discard(key)
        thumb.key = None

    def release(self, widget: QWidget) -> None:
        """The rows under ``widget`` are going away: their images are no longer wanted."""
        for thumb in widget.findChildren(Thumb):
            self._release(thumb)

    def set_kernel(self, kernel) -> None:
        self.kernel = kernel

    def shutdown(self) -> None:
        self.closed = True
        for q in self.queues.values():
            q.put(None)

    # -------------------------------------------------------------- the threads
    def _start(self, lane: str) -> None:
        import threading

        if lane not in self.threads:
            t = threading.Thread(target=self._work, args=(lane,), daemon=True, name=f"thumbs-{lane}")
            self.threads[lane] = t
            t.start()

    def _work(self, lane: str) -> None:
        q = self.queues[lane]
        while True:
            item = q.get()
            if item is None or self.closed:
                return
            key, job = item
            if key not in self.live:  # its rows are gone (a newer search): skip it
                self._emit(self.failed, key, "")
                continue
            try:
                data = job()
                img = QImage.fromData(data)
                if img.isNull():
                    raise ValueError("the image could not be read")
                side = int(THUMB * self.ratio)
                if img.width() > side or img.height() > side:
                    img = img.scaled(side, side, Qt.AspectRatioMode.KeepAspectRatio,
                                     Qt.TransformationMode.SmoothTransformation)
                img.setDevicePixelRatio(max(1.0, img.width() / THUMB) if img.width() >= img.height()
                                        else max(1.0, img.height() / THUMB))
                self._emit(self.ready, key, img)
            except Exception as exc:  # noqa: BLE001 - a row without its image, never a crash
                self._emit(self.failed, key, f"No image: {exc}"[:300])

    def _emit(self, signal, *args) -> None:
        if self.closed:
            return
        try:
            signal.emit(*args)
        except RuntimeError:  # the panel was deleted while a job ran
            pass

    # -------------------------------------------------------------- results (UI thread)
    def _ready(self, key: str, img: QImage) -> None:
        self.pending.pop(key, None)
        self.cache[key] = img
        if len(self.cache) > 400:
            self.cache.pop(next(iter(self.cache)))
        for thumb in self.waiting.pop(key, []):
            if thumb.key == key:
                thumb.set_image(img)
        self.live.discard(key)

    def _failed(self, key: str, why: str) -> None:
        lane, job = self.pending.pop(key, (None, None))
        if not why:  # skipped (no row wanted it); a row that asked since gets it queued again
            if self.waiting.get(key) and job is not None:
                self.pending[key] = (lane, job)
                self.queues[lane].put((key, job))
            return
        if not key.startswith("mem:"):
            self.failures[key] = why
        for thumb in self.waiting.pop(key, []):
            if thumb.key == key:
                thumb.set_image(None, why)
        self.live.discard(key)


class ResultRow(QFrame):
    dropRequested = Signal(str, dict)  # entry id, choices

    def __init__(self, result: dict[str, Any], primary: bool, parent: QWidget | None = None,
                 thumbs: ThumbLoader | None = None):
        super().__init__(parent)
        self.result = result
        self.thumbs = thumbs
        self.setObjectName("resultRow")
        self.setStyleSheet(f"QFrame#resultRow {{ border-bottom:1px solid {BORDER_SOFT}; }} QLabel {{ background:transparent; }}")
        line = QHBoxLayout(self)
        line.setContentsMargins(0, 4, 0, 4)
        line.setSpacing(8)
        self.thumb = Thumb()
        line.addWidget(self.thumb, 0, Qt.AlignmentFlag.AlignTop)
        outer = QVBoxLayout()
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(2)
        line.addLayout(outer, 1)
        row = QHBoxLayout()
        row.setSpacing(6)
        self.title = QLabel(f"<b>{html.escape(result['title'])}</b>&nbsp;<span style='color:{MUTE}'>"
                            f"{html.escape(spec_text(result.get('specs') or {}))}</span>")
        self.title.setTextFormat(Qt.TextFormat.RichText)
        self.title.setWordWrap(True)
        self.title.setToolTip(f"{result['description']}\n{result['id']}\norder as: McMaster "
                              f"\"{result['order_as']['search']}\"")
        self.family = QLabel(html.escape(result["family_title"]))
        self.family.setWordWrap(True)  # the row reflows down to the panel's narrowest width
        self.family.setProperty("smallText", True)
        self.family.setStyleSheet(f"color:{MUTE}")
        outer.addWidget(self.title)
        outer.addLayout(row)
        row.addWidget(self.family, 1)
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
        self.show_thumb()

    def show_thumb(self) -> None:
        if self.thumbs is not None:
            self.thumbs.show_builtin(self.thumb, self.result["id"], self.choices())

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
        self.show_thumb()  # a length is another model


class DropZone(QFrame):
    filesDropped = Signal(list)

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("dropZone")
        self.setAcceptDrops(True)
        self.setStyleSheet(f"QFrame#dropZone {{ border:1.5px dashed {ACCENT}; border-radius:8px; background:{ACCENT_TINT}; }}"
                           f"QFrame#dropZone[hover=\"true\"] {{ background:{ACCENT_SOFT}; }} QLabel {{ background:transparent; }}")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 8, 10, 8)
        lab = QLabel("Drop a STEP here, or Gusset picks it up from Downloads.<br><span style='font-size:small'>"
                     "It asks for the part number and stores it in this project only.</span>")
        lab.setTextFormat(Qt.TextFormat.RichText)
        lab.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lab.setWordWrap(True)
        lab.setStyleSheet(f"color:{ACCENT}")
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
    """Route a STEP to bought provenance or to the agent for manufacturing review."""

    def __init__(self, path: str, taken: set[str] | None = None, parent: QWidget | None = None,
                 prefill: dict[str, Any] | None = None, agent_available: bool = False, agent_reason: str = "",
                 rebuild: bool = False, on_rebuild=None):
        super().__init__(parent)
        from ..catalog.tools import _slug

        prefill = dict(prefill or {})
        self.setWindowTitle("Import STEP")
        self.setObjectName("importDialog")
        self.path = path
        self.taken = set(taken or ())
        self.agent_available = agent_available
        self.agent_reason = agent_reason
        self.origin = prefill.get("origin") or ORIGIN_DROPPED
        filename = prefill.get("filename") or Path(path).name
        self.vendors = [(v.name, v.id) for v in vendors.vendors().values()]
        self.VENDORS = (*self.vendors, ("Another vendor", "other"), ("My own part", "own"))
        guess_vendor, guess_pn = prefill.get("vendor"), prefill.get("part_number")
        if not guess_vendor:
            for v in vendors.vendors().values():
                pn = v.part_number_from(prefill.get("page_url"), filename)
                if pn:
                    guess_vendor, guess_pn = v.id, pn
                    break
        v = vendors.get(guess_vendor)
        description = prefill.get("description") or (v.description_from(filename) if v else None) or Path(filename).stem
        outer = QVBoxLayout(self)
        title = f"<b>{html.escape(filename)}</b>"
        head = QLabel(title)
        head.setTextFormat(Qt.TextFormat.RichText)
        outer.addWidget(head)

        # Recognized restricted vendor CAD stays on the bought path.
        kind_row = QHBoxLayout()
        kind_row.addWidget(QLabel("Is this bought or made?"))
        self.kind_bought = QPushButton("Bought")
        self.kind_bought.setObjectName("kindBought")
        self.kind_made = QPushButton("Made")
        self.kind_made.setObjectName("kindMade")
        self.kind_group = QButtonGroup(self)
        self.kind_group.setExclusive(True)
        for b in (self.kind_bought, self.kind_made):
            b.setCheckable(True)
            b.setStyleSheet(f"QPushButton {{ padding: 3px 12px; border: 1px solid {BORDER_SOFT}; }}"
                            f"QPushButton:checked {{ background: {ACCENT}; color: {ON_ACCENT}; border-color: {ACCENT}; }}")
            self.kind_group.addButton(b)
            kind_row.addWidget(b)
        kind_row.addStretch(1)
        outer.addLayout(kind_row)

        # bought: vendor, part number, description, component
        self.bought_box = QWidget()
        form = QFormLayout(self.bought_box)
        form.setContentsMargins(0, 4, 0, 0)
        self.vendor = QComboBox()
        for label, key in self.VENDORS:
            self.vendor.addItem(label, key)
        keys = [k for _, k in self.VENDORS]
        self.vendor.setCurrentIndex(keys.index(guess_vendor) if guess_vendor in keys else keys.index("own"))
        self.vendor_name = QLineEdit()
        self.vendor_name.setPlaceholderText("vendor name, e.g. misumi")
        self.part_number = QLineEdit(guess_pn or "")
        self.part_number.setPlaceholderText("e.g. 91290A115")
        self.description = QLineEdit(description)
        base = prefill.get("name") or (f"{guess_vendor}_{guess_pn}" if guess_pn and guess_vendor else description)
        self.name = QLineEdit(prefill.get("name") or self._free(_slug(base), keep=bool(prefill.get("name"))))
        self.url = QLabel()
        self.url.setProperty("smallText", True)
        self.url.setStyleSheet(f"color:{MUTE}")
        self.url.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.note = QLabel()
        self.note.setWordWrap(True)
        self.note.setProperty("smallText", True)
        self.note.setStyleSheet(f"color:{MUTE}")
        form.addRow("Vendor", self.vendor)
        form.addRow("Vendor name", self.vendor_name)
        form.addRow("Part number", self.part_number)
        form.addRow("Description", self.description)
        form.addRow("Component", self.name)
        form.addRow("Product page", self.url)
        form.addRow(self.note)
        outer.addWidget(self.bought_box)

        self.made_box = QLabel(
            "The agent will inspect the STEP, split it into parts if needed, and propose how to make each one. "
            "Review its material choices in the task."
        )
        self.made_box.setWordWrap(True)
        outer.addWidget(self.made_box)

        self.rebuild = QCheckBox("Rebuild from first principles", objectName="importRebuild")
        self.rebuild.setChecked(rebuild)
        self.rebuild_note = QLabel(objectName="importRebuildNote")
        self.rebuild_note.setWordWrap(True)
        self.rebuild_note.setProperty("smallText", True)
        self.rebuild_note.setStyleSheet(f"color:{MUTE}")
        if on_rebuild is not None:
            self.rebuild.toggled.connect(on_rebuild)  # the user's choice is the next import's default
        outer.addWidget(self.rebuild)
        outer.addWidget(self.rebuild_note)

        self.error = QLabel()
        self.error.setStyleSheet(f"color:{ERROR}")
        outer.addWidget(self.error)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Import")
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)
        self.buttons = buttons
        outer.addWidget(buttons)
        self.vendor.currentIndexChanged.connect(self._refresh)
        self.part_number.textChanged.connect(self._refresh)
        self.kind_group.buttonToggled.connect(lambda *_: self._kind_changed())
        if v is not None and not v.policy.cad_redistributable:
            self.kind_bought.setChecked(True)
            self.kind_made.setEnabled(False)
            self.kind_made.setToolTip("Vendor CAD is imported as a bought component.")
        self._refresh()
        self._kind_changed()

    def _free(self, base: str, keep: bool = False) -> str:
        name, n = base, 1
        while self.taken and name in self.taken and not keep:
            n += 1
            name = f"{base}_{n}"
        return name

    @property
    def made(self) -> bool:
        return self.kind_made.isChecked()

    def _kind_changed(self) -> None:
        bought = self.kind_bought.isChecked()
        self.bought_box.setVisible(bought)
        self.made_box.setVisible(self.made)
        ok = self.buttons.button(QDialogButtonBox.StandardButton.Ok)
        ok.setText("Send to agent" if self.made else "Import")
        ok.setEnabled(bought or (self.made and self.agent_available))
        self.error.setText(self.agent_reason if self.made and not self.agent_available else "")
        from ..processes.rebuild import limits

        tol = f"{limits()['max_deviation']:g} mm"
        if self.made:
            note = (f"The agent remakes each part with planes, cylinders and tori (splines only where nothing else "
                    f"fits). Gusset uses a rebuild only where it matches the STEP within {tol}; the STEP is kept.")
        else:
            note = (f"After the import, a task's agent remakes this component the same way. Gusset uses the "
                    f"rebuild only where it matches the STEP within {tol}; the STEP is kept.")
        self.rebuild.setEnabled(self.agent_available)
        self.rebuild.setToolTip("" if self.agent_available else self.agent_reason)
        self.rebuild_note.setText(note)
        self.adjustSize()

    def _vendor(self) -> Vendor | None:
        return vendors.get(self.vendor.currentData())

    def _refresh(self) -> None:
        key = self.vendor.currentData()
        self.vendor_name.setEnabled(key == "other")
        pn = self.part_number.text().strip()
        v = self._vendor()
        if v is not None:
            self.url.setText(v.product_url(pn) if pn else "(from the part number)")
            pol = v.policy
            if not pol.cad_redistributable or not pol.may_add_to_library:
                self.note.setText(f"{v.policy.terms or v.name + ' limits its CAD'}. It is stored in this project only "
                                  "(git-ignored), never in a shared cache or My library.")
            else:
                self.note.setText("Stored in this project; add it to My library to use it in other projects.")
        else:
            self.url.setText("")
            self.note.setText("Stored in this project; add it to My library to use it in other projects.")

    def values(self) -> dict[str, Any]:
        rebuild = self.rebuild.isChecked() and self.rebuild.isEnabled()
        if self.made:
            return {"kind": "made", "path": self.path, "rebuild": rebuild}
        key = self.vendor.currentData()
        known = {k for _, k in self.vendors} | {"own"}
        vendor = key if key in known else (self.vendor_name.text().strip().lower() or "other")
        out = {"path": self.path, "name": self.name.text().strip() or None, "vendor": vendor,
               "part_number": self.part_number.text().strip() or None,
               "description": self.description.text().strip() or None, "rebuild": rebuild}
        if vendor in {k for _, k in self.vendors}:
            out["cad_origin"] = self.origin
        return out

    def _accept(self) -> None:
        if self.made:
            if self.kind_made.isEnabled() and self.agent_available:
                self.accept()
            return
        if not self.kind_bought.isChecked():
            return
        v = self.values()
        vend = vendors.get(v["vendor"])
        if vend is not None and vend.requires_part_number and not v["part_number"]:
            self.error.setText(f"A {vend.name} download needs its part number.")
            return
        if not v["description"]:
            self.error.setText("Give a short description.")
            return
        self.accept()


class VendorSection(QWidget):
    """One registered vendor in the panel: the API status, Get STEP by part number (API configured), and the
    vendor's own search results (an API with search). A vendor that a vendor catalog searches (McMaster-Carr) has
    its Get STEP in that catalog's group instead, and this section stays hidden."""

    fetchRequested = Signal(str, str)  # vendor id, part number
    searchRequested = Signal(str)  # vendor id (API search with the panel's query)
    settingsRequested = Signal(str)  # vendor id
    statusShown = Signal()  # the status read on a thread shows (the panel lays its sections out again)
    _statusRead = Signal(int, object)  # (refresh number, (available, status)) read on a thread

    def __init__(self, vendor: Vendor, parent: QWidget | None = None, read: bool = True):
        """``read``: ask the OS keyring for the API's status now (on a thread); else only when ``refresh`` is called,
        meanwhile showing what needs no settings."""
        super().__init__(parent)
        self.vendor = vendor
        self._refreshes = 0
        self._statusRead.connect(self._status_read)
        self.setObjectName(f"vendor_{vendor.id}")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(2)
        self.header = section_label(vendor.name.upper())
        lay.addWidget(self.header)
        api = QHBoxLayout()
        self.api_status = QLabel()
        self.api_status.setObjectName(f"apiStatus_{vendor.id}")
        self.api_status.setWordWrap(True)
        self.api_status.setProperty("smallText", True)
        self.api_status.setStyleSheet(f"color:{MUTE}")
        api.addWidget(self.api_status, 1)
        self.settings_button = QPushButton("Settings…")
        self.settings_button.setFlat(True)
        self.settings_button.setProperty("smallText", True)
        self.settings_button.setStyleSheet(f"QPushButton {{ color:{ACCENT}; padding:0; border:0; }}")
        self.settings_button.clicked.connect(lambda: self.settingsRequested.emit(vendor.id))
        api.addWidget(self.settings_button)
        self.api_row = QWidget()
        self.api_row.setLayout(api)
        api.setContentsMargins(0, 0, 0, 0)
        self.api_row.setVisible(bool(vendor.needs_settings))
        lay.addWidget(self.api_row)
        fetch = QHBoxLayout()
        self.part_number = QLineEdit()
        self.part_number.setObjectName(f"partNumber_{vendor.id}")
        self.part_number.setPlaceholderText("part number, e.g. 91290A115")
        self.fetch_button = QPushButton("Get STEP")
        self.fetch_button.setObjectName(f"fetch_{vendor.id}")
        self.fetch_button.clicked.connect(self._fetch)
        self.part_number.returnPressed.connect(self._fetch)
        fetch.addWidget(self.part_number, 1)
        fetch.addWidget(self.fetch_button)
        fetch.setContentsMargins(0, 0, 0, 0)
        self.fetch_row = QWidget()
        self.fetch_row.setLayout(fetch)
        lay.addWidget(self.fetch_row)
        self.search_button = QPushButton(f"Search {vendor.name}")
        self.search_button.setObjectName(f"search_{vendor.id}")
        self.search_button.clicked.connect(lambda: self.searchRequested.emit(vendor.id))
        lay.addWidget(self.search_button)
        self.results_box = QVBoxLayout()
        self.results_box.setSpacing(0)
        lay.addLayout(self.results_box)
        self.result_rows: list[QFrame] = []
        self.message = QLabel()
        self.message.setWordWrap(True)
        self.message.setProperty("smallText", True)
        self.message.hide()
        lay.addWidget(self.message)
        self.refresh(wait=False, read=read)

    def refresh(self, wait: bool = True, read: bool = True) -> None:
        """Show the API's status and what the vendor can do now. Both ask the OS keyring, whose first use loads its
        backends and calls the secret service (most of a tenth of a second as the window opened): ``wait=False`` asks
        on a thread and shows the answer when it comes, meanwhile only what needs no settings; ``read=False`` does
        not ask yet."""
        self._refreshes += 1
        vendor, number = self.vendor, self._refreshes
        self.unread = not read
        if wait:
            self._show_status(number, (vendor.available(), vendor.status()))
            return
        self._show_status(number, ({c for c in vendor.capabilities if c not in vendor.needs_settings}, None))
        if not read:
            return

        def ask() -> None:
            try:
                state = (vendor.available(), vendor.status())
            except Exception:  # noqa: BLE001 - the keyring failed in a way Vendor does not catch: keep what shows
                return
            try:
                self._statusRead.emit(number, state)
            except RuntimeError:  # the section is gone
                pass

        threading.Thread(target=ask, name=f"vendor-status-{vendor.id}", daemon=True).start()

    def _status_read(self, number: int, state: tuple[set[str], dict[str, Any]]) -> None:
        if self._show_status(number, state):
            self.statusShown.emit()

    def _show_status(self, number: int, state: tuple[set[str], dict[str, Any] | None]) -> bool:
        if number != self._refreshes:  # a later refresh's answer shows instead
            return False
        avail, st = state
        if self.vendor.needs_settings and st is not None:
            ok = st.get("configured")
            self.api_status.setText(f"API: {'configured' if ok else 'not configured'}"
                                    + ("" if ok else " (approved accounts only)"))
        self.fetch_row.setVisible("cad" in avail)
        self.search_button.setVisible("search" in avail)
        self.header.setText(" · ".join([self.vendor.name.upper()] + (["API"] if avail & {"lookup", "cad", "search"}
                                                                     else [])))
        return True

    def _fetch(self) -> None:
        pn = self.part_number.text().strip()
        if pn:
            self.fetchRequested.emit(self.vendor.id, pn)

    def show_message(self, text: str, error: bool = False) -> None:
        self.message.setStyleSheet(f"color:{ERROR if error else OK}")
        self.message.setText(text)
        self.message.setVisible(bool(text))

    def set_results(self, products: list[dict[str, Any]]) -> None:
        for w in self.result_rows:
            self.results_box.removeWidget(w)
            w.deleteLater()
        self.result_rows = []
        for prod in products:
            row = QFrame()
            row.setObjectName("vendorResult")
            lay = QHBoxLayout(row)
            lay.setContentsMargins(0, 2, 0, 2)
            lab = QLabel(f"<b>{html.escape(prod['part_number'])}</b> <span style='color:{MUTE}'>"
                         f"{html.escape(prod.get('description', ''))}</span>")
            lab.setTextFormat(Qt.TextFormat.RichText)
            lab.setWordWrap(True)
            lay.addWidget(lab, 1)
            get = QPushButton("Get STEP")
            get.setObjectName("vendorResultFetch")
            get.setEnabled("cad" in self.vendor.available())
            get.clicked.connect(lambda _=False, pn=prod["part_number"]: self.fetchRequested.emit(self.vendor.id, pn))
            lay.addWidget(get)
            self.results_box.addWidget(row)
            self.result_rows.append(row)


class HitRow(QFrame):
    """A part from a catalog other than the built-in one: Drop in (when the catalog can bring it into the
    project: a catalog entry, a STEP file or the vendor's API) and Open (its exact product page)."""

    dropRequested = Signal(dict)  # the hit
    openRequested = Signal(dict)  # the hit

    def __init__(self, hit: dict[str, Any], parent: QWidget | None = None, thumbs: ThumbLoader | None = None):
        super().__init__(parent)
        self.hit = hit
        self.setObjectName("hitRow")
        self.setStyleSheet(f"QFrame#hitRow {{ border-bottom:1px solid {BORDER_SOFT}; }} QLabel {{ background:transparent; }}")
        line = QHBoxLayout(self)
        line.setContentsMargins(0, 4, 0, 4)
        line.setSpacing(8)
        self.thumb = Thumb()
        line.addWidget(self.thumb, 0, Qt.AlignmentFlag.AlignTop)
        col = QVBoxLayout()
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(2)
        line.addLayout(col, 1)
        specs = spec_text(hit.get("specs") or {}) if all(isinstance(v, (int, float, str)) for v in
                                                         (hit.get("specs") or {}).values()) else ""
        self.title = QLabel(f"<b>{html.escape(hit['title'])}</b>"
                            + (f"&nbsp;<span style='color:{MUTE}'>{html.escape(specs)}</span>" if specs else ""))
        self.title.setTextFormat(Qt.TextFormat.RichText)
        self.title.setWordWrap(True)
        self.title.setToolTip("\n".join(x for x in (hit.get("description"), hit.get("url")) if x))
        col.addWidget(self.title)
        row = QHBoxLayout()
        row.setSpacing(6)
        bits = [hit.get("part_number") or "", hit.get("price") or "", hit.get("description") or ""]
        self.detail = QLabel(" · ".join(b for b in bits if b)[:200])
        self.detail.setTextFormat(Qt.TextFormat.PlainText)
        self.detail.setWordWrap(True)
        self.detail.setProperty("smallText", True)
        self.detail.setStyleSheet(f"color:{MUTE}")
        row.addWidget(self.detail, 1)
        self.open = QPushButton("Open ↗")
        self.open.setObjectName("hitOpen")
        self.open.setToolTip(f"Open its page in your browser: {hit.get('url', '')}")
        self.open.setVisible(bool(hit.get("url")))
        self.open.clicked.connect(lambda: self.openRequested.emit(self.hit))
        row.addWidget(self.open)
        self.drop = QPushButton("Drop in")
        self.drop.setObjectName("hitDropIn")
        self.drop.setVisible(bool(hit.get("drop")))
        self.drop.clicked.connect(lambda: self.dropRequested.emit(self.hit))
        row.addWidget(self.drop)
        col.addLayout(row)
        if thumbs is not None:
            thumbs.show_hit(self.thumb, hit)


class CatalogGroup(QWidget):
    """One catalog's results in the panel. An offline catalog searches as the user types; an agentic or vendor one
    when they press Enter (or click Search), in the background, with what it is doing and its results here. A vendor
    catalog also shows the product families a broad search spans (a click searches that family) and Get STEP by
    part number."""

    dropRequested = Signal(dict)
    openRequested = Signal(dict)
    searchRequested = Signal(str)  # catalog id
    cancelRequested = Signal(str)  # catalog id
    familyRequested = Signal(str, str)  # catalog id, product family
    fetchRequested = Signal(str, str)  # vendor id, part number (a vendor catalog's Get STEP)
    filtersChanged = Signal()  # a spec filter picked or cleared: the rows changed (the panel lays out again)

    KIND = {"library": "OFFLINE", "local": "YOUR CATALOG · OFFLINE", "agentic": "AGENTIC · PRESS ENTER",
            "vendor": "PRESS ENTER"}
    FAMILY_CHIPS = 6  # the product families shown as chips (the largest first, as the vendor lists them)
    FILTER_COLUMNS = 3  # spec columns with value chips before "More filters"
    FILTER_VALUES = 8  # a column's value chips before "+N"

    def __init__(self, cat, parent: QWidget | None = None, thumbs: ThumbLoader | None = None):
        super().__init__(parent)
        self.cat = cat
        self.thumbs = thumbs
        self.setObjectName(f"catalog_{cat.id}")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(2)
        self.header = section_label(" · ".join([cat.name.upper(), self.KIND.get(cat.kind, cat.kind.upper())]))
        self.header.setToolTip(cat.definition.get("description", ""))
        lay.addWidget(self.header)
        top = QHBoxLayout()
        self.status = QLabel()
        self.status.setTextFormat(Qt.TextFormat.RichText)  # its texts are escaped HTML
        self.status.setObjectName(f"catalogStatus_{cat.id}")
        self.status.setWordWrap(True)
        self.status.setProperty("smallText", True)
        self.status.setStyleSheet(f"color:{MUTE}")
        top.addWidget(self.status, 1)
        self.search_button = QPushButton("Search", self)  # parented before setVisible: never a window of its own
        self.search_button.setObjectName(f"catalogSearch_{cat.id}")
        self.search_button.setToolTip(f"Search {cat.name}'s own catalog" if cat.kind == "vendor" else
                                      f"Search {cat.name} with a search agent in a background browser (your Claude "
                                      "subscription)")
        self.search_button.clicked.connect(self._search_clicked)
        self.search_button.setVisible(cat.on_enter)
        top.addWidget(self.search_button)
        lay.addLayout(top)
        self.families = QWidget()  # a vendor catalog's product families: chips that wrap
        self.families.setObjectName(f"catalogFamilies_{cat.id}")
        self.families_box = FlowLayout(self.families, spacing=4)
        self.families.hide()
        lay.addWidget(self.families)
        self.family_chips: list[QPushButton] = []
        self.shown_families: list[dict[str, Any]] = []
        self.filters = QWidget()  # a vendor catalog's spec filters: a row of value chips per spec column
        self.filters.setObjectName(f"catalogFilters_{cat.id}")
        self.filters_box = QVBoxLayout(self.filters)
        self.filters_box.setContentsMargins(0, 2, 0, 4)
        self.filters_box.setSpacing(3)
        self.filters.hide()
        lay.addWidget(self.filters)
        self.filter_rows: dict[str, list[QPushButton]] = {}  # column → its chips (value chips, then "+N")
        self.more_filters_chip: QPushButton | None = None
        self.clear_filters_chip: QPushButton | None = None
        self.all_rows: list[dict[str, Any]] = []  # every row of the family shown (in memory, never on disk)
        self.picks: dict[str, str] = {}  # spec column → the value picked
        self.open_columns: set[str] = set()  # columns whose "+N" was clicked: every value shown
        self.all_filters = False  # "More filters" open: every column
        self.shown: dict[str, Any] = {}  # what the rows were found for: query, family, total, when
        self.results_box = QVBoxLayout()
        self.results_box.setSpacing(0)
        lay.addLayout(self.results_box)
        self.rows: list[HitRow] = []
        self.fetch_row = QWidget(self)  # a vendor catalog: Get STEP by part number (parented before setVisible)
        fetch = QHBoxLayout(self.fetch_row)
        fetch.setContentsMargins(0, 4, 0, 0)
        self.part_number = QLineEdit()
        self.part_number.setObjectName(f"partNumber_{cat.id}")
        self.part_number.setPlaceholderText("part number, e.g. 91290A115")
        self.fetch_button = QPushButton("Get STEP")
        self.fetch_button.setObjectName(f"fetch_{cat.id}")
        self.fetch_button.setToolTip(f"Download the part's STEP from {cat.name} into this project and drop it in")
        self.fetch_button.clicked.connect(self._fetch)
        self.part_number.returnPressed.connect(self._fetch)
        fetch.addWidget(self.part_number, 1)
        fetch.addWidget(self.fetch_button)
        self.fetch_row.setVisible(cat.kind == "vendor")
        lay.addWidget(self.fetch_row)
        self.query: str | None = None  # what the rows were found for (an offline catalog)
        self.running = False
        self.started = 0.0
        self.activity = ""
        self.ticker = QTimer(self, interval=1000)
        self.ticker.timeout.connect(self._tick)
        self.set_idle("")

    def _fetch(self) -> None:
        pn = self.part_number.text().strip()
        if pn and self.cat.vendor:
            self.fetchRequested.emit(self.cat.vendor, pn)

    def set_families(self, families: list[dict[str, Any]], picked: str | None = None) -> None:
        """The product families a vendor's search spans, as chips; the one shown is checked."""
        for chip in self.family_chips:
            self.families_box.removeWidget(chip)
            chip.hide()
            chip.deleteLater()
        self.family_chips = []
        self.shown_families = list(families)
        for fam in families[:self.FAMILY_CHIPS]:
            title = str(fam.get("title") or "")
            count = int(fam.get("count") or 0)
            chip = QPushButton(f"{title} {count:,}" if count else title)
            chip.setObjectName("familyChip")
            chip.setCheckable(True)
            chip.setChecked(bool(picked) and title.lower() == picked.lower())
            chip.setToolTip(f"Show {title}" + (f" ({count:,} parts)" if count else ""))
            chip.setProperty("smallText", True)
            chip.setStyleSheet(f"QPushButton#familyChip {{ border:1px solid {BORDER_SOFT}; border-radius:9px; "
                               f"padding:1px 8px; }} QPushButton#familyChip:checked {{ "
                               f"border-color:{ACCENT}; background:{ACCENT_TINT}; }}")
            chip.clicked.connect(lambda _=False, t=title: self.familyRequested.emit(self.cat.id, t))
            self.families_box.addWidget(chip)
            if self.isVisible():
                chip.show()
            self.family_chips.append(chip)
        self.families.setVisible(bool(self.family_chips))

    @staticmethod
    def _chip(text: str, name: str, checked: bool = False, more: bool = False) -> QPushButton:
        chip = QPushButton(text)
        chip.setObjectName(name)
        chip.setCheckable(not more)
        chip.setChecked(checked)
        style = "dashed" if more else "solid"
        chip.setProperty("smallText", True)
        chip.setStyleSheet(f"QPushButton#{name} {{ border:1px {style} {BORDER_SOFT}; border-radius:9px; padding:1px 8px; "
                           f"}} QPushButton#{name}:checked {{ border-color:{ACCENT}; "
                           f"background:{ACCENT_TINT}; }}" + (f" QPushButton#{name} {{ color:{MUTE}; }}" if more else ""))
        return chip

    def show_rows(self, out: dict[str, Any], families: list[dict[str, Any]], when: str) -> None:
        """A vendor family's rows: every row the vendor sent (``out["rows"]``) is kept, the first few shown, with
        value chips per spec column that narrow them here, without asking the vendor again."""
        picked = out.get("picked_family") or out.get("family")
        self.clear()
        self.set_families(families, picked)
        self.all_rows = list(out.get("rows") or out.get("results") or [])
        self.shown = {"query": out.get("query", ""), "where": out.get("family") or out.get("picked_family") or "",
                      "total": max(int(out.get("total") or 0), len(self.all_rows)), "when": when}
        self._apply_filters()

    def pick(self, column: str, value: str | None) -> None:
        """Pick a column's value (``None``, or the value already picked: clear it); the rows narrow at once."""
        if value is None or self.picks.get(column) == value:
            self.picks.pop(column, None)
        else:
            self.picks[column] = value
        self._apply_filters()

    def clear_filters(self) -> None:
        self.picks.clear()
        self._apply_filters()

    def _apply_filters(self) -> None:
        rows = spec_filters.matching(self.all_rows, self.picks)
        limit = int(self.cat.definition.get("results", 8))
        self._set_rows(rows[:limit])
        self._build_filters()
        info = self.shown
        where = f"{info['where']} · " if info["where"] else ""
        total, n, shown = info["total"], len(rows), min(len(rows), limit)
        if self.picks:
            note = where + f"{n:,} of {total:,} parts" + (f", showing {shown}" if n > shown else "")
            if len(self.all_rows) < total:
                note += f" (among the first {len(self.all_rows):,})"
        elif total > shown:
            note = where + f"{total:,} parts, showing {shown}"
        else:
            note = where + f"{shown} part{'s' if shown != 1 else ''}"
        self.set_idle(note + f" for “{info['query']}”" + info["when"])
        self.filtersChanged.emit()

    def _clear_filter_widgets(self) -> None:
        while self.filters_box.count():
            w = self.filters_box.takeAt(0).widget()
            if w is not None:
                w.hide()
                w.setParent(None)  # out of the group at once: never shown again by its show()
                w.deleteLater()
        self.filter_rows = {}
        self.more_filters_chip = self.clear_filters_chip = None

    def _build_filters(self) -> None:
        """A row per spec column worth a filter: its name, then its values (sizes in order) with how many parts
        each leaves; values that would leave none are not shown. The first columns, then "More filters"."""
        self._clear_filter_widgets()
        facets = spec_filters.facets(self.all_rows, self.picks) if len(self.all_rows) > 1 else []
        shown = facets if self.all_filters else \
            [f for i, f in enumerate(facets) if i < self.FILTER_COLUMNS or f["column"] in self.picks]
        hidden = [f["column"] for f in facets if f not in shown]
        for facet in shown:
            col = facet["column"]
            row = QWidget()
            line = QHBoxLayout(row)
            line.setContentsMargins(0, 0, 0, 0)
            line.setSpacing(6)
            label = QLabel(col)
            label.setObjectName("filterColumn")
            label.setWordWrap(True)
            label.setFixedWidth(84)
            label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignTop)
            label.setProperty("smallText", True)
            label.setStyleSheet(f"color:{MUTE}; padding-top:2px")
            line.addWidget(label, 0, Qt.AlignmentFlag.AlignTop)
            area = QWidget()
            flow = FlowLayout(area, spacing=4)
            values = facet["values"]
            picked = self.picks.get(col)
            if col not in self.open_columns and len(values) > self.FILTER_VALUES + 1:
                cut = values[:self.FILTER_VALUES]
                if picked is not None and all(v != picked for v, _ in cut):
                    cut = cut[:-1] + [next(x for x in values if x[0] == picked)]
                rest = len(values) - len(cut)
            else:
                cut, rest = values, 0
            chips = []
            for value, count in cut:
                chip = self._chip(f"{value} ({count:,})", "filterValue", checked=value == picked)
                chip.setToolTip(f"Clear {col}" if value == picked else
                                f"Show only {col} {value} ({count:,} part{'s' if count != 1 else ''})")
                chip.clicked.connect(lambda _=False, c=col, v=value: self.pick(c, v))
                flow.addWidget(chip)
                chips.append(chip)
            if rest:
                more = self._chip(f"+{rest}", "filterMoreValues", more=True)
                more.setToolTip(f"Show every {col}")
                more.clicked.connect(lambda _=False, c=col: self._open_column(c))
                flow.addWidget(more)
                chips.append(more)
            line.addWidget(area, 1)
            self.filters_box.addWidget(row)
            self.filter_rows[col] = chips
        if hidden or (self.all_filters and len(facets) > self.FILTER_COLUMNS):
            text = ("More filters: " + ", ".join(hidden) + " ▾") if hidden else "Fewer filters ▴"
            self.more_filters_chip = self._chip(text, "moreFilters", more=True)
            self.more_filters_chip.clicked.connect(self._toggle_all_filters)
        if self.picks:
            self.clear_filters_chip = self._chip("✕ Clear filters", "clearFilters", more=True)
            self.clear_filters_chip.setToolTip("Show every part of the family again")
            self.clear_filters_chip.clicked.connect(self.clear_filters)
        extra = [c for c in (self.more_filters_chip, self.clear_filters_chip) if c is not None]
        if extra:
            row = QWidget()
            line = QHBoxLayout(row)
            line.setContentsMargins(90, 0, 0, 0)
            line.setSpacing(4)
            for c in extra:
                line.addWidget(c)
            line.addStretch(1)
            self.filters_box.addWidget(row)
        self.filters.setVisible(bool(shown or extra))
        if self.isVisible():
            for i in range(self.filters_box.count()):
                self.filters_box.itemAt(i).widget().show()

    def _open_column(self, column: str) -> None:
        self.open_columns.add(column)
        self._build_filters()
        self.filtersChanged.emit()

    def _toggle_all_filters(self) -> None:
        self.all_filters = not self.all_filters
        self._build_filters()
        self.filtersChanged.emit()

    def _search_clicked(self) -> None:
        if self.running:
            self.cancelRequested.emit(self.cat.id)
        else:
            self.searchRequested.emit(self.cat.id)

    def clear(self) -> None:
        self.set_families([])
        self.all_rows, self.picks, self.open_columns, self.all_filters, self.shown = [], {}, set(), False, {}
        self._clear_filter_widgets()
        self.filters.hide()
        self._set_rows([])

    def _set_rows(self, hits: list[dict[str, Any]]) -> None:
        for r in self.rows:
            if self.thumbs is not None:
                self.thumbs.release(r)
            self.results_box.removeWidget(r)
            r.hide()
            r.deleteLater()
        self.rows = []
        for hit in hits:
            row = HitRow(hit, thumbs=self.thumbs)
            row.dropRequested.connect(self.dropRequested)
            row.openRequested.connect(self.openRequested)
            self.results_box.addWidget(row)
            if self.isVisible():
                row.show()
            self.rows.append(row)

    def set_hits(self, hits: list[dict[str, Any]], note: str = "", families: list[dict[str, Any]] | None = None,
                 picked: str | None = None) -> None:
        self.clear()
        self.set_families(families or [], picked)
        self._set_rows(hits)
        self.set_idle(note)

    def set_idle(self, text: str) -> None:
        self.running = False
        self.ticker.stop()
        self.search_button.setText("Search")
        self.status.setProperty("smallText", True)
        self.status.setStyleSheet(f"color:{MUTE}")
        self.status.setText(html.escape(text))  # plain text in, escaped here
        self.status.setVisible(bool(text))

    def set_running(self, activity: str = "") -> None:
        import time

        if not self.running:
            self.started = time.monotonic()
        self.running = True
        self.activity = activity or self.activity or f"searching {self.cat.name}…"
        self.search_button.setText("Stop")
        self.ticker.start()
        self._tick()

    def _tick(self) -> None:
        import time

        secs = int(time.monotonic() - self.started)
        self.status.setStyleSheet(f"color:{ACCENT}")
        self.status.setText(f"⟳ {html.escape(_breakable(self.activity))} · {secs} s")
        self.status.setVisible(True)

    def set_error(self, text: str) -> None:
        self.clear()
        self.set_idle("")
        self.status.setStyleSheet(f"color:{ERROR}")
        self.status.setText(html.escape(text))
        self.status.setVisible(True)


class AgenticRun(QObject):
    """One search of a catalog searched on Enter (an agentic catalog's agent, a vendor catalog's search) on a
    background thread; its signals reach the panel on the UI thread."""

    progress = Signal(str, str)  # catalog id, what it is doing
    finished = Signal(str, object)  # catalog id, the result (a dict; object keeps its order: a QVariantMap sorts)
    failed = Signal(str, str)  # catalog id, why

    def __init__(self, cat, query: str, parent: QObject | None = None, family: str | None = None):
        super().__init__(parent)
        self.cat = cat
        self.query = query
        self.family = family
        progress = lambda text: self.progress.emit(cat.id, text)  # noqa: E731
        if cat.kind == "vendor":
            from ..catalog.vendor_search import VendorSearch

            self.search = VendorSearch(cat, query, progress=progress, family=family, rows=True)
        else:
            from ..catalog.agentic import AgenticSearch

            self.search = AgenticSearch(cat, query, progress=progress)

    def start(self) -> None:
        import threading

        threading.Thread(target=self._run, daemon=True, name=f"catalog-{self.cat.id}").start()

    def _run(self) -> None:
        from ..catalog.agentic import AgenticError
        from ..catalog.vendor_search import VendorSearchError

        try:
            out = self.search.run()
        except (AgenticError, VendorSearchError) as exc:
            if not self.search.cancelled:
                self.failed.emit(self.cat.id, str(exc))
            return
        except Exception as exc:  # noqa: BLE001 - shown in the group, never a crash
            self.failed.emit(self.cat.id, f"{type(exc).__name__}: {exc}")
            return
        if not self.search.cancelled:
            self.finished.emit(self.cat.id, out)

    def cancel(self) -> None:
        self.search.cancel()


class ComponentsPanel(QWidget):
    """See the module docstring."""

    dropInRequested = Signal(str, dict)  # catalog entry id, choices
    placeRequested = Signal(str)  # a project component or "lib:<name>"
    importRequested = Signal(str)  # a STEP path (the window asks for the details)
    addToLibraryRequested = Signal(str)  # a project component
    vendorFetchRequested = Signal(str, str)  # vendor id, part number: the vendor's STEP download
    vendorSearchRequested = Signal(str, str)  # vendor id, query: the vendor's API search
    vendorSettingsRequested = Signal(str)  # vendor id
    refetchRequested = Signal(str)  # a component whose vendor model is missing
    unsubscribeRequested = Signal(str, str)  # vendor id, part number
    hitDropRequested = Signal(dict)  # a hit of another catalog: drop it in (its "drop" says how)
    hitOpenRequested = Signal(dict)  # a hit of another catalog: open its product page

    def __init__(self, parent: QWidget | None = None, read_vendors: bool = True):
        """``read_vendors=False``: the vendors' API status is read from the OS keyring when ``read_vendors`` is called
        or the panel first shows, not as it is made (the window opens without a thread loading the keyring's
        backends beside it)."""
        super().__init__(parent)
        self.setObjectName("componentsPanel")
        self.on_screen: bool | None = None  # whether its dock tab shows (``set_on_screen``); None: when shown
        self.rows: list[ResultRow] = []
        self.far = False
        self.results: list[dict[str, Any]] = []
        self.project_rows: dict[str, QFrame] = {}
        self.project_root: Path | None = None  # where Import STEP's file picker opens (the window sets it)
        self.library_rows: dict[str, QFrame] = {}
        self.vendor_sections: dict[str, VendorSection] = {}
        self.notices: dict[str, QFrame] = {}
        self.offered: list[str] = []  # Downloads files offered for import
        self._seen_downloads: set[str] = set()
        self.target_text = ""
        self.thumbs = ThumbLoader(self)  # the rows' images (set_kernel: built-in renders)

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
        self.target.setProperty("smallText", True)
        self.target.setStyleSheet(f"color:{MUTE}")
        outer.addWidget(self.target)

        body = QWidget()
        body.setObjectName("componentsBody")
        self.body_widget = body
        self.body = QVBoxLayout(body)
        self.body.setContentsMargins(0, 0, 4, 0)
        self.body.setSpacing(2)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)  # the sections reflow instead
        scroll.setWidget(body)
        self.scroll = scroll
        outer.addWidget(scroll, 1)
        # each section is one widget stacked in the body, so they never overlap and can be reordered
        self.sections: dict[str, QWidget] = {}

        lay = self._section("builtin")
        self.builtin_header = section_label("BD_WAREHOUSE · BUILT-IN · PARAMETRIC · OFFLINE")
        self.builtin_header.setObjectName("builtinHeader")
        lay.addWidget(self.builtin_header)
        self.empty = QLabel()  # above the results: what the search found, or why not
        self.empty.setObjectName("catalogEmpty")
        self.empty.setWordWrap(True)
        self.empty.setProperty("smallText", True)
        self.empty.setStyleSheet(f"color:{MUTE}")
        lay.addWidget(self.empty)
        self.results_box = QVBoxLayout()
        self.results_box.setSpacing(0)
        lay.addLayout(self.results_box)
        self.order = QLabel()
        self.order.setObjectName("orderAs")
        self.order.setWordWrap(True)
        self.order.setProperty("smallText", True)
        self.order.setStyleSheet(f"color:{MUTE}; padding:2px 0 6px 0")
        lay.addWidget(self.order)

        self.catalog_groups: dict[str, CatalogGroup] = {}  # every catalog but the built-in one, by id
        self.runs: dict[str, AgenticRun] = {}  # agentic searches running, by catalog id
        self.catalog_signature: tuple = ()
        self.catalog_list: list[Any] = []
        self.notice_box = self._section("notices")
        self.notice_box.setSpacing(3)
        for v in vendors.vendors().values():
            sec = VendorSection(v, read=read_vendors)
            sec.fetchRequested.connect(self.vendorFetchRequested)
            sec.searchRequested.connect(lambda vid: self.vendorSearchRequested.emit(vid, self.search_box.text().strip()))
            sec.settingsRequested.connect(self.vendorSettingsRequested)
            sec.statusShown.connect(self._vendor_status_shown)
            self.body.addWidget(sec)
            self.sections[f"vendor:{v.id}"] = sec
            self.vendor_sections[v.id] = sec

        lay = self._section("step_files")
        lay.addWidget(section_label("STEP FILES · YOU DOWNLOADED"))
        self.drop_zone = DropZone()
        self.drop_zone.filesDropped.connect(lambda paths: [self.importRequested.emit(p) for p in paths])
        lay.addWidget(self.drop_zone)
        frow = QHBoxLayout()
        self.choose_button = QPushButton("Choose STEP file…")
        self.choose_button.clicked.connect(self._choose_file)
        frow.addWidget(self.choose_button)
        frow.addStretch(1)
        lay.addLayout(frow)
        self.watch = QCheckBox("Watch Downloads (asks first)")
        self.watch.setObjectName("watchDownloads")
        self.watch.setToolTip("Offer each new STEP file that appears in your Downloads folder; nothing is imported "
                              "without asking")
        self.watch.setProperty("smallText", True)
        lay.addWidget(self.watch)
        self.offer = QFrame()
        self.offer.setObjectName("downloadOffer")
        self.offer.setStyleSheet(f"QFrame#downloadOffer {{ background:{NOTICE_BG}; border:1px solid {NOTICE_BORDER}; border-radius:6px; }}"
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
        lay.addWidget(self.offer)

        lay = self._section("project")
        lay.addWidget(section_label("IN THIS PROJECT · STEP AND VENDOR PARTS"))
        self.project_box = QVBoxLayout()
        self.project_box.setSpacing(0)
        lay.addLayout(self.project_box)
        self.project_empty = QLabel("No imported STEP or vendor components yet.")
        self.project_empty.setWordWrap(True)
        self.project_empty.setProperty("smallText", True)
        self.project_empty.setStyleSheet(f"color:{MUTE}")
        lay.addWidget(self.project_empty)
        self.library_message = QLabel()
        self.library_message.setObjectName("libraryMessage")
        self.library_message.setWordWrap(True)
        self.library_message.setProperty("smallText", True)
        self.library_message.setStyleSheet(f"color:{ERROR}")
        self.library_message.hide()
        lay.addWidget(self.library_message)

        lay = self._section("library")
        lay.addWidget(section_label("MY LIBRARY"))
        self.library_box = QVBoxLayout()
        self.library_box.setSpacing(0)
        lay.addLayout(self.library_box)
        self.library_empty = QLabel()
        self.library_empty.setWordWrap(True)
        self.library_empty.setProperty("smallText", True)
        self.library_empty.setStyleSheet(f"color:{MUTE}")
        lay.addWidget(self.library_empty)
        self.body.addStretch(1)
        self.order_default = list(self.sections)
        self.vendors_lead = False
        self.catalog_watcher = QFileSystemWatcher(self)
        self.catalog_watcher.directoryChanged.connect(lambda _p: self.reload_catalogs())
        self.catalog_watcher.fileChanged.connect(lambda _p: self.reload_catalogs())
        self.reload_catalogs()

        self._timer = QTimer(self, singleShot=True, interval=150)
        self._timer.timeout.connect(self.run_search)
        self.search_box.textChanged.connect(lambda _t: self._timer.start())
        self.search_box.returnPressed.connect(self.run_search)
        self.search_box.returnPressed.connect(self.search_agentic)

        self.watcher = QFileSystemWatcher(self)
        self.watcher.directoryChanged.connect(self._downloads_changed)
        settings = app_settings()
        on = str(settings.value(SETTING_WATCH, "false")).lower() == "true"
        self.watch.setChecked(on)
        self.watch.toggled.connect(self.set_watch_downloads)
        self.set_watch_downloads(on, save=False)
        self.set_target(None)
        self.run_search()
        self.refresh_library()

    # ------------------------------------------------------------------ layout
    def _section(self, name: str) -> QVBoxLayout:
        w = QWidget()
        w.setObjectName(f"section_{name}")
        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(2)
        self.body.addWidget(w)
        self.sections[name] = w
        return lay

    def section_order(self) -> list[str]:
        idx = {self.body.indexOf(w): n for n, w in self.sections.items()}
        return [idx[i] for i in sorted(idx)]

    def _lead_with_vendors(self, on: bool) -> None:
        """Nothing close in the built-in catalog: the vendor sections come first."""
        if on == self.vendors_lead:
            return
        self.vendors_lead = on
        self._apply_order()

    def _apply_order(self) -> None:
        names = list(self.order_default)
        if self.vendors_lead:
            lead = [n for n in names if n.startswith("catalog:") and self.catalog_groups[n[8:]].cat.on_enter]
            lead += [n for n in names if n.startswith("vendor:")]
            names = ["notices", *lead] + [n for n in names if n not in lead and n != "notices"]
        for n in names:
            self.body.removeWidget(self.sections[n])
        for i, n in enumerate(names):
            self.body.insertWidget(i, self.sections[n])

    # ------------------------------------------------------------------ catalogs
    def _catalog_files(self) -> tuple:
        from ..catalog import sources

        root = sources.user_dir()
        try:
            return tuple(sorted((p.name, p.stat().st_mtime_ns) for p in root.glob("*.toml")))
        except OSError:
            return ()

    def reload_catalogs(self, force: bool = False) -> None:
        """Read the catalogs again (Gusset's and the user's folder, which the agent writes) and lay their groups
        out in their order. Cheap: a few small files; only a change rebuilds anything."""
        from ..catalog import sources

        sig = self._catalog_files()
        if sig == self.catalog_signature and self.catalog_list and not force:
            return
        self.catalog_signature = sig
        root = sources.user_dir()
        watched = self.catalog_watcher.directories() + self.catalog_watcher.files()
        if watched:
            self.catalog_watcher.removePaths(watched)
        if root.is_dir():
            self.catalog_watcher.addPath(str(root))
            for p in root.glob("*.toml"):
                self.catalog_watcher.addPath(str(p))
        cats = sources.catalogs(include_disabled=False)
        self.catalog_list = cats
        builtin = next((c for c in cats if c.kind == "builtin"), None)
        self.sections["builtin"].setVisible(builtin is not None)
        if builtin is not None:
            self.builtin_header.setText(f"{builtin.name.upper()} · BUILT-IN · PARAMETRIC · OFFLINE")
            self.builtin_header.setToolTip(builtin.definition.get("description", ""))
        keep = {c.id for c in cats if c.kind != "builtin"}
        for cid in list(self.catalog_groups):
            group = self.catalog_groups[cid]
            if cid not in keep or group.cat.definition != next(c for c in cats if c.id == cid).definition:
                if cid in self.runs:
                    self.runs.pop(cid).cancel()
                self.body.removeWidget(group)
                group.hide()
                group.deleteLater()
                del self.catalog_groups[cid]
                del self.sections[f"catalog:{cid}"]
        for c in cats:
            if c.kind == "builtin" or c.id in self.catalog_groups:
                continue
            group = CatalogGroup(c, thumbs=self.thumbs)
            group.dropRequested.connect(self.hitDropRequested)
            group.openRequested.connect(self.hitOpenRequested)
            group.searchRequested.connect(lambda cid: self.search_agentic([cid]))
            group.cancelRequested.connect(self.cancel_agentic)
            group.familyRequested.connect(lambda cid, fam: self.search_agentic([cid], family=fam))
            group.filtersChanged.connect(self.relayout)
            group.fetchRequested.connect(self.vendorFetchRequested)
            self.body.insertWidget(0, group)
            self.catalog_groups[c.id] = group
            self.sections[f"catalog:{c.id}"] = group
        ordered = [("builtin" if c.kind == "builtin" else f"catalog:{c.id}") for c in cats]
        rest = [n for n in self.order_default if n in self.sections and n not in ordered and n != "builtin"
                and not n.startswith("catalog:")]
        self.order_default = ordered + rest + (["builtin"] if builtin is None else [])
        searched = {c.vendor for c in cats if c.kind == "vendor"}
        for vid, sec in self.vendor_sections.items():  # its search and Get STEP are in its catalog's group
            sec.setVisible(vid not in searched)
        self._apply_order()
        self._search_offline_catalogs(self.search_box.text().strip())
        self.relayout()

    def _search_offline_catalogs(self, query: str) -> None:
        from ..catalog import sources

        for group in self.catalog_groups.values():
            cat = group.cat
            if cat.on_enter:
                if group.running:
                    continue
                if not group.rows and not group.family_chips:  # nothing found yet (rows or families stay)
                    group.set_idle(f"Press Enter to search {cat.name}" if query else
                                   f"Type a search and press Enter: {cat.definition.get('description', '')}")
                continue
            if group.query == query:
                continue  # the same search: keep the rows (and the buttons the user may be about to click)
            group.query = query
            try:
                hits = sources.search_offline(cat, query, 8) if query else []
            except Exception as exc:  # noqa: BLE001 - a broken catalog shows its error, the others go on
                group.set_error(f"{cat.name}: {exc}")
                continue
            group.set_hits(hits, "" if hits or not query else "No matches")
            group.setVisible(bool(query))

    def search_agentic(self, ids: list[str] | None = None, family: str | None = None) -> None:
        """Run the catalogs searched on Enter (all, or ``ids``) for the search box's text, all at once, in the
        background; ``family``: a vendor catalog's product family. A new search stops the one before it."""
        query = self.search_box.text().strip()
        if not query:
            return
        for cid, group in self.catalog_groups.items():
            if not group.cat.on_enter or (ids is not None and cid not in ids):
                continue
            if cid in self.runs:
                self.runs.pop(cid).cancel()
            run = AgenticRun(group.cat, query, self, family=family)
            run.progress.connect(self._agentic_progress)
            run.finished.connect(self._agentic_done)
            run.failed.connect(self._agentic_failed)
            self.runs[cid] = run
            kept = group.shown_families if family else []  # a family picked: its siblings stay, that one checked
            group.clear()
            group.set_families(kept, family)
            group.activity = ""
            group.set_running(f"searching {group.cat.name} for “{query}”" + (f" in {family}" if family else "") + "…")
            run.start()
        self.relayout()

    def cancel_agentic(self, cid: str) -> None:
        run = self.runs.pop(cid, None)
        if run is not None:
            run.cancel()
        group = self.catalog_groups.get(cid)
        if group is not None:
            group.set_idle("Stopped.")
        self.relayout()

    def _current_run(self, cid: str) -> bool:
        run = self.runs.get(cid)
        return run is not None and run is self.sender()

    def _agentic_progress(self, cid: str, text: str) -> None:
        group = self.catalog_groups.get(cid)
        if group is not None and self._current_run(cid):
            group.set_running(text)
            self.relayout()

    def _agentic_done(self, cid: str, out: dict) -> None:
        if not self._current_run(cid):
            return
        self.runs.pop(cid, None)
        group = self.catalog_groups.get(cid)
        if group is None:
            return
        hits = out.get("results") or []
        q = out.get("query", "")
        families = out.get("families") or []
        if out.get("picked_family") and not families:
            families = group.shown_families  # a family picked: its siblings stay, to switch to another
        when = " (from a search a moment ago)" if out.get("cached") else f" · {out.get('seconds', 0):g} s"
        if hits and "rows" in out:  # a vendor family's rows: shown with its spec filters
            group.show_rows(out, families, when)
            self.relayout()
            return
        if hits:
            total = int(out.get("total") or 0)
            where = out.get("family") or out.get("picked_family")
            note = (f"{where} · " if where else "") + (f"{total:,} parts, showing {len(hits)}" if total > len(hits)
                                                         else f"{len(hits)} part{'s' if len(hits) != 1 else ''}")
            note += f" for “{q}”" + when
        elif families:
            note = f"“{q}” spans {len(families)} product famil{'ies' if len(families) != 1 else 'y'}: pick one" + when
        else:
            if out.get("note"):
                note = out["note"] + when  # McMaster's reading ("608" → a bearing trade number)
            else:
                why = out.get("agent_said") or "; ".join(out.get("problems") or []) or ""
                note = f"Nothing found for “{q}”" + (f": {why}" if why else ".")
        group.set_hits(hits, note, families, out.get("picked_family") or out.get("family"))
        self.relayout()

    def _agentic_failed(self, cid: str, why: str) -> None:
        if not self._current_run(cid):
            return
        self.runs.pop(cid, None)
        group = self.catalog_groups.get(cid)
        if group is not None:
            group.set_error(why)
        self.relayout()

    def hit_rows(self, cid: str) -> list[HitRow]:
        group = self.catalog_groups.get(cid)
        return list(group.rows) if group is not None else []

    def set_kernel(self, kernel) -> None:
        """The kernel worker that renders the built-in catalog's images (the window's)."""
        self.thumbs.set_kernel(kernel)
        for row in self.rows:
            if not row.thumb.has_image:
                row.show_thumb()

    def shutdown(self) -> None:
        """Stop the agentic searches still running and the image threads (the window is closing)."""
        for run in list(self.runs.values()):
            run.cancel()
        self.runs.clear()
        self.thumbs.shutdown()

    def relayout(self) -> None:
        """Lay the sections out now (not at the next event): word-wrapped labels get their height
        for the current width, and the body is exactly as wide as the viewport."""
        full = self.scroll.width() - 2 * self.scroll.frameWidth()
        avail = self.scroll.height() - 2 * self.scroll.frameWidth()
        if full <= 0:
            return
        for w in self.sections.values():
            if w.layout() is not None:
                w.layout().invalidate()
        self.body.invalidate()

        def height_for(width: int) -> int:
            h = self.body.totalHeightForWidth(width) if self.body.hasHeightForWidth() else -1
            return h if h > 0 else self.body.totalSizeHint().height()

        width, height = full, height_for(full)
        bar = self.scroll.verticalScrollBar().sizeHint().width()
        if height > avail:  # the vertical scroll bar will show: lay out for the narrower viewport
            width = full - bar
            height = height_for(width)
        need = self.body.totalMinimumSize().width()
        if need > width:  # never narrower than the widest thing that cannot wrap: the dock grows instead
            m = self.layout().contentsMargins()
            self.setMinimumWidth(need + bar + m.left() + m.right() + 2 * self.scroll.frameWidth())
            width = max(width, need)
        self.body_widget.resize(width, max(height, avail))
        self.body.activate()

    def _vendor_status_shown(self) -> None:
        if self.isVisible():  # hidden (behind the Agent tab as the window opens): showing lays it out
            self.relayout()

    def read_vendors(self) -> None:
        """Read the API status of each vendor not read yet (on threads)."""
        for sec in self.vendor_sections.values():
            if sec.unread:
                sec.refresh(wait=False)

    def set_on_screen(self, on: bool) -> None:
        """The window's word whether the panel's dock tab shows (``QDockWidget.visibilityChanged``): Qt keeps a dock
        behind another tab "visible", only moved off screen, so ``showEvent`` does not say."""
        self.on_screen = on
        if on:
            self.read_vendors()

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self.relayout()

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        if self.on_screen is not False:
            self.read_vendors()
        self.relayout()
        QTimer.singleShot(0, self.relayout)

    # ------------------------------------------------------------------ search
    def run_search(self) -> None:
        query = self.search_box.text().strip()
        self.reload_catalogs()
        self._search_offline_catalogs(query)
        for r in self.rows:
            self.thumbs.release(r)
            self.results_box.removeWidget(r)
            r.hide()
            r.deleteLater()
        self.rows = []
        self.results = search(query, limit=8) if query else []
        self.thumbs.ratio = max(2.0, self.devicePixelRatioF())  # sharp on a 2x (or denser) screen
        for i, res in enumerate(self.results):
            row = ResultRow(res, primary=i == 0, thumbs=self.thumbs)
            row.dropRequested.connect(self.dropInRequested)
            self.results_box.addWidget(row)
            if self.isVisible():
                row.show()  # now, not at the next event: the relayout below needs it
            self.rows.append(row)
        if not query:
            self.empty.setText("Type what you need: a bearing, a screw, a motor, an extrusion …")
            self.order.setText("")
        elif not self.results:
            self.empty.setText("Nothing in the built-in catalog. Press Enter to search McMaster-Carr, or drop a STEP "
                               "here.")
            self.order.setText("")
        else:
            top = self.results[0]
            if top.get("far"):
                self.empty.setText(f"<b>Not in the built-in catalog: press Enter to search McMaster-Carr.</b> Nothing "
                                   f"near {html.escape(top['far'])}; the nearest are listed below.")
                self.order.setText("")
            elif top.get("unmatched"):
                self.empty.setText(f"No exact match ({html.escape(', '.join(top['unmatched']))}); the nearest are listed. "
                                   "For the exact part, press Enter to search McMaster-Carr.")
            else:
                self.empty.setText("")
            if not top.get("far"):
                self.order.setText(f"Order as: McMaster search \"{html.escape(top['order_as']['search'])}\" · stored as "
                                   "text in the BOM")
        for sec in self.vendor_sections.values():
            sec.search_button.setEnabled(bool(query))
        self.empty.setVisible(bool(self.empty.text()))
        self.order.setVisible(bool(self.order.text()))
        self.far = bool(self.results and self.results[0].get("far")) or bool(query and not self.results)
        self._lead_with_vendors(self.far)
        self.relayout()

    def vendor_term(self) -> str:
        query = self.search_box.text().strip()
        top = self.results[0] if self.results else None
        return top["order_as"]["search"] if top and not top.get("unmatched") else query

    def refresh_vendors(self) -> None:
        for sec in self.vendor_sections.values():
            sec.refresh()
        self.relayout()

    # ------------------------------------------------------------------ notices
    def _notice(self, key: str, text: str, actions: list[tuple[str, str, Any]]) -> QFrame:
        self.clear_notice(key)
        box = QFrame()
        box.setObjectName("vendorNotice")
        box.setStyleSheet(f"QFrame#vendorNotice {{ background:{NOTICE_BG}; border:1px solid {NOTICE_BORDER}; border-radius:6px; }}"
                          " QLabel { background:transparent; }")
        col = QVBoxLayout(box)
        col.setContentsMargins(8, 4, 8, 4)
        col.setSpacing(3)
        lay = QHBoxLayout()
        lab = QLabel(text)
        lab.setWordWrap(True)
        lab.setTextFormat(Qt.TextFormat.RichText)
        col.addWidget(lab)
        col.addLayout(lay)
        lay.addStretch(1)
        box.buttons = {}
        for label, name, fn in actions:
            b = QPushButton(label)
            b.setObjectName(name)
            b.clicked.connect(fn)
            lay.addWidget(b)
            box.buttons[name] = b
        box.label = lab
        self.notice_box.addWidget(box)
        if self.isVisible():
            box.show()
        self.notices[key] = box
        self.relayout()
        return box

    def clear_notice(self, key: str) -> None:
        box = self.notices.pop(key, None)
        if box is not None:
            self.notice_box.removeWidget(box)
            box.hide()
            box.deleteLater()
            self.relayout()

    def show_missing_models(self, items: list[dict[str, Any]]) -> None:
        """Vendor models the project lacks (git-ignored vendor CAD): offer a re-fetch each."""
        for key in [k for k in self.notices if k.startswith("missing:")]:
            self.clear_notice(key)
        for it in items:
            how = (f"from {html.escape(it['vendor_name'])}" if it.get("can_fetch") else
                   "on its product page (you download it and drop it here)")
            self._notice(f"missing:{it['component']}",
                         f"<b>{html.escape(it['component'])}</b>: its {html.escape(it['vendor_name'])} model is not in "
                         f"this project ({html.escape(it['vendor_name'])} CAD is git-ignored). Re-fetch "
                         f"{html.escape(it['part_number'])} {how}?",
                         [("Re-fetch", f"refetch_{it['component']}",
                           lambda _=False, c=it["component"]: self.refetchRequested.emit(c))])

    def offer_unsubscribe(self, vendor_id: str, part_number: str, component: str) -> None:
        v = vendors.get(vendor_id)
        name = v.name if v else vendor_id
        key = f"unsub:{vendor_id}:{part_number}"

        def unsub(_=False):
            self.clear_notice(key)
            self.unsubscribeRequested.emit(vendor_id, part_number)

        self._notice(key, f"{html.escape(component)} ({html.escape(part_number)}) left this project. Unsubscribe it "
                          f"from your {html.escape(name)} API account? Subscriptions count against the account's cap; "
                          "keep it if another project uses it.",
                     [("Unsubscribe", f"unsubscribe_{part_number}", unsub),
                      ("Keep", f"keep_{part_number}", lambda _=False: self.clear_notice(key))])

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
        """Every imported STEP or vendor component of the project, including one whose vendor model
        is not downloaded (Drop in, Add to My library where the vendor allows it)."""
        for w in self.project_rows.values():
            self.project_box.removeWidget(w)
            w.hide()
            w.deleteLater()
        self.project_rows = {}
        for item in items:
            prov = item.get("provenance") or {}
            if prov.get("kind") != "bought" or prov.get("library"):
                continue
            row = QFrame()
            row.setObjectName("projectRow")
            col = QVBoxLayout(row)  # the text, then its buttons: reflows down to a narrow panel
            col.setContentsMargins(0, 3, 0, 3)
            col.setSpacing(2)
            lay = QHBoxLayout()
            vend = vendors.get(prov.get("vendor"))
            who = f"{vend.name if vend else prov.get('vendor')} {prov.get('part_number') or ''}".strip()
            spec = spec_text(prov.get("spec") or {}, 3)
            state = (f"<br><span style='color:{WARN}'>⚠ model not downloaded · Re-fetch above</span>"
                     if item.get("missing_model") else "")
            lab = QLabel(f"<b>{html.escape(item['name'])}</b> <span style='color:{MUTE}'>"
                         f"{html.escape(who)}{' · ' + html.escape(spec) if spec else ''}</span>{state}")
            lab.setTextFormat(Qt.TextFormat.RichText)
            lab.setWordWrap(True)
            lab.setToolTip(prov.get("description", ""))
            col.addWidget(lab)
            col.addLayout(lay)
            lay.addStretch(1)
            drop = QPushButton("Drop in")
            drop.setObjectName("projectDropIn")
            drop.clicked.connect(lambda _=False, n=item["name"]: self.placeRequested.emit(n))
            add = QPushButton("Add to library")
            add.setObjectName("addToLibrary")
            if vend is not None and not vend.policy.may_add_to_library:
                add.setToolTip(f"{vend.name}'s terms keep its CAD in the project it was imported into: it cannot go "
                               "into My library")
            if item.get("missing_model"):
                add.setEnabled(False)
                add.setToolTip("The model is not downloaded here; re-fetch it first")
            add.clicked.connect(lambda _=False, n=item["name"]: self.addToLibraryRequested.emit(n))
            lay.addWidget(drop)
            lay.addWidget(add)
            self.project_box.addWidget(row)
            if self.isVisible():
                row.show()
            self.project_rows[item["name"]] = row
        self.project_empty.setVisible(not self.project_rows)
        self.relayout()

    def show_library_message(self, text: str, error: bool = True) -> None:
        self.library_message.setStyleSheet(f"color:{ERROR if error else OK}")
        self.library_message.setText(text)
        self.library_message.setVisible(bool(text))
        self.relayout()

    def refresh_library(self) -> None:
        for w in self.library_rows.values():
            self.library_box.removeWidget(w)
            w.hide()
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
            if self.isVisible():
                row.show()
            self.library_rows[e["name"]] = row
        self.library_empty.setText("" if self.library_rows else
                                   f"Your own STEP parts, for every project ({_breakable(str(library.library_dir()))}). "
                                   "Add one from "
                                   "IN THIS PROJECT above.")
        self.library_empty.setVisible(not self.library_rows)
        self.relayout()

    # ------------------------------------------------------------------ files
    def _choose_file(self) -> None:
        """The STEP file picker, opened in the project's root folder every time (never the last folder used)."""
        start = self.project_root if self.project_root is not None and self.project_root.is_dir() else Path.home()
        path, _ = QFileDialog.getOpenFileName(self, "Import a STEP file", str(start), "STEP (*.step *.stp *.STEP *.STP)")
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
            app_settings().setValue(SETTING_WATCH, "true" if on else "false")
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
        self.relayout()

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

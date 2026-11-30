"""The in-app vendor browser: a plain Qt WebEngine browser on the vendor's site, driven by the user.

Gusset opens it at the page the user (or the agent, with the user's agreement) asked for: the
vendor's search for a query, or a part number's product page. From there the user browses, signs
in and downloads like in any browser. Gusset does not script the page: no injected JavaScript, no
reading of the page or its DOM, no automated clicks or navigation. What it does:

* a persistent profile per vendor (``<config>/browser/<vendor>``) so the user's login sticks;
* intercepts downloads (``QWebEngineProfile.downloadRequested``): a STEP goes straight to the
  project's ``.gusset/staging/downloads/`` (never the Downloads folder), then ``stepDownloaded``
  hands it to the import (part number from the page URL and the file name, one confirm dialog);
  anything else is cancelled with a note.

Tests: ``GUSSET_BROWSER_REWRITE="<the vendor's site>=http://127.0.0.1:8000"`` serves the vendor's
pages from a local stand-in, and ``GUSSET_BROWSER_BLOCK="mcmaster.com"`` blocks (and records) any
request to those hosts, so no test reaches McMaster.
"""

from __future__ import annotations

import html
import os
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

from PySide6.QtCore import QObject, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWebEngineCore import (
    QWebEngineDownloadRequest,
    QWebEnginePage,
    QWebEngineProfile,
    QWebEngineUrlRequestInterceptor,
)
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QSizePolicy, QVBoxLayout, QWidget

from ..vendors.base import Vendor
from .panels import MUTE
from .theme import ACCENT, BORDER, CHROME, DISABLED, ERROR, OK, SURFACE_ALT

STEP_SUFFIXES = (".step", ".stp")
_PROFILES: dict[str, QWebEngineProfile] = {}
BLOCKED: list[str] = []  # requests the test guard blocked


def _rewrites() -> list[tuple[str, str]]:
    out = []
    for pair in filter(None, (os.environ.get("GUSSET_BROWSER_REWRITE") or "").split(",")):
        real, _, local = pair.partition("=")
        if real and local:
            out.append((real.rstrip("/"), local.rstrip("/")))
    return out


def _encoded(url: QUrl) -> str:
    return bytes(url.toEncoded()).decode("ascii", "replace")


def to_browser(url: str) -> str:
    for real, local in _rewrites():
        if url.startswith(real):
            return local + url[len(real):]
    return url


def from_browser(url: str) -> str:
    for real, local in _rewrites():
        if url.startswith(local):
            return real + url[len(local):]
    return url


class _Guard(QWebEngineUrlRequestInterceptor):
    def __init__(self, hosts: list[str], parent: QObject | None = None):
        super().__init__(parent)
        self.hosts = [h.lower() for h in hosts]

    def interceptRequest(self, info) -> None:  # noqa: N802 - Qt override
        host = info.requestUrl().host().lower()
        if any(host == h or host.endswith("." + h) for h in self.hosts):
            BLOCKED.append(info.requestUrl().toString())
            info.block(True)


def profile_for(vendor_id: str) -> QWebEngineProfile:
    """The vendor's persistent profile (cookies and storage survive restarts)."""
    if vendor_id in _PROFILES:
        return _PROFILES[vendor_id]
    from PySide6.QtWidgets import QApplication

    from ..vendors.settings import config_dir

    prof = QWebEngineProfile(f"gusset-{vendor_id}", QApplication.instance())
    root = config_dir() / "browser" / vendor_id
    root.mkdir(parents=True, exist_ok=True)
    prof.setPersistentStoragePath(str(root / "storage"))
    prof.setCachePath(str(root / "cache"))
    prof.setPersistentCookiesPolicy(QWebEngineProfile.PersistentCookiesPolicy.ForcePersistentCookies)
    blocked = [h for h in (os.environ.get("GUSSET_BROWSER_BLOCK") or "").split(",") if h.strip()]
    if blocked:
        prof._guard = _Guard(blocked, prof)  # keep a reference
        prof.setUrlRequestInterceptor(prof._guard)
    _PROFILES[vendor_id] = prof
    return prof


def _link_button(text: str) -> QPushButton:
    b = QPushButton(text)
    b.setFlat(True)
    b.setStyleSheet(f"QPushButton {{ color:{ACCENT}; padding:2px 4px; border:0; }} QPushButton:disabled {{ color:{DISABLED}; }}")
    return b


class VendorBrowser(QWidget):
    """One vendor's browser. ``staging`` gives the folder a download goes to (None: no project)."""

    stepDownloaded = Signal(dict)  # {vendor, path, filename, page_url, part_number, description}
    message = Signal(str)

    def __init__(self, vendor: Vendor, staging: Callable[[], Path | None], parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("vendorBrowser")
        self.vendor = vendor
        self.staging = staging
        self.downloads: list[dict[str, Any]] = []
        self.opened: list[str] = []  # the pages Gusset opened (the user's requests), for tests and the log
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        bar = QWidget()
        bar.setObjectName("browserBar")
        bar.setStyleSheet(f"QWidget#browserBar {{ background:{CHROME}; border-bottom:1px solid {BORDER}; }}")
        row = QHBoxLayout(bar)
        row.setContentsMargins(6, 3, 6, 3)
        self.back = QPushButton("←")
        self.forward = QPushButton("→")
        self.reload = QPushButton("⟳")
        for b, tip in ((self.back, "Back"), (self.forward, "Forward"), (self.reload, "Reload")):
            b.setFixedWidth(30)
            b.setToolTip(tip)
            row.addWidget(b)
        self.address = QLabel()
        self.address.setObjectName("browserAddress")
        self.address.setStyleSheet(f"color:{MUTE}; font-size:11px; padding:0 6px")
        self.address.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        row.addWidget(self.address, 1)
        self.external = _link_button("Open in my browser ↗")
        self.external.setToolTip("Open this page in your own browser instead")
        row.addWidget(self.external)
        lay.addWidget(bar)
        self.note = QLabel(f"You are browsing {html.escape(vendor.name)} yourself; Gusset only takes the STEP files you "
                           "download here and imports them into this project.")
        self.note.setObjectName("browserNote")
        self.note.setWordWrap(True)
        self.note.setStyleSheet(f"color:{MUTE}; font-size:11px; padding:3px 8px; background:{SURFACE_ALT}")
        lay.addWidget(self.note)
        self.view = QWebEngineView()
        self.profile = profile_for(vendor.id)
        self.page = QWebEnginePage(self.profile, self.view)
        self.view.setPage(self.page)
        lay.addWidget(self.view, 1)
        self.status = QLabel()
        self.status.setObjectName("browserStatus")
        self.status.setWordWrap(True)
        self.status.setStyleSheet("font-size:11px; padding:3px 8px")
        self.status.hide()
        lay.addWidget(self.status)
        self.back.clicked.connect(self.view.back)
        self.forward.clicked.connect(self.view.forward)
        self.reload.clicked.connect(self.view.reload)
        self.external.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(self.current_url())))
        self.view.urlChanged.connect(self._url_changed)
        self.profile.downloadRequested.connect(self._download)

    def shutdown(self) -> None:
        """Delete the page before its profile goes (Qt WebEngine warns otherwise)."""
        try:
            self.profile.downloadRequested.disconnect(self._download)
        except (RuntimeError, TypeError):
            pass
        import shiboken6

        self.view.stop()
        self.view.setPage(QWebEnginePage(self.view))  # a throwaway default-profile page, so ours can go now
        if shiboken6.isValid(self.page):
            shiboken6.delete(self.page)

    # ------------------------------------------------------------ navigation (the user's request only)
    def open(self, url: str) -> None:
        self.opened.append(url)
        self.view.setUrl(QUrl(to_browser(url)))

    def current_url(self) -> str:
        return from_browser(_encoded(self.view.url()))

    def _url_changed(self, url: QUrl) -> None:
        self.address.setText(html.escape(from_browser(url.toString())))
        self.back.setEnabled(self.view.history().canGoBack())
        self.forward.setEnabled(self.view.history().canGoForward())

    def show_status(self, text: str, error: bool = False) -> None:
        self.status.setStyleSheet(f"font-size:11px; padding:3px 8px; color:{ERROR if error else OK}")
        self.status.setText(text)
        self.status.setVisible(bool(text))
        self.message.emit(text)

    # ------------------------------------------------------------ downloads
    def _download(self, req: QWebEngineDownloadRequest) -> None:
        if req.page() is not None and req.page() is not self.page:
            return  # another browser of the same profile
        name = req.suggestedFileName() or req.downloadFileName() or "download"
        if Path(name).suffix.lower() not in STEP_SUFFIXES:
            req.cancel()
            self.show_status(f"{name}: Gusset takes STEP files here (.step, .stp). Use your own browser for other "
                             "files.", error=True)
            return
        folder = self.staging()
        if folder is None:
            req.cancel()
            self.show_status("Open a project first: the STEP goes into a project.", error=True)
            return
        folder.mkdir(parents=True, exist_ok=True)
        safe = re.sub(r"[^\w.\- ]+", "_", Path(name).name).strip() or "download.step"
        target, n = folder / safe, 1
        while target.exists():
            n += 1
            target = folder / f"{Path(safe).stem}_{n}{Path(safe).suffix}"
        page_url = from_browser(_encoded(req.page().url() if req.page() is not None else self.view.url()))
        req.setDownloadDirectory(str(folder))
        req.setDownloadFileName(target.name)
        req.isFinishedChanged.connect(lambda r=req, u=page_url, original=name: self._finished(r, u, original))
        self.show_status(f"Downloading {name} into the project…")
        req.accept()

    def _finished(self, req: QWebEngineDownloadRequest, page_url: str, original: str) -> None:
        if not req.isFinished():
            return
        if req.state() != QWebEngineDownloadRequest.DownloadState.DownloadCompleted:
            self.show_status(f"{original}: download {req.interruptReasonString() or 'cancelled'}", error=True)
            return
        path = Path(req.downloadDirectory()) / req.downloadFileName()
        info = {"vendor": self.vendor.id, "path": str(path), "filename": original, "page_url": page_url,
                "part_number": self.vendor.part_number_from(page_url, original),
                "description": self.vendor.description_from(original)}
        self.downloads.append(info)
        self.show_status(f"Downloaded {original}" + (f" (part {info['part_number']})" if info["part_number"] else ""))
        self.stepDownloaded.emit(info)

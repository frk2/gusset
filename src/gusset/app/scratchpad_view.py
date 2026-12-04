"""The scratchpad's page and its bar: the agent's HTML beside the viewport (``gusset.scratchpad``).

The page is the agent's own HTML in a Qt WebEngine view with an off-the-record profile. It may use inline CSS, SVG
and JavaScript, but nothing leaves the machine: every request other than the page itself (``data:``, ``blob:``)
is blocked, and a click on any link but the page's ``gusset:`` links opens nothing. ``gusset:view/<id>`` and
``gusset:model/<id>`` links come out as ``linkClicked(kind, target)``: the window glides the camera there.
"""

from __future__ import annotations

import html as html_lib
from typing import Any

from PySide6.QtCore import QSize, Qt, QUrl, Signal
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QScrollArea,
    QSizePolicy,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from ..scratchpad import browser_html, link_target
from .theme import ACCENT, BORDER, CURRENT, MUTE, SURFACE, TEXT

LOCAL_SCHEMES = ("data", "blob", "about")  # the page itself; everything else is the network
BLOCKED: list[str] = []  # requests the page made and the guard blocked (this process; tests read it)


def _guard(parent=None):
    from PySide6.QtWebEngineCore import QWebEngineUrlRequestInterceptor

    class Guard(QWebEngineUrlRequestInterceptor):
        def interceptRequest(self, info) -> None:  # noqa: N802 - Qt override
            url = info.requestUrl()
            if url.scheme() not in LOCAL_SCHEMES:
                BLOCKED.append(url.toString()[:200])
                info.block(True)

    return Guard(parent)


_PROFILE = None


def _profile():
    """The pages' shared profile: off the record (no cookies, cache or storage on disk), every request but the page
    itself blocked. It belongs to the application, so it outlives every page (Qt wants a page gone before its
    profile)."""
    global _PROFILE
    if _PROFILE is None:
        from PySide6.QtWebEngineCore import QWebEngineProfile
        from PySide6.QtWidgets import QApplication

        _PROFILE = QWebEngineProfile(QApplication.instance())
        _PROFILE.setUrlRequestInterceptor(_guard(_PROFILE))
    return _PROFILE


def base_style() -> str:
    """Gusset's look for the agent's page (its own CSS comes after and wins): the theme's font, text and accent."""
    family = ", ".join(f'"{f}"' for f in CURRENT.font)
    return (f"<style>html{{font: 13px/1.5 {family}, system-ui, sans-serif; color: {TEXT}; background: {SURFACE}}}"
            f"body{{margin: 14px 16px}} h1,h2,h3{{line-height: 1.25; margin: 0.2em 0 0.5em}} h1{{font-size: 19px}}"
            f"h2{{font-size: 16px}} h3{{font-size: 15px}} a{{color: {ACCENT}; font-weight: 600; text-decoration: none}}"
            f"a:hover{{text-decoration: underline}} table{{border-collapse: collapse}}"
            f"th,td{{border-bottom: 1px solid {BORDER}; padding: 3px 8px 3px 0; text-align: left}}"
            f"small,.mute{{color: {MUTE}}}</style>")


class ScrollRow(QScrollArea):
    """A row of buttons that scrolls sideways when its pane is narrower than the row (the viewport beside the
    scratchpad's page), instead of holding the pane at the row's width."""

    def __init__(self, row: QWidget, parent: QWidget | None = None):
        super().__init__(parent)
        self.setWidget(row)
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self._overflow = False

    def _overflows(self) -> bool:
        return self.widget().minimumSizeHint().width() > self.width()

    def sizeHint(self) -> QSize:  # noqa: N802 - Qt override
        row = self.widget()
        extra = self.horizontalScrollBar().sizeHint().height() if self._overflows() else 0
        return QSize(row.sizeHint().width(), max(row.sizeHint().height(), row.minimumSizeHint().height()) + extra)

    def minimumSizeHint(self) -> QSize:  # noqa: N802 - Qt override
        return QSize(0, self.sizeHint().height())

    def resizeEvent(self, event) -> None:  # noqa: N802 - Qt override
        super().resizeEvent(event)
        if self._overflows() != self._overflow:
            self._overflow = not self._overflow
            self.setFixedHeight(self.sizeHint().height())
            self.updateGeometry()


class ScratchpadPage(QWidget):
    """The agent's page. WebEngine loads on first use (``set_page``)."""

    linkClicked = Signal(str, str)  # kind ("view" or "model"), target

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("scratchpadPage")
        self.view = None
        self.html = ""
        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self.setMinimumWidth(260)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

    def _ensure_view(self):
        if self.view is not None:
            return self.view
        from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineSettings
        from PySide6.QtWebEngineWidgets import QWebEngineView

        owner = self

        class Page(QWebEnginePage):
            def acceptNavigationRequest(self, url: QUrl, nav_type, is_main: bool) -> bool:  # noqa: N802
                text = url.toString()
                target = link_target(text)
                if target is not None:
                    owner.linkClicked.emit(*target)
                    return False
                return url.scheme() in LOCAL_SCHEMES and is_main  # the page itself loads; no link leaves it

            def createWindow(self, _type):  # noqa: N802 - target=_blank and window.open open nothing
                return None

        profile = _profile()
        view = QWebEngineView(self)
        page = Page(profile, view)
        settings = page.settings()
        settings.setAttribute(QWebEngineSettings.WebAttribute.LocalContentCanAccessRemoteUrls, False)
        settings.setAttribute(QWebEngineSettings.WebAttribute.LocalContentCanAccessFileUrls, False)
        settings.setAttribute(QWebEngineSettings.WebAttribute.LocalStorageEnabled, False)
        settings.setAttribute(QWebEngineSettings.WebAttribute.JavascriptCanOpenWindows, False)
        settings.setAttribute(QWebEngineSettings.WebAttribute.PluginsEnabled, False)
        view.setPage(page)
        self._page = page
        self._layout.addWidget(view)
        self.view = view
        return view

    def set_page(self, html: str) -> None:
        self.html = html
        self._ensure_view().setHtml(base_style() + browser_html(html), QUrl("about:blank"))

    def shutdown(self) -> None:
        """Delete the page before its profile goes (Qt WebEngine warns otherwise)."""
        if self.view is None:
            return
        import shiboken6
        from PySide6.QtWebEngineCore import QWebEnginePage

        page = self._page
        self.view.stop()
        self.view.setPage(QWebEnginePage(self.view))  # a throwaway default-profile page, so ours can go now
        if shiboken6.isValid(page):
            shiboken6.delete(page)
        self.view = None
        self._layout.itemAt(0).widget().deleteLater()

    def click_link(self, kind: str, target: str) -> None:
        """What a click on the page's ``gusset:{kind}/{target}`` link does (tests; the page's own clicks)."""
        self.linkClicked.emit(kind, target)


class ScratchpadBar(QWidget):
    """Above the viewport and the page: whose scratchpad it is, the model it shows, and Hide."""

    hideRequested = Signal()
    modelRequested = Signal(str)  # a model to show: staged, project or a proposal's id

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("scratchpadBar")
        self.label = QLabel("", objectName="scratchpadTitle")
        self.label.setTextFormat(self.label.textFormat().RichText)
        self.label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.models = QWidget()
        self._models = QHBoxLayout(self.models)
        self._models.setContentsMargins(0, 0, 0, 0)
        self._models.setSpacing(4)
        self.hide_button = QToolButton(text="Hide scratchpad ✕", objectName="scratchpadHide")
        self.hide_button.setToolTip("Back to the view you had (Esc)")
        self.hide_button.clicked.connect(self.hideRequested)
        row = QHBoxLayout(self)
        row.setContentsMargins(10, 4, 8, 4)
        row.setSpacing(8)
        tag = QLabel("Scratchpad", objectName="scratchpadTag")
        row.addWidget(tag)
        row.addWidget(self.label, 1)
        row.addWidget(self.models)
        row.addWidget(self.hide_button)

    def set_record(self, owner: str, record: dict[str, Any], model: str | None) -> None:
        """Show ``owner``'s scratchpad (the main agent's, or a task's) with ``model`` the one in the viewport."""
        who = "the main agent" if owner == "main" else f"{owner}'s agent"
        self.label.setText(f"<b>{html_lib.escape(record.get('title') or '')}</b> "
                           f'<span style="color:{MUTE}">· from {html_lib.escape(who)}</span>')
        while self._models.count():
            item = self._models.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        choices = []
        if owner != "main":
            choices.append(("staged", "Staged"))
        choices.append(("project", "Project"))
        choices += [(p["id"], f"{p['id']} · {p.get('label') or p['id']}") for p in record.get("proposals") or []]
        diff = (record.get("model") or {}).get("diff")
        if diff:
            choices.insert(0, (f"diff:{diff}", f"Diff {diff}"))
        if len(choices) < 2 and not record.get("proposals"):
            self.models.hide()
            return
        for key, text in choices:
            b = QToolButton(text=text, checkable=True, objectName="scratchpadModel")
            b.setChecked(key == model)
            b.setToolTip("Proposal: built on a scratch copy, not staged" if key not in ("staged", "project")
                         and not key.startswith("diff:") else "")
            b.clicked.connect(lambda _=False, k=key: self.modelRequested.emit(k))
            self._models.addWidget(b)
        self.models.show()

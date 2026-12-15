"""Settings → Vendors: one page per registered vendor, built from its ``settings_schema()``.
Secret fields go to the OS keyring (never shown again: a stored secret shows as "stored in the OS
keyring" and an empty field keeps it); "Test connection" signs in; "Sign out" ends the session."""

from __future__ import annotations

import html

from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from .. import vendors
from ..vendors.base import Vendor, VendorError
from .panels import MUTE
from .theme import ERROR


class VendorPage(QWidget):
    def __init__(self, vendor: Vendor, parent: QWidget | None = None):
        super().__init__(parent)
        self.vendor = vendor
        self.fields: dict[str, QLineEdit] = {}
        lay = QVBoxLayout(self)
        caps = ", ".join(sorted(vendor.capabilities))
        pol = vendor.policy
        rules = []
        if not pol.cad_redistributable:
            rules.append("its CAD stays in the project it was imported into (git-ignored)")
        if not pol.may_add_to_library:
            rules.append("never in My library")
        if not pol.may_cache_globally:
            rules.append("nothing cached outside the project")
        intro = QLabel(f"<b>{html.escape(vendor.name)}</b> · {html.escape(caps)}"
                       + (f"<br><span style='color:{MUTE}'>{html.escape('; '.join(rules).capitalize())}.</span>"
                          if rules else ""))
        intro.setWordWrap(True)
        lay.addWidget(intro)
        form = QFormLayout()
        schema = vendor.settings_schema()
        for f in schema:
            edit = QLineEdit()
            edit.setObjectName(f"vendorSetting_{f.key}")
            if f.kind == "password":
                edit.setEchoMode(QLineEdit.EchoMode.Password)
            if f.secret:
                stored = False
                try:
                    stored = bool(vendor.settings.get(f.key))
                except VendorError:
                    pass
                edit.setPlaceholderText("stored in the OS keyring" if stored else "")
            else:
                edit.setText(vendor.settings.get(f.key) or "")
            edit.setToolTip(f.help)
            if f.kind == "file":
                row = QHBoxLayout()
                row.addWidget(edit, 1)
                pick = QPushButton("Choose…")
                pick.clicked.connect(lambda _=False, e=edit, flt=f.file_filter: self._pick(e, flt))
                row.addWidget(pick)
                holder = QWidget()
                holder.setLayout(row)
                row.setContentsMargins(0, 0, 0, 0)
                form.addRow(f.label, holder)
            else:
                form.addRow(f.label, edit)
            self.fields[f.key] = edit
        lay.addLayout(form)
        if not schema:
            lay.addWidget(QLabel("Nothing to set up."))
        self.status = QLabel()
        self.status.setObjectName("vendorSettingsStatus")
        self.status.setWordWrap(True)
        lay.addWidget(self.status)
        buttons = QHBoxLayout()
        self.test = QPushButton("Save and test connection")
        self.test.clicked.connect(self.save_and_test)
        self.sign_out = QPushButton("Sign out")
        self.sign_out.clicked.connect(self._sign_out)
        self.forget = QPushButton("Remove credentials")
        self.forget.clicked.connect(self._forget)
        for b in (self.test, self.sign_out, self.forget):
            b.setEnabled(bool(schema))
            buttons.addWidget(b)
        buttons.addStretch(1)
        lay.addLayout(buttons)
        note = QLabel("Secrets are kept only in the OS keyring. Gusset uses the vendor's API only for part numbers "
                      "you or the agent look up, within its limits.")
        note.setWordWrap(True)
        note.setProperty("smallText", True)
        note.setStyleSheet(f"color:{MUTE}")
        lay.addWidget(note)
        lay.addStretch(1)
        self._show_status()

    def _pick(self, edit: QLineEdit, flt: str) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Choose a file", edit.text(), flt or "All files (*)")
        if path:
            edit.setText(path)

    def _show_status(self, text: str | None = None, error: bool = False) -> None:
        if text is None:
            text = self.vendor.status().get("text", "")
        self.status.setStyleSheet(f"color:{ERROR if error else MUTE}")
        self.status.setText(text)

    def save(self) -> None:
        for f in self.vendor.settings_schema():
            value = self.fields[f.key].text().strip()
            if f.secret and not value:
                continue  # empty keeps the stored secret
            self.vendor.settings.set(f.key, value or None)
        if hasattr(self.vendor, "reset"):
            self.vendor.reset()

    def save_and_test(self) -> None:
        try:
            self.save()
            out = self.vendor.test_connection()
            self._show_status(out.get("text", "Connected"))
        except VendorError as exc:
            self._show_status(str(exc), error=True)

    def _sign_out(self) -> None:
        try:
            self.vendor.sign_out()
            self._show_status("Signed out")
        except VendorError as exc:
            self._show_status(str(exc), error=True)

    def _forget(self) -> None:
        try:
            self.vendor.sign_out()
        except VendorError:
            pass
        self.vendor.settings.clear()
        for e in self.fields.values():
            e.clear()
            e.setPlaceholderText("")
        self._show_status("Credentials removed")


class VendorSettingsDialog(QDialog):
    def __init__(self, parent: QWidget | None = None, select: str | None = None):
        super().__init__(parent)
        self.setWindowTitle("Vendors")
        self.setObjectName("vendorSettings")
        self.resize(560, 420)
        lay = QVBoxLayout(self)
        self.tabs = QTabWidget()
        self.pages: dict[str, VendorPage] = {}
        for v in vendors.vendors().values():
            page = VendorPage(v)
            self.pages[v.id] = page
            self.tabs.addTab(page, v.name)
        if select in self.pages:
            self.tabs.setCurrentWidget(self.pages[select])
        lay.addWidget(self.tabs, 1)
        errors = vendors.load_errors()
        if errors:
            err = QLabel("Addons that did not load: " + "; ".join(f"{e['entry_point']} ({e['error']})" for e in errors))
            err.setWordWrap(True)
            err.setProperty("smallText", True)
            err.setStyleSheet(f"color:{ERROR}")
            lay.addWidget(err)
        box = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Close)
        box.accepted.connect(self._save)
        box.rejected.connect(self.reject)
        lay.addWidget(box)

    def _save(self) -> None:
        for page in self.pages.values():
            page.save()
        self.accept()

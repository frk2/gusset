"""Per-user vendor settings. Secret fields (passwords, the API token) go to the OS keyring
(``keyring``: Secret Service on Linux, Credential Manager on Windows, Keychain on macOS) under the
service ``gusset/<vendor id>`` and never into a project, a log or the settings file. Plain fields
(a certificate's path) and small state (the API backoff, the part numbers subscribed through the
API) go to ``vendors.json`` in Gusset's config folder.

Config folder: Linux ``$XDG_CONFIG_HOME/gusset`` (``~/.config/gusset``), Windows
``%APPDATA%\\Gusset``, macOS ``~/Library/Application Support/Gusset``; ``GUSSET_CONFIG`` overrides
it (tests use a temporary folder and an in-memory keyring).
"""

from __future__ import annotations

import json
import os
import sys
import threading
from pathlib import Path
from typing import Any

from .base import SettingField, VendorError

ENV = "GUSSET_CONFIG"
_LOCK = threading.Lock()


def config_dir() -> Path:
    if os.environ.get(ENV):
        return Path(os.environ[ENV]).expanduser()
    if sys.platform == "win32":
        return Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming") / "Gusset"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "Gusset"
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "gusset"


def _path() -> Path:
    return config_dir() / "vendors.json"


def _load() -> dict[str, Any]:
    try:
        return json.loads(_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _save(data: dict[str, Any]) -> None:
    path = _path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=1, sort_keys=True), encoding="utf-8")
    tmp.replace(path)


def _keyring():
    try:
        import keyring
        from keyring.errors import KeyringError
    except ImportError as exc:  # pragma: no cover - keyring is a dependency
        raise VendorError("the keyring package is missing; Gusset keeps vendor secrets only in the OS keyring") from exc
    return keyring, KeyringError


class VendorSettings:
    def __init__(self, vendor_id: str, schema: list[SettingField]):
        self.vendor_id = vendor_id
        self.fields = {f.key: f for f in schema}
        self.service = f"gusset/{vendor_id}"

    # fields of the settings page
    def get(self, key: str) -> str | None:
        f = self.fields.get(key)
        if f is not None and f.secret:
            return self.get_secret(key)
        return _load().get(self.vendor_id, {}).get("settings", {}).get(key) or None

    def set(self, key: str, value: str | None) -> None:
        f = self.fields.get(key)
        if f is not None and f.secret:
            self.set_secret(key, value)
            return
        with _LOCK:
            data = _load()
            section = data.setdefault(self.vendor_id, {}).setdefault("settings", {})
            if value:
                section[key] = value
            else:
                section.pop(key, None)
            _save(data)

    def clear(self) -> None:
        for key in self.fields:
            self.set(key, None)
        self.set_secret("token", None)

    # keyring
    def get_secret(self, key: str) -> str | None:
        keyring, err = _keyring()
        try:
            return keyring.get_password(self.service, key)
        except err as exc:
            raise VendorError(f"the OS keyring is not available ({type(exc).__name__}); Gusset keeps vendor "
                              "secrets only there") from exc

    def set_secret(self, key: str, value: str | None) -> None:
        keyring, err = _keyring()
        try:
            if value:
                keyring.set_password(self.service, key, value)
            elif keyring.get_password(self.service, key) is not None:
                keyring.delete_password(self.service, key)
        except err as exc:
            raise VendorError(f"the OS keyring is not available ({type(exc).__name__}); Gusset keeps vendor "
                              "secrets only there") from exc

    # small non-secret state
    def state(self, key: str, default: Any = None) -> Any:
        return _load().get(self.vendor_id, {}).get("state", {}).get(key, default)

    def set_state(self, key: str, value: Any) -> None:
        with _LOCK:
            data = _load()
            section = data.setdefault(self.vendor_id, {}).setdefault("state", {})
            if value is None:
                section.pop(key, None)
            else:
                section[key] = value
            _save(data)

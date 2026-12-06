"""Gusset's own settings (the view bar's toggles, the last project, the agent's model and effort, dark mode): the one
way to open them. ``GUSSET_SETTINGS`` names an INI file to use instead, so tests never change the user's Gusset."""

from __future__ import annotations

import os

from PySide6.QtCore import QSettings


def app_settings() -> QSettings:
    path = os.environ.get("GUSSET_SETTINGS")
    return QSettings(path, QSettings.Format.IniFormat) if path else QSettings("Gusset", "Gusset")

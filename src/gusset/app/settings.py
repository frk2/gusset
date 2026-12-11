"""Gusset's own settings (the view bar's toggles, the last project, the agent's model and effort, dark mode): the one
way to open them. ``GUSSET_SETTINGS`` names an INI file to use instead, so tests never change the user's Gusset."""

from __future__ import annotations

import os

from PySide6.QtCore import QSettings

SETTING_QUICK = "agent/quick_dispatch"  # Settings ▸ Quick main agent: the dispatcher routes at low effort
SETTING_READY = "agent/ready"  # Settings ▸ Keep agents ready: the dispatcher kept running and a spare task agent
SETTING_AGENT = "agent/cli"  # the agent picker: the CLI of the main agent and new tasks ("claude", "codex", "antigravity")


def agent_option_keys(name: str) -> tuple[str, str]:
    """Where an agent CLI's model and effort are saved (Claude Code's where they always were)."""
    return ("agent/model", "agent/effort") if name == "claude" else (f"agent/{name}/model", f"agent/{name}/effort")


def saved_agent() -> str:
    from ..agent.backends import DEFAULT, NAMES

    name = app_settings().value(SETTING_AGENT, DEFAULT, type=str)
    return name if name in NAMES else DEFAULT


def saved_agent_options(name: str) -> tuple[str, str]:
    model_key, effort_key = agent_option_keys(name)
    settings = app_settings()
    return settings.value(model_key, "", type=str), settings.value(effort_key, "", type=str)


def app_settings() -> QSettings:
    path = os.environ.get("GUSSET_SETTINGS")
    return QSettings(path, QSettings.Format.IniFormat) if path else QSettings("Gusset", "Gusset")

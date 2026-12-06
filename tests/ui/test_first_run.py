"""First run of an installed Gusset: dark by default, Claude Code missing or signed out, Help ▸ About, File ▸ Open example,
OSH Cut's stock list, and links opened with the user's own environment."""

from __future__ import annotations

import pytest
from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices

from gusset import __version__
from gusset.app.capture import capture_window
from tests.ui.helpers import open_window

pytestmark = pytest.mark.gl


@pytest.mark.pr_ui
def test_first_run_without_claude_shows_setup_before_opening_a_project(qtbot, monkeypatch):
    from gusset.app.window import MainWindow

    monkeypatch.setenv("GUSSET_CLAUDE", "no-such-claude-binary")
    window = MainWindow()
    qtbot.addWidget(window)
    qtbot.waitUntil(lambda: window.session.status is not None, timeout=20000)
    assert window.controller.service is None
    assert window.agent.setup.help["state"] == "missing"
    assert "claude auth login" in window.agent.setup.text.text()
    assert window.windowTitle() == f"Gusset {__version__}" and __version__ in window.about_html()


@pytest.mark.pr_ui
def test_dark_mode_is_the_default_and_a_setting(qtbot, monkeypatch):
    """A fresh start is dark; Settings ▸ Dark mode saves the choice for the next start and says so."""
    from PySide6.QtCore import QSettings

    from gusset.app import theme
    from gusset.app.window import MainWindow

    assert theme.choose(env={}).dark
    saved: dict[str, object] = {}
    monkeypatch.setattr(QSettings, "setValue", lambda self, key, value: saved.__setitem__(key, value))
    monkeypatch.setenv("GUSSET_CLAUDE", "no-such-claude-binary")
    window = MainWindow()
    qtbot.addWidget(window)
    action = window.act_dark
    assert action.isCheckable() and action.isChecked() == theme.CURRENT.dark
    assert action in window.menuBar().actions()[3].menu().actions()  # under Settings
    action.setChecked(not theme.CURRENT.dark)
    assert saved == {theme.SETTING_DARK: not theme.CURRENT.dark}
    assert "from the next start" in window.statusBar().currentMessage()
    action.setChecked(theme.CURRENT.dark)
    assert saved == {theme.SETTING_DARK: theme.CURRENT.dark}


@pytest.mark.pr_ui
def test_settings_menu_shows_which_settings_are_on(qtbot, monkeypatch, evidence_dir):
    """Settings ▸ Dark mode, Quick main agent and Keep agents ready show a check mark when on: Fusion draws an icon in
    place of a menu item's check box, so a checkable item there carries no icon."""
    from PySide6.QtCore import QPoint

    from gusset.app.window import MainWindow

    monkeypatch.setenv("GUSSET_CLAUDE", "no-such-claude-binary")
    window = MainWindow()
    qtbot.addWidget(window)
    menu = window.menuBar().actions()[3].menu()
    checkable = [a.text() for a in menu.actions() if a.isCheckable()]
    assert checkable == ["Dark mode", "Quick main agent", "Keep agents ready"]
    assert all(a.icon().isNull() for a in menu.actions() if a.isCheckable())
    window.act_agents_ready.setChecked(False)  # one off, to show both states
    menu.popup(QPoint(40, 40))
    qtbot.waitUntil(menu.isVisible, timeout=5000)
    qtbot.wait(200)
    menu.grab().save(str(evidence_dir / "ui-settings-menu-checks.png"))
    menu.hide()


def test_missing_cli_shows_how_to_install_and_sign_in(qtbot, demo_project, monkeypatch, evidence_dir):
    monkeypatch.setenv("GUSSET_CLAUDE", "no-such-claude-binary")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-never-shown")
    w = open_window(qtbot, demo_project)
    qtbot.waitUntil(lambda: w.session.status is not None, timeout=20000)
    card = w.agent.setup
    assert card.isVisible() and card.help["state"] == "missing"
    text = card.text.text()
    assert "Claude Code is not installed" in text and "claude auth login" in text
    # links are shown as their URL and open in the user's browser
    assert ">https://claude.com/claude-code<" in text and card.text.openExternalLinks()
    assert "sk-never-shown" not in text and "API key" in text
    # the rest of the app works: the project built
    assert w.items["bracket"]["ok"]
    capture_window(w, w.viewer, evidence_dir / "ui-first-run-no-claude.png")
    # Check again re-runs the detection; once signed in the card goes away
    from tests.conftest import FAKE_CLAUDE

    monkeypatch.setenv("GUSSET_CLAUDE", str(FAKE_CLAUDE))
    monkeypatch.delenv("FAKE_CLAUDE_LOGGED_OUT", raising=False)
    card.recheck.click()
    assert card.recheck.text() == "Checking…"
    qtbot.waitUntil(lambda: w.session.status is not None and w.session.status.ok, timeout=20000)
    assert not card.isVisible()


def test_signed_out_shows_sign_in(qtbot, demo_project, fake_cli, monkeypatch):
    monkeypatch.setenv("FAKE_CLAUDE_LOGGED_OUT", "1")
    w = open_window(qtbot, demo_project)
    qtbot.waitUntil(lambda: w.session.status is not None, timeout=20000)
    assert w.agent.setup.help["state"] == "signed_out" and "not signed in" in w.agent.setup.text.text()


def test_version_in_title_and_about(qtbot, demo_project, fake_cli):
    w = open_window(qtbot, demo_project)
    assert w.windowTitle() == f"Gusset {__version__} — Demo bracket · {demo_project}"
    about = w.about_html()
    assert f"Gusset {__version__}" in about and "licenses.md" in about and "OpenGL" in about
    assert "GPL-3.0-or-later" in about and "NO WARRANTY" in about
    assert w.act_about.text() == "About Gusset" and w.act_claude_setup.text() == "Set up Claude Code…"


def test_open_example_copies_it_to_documents(qtbot, demo_project, fake_cli, monkeypatch, tmp_path):
    monkeypatch.setenv("GUSSET_DOCUMENTS", str(tmp_path / "docs"))
    w = open_window(qtbot, demo_project)
    names = [a.text() for a in w.examples_menu.actions()]
    assert "catalog_demo" in names and "demo_bracket" in names
    dest = w.open_example("joints_zoo")
    assert dest == tmp_path / "docs" / "examples" / "joints_zoo" and (dest / "gusset.toml").is_file()
    qtbot.waitUntil(lambda: w.controller.service is not None and w.controller.service.root == dest, timeout=30000)


def test_settings_offers_refresh_all_maker_stock(qtbot, demo_project, fake_cli):
    w = open_window(qtbot, demo_project)
    assert w.act_refresh_stock.isEnabled() and w.act_refresh_stock.text() == "Refresh all maker stock"
    assert not w.stock.running  # tests turn the refresh on start off (GUSSET_STOCK_AUTO=0)


@pytest.mark.pr_ui
def test_links_open_with_the_users_environment(qtbot, monkeypatch):
    """An installed Linux build opens links through xdg-open without its bundled library path."""
    import subprocess

    from gusset.app import external

    calls = []
    monkeypatch.setattr(subprocess, "Popen", lambda cmd, **kw: calls.append((cmd, kw["env"])))
    monkeypatch.setenv("LD_LIBRARY_PATH", "/opt/gusset/_internal")
    monkeypatch.setattr(external.runtime, "external_env", lambda: {"PATH": "/usr/bin", "HOME": "/home/u"})
    opener = external.install(force=True)
    try:
        QDesktopServices.openUrl(QUrl("https://claude.com/claude-code"))
        assert opener.opened[-1] == "https://claude.com/claude-code"
        cmd, env = calls[-1]
        assert cmd[-1] == "https://claude.com/claude-code" and "LD_LIBRARY_PATH" not in env
    finally:
        for scheme in external.SCHEMES:
            QDesktopServices.unsetUrlHandler(scheme)
        external._OPENER = None

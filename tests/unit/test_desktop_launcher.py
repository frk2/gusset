"""The checkout launcher installs an XDG app entry and its shared icon."""

import os
import shutil
import subprocess
import sys
from configparser import ConfigParser
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "scripts/install_desktop_launcher.py"
pytestmark = pytest.mark.skipif(not sys.platform.startswith("linux"), reason="Linux desktop launcher")


def test_install_desktop_launcher(tmp_path):
    checkout = tmp_path / "checkout with spaces"
    main = checkout / "src/gusset/app/main.py"
    main.parent.mkdir(parents=True)
    main.touch()
    (checkout / "uv.lock").touch()
    uv = tmp_path / "tools with spaces" / "uv"
    uv.parent.mkdir()
    uv.touch(mode=0o755)
    data = tmp_path / "user data"
    env = {**os.environ, "XDG_DATA_HOME": str(data), "PATH": str(uv.parent)}
    command = [sys.executable, str(SCRIPT), "--checkout", str(checkout)]
    subprocess.run(command, env=env, check=True, cwd=tmp_path)
    subprocess.run(command, env=env, check=True, cwd=tmp_path)

    entry = data / "applications/gusset.desktop"
    config = ConfigParser(interpolation=None)
    assert config.read(entry, encoding="utf-8")
    app = config["Desktop Entry"]
    assert app["Type"] == "Application"
    assert app["Name"] == "Gusset"
    assert app["Exec"] == f'"{uv}" run --locked gusset'
    assert app["Path"] == str(checkout)
    assert app["StartupWMClass"] == "Gusset"
    assert app.getboolean("StartupNotify")
    assert not app.getboolean("Terminal")
    icon = data / "icons/hicolor/scalable/apps" / f"{app['Icon']}.svg"
    assert icon.read_bytes() == (REPO / "src/gusset/app/gusset.svg").read_bytes()
    if validator := shutil.which("desktop-file-validate"):
        subprocess.run([validator, str(entry)], check=True)


def test_invalid_checkout_does_not_install(tmp_path):
    data = tmp_path / "user data"
    result = subprocess.run(
        [sys.executable, str(SCRIPT), "--checkout", str(tmp_path)],
        env={**os.environ, "XDG_DATA_HOME": str(data)}, capture_output=True, text=True,
    )
    assert result.returncode == 2
    assert "not a Gusset checkout" in result.stderr
    assert not data.exists()


def test_app_identity_matches_the_launcher():
    """The app names itself before its QApplication exists (Qt registers the desktop portal's app ID as it starts),
    and that name and class are the launcher's: GNOME matches the window to gusset.desktop by them."""
    probe = (
        "from gusset.qtenv import set_app_identity\n"
        "from PySide6.QtGui import QGuiApplication\n"
        "set_app_identity()\n"
        "assert QGuiApplication.instance() is None\n"
        "app = QGuiApplication(['gusset', '-platform', 'offscreen'])\n"
        "print(app.desktopFileName(), app.applicationName())\n"
    )
    out = subprocess.run([sys.executable, "-c", probe], capture_output=True, text=True, check=True).stdout.split()
    assert out == ["gusset", "Gusset"]  # gusset.desktop; WM_CLASS's class, the entry's StartupWMClass

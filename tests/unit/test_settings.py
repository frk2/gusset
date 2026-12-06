"""Gusset's own settings (app/settings.py): GUSSET_SETTINGS points them at a file, so tests never change the user's
Gusset (a test once left the user's Dimensions display off)."""

import os
from pathlib import Path

from gusset.app.settings import app_settings


def test_tests_never_use_the_users_settings():
    assert os.environ.get("GUSSET_SETTINGS")  # tests/conftest.py
    assert Path(app_settings().fileName()) == Path(os.environ["GUSSET_SETTINGS"])


def test_settings_file(tmp_path, monkeypatch):
    path = tmp_path / "settings.ini"
    monkeypatch.setenv("GUSSET_SETTINGS", str(path))
    app_settings().setValue("view/annotations", False)
    app_settings().sync()
    assert app_settings().value("view/annotations", type=bool) is False
    assert "annotations=false" in path.read_text()
    monkeypatch.delenv("GUSSET_SETTINGS")
    assert app_settings().organizationName() == "Gusset" and app_settings().applicationName() == "Gusset"

"""Installed (frozen) builds: child-process commands, the environment of other programs, bundled
examples, OSH Cut's stock source, the bundle check and the license inventory. No build needed;
tests/package runs the same checks on a real frozen build."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from gusset import __version__, runtime
from gusset.processes import data, oshcut

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "packaging"))


def _freeze(monkeypatch, tmp_path: Path, windows: bool = False) -> Path:
    exe = tmp_path / ("Gusset.exe" if windows else "gusset")
    exe.write_bytes(b"")
    internal = tmp_path / "_internal"
    internal.mkdir(exist_ok=True)
    if windows:
        (tmp_path / "gusset-cli.exe").write_bytes(b"")
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(exe))
    monkeypatch.setattr(sys, "_MEIPASS", str(internal), raising=False)
    return exe


def test_version_is_single_sourced():
    text = (REPO / "pyproject.toml").read_text(encoding="utf-8")
    assert 'dynamic = ["version"]' in text and 'path = "src/gusset/__init__.py"' in text
    assert runtime.VERSION == __version__
    assert f"## {__version__} " in (REPO / "CHANGELOG.md").read_text(encoding="utf-8")


def test_gusset_is_gpl3_or_later():
    assert 'license = "GPL-3.0-or-later"' in (REPO / "pyproject.toml").read_text(encoding="utf-8")
    text = (REPO / "LICENSE").read_text(encoding="utf-8")
    assert "GNU GENERAL PUBLIC LICENSE" in text and "Version 3, 29 June 2007" in text


def test_module_command_from_a_checkout():
    assert runtime.module_command("gusset.kernel.worker") == [sys.executable, "-m", "gusset.kernel.worker"]
    env = runtime.child_env({"PATH": "/usr/bin"})
    assert str(REPO / "src") in env["PYTHONPATH"] and env["PYTHONIOENCODING"] == "utf-8"


def test_module_command_frozen_linux(monkeypatch, tmp_path):
    monkeypatch.setattr(sys, "platform", "linux")
    exe = _freeze(monkeypatch, tmp_path)
    assert runtime.module_command("gusset.agent.mcp_server") == [str(exe), "-m", "gusset.agent.mcp_server"]
    env = runtime.child_env({"PYTHONPATH": "/somewhere", "PYTHONHOME": "/x"})
    assert "PYTHONPATH" not in env and "PYTHONHOME" not in env


def test_module_command_frozen_windows_uses_the_console_executable(monkeypatch, tmp_path):
    monkeypatch.setattr(sys, "platform", "win32")
    _freeze(monkeypatch, tmp_path, windows=True)
    cmd = runtime.module_command("gusset.kernel.worker")
    assert Path(cmd[0]).name == "gusset-cli.exe" and cmd[1:] == ["-m", "gusset.kernel.worker"]


def test_external_env_restores_the_users_library_path(monkeypatch, tmp_path):
    monkeypatch.setattr(sys, "platform", "linux")
    _freeze(monkeypatch, tmp_path)
    bundle = str(tmp_path / "_internal")
    env = {"LD_LIBRARY_PATH": bundle, "LD_LIBRARY_PATH_ORIG": "/opt/mine", "QT_PLUGIN_PATH": bundle + "/plugins",
           "QML2_IMPORT_PATH": bundle + "/qml", "HOME": "/home/u", "QT_QPA_PLATFORM": "xcb"}
    out = runtime.external_env(env)
    assert out["LD_LIBRARY_PATH"] == "/opt/mine" and "LD_LIBRARY_PATH_ORIG" not in out
    assert "QT_PLUGIN_PATH" not in out and "QML2_IMPORT_PATH" not in out
    assert out["HOME"] == "/home/u" and out["QT_QPA_PLATFORM"] == "xcb"
    # the user had no library path of their own: the bundle's goes away entirely
    assert "LD_LIBRARY_PATH" not in runtime.external_env({"LD_LIBRARY_PATH": bundle})
    # the claude CLI gets the user's environment and never an API key
    from gusset.agent import cli

    monkeypatch.setenv("LD_LIBRARY_PATH", bundle)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test")
    cenv = cli.cli_env()
    assert "LD_LIBRARY_PATH" not in cenv and "ANTHROPIC_API_KEY" not in cenv


def test_external_env_from_a_checkout_is_unchanged():
    env = {"LD_LIBRARY_PATH": "/x", "QT_PLUGIN_PATH": "/y"}
    assert runtime.external_env(env) == env


def test_copy_example_leaves_caches_behind(tmp_path):
    names = [p.name for p in runtime.example_projects()]
    assert "catalog_demo" in names
    first = runtime.copy_example("catalog_demo", tmp_path)
    second = runtime.copy_example("catalog_demo", tmp_path)
    assert first.name == "catalog_demo" and second.name == "catalog_demo-2"
    assert (first / "gusset.toml").is_file() and not (first / ".gusset").exists()
    with pytest.raises(FileNotFoundError):
        runtime.copy_example("no_such_example", tmp_path)


def test_stock_source_checkout_frozen_and_downloaded(monkeypatch, tmp_path):
    """OSH Cut's list ships in a checkout and is downloaded in an installed build (its terms do not clearly
    allow redistribution), into the maker data folder like SendCutSend's catalog."""
    from gusset.makers import registry

    monkeypatch.delenv(data.OSHCUT_RUNTIME_ENV, raising=False)
    monkeypatch.setenv(data.MAKER_DATA_ENV, str(tmp_path / "makers"))
    data.clear_caches()
    assert data.stock_source()[0] == "bundled" and data.stock_status()["materials"] > 20
    # an installed build before its first download: no OSH Cut stock, and the maker's data is "missing"
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    data.clear_caches()
    try:
        assert "stock_oshcut" in data.runtime_stock()
        assert data.stock_source()[0] == "missing" and data.load("stock_oshcut")["material"] == {}
        assert data.maker_stock_source("oshcut").get("missing")
        assert registry.reload()["oshcut"].runtime  # Settings -> Manufacturers offers Update for it
        # after the first-use download the downloaded copy is read
        dest = oshcut.stock_dir() / oshcut.FILE
        dest.parent.mkdir(parents=True)
        dest.write_text((REPO / "src/gusset/data/stock_oshcut.toml").read_text(encoding="utf-8"), encoding="utf-8")
        data.clear_caches()
        kind, path = data.stock_source()
        assert kind == "downloaded" and path == dest and data.stock_status()["materials"] > 20
    finally:
        monkeypatch.setattr(sys, "frozen", False, raising=False)
        data.clear_caches()
        registry.reload()


def test_bundle_check_flags_mcmaster_content(tmp_path):
    from check_bundle import RUNTIME_STOCK_FILES, check

    assert RUNTIME_STOCK_FILES == {f"{n}.toml" for n in data.RUNTIME_STOCK + data.INSTALLED_RUNTIME_STOCK}

    app = tmp_path / "gusset"
    internal = app / "_internal"
    (internal / "gusset/data").mkdir(parents=True)
    (internal / "gusset/data/vendors.toml").write_text('[mcmaster]\nhomepage = "https://www.mcmaster.com"\n')
    (internal / "gusset/data/stock_rmfg.toml").write_text("[source]\n")  # shipped stock is fine
    comp = internal / "examples/demo/components/screw"
    comp.mkdir(parents=True)
    (comp / "component.toml").write_text('[source]\nvendor = "library"\n[library]\n'
                                         'order_as = { vendor = "mcmaster", search = "M3 screw" }\n')
    (comp / "model.step").write_text("ISO-10303-21; HEADER; FILE_NAME('own part'); ENDSEC;")
    assert check(app)["ok"]
    (internal / "somelib").mkdir()
    (internal / "somelib/table.csv").write_text("part,McMaster-Carr part number\n")
    (internal / "91290A115.STEP").write_text("ISO-10303-21;")
    (internal / "gusset/data/stock_oshcut.toml").write_text("[source]\n")
    bad = comp.parent / "mc"
    bad.mkdir()
    (bad / "component.toml").write_text('[source]\nvendor = "mcmaster"\n')
    (bad / "model.step").write_text("ISO-10303-21;")
    findings = check(app)["findings"]
    why = {f["why"].split(" (")[0] for f in findings}
    assert {"names McMaster outside Gusset's own data and modules", "CAD file outside the bundled examples",
            "an example component from McMaster-Carr"} <= why
    stock = [f["file"] for f in findings if f["why"].startswith("a vendor stock snapshot")]
    assert stock == ["gusset/data/stock_oshcut.toml"]  # stock_rmfg ships


def test_license_inventory_names_every_bundled_package():
    """docs/licenses.md lists every Python distribution the installers bundle."""
    from licenses import _norm, runtime_closure

    text = _norm((REPO / "docs/licenses.md").read_text(encoding="utf-8"))
    missing = [d.metadata["Name"] for d in runtime_closure() if _norm(d.metadata["Name"]) not in text]
    assert not missing, f"add these to docs/licenses.md: {missing}"


def test_frozen_entry_runs_gusset_modules_only(monkeypatch, capsys):
    import entry

    with pytest.raises(SystemExit, match="Gusset's own modules"):
        entry.run_module("os", [])
    monkeypatch.setattr(sys, "argv", ["gusset", "version"])
    entry.main()
    assert capsys.readouterr().out.strip() == f"Gusset {__version__}"


def test_smoke_report_shape(tmp_path):
    """The smoke test's resource check from a checkout (the installed build runs all of it)."""
    from gusset import smoke

    ok, detail = smoke.check_resources()
    assert ok and "catalog_demo" in detail["examples"] and not detail["frozen"]
    json.dumps(detail)

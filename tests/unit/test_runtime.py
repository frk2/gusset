"""Installed (frozen) builds: child-process commands, the environment of other programs, bundled
examples, OSH Cut's stock source, the bundle check and the license inventory. No build needed;
tests/package runs the same checks on a real frozen build."""

from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

import pytest

from gusset import __version__, runtime
from gusset.processes import data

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


def test_stock_is_downloaded_in_checkout_and_installed_build_alike(monkeypatch, tmp_path):
    """No maker's stock ships, in a checkout or an installed build: it is read from the maker data folder (empty
    until the first download), and only Gusset's curated JLCCNC data is packaged."""
    from importlib import resources

    from gusset.makers import registry

    packaged = [p.name for p in resources.files("gusset.data").iterdir()]
    assert not [n for n in packaged if n.startswith("stock_")] and "jlccnc.toml" in packaged
    assert set(data.runtime_stock()) == {"stock_oshcut", "stock_rmfg", "stock_sendcutsend", "stock_fabworks"}
    monkeypatch.setenv(data.MAKER_DATA_ENV, str(tmp_path / "makers"))
    for frozen in (False, True):
        monkeypatch.setattr(sys, "frozen", frozen, raising=False)
        data.clear_caches()
        assert data.stock_source()[0] == "missing" and data.load("stock_oshcut")["material"] == {}
        assert data.maker_stock_source("rmfg").get("missing")
        assert data.stock_source("stock_jlccnc")[0] == "curated" and data.load("stock_jlccnc")["material"]
    try:
        assert registry.reload()["oshcut"].runtime and not registry.get("jlccnc").runtime
        dest = tmp_path / "makers" / "stock_oshcut.toml"
        dest.parent.mkdir(parents=True)
        dest.write_text((REPO / "tests/fixtures/stock/stock_oshcut.toml").read_text(encoding="utf-8"),
                        encoding="utf-8")
        data.clear_caches()
        kind, path = data.stock_source()
        assert kind == "downloaded" and path == dest and data.stock_status()["materials"] > 20
        dest.write_text("not = [toml", encoding="utf-8")  # edited by hand: read as not downloaded, never a crash
        data.clear_caches()
        assert data.load("stock_oshcut")["source"].get("broken")
    finally:
        monkeypatch.setattr(sys, "frozen", False, raising=False)
        data.clear_caches()
        registry.reload()


def test_gussets_own_data_and_skills_pass_the_bundle_check(tmp_path):
    """Every file the frozen build copies from src/gusset (data, the agent's skills) passes the McMaster bundle
    check, so a skill that names McMaster fails here and not only in a release build (#166's skill did)."""
    from check_bundle import check

    internal = tmp_path / "gusset" / "_internal"
    src = REPO / "src" / "gusset"
    for f in src.rglob("*"):
        if f.is_file() and f.suffix not in (".py", ".pyc") and "__pycache__" not in f.parts:
            dest = internal / "gusset" / f.relative_to(src)
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(f, dest)
    report = check(tmp_path / "gusset")
    assert report["ok"], report["findings"]


def test_bundle_check_allows_gussets_own_task_skill_only_at_its_bundled_path(tmp_path):
    from check_bundle import check

    app = tmp_path / "gusset"
    internal = app / "_internal"
    skill = Path("gusset/agent/plugin/skills/gusset-task/SKILL.md")
    bundled = internal / skill
    bundled.parent.mkdir(parents=True)
    shutil.copyfile(REPO / "src" / skill, bundled)

    report = check(app)
    assert report["ok"], report["findings"]

    lookalike = internal / "third_party" / skill
    lookalike.parent.mkdir(parents=True)
    lookalike.write_text("McMaster-Carr part numbers", encoding="utf-8")
    report = check(app)
    assert not report["ok"]
    assert [finding["file"] for finding in report["findings"]] == [lookalike.relative_to(internal).as_posix()]


def test_bundle_check_allows_mcmaster_cli_in_the_license_inventory_only_by_name(tmp_path):
    from check_bundle import check

    app = tmp_path / "gusset"
    inventory = app / "_internal" / "licenses" / "inventory.json"
    inventory.parent.mkdir(parents=True)
    entry = {"name": "mcmaster", "version": "0.1.0", "license": "MIT", "files": ["LICENSE"]}
    inventory.write_text(json.dumps([{"name": "mcp", "version": "2.3.0", "license": "MIT", "files": []}, entry],
                                    indent=1), encoding="utf-8")
    report = check(app)
    assert report["ok"], report["findings"]

    entry["files"].append("mcmaster_catalog.csv")
    inventory.write_text(json.dumps([entry], indent=1), encoding="utf-8")
    report = check(app)
    assert not report["ok"]
    assert [(f["file"], f["text"]) for f in report["findings"]] == [("licenses/inventory.json",
                                                                    '"mcmaster_catalog.csv"')]


def test_bundle_check_flags_mcmaster_content(tmp_path):
    from check_bundle import check

    app = tmp_path / "gusset"
    internal = app / "_internal"
    (internal / "gusset/data").mkdir(parents=True)
    (internal / "gusset/data/vendors.toml").write_text('[mcmaster]\nhomepage = "https://www.mcmaster.com"\n')
    (internal / "gusset/data/jlccnc.toml").write_text("[source]\n")  # Gusset's curated data is fine
    comp = internal / "examples/demo/components/screw"
    comp.mkdir(parents=True)
    (comp / "component.toml").write_text('[source]\nvendor = "library"\n[library]\n'
                                         'order_as = { vendor = "mcmaster", search = "M3 screw" }\n')
    (comp / "model.step").write_text("ISO-10303-21; HEADER; FILE_NAME('own part'); ENDSEC;")
    assert check(app)["ok"]
    (internal / "somelib").mkdir()
    (internal / "somelib/table.csv").write_text("part,McMaster-Carr part number\n")
    (internal / "91290A115.STEP").write_text("ISO-10303-21;")
    for name in data.stock_files():
        (internal / f"gusset/data/{name}.toml").write_text("[source]\n")
    (internal / "gusset/data/stock_rmfg.meta.json").write_text("{}")
    bad = comp.parent / "mc"
    bad.mkdir()
    (bad / "component.toml").write_text('[source]\nvendor = "mcmaster"\n')
    (bad / "model.step").write_text("ISO-10303-21;")
    findings = check(app)["findings"]
    why = {f["why"].split(" (")[0] for f in findings}
    assert {"names McMaster outside Gusset's own data and modules", "CAD file outside the bundled examples",
            "an example component from McMaster-Carr"} <= why
    stock = sorted(f["file"] for f in findings if f["why"].startswith("a maker's stock"))
    assert stock == sorted([f"gusset/data/{n}.toml" for n in data.stock_files()] + ["gusset/data/stock_rmfg.meta.json"])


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

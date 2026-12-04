"""The installed (frozen) build: ``gusset-verify --package`` (Linux). Runs against ``dist/gusset`` (built by
``packaging/build.py``) or ``GUSSET_FROZEN_APP`` (for example an unpacked or installed .deb's /opt/gusset).

The smoke test is the same one the release workflow runs on each installed build: frozen resources load,
every maker's stock downloads on first use (from the local stand-in of the makers' sources), the kernel worker spawns and builds examples/catalog_demo, an
offscreen render, Qt WebEngine's helper on a local page, and Gusset's MCP server started the way the agent's
MCP config says. Then the bundle check: no McMaster CAD or data, no maker's stock."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
pytestmark = pytest.mark.package


@pytest.fixture(scope="module")
def app() -> Path:
    root = Path(os.environ.get("GUSSET_FROZEN_APP") or REPO / "dist" / "gusset")
    exe = root / ("gusset-cli.exe" if sys.platform == "win32" else "gusset")
    if not exe.is_file():
        pytest.skip(f"no frozen build at {root} (uv run --group package python packaging/build.py)")
    return root


def _exe(app: Path) -> str:
    return str(app / ("gusset-cli.exe" if sys.platform == "win32" else "gusset"))


def test_frozen_runtime(app):
    out = subprocess.run([_exe(app), "-m", "gusset.runtime"], capture_output=True, text=True, timeout=120)
    info = json.loads(out.stdout)
    assert info["frozen"] is True and "catalog_demo" in info["examples"] and info["licenses"]
    version = subprocess.run([_exe(app), "version"], capture_output=True, text=True, timeout=60).stdout
    from gusset import __version__

    assert version.strip() == f"Gusset {__version__}" == f"Gusset {info['version']}"


def test_frozen_smoke(app, evidence_dir, tmp_path):
    from tests.fixtures.stock_server import StockServer

    out = evidence_dir / "package"
    with StockServer() as server:  # the frozen app's own downloaders and HTTP client, against saved copies
        env = dict(os.environ, XDG_DATA_HOME=str(tmp_path / "xdg"), APPDATA=str(tmp_path / "appdata"),
                   GUSSET_DOCUMENTS=str(tmp_path / "docs"), GUSSET_STOCK_ORIGIN=server.url)
        proc = subprocess.run([_exe(app), "smoke", "--out", str(out), "--fetch-stock"], capture_output=True,
                              text=True, timeout=1500, env=env)
    report = json.loads((out / "smoke.json").read_text(encoding="utf-8"))
    checks = {c["check"]: c for c in report["checks"]}
    failed = {k: c["error"][:400] for k, c in checks.items() if not c["ok"]}
    assert proc.returncode == 0 and not failed, failed or proc.stdout[-2000:]
    assert report["frozen"] is True
    assert set(checks) >= {"resources", "stock", "kernel", "render", "webengine", "mcp"}
    assert checks["mcp"]["detail"]["command"][0].startswith(str(app))
    assert checks["kernel"]["detail"]["dof"]["total"] == 1
    after = checks["stock"]["detail"]["after"]
    assert {m: s["state"] for m, s in after.items()} == {"oshcut": "up to date", "rmfg": "up to date",
                                                         "sendcutsend": "up to date", "jlccnc": "curated",
                                                         "fabworks": "up to date"}
    assert {r["path"].split("?")[0] for r in server.requests} >= {"/api/mcp", "/docs/manufacturing-rules.txt",
                                                                    "/sendcutsend-catalog.json", "/llms/catalog.json",
                                                                    "/llms/specs.json"}
    if (out / "catalog_demo.png").is_file():
        shutil.copy2(out / "catalog_demo.png", evidence_dir / "package-catalog_demo.png")


def test_bundle_has_no_mcmaster_content_or_stock_snapshot(app, evidence_dir):
    sys.path.insert(0, str(REPO / "packaging"))
    from check_bundle import check

    report = check(app, evidence_dir / "bundle-check.json")
    assert report["ok"], report["findings"][:10]
    assert report["modules_scanned"] > 1000 and report["files_scanned"] > 500

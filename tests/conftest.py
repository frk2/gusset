"""Shared fixtures and the markers that group gusset-verify's checks.

Markers:
  gl    needs an OpenGL context (real GPU, or software GL such as Mesa llvmpipe in CI)
  gpu   needs a hardware GPU; skipped unless --gpu
  live  talks to the real Claude Code subscription; skipped unless --live
"""

from __future__ import annotations

import os
import shutil
import socket
import sys
from pathlib import Path

import pytest

from gusset.qtenv import prepare_qt_platform

prepare_qt_platform()

REPO = Path(__file__).resolve().parents[1]
EXAMPLE = REPO / "examples" / "demo_bracket"
VIOLATIONS = REPO / "examples" / "dfm_violations"
BRIDGE_DEMO = REPO / "examples" / "bridge_demo"
BAD_PROJECT = REPO / "tests" / "fixtures" / "bad_project"
FAKE_CLAUDE = REPO / "tests" / "fake_claude.py"


def pytest_addoption(parser):
    parser.addoption("--gpu", action="store_true", help="run checks that need a hardware GPU")
    parser.addoption("--live", action="store_true", help="run agent scenarios against the real claude CLI")


def pytest_collection_modifyitems(config, items):
    skips = {
        "gpu": (config.getoption("--gpu"), "needs a hardware GPU (pass --gpu)"),
        "live": (config.getoption("--live"), "talks to the real Claude Code subscription (pass --live)"),
    }
    for item in items:
        for marker, (enabled, reason) in skips.items():
            if marker in item.keywords and not enabled:
                item.add_marker(pytest.mark.skip(reason=reason))


@pytest.fixture(scope="session")
def evidence_dir(tmp_path_factory) -> Path:
    path = os.environ.get("GUSSET_EVIDENCE_DIR")
    out = Path(path) if path else tmp_path_factory.mktemp("evidence")
    out.mkdir(parents=True, exist_ok=True)
    return out


@pytest.fixture
def demo_project(tmp_path) -> Path:
    dest = tmp_path / "demo_bracket"
    shutil.copytree(EXAMPLE, dest, ignore=shutil.ignore_patterns(".gusset", "exports"))
    return dest


@pytest.fixture
def violations_project(tmp_path) -> Path:
    dest = tmp_path / "dfm_violations"
    shutil.copytree(VIOLATIONS, dest, ignore=shutil.ignore_patterns(".gusset", "exports"))
    return dest


@pytest.fixture
def bridge_project(tmp_path) -> Path:
    dest = tmp_path / "bridge_demo"
    shutil.copytree(BRIDGE_DEMO, dest, ignore=shutil.ignore_patterns(".gusset", "exports"))
    return dest


@pytest.fixture(scope="session")
def kernel():
    from gusset.kernel.client import KernelClient

    client = KernelClient()
    yield client
    client.close()


@pytest.fixture
def fake_cli(monkeypatch, tmp_path) -> Path:
    """Use the mock CLI; returns the path of its JSON-lines log."""
    log = tmp_path / "fake_claude.jsonl"
    monkeypatch.setenv("GUSSET_CLAUDE", str(FAKE_CLAUDE))
    monkeypatch.setenv("FAKE_CLAUDE_LOG", str(log))
    monkeypatch.setenv("ANTHROPIC_API_KEY", "must-not-reach-the-cli")
    return log


def read_log(path: Path) -> list[dict]:
    import json

    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def python() -> str:
    return sys.executable


# --------------------------------------------------------------------------- catalog (M5)

PLATE = '''\
"""Test plate: a 26 mm bearing bore, a NEMA 17 pilot hole with its M3 holes, and M4 holes."""
from build123d import *
from gusset import made, Machined

PART = made(process=Machined(material="6061-T6", stock=(120, 80, 8), min_tool_diameter=6),
            description="catalog test plate")
m = PART.builder()
m.stock()
top = m.setup("top", "+Z")
top.bore(26, through=True, at=(-30, 0))
top.bore(22.5, through=True, at=(30, 0))
top.drill(3.4, through=True, at=[(30 + x, y) for x in (-15.5, 15.5) for y in (-15.5, 15.5)])
top.drill(4.5, through=True, at=[(-30, -28), (-30, 28)])
result = m.part()
'''

ASSEMBLY = '''\
"""Catalog test assembly."""

from gusset.assembly import *

ASSEMBLY = Assembly("Catalog test")

ASSEMBLY.add("plate", ground=True)
'''


@pytest.fixture
def plate_project(tmp_path):
    root = tmp_path / "catalog_test"
    (root / "parts").mkdir(parents=True)
    (root / "components").mkdir()
    (root / "gusset.toml").write_text('[project]\nname = "Catalog test"\nunits = "mm"\n', encoding="utf-8")
    (root / "parts" / "plate.py").write_text(PLATE, encoding="utf-8")
    (root / "assembly.py").write_text(ASSEMBLY, encoding="utf-8")
    return root


@pytest.fixture
def my_library(tmp_path, monkeypatch):
    lib = tmp_path / "my_library"
    monkeypatch.setenv("GUSSET_LIBRARY", str(lib))
    return lib


@pytest.fixture(scope="session")
def step_files(tmp_path_factory):
    from tests.fixtures.step_fixtures import write_all

    return write_all(tmp_path_factory.mktemp("steps"))


class McMasterRequested(AssertionError):
    pass


@pytest.fixture
def no_mcmaster(monkeypatch):
    """Fail on any attempt to resolve or connect to mcmaster.com (or any host, from this process)."""
    calls = []
    real_getaddrinfo = socket.getaddrinfo
    real_connect = socket.socket.connect

    def guard_getaddrinfo(host, *args, **kwargs):
        calls.append(("getaddrinfo", host))
        if host and "mcmaster" in str(host).lower():
            raise McMasterRequested(f"a request to {host}")
        return real_getaddrinfo(host, *args, **kwargs)

    def guard_connect(self, address):
        calls.append(("connect", address))
        if isinstance(address, tuple) and address and "mcmaster" in str(address[0]).lower():
            raise McMasterRequested(f"a connection to {address}")
        return real_connect(self, address)

    monkeypatch.setattr(socket, "getaddrinfo", guard_getaddrinfo)
    monkeypatch.setattr(socket.socket, "connect", guard_connect)
    return calls

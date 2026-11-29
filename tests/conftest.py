"""Shared fixtures and the markers that group gusset-verify's checks.

Markers:
  gl    needs an OpenGL context (real GPU, or software GL such as Mesa llvmpipe in CI)
  gpu   needs a hardware GPU; skipped unless --gpu
  live  talks to the real Claude Code subscription; skipped unless --live
"""

from __future__ import annotations

import os
import shutil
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

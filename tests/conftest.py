"""Shared fixtures and the markers that group gusset-verify's checks.

Markers:
  gl    needs an OpenGL context (real GPU, or software GL such as Mesa llvmpipe in CI)
  gpu   needs a hardware GPU; skipped unless --gpu
  live  talks to the real Claude Code subscription; skipped unless --live
  package  runs the frozen (installed) build in dist/gusset or GUSSET_FROZEN_APP; skipped unless --package
"""

from __future__ import annotations

import json
import os
import shutil
import socket
import sys
import tempfile
from pathlib import Path

import pytest

from gusset.qtenv import prepare_qt_platform

prepare_qt_platform()
# the agentic catalogs' background browser blocks (and records) any request to McMaster in tests: pages come from
# local stand-ins (GUSSET_BROWSER_REWRITE), never mcmaster.com. McMaster's client (vendors/mcmaster.py) refuses the
# network under GUSSET_NO_NETWORK (below) unless a test gives it the stand-in (the mcmaster_standin fixture).
os.environ.setdefault("GUSSET_BROWSER_BLOCK", "mcmaster.com")
# transitions (camera glides, fades) are instant unless a test turns them on, so a capture or a click
# right after a view change sees the final view
os.environ.setdefault("GUSSET_REDUCED_MOTION", "1")

REPO = Path(__file__).resolve().parents[1]
MAKER_FIXTURES = REPO / "tests" / "fixtures" / "makers"
STOCK_FIXTURES = REPO / "tests" / "fixtures" / "stock"
# makers: tests use a fixed Homegrown shop and a scratch maker data folder seeded with the stock snapshots in
# tests/fixtures/stock (OSH Cut's and RMFG's, as if downloaded; SendCutSend's is not, its catalog is never
# committed: a test converts the synthetic fixture where it needs it). Nothing downloads or refreshes on start
# and no test reaches a maker (tests/stock serves saved copies from a local server). The kernel worker
# inherits these.
os.environ.setdefault("GUSSET_HOMEGROWN", str(MAKER_FIXTURES / "homegrown.toml"))
if "GUSSET_MAKER_DATA" not in os.environ:
    import tempfile

    _maker_data = Path(tempfile.mkdtemp(prefix="gusset-test-makers-"))
    for _f in STOCK_FIXTURES.glob("stock_*.toml"):
        shutil.copy(_f, _maker_data / _f.name)  # a fresh file time: "up to date"
    os.environ["GUSSET_MAKER_DATA"] = str(_maker_data)
os.environ.setdefault("GUSSET_NO_NETWORK", "1")
# Gusset's cache folder (built-in catalog renders): a scratch folder, never the user's
os.environ.setdefault("GUSSET_CACHE", tempfile.mkdtemp(prefix="gusset-test-cache-"))
os.environ.setdefault("GUSSET_STOCK_AUTO", "0")
# no interference pair workers (kernel/pairpool.py): each test's kernel checks its few pairs itself, as it would with
# fewer than pairpool.MIN_PAIRS; tests/assembly/test_pair_workers.py turns them on
os.environ.setdefault("GUSSET_PAIR_WORKERS", "0")
# the app's settings (view toggles, last project, the agent's model; app/settings.py): a scratch file, never the
# user's. A test that turns the Dimensions display off must not turn it off in the user's own Gusset (it did: a
# dimension the user then added was saved but never drawn).
os.environ.setdefault("GUSSET_SETTINGS", str(Path(tempfile.mkdtemp(prefix="gusset-test-settings-")) / "settings.ini"))
EXAMPLE = REPO / "examples" / "demo_bracket"
VIOLATIONS = REPO / "examples" / "dfm_violations"
BRIDGE_DEMO = REPO / "examples" / "bridge_demo"
BAD_PROJECT = REPO / "tests" / "fixtures" / "bad_project"
FAKE_CLAUDE = REPO / "tests" / "fake_claude.py"
FAKE_CODEX = REPO / "tests" / "fake_codex.py"
FAKE_AGY = REPO / "tests" / "fake_agy.py"


def pytest_addoption(parser):
    parser.addoption("--gpu", action="store_true", help="run checks that need a hardware GPU")
    parser.addoption("--live", action="store_true", help="run agent scenarios against the real claude CLI")
    parser.addoption("--package", action="store_true", help="run the frozen build's checks (tests/package)")


def pytest_collection_modifyitems(config, items):
    skips = {
        "gpu": (config.getoption("--gpu"), "needs a hardware GPU (pass --gpu)"),
        "live": (config.getoption("--live"), "talks to the real Claude Code subscription (pass --live)"),
        "package": (config.getoption("--package"), "runs the frozen build (pass --package)"),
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


@pytest.fixture(autouse=True)
def other_agent_clis(monkeypatch):
    """No test runs the user's real Codex or Antigravity: the agent picker checks these stand-ins."""
    monkeypatch.setenv("GUSSET_CODEX", str(FAKE_CODEX))
    monkeypatch.setenv("GUSSET_ANTIGRAVITY", str(FAKE_AGY))


@pytest.fixture
def fake_codex(monkeypatch, tmp_path) -> Path:
    """Codex's stand-in with its log; returns the log's path."""
    log = tmp_path / "fake_codex.jsonl"
    monkeypatch.setenv("FAKE_CODEX_LOG", str(log))
    monkeypatch.setenv("OPENAI_API_KEY", "must-not-reach-the-cli")
    return log


@pytest.fixture
def fake_agy(monkeypatch, tmp_path) -> Path:
    """Antigravity's stand-in with its log; returns the log's path."""
    log = tmp_path / "fake_agy.jsonl"
    monkeypatch.setenv("FAKE_AGY_LOG", str(log))
    monkeypatch.setenv("GEMINI_API_KEY", "must-not-reach-the-cli")
    return log


def read_log(path: Path) -> list[dict]:
    import json

    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def native_on_screen(viewer) -> bool:
    """Whether an OCCT viewer's native window is on screen: mapped on X11, visible on Windows (OCCT's
    ``WNT_Window.IsMapped`` reads the window's placement, which says shown for a window never shown)."""
    if sys.platform == "win32":
        import ctypes

        return bool(ctypes.windll.user32.IsWindowVisible(int(viewer.winId())))
    return bool(viewer.core.window.IsMapped())


def python() -> str:
    return sys.executable


# --------------------------------------------------------------------------- catalog (M5)

PLATE = '''\
"""Test plate: a 26 mm bearing bore, a NEMA 17 pilot hole with its M3 holes, and M4 holes."""
from build123d import *
from gusset import made, Machined

PART = made(by="jlccnc", process=Machined(material="6061-T6", stock=(120, 80, 8), min_tool_diameter=6),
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


class MemoryKeyring:
    """An in-memory stand-in for the OS keyring (tests never touch the user's)."""

    def __init__(self):
        self.data: dict[tuple[str, str], str] = {}

    def get_password(self, service, username):
        return self.data.get((service, username))

    def set_password(self, service, username, password):
        self.data[(service, username)] = password

    def delete_password(self, service, username):
        self.data.pop((service, username), None)


@pytest.fixture(autouse=True)
def spare_kernel(monkeypatch):
    """A window's kernel takes a worker that started importing OCCT during the previous test
    (tests/fixtures/spare_kernel.py); GUSSET_TEST_SPARE_KERNEL=0 turns it off."""
    controller = sys.modules.get("gusset.app.controller")
    if controller is not None:
        from tests.fixtures import spare_kernel as spare

        if spare.enabled():
            monkeypatch.setattr(controller, "KernelClient", spare.SpareKernelClient)
    yield


@pytest.fixture(autouse=True)
def vendor_sandbox(tmp_path_factory, monkeypatch):
    """Every test: Gusset's config folder is temporary, the keyring is in memory, the vendors are
    discovered afresh, and any lookup of or connection to McMaster from this process fails."""
    import keyring
    from keyring.backend import KeyringBackend

    from gusset import vendors

    store = MemoryKeyring()

    class _Backend(KeyringBackend):
        priority = 1

        def get_password(self, service, username):
            return store.get_password(service, username)

        def set_password(self, service, username, password):
            store.set_password(service, username, password)

        def delete_password(self, service, username):
            store.delete_password(service, username)

    monkeypatch.setenv("GUSSET_CONFIG", str(tmp_path_factory.mktemp("config")))
    monkeypatch.delenv("GUSSET_MCMASTER_STANDIN", raising=False)
    monkeypatch.delenv("GUSSET_OSHCUT_API", raising=False)  # live makers: only the mocks below
    monkeypatch.delenv("GUSSET_RMFG_API", raising=False)
    monkeypatch.delenv("GUSSET_ARTHAN_API", raising=False)
    monkeypatch.delenv("GUSSET_AGENT_CLI", raising=False)
    # the agent CLIs' MCP servers (makers/mcp.py) and Arthan's sign-in (arthan_api.py): scratch homes, never the
    # user's; how each live maker is reached (connections.json) starts at its default in every test
    monkeypatch.setenv("GUSSET_CLI_HOME", str(tmp_path_factory.mktemp("cli-home")))
    monkeypatch.setenv("GUSSET_ARTHAN_CONFIG", str(tmp_path_factory.mktemp("arthan-config")))
    (Path(os.environ["GUSSET_MAKER_DATA"]) / "connections.json").unlink(missing_ok=True)
    previous = keyring.get_keyring()
    keyring.set_keyring(_Backend())
    vendors.reload()
    real_getaddrinfo = socket.getaddrinfo
    real_connect = socket.socket.connect

    def guard_getaddrinfo(host, *args, **kwargs):
        if host and "mcmaster" in str(host).lower():
            raise McMasterRequested(f"a lookup of {host}")
        return real_getaddrinfo(host, *args, **kwargs)

    def guard_connect(self, address):
        if isinstance(address, tuple) and address and "mcmaster" in str(address[0]).lower():
            raise McMasterRequested(f"a connection to {address}")
        return real_connect(self, address)

    monkeypatch.setattr(socket, "getaddrinfo", guard_getaddrinfo)
    monkeypatch.setattr(socket.socket, "connect", guard_connect)
    yield store
    keyring.set_keyring(previous)
    vendors.reload()


@pytest.fixture
def mcmaster_standin(tmp_path, step_files, monkeypatch):
    """McMaster-Carr's client serves the stand-in (tests/fixtures/mcmaster_standin.py: made-up searches and items, the
    synthetic bushing as every STEP) in this process and in the child processes it starts (the MCP server). Returns
    the stand-in's JSON path (``mcmaster_standin.calls(path)``: what Gusset asked)."""
    from gusset.catalog import vendor_search
    from tests.fixtures import mcmaster_standin as standin

    path = standin.write(tmp_path / "mcmaster_standin", step_files["bushing_mm"])
    monkeypatch.setenv("GUSSET_MCMASTER_STANDIN", str(path))
    vendor_search.clear_cache()
    yield path
    vendor_search.clear_cache()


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


@pytest.fixture
def standin_mcmaster(monkeypatch, step_files):
    """McMaster's pages for an agentic catalog's background browser come from a local stand-in (tests/fixtures/
    standin_site.py); requests to McMaster itself are blocked by the browser's test guard."""
    from tests.fixtures.standin_site import StandinSite

    site = StandinSite(step_files["bushing_mm"].read_bytes())
    monkeypatch.setenv("GUSSET_BROWSER_REWRITE", f"https://www.mcmaster.com={site.url}")
    yield site
    site.close()


@pytest.fixture
def standin_shop(monkeypatch, step_files, standin_mcmaster):
    """A second stand-in site, ``https://shop.example.test`` (not a vendor Gusset has), beside the McMaster stand-in:
    a user's agentic catalog searches it with the background browser, product images and all."""
    from tests.fixtures.standin_site import StandinSite

    site = StandinSite(step_files["bushing_mm"].read_bytes())
    monkeypatch.setenv("GUSSET_BROWSER_REWRITE", f"https://www.mcmaster.com={standin_mcmaster.url},"
                                                 f"https://shop.example.test={site.url}")
    yield site
    site.close()


@pytest.fixture
def oshcut_api(monkeypatch):
    """The mock OSH Cut MCP endpoint (tests/fixtures/mock_makers.py); Gusset's OSH Cut client points at it."""
    from tests.fixtures.mock_makers import MockOshCut

    mock = MockOshCut()
    monkeypatch.setenv("GUSSET_OSHCUT_API", mock.url)
    yield mock
    mock.close()


@pytest.fixture
def arthan_api(monkeypatch):
    """The mock Arthan REST API, signed in as the arthan-quote skill would be (a scratch token file); Gusset's
    Arthan client points at it and polls without waiting."""
    import json as _json
    import time as _time

    from tests.fixtures.mock_makers import MockArthan

    mock = MockArthan()
    monkeypatch.setenv("GUSSET_ARTHAN_API", mock.url)
    monkeypatch.setenv("GUSSET_LIVE_POLL", "0.01")
    conf = Path(os.environ["GUSSET_ARTHAN_CONFIG"])
    conf.mkdir(parents=True, exist_ok=True)
    (conf / "token.json").write_text(_json.dumps({"access_token": mock.token, "expires_at": int(_time.time()) + 3600,
                                                  "base_url": mock.url}))
    yield mock
    mock.close()


@pytest.fixture
def maker_mcp_home():
    """A scratch home whose Claude Code and Codex configs have RMFG's and Arthan's MCP servers (names and URLs
    only), as if the user had set them up."""
    home = Path(os.environ["GUSSET_CLI_HOME"])
    (home / ".claude.json").write_text(json.dumps({"mcpServers": {
        "rmfg": {"type": "http", "url": "https://api.rmfg.com/mcp"},
        "my-arthan": {"type": "http", "url": "https://arthan.com/api/v1/mcp/"}}}))
    (home / ".codex").mkdir(exist_ok=True)
    (home / ".codex" / "config.toml").write_text('[mcp_servers.arthan]\nurl = "https://arthan.com/api/v1/mcp"\n')
    return home


@pytest.fixture
def rmfg_api(monkeypatch):
    """The mock RMFG REST API; Gusset's RMFG client points at it and polls without waiting."""
    from tests.fixtures.mock_makers import MockRmfg

    mock = MockRmfg()
    monkeypatch.setenv("GUSSET_RMFG_API", mock.url)
    monkeypatch.setenv("GUSSET_LIVE_POLL", "0.01")
    yield mock
    mock.close()

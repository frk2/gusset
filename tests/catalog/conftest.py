"""Fixtures for the catalog: a plate project to drop parts onto, a temporary My library, the
generated STEP files and a guard that fails any network request to McMaster."""

from __future__ import annotations

import socket

import pytest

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

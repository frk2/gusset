"""Interference pairs checked in worker processes (``kernel/pairpool.py``): the same findings as the kernel's own
checks, and a worker that fails leaves its pairs to the kernel."""

import pytest
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
from OCP.gp import gp_Pnt

from gusset.assembly import Assembly, origin
from gusset.assembly import solve as solver
from gusset.kernel import pairpool


def _box(x, y, z, dx, dy, dz):
    return BRepPrimAPI_MakeBox(gp_Pnt(x, y, z), dx, dy, dz).Shape()


def _project():
    """Five blocks in a row, each overlapping the next by 1 mm, and a slider that runs into the first one."""
    asm = Assembly("row")
    shapes = {}
    for i in range(5):
        asm.add(f"b{i}", ground=(i == 0), fixed=(i > 0))
        shapes[f"b{i}"] = _box(i * 9, 0, 0, 10, 10, 10)
    asm.add("slider")
    shapes["slider"] = _box(2, 2, -6, 3, 3, 3)
    asm.linear("slide", origin("b0"), origin("slider"), limits=(0, 6))
    sources = solver.sources_from({n: ({"ok": True, "kind": "part"}, s, {}) for n, s in shapes.items()})
    return asm, sources


def _findings(report):
    return sorted((f["rule"], f["severity"], tuple(f.get("components") or []), round(f.get("measured") or 0, 6),
                   tuple(map(str, f.get("refs") or [])))
                  for f in report["findings"] if f["rule"].startswith("assembly.") and "interference" in f["rule"])


def _commons(monkeypatch):
    calls = []
    exact = solver._exact_common

    def count(a, b):
        calls.append(1)
        return exact(a, b)

    monkeypatch.setattr(solver, "_exact_common", count)
    return calls


@pytest.fixture
def workers(monkeypatch):
    monkeypatch.setenv("GUSSET_PAIR_WORKERS", "2")
    yield
    if pairpool._POOL is not None:
        pairpool._POOL.close()
        pairpool._POOL = None


def test_workers_find_what_the_kernel_finds(monkeypatch, workers):
    monkeypatch.setenv("GUSSET_PAIR_WORKERS", "0")
    expected = _findings(solver.solve(*_project()))
    assert any(r == "assembly.interference" for r, *_ in expected)
    assert any(r == "assembly.motion_interference" for r, *_ in expected)

    monkeypatch.setenv("GUSSET_PAIR_WORKERS", "2")
    calls = _commons(monkeypatch)
    report = solver.solve(*_project())
    assert _findings(report) == expected
    assert calls == []  # every Common ran in the workers


def test_a_failed_worker_leaves_its_pairs_to_the_kernel(monkeypatch, workers):
    monkeypatch.setenv("GUSSET_PAIR_WORKERS", "0")
    expected = _findings(solver.solve(*_project()))
    monkeypatch.setenv("GUSSET_PAIR_WORKERS", "2")
    monkeypatch.setattr(pairpool._Worker, "call", lambda self, request: None)  # gone before its first answer
    calls = _commons(monkeypatch)
    assert _findings(solver.solve(*_project())) == expected
    assert calls  # the kernel checked them itself


def test_few_pairs_stay_in_the_kernel(monkeypatch, workers):
    monkeypatch.setattr(pairpool, "MIN_PAIRS", 1000)
    monkeypatch.setattr(pairpool.PairPool, "start", lambda self: pytest.fail("no workers for a few pairs"))
    calls = _commons(monkeypatch)
    solver.solve(*_project())
    assert calls

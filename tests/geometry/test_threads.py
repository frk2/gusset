"""Cosmetic threads found in the B-rep (gusset/threads.py): tapped holes, turned threads, catalog screws and nuts,
Gusset's generators; kept in the library cache and listed in the kernel's build results."""

import math

import pytest

from gusset import threads as th
from gusset.provenance import LibrarySpec


def _machined(script: str):
    from build123d import Rectangle  # noqa: F401 - the scripts below may use it

    from gusset import Machined, made

    part = made(by="jlccnc", process=Machined(material="6061-T6", stock=(60, 30, 20), axes=3, min_tool_diameter=6))
    m = part.builder()
    m.stock()
    exec(script, {"m": m})  # noqa: S102 - the test's own operations
    return m


def test_tapped_holes_start_at_their_bore_for_the_thread_depth():
    m = _machined('top = m.setup("top", "+Z")\n'
                  'top.tap("M8", depth=14, at=[(-15, 0)])\n'
                  'top.tap("M8", depth=12, through=True, at=[(15, 0)])\n'
                  'side = m.setup("side", "+X")\n'
                  'side.tap("M5", depth=8, at=(0, 10))\n')
    got = sorted(m.cosmetic_threads(), key=lambda t: t["origin"])
    assert len(got) == 3
    blind, side, through = got[0], got[2], got[1]
    assert blind["spec"] == "M8" and blind["internal"] and blind["pitch"] == 1.25
    assert blind["origin"] == pytest.approx([-15, 0, 20]) and blind["axis"] == pytest.approx([0, 0, -1])
    assert blind["length"] == pytest.approx(14) and blind["radius"] == pytest.approx(6.8 / 2)
    assert through["origin"] == pytest.approx([15, 0, 20]) and through["length"] == pytest.approx(12)
    assert side["spec"] == "M5" and side["axis"] == pytest.approx([-1, 0, 0])
    assert side["origin"][0] == pytest.approx(30) and side["length"] == pytest.approx(8)
    assert side["radius"] == pytest.approx(4.2 / 2)


def test_a_tapped_hole_below_a_faced_top_starts_on_the_new_face():
    m = _machined('top = m.setup("top", "+Z")\ntop.face(depth=3)\ntop.tap("M6", depth=10, at=(0, 0))\n')
    (t,) = m.cosmetic_threads()
    assert t["origin"] == pytest.approx([0, 0, 17]) and t["length"] == pytest.approx(10)


def test_turned_thread_on_its_diameter():
    from gusset import Turned, made

    part = made(by="homegrown", process=Turned(material="303 stainless", bar_diameter=16, max_length=60))
    t = part.builder()
    t.profile([(0, 0), (7, 0), (7, 10), (5, 10), (5, 40), (0, 40)])
    t.thread("M10", 14, 40)
    t.thread("M99", 0, 5)  # unknown: DFM's to report, nothing to draw
    (got,) = t.cosmetic_threads()
    assert got == {"spec": "M10", "origin": [0, 0, 14], "axis": [0, 0, 1], "length": 26, "radius": 5,
                   "pitch": 1.5, "internal": False, "hand": "right"}


def _library(generator: str, size: str, **params):
    from gusset.catalog.build import build

    return build(LibrarySpec(generator=generator, size=size, params=params))


def test_screw_threads_only_its_threaded_length():
    full = _library("bd_warehouse.fastener.SocketHeadCapScrew", "M5-0.8", length=12, fastener_type="iso4762")
    (t,) = full["threads"]
    minor = 2.5 - 5 / 8 * math.sqrt(3) / 2 * 0.8
    assert t["spec"] == "M5" and not t["internal"] and t["radius"] == pytest.approx(minor, abs=1e-5)
    assert t["origin"] == pytest.approx([0, 0, 0]) and t["axis"] == pytest.approx([0, 0, -1])
    assert t["length"] == pytest.approx(12)
    long = _library("bd_warehouse.fastener.SocketHeadCapScrew", "M5-0.8", length=40, fastener_type="iso4762")
    (t,) = long["threads"]
    assert t["origin"] == pytest.approx([0, 0, -18]) and t["length"] == pytest.approx(22)  # a plain shank above


def test_nut_threads_its_bore_and_a_modelled_thread_has_none():
    nut = _library("bd_warehouse.fastener.HexNut", "M8-1.25", fastener_type="iso4032")
    (t,) = nut["threads"]
    assert t["spec"] == "M8" and t["internal"] and t["radius"] == pytest.approx(4) and t["axis"] == pytest.approx(
        [0, 0, 1])
    assert _library("bd_warehouse.fastener.PlainWasher", "M8", fastener_type="iso7089")["threads"] == []


def test_gusset_generators_name_their_threads():
    from gusset.catalog.generators import NemaStepper, PemHardware
    from gusset.kernel.runner import _to_topods

    motor = NemaStepper("17-48")
    got = th.of_library(motor, _to_topods(motor, "nema"))
    assert len(got) == 4 and all(t["spec"] == "M3" and t["internal"] for t in got)
    assert {tuple(round(c, 3) for c in t["origin"][:2]) for t in got} == {(15.5, 15.5), (-15.5, 15.5),
                                                                          (-15.5, -15.5), (15.5, -15.5)}
    from gusset.processes import data

    kinds = {}
    for pn, row in data.load("pem").items():
        if isinstance(row, dict) and row.get("kind") not in kinds and row.get("thread") in ("M3", "M4", "M5", "M6"):
            kinds[row["kind"]] = pn
    assert set(kinds) == {"nut", "stud", "standoff"}
    for kind, pn in kinds.items():
        part = PemHardware(pn)
        found = th.of_library(part, _to_topods(part, pn))
        assert len(found) == 1, (kind, pn)
        assert found[0]["internal"] == (kind != "stud"), (kind, pn)


def test_library_cache_keeps_the_threads(tmp_path):
    from gusset.catalog.build import build

    lib = LibrarySpec(generator="bd_warehouse.fastener.HexNut", size="M5-0.8", params={"fastener_type": "iso4032"})
    first = build(lib, tmp_path)
    again = build(lib, tmp_path)
    assert not first["cached"] and again["cached"]
    assert again["threads"] == first["threads"] and len(first["threads"]) == 1


def test_spans_merge_runs_and_skip_other_cylinders():
    from build123d import Cylinder, Pos

    rod = Cylinder(3, 10) + Pos(0, 0, 10) * Cylinder(3, 10) + Pos(0, 0, 30) * Cylinder(3, 4) + Pos(0, 0, 20) * \
        Cylinder(2, 10)
    got = th.spans(rod, (0, 0, -5), (0, 0, 1), 3)
    assert [tuple(round(v, 6) for v in s) for s in got] == [(0, 20), (33, 37)]
    assert th.spans(rod, (1, 0, -5), (0, 0, 1), 3) == []  # another axis
    assert th.spans(rod, (0, 0, 0), (1, 0, 0), 3) == []


def test_build_results_list_threads(kernel, tmp_path):
    import shutil

    from tests.conftest import EXAMPLE

    dest = tmp_path / "demo"
    shutil.copytree(EXAMPLE, dest, ignore=shutil.ignore_patterns(".gusset"))
    items = {i["name"]: i for i in kernel.build(dest, motion=False)["items"]}
    assert len(items["base_plate"]["threads"]) == 2  # the bracket's two M5 tapped holes
    assert items["base_plate"]["threads"][0]["length"] == pytest.approx(8)
    assert len(items["screw_m5x12"]["threads"]) == 1 and items["bracket"]["threads"] == []

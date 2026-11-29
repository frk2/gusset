"""The sheet metal flat pattern against hand-computed bend allowances, and its DXF.

Bend allowance BA = angle * (r + K t); outside setback SB = (r + t) tan(angle / 2). A flange
of outside length L contributes L - SB of flat, so an L bracket with legs A and B unfolds to
(A - SB) + BA + (B - SB).
"""

import csv
import json
import math

import ezdxf
import pytest

from tests.dfm.cases import part_source


def hand_flat(legs, t, r, k, angle=90.0):
    th = math.radians(angle)
    sb = (r + t) * math.tan(th / 2)
    ba = th * (r + k * t)
    n = len(legs) - 1
    return sum(legs) - 2 * sb * n + ba * n, ba, sb


# OSH Cut's 0.080" (2.032 mm) 5052-H32 gauge: the press brake makes R0.084" (2.1336 mm) at K 0.4.
# A 2.0 mm part is within that gauge's tolerance, so it takes those values.
STOCK_R, STOCK_K = 2.1336, 0.4

CASES = [
    # t, r, k, angle, base A, flange B
    (2.0, 2.0, None, 90, 40, 40),   # K = 0.4 from the stock gauge
    (1.5, 1.5, 0.40, 90, 40, 30),
    (3.0, 4.5, 0.50, 90, 60, 25),
    (2.0, 2.0, 0.44, 45, 50, 30),
    (2.0, 2.0, 0.44, 120, 50, 30),
]


@pytest.fixture(scope="module")
def built(kernel, tmp_path_factory):
    root = tmp_path_factory.mktemp("flat") / "flat"
    (root / "parts").mkdir(parents=True)
    (root / "gusset.toml").write_text('[project]\nname = "flat"\n', encoding="utf-8")
    for i, (t, r, k, angle, a, b) in enumerate(CASES):
        params = f'material="5052-H32", thickness={t}, bend_radius={r}' + (f", k_factor={k}" if k else "")
        body = (f"base = sm.base_flange(Rectangle({a}, 30, align=(Align.MAX, Align.CENTER)))\n"
                f'sm.edge_flange(base, "+x", length={b}, angle={angle})')
        (root / "parts" / f"l{i}.py").write_text(part_source("sheet", params, body), encoding="utf-8")
    u = ('base = sm.base_flange(Rectangle(50, 40))\nsm.edge_flange(base, "+y", length=20)\n'
         'sm.edge_flange(base, "-y", length=20, direction="down")\nsm.hole(5.5, at=[(-15, 0), (15, 0)], on=base)')
    (root / "parts" / "channel.py").write_text(part_source("sheet", 'material="5052-H32", thickness=2.0', u))
    return root, {i["name"]: i for i in kernel.build(root)["items"]}


@pytest.mark.parametrize("i", range(len(CASES)))
def test_l_bracket_flat_length_matches_hand_calculation(built, i):
    _root, items = built
    t, r, k, angle, a, b = CASES[i]
    k = k or STOCK_K
    expect, ba, sb = hand_flat([a, b], t, r, k, angle)
    item = items[f"l{i}"]
    assert item["ok"], item.get("error")
    w, h = item["flat"]["size"]
    assert w == pytest.approx(expect, abs=1e-3)
    assert h == pytest.approx(30, abs=1e-6)
    bend = item["process_info"]["bends"][0]
    assert bend["bend_allowance"] == pytest.approx(ba, abs=1e-3)
    assert bend["setback"] == pytest.approx(sb, abs=1e-3)
    assert bend["bend_deduction"] == pytest.approx(2 * sb - ba, abs=1e-3)
    assert bend["k_factor"] == pytest.approx(k)
    # the folded solid's volume equals the flats plus the exact bend shell
    flats = (a - sb) * 30 * t + (b - sb) * 30 * t
    shell = math.radians(angle) / 2 * ((r + t) ** 2 - r**2) * 30
    assert item["metrics"]["volume"] == pytest.approx(flats + shell, rel=1e-6)


def test_channel_flat_and_dxf(built, kernel):
    root, items = built
    item = items["channel"]
    expect, _, _ = hand_flat([20, 40, 20], 2.0, STOCK_R, STOCK_K)  # radius and K from the gauge
    assert item["flat"]["size"] == pytest.approx([50, expect], abs=1e-3)
    out = kernel.export(root, "channel", "all")
    names = {f["name"] for f in out["files"]}
    assert names == {"channel.step", "channel-flat.dxf", "channel-bends.csv", "channel-bends.md"}
    doc = ezdxf.readfile(root / "exports" / "channel-flat.dxf")
    msp = doc.modelspace()
    cut = [e for e in msp if e.dxf.layer == "CUT"]
    bend = [e for e in msp if e.dxf.layer == "BEND"]
    assert len(bend) == 2 and all(e.dxftype() == "LINE" for e in bend)
    assert doc.layers.get("BEND").dxf.linetype.upper().startswith("DASHED")
    assert sum(1 for e in cut if e.dxftype() == "CIRCLE") == 2  # the two holes
    xs, ys = [], []
    for e in cut:
        if e.dxftype() == "LINE":
            xs += [e.dxf.start.x, e.dxf.end.x]
            ys += [e.dxf.start.y, e.dxf.end.y]
    assert max(xs) - min(xs) == pytest.approx(50, abs=1e-3)
    assert max(ys) - min(ys) == pytest.approx(expect, abs=1e-3)
    for line in bend:  # bend lines run across the full width, at the centre of each bend strip
        assert abs(line.dxf.end.x - line.dxf.start.x) == pytest.approx(50, abs=1e-3)
    rows = list(csv.DictReader((root / "exports" / "channel-bends.csv").open()))
    assert [r["direction"] for r in rows] == ["up", "down"]
    assert all(float(r["bend_allowance"]) == pytest.approx(math.pi / 2 * (STOCK_R + STOCK_K * 2), abs=1e-3) for r in rows)


def test_evidence(built, evidence_dir):
    _root, items = built
    rows = []
    for i, (t, r, k, angle, a, b) in enumerate(CASES):
        expect, ba, _ = hand_flat([a, b], t, r, k or STOCK_K, angle)
        rows.append({"case": f"l{i}", "t": t, "r": r, "k": k or STOCK_K, "angle": angle, "legs": [a, b],
                     "hand_flat": round(expect, 4), "gusset_flat": items[f"l{i}"]["flat"]["size"][0],
                     "bend_allowance": round(ba, 4)})
    (evidence_dir / "flat-pattern-check.json").write_text(json.dumps(rows, indent=1), encoding="utf-8")

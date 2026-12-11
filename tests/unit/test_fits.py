"""Press fits and tolerances (gusset.fits, data/fits.toml): ISO 286 limits, the bought side's tolerance (its vendor's
data first), what a maker holds (its own tiers, then the generic process number) and the plan for a made seat."""

import pytest

from gusset import fits


@pytest.mark.parametrize(("cls", "d", "lo", "hi"), [
    ("H7", 32, 0.0, 0.025),
    ("s7", 32, 0.043, 0.068),
    ("p6", 32, 0.026, 0.042),
    ("k6", 30, 0.002, 0.015),
    ("h6", 12, -0.011, 0.0),
    ("f7", 25, -0.041, -0.020),
    ("K7", 40, -0.018, 0.007),
    ("N7", 40, -0.033, -0.008),
    ("P7", 40, -0.042, -0.017),
    ("r6", 60, 0.041, 0.060),
    ("s6", 90, 0.071, 0.093),
    ("js7", 10, -0.0075, 0.0075),
])
def test_iso286_limits(cls, d, lo, hi):
    got = fits.limits(cls, d)
    assert got == pytest.approx((lo, hi), abs=1e-9)


def test_parse_fit_and_errors():
    assert fits.parse_fit("H7/s7") == {"hole": "H7", "shaft": "s7"}
    assert fits.parse_fit("H7") == {"hole": "H7", "shaft": None}
    assert fits.parse_fit(None) == {"hole": None, "shaft": None}
    for bad in ("H7/H8", "Q7", "H7/s7/k6", "7H"):
        with pytest.raises(fits.FitError):
            fits.parse_fit(bad)


def test_bands_and_nominal():
    assert fits.band(0.127, 32) == pytest.approx(0.254)
    assert fits.band("IT7", 32) == pytest.approx(0.025)
    assert fits.band([-0.127, 0.0], 32) == pytest.approx(0.127)
    assert fits.band("ISO2768-m", 32) == pytest.approx(0.6)  # ±0.3 over 30 to 120 mm
    assert fits.holds("IT7", "H7", 32) and not fits.holds(0.127, "H7", 32)
    assert fits.nominal(32.05) == 32.0 and fits.nominal(25.41) == pytest.approx(25.4, abs=1e-3)
    assert fits.nominal(31.77) == pytest.approx(31.75) and fits.nominal(31.3) == 31.3  # 1 1/4 in; else as drawn
    assert fits.ream_allowance(32) == (0.25, 0.4) and fits.pilot(32) == pytest.approx(31.7)


def test_bought_tolerance_vendor_data_first():
    bushing = {"kind": "bought", "description": "Flanged sleeve bearing, oil-embedded bronze"}
    catalog = fits.bought_tolerance(bushing, None, "od", 32)
    assert catalog["text"] == "s7" and (catalog["lo"], catalog["hi"]) == pytest.approx((0.043, 0.068))
    vendor = fits.bought_tolerance(bushing, {"od_tolerance": [0.025, 0.05]}, "od", 32)
    assert (vendor["lo"], vendor["hi"], vendor["source"]) == (0.025, 0.05, "vendor")
    assert fits.bought_tolerance(bushing, {"od_tolerance": "p6"}, "od", 32)["text"] == "p6"
    bearing = {"kind": "bought", "library": {"family": "deep_groove"}}
    ring = fits.bought_tolerance(bearing, None, "od", 47)
    assert ring["lo"] == pytest.approx(-0.011) and ring["hi"] == 0.0 and ring["text"] == "ISO 492 Normal"
    mock = {"kind": "mock", "becomes": "bought", "description": "Flanged sleeve bearing, 32 mm OD"}
    assert fits.bought_tolerance(mock, None, "od", 32)["text"] == "s7"  # a mock that will be a bushing
    assert fits.bought_tolerance({"kind": "bought", "description": "Gear pump"}, None, "od", 32) is None


def test_maker_tiers_then_generic():
    assert fits.tiers("oshcut", "sheet_metal", "laser")[0]["tolerance"] == 0.127
    tube = fits.tiers("oshcut", "tube", "tube_id")  # OSH Cut publishes none: the generic DOM number
    assert tube[0]["source"] == "generic" and tube[0]["tolerance"] == [-0.127, 0.0]
    jlc = fits.tiers("jlccnc", "machined", "milled")
    assert [t["name"] for t in jlc] == ["standard", "tight", "tightest"] and jlc[-1]["cost"] == "extra"
    shop = fits.tiers("homegrown", "machined", "bored")  # tests' shop: a Tormach and a lathe
    assert shop[0]["tolerance"] == 0.025


def test_second_op_maker_default():
    assert fits.second_op_maker("oshcut", "ream") == "homegrown"  # OSH Cut does not ream
    assert fits.second_op_maker("homegrown", "bore") == "homegrown"
    assert fits.second_op_maker("oshcut", "ream", by="jlccnc") == "jlccnc"


def test_plan():
    laser = fits.plan(10, "H7", "sheet_metal", "laser", "oshcut")
    assert not laser["held"] and "ream to Ø10 H7 (Homegrown)" in laser["plans"][0]
    assert "laser cut to Ø9.8" in laser["plans"][0] and "bore to Ø10 H7" in laser["plans"][-1]
    reamed = fits.plan(10, "H7", "sheet_metal", "laser", "oshcut", second_op={"kind": "ream", "by": "homegrown"})
    assert reamed["held"] and "then ream to Ø10 H7 by Homegrown" in reamed["how"]
    # JLCCNC's tightest (±0.02, extra cost) holds H10 at Ø10 (58 µm) when the feature asks for it
    option = fits.plan(10, "H10", "machined", "milled", "jlccnc", requested="H10")
    assert option["held"] and option["cost"] == "extra" and "tightest" in option["how"]
    offered = fits.plan(10, "H10", "machined", "milled", "jlccnc")
    assert not offered["held"] and "extra cost" in offered["plans"][0]
    tube = fits.plan(32, "H7", "tube", "tube_id", "oshcut", no_ream="no stock for a reamer")
    assert not tube["held"] and all("ream" not in p for p in tube["plans"]) and "bore" in tube["plans"][-1]


def test_interference():
    assert fits.interference(fits.limits("H7", 32), fits.limits("s7", 32)) == pytest.approx((0.018, 0.068))

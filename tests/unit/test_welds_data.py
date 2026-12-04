"""Weld cosmetics' data (data/welds.toml): processes, tints and how a weld's process and size are chosen.
No OpenGL, no kernel."""

import numpy as np

from gusset.app.cosmetics import _packed, ramp
from gusset.assembly import welds
from gusset.processes import data


def test_welds_data_is_consistent():
    doc = data.load("welds")
    assert doc["choose"]["default"] in doc["process"]
    for name, p in doc["process"].items():
        assert p["leg_min"] <= p["leg"] <= p["leg_max"], name
        assert 0.5 <= p["crown"] < 1 and 0 < p["ripple"] < 0.3 and p["pitch"] > 0 and p["haz"] > 0
        assert 0 < p["roughness"] < 1
        assert name in doc["tint"], f"process {name} has no tint"
    for name, tint in doc["tint"].items():
        ws = [s[0] for s in tint["stops"]]
        assert ws == sorted(ws) and ws[0] == -1.0 and ws[-1] == 2.0, name
        assert tint["stops"][0][1] == "base" and tint["stops"][-1][1] == "base", name  # fades into the part
        for _w, c in tint["stops"]:
            assert c == "base" or (len(c) == 3 and all(0 <= v <= 1 for v in c)), name
        assert name.split("_")[0] in doc["process"], name
    mesh = doc["mesh"]
    assert mesh["step"] < mesh["coarse"] and mesh["ring"] >= 8 and mesh["haz_rings"] >= 2


def test_process_follows_the_material():
    assert welds.choose_process({"material": "1020 steel"}, {"material": "1018 steel"}) == "mig"
    assert welds.choose_process({"material": "6061-T6"}, {"material": "1018 steel"}) == "tig"
    assert welds.choose_process({"material": "304 stainless"}, {}) == "tig"
    assert welds.choose_process({"material": "4130 chromoly"}, {"material": "4130"}) == "tig"
    assert welds.choose_process({}, {}) == data.load("welds")["choose"]["default"]
    assert welds.tint_for("tig", {"material": "6061-T6"}) == "tig_aluminum"
    assert welds.tint_for("mig", {"material": "1020 steel"}) == "mig"


def test_leg_from_the_thinner_part():
    p = data.load("welds")["process"]["mig"]
    assert welds.leg_for("mig", {}, {}) == p["leg"]
    assert welds.leg_for("mig", {"wall": 3.048}, {"thickness": 6}) == round(p["leg_per_thickness"] * 3.048, 9)
    assert welds.leg_for("mig", {"thickness": 0.5}, {}) == p["leg_min"]
    assert welds.leg_for("mig", {"wall": 40}, {}) == p["leg_max"]


def test_tint_ramp_fades_into_each_part():
    stops = data.load("welds")["tint"]["tig"]["stops"]
    b, a = [0.1, 0.2, 0.3], [0.7, 0.6, 0.5]
    rgb = ramp(np.array([-1.0, 0.5, 2.0]), stops, b, a)
    assert np.allclose(rgb[0], b) and np.allclose(rgb[2], a)
    assert rgb[1].min() > 0.5  # a TIG bead is bright


def test_vertex_colours_are_signed_abgr():
    v = _packed(np.array([[1.0, 0.0, 0.0], [0.0, 0.0, 1.0]]))
    assert [int(x) & 0xFFFFFFFF for x in v] == [0xFF0000FF, 0xFFFF0000]
    assert all(-(2 ** 31) <= int(x) < 2 ** 31 for x in v)

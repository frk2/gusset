"""The viewer's thread ridges (app/cosmetics.py): on the surface's free side, at the thread's pitch and hand, running
out at both ends, within the vertex budget, shared between identical threads."""

import math

import numpy as np
import pytest

from gusset.app.cosmetics import _profile, thread_mesh, thread_presentation
from gusset.processes import data

SCREW = {"spec": "M8", "origin": [0, 0, 0], "axis": [0, 0, -1], "length": 30, "radius": 3.32, "pitch": 1.25,
         "internal": False, "hand": "right"}


def _radial(V, spec):
    o, w = np.asarray(spec["origin"], float), np.asarray(spec["axis"], float)
    d = V - o
    t = d @ w
    return np.linalg.norm(d - t[..., None] * w, axis=-1), t


def test_profile_has_flat_roots_and_crests():
    u = np.linspace(0, 1, 401)
    h = _profile(u, 0.125, 0.25)
    assert h.min() == 0 and h.max() == 1
    assert np.all(h[np.abs(u - 0.5) <= 0.125] == 0)  # a quarter pitch of root
    assert np.all(h[(u <= 0.0625) | (u >= 0.9375)] == 1)  # an eighth of crest


@pytest.mark.parametrize("internal", [False, True])
def test_ridges_stand_on_the_free_side_within_the_thread(internal):
    cfg = data.load("appearance")["thread"]
    spec = dict(SCREW, internal=internal)
    V, N, h = thread_mesh(spec, cfg)
    r, t = _radial(V, spec)
    depth = cfg["depth"] * spec["pitch"]
    assert t.min() == pytest.approx(0, abs=1e-9) and t.max() == pytest.approx(30, abs=1e-9)
    if internal:
        assert r.max() == pytest.approx(3.32) and r.min() == pytest.approx(3.32 - depth)
    else:
        assert r.min() == pytest.approx(3.32) and r.max() == pytest.approx(3.32 + depth)
    ends = (t < 1e-9) | (t > 30 - 1e-9)
    assert np.allclose(r[ends], 3.32)  # the ridges run out onto the surface at both ends
    out = (V - (t[..., None] * np.asarray(spec["axis"], float))) * (-1 if internal else 1)
    assert np.all(np.sum(N * out, axis=-1) > 0)  # normals face the free side


def test_rows_follow_the_helix_at_the_pitch_and_hand():
    cfg = data.load("appearance")["thread"]
    k = cfg["rows_per_pitch"]
    for hand, sign in (("right", 1), ("left", -1)):
        spec = dict(SCREW, axis=[0, 0, 1], hand=hand)
        V, _N, _h = thread_mesh(spec, cfg)
        row = V[k * 10]  # mid-thread: a crest row, one full turn
        dz = row[-1, 2] - row[0, 2]
        assert dz == pytest.approx(1.25)
        a0, a1 = math.atan2(row[0, 1], row[0, 0]), math.atan2(row[3, 1], row[3, 0])
        assert np.sign(math.remainder(a1 - a0, 2 * math.pi)) == sign  # right hand: counterclockwise as it advances
        assert np.allclose(V[k * 10 + k, 0], V[k * 10, -1])  # the seam closes: no crack


def test_long_threads_stay_within_the_vertex_budget():
    cfg = data.load("appearance")["thread"]
    V, _N, _h = thread_mesh(dict(SCREW, length=400, pitch=1.5, radius=5), cfg)
    assert V.shape[0] * V.shape[1] <= cfg["max_vertices"] * 1.05


def test_identical_threads_share_one_triangulation():
    from gusset.app.cosmetics import _thread_arrays

    _thread_arrays.cache_clear()
    a = thread_presentation(SCREW, {"material": "6061-T6"})
    b = thread_presentation(dict(SCREW), {"material": "6061-T6"})
    assert a is not b  # each body places its own
    assert _thread_arrays.cache_info().misses == 1 and _thread_arrays.cache_info().hits == 1
    thread_presentation(dict(SCREW, length=20), {"material": "6061-T6"})
    assert _thread_arrays.cache_info().misses == 2

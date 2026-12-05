"""Weld beads (assembly/welds.py): the cosmetic mesh the kernel builds for each welded joint. It follows the
edge round the joint, sits outside a tube (not in its bore), lies on both parts, is cached, and never changes a
part or fails a build."""

import shutil

import numpy as np
import pytest

from tests.conftest import REPO

ZOO = REPO / "examples" / "joints_zoo"


def _copy(src, tmp_path, name):
    dest = tmp_path / name
    shutil.copytree(src, dest, ignore=shutil.ignore_patterns(".gusset", "exports"))
    return dest


def _tube_on_plate():
    """A 20 mm OD x 2 mm wall tube standing on a plate (top at z=0), and the tube's bore edge on the plate."""
    from build123d import Align, Box, Cylinder, Pos

    plate = Pos(0, 0, -5) * Box(60, 60, 5, align=(Align.CENTER, Align.CENTER, Align.MIN))
    tube = Cylinder(10, 30, align=(Align.CENTER, Align.CENTER, Align.MIN)) - \
        Cylinder(8, 30, align=(Align.CENTER, Align.CENTER, Align.MIN))
    bore = next(e for e in tube.edges() if e.geom_type.name == "CIRCLE" and abs(e.radius - 8) < 1e-6
                and abs(e.center().Z) < 1e-6)
    return tube.wrapped, bore.wrapped, plate.wrapped


def test_a_tube_is_welded_outside_its_bore():
    from gusset.assembly import welds

    tube, bore, plate = _tube_on_plate()
    m = welds.mesh_for(tube, bore, plate, process="mig", leg=3.0)
    assert m["closed"] and m["outer"]  # the bore edge was given: the weld runs round the outside
    assert m["length"] == pytest.approx(2 * np.pi * 10, rel=0.01)
    V, K, ring = m["V"], m["K"], m["ring"]
    assert np.isfinite(V).all() and np.isfinite(m["N"]).all()
    r = np.hypot(V[..., 0], V[..., 1])
    bead = slice(K, K + ring)
    assert r[:, bead].min() > 9.8  # nothing in the bore
    toe_b, toe_a = V[:, K], V[:, K + ring - 1]
    assert np.allclose(toe_b[:, 2], 0, atol=0.12) and np.hypot(toe_b[:, 0], toe_b[:, 1]).mean() == \
        pytest.approx(13, abs=0.4)  # a leg out along the plate
    assert np.allclose(np.hypot(toe_a[:, 0], toe_a[:, 1]), 10, atol=0.12) and toe_a[:, 2].mean() == \
        pytest.approx(3, abs=0.4)  # a leg up the tube
    assert (V[:, :K, 2] > -1e-6).all() and (V[:, :K, 2] < 0.05).all()  # the plate's zone lies on the plate
    assert np.allclose(np.hypot(V[:, K + ring:, 0], V[:, K + ring:, 1]), 10, atol=0.05)  # the tube's on the tube
    w = m["w"]
    assert list(w[:K] < 0) == [True] * K and list(w[K + ring:] > 1) == [True] * K


def test_zoo_weld_is_a_cosmetic(tmp_path, kernel):
    root = _copy(ZOO, tmp_path, "zoo")
    built = kernel.build(root)
    asm = built["assembly"]
    assert asm["ok"] and asm["summary"]["errors"] == 0
    (weld,) = asm["cosmetics"]
    assert weld["kind"] == "weld" and weld["joint"] == "block_on_base" and "error" not in weld
    assert (weld["instance"], weld["other"]) == ("stop_block", "base")
    assert weld["process"] == "tig" and weld["tint"] == "tig_aluminum"  # 6061 blocks
    assert weld["closed"] and weld["length"] > 40
    with np.load(weld["mesh"]) as d:
        V = d["V"]
        assert np.isfinite(V).all()
        assert abs(V[:, 0, 2]).max() < 0.05  # the base's zone lies on the base's top (z=0 under the block)
    # not part of any part: the block's own model is untouched and its STEP has one solid
    item = next(i for i in built["items"] if i["name"] == "stop_block")
    assert item["ok"]
    # cached: the next build reuses the mesh file
    mtime = (root / ".gusset" / "cache").joinpath(weld["mesh"].rsplit("/", 1)[-1]).stat().st_mtime_ns
    again = kernel.build(root)["assembly"]["cosmetics"][0]
    assert again["mesh"] == weld["mesh"]
    assert (root / ".gusset" / "cache").joinpath(again["mesh"].rsplit("/", 1)[-1]).stat().st_mtime_ns == mtime


def _floating_weldment(root, block_at):
    """The zoo's welded block on its base, neither joined to the grounded arm: a weldment not yet in the
    assembly, the block at ``block_at`` (the welded pose puts it at (-0.148188, 0.12349, 10), turned 180°)."""
    text = (root / "assembly.py").read_text(encoding="utf-8")
    start = text.index("# components")
    end = text.index("ASSEMBLY.revolute(")
    weld = text[text.index("ASSEMBLY.rigid("):end]
    (root / "assembly.py").write_text(
        text[:start] + 'ASSEMBLY.add("arm", ground=True, at=(150, 0, 0))\nASSEMBLY.add("base")\n'
        f'ASSEMBLY.add("stop_block", at={block_at}, rotate=(0, 0, 180))\n\n' + weld, encoding="utf-8")


def test_a_floating_weldment_is_welded(tmp_path, kernel):
    """Welded parts that are not joined to the ground yet (the joint is "unreached": not solved, each part at its
    own ``at``) still get their bead when they sit where the weld joins them, as a swingarm's tubes do before
    its dropouts are joined."""
    root = _copy(ZOO, tmp_path, "zoo")
    _floating_weldment(root, (-0.148188, 0.12349, 10))
    asm = kernel.build(root)["assembly"]
    assert asm["ok"] and set(asm["floating"]) == {"base", "stop_block"}
    (joint,) = asm["joints"]
    assert joint["status"] == "unreached"
    (weld,) = asm["cosmetics"]
    assert "error" not in weld, weld
    assert (weld["instance"], weld["other"]) == ("stop_block", "base") and weld["closed"] and weld["length"] > 40
    with np.load(weld["mesh"]) as d:
        assert np.isfinite(d["V"]).all()


def test_floating_parts_apart_get_no_bead(tmp_path, kernel):
    """Floating parts that do not sit where their weld joins them: no bead in the wrong place, and the result
    says why."""
    root = _copy(ZOO, tmp_path, "zoo")
    _floating_weldment(root, (-0.148188, 0.12349, 40))
    asm = kernel.build(root)["assembly"]
    (weld,) = asm["cosmetics"]
    assert "mesh" not in weld and "floating" in weld["error"]


def test_join_process_overrides_material(tmp_path, kernel):
    root = _copy(ZOO, tmp_path, "zoo")
    path = root / "assembly.py"
    text = path.read_text(encoding="utf-8")
    text = text.replace('center=(0, -5, 0))))', 'center=(0, -5, 0)), process="mig"))')
    path.write_text(text, encoding="utf-8")
    asm = kernel.build(root)["assembly"]
    assert asm["summary"]["errors"] == 0, asm["findings"]
    assert asm["cosmetics"][0]["process"] == "mig" and asm["cosmetics"][0]["tint"] == "mig_aluminum"


def test_a_weld_that_fails_never_fails_the_build(tmp_path, monkeypatch):
    from gusset.assembly import welds
    from gusset.kernel import runner

    def boom(*_a, **_k):
        raise RuntimeError("no bead today")

    monkeypatch.setattr(welds, "mesh_for", boom)
    root = _copy(ZOO, tmp_path, "zoo")
    asm = runner.build_project(str(root))["assembly"]
    assert asm["ok"] and asm["summary"]["errors"] == 0
    (weld,) = asm["cosmetics"]
    assert "no bead today" in weld["error"] and "mesh" not in weld

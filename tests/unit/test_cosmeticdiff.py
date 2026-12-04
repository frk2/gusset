from pathlib import Path

from gusset.cosmeticdiff import capture_welds, weld_paths


def test_weld_snapshot_uses_the_viewed_instance_and_survives_cache_cleanup(tmp_path):
    a, b = [1] * 12, [2] * 12
    mesh = tmp_path / "cache.npz"
    mesh.write_bytes(b"saved mesh")
    directory = tmp_path / "revision"
    weld = {"kind": "weld", "joint": "attach", "instance": "leg", "other": "base", "mesh": str(mesh)}
    assembly = {"ok": True, "instances": [
        {"ok": True, "name": "base", "source": "plate", "placement": b},
        {"ok": True, "name": "base_copy", "source": "plate", "placement": a},
        {"ok": True, "name": "leg", "source": "tube", "placement": a},
    ], "cosmetics": [dict(weld, other="base_copy", error="not solved"), weld]}
    assert not capture_welds(assembly, directory, affected={"base_copy"})
    kept = capture_welds(assembly, directory, "plate")
    mesh.unlink()
    (shown,) = weld_paths(directory, {"before": kept}, part="plate")["before"]
    assert shown["instance"] == "leg"
    assert shown["placement"] == a and shown["anchor"] == b
    assert Path(shown["mesh"]).read_bytes() == b"saved mesh"
    assert not capture_welds(assembly, tmp_path / "elsewhere")

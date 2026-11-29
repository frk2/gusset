"""Golden geometry checks for the example project: volume, area, bounding box,
topology counts, validity, and a STEP round-trip of every part and component.

Regenerate the golden file after an intended geometry change with
``GUSSET_UPDATE_GOLDEN=1 uv run pytest tests/geometry``.
"""

import json
import os

import pytest

from gusset.geometry import metrics, read_brep, step_roundtrip
from tests.conftest import REPO

GOLDEN = REPO / "tests" / "golden" / "demo_bracket.json"
REL = 1e-6


@pytest.fixture(scope="module")
def built(kernel, tmp_path_factory):
    import shutil

    from tests.conftest import EXAMPLE

    dest = tmp_path_factory.mktemp("golden") / "demo_bracket"
    shutil.copytree(EXAMPLE, dest, ignore=shutil.ignore_patterns(".gusset"))
    return {i["name"]: i for i in kernel.build(dest)["items"]}


def test_golden_metrics(built):
    current = {name: {k: v for k, v in item["metrics"].items()} for name, item in built.items()}
    if os.environ.get("GUSSET_UPDATE_GOLDEN") == "1" or not GOLDEN.exists():
        GOLDEN.write_text(json.dumps(current, indent=1, sort_keys=True) + "\n")
    golden = json.loads(GOLDEN.read_text())
    assert set(current) == set(golden)
    for name, exp in golden.items():
        got = current[name]
        assert got["valid"] is True, name
        for key in ("solids", "faces", "edges", "vertices"):
            assert got[key] == exp[key], f"{name}.{key}: {got[key]} != {exp[key]}"
        for key in ("volume", "area"):
            assert got[key] == pytest.approx(exp[key], rel=REL), f"{name}.{key}"
        for corner in ("min", "max", "size"):
            assert got["bbox"][corner] == pytest.approx(exp["bbox"][corner], abs=1e-4), f"{name}.bbox.{corner}"


def test_step_roundtrip(built, tmp_path):
    for name, item in built.items():
        rt = step_roundtrip(read_brep(item["brep"]), tmp_path / f"{name}.step")
        before, after = rt["before"], rt["after"]
        assert after["valid"], name
        assert after["faces"] == before["faces"], name
        assert after["solids"] == before["solids"], name
        assert after["volume"] == pytest.approx(before["volume"], rel=1e-5), name
        assert after["bbox"]["size"] == pytest.approx(before["bbox"]["size"], abs=1e-3), name


def test_brep_roundtrip_is_exact(built):
    for name, item in built.items():
        assert metrics(read_brep(item["brep"]))["volume"] == pytest.approx(item["metrics"]["volume"], rel=1e-9), name

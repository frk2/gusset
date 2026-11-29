"""Each process's export files: written, readable and right for the part."""

import csv
import json
import xml.etree.ElementTree as ET
import zipfile

import ezdxf
import pytest

from gusset.geometry import metrics, read_step


@pytest.fixture(scope="module")
def demo(kernel, tmp_path_factory):
    import shutil

    from tests.conftest import EXAMPLE

    dest = tmp_path_factory.mktemp("exports") / "demo_bracket"
    shutil.copytree(EXAMPLE, dest, ignore=shutil.ignore_patterns(".gusset", "exports"))
    built = {i["name"]: i for i in kernel.build(dest)["items"]}
    return dest, built


def _stl_points(path):
    """Vertices of a binary STL."""
    import struct

    raw = path.read_bytes()
    (count,) = struct.unpack_from("<I", raw, 80)
    assert len(raw) == 84 + 50 * count
    pts = []
    for i in range(count):
        vals = struct.unpack_from("<12f", raw, 84 + 50 * i)
        pts += [vals[3:6], vals[6:9], vals[9:12]]
    return pts


def _step_matches(path, item):
    m = metrics(read_step(path))
    assert m["valid"]
    assert m["volume"] == pytest.approx(item["metrics"]["volume"], rel=1e-4)


def test_sheet_exports(kernel, demo, evidence_dir):
    root, built = demo
    out = kernel.export(root, "bracket", "all", evidence_dir / "exports")
    files = {f["name"]: f for f in out["files"]}
    assert set(files) == {"bracket.step", "bracket-flat.dxf", "bracket-bends.csv", "bracket-bends.md"}
    _step_matches(evidence_dir / "exports" / "bracket.step", built["bracket"])
    doc = ezdxf.readfile(evidence_dir / "exports" / "bracket-flat.dxf")
    assert {e.dxf.layer for e in doc.modelspace()} == {"CUT", "BEND"}
    assert "| bend1 | base | flange1 | 90°" in (evidence_dir / "exports" / "bracket-bends.md").read_text(encoding="utf-8")
    assert out["flat_size"] == built["bracket"]["flat"]["size"]


def test_machined_exports(kernel, demo, evidence_dir):
    root, built = demo
    out = kernel.export(root, "base_plate", "all", evidence_dir / "exports")
    assert {f["name"] for f in out["files"]} == {"base_plate.step", "base_plate-setup.md", "base_plate-setup.json"}
    _step_matches(evidence_dir / "exports" / "base_plate.step", built["base_plate"])
    sheet = (evidence_dir / "exports" / "base_plate-setup.md").read_text(encoding="utf-8")
    assert "## Setup 1: top (tool from +Z)" in sheet and "drill Ø5.5 x through" in sheet and "Ø14 drill" in sheet
    data = json.loads((evidence_dir / "exports" / "base_plate-setup.json").read_text(encoding="utf-8"))
    assert data["stock"] == [85.0, 65.0, 10.0] and data["setups"][0]["approach"] == "+Z"


def test_turned_exports(kernel, demo, evidence_dir):
    root, built = demo
    out = kernel.export(root, "shaft", "all", evidence_dir / "exports")
    assert {f["name"] for f in out["files"]} == {"shaft.step", "shaft-profile.svg", "shaft-profile.dxf"}
    _step_matches(evidence_dir / "exports" / "shaft.step", built["shaft"])
    svg = ET.parse(evidence_dir / "exports" / "shaft-profile.svg").getroot()
    texts = [t.text for t in svg.iter("{http://www.w3.org/2000/svg}text")]
    assert "Ø10" in texts and "Ø8" in texts and "52" in texts
    doc = ezdxf.readfile(evidence_dir / "exports" / "shaft-profile.dxf")
    assert {e.dxf.layer for e in doc.modelspace()} == {"PROFILE", "CENTER"}


def test_printed_exports_are_in_print_orientation(kernel, demo, evidence_dir, tmp_path):
    root, built = demo
    # print the knob upside down (-Z up): the export must be flipped and still sit on the bed
    src = (root / "parts" / "knob.py").read_text(encoding="utf-8").replace('p.orient("+Z")', 'p.orient("-Z")')
    (root / "parts" / "knob_flipped.py").write_text(src, encoding="utf-8")
    kernel.build(root, parts=["knob_flipped"], components=False)
    out = kernel.export(root, "knob_flipped", "all", evidence_dir / "exports")
    assert {f["name"] for f in out["files"]} == {"knob_flipped.3mf", "knob_flipped.stl", "knob_flipped.step"}
    with zipfile.ZipFile(evidence_dir / "exports" / "knob_flipped.3mf") as z:
        model = z.read("3D/3dmodel.model").decode()
    assert "<vertex" in model and "<triangle" in model
    pts = _stl_points(evidence_dir / "exports" / "knob_flipped.stl")
    zs = [p[2] for p in pts]
    xs = [p[0] for p in pts]
    assert min(zs) == pytest.approx(0, abs=1e-3) and max(zs) == pytest.approx(12, abs=1e-3)
    assert max(xs) - min(xs) == pytest.approx(30, abs=0.2)
    # flipped: the bore that opened on the bed (z = 0) now opens at the top of the print
    top = [p for p in pts if abs(p[2] - 12) < 1e-3 and abs((p[0] ** 2 + p[1] ** 2) ** 0.5 - 4.1) < 0.05]
    bottom = [p for p in pts if abs(p[2]) < 1e-3 and abs((p[0] ** 2 + p[1] ** 2) ** 0.5 - 4.1) < 0.05]
    assert top and not bottom, "the shaft bore should open on top when printed -Z up"
    (root / "parts" / "knob_flipped.py").unlink()


def test_unknown_export_kind_is_refused(kernel, demo):
    from gusset.kernel.client import KernelError

    root, _ = demo
    with pytest.raises(KernelError, match="sheet metal parts export"):
        kernel.export(root, "bracket", "3mf")


def test_tube_exports(kernel, demo, evidence_dir):
    root, built = demo
    out = kernel.export(root, "handle", "all", evidence_dir / "exports")
    assert {f["name"] for f in out["files"]} == {"handle.step", "handle-bends.csv", "handle-bends.md"}
    _step_matches(evidence_dir / "exports" / "handle.step", built["handle"])
    # cut length: two 80 mm legs, a 150 mm span and two 90 degree bends at R76.2
    expect = 80 + 150 + 80 + 2 * (3.141592653589793 / 2) * 76.2
    assert out["cut_length"] == pytest.approx(expect, abs=1e-3)
    rows = list(csv.DictReader((evidence_dir / "exports" / "handle-bends.csv").open(encoding="utf-8")))
    assert [(r["feed"], r["rotate"], r["angle"], r["radius"]) for r in rows] == [
        ("80.0", "0.0", "90.0", "76.2"), ("150.0", "0.0", "90.0", "76.2"), ("80.0", "", "", "")]
    md = (evidence_dir / "exports" / "handle-bends.md").read_text(encoding="utf-8")
    assert '1" OD x 0.125" wall' in md and "Aluminum 6063 T52" in md and "hole 1" in md

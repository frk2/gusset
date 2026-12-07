import pytest

from gusset.kernel.client import KernelClient, KernelError
from tests.conftest import BAD_PROJECT


def test_example_builds(kernel, demo_project):
    out = kernel.build(demo_project)
    items = {i["name"]: i for i in out["items"]}
    assert set(items) == {"base_plate", "bracket", "clevis", "handle", "knob", "shaft", "bearing_6000", "screw_m5x12",
                          "set_screw_m3x4"}
    assert all(i["ok"] for i in items.values()), [i.get("error") for i in items.values()]
    tags = {k: v["provenance"]["tag"] for k, v in items.items()}
    assert tags == {"base_plate": "MACHINED", "bracket": "SHEET", "clevis": "CAST", "handle": "TUBE", "knob": "PRINTED",
                    "shaft": "TURNED",
                    "bearing_6000": "BOUGHT", "screw_m5x12": "BOUGHT", "set_screw_m3x4": "BOUGHT"}


def test_bad_project_reports_errors_without_crashing(kernel):
    out = kernel.build(BAD_PROJECT)
    items = {i["name"]: i for i in out["items"]}
    assert not any(i["ok"] for i in items.values())
    assert items["bad_process_params"]["error_kind"] == "provenance"
    assert "thickness" in items["bad_process_params"]["error"]
    # the tag is unknown when the header itself is invalid, and the tree shows the error instead
    assert "provenance" not in items["no_header"]
    # a mock part needs an attach point
    mock = items["mock_no_attach"]
    assert mock["error_kind"] == "mock" and "attach point" in mock["error"] and mock["provenance"]["tag"] == "MOCK"


def test_runtime_error_in_part_is_reported(kernel, demo_project):
    p = demo_project / "parts" / "broken.py"
    p.write_text(
        "from build123d import *\nfrom gusset import made, Printed\n"
        "PART = made(by='homegrown', process=Printed(material='PLA'))\nresult = Box(1, 1, 1) / 0\n"
    )
    out = kernel.build(demo_project, parts=["broken"])
    item = out["items"][0]
    assert not item["ok"] and item["error_kind"] == "build" and "TypeError" in item["error"]
    assert item["provenance"]["tag"] == "PRINTED"
    assert "line 4" in item["traceback"]


def test_print_output_does_not_break_protocol(kernel, demo_project):
    p = demo_project / "parts" / "chatty.py"
    p.write_text(
        "from build123d import *\nfrom gusset import made, Printed\n"
        "PART = made(by='homegrown', process=Printed(material='PLA'))\nprint('hello from the part')\n"
        "p = PART.builder()\np.solid(Box(1, 2, 3))\nresult = p.part()\n"
    )
    item = kernel.build(demo_project, parts=["chatty"])["items"][0]
    assert item["ok"] and "hello from the part" in item["log"]


def test_worker_crash_recovers(demo_project):
    with KernelClient() as k:
        with pytest.raises(KernelError, match="exited unexpectedly"):
            k.request("crash")
        assert k.request("ping")["pid"] > 0
        assert k.restarts == 1


def test_a_closed_client_starts_no_new_worker():
    """A request after close() (a background job that outlived the window) fails; it never spawns a worker."""
    k = KernelClient()
    k.request("ping")
    k.close()
    with pytest.raises(KernelError, match="shut down"):
        k.request("ping")
    assert not k.alive


def _view_drawer(tier: str):
    from OCP.Prs3d import Prs3d_Drawer

    from gusset.geometry import VIEW_DEVIATION

    angle, coefficient = VIEW_DEVIATION[tier]
    drawer = Prs3d_Drawer()
    drawer.SetDeviationAngle(angle)
    drawer.SetDeviationCoefficient(coefficient)
    return drawer


def test_bodies_come_meshed_for_the_viewer(kernel, demo_project):
    """The kernel writes each body's BREP with the viewer's triangles: the app only presents it. Meshing it there held
    the GIL and stalled the UI thread (~0.2 s of a big model's first view, 2026-12-06)."""
    from OCP.StdPrs import StdPrs_ToolTriangulatedShape

    from gusset.geometry import read_brep

    items = kernel.build(demo_project)["items"]
    assert items and all(i["ok"] for i in items)
    for item in items:
        shape = read_brep(item["brep"])
        for tier in ("high", "low"):  # the viewer meshes again only what fails this check
            assert StdPrs_ToolTriangulatedShape.IsTessellated_s(shape, _view_drawer(tier)), (item["name"], tier)


def test_view_meshing_leaves_the_kernels_shape_alone():
    """Only a copy carries the triangles: build123d's bounding box reads a triangulation when there is one, so the
    shape the kernel goes on measuring (DFM, frames) stays as the builder made it."""
    from build123d import Box, Cylinder
    from OCP.BRep import BRep_Tool
    from OCP.TopAbs import TopAbs_FACE
    from OCP.TopLoc import TopLoc_Location
    from OCP.TopoDS import TopoDS

    from gusset.geometry import indexed_map, view_meshed

    part = (Box(80, 40, 10) - Cylinder(8, 10)).wrapped
    meshed = view_meshed(part)
    before, after = indexed_map(part, TopAbs_FACE), indexed_map(meshed, TopAbs_FACE)
    assert before.Extent() == after.Extent() == 7
    for i in range(1, before.Extent() + 1):
        assert BRep_Tool.Triangulation_s(TopoDS.Face(before.FindKey(i)), TopLoc_Location()) is None
        assert BRep_Tool.Triangulation_s(TopoDS.Face(after.FindKey(i)), TopLoc_Location()) is not None
    assert view_meshed(meshed) is meshed  # meshed already: written as it is


def test_a_rebuild_writes_the_same_brep_and_reuses_its_metrics(demo_project):
    """Each build records its BREP's content hash, the key of the kernel's disk caches: a fresh worker that builds
    the same project writes the same bytes, and takes each shape's metrics from the cache."""
    first = _built(demo_project)
    assert all(len(i["brep_hash"]) == 32 for i in first.values())
    assert {p.stem for p in (demo_project / ".gusset" / "cache" / "metrics").glob("*.json")} == {
        i["brep_hash"] for i in first.values()}
    with KernelClient() as fresh:
        second = {i["name"]: i for i in fresh.build(demo_project)["items"]}
    assert {n: i["brep_hash"] for n, i in second.items()} == {n: i["brep_hash"] for n, i in first.items()}
    assert {n: i["metrics"] for n, i in second.items()} == {n: i["metrics"] for n, i in first.items()}


def _built(project):
    with KernelClient() as kernel:
        return {i["name"]: i for i in kernel.build(project)["items"]}


def test_cached_metrics_are_computed_once_per_content(tmp_path, monkeypatch):
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox

    from gusset import geometry
    from gusset.kernel import diskcache

    calls = []
    real = geometry.metrics
    monkeypatch.setattr(geometry, "metrics", lambda s: calls.append(1) or real(s))
    box = BRepPrimAPI_MakeBox(1, 2, 3).Shape()
    first = diskcache.cached_metrics(box, "f" * 32, tmp_path)
    assert diskcache.cached_metrics(box, "f" * 32, tmp_path) == first and len(calls) == 1
    assert first["volume"] == pytest.approx(6)
    diskcache.cached_metrics(box, "e" * 32, tmp_path)
    diskcache.cached_metrics(box, None, tmp_path)  # no hash: not kept
    assert len(calls) == 3
    (tmp_path / "metrics" / f"{'f' * 32}.json").write_text("{broken")
    assert diskcache.cached_metrics(box, "f" * 32, tmp_path) == first and len(calls) == 4


def test_prune_keeps_the_newest_groups(tmp_path):
    import os

    from gusset.kernel.diskcache import prune

    for n, name in enumerate(["a-1", "a-2", "b-1", "c-1"]):
        (tmp_path / name).write_text("x")
        os.utime(tmp_path / name, ns=(1_000_000_000 * (n + 1),) * 2)
    prune(tmp_path, 2, group=lambda name: name[0])
    assert sorted(p.name for p in tmp_path.iterdir()) == ["b-1", "c-1"]
    prune(tmp_path, 5)
    assert sorted(p.name for p in tmp_path.iterdir()) == ["b-1", "c-1"]


def test_the_kernel_logs_each_step_and_error_to_the_status_log(kernel, demo_project):
    """The worker's events reach the app's activity log (the Status tab): a row per part with its timing, the
    failing part's error with its traceback, and nothing left running afterwards."""
    from gusset.activity import LOG

    p = demo_project / "parts" / "broken.py"
    p.write_text(
        "from build123d import *\nfrom gusset import made, Printed\n"
        "PART = made(by='homegrown', process=Printed(material='PLA'))\nprint('about to fail')\n"
        "result = Box(1, 1, 1) / 0\n"
    )
    seq = LOG.seq
    kernel.build(demo_project, parts=["broken", "bracket"])
    rows = LOG.since(seq)
    text = [(e.level, e.source, e.message) for e in rows]
    assert any(lv == "ok" and m.startswith("part bracket built in") and "SHEET" in m for lv, _, m in text), text
    err = next(e for e in rows if e.level == "error" and "part broken failed" in e.message)
    assert "TypeError" in err.message and "line 5" in err.detail
    printed = next(e for e in rows if e.source == "part" and "broken printed" in e.message)
    assert "about to fail" in printed.detail
    assert any(lv == "ok" and m.startswith("build ") and " done in " in m for lv, _, m in text)
    assert LOG.now() is None or not LOG.now()[0].startswith("build")


def test_verbose_sends_build123ds_debug_records(kernel, demo_project):
    from gusset.activity import LOG

    p = demo_project / "parts" / "ctx.py"
    p.write_text(
        "from build123d import *\nfrom gusset import made, Printed\n"
        "PART = made(by='homegrown', process=Printed(material='PLA'))\n"
        "with BuildPart() as bp:\n    Box(1, 2, 3)\n"
        "b = PART.builder()\nb.solid(bp.part)\nresult = b.part()\n"
    )
    seq = LOG.seq
    kernel.build(demo_project, parts=["ctx"], components=False, assembly=False)
    assert not [e for e in LOG.since(seq) if e.source == "build123d"]
    kernel.verbose = True
    try:
        seq = LOG.seq
        kernel.build(demo_project, parts=["ctx"], components=False, assembly=False)
        rows = [e for e in LOG.since(seq) if e.source == "build123d"]
        assert rows and any("BuildPart" in e.message for e in rows), [e.message for e in LOG.since(seq)]
    finally:
        kernel.verbose = False

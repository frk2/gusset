"""Read-only tools used while planning a change, through the same controller as a live agent."""

import json
import shutil

import pytest

from gusset.agent.mcp_server import DISPATCHER_TOOLS
from gusset.service import ProjectService, ServiceError
from gusset.tasks import is_mutating
from tests.conftest import REPO


@pytest.mark.gl
@pytest.mark.pr_ui
def test_agent_measures_without_staging(qtbot, tmp_path, fake_cli):
    from tests.ui.helpers import open_window

    root = tmp_path / "assembly"
    shutil.copytree(REPO / "examples" / "swingarm", root, ignore=shutil.ignore_patterns(".gusset", "exports", "tasks"))
    window = open_window(qtbot, root, count=2)
    controller = window.controller
    assert "measure" in DISPATCHER_TOOLS and not is_mutating("measure")
    before = (root / "assembly.py").read_bytes()
    parts = controller.call_tool("read_part", {"name": ["absent", "swingarm"], "_agent": "dispatcher"})
    assert "no part" in parts["results"][0]["error"]
    assert parts["results"][1]["source"] == (root / "parts" / "swingarm.py").read_text(encoding="utf-8")
    queries = [
        {"a": "axle/face/1"},
        {"a": "swingarm/datum/centre_plane"},
        {"a": "swingarm/datum/pivot", "b": "axle/frame/axis"},
        {"a": "axle/face/9999"},
        {"a": "ref:front", "b": "ref:top", "kind": "angle"},
        {"a": "axle/face/1", "kind": "distance"},
        {"a": "axle/face/1", "kind": "radius"},
    ]
    result = controller.call_tool("measure", {"queries": queries, "_agent": "dispatcher"})
    rows = result["measurements"]
    assert [(r.get("value"), r.get("unit")) for r in rows if "value" in r] == [
        (12, "mm"), (420, "mm"), (90, "deg"), (6, "mm")]
    assert "not round" in rows[1]["error"] and "9999" in rows[3]["error"] and "two refs" in rows[5]["error"]
    assert (root / "assembly.py").read_bytes() == before
    assert controller.tasks.open_id is None
    assert list(window.viewer.core.annotations.drawn["dimensions"]) == ["pivot_to_axle"]

    # Inspect a task's own solved pose. A reference line's length uses its solved endpoints.
    tid = controller.tasks.start("Inspect an assembly")["id"]
    service = controller.tasks.ensure_open(tid)
    service.add_reference("measurement_1", "line", "top", near=[[0, 0], [3, 4]])
    service.add_dimension("span", "ref:measurement_1", value=25)
    staged = service.assembly_path.read_bytes()
    history = service.history_summary()
    query = {"a": "ref:measurement_1"}
    assert controller.call_tool("measure", {"queries": [query], "_agent": tid})["measurements"][0]["value"] == 25
    assert "error" in controller.call_tool("measure", {"queries": [query], "_agent": "dispatcher"})["measurements"][0]
    assert service.assembly_path.read_bytes() == staged
    assert service.history_summary() == history

    full = service.joint_frames("axle")
    assert service.joint_frames("axle", face_indices=[])["frames"] == full["frames"]
    selected = service.joint_frames("axle", face_indices=[1], compact=True)
    assert len(selected["faces"]) == 1
    face = dict(zip(selected["face_columns"], selected["faces"][0], strict=True))
    assert (face["index"], face["type"], face["radius"]) == (1, "cylinder", 6)
    assert face["origin"] == full["faces"][0]["frame"]["origin"]
    assert len(json.dumps(service.joint_frames("axle", compact=True))) < len(json.dumps(full))
    with pytest.raises(ServiceError, match="no face"):
        service.joint_frames("axle", face_indices=[0])


def test_catalog_filter_examples_use_cached_family(plate_project, kernel, mcmaster_standin):
    from tests.fixtures import mcmaster_standin as standin

    service = ProjectService(plate_project, kernel)
    query = "socket head screw"
    small = service.catalog_search(query, catalog="mcmaster", limit=2)
    assert len(small["results"]) == 2 and "2 of 23" in small["note"]
    assert "M10" in small["filter_examples"]["Thread Size"]  # absent from the first eight hits
    assert "rows" not in small and "columns" not in small["results"][0]
    again = service.catalog_search(query, catalog="mcmaster", limit=100)
    assert len(again["results"]) == 8 and "8 of 23" in again["note"]
    assert len(standin.calls(mcmaster_standin)) == 1
    empty = service.catalog_search("bushing", catalog="mcmaster", family="Flanged Sleeve Bearings",
                                   filters={"Lg.": "999"})
    assert not empty["results"] and "unit" in empty["note"]

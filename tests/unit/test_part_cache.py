"""A part's last build is read back while nothing it was built from has changed (``kernel/partcache.py``): opening a
project does not run every part script again. A change to the part, a helper it imports, a file beside it or the
project's materials builds it again."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from gusset.kernel import partcache, runner

KEYS = ("brep_hash", "metrics", "dfm", "dfm_summary", "process_info", "frames", "provenance", "threads", "flat")


def _build(root):
    return {i["name"]: i for i in runner.build_project(str(root), assembly=False)["items"]}


def _scripts_run(monkeypatch) -> list[str]:
    ran: list[str] = []
    build = runner._build_part

    def record(project, part, **kw):
        ran.append(part.name)
        return build(project, part, **kw)

    monkeypatch.setattr(runner, "_build_part", record)
    return ran


def test_an_unchanged_project_reads_every_part_back(demo_project, monkeypatch):
    first = _build(demo_project)
    ran = _scripts_run(monkeypatch)
    again = _build(demo_project)
    assert ran == []
    parts = [n for n, i in first.items() if i["kind"] == "part"]
    assert parts and all(again[n].get("cached") for n in parts)
    for n in parts:
        same = [json.dumps({k: item[n].get(k) for k in KEYS}, sort_keys=True) for item in (again, first)]
        assert same[0] == same[1], n  # (as the app gets them: tuples are lists)
    # the shape the kernel measures and solves against is the same build, without the viewer's triangles
    from gusset.kernel.runner import _BUILT

    from OCP.BRepTools import BRepTools

    item, shape, _frames = runner._BUILT[str(demo_project)]["bracket"]
    assert item["cached"] and not BRepTools.Triangulation_s(shape, 1e9)


def test_a_changed_part_builds_again_and_the_rest_are_read(demo_project, monkeypatch):
    _build(demo_project)
    knob = demo_project / "parts" / "knob.py"
    knob.write_text(knob.read_text(encoding="utf-8") + "\n# a comment changes the source\n", encoding="utf-8")
    ran = _scripts_run(monkeypatch)
    _build(demo_project)
    assert ran == ["knob"]


def test_a_helper_module_or_a_file_beside_the_parts_builds_again(demo_project, monkeypatch):
    (demo_project / "sizes.py").write_text("SIDE = 10\n", encoding="utf-8")
    (demo_project / "parts" / "stand_in.py").write_text(
        'from build123d import *\nfrom gusset import mock\n\n'
        'PART = mock("a stand-in", becomes="bought")\n\n'
        'from sizes import SIDE\n\n'
        'result = Box(SIDE, SIDE, SIDE)\nFRAMES = {"mount": Location((0, 0, 0))}\n', encoding="utf-8")
    first = _build(demo_project)
    assert first["stand_in"]["ok"], first["stand_in"].get("error")
    ran = _scripts_run(monkeypatch)
    (demo_project / "sizes.py").write_text("SIDE = 12\n", encoding="utf-8")
    again = _build(demo_project)
    assert "stand_in" in ran
    assert again["stand_in"]["metrics"]["volume"] == pytest.approx(12 ** 3)
    ran.clear()
    (demo_project / "parts" / "notes.txt").write_text("a file a part could read\n", encoding="utf-8")
    _build(demo_project)
    assert sorted(ran) == sorted(n for n, i in first.items() if i["kind"] == "part")


def test_materials_build_every_part_again(demo_project, monkeypatch):
    first = _build(demo_project)
    ran = _scripts_run(monkeypatch)
    (demo_project / "materials.toml").write_text("# the project's own materials\n", encoding="utf-8")
    _build(demo_project)
    assert sorted(ran) == sorted(n for n, i in first.items() if i["kind"] == "part")


def test_a_task_sandbox_reads_the_projects_builds_with_their_files(demo_project, monkeypatch):
    """A sandbox copy shares the project's caches: its parts are read back, and the files a build wrote (a sheet
    part's flat pattern) are copied into the sandbox's own cache folder."""
    first = _build(demo_project)
    sandbox = demo_project / ".gusset" / "staging" / "tasks" / "T-1"
    shutil.copytree(demo_project, sandbox, ignore=shutil.ignore_patterns(".gusset"))
    ran = _scripts_run(monkeypatch)
    again = _build(sandbox)
    assert ran == []
    flat = [n for n, i in first.items() if i.get("flat")]
    assert flat
    for n in flat:
        path = again[n]["flat"]["brep"]
        assert path.startswith(str(sandbox / ".gusset" / "cache")) and (sandbox / ".gusset" / "cache").is_dir()
        assert Path(path).is_file()
        assert again[n]["brep"].startswith(str(sandbox))


def test_a_broken_entry_is_built_again(demo_project, monkeypatch):
    _build(demo_project)
    for f in (demo_project / ".gusset" / "cache" / partcache.DIR).glob("*.brep"):
        f.write_text("not a BREP", encoding="utf-8")
    ran = _scripts_run(monkeypatch)
    again = _build(demo_project)
    assert ran and all(i["ok"] for i in again.values())


def test_a_part_named_to_build_always_runs(demo_project, monkeypatch):
    """Building named parts (an edit, the Status tab's Verbose rebuild) runs their scripts; reuse is for a whole
    project's build."""
    _build(demo_project)
    ran = _scripts_run(monkeypatch)
    out = runner.build_project(str(demo_project), parts=["knob"], assembly=False)
    assert ran == ["knob"] and not out["items"][0].get("cached")

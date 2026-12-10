"""Agent tasks (gusset.tasks): staged in a sandbox, proposed, applied as one step, rejected, undone."""

import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from gusset import tasks as task_module
from gusset.service import ProjectService
from gusset.tasks import TaskError, TaskManager, diff_view, is_mutating, project_files, tasks_dir, what_changed
from tests.fake_claude import PLATE_CODE


@pytest.fixture
def setup(kernel, demo_project):
    service = ProjectService(demo_project, kernel)
    service.regen()
    tasks = TaskManager(service)
    return service, tasks


@pytest.fixture
def task_record(tmp_path):
    tasks = TaskManager(SimpleNamespace(root=tmp_path, history_listeners=[]))
    tasks._save({"id": "T-1", "n": 1, "status": "proposed"})
    return tasks, tasks.task_dir("T-1") / "task.json"


@pytest.mark.parametrize("read", [lambda tasks: tasks.get("T-1"), lambda tasks: tasks.tasks()[0]],
                         ids=["lookup", "list"])
def test_task_record_read_retries(task_record, monkeypatch, read):
    tasks, path = task_record
    read_text = Path.read_text
    delays = []

    def busy_once(file, **kwargs):
        if file == path and not delays:
            raise PermissionError("task record is being replaced")
        return read_text(file, **kwargs)

    monkeypatch.setattr(task_module, "_TASK_RECORD_RETRY_DELAYS", (0.01, 0.02))
    monkeypatch.setattr(task_module, "sleep", delays.append)
    monkeypatch.setattr(Path, "read_text", busy_once)
    assert read(tasks)["status"] == "proposed"
    assert delays == [0.01]


def test_task_record_read_still_reports_persistent_permission_error(task_record, monkeypatch):
    tasks, path = task_record
    read_text = Path.read_text
    delays = []

    def deny_read(file, **kwargs):
        if file == path:
            raise PermissionError("task record is still busy")
        return read_text(file, **kwargs)

    monkeypatch.setattr(task_module, "_TASK_RECORD_RETRY_DELAYS", (0.01,))
    monkeypatch.setattr(task_module, "sleep", delays.append)
    monkeypatch.setattr(Path, "read_text", deny_read)
    with pytest.raises(TaskError, match="no task 'T-1'") as err:
        tasks.get("T-1")
    assert isinstance(err.value.__cause__, PermissionError)
    assert tasks.tasks() == []
    assert delays == [0.01, 0.01]


@pytest.mark.parametrize("retry_delays", [(0.01, 0.02), ()], ids=["bounded", "no-retries"])
def test_task_record_replace_preserves_existing_record_when_denied(task_record, monkeypatch, retry_delays):
    tasks, path = task_record
    original = path.read_bytes()
    replace = os.replace
    calls, delays = [], []

    def deny_replace(src, dst):
        if dst == path:
            calls.append(src.read_bytes())
            raise PermissionError("task record is still open")
        return replace(src, dst)

    monkeypatch.setattr(task_module, "_TASK_RECORD_RETRY_DELAYS", retry_delays)
    monkeypatch.setattr(task_module, "sleep", delays.append)
    monkeypatch.setattr(os, "replace", deny_replace)
    with pytest.raises(PermissionError, match="still open"):
        tasks._save({"id": "T-1", "n": 1, "status": "applied"})
    assert delays == list(retry_delays)
    assert len(calls) == len(retry_delays) + 1 and all(data == calls[0] for data in calls)
    assert path.read_bytes() == original


@pytest.mark.skipif(os.name != "nt", reason="Windows readers can block atomic replacement")
def test_task_record_replace_retries_after_windows_reader_closes(task_record, monkeypatch):
    tasks, path = task_record
    delays = []
    with path.open("rb") as reader:
        def release_reader(delay):
            delays.append(delay)
            assert b"proposed" in reader.read()
            reader.close()

        monkeypatch.setattr(task_module, "sleep", release_reader)
        tasks._save({"id": "T-1", "n": 1, "status": "applied"})
    assert len(delays) == 1  # the OS rejected the first replace while the file was open
    assert tasks.get("T-1")["status"] == "applied"
    assert not path.with_suffix(".json.tmp").exists()


def bigger_hole(sb) -> None:
    src = sb.read_part("bracket")["source"]
    assert "sm.hole(8.5, at=(0, 18)" in src
    sb.edit_part("bracket", find="sm.hole(8.5, at=(0, 18)", replace="sm.hole(10.5, at=(0, 18)")


def test_part_diff_keeps_two_distinct_notes_on_the_same_feature_group(tmp_path):
    points = [[10, -20, 0], [10, 20, 0]]
    entry = {"name": "bracket", "changes": [
        {"n": 1, "group": "G1", "what": "Left mount hole"},
        {"n": 2, "group": "G1", "what": "Right mount hole"},
    ], "diff": {
        "groups": [{"id": "G1", "pin": 1, "points": points, "kind": "removed"}],
        "match": {"points": points},
    }}
    pins = diff_view(tmp_path, entry)["pins"]
    assert [(p["label"], p["text"], p["point"]) for p in pins] == [
        ("1", "Left mount hole", points[0]), ("2", "Right mount hole", points[1])]


def test_tool_classification():
    assert not is_mutating("list_project") and not is_mutating("dfm") and not is_mutating("propose_bridge")
    assert is_mutating("edit_part") and is_mutating("apply_bridge") and is_mutating("undo")
    assert not is_mutating("component_frames", {"component": "x"})
    assert is_mutating("component_frames", {"component": "x", "frames": {"a": "face/1"}})
    assert not is_mutating("export") and not is_mutating("propose_task")
    got = what_changed([{"path": "parts/a.py", "status": "added"}, {"path": "parts/b.step", "status": "modified"},
                        {"path": "components/m/component.toml", "status": "deleted"},
                        {"path": "assembly.py", "status": "modified"}, {"path": "materials.toml", "status": "added"}])
    assert got == {"parts": {"a": "added", "b": "modified"}, "components": {"m": "deleted"}, "assembly": True,
                   "other": ["materials.toml"]}


def test_edit_is_staged_until_applied(setup, demo_project):
    service, tasks = setup
    events = []
    tasks.listeners.append(lambda kind, task: events.append((kind, task["id"], task["status"])))
    before = (demo_project / "parts" / "bracket.py").read_bytes()
    tasks.request = "Make the cable hole bigger\nfor the M8 gland"
    tasks.turn_active = True
    sb = tasks.ensure_open()
    assert tasks.open_id == "T-1" and sb is tasks.current() and sb.root != service.root
    assert set(sb.results) == set(service.results)  # seeded from the project's builds
    bigger_hole(sb)
    assert (demo_project / "parts" / "bracket.py").read_bytes() == before  # the project is untouched
    vol = service.results["bracket"]["metrics"]["volume"]
    assert sb.results["bracket"]["metrics"]["volume"] < vol
    assert tasks.changed_files() == [{"path": "parts/bracket.py", "status": "modified"}]

    out = tasks.propose(title="Bigger cable hole", summary="Ø10.5 for an M8 gland",
                        changes=[{"part": "bracket", "what": "Cable hole Ø8.5 → Ø10.5", "why": "M8 gland"},
                                 {"part": "knob", "what": "nothing really"}])
    assert out["status"] == "proposed" and out["rev"] == 1
    (entry,) = out["parts"]
    assert entry["name"] == "bracket" and entry["status"] == "modified"
    assert entry["before"]["volume"] > entry["after"]["volume"]
    assert entry["before"]["mass_g"] > entry["after"]["mass_g"]
    assert entry["changes"] == [{"what": "Cable hole Ø8.5 → Ø10.5", "why": "M8 gland", "n": 1, "group": "G1"}]
    assert entry["found"] == [{"pin": 1, "change": "hole Ø8.5 → Ø10.5", "kind": "removed", "at": [0.8, 0.0, 18.0]}]
    assert out["checks"]["unmatched"] == [{"part": "knob", "what": "nothing really"}]
    assert out["checks"]["undescribed"] == [] and out["checks"]["unexplained"] == []
    diff = tasks.get("T-1")["revisions"][0]["parts"][0]["diff"]
    assert diff["before"] == "r1-bracket-before.brep" and diff["removed"] == "r1-bracket-removed.brep"
    assert (tasks.task_dir("T-1") / diff["removed"]).is_file() and diff["added"] is None
    spec = tasks.diff_spec("T-1", "bracket")
    assert spec["after"].endswith("r1-bracket-after.brep") and spec["pins"][0]["label"] == "1"
    with pytest.raises(TaskError, match="still working"):
        tasks.apply("T-1")  # not while the agent's turn runs
    assert tasks.end_turn()["status"] == "proposed"

    applied = tasks.apply("T-1")
    assert applied["files"] == ["parts/bracket.py"] and tasks.open_id is None
    assert b"sm.hole(10.5" in (demo_project / "parts" / "bracket.py").read_bytes()
    assert service.results["bracket"]["metrics"]["volume"] < vol
    assert not tasks.sandbox_root("T-1").exists()
    step = service.history.steps()[-1]
    assert step["title"] == "T-1: Bigger cable hole" and step["kind"] == "task" and step["info"]["task"] == "T-1"
    assert tasks.get("T-1")["status"] == "applied"
    assert [e[0] for e in events] == ["opened", "proposed", "applied"]

    service.undo()
    assert tasks.get("T-1")["status"] == "undone"
    assert b"sm.hole(8.5" in (demo_project / "parts" / "bracket.py").read_bytes()
    service.redo()
    assert tasks.get("T-1")["status"] == "applied"


def test_task_records_are_part_of_the_project(setup, demo_project):
    """A task's record lives in the project's tasks/ folder (it goes with the project), never in its sandbox, its
    base or the files a task changes."""
    service, tasks = setup
    tasks.turn_active = True
    sb = tasks.ensure_open()
    record = demo_project / "tasks" / "T-1" / "task.json"
    assert tasks.dir == demo_project / "tasks" and record.is_file()
    assert not (demo_project / ".gusset" / "tasks").exists()
    assert not (sb.root / "tasks").exists() and not any(f.startswith("tasks/") for f in tasks.get("T-1")["base"])
    bigger_hole(sb)
    tasks.propose(changes=[{"part": "bracket", "what": "Cable hole Ø8.5 → Ø10.5"}])
    assert {"r1-bracket-after.brep", "task.json"} <= {p.name for p in record.parent.iterdir()}
    tasks.end_turn()
    assert tasks.apply("T-1")["files"] == ["parts/bracket.py"]
    assert not any(f.startswith("tasks/") for f in project_files(demo_project))
    assert all(not f["path"].startswith("tasks/") for f in service.history.steps()[-1]["files"])
    tasks.turn_active = True
    tasks.ensure_open()  # the second task does not see the first one's record as a change
    assert tasks.changed_files() == []


def test_records_kept_in_the_old_place_move_into_the_project(kernel, demo_project):
    old = demo_project / ".gusset" / "tasks"
    (old / "T-1").mkdir(parents=True)
    (old / "T-1" / "task.json").write_text('{"id": "T-1", "n": 1, "title": "Old", "status": "applied", '
                                           '"revisions": []}', encoding="utf-8")
    (old / "T-1" / "r1-bracket-after.brep").write_bytes(b"brep")
    (old / "markup-pending.png").write_bytes(b"png")
    assert tasks_dir(demo_project) == old  # read-only callers (the render CLI) read the old place until it moves
    tasks = TaskManager(ProjectService(demo_project, kernel))
    assert [t["title"] for t in tasks.tasks()] == ["Old"] and not old.exists()
    assert (demo_project / "tasks" / "T-1" / "r1-bracket-after.brep").read_bytes() == b"brep"
    assert tasks_dir(demo_project) == demo_project / "tasks"


def test_revert_to_a_task_takes_later_tasks_back_as_one_step(setup, demo_project):
    service, tasks = setup
    bracket = demo_project / "parts" / "bracket.py"
    original = bracket.read_bytes()

    def task(edit) -> str:
        tasks.request = "change"
        sb = tasks.ensure_open()
        edit(sb)
        tasks.propose(title="change", changes=[{"part": "bracket", "what": "Cable hole bigger"}])
        tid = tasks.open_id
        tasks.apply(tid)
        return tid

    t1 = task(bigger_hole)
    after_t1 = bracket.read_bytes()
    t2 = task(lambda sb: sb.edit_part("bracket", find="sm.hole(10.5, at=(0, 18)", replace="sm.hole(11.5, at=(0, 18)"))
    assert bracket.read_bytes() != after_t1
    plan = tasks.revert_plan(t1)
    assert plan["files"] == ["parts/bracket.py"] and plan["tasks"] == [t2] and plan["outside"] == []

    tasks.request = "another"
    tasks.ensure_open()  # an open task blocks a revert
    with pytest.raises(TaskError, match="approve or reject"):
        tasks.revert_to(t1)
    tasks.reject(tasks.open_id)

    out = tasks.revert_to(t1)
    assert out["files"] == ["parts/bracket.py"] and bracket.read_bytes() == after_t1
    assert tasks.get(t1)["status"] == "applied" and tasks.get(t2)["status"] == "reverted"
    step = service.history.steps()[-1]
    assert step["kind"] == "revert" and step["info"] == {"revert_to": t1, "step": tasks.get(t1)["step"]}
    assert b"sm.hole(10.5" in bracket.read_bytes()
    with pytest.raises(TaskError, match="nothing changed"):
        tasks.revert_to(t1)

    service.undo()  # the revert: T-2 is back
    assert tasks.get(t2)["status"] == "applied" and b"sm.hole(11.5" in bracket.read_bytes()
    service.redo()
    assert tasks.get(t2)["status"] == "reverted"
    service.undo()
    service.undo()  # T-2 itself
    assert tasks.get(t2)["status"] == "undone"
    with pytest.raises(TaskError, match="only an applied task"):
        tasks.revert_plan(t2)
    assert original != after_t1


def test_unproposed_changes_are_proposed_at_turn_end_and_empty_tasks_vanish(setup, demo_project):
    service, tasks = setup
    tasks.turn_active = True
    tasks.ensure_open()
    tasks.end_turn()  # nothing staged: the task is forgotten
    assert tasks.open_id is None and tasks.tasks() == []

    tasks.turn_active = True
    sb = tasks.ensure_open()
    sb.new_part("plate", PLATE_CODE)
    task = tasks.end_turn()
    assert task["id"] == "T-1" and task["status"] == "proposed"
    rev = task["revisions"][0]
    assert rev["auto"] and rev["parts"][0]["name"] == "plate" and rev["parts"][0]["status"] == "added"
    assert not (demo_project / "parts" / "plate.py").exists()


def test_reject_conflict_and_changes(setup, demo_project):
    service, tasks = setup
    tasks.turn_active = True
    bigger_hole(tasks.ensure_open())
    tasks.end_turn()
    fb = tasks.request_changes("T-1", "and round the corners", [{"label": "A", "kind": "circle", "note": "here"}],
                               image=b"\x89PNG fake")
    assert tasks.get("T-1")["status"] == "changes" and fb["image"] == "r1-markup.png"
    assert tasks.markup_image("T-1") == b"\x89PNG fake"
    # the agent revises: the next revision lists mark A as not addressed
    tasks.turn_active = True
    sb = tasks.ensure_open()
    sb.edit_part("bracket", find="sm.hole(10.5", replace="sm.hole(9.5")
    rev2 = tasks.propose(changes=[{"part": "bracket", "what": "Ø9.5"}])
    assert rev2["rev"] == 2 and rev2["checks"]["marks_open"] == ["A"]
    tasks.end_turn()
    # the user edits the same file in the project: applying would overwrite it
    path = demo_project / "parts" / "bracket.py"
    path.write_text(path.read_text() + "\n# by hand\n")
    with pytest.raises(TaskError, match="changed in the project"):
        tasks.apply("T-1")
    tasks.reject("T-1")
    assert tasks.get("T-1")["status"] == "rejected" and tasks.open_id is None
    assert "# by hand" in path.read_text() and "sm.hole(8.5" in path.read_text()


def test_a_closing_tasks_sandbox_is_forgotten_before_its_files_go(setup, monkeypatch):
    """The UI thread reads an open task's sandbox without the lock (its history for Undo's label): once the files
    start going, the task is no longer open and the UI reads the project."""
    service, tasks = setup
    tasks.turn_active = True
    bigger_hole(tasks.ensure_open())
    tasks.end_turn()
    root = tasks.sandbox_root("T-1")
    seen = []
    rmtree = task_module.shutil.rmtree

    def watch(path, *args, **kwargs):
        if Path(path) == root:
            seen.append((tasks.is_open("T-1"), tasks.has_sandbox("T-1"), tasks.sandbox("T-1"), tasks.current("T-1")))
        return rmtree(path, *args, **kwargs)

    monkeypatch.setattr(task_module.shutil, "rmtree", watch)
    tasks.reject("T-1")
    assert seen == [(False, False, None, service)]


def test_open_task_survives_a_restart(setup, kernel, demo_project):
    service, tasks = setup
    tasks.turn_active = True
    bigger_hole(tasks.ensure_open())
    tasks.end_turn()
    again = TaskManager(ProjectService(demo_project, kernel))
    assert again.open_id == "T-1"
    sb = again.sandbox()
    assert "sm.hole(10.5" in sb.read_part("bracket")["source"]
    assert sb.results["bracket"]["metrics"]["volume"] < service.results["bracket"]["metrics"]["volume"]


def test_marks_sent_before_a_task_go_with_it(setup):
    service, tasks = setup
    fb = tasks.request_changes(None, "make this hole bigger", [{"label": "A", "kind": "pin", "refs": []}], b"png")
    assert fb["image"] and tasks.markup_image() == b"png"
    tasks.turn_active = True
    bigger_hole(tasks.ensure_open())
    task = tasks.get("T-1")
    assert task["request_markup"]["note"] == "make this hole bigger" and task["request_markup"]["image"] == "r0-markup.png"
    assert tasks.markup_image("T-1") == b"png" and not tasks.pending_path.exists()
    rev = tasks.propose(changes=[{"part": "bracket", "what": "Ø8.5 → Ø10.5"}])
    assert rev["checks"]["marks_open"] == ["A"]  # no change named mark A


def test_a_change_the_agent_did_not_note_is_unexplained(setup):
    service, tasks = setup
    tasks.turn_active = True
    sb = tasks.ensure_open()
    bigger_hole(sb)
    # an unnoted vent hole (moving the mount holes would lose the fasteners' frames: a change with errors)
    sb.edit_part("bracket", find="sm.hole(5.5, at=[(10, -20), (10, 20)], on=base)",
                 replace="sm.hole(5.5, at=[(10, -20), (10, 20)], on=base)\nsm.hole(4, at=(16, 0), on=base)")
    out = tasks.propose(changes=[{"part": "bracket", "what": "Cable hole Ø8.5 → Ø10.5"}])
    assert out["checks"]["unexplained"] == [{"part": "bracket", "text": "new hole Ø4", "group": "G2"}]
    found = out["parts"][0]["found"]
    assert [(f["pin"], f["change"]) for f in found] == [(1, "hole Ø8.5 → Ø10.5"), ("?", "new hole Ø4")]
    # the agent can ask for the diff so far, and describe it
    staged = tasks.staged_diff("bracket")
    assert [c["change"] for c in staged["changes"]] == ["hole Ø8.5 → Ø10.5", "new hole Ø4"]
    out = tasks.propose(changes=[{"part": "bracket", "what": "Cable hole Ø8.5 → Ø10.5"},
                                 {"part": "bracket", "what": "New Ø4 vent hole", "where": [16, 0, 0.8]}])
    assert out["checks"]["unexplained"] == [] and [f["pin"] for f in out["parts"][0]["found"]] == [1, 2]


def test_whole_task_diff_numbers_the_assembly_changes(setup):
    """Two parts and the assembly in one task: the assembly's changes are found, numbered after the parts' notes by
    the joint or component a note names, and a change no note explains is flagged; the whole-task spec places every
    part and instance the task touched."""
    service, tasks = setup
    tasks.turn_active = True
    sb = tasks.ensure_open()
    bigger_hole(sb)
    sb.edit_part("knob", find="radius=3)", replace="radius=1.5)")
    sb.set_joint_value("shaft_spin", 90)
    sb.remove("screw_2")
    notes = [{"part": "bracket", "what": "Cable hole Ø8.5 → Ø10.5"}, {"part": "knob", "what": "Top fillet R3 → R1.5"},
             {"part": "assembly", "what": "Knob turned to 90°"}]
    # a screw removed with no note: not proposed
    with pytest.raises(TaskError, match=r"not proposed: every part .*assembly − fastener screw_2 from bracket: no "
                                        r"note explains it"):
        tasks.propose(title="Gland, grip and knob", changes=notes)
    # a note on it without a why: not proposed either
    with pytest.raises(TaskError, match=r"− fastener screw_2 from bracket: note 4 does not say why"):
        tasks.propose(title="Gland, grip and knob", changes=notes + [{"part": "assembly", "what": "Dropped screw_2"}])
    # An end-of-turn proposal reuses the last refused attempt, including its title and partial notes.
    tasks.end_turn()
    rev = tasks.get("T-1")["revisions"][-1]
    assert rev["title"] == "Gland, grip and knob"
    assert [note["what"] for note in rev["assembly"]["notes"]] == ["Knob turned to 90°", "Dropped screw_2"]
    assert [(c["pin"], c["text"]) for c in rev["assembly"]["changes"]] == [
        (3, "shaft_spin: angle 0 → 90° (moves shaft, knob, knob_set_screw)"), (4, "− fastener screw_2 from bracket")]
    tasks.request_changes("T-1", "say why", [])
    tasks.turn_active = True
    tasks.ensure_open()
    out = tasks.propose(title="Gland, grip and knob", changes=[
        *notes, {"part": "assembly", "what": "Dropped screw_2", "why": "screw_1 holds the bracket alone"}])
    assert [(f["pin"], f["change"]) for f in out["assembly"]["found"]] == [
        (3, "shaft_spin: angle 0 → 90° (moves shaft, knob, knob_set_screw)"), (4, "− fastener screw_2 from bracket")]
    assert out["checks"]["unexplained"] == [] and out["rev"] == 2
    rev = tasks.get("T-1")["revisions"][-1]
    assert rev["assembly_notes"] == ["Knob turned to 90°", "Dropped screw_2"] and rev["assembly"]["notes"][0]["n"] == 3
    assert rev["scene"]["before"]["screw_2"]["source"] == "screw_m5x12" and "screw_2" not in rev["scene"]["after"]
    d = tasks.task_dir("T-1")
    removed = rev["assembly"]["changes"][1]["bodies"][0]
    assert removed["instance"] == "screw_2" and (d / removed["file"]).is_file()  # kept with the task

    spec = tasks.task_diff_spec("T-1")
    assert [p["name"] for p in spec["parts"]] == ["bracket", "knob"]
    assert [(g["part"], g["pin"]) for g in spec["groups"]] == [("bracket", 1), ("knob", 2), ("assembly", 3),
                                                              ("assembly", 4)]
    assert [p["label"] for p in spec["pins"]] == ["3", "4"]
    placed = {(b["instance"], b.get("ghost", False)): b for b in spec["bodies"]}
    assert placed[("bracket", False)]["placement"][3::4] == [-40.0, 0.0, 8.0]
    assert set(placed) == {("bracket", False), ("knob", False), ("shaft", False), ("shaft", True),
                           ("knob_set_screw", False), ("knob_set_screw", True), ("screw_2", False)}
    assert set(spec["hide"]) == {"bracket", "knob", "shaft", "knob_set_screw", "screw_2"}

    assert tasks.task_diff_spec("T-1", rev=1)["rev"] == 1


def longer_screw(sb) -> None:
    """A new bought component, an M5 x 16, in screw_2's place: the agent's usual swap of a screw."""
    toml = (sb.root / "components" / "screw_m5x12" / "component.toml").read_text()
    folder = sb.root / "components" / "screw_m5x16"
    folder.mkdir()
    (folder / "component.toml").write_text(toml.replace("length = 12", "length = 16").replace("x 12", "x 16"))
    sb.regen()
    sb.remove("screw_2")
    sb.fasten("screw_m5x16", "bracket/face/11", holds="bracket_on_plate")


def test_a_component_named_in_an_assembly_note_is_explained_by_it(setup):
    """The agent notes a new screw on the assembly, as it usually does: that note explains the new component and the
    fastener it adds, and a note that only names the bracket the screw goes into does not take the screw. A new
    component no note names is not proposed."""
    service, tasks = setup
    tasks.turn_active = True
    sb = tasks.ensure_open()
    longer_screw(sb)
    sb.set_joint_value("shaft_spin", 90)
    knob = {"part": "assembly", "what": "Knob turned to 90° so its set screw faces the bracket",
            "why": "Reachable with a hex key"}
    with pytest.raises(TaskError, match=r"screw_m5x16 \(component added\): no note explains it"):
        tasks.propose(title="Longer screw", changes=[
            knob, {"part": "assembly", "what": "Swapped screw_2 for a longer screw", "why": "More thread"}])
    out = tasks.propose(title="Longer screw", changes=[
        knob, {"part": "assembly", "what": "Swapped screw_2 for screw_m5x16_1, an M5 x 16",
               "why": "Two more threads in the plate"}])
    (entry,) = out["parts"]
    assert entry["name"] == "screw_m5x16" and entry["status"] == "added" and entry["explained_by"] == [2]
    assert entry["found"] == []  # the screw is new, not a list of feature changes
    assert [p["label"] for p in tasks.diff_spec("T-1", "screw_m5x16")["pins"]] == ["2"]
    assert [(f["pin"], f["change"]) for f in out["assembly"]["found"]] == [
        (2, "+ fastener screw_m5x16_1 in bracket"),
        (1, "shaft_spin: angle 0 → 90° (moves shaft, knob, knob_set_screw)"), (2, "− fastener screw_2 from bracket")]
    assert out["checks"]["undescribed"] == [] and out["checks"]["unexplained"] == []


def to_sendcutsend(sb) -> None:
    """The user's "Use SendCutSend" on the base plate: its 10 mm stock is under SendCutSend's smallest part."""
    sb.set_maker("base_plate", "sendcutsend")
    assert any(f["rule"] == "maker.size" for f in sb.results["base_plate"]["dfm"] if f["severity"] == "error")


def thicker_stock(sb) -> None:
    sb.edit_part("base_plate", find="stock=(85, 65, 10)", replace="stock=(85, 65, 13)")
    sb.edit_part("base_plate", find="top.face(depth=10 - T)", replace="top.face(depth=13 - T)")


def test_a_change_that_adds_errors_keeps_blocked_card_and_notes(setup, demo_project):
    service, tasks = setup
    tasks.request = "Make base_plate with SendCutSend"
    tasks.turn_active = True
    sb = tasks.ensure_open()
    to_sendcutsend(sb)
    out = tasks.propose(title="Use SendCutSend", summary="Keep the original geometry.",
                        changes=[{"part": "base_plate", "what": "Maker JLCCNC -> SendCutSend"}])
    assert out["status"] == "blocked"
    rev, = tasks.get("T-1")["revisions"]
    assert rev["title"] == "Use SendCutSend" and rev["summary"] == "Keep the original geometry."
    assert rev["parts"][0]["changes"][0]["what"] == "Maker JLCCNC -> SendCutSend"
    assert "SendCutSend's smallest part" in out["errors"][0]["message"]

    # A later edit with no explicit proposal still reuses the blocked revision's notes.
    sb.edit_part("base_plate", find="corner_radius=4", replace="corner_radius=5")
    task = tasks.end_turn()
    assert task["status"] == "blocked" and len(task["revisions"]) == 2
    assert task["revisions"][-1]["parts"][0]["changes"][0]["what"] == rev["parts"][0]["changes"][0]["what"]
    assert task["revisions"][-1]["summary"] == rev["summary"]
    tasks.turn_active = True

    # the agent fixes the error it caused in the same task, checks and proposes: the user can approve it
    thicker_stock(sb)
    assert not [f for f in sb.results["base_plate"]["dfm"] if f["severity"] == "error"]
    out = tasks.propose(title="Make base_plate with SendCutSend", changes=[
        {"part": "base_plate", "what": "Maker JLCCNC -> SendCutSend"},
        {"part": "base_plate", "what": "Stock 85 x 65 x 10 -> 85 x 65 x 13 mm", "why": "SendCutSend's 12.7 mm minimum"}])
    assert out["status"] == "proposed" and out["errors"] == []
    tasks.end_turn()
    tasks.apply("T-1")
    assert 'by="sendcutsend"' in (demo_project / "parts" / "base_plate.py").read_text()


def test_an_errored_change_gusset_proposes_at_turn_end_cannot_be_approved(setup, demo_project):
    service, tasks = setup
    tasks.auto_apply = True  # even the user's auto-apply does not apply it
    tasks.turn_active = True
    to_sendcutsend(tasks.ensure_open())
    task = tasks.end_turn()  # the agent stopped (to ask the user, say) without proposing
    assert task["status"] == "blocked" and tasks.open_id == "T-1"
    (err,) = task["revisions"][-1]["errors"]
    assert err["part"] == "base_plate" and err["rule"] == "maker.size"
    with pytest.raises(TaskError, match="cannot be applied: it adds errors"):
        tasks.apply("T-1")
    assert 'by="jlccnc"' in (demo_project / "parts" / "base_plate.py").read_text()

    # the user asks for changes; the agent fixes it and the next revision applies
    tasks.request_changes("T-1", "fix the DFM error", [])
    tasks.turn_active = True
    thicker_stock(tasks.ensure_open())
    tasks.end_turn()  # auto-proposed without errors, and auto-apply applies it
    assert tasks.get("T-1")["status"] == "applied"


def test_errors_the_project_already_had_do_not_block(setup, demo_project):
    service, tasks = setup
    service.set_maker("base_plate", "sendcutsend")  # the project already has the error
    tasks.turn_active = True
    sb = tasks.ensure_open()
    sb.edit_part("base_plate", find="corner_radius=4", replace="corner_radius=5")  # the error stays, nothing new
    bigger_hole(sb)
    out = tasks.propose(title="Rounder corners and a bigger hole", changes=[
        {"part": "base_plate", "what": "Corner radius 4 -> 5 mm"}, {"part": "bracket", "what": "Hole Ø8.5 -> Ø10.5"}])
    assert out["status"] == "proposed" and out["errors"] == []


def test_a_change_that_breaks_the_build_is_blocked(setup):
    service, tasks = setup
    tasks.turn_active = True
    sb = tasks.ensure_open()
    try:
        sb.edit_part("bracket", find="sm.hole(8.5, at=(0, 18)", replace="sm.hole(8.5, at=(0, 18), oops=1")
    except Exception:  # noqa: BLE001 - edit_part may refuse it; the file is staged either way
        pass
    if (sb.results.get("bracket") or {}).get("ok"):
        pytest.skip("edit_part rolled the broken edit back")
    report = tasks.propose(title="Break it")
    assert report["status"] == "blocked"
    assert any(e["part"] == "bracket" and e["rule"] == "build" for e in report["errors"])


def test_the_ui_threads_calls_do_not_wait_for_a_tasks_work(setup):
    """Another thread holds the lock through a task's long work (its sandbox, a proposal): a turn's start, a built
    sandbox and a new task (a UI shortcut's) do not wait for it."""
    import threading
    import time

    _service, tasks = setup
    t1 = tasks.start("first", "first")["id"]
    sandbox = tasks.sandbox(t1)
    holding, release = threading.Event(), threading.Event()

    def work() -> None:
        with tasks._lock:
            holding.set()
            release.wait(30)

    worker = threading.Thread(target=work)
    worker.start()
    try:
        assert holding.wait(10)
        t0 = time.monotonic()
        tasks.begin_turn(t1, "a follow-up")
        assert tasks.sandbox(t1) is sandbox and tasks.current(t1) is sandbox
        t2 = tasks.start("second", "second")["id"]
        assert time.monotonic() - t0 < 1.0
        assert tasks.in_turn(t1) and tasks.request == "a follow-up" and tasks.is_open(t2)
    finally:
        release.set()
        worker.join()


def test_a_new_tasks_sandbox_uses_the_projects_caches(setup):
    """A task's full rebuild (a component changed) reads its STEP files, metrics and interference pairs from the
    project's cache: it computes none of them again, and its own cache keeps only its BREPs."""
    service, tasks = setup
    cache = service.root / ".gusset" / "cache"
    before = {d: sorted(p.name for p in (cache / d).iterdir()) for d in ("metrics", "interference")}
    tid = tasks.start("bearing", "touch the bearing")["id"]
    sb = tasks.sandbox(tid)
    comp = sb.root / "components" / "bearing_6000" / "component.toml"
    comp.write_text(comp.read_text(encoding="utf-8") + "\n# touched\n", encoding="utf-8")
    sb.regen()  # the whole sandbox, as a task whose change is not only parts
    assert sb.assembly["ok"]
    after = {d: sorted(p.name for p in (cache / d).iterdir()) for d in ("metrics", "interference")}
    assert after == before  # every shape and pair was known
    own = sb.root / ".gusset" / "cache"
    assert not (own / "metrics").exists() and not (own / "interference").exists()
    assert any(own.glob("*.brep"))


def test_a_position_needs_the_users_answer_on_its_card(setup, demo_project):
    """ask_position puts a card in the task; only the user's Allow (answer_position) lets fix_position hold the
    component there, at the position the card showed; asking again takes the answer back."""
    from gusset.service import ServiceError

    service, tasks = setup
    events = []
    tasks.listeners.append(lambda kind, task: events.append(kind))
    tasks.turn_active = True
    sb = tasks.ensure_open()
    with pytest.raises(TaskError, match="no component named 'spare'.*add_component first"):
        tasks.position_card(None, "spare", [0, 0, 120], why="nothing holds it yet")
    sb.add_component("bracket", name="spare")
    with pytest.raises(TaskError, match="say why"):
        tasks.position_card(None, "spare", [0, 0, 120])
    with pytest.raises(TaskError, match="grounded component"):
        tasks.position_card(None, "base_plate", [0, 0, 1], why="x")
    out = tasks.position_card(None, "spare", [0, 0, 120], why="the frame that holds it is not modelled yet")
    assert out["asked"] and out["rotate"] == [0.0, 0.0, 0.0] and "End your turn" in out["note"]
    card = tasks.get("T-1")["cards"]["positions"]["spare"]
    assert card["answer"] is None and card["why"].startswith("the frame") and events[-1] == "card"
    with pytest.raises(ServiceError, match="has not allowed a position for spare"):
        sb.fix_position("spare", at=[0, 0, 120])  # the agent cannot answer its own card
    with pytest.raises(TaskError, match="wait for their answer"):
        tasks.propose(title="Spare bracket", summary="x", changes=[{"part": "assembly", "what": "spare"}])
    assert tasks.end_turn()["status"] == "open"  # not proposed (nor blocked) while the question is open
    tasks.turn_active = True
    tasks.answer_position("T-1", "spare", allow=False)
    assert tasks.position_grants("T-1") == {}
    with pytest.raises(ServiceError, match="has not allowed"):
        sb.fix_position("spare", at=[0, 0, 120])
    tasks.answer_position("T-1", "spare", allow=True)
    assert tasks.position_grants("T-1") == {"spare": {"at": [0.0, 0.0, 120.0], "rotate": [0.0, 0.0, 0.0]}}
    assert sb.fix_position("spare", at=[0, 0, 120])["fixed"] == ["spare"]
    tasks.position_card(None, "spare", [0, 0, 150], why="higher")  # asked again: a new question, no answer yet
    assert tasks.position_grants("T-1") == {}
    assert 'ASSEMBLY.add("spare", "bracket", at=(0, 0, 120), fixed=True)' in (sb.root / "assembly.py").read_text(
        encoding="utf-8")
    assert not (demo_project / "assembly.py").read_text(encoding="utf-8").count("spare")  # the project is untouched


def knob_down_the_shaft(sb) -> None:
    """The knob slid 22 mm down the shaft: it overlaps the shaft's wider section, and so does its set screw."""
    path = sb.root / "assembly.py"
    path.write_text(path.read_text(encoding="utf-8").replace("at=(0, 0, 52)", "at=(0, 0, 30)"), encoding="utf-8")
    sb.regen()


def test_an_interference_needs_the_users_allow_on_its_card(setup, demo_project):
    """An interference blocks the task; ask_interference puts a card in it, and only the user's Allow
    (answer_interference) lets that pair's overlap, up to the volume shown, through. Another pair still blocks, asking
    again takes the answer back, and apply refuses a revision whose overlap the user no longer allows."""
    service, tasks = setup
    events = []
    tasks.listeners.append(lambda kind, task: events.append(kind))
    tasks.turn_active = True
    sb = tasks.ensure_open()
    knob_down_the_shaft(sb)
    note = [{"part": "assembly", "what": "knob 22 mm lower on the shaft", "why": "a press fit"}]
    out = tasks.propose(title="Press the knob on", summary="x", changes=note)
    assert out["status"] == "blocked"
    assert {tuple(e["components"]) for e in out["errors"]} == {("knob", "shaft"), ("knob_set_screw", "shaft")}
    assert "ask_interference" in out["note"]

    with pytest.raises(TaskError, match="say why"):
        tasks.interference_card(None, "knob", "shaft")
    with pytest.raises(TaskError, match="no interference between knob and base_plate"):
        tasks.interference_card(None, "knob", "base_plate", why="x")
    asked = tasks.interference_card(None, "shaft", "knob", why="the knob is pressed onto the shaft")
    assert asked["pair"] == "knob/shaft" and asked["volume"] > 100 and "End your turn" in asked["note"]
    card = tasks.get("T-1")["cards"]["interferences"]["knob/shaft"]
    assert card["answer"] is None and card["components"] == ["knob", "shaft"] and events[-1] == "card"
    assert "knob and shaft overlap" in card["found"][0]
    with pytest.raises(TaskError, match="wait for their answer"):
        tasks.propose(title="Press the knob on", summary="x", changes=note)
    assert tasks.end_turn()["status"] == "blocked"  # not proposed again while the question is open
    assert tasks.interference_grants("T-1") == {}

    tasks.turn_active = True
    tasks.answer_interference("T-1", "knob/shaft", allow=False)  # Fix the overlap: still blocked
    assert tasks.interference_grants("T-1") == {}
    assert tasks.propose(title="Press the knob on", summary="x", changes=note)["status"] == "blocked"

    tasks.answer_interference("T-1", "knob/shaft", allow=True)
    out = tasks.propose(title="Press the knob on", summary="x", changes=note)
    assert out["status"] == "blocked"  # the set screw's overlap was not allowed
    assert [tuple(e["components"]) for e in out["errors"]] == [("knob_set_screw", "shaft")]
    assert [a["components"] for a in out["allowed"]] == [["knob", "shaft"]]

    tasks.interference_card(None, "knob_set_screw", "shaft", why="the set screw bites the shaft")
    tasks.answer_interference("T-1", "knob_set_screw/shaft", allow=True)
    out = tasks.propose(title="Press the knob on", summary="x", changes=note)
    assert out["status"] == "proposed" and out["errors"] == []
    assert {tuple(a["components"]) for a in out["allowed"]} == {("knob", "shaft"), ("knob_set_screw", "shaft")}

    tasks.interference_card(None, "knob", "shaft", why="asked again")  # a new question takes the answer back
    tasks.end_turn()
    with pytest.raises(TaskError, match="no longer allow the overlap of knob/shaft"):
        tasks.apply("T-1")
    tasks.turn_active = True
    tasks.answer_interference("T-1", "knob/shaft", allow=True)
    assert tasks.end_turn()["status"] == "proposed"
    tasks.apply("T-1")
    assert "at=(0, 0, 30)" in (demo_project / "assembly.py").read_text(encoding="utf-8")


def test_an_allowed_overlap_covers_only_its_volume():
    """A grant covers the pair's interference up to the volume the card showed (and a rebuild's noise), not more,
    and no other rule or pair."""
    from gusset.tasks import interference_allowed

    grants = {"knob/shaft": {"components": ["knob", "shaft"], "volume": 100.0}}
    hit = {"rule": "assembly.interference", "severity": "error", "components": ["shaft", "knob"]}
    assert interference_allowed({**hit, "measured": 100.5}, grants)
    assert interference_allowed({**hit, "rule": "assembly.motion_interference", "measured": 60}, grants)
    assert not interference_allowed({**hit, "measured": 120}, grants)
    assert not interference_allowed({**hit, "components": ["knob", "bracket"], "measured": 1}, grants)
    assert not interference_allowed({**hit, "rule": "assembly.floating", "measured": 1}, grants)
    assert not interference_allowed({**hit, "measured": 1}, {})

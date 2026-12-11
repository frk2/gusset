"""A build's results so far (``runner.build_project``'s ``progress``): opening a project shows the model while a slow
part still builds. The sources that were quick last time build first, and before one that was slow the app gets what
is built so far, with the assembly solved without it; a component held only through it waits too."""

from __future__ import annotations

import json
import time

from gusset.kernel import runner
from gusset.service import ProjectService

DEMO_ITEMS = ["base_plate", "bracket", "clevis", "handle", "knob", "shaft", "bearing_6000", "screw_m5x12",
              "set_screw_m3x4"]


def _slow_knob(project) -> None:
    """The knob took seconds last time (the file a build with ``progress`` keeps its times in)."""
    cache = project / ".gusset" / "cache"
    cache.mkdir(parents=True, exist_ok=True)
    (cache / runner.SECONDS_FILE).write_text(json.dumps({"part:knob": 5.0, "part:shaft": 0.2}), encoding="utf-8")


def test_a_slow_part_builds_last_after_a_snapshot_of_the_rest(kernel, demo_project):
    _slow_knob(demo_project)
    snapshots: list[dict] = []
    out = kernel.build(demo_project, known_only=True, on_progress=snapshots.append)

    # one snapshot before the slow knob; a slower machine (Windows on software OpenGL in a VM) may also send one
    # after PROGRESS_SECONDS of quick builds, each waiting for the rest and the knob
    assert 1 <= len(snapshots) <= 2 and all("knob" in s["waiting"] for s in snapshots)
    snap = snapshots[-1]
    assert snap["waiting"] == ["knob"]
    # the set screw is held only by the knob: it waits with it, not at the origin
    assert [i["name"] for i in snap["items"]] == [n for n in DEMO_ITEMS if n not in ("knob", "set_screw_m3x4")]
    places = {i["name"]: i.get("placement") for i in snap["assembly"]["instances"]}
    assert places["base_plate"] and places["shaft"] and places["screw_1"]
    assert places["knob"] is None and places["knob_set_screw"] is None
    assert snap["assembly"]["unplaced"] == ["knob_set_screw"]
    assert snap["assembly"]["cosmetics"] == []  # weld beads come with the whole build

    # the whole build: every item, in the project's order, and the assembly as without progress
    assert [i["name"] for i in out["items"]] == DEMO_ITEMS
    assert all(i["ok"] for i in out["items"])
    assert all(i.get("placement") for i in out["assembly"]["instances"])
    assert "unplaced" not in out["assembly"]
    times = json.loads((demo_project / ".gusset" / "cache" / runner.SECONDS_FILE).read_text(encoding="utf-8"))
    assert set(times) == {f"part:{n}" for n in DEMO_ITEMS[:6]} | {f"component:{n}" for n in DEMO_ITEMS[6:]}
    assert times["part:knob"] < 5.0  # this build's time


def test_a_first_build_keeps_its_times_for_the_next(kernel, demo_project):
    kernel.build(demo_project, on_progress=lambda _snap: None)
    times = json.loads((demo_project / ".gusset" / "cache" / runner.SECONDS_FILE).read_text(encoding="utf-8"))
    assert set(times) == {f"part:{n}" for n in DEMO_ITEMS[:6]} | {f"component:{n}" for n in DEMO_ITEMS[6:]}


def test_without_progress_nothing_is_reordered_or_kept(kernel, demo_project):
    _slow_knob(demo_project)
    out = kernel.build(demo_project)
    assert [i["name"] for i in out["items"]] == DEMO_ITEMS
    assert json.loads((demo_project / ".gusset" / "cache" / runner.SECONDS_FILE).read_text()) == {
        "part:knob": 5.0, "part:shaft": 0.2}


def test_the_service_shows_the_snapshot_and_keeps_only_whole_builds(kernel, demo_project):
    _slow_knob(demo_project)
    service = ProjectService(demo_project, kernel)
    events: list[dict] = []
    seen_results: list[set] = []

    def listen(event: dict) -> None:
        events.append(event)
        seen_results.append(set(service.results))

    service.listeners.append(listen)
    t0 = time.perf_counter()
    service.regen(early=True, progress=True)
    assert time.perf_counter() - t0 < 120

    partial = [e for e in events if e.get("partial")]
    assert 1 <= len(partial) <= 2 and events[0] is partial[0]  # two on a slow machine (as above)
    assert partial[-1]["partial"] == {"waiting": ["knob"], "total": len(DEMO_ITEMS)}
    assert partial[0]["changed"] == []
    assert seen_results[0] == set()  # the service's results wait for the whole build
    assert not events[-1].get("partial") and set(service.results) == set(DEMO_ITEMS)


def test_unplaced_follows_the_joints_from_the_ground():
    class Inst:
        def __init__(self, source, ground=False):
            self.source, self.ground, self.fixed = source, ground, False

    class Ref:
        def __init__(self, instance):
            self.instance = instance

    class Joint:
        def __init__(self, a, b):
            self.a, self.b = Ref(a), Ref(b)

    class Asm:
        instances = {"frame": Inst("frame", ground=True), "fork": Inst("fork"), "wheel": Inst("wheel"),
                     "tire": Inst("tire"), "valve": Inst("valve"), "loose": Inst("loose"),
                     "bolt": Inst("bolt")}
        joints = {"1": Joint("frame", "fork"), "2": Joint("fork", "wheel"), "3": Joint("wheel", "tire"),
                  "4": Joint("tire", "valve"), "5": Joint("frame", "bolt"), "6": Joint("bolt", "tire")}

    have = {"frame", "fork", "wheel", "valve", "loose", "bolt"}  # the tire still builds
    # the valve hangs on the tire alone; the loose one has no joint (placed by its own pose); the bolt is held by
    # the frame as well
    assert runner._unplaced(Asm, have) == ["valve"]
    assert runner._unplaced(Asm, have - {"frame"}) == ["bolt", "fork", "valve", "wheel"]  # no ground yet

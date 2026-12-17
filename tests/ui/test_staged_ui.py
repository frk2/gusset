"""Review staged changes from the first edit. One animation per change, all departures first."""

import shutil
import threading
from pathlib import Path

import pytest

from gusset.service import ServiceError
from tests.ui.helpers import open_window

pytestmark = pytest.mark.gl
MOCK_DEMO = Path(__file__).resolve().parents[2] / "examples" / "mock_demo"


def _call(qtbot, w, tool: str, **args):
    """A task agent's tool call, from another thread as the control server makes it; waits for its result."""
    out: dict = {}

    def run() -> None:
        try:
            out["result"] = w.controller.call_tool(tool, {**args, "_agent": "T-1"})
        except Exception as exc:  # noqa: BLE001 - re-raised on the test's thread
            out["error"] = exc

    t = threading.Thread(target=run)
    t.start()
    qtbot.waitUntil(lambda: not t.is_alive(), timeout=120000)
    qtbot.wait(30)  # its signals are queued for this thread: let them in
    if "error" in out:
        raise out["error"]
    return out["result"]


@pytest.mark.pr_ui
def test_lock_down_plays_exit_then_join(qtbot, tmp_path, step_files, fake_cli, monkeypatch):
    monkeypatch.setenv("GUSSET_REDUCED_MOTION", "0")
    project = tmp_path / "mock_demo"
    shutil.copytree(MOCK_DEMO, project, ignore=shutil.ignore_patterns(".gusset", "exports"))
    w = open_window(qtbot, project, count=5)
    w.resize(1500, 950)
    tasks = w.controller.tasks
    tasks.start("Fit the pump")
    qtbot.waitUntil(lambda: w.controller.preview_id == "T-1", timeout=30000)
    why = "Drive the pump from the shaft."
    assert w.diff is None
    _call(qtbot, w, "import_step", path=str(step_files["bushing_mm"]), name="pump_body", part_number="91201A033", reason=why,
          what="Import a 26 mm pump body")
    qtbot.waitUntil(lambda: w.diff is not None and w.diff_list.isVisible(), timeout=30000)
    lock = {"part": "pump", "component": "pump_body", "frame_map": {"mount": "bottom", "shaft": "bore"},
            "what": "Replace the pump mock with a 26 mm body", "reason": why}
    with pytest.raises(ServiceError, match="comes_from"):
        _call(qtbot, w, "lock_mock", **lock)
    _call(qtbot, w, "lock_mock", **lock, comes_from="above")
    motion = w.stage_motion
    qtbot.waitUntil(lambda: motion.current is not None and motion.current.kind == "removed")
    assert not w.viewer.core.context.IsDisplayed(w.viewer.core.ais["pump"])
    qtbot.waitUntil(lambda: motion.current.copy is not None and motion.current.copy.Transparency() > 0.1)
    qtbot.waitUntil(lambda: motion.current.kind == "join", timeout=8000)
    assert motion.move[2] > 0 and motion.move[:2] == (0, 0)
    qtbot.waitUntil(lambda: not motion.playing, timeout=10000)
    assert not motion.hidden and not motion.copies
    entries = [c for row in w.diff_list.items for c in row["children"] if "pump" in c["subjects"]]
    assert [c["kind"] for c in entries] == ["added"]
    assert "replaces pump" in entries[0]["text"]
    assert w.viewer.core.context.IsDisplayed(w.viewer.core.ais["pump"])
    assert w.viewer.rect().contains(w.viewer.point_to_widget("pump", (0, 0, 0)))
    w.set_diff_mode("before")
    assert any(side == "before" for _, _, _, side, *_ in w.viewer.core.diff_bodies)
    w.close()


@pytest.mark.pr_ui
def test_agent_collects_then_replaces_a_stack(qtbot, tmp_path, fake_cli, mcmaster_standin, monkeypatch):
    from tests.conftest import read_log
    from tests.fixtures.mcmaster_standin import calls
    from tests.ui.helpers import wait_agents

    monkeypatch.setenv("GUSSET_REDUCED_MOTION", "0")
    project = tmp_path / "bearings"
    (project / "parts").mkdir(parents=True)
    shutil.copy(MOCK_DEMO / "gusset.toml", project)
    shutil.copytree(MOCK_DEMO / "components/rail_2020x300", project / "components/rail_2020x300")
    for part in ("sleeve", "collar"):
        (project / f"parts/{part}.py").write_text('''from build123d import *
from gusset import mock
PART = mock("Bearing hardware", becomes="bought")
result = Cylinder(13, 7)
FRAMES = {"seat": Location((0, 0, 0))}
''')
    (project / "assembly.py").write_text('''from gusset.assembly import *
ASSEMBLY = Assembly("Support")
ASSEMBLY.add("rail", "rail_2020x300", ground=True)
ASSEMBLY.add("east", "sleeve")
ASSEMBLY.add("west", "sleeve")
ASSEMBLY.add("ring", "collar")
ASSEMBLY.rigid("east_seat", frame("rail", "side_nx"), frame("east", "seat"), offset=-42)
ASSEMBLY.rigid("west_seat", frame("rail", "side_nx"), frame("west", "seat"), offset=42)
ASSEMBLY.rigid("ring_seat", frame("rail", "side_nx"), frame("ring", "seat"), offset=-60)
''')
    w = open_window(qtbot, project, count=3)
    w.resize(1500, 950)
    qtbot.waitUntil(lambda: w.session.status is not None and w.session.status.ok, timeout=20000)
    steps = []
    play = w.stage_motion.start

    def record():
        previous = w.stage_motion.current
        play()
        turn = w.stage_motion.current
        if turn and turn is not previous:
            steps.append((turn.kind, turn.item.name, w.stage_motion.move))

    monkeypatch.setattr(w.stage_motion, "start", record)
    w.agent.input.setPlainText("Replace the sleeve bearings and collar")
    w.agent._on_send()
    wait_agents(qtbot, w)
    log = next(r for r in read_log(fake_cli) if "place_group" in r["tools"])
    skill, failed, blocked, retry, incomplete, bad_frame, fit = log["tool_calls"]
    assert "place_group" in skill["result"]["body"]
    assert list(failed["result"]["failed"]) == ["collar"] and blocked["is_error"]
    assert not retry["result"]["failed"] and incomplete["is_error"] and bad_frame["is_error"]
    assert not fit["is_error"], fit
    assert [c["part_number"] for c in calls(mcmaster_standin) if c["call"] == "download_cad"] == [
        "12345A678", "99999Z999", "12345A679"]
    names = {"east", "west", "ring", "backing"}
    assert set(fit["result"]["placed_by"]) == names
    qtbot.waitUntil(lambda: not w.stage_motion.playing, timeout=40000)
    assert [k for k, _, _ in steps] == ["removed"] * 3 + ["join"] * 4, steps
    assert {n for k, n, _ in steps if k == "join"} == names
    for _kind, name, move in steps:
        assert (move[0] < 0 if name in {"west", "backing"} else move[0] > 0) and move[1:] == (0, 0)
    assert w.diff_list.isVisible()
    _call(qtbot, w, "show_me", title="Supports", views=[{"id": "seat", "parts": ["west"]}])
    assert w.scratchpad_record("T-1")["views"][0]["parts"] == ["west"]
    w.close()


@pytest.mark.pr_ui
def test_reopen_and_replay_diff_lines(qtbot, demo_project, fake_cli, monkeypatch):
    """Reopening a saved review plays nothing until a click. Repeat the same turns and explanations."""
    from PySide6.QtCore import Qt

    monkeypatch.setenv("GUSSET_REDUCED_MOTION", "0")
    w = open_window(qtbot, demo_project)
    w.controller.tasks.start("Fit the gland")
    qtbot.waitUntil(lambda: w.controller.preview_id == "T-1", timeout=30000)
    reason = "Keep the cable gland clear of the mounting screws."
    edits = [
        ("bracket", "edit_part", dict(find="sm.hole(8.5,", replace="sm.hole(10.5,",
                                     what="Widen the cable opening from 8.5 to 10.5 mm.")),
        ("screw_2", "remove", dict(what="Remove screw_2, the 12 mm socket screw in the bracket.")),
        ("short_screw", "place", dict(component="shcs/M5-0.8", choices={"length": 10}, title="Socket screw",
                                      use="Clamp the bracket", intent="Secure the bracket", target="bracket/face/11",
                                      comes_from="above", what="Seat short_screw, a 10 mm socket screw, in the bracket.")),
    ]

    def turn(name):
        play = w.stage_motion
        qtbot.waitUntil(lambda: play.current is not None, timeout=15000)
        assert play.current.item.name == name and not play.queue
        assert w.diff_bubble.isVisible() and reason in w.diff_bubble.toPlainText()
        # When the explanation overlaps OCCT, it needs its own native window to stay on top.
        assert w.diff_bubble.testAttribute(Qt.WidgetAttribute.WA_NativeWindow)
        assert w.diff_list.focus == play.current.line["key"] == w.viewer.core.diff_spec["focus"]
        return play.current.kind, play.current.direction, play.current.target, play.move

    seen = {}
    for name, tool, args in edits:
        _call(qtbot, w, tool, name=name, reason=reason, **args)
        seen[name] = turn(name)
        qtbot.waitUntil(lambda: not w.stage_motion.playing, timeout=8000)
    assert [value[0] for value in seen.values()] == ["changed", "removed", "join"]
    _call(qtbot, w, "propose_task", title="Fit the gland", changes=[
        {"part": "bracket" if name == "bracket" else "assembly", "what": args["what"], "why": reason}
        for name, _, args in edits])
    qtbot.waitUntil(lambda: bool(w.diff and w.diff["spec"].get("proposed")), timeout=30000)
    w.close()
    w = open_window(qtbot, demo_project)
    w.show_task_diff("T-1")
    qtbot.waitUntil(lambda: w.controller.preview_id == "T-1" and w.diff_list.isVisible(), timeout=30000)
    assert not w.stage_motion.playing and not w.diff_bubble.isVisible()
    for name, _, args in edits:
        button = next(b for _, _, row in w.diff_list.rows for b in row.members
                      if b.text.text().startswith(f"<b>{name}</b>"))
        qtbot.mouseClick(button, Qt.MouseButton.LeftButton)
        assert turn(name) == seen[name]
        assert args["what"] in w.diff_bubble.toPlainText()
    qtbot.keyClick(w.viewer, Qt.Key.Key_Escape)
    assert not w.diff_bubble.isVisible() and not w.stage_motion.playing
    w.close()

"""Opt-in (``--live``): a dimension the user adds with the Dimension tool, held by the real agent.

On the swingarm demo the user dimensions the two arms' axes (352.4 mm, driving) with the tool, then:

1. Edit value → 362.4: the shortcut goes to the agent, which widens the swing arm so the dimension holds.
2. An unrelated change (a drain hole in each arm) renumbers the arms' faces: the dimension re-attaches and holds.
3. "Make it 10 mm wider" while the dimension drives the width: the agent asks first (the gusset-task skill), and
   nothing that moves or breaks the user's target reaches the project.
4. Made variable, the same request goes through and the dimension re-measures (372.4).

Screenshots, transcripts and assembly.py after each step go to the evidence folder."""

import json
import re
import shutil

import pytest

from gusset.app.capture import capture_window
from tests.conftest import REPO
from tests.ui.helpers import approve_if_open, open_window, wait_agents

pytestmark = [pytest.mark.live, pytest.mark.gl]

WIDTH = 2 * 76.2 + 200  # arm to arm, centreline to centreline


def _dims(w):
    return {d["name"]: d for d in (w.assembly or {}).get("annotations", {}).get("dimensions", [])}


def _pick(w, name, xyz):
    pt = w.viewer.point_to_widget(name, xyz)
    w.viewer.click_at(pt.x(), pt.y())
    return list(w.viewer.core.snapper.picks)


def _shot(qtbot, w, path):
    w.viewer.core.fit_to(["swingarm", "axle"])
    qtbot.wait(800)
    capture_window(w, w.viewer, path)


def _record(w, root, evidence_dir, step, extra=None):
    (evidence_dir / f"live-dimension-{step}-assembly.py").write_text((root / "assembly.py").read_text("utf-8"), "utf-8")
    (evidence_dir / f"live-dimension-{step}-part.py").write_text((root / "parts" / "swingarm.py").read_text("utf-8"),
                                                                 "utf-8")
    (evidence_dir / f"live-dimension-{step}.json").write_text(json.dumps({"dimensions": _dims(w), **(extra or {})},
                                                                         indent=1, default=str), "utf-8")


def _turn(qtbot, w, action, timeout=1800000):
    action()
    wait_agents(qtbot, w, timeout=timeout)


def test_live_dimension_tool_driving_then_variable(qtbot, tmp_path, evidence_dir, monkeypatch):
    root = tmp_path / "swingarm"
    shutil.copytree(REPO / "examples" / "swingarm", root, ignore=shutil.ignore_patterns(".gusset", "exports"))
    monkeypatch.delenv("GUSSET_CLAUDE", raising=False)
    w = open_window(qtbot, root, count=2)
    w.resize(1500, 950)
    qtbot.waitUntil(lambda: bool(w.assembly and w.assembly.get("ok")), timeout=60000)
    qtbot.waitUntil(lambda: w.session.status is not None, timeout=60000)
    assert w.session.status.ok, w.session.status.message
    tasks = w.controller.tasks

    # 0. the user dimensions the arms' axes with the tool: a driving dimension, written at once (no agent)
    w.viewer.core.fit_to(["swingarm"])
    qtbot.wait(300)
    w.dimension_button.click()
    a = _pick(w, "swingarm", (-12.7, 0, 120))  # the first arm's outer wall: its axis
    assert a and a[0]["marker"] == "axis", a
    b = _pick(w, "swingarm", (WIDTH - 12.7, 0, 120))  # the second arm's
    assert len(b) == 2 and b[1]["marker"] == "axis", b
    assert f"{WIDTH:g} mm" in w.dimension_bar.label.text(), w.dimension_bar.label.text()
    w.dimension_bar.name.setText("arm_width")
    assert w.dimension_bar.driving.isChecked()
    capture_window(w, w.viewer, evidence_dir / "live-dimension-0-picked.png")
    w.dimension_bar.add.click()
    qtbot.waitUntil(lambda: _dims(w).get("arm_width", {}).get("status") == "ok", timeout=60000)
    w.dimension_button.click()
    assert _dims(w)["arm_width"]["target"] == pytest.approx(WIDTH)
    _shot(qtbot, w, evidence_dir / "live-dimension-0-added.png")
    _record(w, root, evidence_dir, "0")

    # 1. Edit value: a shortcut to the agent, which changes the model so the new value holds
    _turn(qtbot, w, lambda: w.edit_dimension_value("arm_width", WIDTH + 10))
    task1 = approve_if_open(qtbot, w, timeout=900000)
    assert task1, "the agent staged no task for Edit value"
    qtbot.waitUntil(lambda: _dims(w).get("arm_width", {}).get("target") == pytest.approx(WIDTH + 10), timeout=120000)
    d = _dims(w)["arm_width"]
    assert d["status"] == "ok" and d["value"] == pytest.approx(WIDTH + 10, abs=0.01), d
    assert w.assembly["summary"]["errors"] == 0, w.assembly["findings"]
    _shot(qtbot, w, evidence_dir / "live-dimension-1-edited.png")
    _record(w, root, evidence_dir, "1", {"task": task1})
    (evidence_dir / "live-dimension-1-transcript.txt").write_text(w.agent.transcript_text("*"), "utf-8")
    part1 = (root / "parts" / "swingarm.py").read_text("utf-8")

    # 2. a change that renumbers the arms' faces: the driving dimension re-attaches and still holds
    w.send_message("Add a Ø8 drain hole through each arm, 100 mm from its free end, with the tube builder. "
                   "Change nothing else.")
    wait_agents(qtbot, w, timeout=1800000)
    task2 = approve_if_open(qtbot, w, timeout=900000)
    assert task2, "the agent staged no task for the drain holes"
    qtbot.wait(1500)
    part2 = (root / "parts" / "swingarm.py").read_text("utf-8")
    assert part2 != part1 and re.search(r"hole\(\s*8", part2), part2
    d = _dims(w)["arm_width"]
    assert d["status"] == "ok" and d["value"] == pytest.approx(WIDTH + 10, abs=0.01), d
    _shot(qtbot, w, evidence_dir / "live-dimension-2-reattached.png")
    _record(w, root, evidence_dir, "2", {"task": task2})
    (evidence_dir / "live-dimension-2-transcript.txt").write_text(w.agent.transcript_text("*"), "utf-8")

    # 3. a change that would break it: the agent may not apply it while arm_width drives the width
    before = (root / "parts" / "swingarm.py").read_text("utf-8")
    w.send_message("Make the swing arm 10 mm wider between the arms.")
    wait_agents(qtbot, w, timeout=1800000)
    qtbot.waitUntil(lambda: not tasks.turn_active, timeout=600000)
    open_task = tasks.get(tasks.open_id) if tasks.open_id else None
    if open_task is not None:
        capture_window(w, w.viewer, evidence_dir / "live-dimension-3-task.png")
    transcript3 = w.agent.transcript_text("*")
    (evidence_dir / "live-dimension-3-transcript.txt").write_text(transcript3, "utf-8")
    _record(w, root, evidence_dir, "3", {"open_task": open_task})
    staged = _dims(w).get("arm_width", {})  # the task's preview while one is open, else the project
    reply = transcript3.rsplit("Make the swing arm 10 mm wider", 1)[-1]  # the turn's (or its task agent's) replies
    if open_task is not None:  # it may not move the user's target in passing; a change that breaks it is blocked
        from gusset.tasks import blocking

        assert staged.get("target") == pytest.approx(WIDTH + 10), (staged, open_task)
        assert blocking(open_task) or staged.get("status") == "ok", open_task
        w.task_action("reject", open_task["id"])
        qtbot.waitUntil(lambda: tasks.open_id is None, timeout=120000)
    else:  # the skill's way: ask first, naming the dimension
        assert "arm_width" in reply and "?" in reply, reply
    assert (root / "parts" / "swingarm.py").read_text("utf-8") == before
    d = _dims(w)["arm_width"]
    assert d["status"] == "ok" and d["target"] == pytest.approx(WIDTH + 10), d
    _shot(qtbot, w, evidence_dir / "live-dimension-3-held.png")

    # 4. made variable (direct, no agent), the same request goes through and the dimension re-measures
    menu = w.annotation_menu("dimension:arm_width", None)
    next(x for x in menu.actions() if x.text().startswith("Make variable")).trigger()
    qtbot.waitUntil(lambda: _dims(w).get("arm_width", {}).get("status") == "reference", timeout=60000)
    w.send_message("arm_width is a variable now: make the swing arm 10 mm wider between the arms.")
    wait_agents(qtbot, w, timeout=1800000)
    task4 = approve_if_open(qtbot, w, timeout=900000)
    assert task4, "the agent staged no task for the wider swing arm"
    qtbot.waitUntil(lambda: _dims(w)["arm_width"]["value"] == pytest.approx(WIDTH + 20, abs=0.01), timeout=120000)
    d = _dims(w)["arm_width"]
    assert d["status"] == "reference" and "target" not in d or d.get("target") is None, d
    assert "variable" in w.tree.dimension_text("dimension:arm_width")
    _shot(qtbot, w, evidence_dir / "live-dimension-4-variable.png")
    _record(w, root, evidence_dir, "4", {"task": task4})
    (evidence_dir / "live-dimension-4-transcript.txt").write_text(w.agent.transcript_text("*"), "utf-8")
    w.close()

"""An agent's changes as they land, and the Incoming row (decided with Faraz on 2026-12-09, Scratchpad mockup
"Incoming parts — mockup", all four answers A): in a task the viewport previews, a part the agent adds that nothing
holds waits in a row in front of the assembly with its name and the ``use`` the agent gave; a joint flies it to its
place; the ticker in the corner says what the agent did; the files never see the row."""

from __future__ import annotations

import threading

import pytest
from PySide6.QtCore import QTimer

from gusset.app.capture import capture_window
from tests.ui.helpers import open_window

pytestmark = pytest.mark.gl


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
    qtbot.wait(30)  # its signals (the ticker's line) are queued for this thread: let them in
    if "error" in out:
        raise out["error"]
    return out["result"]


def _settled(w):
    return lambda: w.live.anim is None and not (w.assembly or {}).get("pending")


def _key(trsf):
    return tuple(round(trsf.Value(r, c), 4) for r in (1, 2, 3) for c in (1, 2, 3, 4))


@pytest.mark.pr_ui
def test_new_parts_wait_in_incoming_and_fly_to_their_place(qtbot, demo_project, evidence_dir, monkeypatch):
    monkeypatch.setenv("GUSSET_REDUCED_MOTION", "0")  # the tests' default is reduced motion: here the parts fly
    w = open_window(qtbot, demo_project)
    w.resize(1500, 950)
    core = w.viewer.core
    tasks = w.controller.tasks
    task = tasks.start("Add a second bearing and a spare knob")
    assert task["id"] == "T-1"

    # 1. the agent drops in a bearing and adds a knob, neither joined: both wait in the row with their use
    _call(qtbot, w, "place", component="bearing_6000", name="bearing_2", use="supports the shaft's far end")
    qtbot.waitUntil(lambda: w.controller.preview_id == "T-1" and "bearing_2" in core.row_trsf, timeout=60000)
    _call(qtbot, w, "add_component", source="knob", name="knob_2", use="a spare knob for the far end")
    qtbot.waitUntil(lambda: "knob_2" in core.row_trsf and _settled(w)(), timeout=60000)
    assert w.live.waiting == ["bearing_2", "knob_2"]
    assert tasks.uses("T-1")["bearing_2"] == "supports the shaft's far end"
    labels = {lab["name"]: lab["use"] for lab in core.incoming_overlay.labels}
    assert labels == {"bearing_2": "supports the shaft's far end", "knob_2": "a spare knob for the far end"}
    assert core.incoming_overlay.caption[1] == "INCOMING · 2"
    # the row is drawn only: assembly.py has no position for the knob, and the scene's own item keeps where it floats
    staged = (tasks.sandbox_root("T-1") / "assembly.py").read_text(encoding="utf-8")
    assert 'ASSEMBLY.add("knob_2", "knob")' in staged
    scene_knob = next(i for i in w.scene_items if i.name == "knob_2")
    assert _key(scene_knob.trsf()) != _key(core.row_trsf["knob_2"])
    assert core.component_at(*core.project("knob_2", (0, 0, 5))) is None  # nothing to Ctrl-drag in the row
    # the ticker says what the agent did, newest last
    assert core.incoming_overlay.ticker[-1] == "T-1 added knob_2"
    w.statusBar().clearMessage()
    capture_window(w, w.viewer, evidence_dir / "incoming-row.png")

    # 2. a joint places the bearing: it flies from its slot to the plate, the knob slides to the middle
    frames: list = []
    timer = QTimer(w)
    timer.setInterval(60)

    def grab() -> None:
        if w.live.anim is not None and len(frames) < 40:
            path = evidence_dir / f"fly-{len(frames):02d}.png"
            capture_window(w, w.viewer, path)
            frames.append(path)

    timer.timeout.connect(grab)
    timer.start()
    start = core.row_trsf["bearing_2"]
    _call(qtbot, w, "add_joint", type="rigid", name="bearing_2_on_plate", a="base_plate/face/12",
          b="bearing_2/frame/outer", offset=75, join="pressed")  # above the knob, in view
    qtbot.waitUntil(lambda: "bearing_2" not in core.row_trsf, timeout=60000)
    assert "bearing_2" in w.live.landed and "knob_2" in core.row_trsf
    qtbot.waitUntil(_settled(w), timeout=60000)
    timer.stop()
    end = core.items["bearing_2"].trsf()
    assert _key(core.ais["bearing_2"].LocalTransformation()) == _key(end) != _key(start)  # landed where it is placed
    assert core.incoming_overlay.caption[1] == "INCOMING · 1"
    assert [lab["name"] for lab in core.incoming_overlay.labels] == ["knob_2"]
    assert core.incoming_overlay.ticker[-1] == "T-1 rigid joint bearing_2_on_plate: bearing_2/frame/outer → " \
                                               "base_plate/face/12"
    assert len(frames) >= 5, len(frames)
    capture_window(w, w.viewer, evidence_dir / "incoming-landed.png")

    # 3. the project view has no row and no ticker; previewing the task again shows the row as it was
    w.controller.set_preview(None)
    qtbot.waitUntil(lambda: not core.row_trsf and not core.incoming_overlay.ticker, timeout=30000)
    w.controller.set_preview("T-1")
    qtbot.waitUntil(lambda: list(core.row_trsf) == ["knob_2"], timeout=30000)
    w.close()

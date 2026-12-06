"""Mock parts in the app: the tree and process panel show a mock as undecided, the selection bar's Mock…
asks what goes at the selected attach point and the agent adds a mock there (one step), and Lock down…
asks the agent to replace a mock with a bought component (a shortcut task), its attach points mapped to the
component's frames."""

import shutil

import pytest
from PySide6.QtWidgets import QDialog

from gusset.app.agent_session import AgentSession
from gusset.app.capture import capture_window
from gusset.app.mock_dialog import LockDownDialog, MockDialog
from tests.conftest import REPO, read_log
from tests.ui.helpers import chat_text, open_window, review_buttons, wait_agents
from tests.ui.test_catalog_ui import face_ref

pytestmark = pytest.mark.gl

MOCK_DEMO = REPO / "examples" / "mock_demo"


@pytest.mark.pr_ui
def test_mock_dialog_builds_the_request_without_starting_the_agent(qtbot):
    refs = [{"id": "plate/face/1"}, {"id": "plate/face/2"}]
    dialog = MockDialog(refs, ["plate top", "plate edge"], "  Pump  ")
    qtbot.addWidget(dialog)
    assert dialog.refs == refs and dialog.values() == {"what": "Pump", "becomes": "bought", "mass": None}
    assert not dialog.process.isEnabled()
    dialog.buttons["made"].click()
    assert dialog.process.isEnabled()
    dialog.process.setCurrentIndex(dialog.process.findData("machined"))
    dialog.mass.setValue(0.35)
    assert dialog.values() == {"what": "Pump", "becomes": "machined", "mass": 0.35}
    assert "Mass about 0.35 kg." in dialog.message() and "2 selected item(s)" in dialog.message()
    with qtbot.waitSignal(dialog.accepted):
        dialog.ask.click()


@pytest.fixture
def project(tmp_path):
    dest = tmp_path / "mock_demo"
    shutil.copytree(MOCK_DEMO, dest, ignore=shutil.ignore_patterns(".gusset", "exports"))
    return dest


def _ready(w):
    return bool(w.assembly and w.assembly.get("ok")) and w.session.status is not None and w.session.status.ok


def test_mock_in_tree_and_panel(qtbot, project, fake_cli, evidence_dir):
    w = open_window(qtbot, project, count=5)
    qtbot.waitUntil(lambda: _ready(w), timeout=60000)
    assert "MOCK" in w.tree.instance_text("pump") and "undecided · becomes bought" in w.tree.instance_text("pump")
    assert "1 mock" in w.tree.parts_root.text(0)
    w.tree.setCurrentItem(w.tree.instance_rows["pump"])
    head = w.process_panel.header.text()
    assert "Undecided ▾" in head and 'href="mock:lock"' in head and "Lock down…" in head
    assert "attach points: mount, shaft" in head and "0.35 kg" in head and "Gear pump" in head
    text = w.process_panel.toPlainText()
    assert "mock.undecided" in text and "rules pass" not in text  # no process rules for a mock
    # its own look: see-through
    assert w.viewer.core.ais["pump"].Transparency() == pytest.approx(0.3)
    w.viewer.clear_selection()  # the selection colour would hide its look
    w.viewer.core.fit_to(["pump", "coupler", "motor_bracket"])
    capture_window(w, w.viewer, evidence_dir / "ui-mock-pump.png")
    # Ask agent to revise: the agent's input, ready to type
    with qtbot.waitSignal(w.process_panel.mockReviseRequested, timeout=2000):
        w.process_panel._on_link("mock:revise")
    assert w.agent.input.toPlainText() == "Revise the mock pump: "


def test_mock_button_asks_the_agent(qtbot, project, fake_cli, evidence_dir, monkeypatch):
    w = open_window(qtbot, project, count=5)
    qtbot.waitUntil(lambda: _ready(w), timeout=60000)
    end = face_ref(w, "rail", "plane", normal=[0.0, 0.0, 1.0])  # the rail's free end
    w.controller.set_selection([end])
    bar = w.selection_bar
    assert bar.isVisible() and bar.mock.isEnabled() and not bar.bridge.isEnabled()
    assert "Mock…" in bar.text()
    w.viewer.core.fit_to(["rail", "pump"])
    capture_window(w, w.viewer, evidence_dir / "ui-mock-selection.png")

    def fill(dialog):
        assert dialog.refs == [end] and dialog.buttons["bought"].isChecked() and not dialog.process.isEnabled()
        dialog.what.setPlainText("Distance sensor watching the pump, about 20 x 12 x 10 mm")
        dialog.mass.setValue(0.01)
        dialog.resize(560, dialog.sizeHint().height())
        dialog.show()
        qtbot.wait(50)
        dialog.grab().save(str(evidence_dir / "ui-mock-dialog.png"))
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(MockDialog, "exec", fill)
    bar.mock.click()
    wait_agents(qtbot, w, 300000)
    qtbot.waitUntil(lambda: "sensor" in w.items and any(i["name"] == "sensor" for i in w.assembly["instances"]),
                    timeout=60000)
    log = read_log(fake_cli)[-1]
    assert log["prompt"].startswith("Mock: Distance sensor watching the pump") and "<gusset-selection>" in log["prompt"]
    assert "about 20 x 12 x 10 mm. Becomes: a bought part. Mass about 0.01 kg." in log["prompt"]
    assert [c["tool"] for c in log["tool_calls"]] == ["get_selection", "new_mock"]
    assert not any(c["is_error"] for c in log["tool_calls"]), log["tool_calls"]
    assert w.items["sensor"]["provenance"]["kind"] == "mock"
    assert w.assembly["summary"]["errors"] == 0, w.assembly["findings"]
    assert "2 mock" in w.tree.parts_root.text(0)
    assert w.controller.service.history_summary()["steps"][0]["title"] == "new mock sensor"
    w.viewer.clear_selection()
    w.viewer.core.fit_to(["rail", "sensor", "pump"])
    capture_window(w, w.viewer, evidence_dir / "ui-mock-added.png")


def test_lock_down_to_a_bought_component(qtbot, project, fake_cli, evidence_dir, monkeypatch):
    w = open_window(qtbot, project, count=5)
    qtbot.waitUntil(lambda: _ready(w), timeout=60000)
    service = w.controller.service
    # the chosen pump arrives as a STEP (here: the mock's own shape), with frames named its own way
    service.export("pump", "step")
    service.import_step("exports/pump.step", name="gear_pump", vendor="own", description="Gear pump (vendor STEP)")
    service.component_frames("gear_pump", frames={
        "feet": {"origin": [0, 0, 0], "z": [0, 0, -1], "x": [1, 0, 0], "kind": "plane"},
        "drive": {"origin": [-31.5, 0, 30], "z": [-1, 0, 0], "kind": "axis"}})
    qtbot.waitUntil(lambda: "gear_pump" in w.items, timeout=60000)
    w.tree.setCurrentItem(w.tree.instance_rows["pump"])
    seen = {}

    def choose(dialog):
        names = [dialog.table.item(r, 0).text() for r in range(dialog.table.rowCount())]
        assert "gear_pump" in names and "rail_2020x300" in names
        assert dialog.to_bought.isChecked() and not dialog.go.isEnabled()  # nothing chosen yet
        dialog.select("gear_pump")
        assert dialog.table.item(names.index("gear_pump"), 2).text() == "same size"
        dialog.map["mount"].setCurrentIndex(dialog.map["mount"].findData("feet"))
        dialog.map["shaft"].setCurrentIndex(dialog.map["shaft"].findData("drive"))
        assert dialog.go.isEnabled()
        dialog.show()
        qtbot.wait(50)
        dialog.grab().save(str(evidence_dir / "ui-mock-lock-down.png"))
        seen["made"] = dialog.made_box.isHidden()
        dialog._accept()
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(LockDownDialog, "exec", choose)
    with qtbot.waitSignal(w.process_panel.mockLockRequested, timeout=2000):
        w.process_panel._on_link("mock:lock")
    assert seen["made"]
    # a shortcut: the agent calls lock_mock with the dialog's choices in a task; approving it applies it
    # a shortcut: the agent calls lock_mock with the dialog's choices in a task. A real pump's rigid joint on the
    # rail must say how it is held (the mock's did not have to); that is the user's decision, so the agent asks
    # with a blocked card, and the change cannot be approved until it is fixed
    tasks = w.controller.tasks
    qtbot.waitUntil(lambda: not tasks.turn_active and tasks.open_id is not None
                    and tasks.get(tasks.open_id)["status"] == "blocked", timeout=120000)
    log = read_log(fake_cli)[-1]
    assert log["prompt"].startswith("Lock down the mock pump to gear_pump")
    call = log["tool_calls"][0]
    assert call["tool"] == "lock_mock" and not call["is_error"], call
    assert call["result"]["component"] == "gear_pump" and call["result"]["size"]["pump"]["difference"] == [0, 0, 0]
    assert log["tool_calls"][-1]["tool"] == "propose_task" and not log["tool_calls"][-1]["is_error"]
    assert "See the blocked card." in w.agent.transcript_text("*")
    task = tasks.get(tasks.open_id)
    assert [(e["part"], e["rule"]) for e in task["revisions"][-1]["errors"]] == [("assembly", "assembly.rigid_join")]
    qtbot.waitUntil(lambda: "Cannot be approved yet" in chat_text(w) and "reject" in review_buttons(w.agent), timeout=10000)
    assert "approve" not in review_buttons(w.agent)
    # the preview shows the staged project: a real pump, its joint not held
    qtbot.waitUntil(lambda: "pump" not in w.items, timeout=60000)
    inst = next(i for i in w.assembly["instances"] if i["name"] == "pump")
    assert inst["source"] == "gear_pump" and inst["tag"] == "BOUGHT"
    assert "mock" not in w.tree.parts_root.text(0)
    assert "NOT HELD" in w.tree.joint_text("pump_on_rail")
    w.viewer.core.fit_to(["pump", "coupler", "motor_bracket"])
    capture_window(w, w.viewer, evidence_dir / "ui-mock-locked.png")
    # nothing reached the project; rejecting the task brings the mock back
    assert (project / "parts" / "pump.py").exists()
    w.task_action("reject", task["id"])
    qtbot.waitUntil(lambda: tasks.get(task["id"])["status"] == "rejected", timeout=60000)
    qtbot.waitUntil(lambda: "pump" in w.items and (w.items["pump"].get("provenance") or {}).get("kind") == "mock",
                    timeout=60000)


def test_lock_down_to_a_made_part_asks_the_agent(qtbot, project, fake_cli, monkeypatch):
    w = open_window(qtbot, project, count=5)
    qtbot.waitUntil(lambda: _ready(w), timeout=60000)
    sent = []
    # the shortcut goes straight to a task agent (its own session), not the main agent
    monkeypatch.setattr(AgentSession, "send", lambda self, text: sent.append(text) or True)

    def made(dialog):
        dialog.to_made.setChecked(True)
        assert dialog.go.text() == "Ask agent to make it" and dialog.bought_box.isHidden()
        dialog.process.setCurrentIndex(dialog.process.findData("machined"))
        dialog._accept()
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(LockDownDialog, "exec", made)
    w.show_lock_down("pump")
    assert len(sent) == 1 and sent[0].startswith("Lock down the mock pump as a made machined part")
    assert "compare_makers" in sent[0] and "FRAMES (mount, shaft)" in sent[0]

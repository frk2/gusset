"""The user's Gusset skills in the UI: asking the agent for one opens a task whose card shows the skill's
instructions (nothing saved yet); Approve saves it for every project; Settings → Skills lists the user's skills
above Gusset's built-in ones, shows each one's text, flags a folder a built-in skill's name keeps from loading,
opens the folder and removes one."""

from pathlib import Path

import pytest
from PySide6.QtGui import QColor

from gusset import skills
from gusset.app.capture import capture_window
from gusset.app.theme import WARN
from tests.conftest import read_log
from tests.ui.helpers import approve_task, open_window, send_text

pytestmark = pytest.mark.gl
DESC = "Use when you design a machined part's outside edges: chamfer them 0.5 mm unless told otherwise."


@pytest.mark.pr_ui
def test_skill_settings_lists_flags_and_removes(qtbot, evidence_dir):
    from gusset.app.skills_dialog import SkillSettingsDialog

    skills.save("deburr-edges", DESC, "# Deburred edges\n\n- Chamfer every outside edge 0.5 mm x 45°.")
    skills.save("shop-fasteners", "Use when you pick screws: prefer the M5 socket caps in my bin.",
                "# Shop fasteners\n\n- Prefer M5 socket head cap screws.")
    clash = skills.user_dir() / "gusset-task"  # made by hand: the built-in skill's name
    clash.mkdir(parents=True)
    (clash / "SKILL.md").write_text("---\nname: gusset-task\ndescription: my way\n---\n\nPropose twice.",
                                    encoding="utf-8")
    opened = []
    dialog = SkillSettingsDialog(None, open_url=opened.append)
    qtbot.addWidget(dialog)
    dialog.show()
    rows = [dialog.tree.topLevelItem(i) for i in range(dialog.tree.topLevelItemCount())]
    texts = [(r.text(0), r.text(1)) for r in rows]
    assert texts[0][0].startswith("Yours — ") and ("Built-in — read-only", "") in texts
    mine = [t[0] for t in texts[1:texts.index(("Built-in — read-only", ""))]]
    assert mine == ["deburr-edges", "gusset-task", "shop-fasteners"]
    built = [t[0] for t in texts[texts.index(("Built-in — read-only", "")) + 1:]]
    assert {"gusset-task", "gusset-scratchpad", "gusset-casting"} <= set(built)
    flagged = rows[2]
    assert flagged.text(1).startswith("⚠ Not loaded: the built-in skill gusset-task takes precedence")
    assert flagged.foreground(0).color() == QColor(WARN)
    assert dialog.select("deburr-edges", builtin=False)
    assert "user:deburr-edges" in dialog.text.toPlainText() and "Chamfer every outside edge" in dialog.text.toPlainText()
    assert dialog.remove.isEnabled() and dialog.remove.text() == "Remove deburr-edges"
    dialog.resize(900, 560)
    qtbot.wait(50)
    dialog.grab().save(str(evidence_dir / "ui-skill-settings.png"))
    assert dialog.select("gusset-task", builtin=True)
    assert "gusset:gusset-task" in dialog.text.toPlainText() and not dialog.remove.isEnabled()
    assert dialog.select("gusset-task", builtin=False)
    dialog.grab().save(str(evidence_dir / "ui-skill-settings-clash.png"))
    dialog.folder.click()
    assert [Path(u.toLocalFile()) for u in opened] == [skills.user_dir()]  # Qt gives "/" on Windows too
    assert dialog.select("shop-fasteners") and dialog.remove_selected(confirm=False)
    assert [s["name"] for s in skills.user_skills()] == ["deburr-edges", "gusset-task"]
    assert dialog.tree.topLevelItemCount() == len(rows) - 1


@pytest.mark.pr_ui
def test_asking_for_a_skill_is_a_task_saved_on_approve(qtbot, demo_project, fake_cli, evidence_dir):
    w = open_window(qtbot, demo_project)
    qtbot.waitUntil(lambda: w.session.status is not None and w.session.status.ok, timeout=20000)
    w.resize(1500, 950)
    send_text(qtbot, w, "Make a skill: deburr-edges: Chamfer every outside edge of a machined part 0.5 mm.")
    tasks = w.controller.tasks
    qtbot.waitUntil(lambda: not tasks.turn_active and tasks.open_id is not None
                    and tasks.get(tasks.open_id)["status"] == "proposed", timeout=120000)
    log = read_log(fake_cli)[-1]
    assert [c["tool"] for c in log["tool_calls"]] == ["skill_save", "propose_task"]
    rev = tasks.get(tasks.open_id)["revisions"][-1]
    assert rev["files"] == [] and rev["skills"][0]["action"] == "add"
    assert skills.find("deburr-edges") is None  # nothing saved before Approve
    w.open_conversation(tasks.open_id)
    qtbot.waitUntil(lambda: "Add skill: deburr-edges" in w.agent.transcript.toPlainText(), timeout=10000)
    card = w.agent.transcript.toPlainText()
    assert "user:deburr-edges" in card and "Chamfer every outside edge" in card
    assert "Gusset's built-in skills take precedence" in card
    capture_window(w, w.viewer, evidence_dir / "ui-skill-task.png")
    applied = approve_task(qtbot, w, timeout=120000)
    assert applied["step"] is None  # the user's, not the project's: nothing to undo
    assert skills.find("deburr-edges")["loaded"]
    assert "your skills changed" in w.statusBar().currentMessage()
    # asking again changes it: the card shows the lines out and in; the new task's agent loads the saved skill
    qtbot.waitUntil(lambda: w.agent.current == "", timeout=10000)
    send_text(qtbot, w, "Make a skill: deburr-edges: Chamfer every outside edge of a machined part 0.3 mm.")
    qtbot.waitUntil(lambda: not tasks.turn_active and tasks.open_id is not None
                    and tasks.get(tasks.open_id)["status"] == "proposed", timeout=120000)
    argv = read_log(fake_cli)[-1]["argv"]
    folder = Path(argv[argv.index("--plugin-dir") + 1])  # one folder: Gusset's plugin and the user's
    assert argv.count("--plugin-dir") == 1 and folder == skills.agent_plugin_dir()
    assert (folder / "user" / "skills" / "deburr-edges" / "SKILL.md").is_file()
    assert (folder / "gusset" / "skills" / "gusset-task" / "SKILL.md").is_file()
    (change,) = tasks.get(tasks.open_id)["revisions"][-1]["skills"]
    assert change["action"] == "change" and any(x.startswith("+") and "0.3 mm" in x for x in change["diff"])
    w.open_conversation(tasks.open_id)
    qtbot.waitUntil(lambda: "Change skill: deburr-edges" in w.agent.transcript.toPlainText(), timeout=10000)
    assert "replaces your skill for every project" in w.agent.transcript.toPlainText()
    capture_window(w, w.viewer, evidence_dir / "ui-skill-task-change.png")
    from gusset.app.skills_dialog import SkillSettingsDialog

    dialog = SkillSettingsDialog(w)  # as Settings → Skills… opens it, in the app's theme
    qtbot.addWidget(dialog)
    dialog.show()
    assert dialog.select("deburr-edges", builtin=False) and "0.5 mm" in dialog.text.toPlainText()
    dialog.resize(900, 560)
    qtbot.wait(50)
    dialog.grab().save(str(evidence_dir / "ui-skill-settings-app.png"))
    dialog.close()
    assert w.act_skill_settings.text() == "Skills…"

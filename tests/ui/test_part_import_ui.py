"""The one STEP import action asks Bought/Made, then sends Made to a task agent, whose part cards and ready card
show what each part needs."""

from __future__ import annotations

import json
import math

import pytest
from PySide6.QtCore import QRect, Qt, QTimer
from PySide6.QtWidgets import QDialogButtonBox, QFileDialog, QPushButton, QToolBar

from gusset.app.capture import capture_window
from gusset.app.components_panel import ImportDialog
from gusset.tasks import TaskError
from tests.conftest import read_log
from tests.ui.helpers import approve_task, chat_text, open_window, review_buttons, run_agent

pytestmark = pytest.mark.gl


def change_extent(png) -> float:
    """How much of an option card's picture its change spans: the share of the picture's width or height that the
    diff's green (added) and red (removed) pixels cover, whichever is larger."""
    from PySide6.QtGui import QImage

    img = QImage(str(png))
    xs, ys = [], []
    for y in range(0, img.height(), 2):
        for x in range(0, img.width(), 2):
            c = img.pixelColor(x, y)
            r, g, b = c.red(), c.green(), c.blue()
            if (g > r + 30 and g > b + 30) or (r > g + 40 and r > b + 30):
                xs.append(x)
                ys.append(y)
    return max((max(xs) - min(xs)) / img.width(), (max(ys) - min(ys)) / img.height()) if xs else 0.0


def card_button(qtbot, w, text):
    """A button on a card in the conversation the Agent panel shows (the cards get their buttons on the render
    after the turn ends)."""
    def find():
        return next((b for b in w.agent.transcript.findChildren(QPushButton, "taskReviewButton")
                     if not b.isHidden() and b.text() == text), None)

    qtbot.waitUntil(lambda: find() is not None, timeout=5000)
    return find()


@pytest.mark.pr_ui
def test_consecutive_part_proposals(qtbot, plate_project, fake_cli, tmp_path, evidence_dir):
    """Three distinct part cards in the same real conversation, each with a localized geometry change."""
    from build123d import Box

    from gusset.app.theme import ACCENT_TINT, BORDER, NOTICE_BORDER
    from tests.fixtures.step_fixtures import _write

    w = open_window(qtbot, plate_project, count=1)
    try:
        w.resize(1600, 1850)
        w.resizeDocks([w.agent_dock], [560], Qt.Orientation.Horizontal)
        c, tasks = w.controller, w.controller.tasks
        tid = tasks.start("Review the panel clearances", "Check the proposed changes for each panel")["id"]
        qtbot.waitUntil(lambda: c.preview_id == tid, timeout=30000)

        parts = [
            ("front_cover", "Add cable clearance", -20, 10, 5),
            ("rear_cover", "Add fastener clearance", 16, -7, 3),
            ("side_panel", "Add connector clearance", -10, -12, 7),
        ]
        for name, label, x, y, radius in parts:
            source = _write(Box(85, 60, 2.03), tmp_path / f"{name}.step")
            c.call_tool("import_step_parts", {"path": str(source), "_agent": tid, "parts": [
                {"solid": 1, "name": name, "process": "sheet_metal", "material": "5052-H32", "maker": "oshcut"},
            ]})
            code = tasks.sandbox(tid).read_part(name)["source"]
            code = ("from build123d import Cylinder, Pos\n" + code).replace(
                f'PART.imported("{name}.step")',
                f'PART.imported("{name}.step", modify=lambda solid: solid - Pos({x}, {y}, 0) * Cylinder({radius}, 5))',
            )
            c.call_tool("show_part_options", {"part": name, "_agent": tid, "problem": "The mating assembly needs an opening.",
                                             "options": [{"label": label, "why": "Clear the mating hardware.",
                                                          "code": code}]})
            option, = tasks.get(tid)["cards"]["parts"][name]["options"]
            assert change_extent(tasks.task_dir(tid) / "cards" / option["images"]["zoom-1"]) >= 0.5

        browser = w.agent.transcript
        qtbot.waitUntil(lambda: all(label in chat_text(w) for _, label, *_ in parts), timeout=10000)
        browser.verticalScrollBar().setValue(0)
        doc = browser.document()
        header, *cards = doc.rootFrame().childFrames()
        assert len(cards) == len(parts)
        rect = doc.documentLayout().frameBoundingRect
        for card in cards:
            assert rect(card).width() < rect(header).width() - 24
            assert card.frameFormat().bottomMargin() >= 8
            title = card.cellAt(0, 0).format().toTableCellFormat()
            body = card.cellAt(1, 0).format().toTableCellFormat()
            assert title.background().color().name() == ACCENT_TINT
            assert title.topBorder() >= 3 and title.topBorderBrush().color().name() == NOTICE_BORDER
            assert body.rightBorder() == body.bottomBorder() > title.topBorder()
            assert body.bottomBorderBrush().color().name() == BORDER
        height = min(browser.viewport().height(), math.ceil(doc.size().height()))
        assert browser.viewport().grab(QRect(0, 0, browser.viewport().width(), height)).save(
            str(evidence_dir / "ui-consecutive-part-proposals.png"))
    finally:
        w.close()


@pytest.mark.pr_ui
@pytest.mark.parametrize("width", [280, 560])
def test_part_proposal_thumbnails_fit_the_chat(qtbot, tmp_path, width):
    from PySide6.QtGui import QImage

    from gusset.app.task_buttons import TaskReviewBrowser
    from gusset.app.task_report import part_card_html

    cards = tmp_path / "cards"
    cards.mkdir()
    photo = QImage(720, 420, QImage.Format.Format_RGB32)
    photo.fill(Qt.GlobalColor.gray)
    images = [{f"zoom-{i}": f"close-up-{i}.png" for i in range(1, 4)},
              {"before": "before.png", "after": "after.png"}, {"after": "unchanged.png"}]
    for pictures in images:
        for filename in pictures.values():
            assert photo.save(str(cards / filename))
    browser = TaskReviewBrowser()
    qtbot.addWidget(browser)
    browser.resize(width, 740)
    browser.show()
    options = [{"label": label, "ok": True, "dfm": {}, "diff": {"after": True}, "images": pictures}
               for label, pictures in zip(("Several changes", "Saved before and after", "Same shape"), images, strict=True)]
    browser.set_report_html(part_card_html({"id": "T-1", "status": "open"}, {"part": "cover", "options": options},
                                          tmp_path, browser.viewport().width() - 24, buttons=browser.review_buttons))
    assert browser.document().size().width() <= browser.viewport().width()
    anchors = []
    block = browser.document().begin()
    while block.isValid():
        for fragment in block:
            fmt = fragment.fragment().charFormat()
            if fmt.isImageFormat() and fmt.isAnchor():
                if fmt.toImageFormat().name().startswith("data:"):  # the option's Show me pill
                    continue
                assert 95 <= fmt.toImageFormat().width() <= 160
                anchors.append(fmt.anchorHref())
        block = block.next()
    assert anchors == ["task:optdiff:T-1/cover/0"] * 3 + ["task:optdiff:T-1/cover/1"] * 2 + ["task:optdiff:T-1/cover/2"]
    assert "same shape as drawn" in browser.toPlainText()
    browser.close()


@pytest.mark.pr_ui
def test_task_agent_previews_an_unsubmitted_edit_to_an_import(qtbot, plate_project, fake_cli, tmp_path, evidence_dir):
    from build123d import Box

    from tests.fixtures.step_fixtures import _write

    source = _write(Box(45, 35, 2.03), tmp_path / "cover.step")
    original = source.read_bytes()
    w = open_window(qtbot, plate_project, count=1)
    w.resize(1600, 1030)
    w.resizeDocks([w.agent_dock], [560], Qt.Orientation.Horizontal)
    c, tasks = w.controller, w.controller.tasks
    tid = tasks.start("Import and modify the cover", "Import the cover")["id"]
    qtbot.waitUntil(lambda: c.preview_id == tid, timeout=30000)

    def call(tool, **args):
        return c.call_tool(tool, dict(args, _agent=tid))

    call("import_step_parts", path=str(source), parts=[{"solid": 1, "name": "cover", "process": "sheet_metal",
                                                        "material": "5052-H32", "maker": "oshcut"}])
    sb = tasks.sandbox(tid)
    original_code = sb.read_part("cover")["source"]
    old_volume = sb.results["cover"]["metrics"]["volume"]
    assert sb.results["cover"]["dfm_summary"]["errors"] == 0
    # This arbitrary edit builds but makes the part no longer uniform sheet. No option was clicked.
    code = ("from build123d import Box, Pos\n" + original_code).replace(
        'PART.imported("cover.step")',
        'PART.imported("cover.step", modify=lambda solid: solid + Pos(0, 0, 1) * Box(8, 8, 3))')
    result = call("edit_part", name="cover", code=code)["part"]
    assert result["ok"] and result["dfm"]["errors"] > 0
    assert result["metrics"]["volume"] > old_volume
    assert (sb.root / "parts" / "cover.step").read_bytes() == original
    diff = call("part_diff", part="cover")
    assert diff["from"] == "original import"
    assert diff["added_mm3"] == pytest.approx(result["metrics"]["volume"] - old_volume)

    hole = ("from build123d import Cylinder, Pos\n" + original_code).replace(
        'PART.imported("cover.step")',
        'PART.imported("cover.step", modify=lambda solid: solid - Pos(-8, 4, 0) * Cylinder(4, 5))')
    opts = [
        {"label": "Add boss", "what": "Add an 8 mm square boss", "why": "Locate a mating part"},
        {"label": "Cut a hole", "what": "Cut an 8 mm hole", "why": "Clear the mating part's screw",
         "code": hole},
        {"label": "Make with RMFG", "what": "Change the maker, keep the shape", "why": "Same sheet gauge",
         "code": original_code.replace('by="oshcut"', 'by="rmfg"')},
        {"label": "Keep as drawn", "what": "No change to the part", "why": "It is already a valid flat sheet",
         "code": original_code},
    ]
    edit, cut, alternate, as_drawn = call("show_part_options", part="cover", options=opts)["options"]
    assert edit["staged"] and edit["changes"] and edit["dfm"]["errors"] > 0
    assert cut["builds"] and not cut["staged"] and cut["changes"] == ["new hole Ø8"]
    assert all(o["builds"] and not o["staged"] and not o["changes"] and not o["dfm"]["errors"]
               for o in (alternate, as_drawn))
    # Each option's card shows one picture: the part with its change in colour (green added, red removed), zoomed
    # so the change spans at least half of it; an option with the same shape shows the part as it is.
    card = tasks.get(tid)["cards"]["parts"]["cover"]
    cards = tasks.task_dir(tid) / "cards"
    assert [set(o["images"]) for o in card["options"]] == [{"zoom-1"}, {"zoom-1"}, {"after"}, {"after"}]
    for o in card["options"][:2]:
        assert change_extent(cards / o["images"]["zoom-1"]) >= 0.5, o["label"]
    qtbot.waitUntil(lambda: "zoomed onto the change" in chat_text(w), timeout=10000)
    for label, shot in (("A · Add boss", "ui-option-card-addition.png"), ("B · Cut a hole", "ui-option-card-removal.png")):
        assert w.agent.transcript.find(label)
        w.agent.transcript.ensureCursorVisible()
        cursor = w.agent.transcript.textCursor()
        cursor.clearSelection()
        w.agent.transcript.setTextCursor(cursor)
        capture_window(w, w.viewer, evidence_dir / shot)
    other = tasks.start("Other task", "Other work")["id"]
    qtbot.waitUntil(lambda: c.preview_id == other and "cover" not in w.items, timeout=30000)
    w.card_action("optdiff", f"{tid}/cover/0")
    assert w.diff["spec"]["before"] and not w.diff["spec"].get("additions_only")
    assert call("preview_staged")["task"] == tid
    assert w.diff is None and c.preview_id == tid and "cover" in w.viewer.core.items
    qtbot.waitUntil(lambda: all(label in chat_text(w) for label in ("Add boss", "Cut a hole", "Make with RMFG",
                                                                  "Keep as drawn")),
                    timeout=10000)
    assert w.items["cover"]["metrics"]["volume"] == result["metrics"]["volume"]
    assert not tasks.get(tid)["revisions"] and not (plate_project / "parts" / "cover.py").exists()

    call("propose_task", title="Import and modify the cover",
         changes=[{"part": "cover", "what": "Add an 8 mm square boss", "why": "Locate a mating part"}])
    assert tasks.get(tid)["status"] == "blocked"
    with pytest.raises(TaskError, match="error"):
        tasks.apply(tid)
    w.close()


@pytest.mark.pr_ui
def test_step_import_choices_and_agent_availability(qtbot):
    dialog = ImportDialog("cover.step", agent_reason="The agent is working.")
    qtbot.addWidget(dialog)
    done = dialog.buttons.button(QDialogButtonBox.StandardButton.Ok)
    assert not dialog.kind_bought.isChecked() and not dialog.made and not done.isEnabled()
    dialog.kind_made.click()
    assert dialog.made and done.text() == "Send to agent" and not done.isEnabled()
    assert dialog.error.text() == "The agent is working."
    dialog.kind_bought.click()
    assert done.isEnabled() and dialog.bought_box.isVisibleTo(dialog)
    assert not dialog.made_box.isVisibleTo(dialog)
    assert dialog.values()["path"] == "cover.step"

    vendor = ImportDialog("12345A678_Flanged Bushing.STEP", agent_available=True)
    qtbot.addWidget(vendor)
    assert vendor.kind_bought.isChecked() and not vendor.kind_made.isEnabled()
    assert vendor.values()["vendor"] == "mcmaster"


@pytest.mark.pr_ui
def test_import_made_step_routes_into_review(qtbot, plate_project, my_library, step_files, fake_cli, evidence_dir,
                                            monkeypatch):
    w = open_window(qtbot, plate_project, count=1)
    w.resize(1600, 1030)
    w.resizeDocks([w.agent_dock], [560], Qt.Orientation.Horizontal)
    qtbot.waitUntil(lambda: w.shortcut_ready()[0] and bool(w.assembly) and w.assembly.get("ok"), timeout=60000)
    # Import STEP is a main toolbar button (there is no Insert menu); its file picker opens in the project's root
    assert "&Insert" not in [a.text() for a in w.menuBar().actions()]
    bar = w.findChild(QToolBar, "mainToolbar")
    assert w.act_import_step in bar.actions()
    button = bar.widgetForAction(w.act_import_step)
    assert button.objectName() == "import_step_button" and button.text() == "Import STEP"
    source = step_files["made_assembly"]
    opened_in = []
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *a: opened_in.append(a[2]) or (str(source), ""))
    original_assembly = (plate_project / "assembly.py").read_bytes()

    def choose_made():
        dialog = w.import_dialog
        try:
            assert not dialog.made and not dialog.kind_bought.isChecked()
            capture_window(dialog, None, evidence_dir / "ui-step-import-choice.png")
            dialog.kind_made.click()
            assert dialog.made_box.isVisible() and not dialog.bought_box.isVisible()
            assert dialog.values() == {"kind": "made", "path": str(source), "rebuild": False}
            capture_window(dialog, None, evidence_dir / "ui-step-import-made.png")
            dialog.buttons.button(QDialogButtonBox.StandardButton.Ok).click()
        finally:
            if dialog.isVisible():
                dialog.reject()

    QTimer.singleShot(0, choose_made)
    button.click()
    assert opened_in == [str(plate_project)]

    tasks = w.controller.tasks
    qtbot.waitUntil(lambda: not tasks.turn_active and w.agents_idle(), timeout=60000)
    assert tasks.open_id is not None, w.agent.transcript_text("*")
    task = tasks.get(tasks.open_id)
    assert task["status"] == "proposed"
    assert task["title"] == "Import plate_and_pin.step as made parts"
    assert (plate_project / "assembly.py").read_bytes() == original_assembly
    assert not (plate_project / "parts" / "cut_plate.step").exists()
    assert (tasks.sandbox_root(task["id"]) / "parts" / "cut_plate.step").is_file()
    assert (tasks.sandbox_root(task["id"]) / "parts" / "pivot_pin.step").is_file()
    names = {"cut_plate", "pivot_pin"}
    # the import went straight to a task agent (no main agent turn), whose conversation shows
    agent = read_log(fake_cli)[-1]["agent"]  # a spare task agent took the task: its calls go to the task
    assert w.agent.current == task["id"] and w.controller.agent_alias.get(agent, agent) == task["id"]
    qtbot.waitUntil(lambda: names <= w.tree.instance_rows.keys() and "Suggested 6061-T6" in chat_text(w)
                    and "approve" in review_buttons(w.agent), timeout=30000)
    rev = task["revisions"][-1]
    assert rev["images"].keys() == names
    assert all(set(images) == {"after"} for images in rev["images"].values())
    text = w.agent.transcript.toPlainText()
    assert "before" not in text.lower() and "?" not in text and "Unexplained" not in text
    assert "Sheet metal · 5052-H32 · OSH Cut" in text and "Turned · 6061-T6 · Homegrown" in text
    assert {p["after"]["dfm"]["errors"] for p in rev["parts"]} == {0}
    # both parts need no change: one ready card with each part's render and its maker's materials
    ready = tasks.get(task["id"])["cards"]["ready"]
    assert [r["part"] for r in ready["parts"]] == ["cut_plate", "pivot_pin"] and all(r["image"] for r in ready["parts"])
    assert all(r["materials"][0]["current"] for r in ready["parts"])
    convo = w.agent.transcript.toPlainText()
    assert "Ready as drawn" in convo and "2 part(s) · no change needed" in convo
    assert all(r["image"] in w.agent.transcript.document().toHtml() for r in ready["parts"])
    w.viewer.fit()
    capture_window(w, w.viewer, evidence_dir / "ui-step-import-task.png")
    capture_window(w, w.viewer, evidence_dir / "ui-step-ready-card.png")
    calls = [c for run in read_log(fake_cli) for c in run.get("tool_calls", [])]
    assert [c["tool"] for c in calls] == ["inspect_step_parts", "import_step_parts", "check_assembly",
                                          "show_ready_parts", "propose_task"]
    assert not any(c["is_error"] for c in calls)
    assert all(p["changes"][0]["why"] for p in calls[-1]["result"]["parts"])

    additions = review_buttons(w.agent)["taskdiff"]
    assert additions.text() == "Diff"  # an open task's additions, in its Diff (its scratchpad)
    additions.click()
    qtbot.waitUntil(lambda: w.diff is not None, timeout=60000)  # the Diff compares what the task staged
    assert additions.text() == "Hide diff" and additions.isChecked()  # while it shows, the button hides it
    assert w.diff["scope"] == "task" and w.diff["mode"] == "after" and w.diff.get("scratch")
    assert "additions · proposed" in w.diff_bar.title.text()
    assert all(btn.isHidden() for btn in w.diff_bar.mode_buttons.values())
    assert {b["part"] for b in w.diff["spec"]["bodies"]} == names
    assert all(not b["before"] and not b["added"] for b in w.diff["spec"]["bodies"])
    assert {p["label"] for b in w.diff["spec"]["bodies"] for p in b["pins"]} == {"1", "2"}
    core = w.viewer.core
    assert len(core.diff_bodies) == 2 and not core.diff_ais  # the new parts' builds in their places: no box or label
    group, = w.diff_list.items
    assert group["label"] == "1" and group["kind"] == "added" and group["reason"]
    assert {m["text"] for m in group["children"]} == names
    assert len({m["key"] for m in group["children"] if m["targets"]}) == 2
    assert not core.diff_callouts.pins  # the overview leaves both imported shapes unobstructed
    assert not core.diff_callouts.balloons
    capture_window(w, w.viewer, evidence_dir / "ui-step-import-additions.png")
    w.show_part_diff("cut_plate", task["id"])
    assert "New part" in w.diff_bar.title.text() and "before" not in w.diff_bar.title.text().lower()
    assert w.diff_bar.markup.isVisible() and all(btn.isHidden() for btn in w.diff_bar.mode_buttons.values())
    qtbot.keyClick(w.viewer, Qt.Key.Key_Space)
    assert w.diff["mode"] == "after"
    capture_window(w, w.viewer, evidence_dir / "ui-step-import-new-part.png")
    w.diff_bar.exit.click()
    assert w.diff is None

    # a material chip on the ready card is a shortcut: the task agent rewrites only the material
    plate = next(r for r in ready["parts"] if r["part"] == "cut_plate")
    other = next((j, m) for j, m in enumerate(plate["materials"]) if not m["current"])
    chip = card_button(qtbot, w, other[1]["label"])
    run_agent(qtbot, w, chip.click, 60000)
    log = read_log(fake_cli)[-1]
    sc = json.loads(log["prompt"].split("<gusset-shortcut>")[1].split("</gusset-shortcut>")[0])
    assert sc == {"shortcut": "material", "tool": "set_material",
                  "args": {"part": "cut_plate", "material": other[1]["material"]}}
    code = (tasks.sandbox_root(task["id"]) / "parts" / "cut_plate.py").read_text()
    assert f'material="{other[1]["material"]}"' in code
    assert (tasks.sandbox_root(task["id"]) / "parts" / "cut_plate.step").read_bytes() != b""

    approve_task(qtbot, w)
    assert (plate_project / "parts" / "cut_plate.step").is_file()
    assert (plate_project / "parts" / "pivot_pin.step").is_file()
    qtbot.waitUntil(lambda: w.agent.current == "", timeout=10000)
    w.open_conversation(task["id"])
    qtbot.waitUntil(lambda: "cut_plate v1" in chat_text(w), timeout=10000)
    assert "v– →" not in chat_text(w)
    w.close()


@pytest.mark.pr_ui
@pytest.mark.parametrize("pick", ["repair", "as drawn"])
def test_a_part_that_needs_a_change_gets_a_card_with_its_options(qtbot, plate_project, my_library, step_files,
                                                                 fake_cli, evidence_dir, monkeypatch, pick):
    w = open_window(qtbot, plate_project, count=1)
    w.resize(1600, 1030)
    w.resizeDocks([w.agent_dock], [560], Qt.Orientation.Horizontal)
    qtbot.waitUntil(lambda: w.shortcut_ready()[0] and bool(w.assembly), timeout=60000)
    source = step_files["sharp_side_pocket"]
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *a: (str(source), ""))

    def choose_made():
        w.import_dialog.kind_made.click()
        w.import_dialog.buttons.button(QDialogButtonBox.StandardButton.Ok).click()

    QTimer.singleShot(0, choose_made)
    w.act_import_step.trigger()
    tasks = w.controller.tasks
    qtbot.waitUntil(lambda: tasks.open_id is not None and w.agents_idle(), timeout=60000)
    tid = tasks.open_id
    task = tasks.get(tid)
    # the agent staged Gusset's verified repair (its recommendation) and showed the part's card
    assert task["status"] == "proposed", w.agent.transcript_text("*")
    card = task["cards"]["parts"]["machined_block"]
    repair, keep = card["options"]
    assert repair["label"] == "Round the sharp corners" and repair["staged"] and not keep["staged"]
    assert repair["dfm"]["errors"] == 0 and keep["dfm"]["errors"] == 2 and set(keep["images"]) == {"after"}
    zoomed = [repair["images"][k] for k in sorted(repair["images"])]
    assert zoomed and all(k.startswith("zoom-") for k in repair["images"])
    for fname in zoomed:  # the tiny corner rounds fill their picture
        assert change_extent(tasks.task_dir(tid) / "cards" / fname) >= 0.5
    assert {f["rule"] for f in card["findings"]} == {"machined.internal_radius", "machined.reach"}
    staged = tasks.sandbox_root(tid) / "parts"
    code = staged / "machined_block.py"
    assert "round_corners" in code.read_text() and not (plate_project / "parts/machined_block.step").exists()
    qtbot.waitUntil(lambda: "approve" in review_buttons(w.agent), timeout=10000)
    convo = w.agent.transcript.toPlainText()
    assert "machined_block" in convo and "A · Round the sharp corners" in convo and "· staged" in convo
    assert "B · Keep as drawn" in convo and "DFM 2 error(s)" in convo
    capture_window(w, w.viewer, evidence_dir / "ui-step-part-card.png")
    # View diff: the repair against the part as drawn, in the big viewport
    w.task_action("optdiff", f"{tid}/machined_block/0")
    assert w.diff["part"] == "machined_block" and w.diff["option"] == 0 and w.diff["spec"]["after"]
    assert w.diff["spec"]["before"] and "Option A" in w.diff_bar.title.text()
    original = w.diff["spec"]["before"]
    assert w.diff["spec"]["added"]
    capture_window(w, w.viewer, evidence_dir / "ui-step-option-diff.png")
    # Keep as drawn compares the source with itself, not with the repair that is currently staged.
    w.task_action("optdiff", f"{tid}/machined_block/1")
    assert w.diff["option"] == 1 and "Option B" in w.diff_bar.title.text()
    spec = w.diff["spec"]
    assert spec["before"] == original and spec["after"] != original
    assert not spec["added"] and not spec["removed"] and not spec["groups"]
    w.diff_bar.exit.click()

    if pick == "as drawn":  # Use B is a shortcut: the task agent stages it; its errors block Approve
        use = card_button(qtbot, w, "Use B")
        run_agent(qtbot, w, use.click, 60000)
        log = read_log(fake_cli)[-1]
        sc = json.loads(log["prompt"].split("<gusset-shortcut>")[1].split("</gusset-shortcut>")[0])
        assert sc == {"shortcut": "part_option", "tool": "use_part_option",
                      "args": {"part": "machined_block", "option": 1}}
        assert [c["tool"] for c in log["tool_calls"]] == ["use_part_option", "dfm"]
        assert "round_corners" not in code.read_text()
        qtbot.waitUntil(lambda: tasks.get(tid)["status"] == "blocked", timeout=30000)
        assert [o["staged"] for o in tasks.get(tid)["cards"]["parts"]["machined_block"]["options"]] == [False, True]
        assert "approve" not in review_buttons(w.agent)
        assert "Cannot be approved yet" in w.agent.transcript.toPlainText()
        assert (staged / "machined_block.step").read_bytes() == source.read_bytes()  # the STEP is kept as is
    else:
        approve_task(qtbot, w)
        assert (plate_project / "parts/machined_block.step").read_bytes() == source.read_bytes()
    w.close()


@pytest.mark.pr_ui
@pytest.mark.parametrize("geometry", ["step", "rebuild"])
def test_dfm_repair_diff_previews_the_geometry_it_edits(qtbot, plate_project, step_files, fake_cli,
                                                       evidence_dir, geometry):
    from gusset.geometry import metrics, read_brep
    from tests.fixtures.step_fixtures import with_notch_rebuild

    w = open_window(qtbot, plate_project, count=1)
    w.resize(1600, 1030)
    w.resizeDocks([w.agent_dock], [560], Qt.Orientation.Horizontal)
    c, tasks = w.controller, w.controller.tasks
    tid = tasks.start("DFM repair", "Round the sharp internal corners")["id"]
    qtbot.waitUntil(lambda: c.preview_id == tid, timeout=30000)

    def call(tool, **args):
        return c.call_tool(tool, dict(args, _agent=tid))

    part = "notch"
    source = step_files["sharp_notch"]
    call("import_step_parts", path=str(source), parts=[{"solid": 1, "name": part, "process": "machined",
                                                        "material": "6061-T6", "maker": "jlccnc"}])
    sb = tasks.sandbox(tid)
    drawn = sb.read_part(part)["source"]
    repair, = call("repair_options", part=part)["repairs"]
    code = repair["code"]
    label = "Round corners on STEP"
    expected_min_x = -30
    if geometry == "rebuild":
        drawn, code = (with_notch_rebuild(s, part) for s in (drawn, code))
        label = "Round corners on reconstruction"
        expected_min_x = -29.99
    call("edit_part", name=part, code=code)
    assert sb.results[part]["provenance"]["geometry"] == geometry
    call("show_part_options", part=part, problem="Sharp inside corners cannot be cut by the round end mill",
         options=[{"label": label, "what": repair["what"], "why": repair["why"]},
                  {"label": "Keep as drawn", "why": "Keep the sharp corners", "code": drawn}])
    call("propose_task", title="Fix notch DFM", changes=[{"part": part, "what": label, "why": repair["why"]}])
    qtbot.waitUntil(lambda: label in chat_text(w), timeout=10000)
    w.task_action("optdiff", f"{tid}/{part}/0")
    spec = w.diff["spec"]
    assert metrics(read_brep(spec["before"]))["bbox"]["min"][0] == pytest.approx(expected_min_x)
    assert metrics(read_brep(spec["added"]))["volume"] == pytest.approx(repair["added_volume"], abs=1e-4)
    assert not spec["removed"]
    unchanged = tasks.option_spec(tid, part, 1)
    assert not unchanged["added"] and not unchanged["removed"]
    assert (sb.root / "parts/notch.step").read_bytes() == source.read_bytes()
    capture_window(w, w.viewer, evidence_dir / f"ui-dfm-repair-{geometry}-baseline.png")
    w.close()


@pytest.mark.pr_ui
def test_import_bought_tube_directly(qtbot, plate_project, my_library, step_files, fake_cli, evidence_dir,
                                    monkeypatch):
    w = open_window(qtbot, plate_project, count=1)
    w.resize(1450, 950)
    qtbot.waitUntil(lambda: bool(w.assembly) and w.assembly.get("ok"), timeout=60000)
    source = step_files["coped_tube"]
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *a: (str(source), ""))

    def choose_bought():
        dialog = w.import_dialog
        try:
            dialog.kind_bought.click()
            assert dialog.values()["vendor"] == "own"
            dialog.buttons.button(QDialogButtonBox.StandardButton.Ok).click()
        finally:
            if dialog.isVisible():
                dialog.reject()

    QTimer.singleShot(0, choose_bought)
    w.act_import_step.trigger()
    qtbot.waitUntil(lambda: "coped_tube" in w.tree.instance_rows and getattr(w, "last_import", None) is not None,
                    timeout=30000)
    assert w.last_import["provenance"]["vendor"] == "own"
    assert w.last_import["spec"]["od"] == pytest.approx(25.4)
    assert w.last_import["spec"]["bore"] == pytest.approx(22.098)
    assert (plate_project / "components" / "coped_tube" / "model.step").read_bytes() == source.read_bytes()
    assert w.controller.tasks.open_id is None
    assert not any(run.get("tool_calls") for run in read_log(fake_cli))
    w.viewer.fit()
    capture_window(w, w.viewer, evidence_dir / "ui-step-tube-bought.png")
    w.close()


@pytest.mark.pr_ui
@pytest.mark.parametrize(("key", "operation"), [
    ("round_tube", "Cut tube"), ("coped_tube", "Coped tube"), ("bent_tube", "Bent tube"),
])
def test_import_made_tube_measures_then_stages(qtbot, plate_project, my_library, step_files, fake_cli, evidence_dir,
                                              monkeypatch, key, operation):
    w = open_window(qtbot, plate_project, count=1)
    w.resize(1600, 1030)
    w.resizeDocks([w.agent_dock], [560], Qt.Orientation.Horizontal)
    qtbot.waitUntil(lambda: w.shortcut_ready()[0] and bool(w.assembly) and w.assembly.get("ok"), timeout=60000)
    source = step_files[key]
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *a: (str(source), ""))

    def choose_made():
        dialog = w.import_dialog
        try:
            dialog.kind_made.click()
            dialog.buttons.button(QDialogButtonBox.StandardButton.Ok).click()
        finally:
            if dialog.isVisible():
                dialog.reject()

    QTimer.singleShot(0, choose_made)
    w.act_import_step.trigger()
    tasks = w.controller.tasks
    qtbot.waitUntil(lambda: not tasks.turn_active and w.agents_idle(), timeout=60000)
    assert tasks.open_id is not None, w.agent.transcript_text("*")
    assert tasks.get(tasks.open_id)["status"] == "proposed", w.agent.transcript_text("*")
    assert not (plate_project / "parts" / "imported_tube.step").exists()
    qtbot.waitUntil(lambda: "imported_tube" in w.tree.instance_rows
                    and "approve" in review_buttons(w.agent), timeout=30000)
    calls = [c for run in read_log(fake_cli) for c in run.get("tool_calls", [])]
    assert [c["tool"] for c in calls] == ["inspect_step_parts", "import_step_parts", "check_assembly",
                                          "show_ready_parts", "propose_task"]
    assert not any(c["is_error"] for c in calls)
    measured = calls[0]["result"]["parts"][0]["tube"]
    assert (measured["size"], measured["inside_diameter"], measured["wall"]) == (25.4, 22.098, 1.651)
    if key == "bent_tube":
        assert all(b["radius"] == 76.2 for b in measured["bends"])
        assert measured["centerline_length"] == pytest.approx(300 + 76.2 * math.radians(135), abs=0.0001)
        assert "cut_length" not in measured
    else:
        assert measured["cut_length"] == pytest.approx(100 if key == "round_tube" else 90.2681)
    why = calls[-1]["result"]["parts"][0]["changes"][0]["why"]
    assert operation in why and "Suggested 4130" in why
    w.viewer.fit()
    capture_window(w, w.viewer, evidence_dir / f"ui-step-made-{key}.png")
    approve_task(qtbot, w)
    assert (plate_project / "parts" / "imported_tube.step").read_bytes() == source.read_bytes()
    w.close()

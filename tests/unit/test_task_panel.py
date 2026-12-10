"""The Tasks tab's rows: their time, the parts a click highlights and the reverts' rows."""

import datetime as dt

from gusset.app.task_panel import revert_entries, task_parts, when_text
from gusset.app.task_report import task_card_html

NOW = dt.datetime(2026, 11, 30, 15, 0, tzinfo=dt.timezone(dt.timedelta(hours=-8)))


def test_when_text():
    assert when_text("2026-11-30T13:55:20-08:00", NOW) == "Today 1:55 PM"
    assert when_text("2026-11-30T00:05:00-08:00", NOW) == "Today 12:05 AM"
    assert when_text("2026-11-29T14:02:41-08:00", NOW) == "Yesterday 2:02 PM"
    assert when_text("2026-11-28T09:14:03-08:00", NOW) == "Nov 28, 9:14 AM"
    assert when_text("2025-03-02T12:00:00-08:00", NOW) == "Mar 2 2025, 12:00 PM"
    assert when_text("2026-11-30T20:30:00+00:00", NOW) == "Today 12:30 PM"  # shown in local time
    assert when_text(None, NOW) == "" and when_text("garbage", NOW) == ""


def test_task_parts_and_revert_rows():
    task = {"revisions": [{"parts": [{"name": "old", "status": "modified"}]},
                          {"parts": [{"name": "tab", "status": "modified"}, {"name": "gone", "status": "deleted"},
                                     {"name": "bracket", "status": "added"}],
                           "assembly": {"changes": [{"instances": ["screw_1", "bracket"]}]}}]}
    assert task_parts(task) == ["bracket", "tab", "screw_1"]
    assert task_parts({"revisions": []}) == []
    steps = [{"id": 3, "kind": "task", "applied": True, "files": []},
             {"id": 4, "kind": "revert", "applied": True, "when": "2026-11-30T14:00:00-08:00",
              "info": {"revert_to": "T-1", "step": 1}, "files": [{"path": "parts/bracket.py"}, {"path": "assembly.py"}]},
             {"id": 5, "kind": "revert", "applied": False, "info": {"revert_to": "T-2"}, "files": []}]
    (row,) = revert_entries(steps)
    assert row["id"] == "step-4" and row["title"] == "Reverted to T-1" and row["parts"] == ["bracket"]


def test_brief_card_keeps_errors_not_comparison_chrome(tmp_path):
    part = {
        "name": "imported", "status": "added",
        "after": {"ok": True, "tag": "TUBE", "dfm": {"errors": 1, "warnings": 0}},
        "diff": {"after": "imported.brep", "added": "delta.brep",
                 "groups": [{"id": "G1", "pin": "?", "text": "new part"}]},
    }
    rev = {
        "rev": 1, "parts": [part], "images": {"imported": {"after": "imported.png"}},
        "checks": {"unexplained": [{"part": "imported", "text": "new part"}]},
        "errors": [{"part": "imported", "rule": "tube.bend_tooling", "message": "No tooling for this bend"}],
    }
    task = {"id": "T-1", "title": "Import STEP", "status": "blocked", "revisions": [rev]}
    card = task_card_html(task, tmp_path, buttons=lambda _, actions: " | ".join(label for _, label in actions))
    assert "No tooling for this bend" in card and "Cannot be approved" in card
    assert "Approve" not in card and "Reject | Diff" in card  # an open task's: its diff (#149)
    # one picture, the part's (with a QApplication, as after a UI test, the Show me pill is an inline image too)
    assert card.count('<img src="file:') == 1 and "DFM 1 error(s)" in card
    assert "before" not in card and "?" not in card and "Unexplained" not in card


def test_brief_card_lists_each_part_process_material_maker_and_joins(tmp_path):
    rev = {"rev": 1, "images": {"plate": {"after": "plate.png"}},
           "parts": [{"name": "plate", "status": "added", "kind": "part",
                      "after": {"ok": True, "process": "sheet_metal", "material": "5052-H32", "maker": "oshcut",
                                "dfm": {"errors": 0}},
                      "changes": [{"n": 1, "what": "New plate", "why": "Holds the motor"}]},
                     {"name": "screw_1", "status": "added", "kind": "component", "after": {"ok": True}}],
           "joins": [{"a": "plate", "b": "base", "how": "fastened, 4 x M5"}, {"a": "screw_1", "b": None,
                                                                             "how": "not joined yet"}],
           "checks": {}, "errors": []}
    task = {"id": "T-2", "title": "Motor plate", "status": "proposed", "revisions": [rev]}
    card = task_card_html(task, tmp_path, buttons=lambda _, actions: " | ".join(label for _, label in actions))
    assert "T-2 · Motor plate" in card and "Proposed · rev 1" in card  # the conversation still has its header
    assert "Sheet metal · 5052-H32 · OSH Cut" in card and "Holds the motor" in card and "bought" in card
    assert "plate ↔ base: fastened, 4 x M5" in card and "Not joined yet</b> · screw_1" in card
    assert "Approve | Reject | Diff" in card

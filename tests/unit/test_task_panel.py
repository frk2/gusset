"""The Tasks tab's rows: their time, the parts a click highlights and the reverts' rows."""

import datetime as dt

from gusset.app.task_panel import revert_entries, task_parts, when_text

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

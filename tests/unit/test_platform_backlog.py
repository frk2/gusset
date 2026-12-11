"""The platform test backlog: one file per pull request, read back as one list."""

import importlib.util
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("platform_backlog", REPO / "scripts/platform_backlog.py")
platform_backlog = importlib.util.module_from_spec(spec)
spec.loader.exec_module(platform_backlog)


def test_every_entry_in_the_repository_is_well_formed():
    found, problems = platform_backlog.entries()
    assert problems == []
    assert found, "the backlog has entries while development mode lasts"
    assert [e.number for e in found] == sorted({e.number for e in found})


def test_the_list_is_every_entry_oldest_first(tmp_path):
    (tmp_path / "README.md").write_text("# not an entry\n", encoding="utf-8")
    (tmp_path / "142.md").write_text("# #142 Ctrl-drag\n\nDrag the block.\n", encoding="utf-8")
    (tmp_path / "99.md").write_text("# #99 Older\n\nClick it.\nThen again.\n", encoding="utf-8")
    found, problems = platform_backlog.entries(tmp_path)
    assert problems == []
    text = platform_backlog.render(found)
    assert text.index("## #99 Older") < text.index("## #142 Ctrl-drag")
    assert "Click it.\nThen again." in text and "not an entry" not in text


@pytest.mark.parametrize(("name", "text", "problem"), [
    ("notes.md", "# #1 A\n\nB\n", "name it <PR number>.md"),
    ("7.md", "#7 A\n\nB\n", "the first line must be"),
    ("7.md", "# #8 A\n\nB\n", "its heading names #8"),
    ("7.md", "# #7 A\n\n", "say what to try"),
])
def test_a_malformed_entry_is_named(tmp_path, name, text, problem):
    (tmp_path / name).write_text(text, encoding="utf-8")
    found, problems = platform_backlog.entries(tmp_path)
    assert found == [] and len(problems) == 1 and problem in problems[0]


def test_todo_lists_the_entries_a_platform_has_not_done(tmp_path, monkeypatch, capsys):
    (tmp_path / "5.md").write_text("# #5 Done on Windows\n\nTry it.\n\n## Windows: done\n\nRan it.\n",
                                   encoding="utf-8")
    (tmp_path / "6.md").write_text("# #6 Not yet\n\nTry it.\n", encoding="utf-8")
    found, _ = platform_backlog.entries(tmp_path)
    assert [e.done for e in found] == [{"Windows"}, set()]
    monkeypatch.setattr(platform_backlog, "BACKLOG", tmp_path)
    monkeypatch.setattr(platform_backlog, "entries", lambda folder=tmp_path: (found, []))
    assert platform_backlog.main(["--todo", "windows"]) == 0
    out = capsys.readouterr().out
    assert "#6 Not yet" in out and "#5 Done" not in out
    assert platform_backlog.main(["--todo", "macos"]) == 0
    out = capsys.readouterr().out
    assert "#6 Not yet" in out and "#5 Done" in out

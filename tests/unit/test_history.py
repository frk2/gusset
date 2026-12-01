"""Project history: steps over several files, undo/redo byte-for-byte, transactions."""

import pytest

from gusset.history import History, HistoryError


@pytest.fixture
def root(tmp_path):
    (tmp_path / "parts").mkdir()
    (tmp_path / "parts" / "a.py").write_bytes(b"a = 1\r\n# crlf and \xc3\xa9 kept\n")
    (tmp_path / "assembly.py").write_bytes(b"x = 1\n")  # bytes: write_text would make CRLF on Windows
    return tmp_path


def snapshot(root):
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in root.rglob("*")
            if p.is_file() and ".gusset" not in p.parts}


def test_step_over_several_files_undo_redo_bytes(root):
    h = History(root)
    before = snapshot(root)
    with h.transaction("bridge", kind="bridge") as tx:
        tx.write("parts/a.py", b"a = 2\n")
        tx.write("parts/new.py", "new = 1\n")
        tx.write("components/screw/component.toml", "[source]\n")
        tx.write("assembly.py", "x = 2\n")
    after = snapshot(root)
    assert tx.step["files"] and {f["path"] for f in tx.step["files"]} == {
        "parts/a.py", "parts/new.py", "components/screw/component.toml", "assembly.py"}
    s = h.summary()
    assert s["can_undo"] and not s["can_redo"] and s["undo"] == "bridge"
    h.undo()
    assert snapshot(root) == before  # byte-for-byte, created files gone
    assert not (root / "components" / "screw").exists()  # the folder the step made is gone too
    assert h.summary()["can_redo"]
    h.redo()
    assert snapshot(root) == after


def test_rollback_restores_and_records_nothing(root):
    h = History(root)
    before = snapshot(root)
    with pytest.raises(RuntimeError):
        with h.transaction("broken") as tx:
            tx.write("parts/a.py", "broken")
            tx.write("parts/b.py", "new")
            raise RuntimeError("build failed")
    assert snapshot(root) == before
    assert h.summary()["count"] == 0


def test_no_change_is_no_step(root):
    h = History(root)
    with h.transaction("same") as tx:
        tx.write("assembly.py", "x = 1\n")
    assert tx.step is None and h.summary()["count"] == 0


def test_new_step_after_undo_drops_redo(root):
    h = History(root)
    for v in (2, 3):
        with h.transaction(f"set {v}") as tx:
            tx.write("assembly.py", f"x = {v}\n")
    h.undo()
    with h.transaction("set 4") as tx:
        tx.write("assembly.py", "x = 4\n")
    s = h.summary()
    assert [st["title"] for st in s["steps"]] == ["set 4", "set 2"] and not s["can_redo"]


def test_undo_refuses_files_changed_since(root):
    h = History(root)
    with h.transaction("edit") as tx:
        tx.write("parts/a.py", "a = 9\n")
    (root / "parts" / "a.py").write_text("hand edit\n", encoding="utf-8")
    with pytest.raises(HistoryError, match="changed since"):
        h.undo()
    h.undo(force=True)
    assert (root / "parts" / "a.py").read_bytes().startswith(b"a = 1\r\n")


def test_paths_stay_in_the_project(root):
    h = History(root)
    with h.transaction("x") as tx, pytest.raises(HistoryError):
        tx.write("../outside.py", "no")
    with h.transaction("y") as tx, pytest.raises(HistoryError):
        tx.write(".gusset/cache/x", "no")


def test_revert_plan_goes_back_to_just_after_a_step(root):
    h = History(root)
    with h.transaction("one") as tx:
        tx.write("parts/a.py", b"a = 2\n")
    after_one = snapshot(root)
    with h.transaction("two") as tx:
        tx.write("parts/a.py", b"a = 3\n")
        tx.write("parts/b.py", b"b = 1\n")
    with h.transaction("three") as tx:
        tx.write("assembly.py", b"x = 3\n")
    (root / "assembly.py").write_bytes(b"x = 4\n")  # changed outside the history since
    first = h.steps()[0]["id"]
    plan = h.revert_plan(first)
    assert [s["title"] for s in plan["later"]] == ["two", "three"]
    assert set(plan["files"]) == {"parts/a.py", "parts/b.py", "assembly.py"}
    assert plan["files"]["parts/b.py"] is None and plan["outside"] == ["assembly.py"]
    with h.transaction("revert", kind="revert", info={"step": first}) as tx:
        for rel, sha in plan["files"].items():
            tx.delete(rel) if sha is None else tx.write(rel, h.blob(sha))
    assert snapshot(root) == after_one
    ids = [s["id"] for s in h.steps()]
    assert h.live_steps() == {ids[0], ids[3]}  # two and three are taken back
    assert h.revert_plan(ids[3])["files"] == {} and h.revert_plan(first)["files"] == {}
    # going back to "two" (reverted itself) brings one and two back, not three (nor the first revert)
    with h.transaction("revert 2", kind="revert", info={"step": ids[1]}) as tx:
        for rel, sha in h.revert_plan(ids[1])["files"].items():
            tx.delete(rel) if sha is None else tx.write(rel, h.blob(sha))
    ids = [s["id"] for s in h.steps()]
    assert h.live_steps() == {ids[0], ids[1], ids[4]}
    assert (root / "parts" / "b.py").read_bytes() == b"b = 1\n" and (root / "assembly.py").read_bytes() == b"x = 1\n"
    h.undo()
    h.undo()
    assert h.live_steps() == set(ids[:3]) and (root / "assembly.py").read_bytes() == b"x = 4\n"
    with pytest.raises(HistoryError, match="not in the project's history"):
        h.revert_plan(ids[4])  # undone

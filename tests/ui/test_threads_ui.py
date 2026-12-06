"""Threads in the viewport: tapped holes, a turned thread, a screw and a nut draw their ridges on their bodies, never
picked, hidden in a diff and by the view bar's Cosmetics button."""

import pytest

from gusset.app.capture import capture_window
from tests.fixtures import thread_lab
from tests.ui.helpers import open_window


@pytest.mark.pr_ui
def test_threads_drawn_on_their_bodies_and_hidden_with_cosmetics(qtbot, tmp_path, fake_cli, evidence_dir,
                                                                 monkeypatch):
    from OCP.collections import List_int

    monkeypatch.setenv("GUSSET_SETTINGS", str(tmp_path / "settings.ini"))
    lab = thread_lab.make(tmp_path / "lab")
    w = open_window(qtbot, lab, count=4)
    core = w.viewer.core
    want = sum(thread_lab.THREADS.values())
    qtbot.waitUntil(lambda: len(core.thread_ais) == want, timeout=30000)
    assert w.cosmetics_button.isChecked()
    assert {n: sum(1 for m, _a in core.thread_ais if m == n) for n in thread_lab.THREADS} == thread_lab.THREADS
    for name, ais in core.thread_ais:
        assert core.context.IsDisplayed(ais)
        modes = List_int()
        core.context.ActivatedModes(ais, modes)
        assert modes.Size() == 0  # never picked
        # placed with its body (laid out beside the others)
        assert ais.LocalTransformation().TranslationPart().IsEqual(core.items[name].trsf().TranslationPart(), 1e-6)
    core.fit()
    capture_window(w, w.viewer, evidence_dir / "ui-threads.png")
    # a rebuild keeps them (the same meshes, from the cache)
    before = {id(a) for _n, a in core.thread_ais}
    w.viewer.set_items(list(core.items.values()))
    assert {id(a) for _n, a in core.thread_ais} == before
    # a diff shows only the parts' own geometry
    core.set_diff({"part": "block", "after": w.items["block"]["brep"], "mode": "after"})
    assert not core.thread_ais
    core.set_diff(None)
    assert len(core.thread_ais) == want
    # the Cosmetics button hides them
    w.cosmetics_button.click()
    assert not core.thread_ais
    capture_window(w, w.viewer, evidence_dir / "ui-threads-off.png")
    w.cosmetics_button.click()
    assert len(core.thread_ais) == want
    w.close()

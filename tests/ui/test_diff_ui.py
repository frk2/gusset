"""Part versions and the annotated part diff in the app: the report's pictures show removed material in red and
added in green with the note numbers pinned on the changes; View diff shows the part in place with the assembly
see-through; a report picture opens straight into markup on the diff; an applied task becomes the part's next
version, and ⇄ Versions compares any two. Runs against the mock CLI (tests/fake_claude.py)."""

import base64
import json

import pytest
from PySide6.QtCore import QTimer
from PySide6.QtGui import QImage

from gusset.app.capture import capture_window
from tests.conftest import read_log
from tests.ui.helpers import open_window

pytestmark = pytest.mark.gl


@pytest.mark.pr_ui
def test_diff_controls_offer_the_right_modes_and_emit_changes(qtbot):
    from gusset.app.diff_view import DiffBar

    bar = DiffBar()
    qtbot.addWidget(bar)
    bar.set_scope("task")
    assert bar.scope_buttons["task"].isChecked() and bar.mode_buttons["side"].isHidden()
    with qtbot.waitSignal(bar.scopeChanged) as scope:
        bar.scope_buttons["part"].click()
    assert scope.args == ["part"]
    bar.set_scope("part")
    assert not bar.mode_buttons["side"].isHidden()
    with qtbot.waitSignal(bar.modeChanged) as mode:
        bar.mode_buttons["before"].click()
    assert mode.args == ["before"] and not bar.mode_buttons["overlay"].isChecked()
    with qtbot.waitSignal(bar.contextChanged) as context:
        bar.context.setValue(25)
    assert context.args == [0.75] and bar.context_label.text() == "25 %"


def run_turn(qtbot, w, text: str, timeout: int = 120000) -> None:
    w.agent.input.setPlainText(text)
    with qtbot.waitSignal(w.session.busyChanged, timeout=5000, check_params_cb=lambda b: b):
        w.agent._on_send()
    qtbot.waitUntil(lambda: not w.session.busy, timeout=timeout)


def task(w, tid="T-1"):
    return w.controller.tasks.get(tid)


def share(png_path, kind: str) -> float:
    """The share of an image's pixels that read as removed (red: red well above green, blue at least green, unlike
    the orange pins) or added (green) material, whatever the shading."""
    img = QImage(str(png_path))
    hits, total = 0, 0
    for y in range(0, img.height(), 2):
        for x in range(0, img.width(), 2):
            c = img.pixelColor(x, y)
            r, g, b = c.redF(), c.greenF(), c.blueF()
            total += 1
            if kind == "removed" and r > 0.5 and r - g > 0.3 and b >= g:
                hits += 1
            elif kind == "added" and g - r > 0.15 and g - b > 0.1:
                hits += 1
    return hits / max(total, 1)


def test_part_diff_report_viewer_markup_and_versions(qtbot, demo_project, fake_cli, evidence_dir):
    w = open_window(qtbot, demo_project)
    w.resize(1600, 1000)
    qtbot.waitUntil(lambda: w.session.status is not None and w.session.status.ok, timeout=20000)
    service = w.controller.project_service
    assert [v["label"] for v in service.versions.timeline("bracket")] == ["as opened"]

    # 1. the agent stages and proposes a bigger cable hole; the report's pictures are the annotated diff
    run_turn(qtbot, w, "make the bracket's cable hole bigger for an M8 gland")
    qtbot.waitUntil(lambda: task(w)["status"] == "proposed" and bool(task(w)["revisions"][-1].get("images")),
                    timeout=60000)
    log = read_log(fake_cli)[-1]
    diff_call = next(c for c in log["tool_calls"] if c["tool"] == "part_diff")
    assert not diff_call["is_error"]
    rev = task(w)["revisions"][-1]
    entry = rev["parts"][0]
    assert entry["changes"][0]["n"] == 1 and entry["changes"][0]["group"] == "G1"
    assert [(g["text"], g["pin"]) for g in entry["diff"]["groups"]] == [("hole Ø8.5 → Ø10.5", 1)]
    d = w.controller.tasks.task_dir("T-1")
    before_png, after_png = d / rev["images"]["bracket"]["before"], d / rev["images"]["bracket"]["after"]
    red = share(before_png, "removed")
    assert red > 0.002, red  # the ring of removed material shows in the "before" picture
    assert share(after_png, "removed") < red / 4 and share(after_png, "added") == 0  # not in "after"; nothing added
    for f in (before_png, after_png):
        (evidence_dir / f"diff-report-{f.name}").write_bytes(f.read_bytes())
    qtbot.waitUntil(lambda: "View diff" in w.agent.transcript.toPlainText(), timeout=5000)
    chat = w.agent.transcript.toPlainText()
    assert "measured: hole Ø8.5 → Ø10.5" in chat and "removed in red" in chat
    assert 'href="task:markup:T-1/bracket"' in w.agent.transcript.document().toHtml() or \
        "task:markup:T-1/bracket" in w.agent.transcript.toHtml()
    capture_window(w, w.viewer, evidence_dir / "diff-report-card.png")

    # 2. View diff: the part in place, the assembly see-through, the pins; the modes and Space
    w.task_action("diff", "T-1/bracket")
    core = w.viewer.core
    assert w.diff is not None and w.diff_bar.isVisible() and w.diff_side.isVisible()
    assert core.diff_spec["part"] == "bracket" and core.diff_spec["mode"] == "overlay"
    assert w.controller.previewing  # the open task's staged project is the scene
    assert not any(core.context.IsDisplayed(core.ais[n]) for n, i in core.items.items() if i.source == "bracket")
    assert all(core.ais[n].Transparency() == pytest.approx(0.85, abs=0.01) for n, i in core.items.items()
               if i.source != "bracket")
    assert [p["label"] for p in core.diff_spec["pins"]] == ["1"]
    assert w.diff_side.changes.isHidden()
    capture_window(w, w.viewer, evidence_dir / "diff-viewer-overlay.png")
    w.diff_bar.mode_buttons["side"].click()
    assert core.diff_spec["mode"] == "side"
    capture_window(w, w.viewer, evidence_dir / "diff-viewer-side.png")
    w.flip_diff()
    assert core.diff_spec["mode"] == "before"
    w.flip_diff()
    assert core.diff_spec["mode"] == "after"
    w.diff_bar.context.setValue(0)  # the rest of the assembly hidden
    assert core.diff_spec["context"] == pytest.approx(1.0)
    w.diff_bar.context.setValue(15)
    w.exit_diff()
    assert core.diff_spec is None and not w.diff_bar.isVisible()
    assert all(core.context.IsDisplayed(a) for a in core.ais.values())

    # 3. clicking a report picture opens the diff straight into markup; marks pick the staged part's faces
    def draw() -> None:
        dlg = w.markup_dialog
        x, y = core.project("bracket", (0, 0, 18))
        r = w.viewer.devicePixelRatioF()
        dlg.canvas.add_mark("circle", [(x - 25 * r, y - 25 * r), (x + 25 * r, y + 25 * r)], "bigger still")
        dlg.note.setPlainText("Room for the nut.")
        dlg.grab().save(str(evidence_dir / "diff-markup-dialog.png"))
        dlg.send.click()

    with qtbot.waitSignal(w.session.busyChanged, timeout=30000, check_params_cb=lambda b: b):
        QTimer.singleShot(900, draw)
        w.task_action("markup", "T-1/bracket")
    assert w.diff is not None and w.diff["task"] == "T-1"
    qtbot.waitUntil(lambda: not w.session.busy, timeout=120000)
    qtbot.waitUntil(lambda: task(w)["status"] == "proposed" and len(task(w)["revisions"]) == 2, timeout=60000)
    (mark,) = task(w)["revisions"][0]["feedback"]["marks"]
    faces = [ref for ref in mark["refs"] if ref["component"] == "bracket" and ref["topology"] == "face"]
    assert faces and all(ref["build"] == "after" for ref in faces), mark["refs"]
    w.exit_diff()

    # 4. approve: the bracket's next version, linked to T-1; the Tasks tab names it
    w.task_action("approve", "T-1")
    qtbot.waitUntil(lambda: task(w)["status"] == "applied", timeout=60000)
    assert task(w)["versions"] == {"bracket": [1, 2]}
    timeline = service.versions.timeline("bracket")
    assert [(v["v"], v["label"], v["state"]) for v in timeline] == [(1, "as opened", "applied"), (2, "T-1", "current")]
    qtbot.waitUntil(lambda: "Versions: bracket v1 → v2" in w.tasks_panel.detail_text(), timeout=10000)

    # 5. ⇄ Versions on the selected part: v1 → v2 with the timeline beside the view
    qtbot.waitUntil(lambda: not w.controller.previewing, timeout=10000)
    w.viewer.select_body("bracket")
    qtbot.waitUntil(lambda: w.versions_button.isEnabled(), timeout=5000)
    w.versions_button.click()
    qtbot.waitUntil(lambda: w.diff is not None and w.diff.get("b") == 2, timeout=60000)
    assert w.diff["a"] == 1 and "v1 → v2" in w.diff_bar.title.text()
    assert w.diff_side.versions.count() == 2 and "T-1" in w.diff_side.versions.item(0).text()
    assert w.diff_side.changes.item(0).text() == "1  hole Ø8.5 → Ø12.5"
    capture_window(w, w.viewer, evidence_dir / "diff-versions.png")

    # 6. the agent's render_view(diff=...) draws the same diff; versions and part_diff read the timeline
    out = w.controller.call_tool("render_view", {"view": "iso", "width": 480, "height": 320, "diff": "bracket"})
    assert out["changes"] == [{"n": 1, "change": "hole Ø8.5 → Ø12.5"}]
    (evidence_dir / "diff-render-view.png").write_bytes(base64.b64decode(out["png_base64"]))
    vers = w.controller.call_tool("versions", {"part": "bracket"})
    assert [v["v"] for v in vers["versions"]] == [1, 2]
    pd = w.controller.call_tool("part_diff", {"part": "bracket", "from_version": 1, "to_version": 2})
    assert [c["change"] for c in pd["changes"]] == ["hole Ø8.5 → Ø12.5"]
    (evidence_dir / "diff-versions.json").write_text(json.dumps({"versions": vers, "part_diff": pd}, indent=1),
                                                    encoding="utf-8")
    w.exit_diff()


def test_background_jobs_after_the_window_closed_are_quiet(qtbot):
    """A job still running when the window closes (a task's report, now slower with its diffs) finishes without
    emitting into the deleted window, and asks nothing of the main thread."""
    import threading

    from gusset.app.controller import AppController
    from gusset.service import ServiceError

    c = AppController()
    seen = []
    c.errorRaised.connect(seen.append)
    gate, done = threading.Event(), threading.Event()

    def job():
        gate.wait(10)
        try:
            c.run_on_main(lambda: None)
        except ServiceError as exc:
            seen.append(("refused", str(exc)))
        c._on_task("proposed", {"id": "T-1"})
        done.set()
        raise RuntimeError("too late")

    c.run_async(job)
    c.shutdown()
    gate.set()
    assert done.wait(10)
    qtbot.wait(200)
    assert seen == [("refused", "Gusset is closing")]  # no error reached the closed window

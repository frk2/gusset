"""Part versions and the annotated part diff in the app: the report's pictures show removed material in red and
added in green with the note numbers pinned on the changes; View diff shows the part in place with the assembly
see-through; a report picture opens straight into markup on the diff; an applied task becomes the part's next
version, and ⇄ Versions compares any two. Runs against the mock CLI (tests/fake_claude.py)."""

import base64
import json

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QWidget

from gusset.app.capture import capture_window
from tests.conftest import read_log
from tests.ui.helpers import open_window, wait_agents

pytestmark = pytest.mark.gl


@pytest.mark.pr_ui
def test_diff_controls_offer_the_right_modes_and_emit_changes(qtbot):
    from gusset.app.diff_view import DiffBar

    bar = DiffBar()
    qtbot.addWidget(bar)
    bar.set_whole_task(True)
    assert bar.mode_buttons["side"].isHidden()
    bar.set_whole_task(False)
    assert not bar.mode_buttons["side"].isHidden()
    timeline = [{"v": 1, "label": "as opened"}, {"v": 2, "label": "T-1", "state": "undone"},
                {"v": 3, "label": "T-2", "state": "current", "title": "Bigger hole"}]
    bar.set_versions(timeline, 1, 3)
    assert not bar.from_box.isHidden() and not bar.to_box.isHidden()
    assert bar.from_box.itemText(1) == "v2 · T-1"
    assert bar.from_box.itemData(1, Qt.ItemDataRole.ToolTipRole) == "undone"
    assert bar.to_box.itemData(2, Qt.ItemDataRole.ToolTipRole) == "current · Bigger hole"
    with qtbot.waitSignal(bar.versionsPicked) as picked:
        bar.set_versions(timeline, 2, 3)
        bar.from_box.setCurrentIndex(0)
        bar.from_box.activated.emit(0)
    assert picked.args == [1, 3]  # non-adjacent endpoints can be picked directly
    bar.set_versions(timeline, 1, 3)
    with qtbot.waitSignal(bar.versionsPicked) as reversed_:
        bar.from_box.setCurrentIndex(2)
        bar.from_box.activated.emit(2)
    assert reversed_.args == [3, 1]  # selecting the other endpoint swaps the versions
    bar.set_versions([], None, None)
    assert bar.from_box.isHidden() and bar.to_box.isHidden()
    with qtbot.waitSignal(bar.modeChanged) as mode:
        bar.mode_buttons["before"].click()
    assert mode.args == ["before"] and not bar.mode_buttons["overlay"].isChecked()
    with qtbot.waitSignal(bar.contextChanged) as context:
        bar.context.setValue(25)
    assert context.args == [0.75] and bar.context_label.text() == "25 %"


@pytest.mark.pr_ui
def test_diff_balloons_render_with_leaders_and_follow_the_view(qtbot, evidence_dir):
    from OCP.gp import gp_Pnt
    from PySide6.QtGui import QColor

    from gusset.app.theme import CURRENT
    from gusset.app.viewer import OCCViewerWidget

    w = OCCViewerWidget()
    qtbot.addWidget(w)
    w.resize(640, 420)
    w.show()
    core = w.ensure_core()
    note = "Hole Ø8.5 → Ø10.5 with enough clearance to install the cable gland"
    # Space the two modeled points apart on screen even on OCCT's empty-scene camera.
    target = core.view.Camera().UnProject(gp_Pnt(0.15, 0, 0)).Coord()
    sleeve = core.view.Camera().UnProject(gp_Pnt(0.35, -0.25, 0)).Coord()
    pins = [
        {"label": "1", "part": "bracket", "text": note, "point": [0, 0, 0],
         "points": [[0, 0, 0], list(target)]},
        {"label": "2", "part": "bracket", "text": "New vent", "point": [0, 0, 0]},
        {"label": "3", "text": "Joint changed", "point": [0, 0, 0]},
        {"label": "pivot sleeve", "addition": True, "point": list(sleeve)},
    ]
    core.set_diff({"captions": True, "pins": pins})
    first, second, named = core.diff_callouts.balloons
    assert not first.rect.intersects(second.rect)
    assert " ".join(first.lines) == f"1 · {note} 2 · New vent"
    assert len(first.anchors) == 2 and first.anchors[:1] == second.anchors
    assert named.lines == ("pivot sleeve",) and len(named.anchors) == 1 and named.addition
    assert not named.rect.intersects(first.rect) and not named.rect.intersects(second.rect)
    path = core.render_png(evidence_dir / "diff-crowded-callouts.png", *core.window.Size())
    img = QImage(str(path))

    def color_at(point, ink):
        x, y = round(point.x()), round(point.y())
        ink = QColor(ink)

        def close(color):
            return max(abs(a - b) for a, b in zip(color.getRgb()[:3], ink.getRgb()[:3], strict=True)) < 25

        return any(close(img.pixelColor(x + dx, y + dy)) for dx in range(-2, 3) for dy in range(-2, 3))

    for balloon in (first, second, named):
        ink = CURRENT.accent_hover if balloon.addition else CURRENT.text
        assert color_at(balloon.rect.center() + (balloon.rect.topLeft() - balloon.rect.center()) * 0.8, ink)
        # Between the balloon and its feature, the native overlay has drawn the leader.
        for anchor in balloon.anchors:
            edge = balloon.tail(anchor) * 0.45 + anchor * 0.55
            assert color_at(edge, ink)

    core.move_camera(core.view.Pan, 26, 0)
    moved = core.diff_callouts.balloons
    assert moved[0].anchors[0].x() - first.anchors[0].x() == pytest.approx(26, abs=1)
    w.resize(450, 360)
    ratio = w.devicePixelRatioF()
    qtbot.waitUntil(lambda: core.window.Size() == (round(450 * ratio), round(360 * ratio)))
    # the balloons follow at the resize's frame (at the window's expose: viewer.EXPOSE_WAIT)
    qtbot.waitUntil(lambda: core.diff_callouts.balloons[0].anchors != moved[0].anchors, timeout=3000)
    assert len(core.diff_callouts.balloons) == 3
    core.set_diff(None)
    assert not core.diff_callouts.balloons
    core.set_diff({"captions": True, "pins": pins})
    w.close()  # release an active overlay with the native view
    assert w.core is None


def run_turn(qtbot, w, text: str, timeout: int = 120000) -> None:
    w.agent.input.setPlainText(text)
    w.agent._on_send()
    qtbot.waitUntil(lambda: w.agents_idle(), timeout=timeout)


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
    # the brief card at the top of T-1's conversation: the part's picture opens its diff
    qtbot.waitUntil(lambda: "bracket changed" in w.agent.transcript.toPlainText(), timeout=5000)
    assert 'href="task:diff:T-1/bracket"' in w.agent.transcript.toHtml()
    capture_window(w, w.viewer, evidence_dir / "diff-report-card.png")

    # 2. View diff: the part in place, the assembly see-through, the pins; the modes and Space
    w.task_action("diff", "T-1/bracket")
    core = w.viewer.core
    assert w.diff is not None and w.diff_bar.isVisible()
    assert w.findChild(QWidget, "diffSide") is None
    assert core.diff_spec["part"] == "bracket" and core.diff_spec["mode"] == "overlay"
    assert w.controller.previewing  # the open task's staged project is the scene
    assert list(core._diff_swapped) == ["bracket"]  # the staged build shown in the bracket's place, pickable as it
    assert core.context.IsDisplayed(core.ais["bracket"]) and core.items["bracket"].shape is core.diff_bodies[0][1]
    assert all(core.ais[n].Transparency() == pytest.approx(0.85, abs=0.01) for n, i in core.items.items()
               if i.source != "bracket")
    assert [p["label"] for p in core.diff_spec["pins"]] == ["1"]
    assert [(it["label"], it["kind"], it["text"]) for it in w.diff_list.items] == [
        ("1", "changed", entry["changes"][0]["what"])]
    assert [b.label for b in core.diff_callouts.bubbles] == ["1"] and not core.diff_callouts.balloons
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

    # 3. clicking a report picture opens the diff straight into Mark up; strokes pick the staged part's faces
    w.task_action("markup", "T-1/bracket")
    assert w.diff is not None and w.diff["task"] == "T-1"
    qtbot.waitUntil(lambda: w.markup_bar.isVisible() and core.markup_mode, timeout=10000)
    x, y = w.viewer.point_to_widget("bracket", (0, 0, 18)).toTuple()
    w.viewer.stroke_at([(x - 25 + 5 * i, y + 3 * (i % 2)) for i in range(11)])
    assert w.agent.current == "T-1" and w.agent.markup_pill is not None  # the task's chat sends the region
    w.agent.input.setPlainText("Room for the nut at 1.")
    capture_window(w, w.viewer, evidence_dir / "diff-markup.png")
    w.agent.send_button.click()
    wait_agents(qtbot, w, 120000)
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
    w.task_action("show", "T-1")
    qtbot.waitUntil(lambda: "Versions: bracket v1 → v2" in w.tasks_panel.detail_text(), timeout=10000)

    # 5. ⇄ Versions on the selected part: v1 → v2 with both version pickers in the top bar
    qtbot.waitUntil(lambda: not w.controller.previewing, timeout=10000)
    w.viewer.select_body("bracket")
    qtbot.waitUntil(lambda: w.versions_button.isEnabled(), timeout=5000)
    w.versions_button.click()
    qtbot.waitUntil(lambda: w.diff is not None and w.diff.get("b") == 2, timeout=60000)
    assert w.diff["a"] == 1 and "Changes to bracket" in w.diff_bar.title.text()
    assert w.diff_bar.from_box.currentData() == 1 and w.diff_bar.to_box.currentData() == 2
    assert "T-1" in w.diff_bar.to_box.currentText()
    assert [(it["label"], it["text"]) for it in w.diff_list.items] == [("1", "hole Ø8.5 → Ø12.5")]
    assert [b.label for b in core.diff_callouts.bubbles] == ["1"]
    capture_window(w, w.viewer, evidence_dir / "diff-versions.png")
    box = w.diff_bar.from_box
    box.setCurrentIndex(box.findData(2))
    box.activated.emit(box.currentIndex())
    qtbot.waitUntil(lambda: w.diff["a"] == 2 and w.diff["b"] == 1, timeout=60000)
    assert [(it["label"], it["text"]) for it in w.diff_list.items] == [("1", "hole Ø12.5 → Ø8.5")]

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

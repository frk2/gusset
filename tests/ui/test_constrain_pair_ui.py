"""Two references selected in the viewport: a click selects one, a plain click on another (a reference, a line's end, a
primary plane, the Origin) adds it, and the selection bar offers that pair's constraints and a distance or angle. A
click on one adds it to assembly.py and the solver moves the reference so it holds (decided with Faraz on
2026-12-07, Scratchpad mockup "Constrain two references")."""

import math

import pytest
from PySide6.QtCore import QRect

from gusset.app.capture import capture_window
from gusset.app.settings import app_settings
from tests.ui.test_empty_project_references import _empty_project
from tests.ui.test_reference_tool_ui import _refs, _text, _zoom

pytestmark = pytest.mark.gl

START = [  # (name, kind, on, near, along/about)
    ("point_1", "point", "top", (30, 20), {}),
    ("point_2", "point", "top", (-30, 25), {}),
    ("line_1", "line", "top", ((-40, -10), (0, -30)), {}),
    ("line_2", "line", "top", ((10, -20), (50, -5)), {}),
    ("line_3", "line", "top", ((15, 30), (40, 45)), {}),
    ("axis_1", "axis", "top", (-40, 50), {}),
    ("axis_2", "axis", "top", (-15, 55), {}),
    ("plane_1", "plane", "top", (15, 30), {"about": "x"}),
]


def _cons(w):
    return {c["name"]: c for c in (w.assembly or {}).get("annotations", {}).get("constraints", [])}


def _click_mark(w, qtbot, key):
    """A click on a reference's tag (or a line's end, the Origin's name; an unnamed one's dot or line) in the viewport,
    as the user clicks it."""
    core = w.viewer.core
    base, _, at = key.partition("/")
    if at:
        r = _refs(w)[base.split(":", 1)[1]]
        xyz = r["ends"][0 if at == "start" else 1]
        pt = w.viewer.point_to_widget("", xyz)
    elif not any(t["key"] == key for t in core.annotations.tags):  # unnamed: no tag, a click on its dot or line,
        # where nothing else drawn (a point at its middle, a constraint's badge) is nearer
        r = w.viewer.devicePixelRatioF()
        spots = [[a[i] + f * (b[i] - a[i]) for i in range(3)] for a, b in core.annotations.segments[key]
                 for f in (0.3, 0.15, 0.45, 0.6, 0.75, 0.9)]
        pts = [w.viewer.point_to_widget("", p) for p in spots]
        pt = next((q for q in pts if core.mark_at(round(q.x() * r), round(q.y() * r)) == key), pts[0])
    else:
        tag = next(t for t in core.annotations.tags if t["key"] == key)
        x, y = core.view.Convert(*[float(v) for v in tag["at"]])
        lines = tag["text"].split("\n")
        h = tag["height"] * len(lines) * 1.25
        wd = max(len(line) for line in lines) * tag["height"] * 0.62
        cx, cy = (x, y) if tag["centre"] else (x + wd / 2, y - h / 2)
        r = w.viewer.devicePixelRatioF()
        pt = type("P", (), {"x": lambda self: round(cx / r), "y": lambda self: round(cy / r)})()
    w.viewer.hover_at(pt.x(), pt.y())
    w.viewer.click_at(pt.x(), pt.y())
    qtbot.wait(50)
    assert key in core.marks, (key, core.marks)


def _shot(w, path):
    """The window, cropped to the selection bar (or the Dimension bar) and the viewport, framed on the references."""
    _zoom(w, w._qtbot, [n for n, *_ in START], margin=4.0)
    core = w.viewer.core
    core.view.Camera().SetScale(core.view.Camera().Scale() / 2.0)  # closer than _zoom's framing: tags to read
    core.view.ZFitAll()
    core.redraw()
    full = capture_window(w, w.viewer, path)
    from PySide6.QtGui import QImage

    img = QImage(str(full))
    ratio = img.devicePixelRatio() or 1.0
    above = next((b for b in (w.selection_row, w.dimension_bar) if b.isVisible()), w.viewer)  # the bar shown, if any
    top = above.mapTo(w, above.rect().topLeft())
    bottom = w.viewer.mapTo(w, w.viewer.rect().bottomRight())
    left = w.viewer.mapTo(w, w.viewer.rect().topLeft()).x()
    rect = QRect(round(left * ratio), round(top.y() * ratio), round((bottom.x() - left) * ratio),
                 round((bottom.y() - top.y()) * ratio))
    img.copy(rect).save(str(full))


def _pair(w, qtbot, a, b, offered, shot=None):
    """Select ``a``, then ``b`` with a plain click: the bar offers ``offered`` (button names, in order)."""
    w.select_annotation(None)
    w.viewer.clear_selection()
    _click_mark(w, qtbot, a)
    bar = w.selection_bar
    assert bar.isVisible() and bar.pair is not None and bar.pair["offer"] is None
    assert "click another reference" in bar.why.text()
    _click_mark(w, qtbot, b)
    assert w.viewer.core.marks == [a, b]
    assert bar.pair["offer"] is not None, bar.text()
    shown = [k for k, btn in bar.pair_buttons.items() if btn.isVisible()]
    assert shown == offered, bar.text()
    assert not bar.bridge.isVisible() and not bar.mate.isVisible() and not bar.mock.isVisible()
    if shot:
        _shot(w, shot)
    return bar


def _apply(w, qtbot, kind):
    """Click the constraint's button; wait for the solve."""
    bar = w.selection_bar
    before = set(_cons(w))
    bar.pair_buttons[kind].click()
    qtbot.waitUntil(lambda: len(set(_cons(w)) - before) == 1, timeout=60000)
    name = (set(_cons(w)) - before).pop()
    # the add's callback selects the pair again: its button then shows the constraint added
    qtbot.waitUntil(lambda: kind in bar.pair_buttons and not bar.pair_buttons[kind].isEnabled(), timeout=10000)
    c = _cons(w)[name]
    assert c["kind"] == kind and c["status"] == "ok", c
    return c


def _mid(r):
    a, b = r["ends"]
    return [(a[i] + b[i]) / 2 for i in range(3)]


def _dir(r):
    a, b = r["ends"]
    d = [b[i] - a[i] for i in range(3)]
    n = math.sqrt(sum(x * x for x in d))
    return [x / n for x in d]


@pytest.mark.pr_ui
def test_two_references_offer_their_constraints(qtbot, tmp_path, evidence_dir, kernel):
    from gusset.app.window import MainWindow
    from gusset.service import ProjectService

    root = _empty_project(tmp_path / "pairs")
    service = ProjectService(root, kernel)
    for name, kind, on, near, kw in START:
        service.add_reference(name, kind, on, near=near, **kw)
    settings = app_settings()
    settings.setValue("view/annotations", True)
    settings.setValue("view/references", True)
    w = MainWindow()
    w._qtbot = qtbot  # for _shot
    qtbot.addWidget(w)
    w.show()
    qtbot.waitExposed(w)
    w.open_project(root)
    qtbot.waitUntil(lambda: w.controller.service is not None and w.viewer.core is not None, timeout=60000)
    core = w.viewer.core
    ann = core.annotations
    qtbot.waitUntil(lambda: "origin" in ann.drawn["primary"] and len(ann.drawn["references"]) == len(START)
                    and not w._first_load, timeout=60000)
    w.resize(1500, 950)
    core.fit()
    qtbot.wait(300)
    _zoom(w, qtbot, [n for n, *_ in START], margin=10.0)
    qtbot.wait(100)
    out = evidence_dir / "constrain"

    # one reference: the bar says to pick a second
    w.viewer.clear_selection()
    _click_mark(w, qtbot, "reference:point_1")
    assert w.selection_bar.pair is not None and "click another reference" in w.selection_bar.why.text()
    _shot(w, out / "pair-0-one-selected.png")

    # point and the Origin: Coincident (and a distance); the point goes to the origin
    _pair(w, qtbot, "reference:point_1", "reference:origin", ["coincident", "symmetric", "distance"], out / "pair-1-point-origin.png")
    _apply(w, qtbot, "coincident")
    assert _refs(w)["point_1"]["origin"] == pytest.approx([0, 0, 0], abs=1e-6)
    assert _refs(w)["point_1"]["status"] == "fixed"
    assert core.marks == ["reference:point_1", "reference:origin"]  # still selected: the bar shows it added
    assert not w.selection_bar.pair_buttons["coincident"].isEnabled()
    _shot(w, out / "pair-1-point-origin-applied.png")

    # a point and a line: On line, Midpoint
    _pair(w, qtbot, "reference:point_2", "reference:line_1", ["coincident", "midpoint", "distance"],
          out / "pair-2-point-line.png")
    _apply(w, qtbot, "midpoint")
    refs = _refs(w)
    assert refs["point_2"]["origin"] == pytest.approx(_mid(refs["line_1"]), abs=1e-6)
    _shot(w, out / "pair-2-midpoint-applied.png")

    # two lines: Parallel, Perpendicular, Collinear, Equal length, and an angle
    _pair(w, qtbot, "reference:line_1", "reference:line_2", ["parallel", "perpendicular", "coincident", "equal",
                                                             "symmetric", "angle"], out / "pair-3-line-line.png")
    _apply(w, qtbot, "equal")
    refs = _refs(w)
    assert refs["line_1"]["length"] == pytest.approx(refs["line_2"]["length"], abs=1e-6)
    _shot(w, out / "pair-3-equal-applied.png")

    # a line and the Front plane: Parallel, Perpendicular, In plane
    _pair(w, qtbot, "reference:line_2", "reference:front", ["parallel", "perpendicular", "coincident", "angle"],
          out / "pair-4-line-front.png")
    _apply(w, qtbot, "parallel")
    assert abs(_dir(_refs(w)["line_2"])[1]) == pytest.approx(0, abs=1e-6)  # along X: square to Front's normal
    _shot(w, out / "pair-4-parallel-applied.png")

    # two lines again: Perpendicular
    _pair(w, qtbot, "reference:line_3", "reference:line_2", ["parallel", "perpendicular", "coincident", "equal",
                                                             "symmetric", "angle"])
    _apply(w, qtbot, "perpendicular")
    refs = _refs(w)
    assert sum(a * b for a, b in zip(_dir(refs["line_3"]), _dir(refs["line_2"]), strict=True)) == pytest.approx(
        0, abs=1e-6)
    _shot(w, out / "pair-5-perpendicular-applied.png")

    # two axes: Concentric
    _pair(w, qtbot, "reference:axis_1", "reference:axis_2", ["parallel", "perpendicular", "coaxial", "symmetric",
                                                             "distance", "angle"], out / "pair-6-axis-axis.png")
    _apply(w, qtbot, "coaxial")
    refs = _refs(w)
    assert refs["axis_1"]["origin"][:2] == pytest.approx(refs["axis_2"]["origin"][:2], abs=1e-6)
    _shot(w, out / "pair-6-concentric-applied.png")

    # a tilting plane and the Front plane: Parallel turns it upright
    _pair(w, qtbot, "reference:plane_1", "reference:front", ["parallel", "perpendicular", "coincident", "symmetric",
                                                          "angle"],
          out / "pair-7-plane-front.png")
    _apply(w, qtbot, "parallel")
    assert abs(_refs(w)["plane_1"]["z"][1]) == pytest.approx(1, abs=1e-6)
    _shot(w, out / "pair-7-plane-parallel-applied.png")

    # a line's end and the Origin: the end is a point (Coincident)
    _pair(w, qtbot, "reference:line_1/end", "reference:origin", ["coincident", "symmetric", "distance"],
          out / "pair-8-line-end-origin.png")
    _apply(w, qtbot, "coincident")
    assert _refs(w)["line_1"]["ends"][1] == pytest.approx([0, 0, 0], abs=1e-6)
    assert 'reference("line_1", "end")' in _text(root)
    _shot(w, out / "pair-8-line-end-applied.png")

    # Distance…: an axis and the Right plane, typed in, places the axis
    bar = _pair(w, qtbot, "reference:axis_1", "reference:right", ["parallel", "perpendicular", "coincident",
                                                                  "distance", "angle"])
    bar.pair_buttons["distance"].click()
    assert bar.value.isVisible() and bar.add.isVisible()
    bar.value.setText("12")
    _shot(w, out / "pair-9-distance-typed.png")
    bar.add.click()
    qtbot.waitUntil(lambda: not bar.value.isVisible(), timeout=60000)  # added: the pair is selected again
    qtbot.waitUntil(lambda: any(d["name"] == "distance_1" for d in w.assembly["annotations"]["dimensions"]),
                    timeout=60000)
    refs = _refs(w)
    assert abs(refs["axis_1"]["origin"][0]) == pytest.approx(12, abs=1e-6)
    assert refs["axis_2"]["origin"][:2] == pytest.approx(refs["axis_1"]["origin"][:2], abs=1e-6)  # concentric still

    # Angle…: a line and the Right plane, typed in, turns the line
    bar = _pair(w, qtbot, "reference:line_1", "reference:right", ["parallel", "perpendicular", "coincident", "angle"])
    bar.pair_buttons["angle"].click()
    bar.value.setText("30")
    bar.add.click()
    qtbot.waitUntil(lambda: not bar.value.isVisible(), timeout=60000)  # added: the pair is selected again
    qtbot.waitUntil(lambda: any(d["name"] == "angle_1" for d in w.assembly["annotations"]["dimensions"]),
                    timeout=60000)
    d = next(d for d in w.assembly["annotations"]["dimensions"] if d["name"] == "angle_1")
    assert d["status"] == "ok" and d["value"] == pytest.approx(30, abs=1e-4)
    assert abs(_dir(_refs(w)["line_1"])[0]) == pytest.approx(math.sin(math.radians(30)), abs=1e-6)
    _shot(w, out / "pair-10-angle-applied.png")

    # the Origin and a primary plane: both fixed, only what holds now
    _pair(w, qtbot, "reference:origin", "reference:top", ["coincident"], out / "pair-11-origin-top.png")
    assert "✓" in w.selection_bar.pair_buttons["coincident"].text()

    # neither the Origin nor a line's end is deleted or renamed: their menus only hide them (a line's end, its line)
    w.delete_annotation("reference:origin")
    assert [a.text() for a in w.annotation_menu("reference:origin", None).actions()] == ["Hide Origin"]
    assert [a.text() for a in w.annotation_menu("reference:line_1/end", None).actions()] == ["Hide line_1"]

    # a third click starts a new pair
    _click_mark(w, qtbot, "reference:point_2")
    assert core.marks == ["reference:point_2"]
    assert all(c["status"] == "ok" for c in _cons(w).values())
    w.close()

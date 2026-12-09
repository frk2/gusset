"""Sketch on a picked plane (requested by Faraz on 2026-12-08, Scratchpad mockup "Sketch on a picked plane", all four
answers A): with Point, Axis or Line the first click picks a primary plane and locks it; the other primary planes hide
(their traces on it stay) and the view turns square to it (Axis: to the iso view, so an axis square to the plane is a
line, not a dot). Every click after adds on that plane: a point or axis at
once, snapped to what crosses the plane (the origin, an axis or line that pierces it, a plane that cuts it) and held
coincident with it. Point, Axis and Line share the plane; Esc ends a chain, then leaves the plane (the view turns
back), then ends the tool. Plane picks its plane and hides the others but keeps the 3D view."""

import math

import pytest

from gusset.app.capture import capture_window
from gusset.app.settings import app_settings
from tests.ui.test_empty_project_references import _empty_project
from tests.ui.test_reference_tool_ui import ISO, _lock, _looks_along, _refs, _text

pytestmark = pytest.mark.gl
RAISED: list[str] = []

ASSEMBLY = """from gusset.assembly import *

ASSEMBLY = Assembly("Sketch")

# reference geometry: points, axes, planes and lines placed from the primary planes
ASSEMBLY.axis("axis_1", "top", near=(30, 20))
ASSEMBLY.plane("plane_1", "right", near=40)
ASSEMBLY.line("line_1", "front", near=((-40, -10), (-20, 30)))
"""


def _cons(w):
    return {c["name"]: c for c in (w.assembly or {}).get("annotations", {}).get("constraints", [])}


def _px(w, xyz, dx=0, dy=0):
    pt = w.viewer.point_to_widget("", xyz)
    return pt.x() + dx, pt.y() + dy


def _hover(w, xyz, dx=0, dy=0):
    w.viewer.hover_at(*_px(w, xyz, dx, dy))
    return w.viewer.core.reftool.snap


def _shot(qtbot, w, path):
    """A picture once the bar has laid out its new text (a longer snap label widens it on the next event)."""
    qtbot.wait(50)
    capture_window(w, w.viewer, path)


def _add(qtbot, w, xyz, name, dx=0, dy=0):
    """A click (where the last hover snapped) adds ``name`` at once."""
    w.viewer.click_at(*_px(w, xyz, dx, dy))
    try:
        qtbot.waitUntil(lambda: name in _refs(w), timeout=60000)
    except Exception as exc:
        from gusset.activity import LOG

        errors = [f"{e.message}: {e.detail}" for e in LOG.entries() if e.level == "error"][-3:]
        raise AssertionError(f"{name} not added; the status bar: {w.statusBar().currentMessage()!r}; "
                             f"errors: {errors}; refs: {sorted(_refs(w))}; errors raised: {RAISED[-3:]}") from exc
    return _refs(w)[name]


@pytest.mark.pr_ui
def test_sketch_on_a_picked_plane(qtbot, tmp_path, evidence_dir):
    from gusset.activity import LOG

    start = LOG.seq  # earlier tests in the same run leave their own errors in the log
    root = _empty_project(tmp_path / "sketch")
    (root / "assembly.py").write_text(ASSEMBLY, encoding="utf-8")
    settings = app_settings()
    settings.setValue("view/annotations", True)
    settings.setValue("view/references", True)
    from gusset.app.window import MainWindow

    w = MainWindow()
    w.controller.errorRaised.connect(RAISED.append)
    qtbot.addWidget(w)
    w.show()
    qtbot.waitExposed(w)
    w.open_project(root)
    qtbot.waitUntil(lambda: w.viewer.core is not None and "line_1" in _refs(w) and not w._first_load, timeout=60000)
    w.resize(1500, 950)
    core = w.viewer.core
    core.fit()
    qtbot.wait(300)
    ann, tool, bar = core.annotations, core.reftool, w.reference_bar
    h = ann.primary_half
    iso = _looks_along(w)
    out = evidence_dir / "sketch"

    # Point: hovering Top lights it; the click picks it, Front and Right hide (dotted traces stay), the view turns
    w.reference_actions["point"].trigger()
    assert "pick a plane, Top, Front or Right" in bar.label.text() and not bar.plane_chip.isVisible()
    w.viewer.hover_at(*_px(w, (0.5 * h, 0.7 * h, 0)))
    assert tool.hover == "top" and "hover:top" in tool.drawn
    _shot(qtbot, w, out / "point-1-pick-top.png")
    _lock(w, (0.5 * h, 0.7 * h, 0), "top")
    assert _looks_along(w) == [0, 0, -1]
    assert sorted(ann.drawn["primary"]) == ["origin", "top", "trace:front", "trace:right"]
    assert bar.plane_chip.isVisible() and bar.plane_chip.text().startswith("Top (XY)")
    # axis_1 (square to Top, seen end-on) and line_1 cross it: each crossing is marked
    assert sorted(tool.crossings()) == [pytest.approx([-35, 0, 0], abs=1e-6), pytest.approx([30, 20, 0], abs=1e-6)]
    assert tool.drawn.count("crossing") == 2
    _shot(qtbot, w, out / "point-2-locked-square-on.png")

    # the origin: a click adds a point held there
    snap = _hover(w, (0, 0, 0), 3, -2)
    assert snap["marker"] == "vertex" and snap["join"] == {"reference": "origin"}, snap
    assert "coincident with <b>Origin" in bar.label.text() and "snap:vertex" in tool.drawn
    _shot(qtbot, w, out / "point-3-snap-origin.png")
    p = _add(qtbot, w, (0, 0, 0), "point_1", 3, -2)
    assert p["origin"] == pytest.approx([0, 0, 0], abs=1e-6)
    assert 'ASSEMBLY.constrain("coincident_1", "coincident", reference("point_1"), reference("origin"))' in _text(root)

    # an axis that pierces Top (square to it, seen end-on): where it pierces
    snap = _hover(w, (30, 20, 0), 2, 2)
    assert snap["marker"] == "axis" and snap["join"] == {"reference": "axis_1"} and snap["uv"] == (30.0, 20.0), snap
    _shot(qtbot, w, out / "point-4-snap-axis.png")
    p = _add(qtbot, w, (30, 20, 0), "point_2", 2, 2)
    assert p["origin"] == pytest.approx([30, 20, 0], abs=1e-6)

    # a line on Front that crosses Top: where it pierces it
    snap = _hover(w, (-35, 0, 0), 2, -3)
    assert snap["marker"] == "axis" and snap["join"] == {"reference": "line_1"} and snap["uv"] == (-35.0, 0.0), snap
    _shot(qtbot, w, out / "point-5-snap-line.png")
    p = _add(qtbot, w, (-35, 0, 0), "point_3", 2, -3)
    assert p["origin"] == pytest.approx([-35, 0, 0], abs=1e-6)

    # a reference plane that cuts Top: on its trace, sliding along it
    snap = _hover(w, (40, -20, 0), 3, 0)
    assert snap["marker"] == "trace" and snap["join"] == {"reference": "plane_1"} and snap["free"] == 1, snap
    assert snap["uv"] == (40.0, -20.0) and "slides along it" in bar.label.text()
    _shot(qtbot, w, out / "point-6-snap-plane-trace.png")
    p = _add(qtbot, w, (40, -20, 0), "point_4", 3, 0)
    assert p["origin"][0] == pytest.approx(40, abs=1e-6)

    # the hidden Front plane: its trace on Top (the X axis)
    snap = _hover(w, (15, 0, 0), 0, 3)
    assert snap["marker"] == "trace" and snap["join"] == {"reference": "front"}, snap
    assert "coincident with <b>Front plane" in bar.label.text()
    p = _add(qtbot, w, (15, 0, 0), "point_5", 0, 3)
    assert p["origin"][1] == pytest.approx(0, abs=1e-6) and p["free"] == 1
    cons = _cons(w)
    assert len(cons) == 5 and all(c["status"] == "ok" for c in cons.values()), cons
    # each coincident's ≡ badge sits beside its point, up and to the side on screen, never over the dot
    spots = w.viewer.core.annotations._spots
    assert len(spots) == 5, spots
    for name in ("point_1", "point_2", "point_3", "point_4", "point_5"):
        dot = w.viewer.point_to_widget("", _refs(w)[name]["origin"])
        near = min(spots, key=lambda q: math.dist(q, _refs(w)[name]["origin"]))
        badge = w.viewer.point_to_widget("", near)
        assert badge.x() - dot.x() >= 8 and dot.y() - badge.y() >= 8, (name, dot, badge)

    # Axis shares the locked plane, seen in iso: square to Top, through the origin; along axis_1 (square to Top too);
    # in plane_1
    w.reference_actions["axis"].trigger()
    assert tool.kind == "axis" and tool.plane == "top" and _looks_along(w) == ISO
    assert bar.direction["normal"].isChecked() and bar.direction["x"].isVisible()
    snap = _hover(w, (0, 0, 0), -3, 2)  # point_1 is there too: either holds it there
    assert snap["join"] in ({"reference": "origin"}, {"reference": "point_1"}), snap
    assert "coincident with <b>" in bar.label.text()
    assert "preview:axis" in tool.drawn
    _shot(qtbot, w, out / "axis-1-snap-origin.png")
    a = _add(qtbot, w, (0, 0, 0), "axis_2", -3, 2)
    assert a["origin"][:2] == pytest.approx([0, 0], abs=1e-6) and a["status"] == "fixed"
    _hover(w, (30, 20, 0), -2, -2)
    _shot(qtbot, w, out / "axis-2-snap-axis.png")
    a = _add(qtbot, w, (30, 20, 0), "axis_3", -2, -2)
    assert a["origin"][:2] == pytest.approx([30, 20], abs=1e-6)
    # on plane_1's trace, clear of the axes through (30, 20) and the origin, drawn upright in iso
    snap = _hover(w, (40, -15, 0), -3, 0)
    assert snap["marker"] == "trace" and snap["join"] == {"reference": "plane_1"}, snap
    _shot(qtbot, w, out / "axis-3-snap-plane-trace.png")
    a = _add(qtbot, w, (40, -15, 0), "axis_4", -3, 0)
    assert a["origin"][0] == pytest.approx(40, abs=1e-6)
    cons = _cons(w)
    assert len(cons) == 8 and all(c["status"] == "ok" for c in cons.values()), cons
    # an axis in Top (along X) through the origin
    bar.direction["x"].click()
    assert tool.along == "x"
    snap = _hover(w, (0, 0, 0), 2, 3)
    assert snap["join"] in ({"reference": "origin"}, {"reference": "point_1"}), snap
    a = _add(qtbot, w, (0, 0, 0), "axis_5", 2, 3)
    assert 'ASSEMBLY.axis("axis_5", "top", along="x"' in _text(root)
    bar.direction["normal"].click()
    w.viewer.hover_at(5, 5)
    _shot(qtbot, w, out / "axis-4-added.png")

    # Line shares it too, square-on again: a chain from the origin to point_2, ended by a double-click
    w.reference_actions["line"].trigger()
    assert tool.kind == "line" and tool.plane == "top" and "click its first point" in bar.label.text()
    assert _looks_along(w) == [0, 0, -1]
    _hover(w, (0, 0, 0), 2, 2)
    w.viewer.click_at(*_px(w, (0, 0, 0), 2, 2))
    snap = _hover(w, (30, 20, 0), 2, 2)
    assert snap["join"] is not None
    w.viewer.click_at(*_px(w, (30, 20, 0), 2, 2))
    snap = _hover(w, (40, 0, 0), 2, 2)  # where plane_1 and Front cut Top: the first of the two
    assert "coincident with <b>" in bar.label.text(), (bar.label.text(), snap)
    _shot(qtbot, w, out / "line-1-chain.png")
    w.viewer.double_click_at(*_px(w, (40, 0, 0), 2, 2))
    qtbot.waitUntil(lambda: "line_3" in _refs(w), timeout=60000)

    # Esc leaves Top: the planes come back and the view turns back; Esc again ends the tool
    w.viewer.setFocus()
    w._escape()
    assert tool.kind == "line" and tool.plane is None and _looks_along(w) == iso
    assert sorted(ann.drawn["primary"]) == ["front", "origin", "right", "top"]
    w._escape()
    assert tool.kind is None and not bar.isVisible()

    # Plane: Front picked, Top and Right hide, the view stays 3D; Add writes it and the planes come back
    w.reference_actions["plane"].trigger()
    _lock(w, (-0.5 * h, 0, 0.6 * h), "front")
    assert _looks_along(w) == iso and sorted(ann.drawn["primary"]) == ["front", "origin", "trace:right", "trace:top"]
    _shot(qtbot, w, out / "plane-1-front-picked.png")
    bar.add.click()
    qtbot.waitUntil(lambda: "plane_2" in _refs(w), timeout=60000)
    qtbot.waitUntil(lambda: sorted(ann.drawn["primary"]) == ["front", "origin", "right", "top"], timeout=10000)
    w.set_reference_tool(None)
    errors = [f"{e.message}\n{e.detail}" for e in LOG.since(start) if e.level == "error"]
    assert not errors, errors
    w.close()


@pytest.mark.pr_ui
def test_axis_sees_its_plane_in_iso(qtbot, tmp_path, evidence_dir):
    """Axis turns the view to iso on the plane it locks, Top, Front or Right, so an axis square to the plane is a line,
    not a dot (requested by Faraz on 2026-12-08). Switching to Point or Line on the same plane turns it square-on, and
    back to Axis turns it to iso again; Esc turns back to the view from before."""
    from gusset.activity import LOG
    from gusset.app.window import MainWindow

    start = LOG.seq
    root = _empty_project(tmp_path / "axis-iso")
    (root / "assembly.py").write_text(ASSEMBLY, encoding="utf-8")
    settings = app_settings()
    settings.setValue("view/annotations", True)
    settings.setValue("view/references", True)
    w = MainWindow()
    qtbot.addWidget(w)
    w.show()
    qtbot.waitExposed(w)
    w.open_project(root)
    qtbot.waitUntil(lambda: w.viewer.core is not None and "line_1" in _refs(w) and not w._first_load, timeout=60000)
    w.resize(1500, 950)
    core = w.viewer.core
    core.fit()
    qtbot.wait(300)
    ann, tool, bar = core.annotations, core.reftool, w.reference_bar
    h = ann.primary_half
    before = _looks_along(w)
    out = evidence_dir / "axis-iso"
    w.reference_actions["axis"].trigger()
    assert "pick a plane, Top, Front or Right" in bar.label.text() and "seen in iso" in bar.label.text()
    # (where the click picks the plane in the view before, where it adds the axis, where the next one previews)
    for n, (on, pick, at, nxt) in enumerate((("top", (0.5 * h, 0.7 * h, 0), (-25, -25, 0), (-25, 25, 0)),
                                             ("front", (-0.5 * h, 0, 0.6 * h), (20, 0, 25), (-20, 0, -25)),
                                             ("right", (0, 0.6 * h, 0.6 * h), (0, -25, 25), (0, 25, -25))), start=2):
        _lock(w, pick, on)
        assert _looks_along(w) == ISO, on
        assert sorted(ann.drawn["primary"]) == sorted(["origin", on] + [f"trace:{o}" for o in ("top", "front", "right")
                                                                        if o != on])
        snap = _hover(w, at)
        assert snap["join"] is None and "preview:axis" in tool.drawn, (on, snap)
        a = _add(qtbot, w, at, f"axis_{n}")
        assert a["origin"] == pytest.approx(list(at), abs=1.5) and f'ASSEMBLY.axis("axis_{n}", "{on}"' in _text(root)
        _hover(w, nxt)  # the next axis previewed beside it
        assert "preview:axis" in tool.drawn
        _shot(qtbot, w, out / f"axis-{on}.png")
        if on != "right":
            w.viewer.setFocus()
            w._escape()  # leaves the plane: the view from before
            assert tool.kind == "axis" and tool.plane is None and _looks_along(w) == before

    # Right stays locked: Point turns the view square to it, Line keeps it square, Axis turns it to iso again
    w.reference_actions["point"].trigger()
    assert tool.kind == "point" and tool.plane == "right" and _looks_along(w) == [-1, 0, 0]
    w.reference_actions["line"].trigger()
    assert tool.kind == "line" and tool.plane == "right" and _looks_along(w) == [-1, 0, 0]
    w.reference_actions["axis"].trigger()
    assert tool.kind == "axis" and tool.plane == "right" and _looks_along(w) == ISO
    w.viewer.setFocus()
    w._escape()
    assert tool.plane is None and _looks_along(w) == before
    w._escape()
    assert tool.kind is None and not bar.isVisible()
    errors = [f"{e.message}\n{e.detail}" for e in LOG.since(start) if e.level == "error"]
    assert not errors, errors
    w.close()

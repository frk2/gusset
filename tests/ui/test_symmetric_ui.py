"""Symmetric: two references (points, lines, axes, planes) mirrored about a plane, axis or line, three picks
(decided with Faraz on 2026-12-08, Scratchpad mockup "Symmetric constraint", both answers A). The selection bar's
⇋ Symmetric… waits for a click on the mirror and adds it at once; three selected with Ctrl offer it too; the
Dimension bar's chip makes the third pick the mirror. The solver moves the references so they mirror."""

import math

import pytest

from gusset.app.settings import app_settings
from tests.ui.test_constrain_pair_ui import _click_mark, _cons, _shot
from tests.ui.test_empty_project_references import _empty_project
from tests.ui.test_reference_tool_ui import _refs, _text, _zoom

pytestmark = pytest.mark.gl

START = [  # (name, kind, on, near, along/about)
    ("point_1", "point", "top", (35, 20), {}),
    ("point_2", "point", "top", (-20, 12), {}),
    ("plane_1", "plane", "right", 8, {}),
    ("line_1", "line", "top", ((-50, -15), (-15, -40)), {}),
    ("line_2", "line", "top", ((12, -25), (48, -8)), {}),
    ("axis_1", "axis", "top", (2, -20), {"along": "y"}),
    ("point_3", "point", "top", (-35, 45), {}),
    ("point_4", "point", "top", (-10, 30), {}),
]


def _shot_top(w, path):
    """The solved result seen from above (the references lie on the Top plane), then back to the iso view."""
    from OCP.V3d import V3d_TypeOfOrientation

    core = w.viewer.core
    eye = core.view.Camera().Direction()
    core.view.SetProj(V3d_TypeOfOrientation.V3d_Zpos)
    _shot(w, path)
    core.view.SetProj(-eye.X(), -eye.Y(), -eye.Z())
    core.redraw()


def _mirror_plane(p, o, n):
    t = sum((p[i] - o[i]) * n[i] for i in range(3))
    return [p[i] - 2 * t * n[i] for i in range(3)]


def _mirror_axis(p, o, d):
    t = sum((p[i] - o[i]) * d[i] for i in range(3))
    return [2 * (o[i] + t * d[i]) - p[i] for i in range(3)]


def _open(qtbot, tmp_path, kernel):
    from gusset.app.window import MainWindow
    from gusset.service import ProjectService

    root = _empty_project(tmp_path / "symmetric")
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
    ann = w.viewer.core.annotations
    qtbot.waitUntil(lambda: "origin" in ann.drawn["primary"] and len(ann.drawn["references"]) == len(START)
                    and not w._first_load, timeout=60000)
    w.resize(1500, 950)
    w.viewer.core.fit()
    qtbot.wait(300)
    _zoom(w, qtbot, [n for n, *_ in START], margin=10.0)
    qtbot.wait(100)
    return w, root


def _symmetric_by_bar(w, qtbot, a, b, mirror, out, stem):
    """Select ``a``, plain click ``b``, Symmetric…, then click ``mirror``: the constraint is added at once."""
    core = w.viewer.core
    bar = w.selection_bar
    w.select_annotation(None)
    w.viewer.clear_selection()
    _click_mark(w, qtbot, a)
    _click_mark(w, qtbot, b)
    assert core.marks == [a, b] and "symmetric" in bar.pair_buttons, bar.text()
    assert bar.pair_buttons["symmetric"].text().endswith("Symmetric…")
    _shot(w, out / f"{stem}-1-pair.png")
    bar.pair_buttons["symmetric"].click()
    assert w.symmetric_pending and core.mirror_pick
    assert "click a plane, axis or line" in bar.why.text()
    assert [k for k, btn in bar.pair_buttons.items() if btn.isVisible()] == ["symmetric"]
    _shot(w, out / f"{stem}-2-pick-mirror.png")
    before = set(_cons(w))
    _click_mark(w, qtbot, mirror)
    assert core.marks == [a, b, mirror] and not core.mirror_pick
    qtbot.waitUntil(lambda: len(set(_cons(w)) - before) == 1, timeout=60000)
    name = (set(_cons(w)) - before).pop()
    c = _cons(w)[name]
    assert c["kind"] == "symmetric" and c["status"] == "ok", c
    # the three stay selected: the bar shows it added
    qtbot.waitUntil(lambda: "symmetric" in bar.pair_buttons and not bar.pair_buttons["symmetric"].isEnabled(),
                    timeout=10000)
    assert bar.pair_buttons["symmetric"].text() == f"⇋ {name}"
    _shot(w, out / f"{stem}-3-solved.png")
    _shot_top(w, out / f"{stem}-4-solved-top.png")
    return c


@pytest.mark.pr_ui
def test_symmetric_three_picks(qtbot, tmp_path, evidence_dir, kernel):
    w, root = _open(qtbot, tmp_path, kernel)
    core = w.viewer.core
    out = evidence_dir / "symmetric"

    # two points about a floating plane parallel to Right: the points and the plane move the least so they mirror
    c = _symmetric_by_bar(w, qtbot, "reference:point_1", "reference:point_2", "reference:plane_1", out, "sym-1-points")
    refs = _refs(w)
    pl = refs["plane_1"]
    assert refs["point_2"]["origin"] == pytest.approx(_mirror_plane(refs["point_1"]["origin"], pl["origin"], pl["z"]),
                                                      abs=1e-6)
    assert c["about"] == "plane_1"
    assert ('ASSEMBLY.constrain("symmetric_1", "symmetric", reference("point_1"), reference("point_2"), '
            'about=reference("plane_1"))') in _text(root)

    # two lines about an axis lying in the Top plane: each end mirrors an end
    _symmetric_by_bar(w, qtbot, "reference:line_1", "reference:line_2", "reference:axis_1", out, "sym-2-lines")
    refs = _refs(w)
    ax = refs["axis_1"]
    mirrored = sorted(_mirror_axis(p, ax["origin"], ax["z"]) for p in refs["line_1"]["ends"])
    got = sorted(refs["line_2"]["ends"])
    for m, g in zip(mirrored, got, strict=True):
        assert g == pytest.approx(m, abs=1e-6)

    # a click on what cannot mirror (a point) cancels Symmetric… and starts a new selection
    w.viewer.clear_selection()
    _click_mark(w, qtbot, "reference:point_3")
    _click_mark(w, qtbot, "reference:point_4")
    w.selection_bar.pair_buttons["symmetric"].click()
    _click_mark(w, qtbot, "reference:point_1")
    assert core.marks == ["reference:point_1"] and not w.symmetric_pending and not core.mirror_pick

    # three selected with Ctrl: the bar offers Symmetric about the plane or axis among them (here already added)
    w.viewer.clear_selection()
    for key in ("reference:plane_1", "reference:point_1", "reference:point_2"):
        core.select_mark(key, True)
    w.viewer._sync_marks()
    w.viewer.selectionChanged.emit(core.selection())
    qtbot.wait(50)
    bar = w.selection_bar
    assert "about plane_1" in bar.count.text() and not bar.pair_buttons["symmetric"].isEnabled()

    # the Dimension tool: two picks, the chip, the mirror (the Front plane) as the third pick
    w.viewer.clear_selection()
    w.act_dimension.setChecked(True)
    for key in ("reference:point_3", "reference:point_4"):
        w._on_annotation_activated(key)
    dbar = w.dimension_bar
    assert "symmetric" in dbar.chip_buttons and dbar.chip_buttons["symmetric"].isVisible()
    _shot(w, out / "sym-3-dimension-two-picks.png")
    dbar.chip_buttons["symmetric"].click()
    assert core.snapper.mirror and "pick a plane, axis or line" in dbar.label.text()
    _shot(w, out / "sym-3-dimension-pick-mirror.png")
    before = set(_cons(w))
    w._on_annotation_activated("reference:front")
    qtbot.waitUntil(lambda: len(set(_cons(w)) - before) == 1, timeout=60000)
    name = (set(_cons(w)) - before).pop()
    assert _cons(w)[name]["status"] == "ok" and _cons(w)[name]["about"] == "Front plane"
    qtbot.waitUntil(lambda: not core.snapper.picks, timeout=10000)
    refs = _refs(w)
    p3, p4 = refs["point_3"]["origin"], refs["point_4"]["origin"]
    assert p4 == pytest.approx([p3[0], -p3[1], p3[2]], abs=1e-6)
    w.act_dimension.setChecked(False)
    w.viewer.clear_selection()
    _shot(w, out / "sym-3-dimension-solved.png")
    _shot_top(w, out / "sym-3-dimension-solved-top.png")

    # every constraint holds
    assert all(c["status"] == "ok" for c in _cons(w).values())
    assert math.isfinite(refs["plane_1"]["origin"][0])
    w.close()

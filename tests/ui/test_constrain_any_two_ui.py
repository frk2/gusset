"""Any two selected entities: a part's faces, edges and vertices pair with each other and with references, and the
selection bar under the view bar's pills offers every constraint of the pair, in place of Bridge, Mate, Mock and Ask
(decided with Faraz on 2026-12-08, Scratchpad mockup "Constrain any two": Q1 A, Q2 A, Q3 A, Q4 B). Vertices are picked
with the view bar's Vertices pill. Between two fixed things a constraint that does not hold now is dashed with ↗: its
click asks the agent (a UI shortcut) to add it and change the model so it holds."""

import shutil

import pytest

from gusset import topology
from gusset.app.settings import app_settings
from tests.conftest import REPO
from tests.ui.helpers import open_window
from tests.ui.test_constrain_pair_ui import _click_mark, _cons

pytestmark = pytest.mark.gl

REFS = [  # (name, kind, on, near, along/about), around the demo bracket
    ("point_1", "point", "top", (75, -60), {}),
    ("axis_1", "axis", "top", (60, 40), {}),
    ("line_1", "line", "top", ((-20, -55), (30, -70)), {}),
    ("plane_1", "plane", "top", (20, 30), {"about": "x"}),
]


def _xyz(p):
    return [p.X(), p.Y(), p.Z()]


def _spots(sub, topo):
    """Points on a face, edge or vertex (the shape's own coordinates) to click it at."""
    from OCP.BRep import BRep_Tool
    from OCP.BRepAdaptor import BRepAdaptor_Curve
    from OCP.TopoDS import TopoDS

    if topo == "vertex":
        return [_xyz(BRep_Tool.Pnt_s(TopoDS.Vertex(sub)))]
    if topo == "edge":
        c = BRepAdaptor_Curve(TopoDS.Edge(sub))
        a, b = c.FirstParameter(), c.LastParameter()
        return [_xyz(c.Value(a + f * (b - a))) for f in (0.5, 0.35, 0.65, 0.2, 0.8)]
    from OCP.BRepAdaptor import BRepAdaptor_Surface
    from OCP.BRepClass import BRepClass_FaceClassifier
    from OCP.BRepTools import BRepTools
    from OCP.gp import gp_Pnt2d
    from OCP.TopAbs import TopAbs_IN

    face = TopoDS.Face(sub)
    u0, u1, v0, v1 = BRepTools.UVBounds_s(face)
    surf = BRepAdaptor_Surface(face)
    out = []
    for fu in (0.5, 0.3, 0.7, 0.15, 0.85):
        for fv in (0.5, 0.3, 0.7, 0.15, 0.85):
            u, v = u0 + fu * (u1 - u0), v0 + fv * (v1 - v0)
            if BRepClass_FaceClassifier(face, gp_Pnt2d(u, v), 1e-6).State() == TopAbs_IN:
                out.append(_xyz(surf.Value(u, v)))
    return out


def _click_sub(w, qtbot, name, topo, pred, toggle=False):
    """Click a face, edge or vertex of ``name`` that ``pred(sub)`` accepts and the view shows (the first of them a
    click there detects), as the user clicks it. Returns its index."""
    from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE, TopAbs_VERTEX

    core = w.viewer.core
    item = core.items[name]
    maps = core.snapper.maps(item.shape)
    trsf = item.trsf()
    want = {"face": TopAbs_FACE, "edge": TopAbs_EDGE, "vertex": TopAbs_VERTEX}[topo]
    r = w.viewer.devicePixelRatioF()
    for index in range(1, maps[topo].Extent() + 1):
        sub = maps[topo].FindKey(index)
        if not pred(sub, trsf):
            continue
        from OCP.gp import gp_Pnt

        for local in _spots(sub, topo)[:40]:
            world = gp_Pnt(*local).Transformed(trsf)
            x, y = core.view.Convert(world.X(), world.Y(), world.Z())
            core.context.MoveTo(int(x), int(y), core.view, False)
            if core.mark_at(int(x), int(y)) is not None or not core.context.HasDetectedShape():
                continue
            det = core.context.DetectedShape()
            if det.ShapeType() != want:
                continue
            got, _ = topology.local_subshape(item.shape, det, want, trsf)
            if got != index:
                continue
            w.viewer.hover_at(round(x / r), round(y / r))
            w.viewer.click_at(round(x / r), round(y / r), toggle=toggle)
            qtbot.wait(50)
            return index
    raise AssertionError(f"no {topo} of {name} to click")


def _plane(normal):
    """A plane face whose world normal is along ``normal`` (either way)."""
    from gusset.assembly.frames import FrameError, ref_frame
    from gusset.assembly.pose import frame_trsf, mul, trsf_frame

    def pred(sub, trsf):
        try:
            fr = ref_frame(sub, "face")
        except FrameError:
            return False
        if fr["kind"] != "plane":
            return False
        z = trsf_frame(mul(trsf, frame_trsf(fr)), "plane")["z"]
        return abs(sum(a * b for a, b in zip(z, normal, strict=True))) > 0.999

    return pred


def _upright(sub, trsf):
    """A straight edge along Z (parallel to axis_1)."""
    from gusset.app.dimension_tool import line_ends

    ends = line_ends(sub, trsf)
    if ends is None:
        return False
    d = [b - a for a, b in zip(*ends, strict=True)]
    return abs(d[0]) < 1e-6 and abs(d[1]) < 1e-6


def _any(sub, trsf):
    return True


def _bar(w, offered, mate=None):
    """The pair's bar offers ``offered``; ``mate``: the Mate chip's joint, for faces or edges of two components."""
    bar = w.selection_bar
    assert bar.isVisible() and bar.pair is not None and bar.pair["offer"] is not None, bar.text()
    shown = [k for k, btn in bar.pair_buttons.items() if btn.isVisible()]
    assert shown == offered, bar.text()
    # Q4 B: only the pair's constraints and dimensions, and for two components' faces or edges the Mate chip
    for b in (bar.bridge, bar.mock, bar.ask):
        assert not b.isVisible()
    assert bar.mate_chip.isVisible() == (mate is not None), bar.text()
    if mate:
        assert bar.mate_chip.text() == f"Mate: {mate} ▾"
    assert w.selection_row.isVisible()
    # under the view bar's pills, in the viewport's column
    assert w.selection_row.mapTo(w, w.selection_row.rect().topLeft()).y() >= w.view_bar.mapTo(
        w, w.view_bar.rect().bottomLeft()).y()
    return bar


def _shot(w, path):
    """The window, cropped to the view bar, the selection bar and the viewport."""
    from PySide6.QtCore import QRect
    from PySide6.QtGui import QImage

    from gusset.app.capture import capture_window

    w._qtbot.wait(400)  # the bar's fade in and layout
    full = capture_window(w, w.viewer, path)
    img = QImage(str(full))
    ratio = img.devicePixelRatio() or 1.0
    top = w.view_bar.mapTo(w, w.view_bar.rect().topLeft())
    bottom = w.viewer.mapTo(w, w.viewer.rect().bottomRight())
    rect = QRect(round(top.x() * ratio), round(top.y() * ratio), round((bottom.x() - top.x()) * ratio),
                 round((bottom.y() - top.y()) * ratio))
    img.copy(rect).save(str(full))


@pytest.mark.pr_ui
def test_any_two_entities_offer_their_constraints(qtbot, tmp_path, evidence_dir, kernel):
    from gusset.service import ProjectService

    root = tmp_path / "demo_bracket"
    shutil.copytree(REPO / "examples" / "demo_bracket", root, ignore=shutil.ignore_patterns(".gusset", "exports"))
    service = ProjectService(root, kernel)
    for name, kind, on, near, kw in REFS:
        service.add_reference(name, kind, on, near=near, **kw)
    settings = app_settings()
    settings.setValue("view/annotations", True)
    settings.setValue("view/references", True)
    w = open_window(qtbot, root)
    w._qtbot = qtbot  # for _shot
    qtbot.waitUntil(lambda: bool(w.assembly and w.assembly.get("ok")), timeout=60000)
    core = w.viewer.core
    qtbot.waitUntil(lambda: len(core.annotations.drawn["references"]) == len(REFS) and not w._first_load,
                    timeout=60000)
    w.resize(1500, 950)
    core.fit()
    qtbot.wait(300)
    out = evidence_dir / "constrain-any-two"

    # Q2 A: the Vertices pill (off by default) makes vertices pickable; Edges too
    assert not w.filter_buttons["vertex"].isChecked() and not core.filters["vertex"]
    w.filter_buttons["edge"].click()
    w.filter_buttons["vertex"].click()
    assert core.filters["edge"] and core.filters["vertex"]

    # face ↔ face of two parts (both fixed): every constraint of the pair; what does not hold is dashed, ↗
    w.viewer.clear_selection()
    _click_sub(w, qtbot, "base_plate", "face", _plane((0, 0, 1)))
    assert [r["topology"] for r in core.selection()] == ["face"]
    assert w.selection_bar.bridge.isVisible()  # one face: the usual bar
    _click_sub(w, qtbot, "bracket", "face", _plane((1, 0, 0)))  # Q3 A: a plain click adds it as the second
    assert [(r["component"], r["topology"]) for r in core.selection()] == [("base_plate", "face"), ("bracket", "face")]
    bar = _bar(w, ["parallel", "perpendicular", "coincident", "symmetric", "angle"], mate="Rigid")
    offer = {c["kind"]: c for c in bar.pair["offer"]["constraints"]}
    assert offer["perpendicular"]["holds"] and not offer["perpendicular"].get("agent")
    assert offer["parallel"]["agent"] and "↗" in bar.pair_buttons["parallel"].text()
    assert "✓" in bar.pair_buttons["perpendicular"].text()
    _shot(w, out / "1-face-face.png")
    # ↗: a UI shortcut, the agent adds it and changes the model (never a direct write)
    sent = []
    w.send_shortcut = lambda *a, **k: sent.append((a, k)) or True
    before = set(_cons(w))
    bar.pair_buttons["parallel"].click()
    assert len(sent) == 1 and set(_cons(w)) == before
    (title, tool, args, kind), _kw = sent[0]
    assert tool == "add_constraint" and kind == "constraint" and args["kind"] == "parallel"
    assert args["a"]["component"] == "base_plate" and args["b"]["component"] == "bracket"
    assert "change the model so it holds" in title

    # a third plain click starts a new pair
    _click_sub(w, qtbot, "base_plate", "face", _plane((0, 0, 1)))
    assert len(core.selection()) == 1

    # edge ↔ axis: a straight edge is a line, and the axis moves (direct)
    w.viewer.clear_selection()
    edge = _click_sub(w, qtbot, "base_plate", "edge", _upright)
    _click_mark(w, qtbot, "reference:axis_1")
    bar = _bar(w, ["parallel", "perpendicular", "coincident", "symmetric", "distance", "angle"])
    assert bar.pair_buttons["coincident"].text().endswith("Collinear")
    _shot(w, out / "2-edge-axis.png")
    before = set(_cons(w))
    bar.pair_buttons["coincident"].click()  # one constraint applied from the bar
    qtbot.waitUntil(lambda: len(set(_cons(w)) - before) == 1, timeout=60000)
    c = _cons(w)[(set(_cons(w)) - before).pop()]
    assert c["kind"] == "coincident" and c["status"] == "ok", c
    assert f"base_plate · edge {edge}" in c["refs"][0] and c["refs"][1] == "axis_1"
    qtbot.waitUntil(lambda: "coincident" in bar.pair_buttons and not bar.pair_buttons["coincident"].isEnabled(),
                    timeout=10000)
    assert [r["id"] for r in core.selection()] == [f"base_plate/edge/{edge}", "reference:axis_1"]  # still the pair
    _shot(w, out / "2-edge-axis-collinear-applied.png")

    # vertex ↔ point
    w.viewer.clear_selection()
    _click_sub(w, qtbot, "base_plate", "vertex", _any)
    assert [r["topology"] for r in core.selection()] == ["vertex"]
    _click_mark(w, qtbot, "reference:point_1")
    _bar(w, ["coincident", "symmetric", "distance"])
    _shot(w, out / "3-vertex-point.png")

    # plane ↔ line (references, as before: no Ask now)
    w.viewer.clear_selection()
    _click_mark(w, qtbot, "reference:plane_1")
    _click_mark(w, qtbot, "reference:line_1")
    _bar(w, ["parallel", "perpendicular", "coincident", "angle"])
    _shot(w, out / "4-plane-line.png")
    w.close()

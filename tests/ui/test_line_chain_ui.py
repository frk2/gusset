"""The Line tool draws a chain, as a SolidWorks sketch does: each click on the picked primary plane adds a point and
the line to it, the next line follows the cursor, a point snaps to a vertex on the plane or to a part's edge or face
that crosses it and stays joined to it, and a double-click ends the chain. The chain goes into assembly.py as one
undoable step: one line per segment, each end coincident with the next start (``add_polyline``)."""

import shutil

import pytest
from PySide6.QtCore import Qt

from gusset.app.capture import capture_window
from gusset.app.settings import app_settings
from tests.conftest import REPO
from tests.ui.helpers import open_window

pytestmark = pytest.mark.gl


def _refs(w):
    return {r["name"]: r for r in (w.assembly or {}).get("annotations", {}).get("references", [])}


def _cons(w):
    return {c["name"]: c for c in (w.assembly or {}).get("annotations", {}).get("constraints", [])}


def _text(root):
    return (root / "assembly.py").read_text(encoding="utf-8")


def _wait(qtbot, w, done):
    """Wait for the chain to be written; else say what the status bar said (a refusal says why)."""
    try:
        qtbot.waitUntil(done, timeout=60000)
    except Exception as exc:
        raise AssertionError(f"not written; the status bar: {w.statusBar().currentMessage()!r}") from exc


def _px(w, xyz):
    pt = w.viewer.point_to_widget("", xyz)
    return pt.x(), pt.y()


def _hover(w, xyz):
    w.viewer.hover_at(*_px(w, xyz))
    return w.viewer.core.reftool.snap


def _edge_on(w, item_name, test):
    """A straight edge of the instance ``item_name`` (world ends) that ``test(a, b)`` accepts: (index, a, b)."""
    from OCP.BRep import BRep_Tool
    from OCP.BRepAdaptor import BRepAdaptor_Curve
    from OCP.GeomAbs import GeomAbs_Line
    from OCP.TopAbs import TopAbs_EDGE
    from OCP.TopoDS import TopoDS

    from gusset.geometry import indexed_map

    item = w.viewer.core.items[item_name]
    trsf = item.trsf()
    m = indexed_map(item.shape, TopAbs_EDGE)
    for i in range(1, m.Extent() + 1):
        e = TopoDS.Edge(m.FindKey(i))
        if BRep_Tool.Degenerated_s(e):
            continue
        c = BRepAdaptor_Curve(e)
        if c.GetType() != GeomAbs_Line:
            continue
        a, b = (c.Value(t).Transformed(trsf) for t in (c.FirstParameter(), c.LastParameter()))
        a, b = [a.X(), a.Y(), a.Z()], [b.X(), b.Y(), b.Z()]
        if test(a, b):
            return i, a, b
    raise AssertionError(f"no such edge on {item_name}")


ASSEMBLY = """from gusset.assembly import *

ASSEMBLY = Assembly("Plate")

ASSEMBLY.add("base_plate", ground=True, at=(60, 0, 0))

# reference geometry
ASSEMBLY.point("point_1", "front", near=(70, 40))
"""


def _project(tmp_path):
    """The demo's base plate moved off the origin, so it crosses the Front plane clear of the primary planes, and a
    reference point on Front to join."""
    root = tmp_path / "plate"
    (root / "parts").mkdir(parents=True)
    (root / "components").mkdir()
    shutil.copy(REPO / "examples" / "demo_bracket" / "gusset.toml", root / "gusset.toml")
    shutil.copy(REPO / "examples" / "demo_bracket" / "parts" / "base_plate.py", root / "parts" / "base_plate.py")
    (root / "assembly.py").write_text(ASSEMBLY, encoding="utf-8")
    return root


@pytest.mark.pr_ui
def test_line_chain(qtbot, tmp_path, evidence_dir):
    root = _project(tmp_path)
    settings = app_settings()
    settings.setValue("view/annotations", True)
    settings.setValue("view/references", True)
    w = open_window(qtbot, root, count=1)
    qtbot.waitUntil(lambda: bool(w.assembly and w.assembly.get("ok")) and "point_1" in _refs(w), timeout=60000)
    w.resize(1500, 950)
    core = w.viewer.core
    core.fit()
    qtbot.wait(200)
    tool, bar = core.reftool, w.reference_bar
    h = core.annotations.primary_half

    w.reference_actions["line"].trigger()
    assert tool.kind == "line" and "pick a plane, Top, Front or Right" in bar.label.text() and not bar.add.isVisible()
    # the first click, anywhere on a primary plane's square, picks it and locks it: the view turns square to it
    first = (-0.6 * h, 0, 0.6 * h)
    _hover(w, first)
    assert tool.hover == "front" and "hover:front" in tool.drawn
    w.viewer.click_at(*_px(w, first))
    assert tool.plane == "front" and tool.spec is None and "pick:front" in tool.drawn
    assert "click its first point" in bar.label.text()
    # the first point: nothing here to join
    snap = _hover(w, first)
    assert snap["on"] == "front" and snap["label"] == "", snap
    w.viewer.click_at(*_px(w, first))
    assert tool.spec["on"] == "front" and len(tool.spec["points"]) == 1
    assert "Line on Front (XZ)</b>: first point" in bar.label.text()

    # a part's edge that crosses Front: it lights up and the point goes where it pierces the plane
    index, a, b = _edge_on(w, "base_plate", lambda a, b: abs(a[0] - 100) < 1e-6 and abs(b[0] - 100) < 1e-6
                           and abs(a[2]) < 1e-6 and abs(b[2]) < 1e-6)
    snap = _hover(w, (100, -15, 0))
    assert snap["marker"] == "edge" and snap["uv"] == (100.0, 0.0) and snap["free"] == 0, snap
    assert snap["join"] == {"component": "base_plate", "topology": "edge", "index": index}
    assert "snap-outline" in tool.layer.drawn and "snap:edge" in tool.drawn and "band" in tool.drawn
    assert f"coincident with <b>base_plate · edge {index}" in bar.label.text()
    capture_window(w, w.viewer, evidence_dir / "line-1-edge-hover.png")
    w.viewer.click_at(*_px(w, (100, -15, 0)))
    assert tool.spec["points"][-1] == [100.0, 0.0] and tool.spec["joins"][0]["at"] == 1
    assert "1 line" in bar.label.text() and "chain:1" in tool.drawn

    # a vertex on the plane: the reference point
    snap = _hover(w, (70, 0, 40))
    assert snap["marker"] == "vertex" and snap["uv"] == (70.0, 40.0) and snap["join"] == {"reference": "point_1"}
    assert "coincident with <b>point_1 (reference)" in bar.label.text()
    capture_window(w, w.viewer, evidence_dir / "line-2-vertex-hover.png")
    w.viewer.click_at(*_px(w, (70, 0, 40)))

    # a flat face that crosses the plane: the point slides on the cut
    snap = _hover(w, (40, -15, 8))  # the top face, clear of the bearing bore (x 47 to 73)
    assert snap["marker"] == "face" and snap["free"] == 1 and snap["uv"][1] == pytest.approx(8), snap
    assert "slides along it" in bar.label.text()
    # off the part, then the last point: a double-click there ends the chain
    last = (30, 0, 60)
    snap = _hover(w, last)
    assert snap["label"] == "" and snap["uv"] == (30.0, 60.0)
    w.viewer.click_at(*_px(w, last))
    assert "3 lines" in bar.label.text() and "chain:3" in tool.drawn
    capture_window(w, w.viewer, evidence_dir / "line-3-three-lines.png")
    w.viewer.double_click_at(*_px(w, last))  # the second click of the two is the same point: nothing more added
    assert tool.spec is None and "click its first point" in bar.label.text()
    _wait(qtbot, w, lambda: "line_3" in _refs(w) and "coincident_4" in _cons(w))
    text = _text(root)
    assert 'ASSEMBLY.line("line_1", "front", near=(' in text and "line_4" not in text
    assert 'ASSEMBLY.line("line_2", "front", near=((100, 0), (70, 40)))' in text
    assert f'reference("line_1", "end"), edge("base_plate", {index}' in text
    assert 'reference("line_2", "end"), reference("point_1"))' in text
    cons = _cons(w)
    assert all(cons[f"coincident_{i}"]["status"] == "ok" for i in range(1, 5)), cons
    refs = _refs(w)
    assert refs["line_1"]["ends"][1] == pytest.approx([100, 0, 0]) and refs["line_3"]["ends"][0] == pytest.approx(
        [70, 0, 40])
    assert tool.kind == "line" and w.reference_actions["line"].isChecked()  # on for the next chain
    qtbot.waitUntil(lambda: all(n in core.annotations.drawn["references"] for n in ("line_1", "line_2", "line_3")),
                    timeout=10000)
    capture_window(w, w.viewer, evidence_dir / "line-4-done.png")

    # a new chain: its points join the last chain's ends; Esc ends it, a second Esc ends the tool
    start = refs["line_3"]["ends"][1]
    snap = _hover(w, start)
    assert snap["on"] == "front" and snap["join"] == {"reference": "line_3", "at": "end"}, snap
    w.viewer.click_at(*_px(w, start))
    w.viewer.click_at(*_px(w, (0.6 * h, 0, 0.6 * h)))
    assert len(tool.spec["points"]) == 2, tool.spec
    w.viewer.setFocus()
    qtbot.keyClick(w.viewer, Qt.Key.Key_Escape)
    assert tool.spec is None and tool.kind == "line"
    _wait(qtbot, w, lambda: "line_4" in _refs(w))
    assert 'reference("line_4", "start"), reference("line_3", "end"))' in _text(root)
    assert tool.kind == "line"

    # the same with the mouse's own events: a click, then a double-click on the next point
    from PySide6.QtCore import QPoint

    def mouse(xyz, double=False):
        pos = QPoint(*_px(w, xyz))
        qtbot.mouseMove(w.viewer, pos)
        w.viewer.hover_at(pos.x(), pos.y())  # on Windows a synthetic move may not arrive
        if double:
            qtbot.mouseDClick(w.viewer, Qt.MouseButton.LeftButton, pos=pos)
        else:
            qtbot.mouseClick(w.viewer, Qt.MouseButton.LeftButton, pos=pos)

    mouse((-0.5 * h, 0, -0.5 * h))
    assert tool.spec is not None and len(tool.spec["points"]) == 1
    mouse((-0.2 * h, 0, -0.8 * h))
    mouse((-0.2 * h, 0, -0.8 * h), double=True)
    assert tool.spec is None
    _wait(qtbot, w, lambda: "line_5" in _refs(w))
    assert "line_6" not in _text(root)

    # the viewport's Esc shortcut (which takes the key before the viewer on Windows) does the same: a chain of one
    # point is dropped and the tool stays on; the next Esc leaves the plane, the one after ends the tool
    w.viewer.click_at(*_px(w, (-0.5 * h, 0, 0.5 * h)))
    assert tool.spec is not None
    w._escape()
    assert tool.spec is None and tool.kind == "line" and tool.plane == "front" and "line_6" not in _text(root)
    w._escape()
    assert tool.kind == "line" and tool.plane is None and "pick a plane, Top, Front or Right" in bar.label.text()
    w._escape()
    assert tool.kind is None and not bar.isVisible()
    w.close()

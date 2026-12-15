"""Sketch on any face (requested by Faraz on 2026-12-08, Scratchpad mockup "Sketch on any face", all four answers A):
Point, Axis, Plane and Line pick a part's flat face as their plane, not only Top, Front or Right. Hovering the face
lights it (the part's colour a step brighter), a click locks it: the primary planes hide, their traces on it stay, and
the view turns square to it (Axis: a three-quarter view of it). A click then adds on it, written as
``face("base_plate", n, ...)``, so it follows the face when the part changes. A round face lights nothing."""

import shutil

import pytest

from gusset.app.capture import capture_window
from gusset.app.settings import app_settings
from tests.conftest import REPO
from tests.ui.helpers import open_window

pytestmark = pytest.mark.gl

ASSEMBLY = """from gusset.assembly import *

ASSEMBLY = Assembly("Plate")

ASSEMBLY.add("base_plate", ground=True, at=(60, 0, 0))
"""


def _project(tmp_path):
    """The demo's base plate, moved off the origin so its faces are clear of the primary planes."""
    root = tmp_path / "plate"
    (root / "parts").mkdir(parents=True)
    (root / "components").mkdir()
    shutil.copy(REPO / "examples" / "demo_bracket" / "gusset.toml", root / "gusset.toml")
    shutil.copy(REPO / "examples" / "demo_bracket" / "parts" / "base_plate.py", root / "parts" / "base_plate.py")
    (root / "assembly.py").write_text(ASSEMBLY, encoding="utf-8")
    return root


def _refs(w):
    return {r["name"]: r for r in (w.assembly or {}).get("annotations", {}).get("references", [])}


def _text(root):
    return (root / "assembly.py").read_text(encoding="utf-8")


def _px(w, xyz):
    pt = w.viewer.point_to_widget("", xyz)
    return pt.x(), pt.y()


def _looks_along(w):
    d = w.viewer.core.view.Camera().Direction()
    return [round(d.X(), 6) + 0.0, round(d.Y(), 6) + 0.0, round(d.Z(), 6) + 0.0]


def _shot(qtbot, w, path):
    qtbot.wait(60)
    capture_window(w, w.viewer, path)


def _wait(qtbot, w, done, what):
    try:
        qtbot.waitUntil(done, timeout=60000)
    except Exception as exc:
        raise AssertionError(f"{what} not added; the status bar: {w.statusBar().currentMessage()!r}") from exc


def _face(w, normal, at):
    """The plate's flat face with this outward normal through the world point ``at``: its key."""
    from OCP.TopAbs import TopAbs_FACE

    from gusset.app.dimension_tool import world_frame
    from gusset.assembly.frames import flat_face_frame
    from gusset.geometry import indexed_map

    item = w.viewer.core.items["base_plate"]
    m = indexed_map(item.shape, TopAbs_FACE)
    for i in range(1, m.Extent() + 1):
        fr = flat_face_frame(m.FindKey(i))
        if fr is None:
            continue
        fr = world_frame(item.trsf(), fr)
        off = sum((at[k] - fr["origin"][k]) * fr["z"][k] for k in range(3))
        if fr["z"] == pytest.approx(normal, abs=1e-6) and abs(off) < 1e-6:
            return f"face:base_plate/{i}", i
    raise AssertionError(f"no flat face with normal {normal} through {at}")


def _pick(w, tool, xyz, key):
    w.viewer.hover_at(*_px(w, xyz))
    assert tool.hover == key and f"hover:{key}" in tool.drawn, (tool.hover, tool.drawn)


def _lock(w, tool, xyz, key):
    w.viewer.click_at(*_px(w, xyz))
    assert tool.plane == key, (tool.plane, w.reference_bar.label.text())


def _leave(w, tool):
    w.leave_reference_plane()
    assert tool.plane is None


@pytest.mark.pr_ui
def test_reference_tools_on_a_part_face(qtbot, tmp_path, evidence_dir):
    root = _project(tmp_path)
    settings = app_settings()
    settings.setValue("view/annotations", True)
    settings.setValue("view/references", True)
    w = open_window(qtbot, root, count=1)
    qtbot.waitUntil(lambda: bool(w.assembly and w.assembly.get("ok")), timeout=60000)
    w.resize(1500, 950)
    core = w.viewer.core
    core.fit()
    qtbot.wait(200)
    tool, bar, ann = core.reftool, w.reference_bar, core.annotations
    out = evidence_dir / "sketch-on-face"
    top, top_i = _face(w, [0, 0, 1], (60, 0, 8))
    side, side_i = _face(w, [1, 0, 0], (100, 0, 4))
    front, front_i = _face(w, [0, -1, 0], (60, -30, 4))
    iso = _looks_along(w)

    # Point: the plate's top face lights under the cursor; a click locks it, the primary planes hide (their traces on
    # the face stay), the view looks straight down at it; a click adds a point on it, held by the face
    w.reference_actions["point"].trigger()
    assert "or a flat face" in bar.label.text()
    _pick(w, tool, (75, -15, 8), top)
    _shot(qtbot, w, out / "point-1-hover-face.png")
    _lock(w, tool, (75, -15, 8), top)
    assert _looks_along(w) == [0, 0, -1]
    assert sorted(ann.drawn["primary"]) == ["origin", "trace:front", "trace:right"]  # Top is parallel: no trace
    assert bar.plane_chip.isVisible() and bar.plane_chip.text().startswith(f"base_plate face {top_i}")
    _shot(qtbot, w, out / "point-2-locked.png")
    w.viewer.hover_at(*_px(w, (72, -12, 8)))
    _shot(qtbot, w, out / "point-3-preview.png")
    w.viewer.click_at(*_px(w, (72, -12, 8)))
    _wait(qtbot, w, lambda: "point_1" in _refs(w), "point_1")
    p = _refs(w)["point_1"]
    assert p["origin"][2] == pytest.approx(8) and p["on"]["kind"] == "face" and "error" not in p
    assert f'ASSEMBLY.point("point_1", face("base_plate", {top_i}, type="plane"' in _text(root)
    _shot(qtbot, w, out / "point-4-added.png")

    # Axis shares the face; leaving it, the plate's +X side face is picked: a three-quarter view of it
    w.reference_actions["axis"].trigger()
    assert tool.plane == top
    _leave(w, tool)
    assert _looks_along(w) == pytest.approx(iso, abs=1e-6)
    _pick(w, tool, (100, -12, 4), side)
    _shot(qtbot, w, out / "axis-1-hover-face.png")
    _lock(w, tool, (100, -12, 4), side)
    d = _looks_along(w)
    assert d[0] < -0.5 and d[1] > 0 and d[2] < 0, d  # seen from the face's own side (+X), from above
    _shot(qtbot, w, out / "axis-2-locked.png")
    w.viewer.hover_at(*_px(w, (100, -10, 4)))
    w.viewer.click_at(*_px(w, (100, -10, 4)))
    _wait(qtbot, w, lambda: "axis_1" in _refs(w), "axis_1")
    a = _refs(w)["axis_1"]
    assert a["z"] == pytest.approx([1, 0, 0], abs=1e-6) and a["origin"][0] == pytest.approx(100)
    _shot(qtbot, w, out / "axis-3-added.png")
    _leave(w, tool)

    # Plane on the top face: parallel to it, the 3D view kept; Add writes it a round distance above the face
    w.reference_actions["plane"].trigger()
    _pick(w, tool, (75, -15, 8), top)
    _shot(qtbot, w, out / "plane-1-hover-face.png")
    _lock(w, tool, (75, -15, 8), top)
    assert _looks_along(w) == pytest.approx(iso, abs=1e-6)
    assert "parallel to base_plate face" in bar.label.text() and "preview:plane" in tool.drawn
    _shot(qtbot, w, out / "plane-2-locked.png")
    near = tool.spec["near"]
    bar.add.click()
    _wait(qtbot, w, lambda: "plane_1" in _refs(w), "plane_1")
    pl = _refs(w)["plane_1"]
    assert pl["origin"][2] == pytest.approx(8 + near) and pl["z"] == pytest.approx([0, 0, 1])
    _shot(qtbot, w, out / "plane-3-added.png")

    # Line on the plate's front (-Y) face: square-on, a chain of two clicks and a double-click
    w.reference_actions["line"].trigger()
    _pick(w, tool, (80, -30, 4), front)
    _shot(qtbot, w, out / "line-1-hover-face.png")
    _lock(w, tool, (80, -30, 4), front)
    assert _looks_along(w) == [0, 1, 0]
    _shot(qtbot, w, out / "line-2-locked.png")
    w.viewer.hover_at(*_px(w, (70, -30, 3)))
    w.viewer.click_at(*_px(w, (70, -30, 3)))
    end = _px(w, (90, -30, 5))
    w.viewer.hover_at(*end)
    _shot(qtbot, w, out / "line-3-drawing.png")
    w.viewer.double_click_at(*end)
    _wait(qtbot, w, lambda: "line_1" in _refs(w), "line_1")
    ln = _refs(w)["line_1"]
    assert all(e[1] == pytest.approx(-30) for e in ln["ends"]) and ln["on"]["index"] == front_i
    _shot(qtbot, w, out / "line-4-added.png")
    _leave(w, tool)

    # a round face is not a plane: the bearing bore's wall lights nothing (the iso view looks into it past its +Y rim)
    w.reference_actions["point"].trigger()
    assert tool.plane is None
    from OCP.BRepAdaptor import BRepAdaptor_Surface
    from OCP.GeomAbs import GeomAbs_Cylinder
    from OCP.TopAbs import TopAbs_FACE
    from OCP.TopoDS import TopoDS

    from gusset.geometry import indexed_map

    m = indexed_map(core.items["base_plate"].shape, TopAbs_FACE)
    faces = [BRepAdaptor_Surface(TopoDS.Face(m.FindKey(i))) for i in range(1, m.Extent() + 1)]
    bore = max((s for s in faces if s.GetType() == GeomAbs_Cylinder),
               key=lambda s: s.Cylinder().Radius())
    r = bore.Cylinder().Radius()
    w.viewer.hover_at(*_px(w, (60, r, 5)))  # the far wall, seen through the bore
    assert tool.hover is None or not tool.hover.startswith("face:"), tool.hover
    _shot(qtbot, w, out / "round-face-lights-nothing.png")
    w.set_reference_tool(None)
    w.close()


def _cons(w):
    return {c["name"]: c for c in (w.assembly or {}).get("annotations", {}).get("constraints", [])}


def _geo_click(qtbot, w, xyz, name=None):
    """Hover, then click at ``xyz``; with ``name``, wait for that axis to be added."""
    w.viewer.hover_at(*_px(w, xyz))
    w.viewer.click_at(*_px(w, xyz))
    if name:
        return _added(qtbot, w, name)
    return None


def _added(qtbot, w, name):
    """Wait for axis ``name``, fully held, and drawn: the viewport has its new model before the next hover."""
    _wait(qtbot, w, lambda: name in _refs(w) and _refs(w)[name].get("free") == 0, name)
    qtbot.waitUntil(lambda: name in w.viewer.core.annotations.drawn["references"], timeout=10000)
    qtbot.wait(100)
    return _refs(w)[name]


@pytest.mark.pr_ui
def test_axis_from_geometry(qtbot, tmp_path, evidence_dir, capfd):
    """Axis makes an axis straight from what is clicked, with the constraints that hold it (requested by Faraz on
    2026-12-08, Scratchpad mockup "Axis from geometry", Q5 and Q6 both A): no mode, what is clicked says what is
    meant. A round face adds one on its axis at once; an edge is held, Add takes it alone, a second parallel edge
    makes one midway; a point is held, a second point makes one through both, a flat face one square to it. Esc lets
    go of what is held. Each is fully held (0 DOF)."""
    from gusset.app.reference_tool import geo_role

    root = _project(tmp_path)
    settings = app_settings()
    settings.setValue("view/annotations", True)
    settings.setValue("view/references", True)
    w = open_window(qtbot, root, count=1)
    qtbot.waitUntil(lambda: bool(w.assembly and w.assembly.get("ok")), timeout=60000)
    w.resize(1500, 950)
    core = w.viewer.core
    core.fit()
    qtbot.wait(200)
    tool, bar = core.reftool, w.reference_bar
    out = evidence_dir / "axis-from-geometry"
    w.reference_actions["axis"].trigger()
    assert "a round face, an edge or a point to make one from" in bar.label.text()

    # a round face (the bearing pocket's wall, seen through it): lit, its axis previewed; a click adds it at once
    w.viewer.hover_at(*_px(w, (60, 13, 5)))
    assert geo_role(tool.geo_hover) == "round" and "preview:axis" in tool.drawn, tool.geo_hover
    assert "click to add an axis on its axis" in bar.label.text()
    _shot(qtbot, w, out / "1-round-face-hover.png")
    # The first snap can arrive before the newly shown bar's resize finishes.
    console = capfd.readouterr()
    assert "FBO blitting has failed" not in console.out + console.err
    a = _geo_click(qtbot, w, (60, 13, 5), "axis_1")
    assert a["on"] is None and a["origin"][:2] == pytest.approx([60, 0], abs=1e-5) and abs(a["z"][2]) == pytest.approx(1)
    assert "from geometry" in w.tree.dimension_text("reference:axis_1")
    assert 'ASSEMBLY.constrain("coaxial_1", "coaxial", reference("axis_1"), face("base_plate"' in _text(root)
    _shot(qtbot, w, out / "2-round-face-added.png")

    # two parallel straight edges (the plate's -Y side, its top and bottom edges): one is held, the second makes one
    # midway between them
    edge = (75, -30, 7.6)

    def lower_edge():
        # The exact silhouette can round onto the side face. Aim one pixel outside it,
        # within the edge's pick tolerance, at the current viewport size.
        x, y = _px(w, (75, -30, 0))
        return x, y + 1

    w.viewer.hover_at(*lower_edge())
    assert geo_role(tool.geo_hover) == "line", tool.geo_hover
    w.viewer.click_at(*lower_edge())
    assert len(tool.geo) == 1 and bar.add.isVisible() and "Add</b> one along it" in bar.label.text()
    _shot(qtbot, w, out / "3-edge-held.png")
    w.viewer.hover_at(*_px(w, edge))
    assert geo_role(tool.geo_hover) == "line" and "midway between" in bar.label.text()
    assert "click to add it" in bar.label.text() and not bar.add.isVisible()
    _shot(qtbot, w, out / "4-two-edges-midway-preview.png")
    a = _geo_click(qtbot, w, edge, "axis_2")
    assert abs(a["z"][0]) == pytest.approx(1) and a["origin"][1:] == pytest.approx([-30, 3.75], abs=1e-3), a
    assert any(c["kind"] == "symmetric" for c in _cons(w).values())
    _shot(qtbot, w, out / "5-two-edges-midway-added.png")

    # a straight edge alone: held, then Add: an axis along it
    w.viewer.hover_at(*_px(w, edge))
    w.viewer.click_at(*_px(w, edge))
    assert len(tool.geo) == 1
    bar.add.click()
    a = _added(qtbot, w, "axis_3")
    assert abs(a["z"][0]) == pytest.approx(1) and a["origin"][1:] == pytest.approx([-30, 7.5], abs=1e-3), a
    assert not tool.geo

    # Esc lets go of what is held; the tool stays on
    w.viewer.hover_at(*lower_edge())
    w.viewer.click_at(*lower_edge())
    assert tool.geo
    w._reference_escape()
    assert not tool.geo and tool.kind == "axis"

    # two points (the M5 holes' centres, on the plate's +X side): through both
    c1, c2 = (90, -20, 8), (90, 20, 8)
    w.viewer.hover_at(*_px(w, c1))
    assert geo_role(tool.geo_hover) == "point", tool.geo_hover
    w.viewer.click_at(*_px(w, c1))
    assert "another point" in bar.label.text()
    w.viewer.hover_at(*_px(w, c2))
    _shot(qtbot, w, out / "6-two-points-preview.png")
    a = _geo_click(qtbot, w, c2, "axis_4")
    assert abs(a["z"][1]) == pytest.approx(1) and a["origin"][0] == pytest.approx(90, abs=1e-4)
    assert a["origin"][2] == pytest.approx(8, abs=1e-4)

    # a point, then a flat face: through the point, square to the face
    c3 = (30, -20, 8)
    w.viewer.hover_at(*_px(w, c3))
    w.viewer.click_at(*_px(w, c3))
    face = (75, 12, 8)  # clear of the axes drawn so far (axis_1 stands at (60, 0)), which snap first
    w.viewer.hover_at(*_px(w, face))
    assert geo_role(tool.geo_hover) == "plane" and "square to base_plate · face" in bar.label.text(), bar.label.text()
    _shot(qtbot, w, out / "7-point-face-preview.png")
    a = _geo_click(qtbot, w, face, "axis_5")
    assert abs(a["z"][2]) == pytest.approx(1) and a["origin"][:2] == pytest.approx([30, -20], abs=1e-4)
    assert any(c["kind"] == "perpendicular" for c in _cons(w).values())
    assert "a round face, an edge or a point to make one from" in bar.label.text()  # nothing held now
    _shot(qtbot, w, out / "8-all-added.png")

    # a flat face with nothing held still locks it as the sketch plane, as before
    w.viewer.hover_at(*_px(w, face))
    w.viewer.click_at(*_px(w, face))
    assert tool.plane is not None and tool.plane.startswith("face:base_plate/")
    w.set_reference_tool(None)
    w.close()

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

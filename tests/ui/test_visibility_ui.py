"""Hide anything in the viewport: right-click → Hide on a part, a joint's glyph, a datum, reference, dimension or
constraint; the model tree's eye on every row and section; Isolate; H; Show all hidden. Kept in the project's
.gusset/view.json. A view-bar pill is the big switch for its kind: each row keeps its own eye under it."""

import shutil

import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtWidgets import QMenu

from gusset.app import visibility
from gusset.app.capture import capture_window
from gusset.app.panels import EYE_COLUMN, ISOLATE_COLUMN
from gusset.app.reference_tool import shown_references
from gusset.app.settings import app_settings
from tests.conftest import REPO
from tests.ui.helpers import open_window

pytestmark = pytest.mark.gl


def _menu_picture(w, menu, path) -> None:
    """The window with the open menu drawn where it pops up (a menu is a window of its own)."""
    from PIL import Image

    capture_window(w, w.viewer, path)
    tmp = path.with_suffix(".menu.png")
    menu.grab().save(str(tmp))
    r = w.devicePixelRatioF()
    at = menu.pos() - w.mapToGlobal(w.rect().topLeft())
    with Image.open(path) as base, Image.open(tmp) as top:
        scale = base.width / (w.width() * r)
        top = top.resize((round(top.width * scale), round(top.height * scale)))
        base = base.convert("RGB")
        base.paste(top, (round(at.x() * r * scale), round(at.y() * r * scale)))
        base.save(path)
    tmp.unlink()


def _shown_menu(w, qtbot, name: str) -> QMenu:
    qtbot.waitUntil(lambda: any(m.isVisible() for m in w.findChildren(QMenu, name)), timeout=3000)
    return next(m for m in w.findChildren(QMenu, name) if m.isVisible())


def _click_eye(w, qtbot, key: str) -> None:
    tree = w.tree
    row = tree.eye_rows()[key]
    tree.scrollToItem(row)
    y = tree.visualItemRect(row).center().y()
    x = tree.header().sectionPosition(EYE_COLUMN) + tree.header().sectionSize(EYE_COLUMN) // 2
    qtbot.mouseClick(tree.viewport(), Qt.MouseButton.LeftButton, pos=QPoint(x, y))


def _on_part(w, name: str) -> tuple[int, int]:
    """A widget point (logical pixels) on the part ``name`` with no datum, dimension or glyph over it."""
    from OCP.Bnd import Bnd_Box
    from OCP.BRepBndLib import BRepBndLib
    from OCP.TopLoc import TopLoc_Location

    core = w.viewer.core
    item = core.items[name]
    box = Bnd_Box()
    BRepBndLib.Add_s(item.shape.Moved(TopLoc_Location(item.trsf())), box)
    lo, hi = box.CornerMin(), box.CornerMax()
    r = w.viewer.devicePixelRatioF()
    for t in (0.3, 0.7, 0.2, 0.8, 0.4, 0.6, 0.1, 0.9):
        p = w.viewer.point_to_widget("", [lo.X() + t * (hi.X() - lo.X()), lo.Y() + t * (hi.Y() - lo.Y()),
                                          lo.Z() + t * (hi.Z() - lo.Z())])
        for dx, dy in ((0, 0), (0, 6), (0, -6), (6, 0), (-6, 0), (0, 10), (0, -10), (10, 0), (-10, 0)):
            x, y = p.x() + dx, p.y() + dy
            if core.mark_at(x * r, y * r) is None and core.part_at(x * r, y * r) == name:
                return x, y
    raise AssertionError(f"no clear point on {name}")


@pytest.mark.pr_ui
def test_hide_and_show_anything(qtbot, tmp_path, evidence_dir):
    root = tmp_path / "swingarm"
    shutil.copytree(REPO / "examples" / "swingarm", root, ignore=shutil.ignore_patterns(".gusset", "exports"))
    app_settings().setValue("view/annotations", True)
    app_settings().setValue("view/references", True)
    w = open_window(qtbot, root, count=2)
    qtbot.waitUntil(lambda: bool(w.assembly and w.assembly.get("ok")), timeout=60000)
    core, tree, ann = w.viewer.core, w.tree, w.viewer.core.annotations
    qtbot.waitUntil(lambda: bool(ann.drawn["dimensions"]), timeout=10000)
    w.glyph_button.setChecked(True)  # the joints' glyphs
    assert "axle_spin" in core.glyphs

    # an eye on every row and every section
    keys = ["section:parts", "part:swingarm", "part:axle", "section:joints", "joint:axle_spin", "section:references",
            "reference:origin", "reference:top", "reference:front", "reference:right", "datum:swingarm/pivot",
            "section:dimensions", "dimension:pivot_to_axle", "section:constraints", "constraint:axle_parallel"]
    assert all(tree.eyes.get(k) == "shown" for k in keys), {k: tree.eyes.get(k) for k in keys}

    # right-click on a part in the viewport: Hide, Isolate, Show all hidden
    x, y = _on_part(w, "swingarm")
    assert w.viewer.right_click_at(x, y) == "part:swingarm"
    menu = _shown_menu(w, qtbot, "sceneMenu")
    assert [a.text() for a in menu.actions()] == ["Hide swingarm", "Isolate swingarm", "", "Show all hidden (0)"]
    _menu_picture(w, menu, evidence_dir / "hide-1-right-click-a-part.png")
    next(a for a in menu.actions() if a.text() == "Hide swingarm").trigger()
    menu.close()
    assert "swingarm" not in core.items and "axle" in core.items
    assert "swingarm/pivot" not in ann.drawn["datums"]  # its datums go with it
    assert tree.eyes["part:swingarm"] == "hidden"
    assert visibility.load(root) == {"part:swingarm"}  # the project's .gusset/view.json
    r = w.viewer.devicePixelRatioF()
    assert core.part_at(x * r, y * r) is None  # nothing there to pick
    capture_window(w, w.viewer, evidence_dir / "hide-2-swingarm-hidden.png")
    _click_eye(w, qtbot, "part:swingarm")  # back from the tree
    assert "swingarm" in core.items and tree.eyes["part:swingarm"] == "shown"

    # right-click on a dimension in the viewport: Hide, above what it had
    at = w.viewer.tag_to_widget("dimension:pivot_to_axle")
    assert w.viewer.right_click_at(at.x(), at.y()) == "dimension:pivot_to_axle"
    menu = _shown_menu(w, qtbot, "annotationMenu")
    assert [a.text() for a in menu.actions()][:2] == ["Hide pivot_to_axle", ""]
    menu.close()

    # the eye in each section hides its row's thing
    for key in ("part:axle", "joint:axle_spin", "reference:top", "datum:swingarm/pivot", "dimension:pivot_to_axle",
                "constraint:axle_parallel"):
        _click_eye(w, qtbot, key)
        assert tree.eyes[key] == "hidden", key
    assert "axle" not in core.items and "axle_spin" not in core.glyphs
    assert "top" not in ann.drawn["primary"] and "front" in ann.drawn["primary"]
    assert "swingarm/pivot" not in ann.drawn["datums"] and "swingarm/axle" in ann.drawn["datums"]
    assert not ann.drawn["dimensions"]
    assert not ann.drawn["constraints"]  # axle_on_axis is on the hidden axle: it goes with it
    assert "top" not in dict(shown_references(core))  # no tool picks or snaps to a hidden plane
    # a locked sketch plane only hides more: Top, hidden by the user, leaves no trace on Front
    core.reftool.plane = "front"
    core.show_sketch_plane()
    assert "trace:right" in ann.drawn["primary"] and "trace:top" not in ann.drawn["primary"]
    core.reftool.plane = None
    core.show_sketch_plane()
    tree.scrollToTop()
    capture_window(w, w.viewer, evidence_dir / "hide-3-eye-in-each-section.png")
    _click_eye(w, qtbot, "part:axle")
    assert "axle" in core.items and ann.drawn["constraints"] == ["axle_on_axis"]

    # the pill is the big switch: off, its rows' eyes grey out keeping their own state; on, the hidden stay hidden
    w.annotations_button.click()
    assert tree.eyes["dimension:pivot_to_axle"] == "hidden off"
    assert tree.eyes["constraint:axle_on_axis"] == "shown off"
    assert tree.eyes["section:dimensions"] == "hidden" and tree.eyes["section:constraints"] == "hidden"
    assert not ann.drawn["constraints"]
    _click_eye(w, qtbot, "section:constraints")  # a section's eye is its pill
    assert w.annotations_button.isChecked()
    assert ann.drawn["constraints"] == ["axle_on_axis"] and not ann.drawn["dimensions"]

    # H hides the selection
    assert w.act_hide.shortcut().toString() == "H"
    w.viewer.select_body("swingarm")
    w.act_hide.trigger()
    assert set(core.items) == {"axle"} and tree.eyes["part:swingarm"] == "hidden"

    # Isolate: the one part shows, the others hide
    menu = w.scene_menu("part:axle", None)
    next(a for a in menu.actions() if a.text() == "Isolate axle").trigger()
    assert set(core.items) == {"axle"} and tree.eyes["part:swingarm"] == "hidden"
    assert not ann.drawn["primary"]  # isolation still filters, even with the other part already hidden
    menu = w.scene_menu("part:axle", None)
    assert [a.text() for a in menu.actions()][:3] == ["Hide axle", "Unisolate", ""]
    menu.actions()[1].trigger()
    assert set(core.items) == {"axle"} and "front" in ann.drawn["primary"]
    assert "top" not in ann.drawn["primary"] and tree.isColumnHidden(ISOLATE_COLUMN)

    # a diff shows every part, hidden or not
    w.diff = {"mode": "overlay"}
    w._display()
    assert set(core.items) == {"axle", "swingarm"}
    w.diff = None
    w._display()
    assert set(core.items) == {"axle"}

    # unhide from the tree: the eyes again
    for key in ("part:swingarm", "datum:swingarm/pivot", "reference:top", "dimension:pivot_to_axle"):
        _click_eye(w, qtbot, key)
        assert tree.eyes[key] == "shown", key
    assert "swingarm" in core.items and "top" in ann.drawn["primary"] and ann.drawn["dimensions"]
    assert "swingarm/pivot" in ann.drawn["datums"]
    tree.scrollToTop()
    capture_window(w, w.viewer, evidence_dir / "hide-4-unhidden-from-the-tree.png")

    # the PARTS eye hides every part, each keeping its own
    _click_eye(w, qtbot, "section:parts")
    assert not core.items and tree.eyes["part:axle"] == "shown off"
    _click_eye(w, qtbot, "section:parts")
    assert set(core.items) == {"axle", "swingarm"}

    # right-click on nothing: Show all hidden
    assert w.viewer.right_click_at(3, w.viewer.height() - 3) == ""
    menu = _shown_menu(w, qtbot, "sceneMenu")
    assert [a.text() for a in menu.actions()] == ["Show all hidden (2)"]  # the joint's glyph and a constraint
    next(iter(menu.actions())).trigger()
    menu.close()
    assert not w.hidden and visibility.load(root) == set()
    assert "axle_spin" in core.glyphs and sorted(ann.drawn["constraints"]) == ["axle_on_axis", "axle_parallel"]

    # The icon beside the eye unisolates without selecting the row or changing any saved annotation eyes.
    w.hide(["reference:front"])
    w.scene_menu("part:axle", None).actions()[1].trigger()
    row = tree.instance_rows["axle"]
    assert not tree.isColumnHidden(ISOLATE_COLUMN) and not row.icon(ISOLATE_COLUMN).isNull()
    assert tree.instance_rows["swingarm"].icon(ISOLATE_COLUMN).isNull()
    assert not ann.drawn["primary"] and not ann.drawn["dimensions"]
    assert ann.drawn["constraints"] == ["axle_on_axis"]
    assert visibility.load(root) == {"reference:front", "part:swingarm"}
    tree.scrollToItem(row)
    at = tree.visualRect(tree.indexFromItem(row, ISOLATE_COLUMN)).center()
    qtbot.mouseClick(tree.viewport(), Qt.MouseButton.LeftButton, pos=at)
    assert tree.isColumnHidden(ISOLATE_COLUMN) and w.isolated is None
    assert set(core.items) == {"swingarm", "axle"} and not w.viewer.selection()
    assert ann.drawn["dimensions"] == ["pivot_to_axle"] and len(ann.drawn["constraints"]) == 2
    assert "top" in ann.drawn["primary"] and "front" not in ann.drawn["primary"]
    assert visibility.load(root) == {"reference:front"}
    w.close()

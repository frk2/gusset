"""The model tree's thumbnails (design.md, "Part thumbnails"): each part's and component's row shows a tiny image of
it beside its name, drawn by the kernel from the BREP the viewer shows and kept in the project's cache by the BREP's
hash, so the next open reads them instead of drawing them again. Drawing them is background work: the busy gear does
not turn for it."""

import shutil

import pytest
from PySide6.QtGui import QColor

from gusset.activity import KERNEL, LOG
from tests.conftest import REPO

pytestmark = pytest.mark.gl


def _open(qtbot, root):
    from gusset.app.window import MainWindow

    w = MainWindow()
    qtbot.addWidget(w)
    w.resize(1500, 950)
    w.show()
    qtbot.waitExposed(w)
    w.open_project(root)
    qtbot.waitUntil(lambda: bool(w.assembly and w.assembly.get("ok")) and not w._first_load, timeout=90000)
    return w


def _all_in(w) -> bool:
    return all(w.tree.thumbnail_of(n) is not None for n in w.tree.instance_rows)


@pytest.mark.pr_ui
def test_every_part_row_shows_its_thumbnail_and_reopening_reads_the_cache(qtbot, tmp_path, evidence_dir):
    from gusset.project import shared_cache_dir

    root = tmp_path / "catalog_demo"
    shutil.copytree(REPO / "examples" / "catalog_demo", root, ignore=shutil.ignore_patterns(".gusset", "exports"))
    w = _open(qtbot, root)
    tree = w.tree
    assert tree.instance_rows, "the assembly has instances"
    busy: list[str] = []  # what the kernel runs now, as the busy gear and the Status tab read it, while they draw

    def drawn() -> bool:
        now = LOG.running(KERNEL) or ""
        if "thumbnail" in now:
            busy.append(now)
        return _all_in(w)

    qtbot.waitUntil(drawn, timeout=60000)
    assert not busy, f"drawing thumbnails showed as kernel work: {busy[:3]}"

    folder = shared_cache_dir(root.resolve()) / "thumbnails"
    pngs = sorted(folder.glob("*.png"))
    keys = {k for k in tree.row_thumbs.values() if k}
    assert {str(p) for p in pngs} == keys, (pngs, keys)
    assert tree.thumbs.renders == len(keys)  # each body drawn once, however many instances show it
    size = tree.thumbs.size
    for name in tree.instance_rows:
        img = tree.thumbnail_of(name).toImage()
        assert img.width() >= size and img.height() >= size, name
        opaque = sum(img.pixelColor(x, y).alpha() > 0 for x in range(0, img.width(), 3)
                     for y in range(0, img.height(), 3))
        assert opaque > 10, f"{name}'s thumbnail is empty"
        label = tree.instance_labels[name]
        assert label.contentsMargins().left() == tree.thumb_room
        assert label.contentsMargins().top() == label.contentsMargins().bottom() == 1

    # painted in the row, left of the name, under its transparent label
    name = next(iter(tree.instance_rows))
    tree.scrollToItem(tree.instance_rows[name])
    qtbot.wait(50)
    cell = tree.visualItemRect(tree.instance_rows[name])
    assert cell.left() == 8 and cell.height() >= size
    shot = tree.viewport().grab().toImage()
    scale = shot.devicePixelRatio()

    def pixel(x, y):
        return shot.pixelColor(round(x * scale), round(y * scale))

    background = QColor(pixel(1, cell.center().y()))
    x0, y0 = cell.x(), cell.y() + (cell.height() - size) // 2
    painted = sum(pixel(x0 + dx, y0 + dy) != background for dx in range(2, size - 2, 2)
                  for dy in range(2, size - 2, 2))
    assert painted > 20, "the thumbnail is drawn in its row"
    tree.grab().save(str(evidence_dir / "tree-thumbs.png"))
    w.close()

    # the next open: every image read from the cache, none drawn again
    w2 = _open(qtbot, root)
    qtbot.waitUntil(lambda: _all_in(w2), timeout=30000)
    assert w2.tree.thumbs.renders == 0
    assert sorted(folder.glob("*.png")) == pngs
    w2.close()

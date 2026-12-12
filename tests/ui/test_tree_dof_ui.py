"""The model tree's DOF marks (decided with Faraz on 2026-12-09, Scratchpad mockup "DOF on every held component's
row", A on all four, with his colours): "⚠ floating" in red only for what nothing holds; a jointed component shows its
joint's type and the DOF it has left, one rigid on a moving one "on <it>", one its constraints partly hold
"constrained · N DOF", all in dull yellow; "✓ fully constrained" in green; a component joined to a floating one
"⚠ on floating <it> · N DOF". A narrow panel gives the mark the second line to itself (#142 wrapped it there)."""

import shutil

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QTextDocument

from gusset.app.settings import app_settings
from gusset.app.theme import ACCENT, ERROR, OK, WARN
from tests.assembly.cases import HEAD
from tests.conftest import REPO

pytestmark = pytest.mark.gl

BODY = ('ASSEMBLY.add("arm")\n'
        'ASSEMBLY.revolute("hinge", frame("plate", "hinge"), face("arm", 10, type="cylinder", radius=3, '
        'center=(-20, 0, 2.5)), angle=30, limits=(0, 120))\n'
        'ASSEMBLY.add("lever", "post")\n'
        'ASSEMBLY.rigid("lever_on_arm", origin("arm"), origin("lever"), join=pressed())\n'
        'ASSEMBLY.add("block", "stop_block", at=(-10, 70, 25), rotate=(0, 0, 30))\n'
        'ASSEMBLY.constrain("flat", "coincident", face("block", 1, type="plane"), reference("top"))\n'
        'ASSEMBLY.add("seated", "stop_block", at=(60, 60, 0))\n'
        'ASSEMBLY.constrain("seated_flat", "coincident", face("seated", 10, type="plane"), reference("top"))\n'
        'ASSEMBLY.constrain("seated_square", "parallel", face("seated", 9, type="plane"), reference("front"))\n'
        'ASSEMBLY.constrain("seated_at", "coincident", origin("seated"), reference("origin"))\n'
        'ASSEMBLY.add("loose", "stop_block", at=(-80, -60, 0))\n'
        'ASSEMBLY.add("cart", "plate", at=(0, -140, 60))\n'
        'ASSEMBLY.add("wheel", "arm")\n'
        'ASSEMBLY.revolute("axle", frame("cart", "hinge"), face("wheel", 10, type="cylinder", radius=3, '
        'center=(-20, 0, 2.5)), angle=0, limits=(0, 120))\n')

MARKS = {  # each row: its mark's words, the colours it uses
    "plate": (["grounded"], [OK]),
    "arm": (["revolute", "1 DOF"], [ACCENT, WARN]),
    "lever": (["on arm", "1 DOF"], [WARN]),
    "block": (["constrained", "3 DOF"], [WARN]),
    "seated": (["✓ fully constrained"], [OK]),
    "loose": (["⚠ floating"], [ERROR]),
    "cart": (["⚠ floating"], [ERROR]),
    "wheel": (["⚠ on floating cart", "7 DOF"], [ERROR, WARN]),
}


def _grab(widget, path):
    path.parent.mkdir(parents=True, exist_ok=True)
    widget.grab().save(str(path))


@pytest.mark.pr_ui
def test_every_held_component_shows_its_dof(qtbot, tmp_path, evidence_dir, kernel):
    from gusset.app.window import MainWindow

    root = tmp_path / "dof"
    shutil.copytree(REPO / "examples" / "assembly_problems", root, ignore=shutil.ignore_patterns(".gusset", "exports"))
    (root / "assembly.py").write_text(HEAD + BODY, encoding="utf-8")
    app_settings().setValue("view/annotations", True)
    w = MainWindow()
    qtbot.addWidget(w)
    w.show()
    qtbot.waitExposed(w)
    w.open_project(root)
    qtbot.waitUntil(lambda: bool(w.assembly and w.assembly.get("ok")) and not w._first_load, timeout=90000)
    w.resize(1500, 950)
    out = evidence_dir / "tree-dof"
    holds = {i["name"]: i.get("hold") for i in w.assembly["instances"]}
    assert holds["seated"] == {"kind": "full", "free": 0}, holds

    w.resizeDocks([w.tree_dock], [460 + w.tree.thumb_room], Qt.Orientation.Horizontal)
    first = {name: (lambda n=name: w.tree.instance_text(n).split("<br>")[0]) for name in MARKS}
    qtbot.waitUntil(lambda: all(all(word in first[n]() for word in words) for n, (words, _) in MARKS.items()),
                    timeout=10000)
    for name, (_words, colours) in MARKS.items():
        text = w.tree.instance_text(name)
        assert all(c.lower() in text.lower() for c in colours), (name, text)
    assert "floating" not in "".join(w.tree.instance_text(n) for n in ("arm", "lever", "block", "seated"))
    qtbot.waitUntil(lambda: not w.tree._unattached, timeout=10000)  # every row's label in, for the picture
    _grab(w.tree_dock, out / "1-tree-wide.png")

    # narrow: the mark has the second line to itself, or its DOF the third too; the source and maker follow
    w.resizeDocks([w.tree_dock], [200 + w.tree.thumb_room], Qt.Orientation.Horizontal)
    qtbot.waitUntil(lambda: "1 DOF" in w.tree.instance_text("arm").split("<br>")[1]
                    and "7 DOF" not in w.tree.instance_text("wheel").split("<br>")[0], timeout=10000)
    assert "constrained" in w.tree.instance_text("block").split("<br>")[1]
    # the rows made again while the panel is narrow (a rebuild): each fits as its label goes in, with the tree's font
    w.tree.set_model(list(w.items.values()), w.assembly)
    qtbot.waitUntil(lambda: not w.tree._unattached and "7 DOF" not in w.tree.instance_text("wheel").split("<br>")[0],
                    timeout=10000)
    qtbot.wait(200)
    for name in ("arm", "lever", "block", "wheel"):  # the line with the DOF fits the name's column whole
        label = w.tree.instance_labels[name]
        lines = label.text().split("<br>")
        line = next(ln for ln in lines if "DOF" in ln)
        doc = QTextDocument()
        doc.setDefaultFont(label.font())
        doc.setDocumentMargin(0)
        doc.setHtml(line)
        room = label.contentsRect().width()  # what the label really has, after any scroll bar
        assert doc.idealWidth() <= room, (name, doc.idealWidth(), room)
        assert lines[-1].count("JLCCNC") or lines[-1].count("Homegrown"), lines  # the source line is last
    _grab(w.tree_dock, out / "3-tree-narrowest-dof-below.png")
    # in between: each mark on its own line, whole
    w.resizeDocks([w.tree_dock], [300 + w.tree.thumb_room], Qt.Orientation.Horizontal)
    qtbot.waitUntil(lambda: "7 DOF" in w.tree.instance_text("wheel").split("<br>")[1], timeout=10000)
    _grab(w.tree_dock, out / "2-tree-narrow-mark-alone.png")
    w.close()

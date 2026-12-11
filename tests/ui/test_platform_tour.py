"""Screenshots of the states the platform test backlog (docs/platform-test-backlog/) asks to look at on Windows and
macOS: the menus and toolbar, the view bar's icons and its Reference ▾ menu, the bar in a narrow window, the
selection row, the model tree's DOF marks and the checks tab, the constraints' symbols, the related tint, the BOM tab
and Settings → Skills. Nothing is asserted beyond what it takes to reach each state: a person looks at the pictures,
in each theme and scale. Skipped unless GUSSET_PLATFORM_TOUR is set; the pictures go to
``<evidence>/tour/<theme>-<scale>/``:

    GUSSET_PLATFORM_TOUR=1 GUSSET_THEME=light QT_SCALE_FACTOR=1.5 uv run pytest tests/ui/test_platform_tour.py

Run it once per theme (GUSSET_THEME=dark, light) and once at 150 % (QT_SCALE_FACTOR=1.5)."""

import os
import shutil

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from gusset.app import theme
from gusset.app.capture import capture_window
from gusset.app.settings import app_settings
from tests.conftest import REPO
from tests.ui.helpers import open_window

pytestmark = [pytest.mark.gl, pytest.mark.skipif(not os.environ.get("GUSSET_PLATFORM_TOUR"),
                                                 reason="screenshots for a person to check (GUSSET_PLATFORM_TOUR=1)")]
SIZE = (1440, 900)


@pytest.fixture
def tour(evidence_dir):
    scale = os.environ.get("QT_SCALE_FACTOR", "1")
    out = evidence_dir / "tour" / f"{theme.CURRENT.name}-{scale}x"
    out.mkdir(parents=True, exist_ok=True)

    def shot(w, name: str, viewer=True) -> None:
        QApplication.processEvents()
        if viewer:
            capture_window(w, w.viewer, out / f"{name}.png")
        else:
            w.grab().save(str(out / f"{name}.png"))
    return shot


def _copy(tmp_path, name: str):
    root = tmp_path / name
    shutil.copytree(REPO / "examples" / name, root, ignore=shutil.ignore_patterns(".gusset", "exports"))
    return root


def test_window_menus_view_bar_and_reference_menu(qtbot, demo_project, fake_cli, tour):
    """#127 view bar icons and Reference ▾, #131 menus and Import STEP, #140 the selection row's hint, #132 gears."""
    w = open_window(qtbot, demo_project)
    w.resize(*SIZE)
    qtbot.wait(800)
    tour(w, "01-window")
    menu = w.references_menu
    menu.popup(w.references_button.mapToGlobal(w.references_button.rect().bottomLeft()))
    qtbot.waitUntil(menu.isVisible, timeout=5000)
    qtbot.wait(300)
    tour(w, "02-reference-menu")
    menu.hide()
    w.references_button.setChecked(False)
    menu.popup(w.references_button.mapToGlobal(w.references_button.rect().bottomLeft()))
    qtbot.waitUntil(menu.isVisible, timeout=5000)
    qtbot.wait(300)
    tour(w, "03-reference-menu-greyed")
    menu.hide()
    w.references_button.setChecked(True)
    for width in (1100, 900, 760):  # #127 the pills lose their names one at a time; #151 the window never widens
        w.resize(width, SIZE[1])
        qtbot.wait(400)
        tour(w, f"04-narrow-{width}")
    w.resize(*SIZE)
    qtbot.wait(400)
    from tests.ui.test_related_ui import _select_row

    _select_row(qtbot, w, w.tree.instance_rows["bracket"], "bracket/body")
    qtbot.wait(500)
    tour(w, "05-part-selected")
    w.close()


def test_tree_dof_marks_and_checks(qtbot, tmp_path, kernel, tour):
    """#145 the tree's DOF marks (⚠, ✓ as text, not emoji), #150 the Assembly checks tab's rows, #142 narrow."""
    from tests.assembly.cases import HEAD
    from tests.ui.test_tree_dof_ui import BODY

    root = tmp_path / "dof"
    shutil.copytree(REPO / "examples" / "assembly_problems", root, ignore=shutil.ignore_patterns(".gusset", "exports"))
    (root / "assembly.py").write_text(HEAD + BODY, encoding="utf-8")
    app_settings().setValue("view/annotations", True)
    w = open_window(qtbot, root, count=1)
    w.resize(*SIZE)
    qtbot.waitUntil(lambda: bool(w.assembly and w.assembly.get("ok") is not None), timeout=60000)
    qtbot.wait(800)
    tour(w, "10-tree-dof")
    w.bottom_tabs.setCurrentWidget(w.assembly_panel)
    qtbot.wait(400)
    tour(w, "11-assembly-checks")
    w.resizeDocks([w.tree_dock], [200], Qt.Orientation.Horizontal)
    qtbot.wait(600)
    tour(w, "12-tree-dof-narrow")
    w.close()


def test_constraint_symbols_and_related_tint(qtbot, tmp_path, tour):
    """#126 the constraints' symbols (∥ ⊥ ◎ ≡ ⇋) in the tag font, #141 the related tint in the tree and viewport."""
    from tests.ui.test_related_ui import _select_row

    root = _copy(tmp_path, "swingarm")
    with (root / "assembly.py").open("a") as f:
        f.write('ASSEMBLY.line("line_1", "top", near=((-150, -60), (-150, 60)))\n'
                'ASSEMBLY.constrain("parallel_1", "parallel", reference("line_1"), datum("swingarm", "pivot"))\n'
                'ASSEMBLY.constrain("coaxial_1", "coaxial", face("axle", 1), datum("swingarm", "axle"))\n'
                'ASSEMBLY.point("point_1", "top", near=(-150, 0))\n'
                'ASSEMBLY.constrain("perpendicular_1", "perpendicular", reference("line_1"), reference("front"))\n'
                'ASSEMBLY.constrain("coincident_1", "coincident", reference("point_1"), reference("line_1"))\n'
                'ASSEMBLY.plane("plane_1", "front", near=60)\n')
    app_settings().setValue("view/annotations", True)
    app_settings().setValue("view/references", True)
    w = open_window(qtbot, root, count=1)
    w.resize(*SIZE)
    qtbot.waitUntil(lambda: bool(w.assembly and w.assembly.get("ok") is not None), timeout=60000)
    qtbot.wait(1000)
    tour(w, "20-constraints")
    _select_row(qtbot, w, w.tree.instance_rows["swingarm"], "swingarm/body")
    qtbot.wait(600)
    tour(w, "21-related-swingarm")
    w.close()


def test_bom_tab(qtbot, tmp_path, mcmaster_standin, no_mcmaster, tour):
    """#158 the BOM tab's groups, second lines and totals."""
    root = _copy(tmp_path, "catalog_demo")
    w = open_window(qtbot, root, count=12)
    w.resize(*SIZE)
    w.bom_dock.raise_()
    qtbot.waitUntil(lambda: w.bom_panel.tree.topLevelItemCount() > 0, timeout=20000)
    w.bom_panel.tree.expandAll()
    qtbot.wait(500)
    tour(w, "30-bom")
    w.close()


def test_skills_dialog(qtbot, tour):
    """#146 Settings → Skills: yours above the built-ins, a folder a built-in's name keeps from loading in orange."""
    from gusset import skills
    from gusset.app.skills_dialog import SkillSettingsDialog

    skills.save("deburr-edges", "Use when you design a machined part's outside edges: chamfer them 0.5 mm.",
                "# Deburred edges\n\n- Chamfer every outside edge 0.5 mm x 45°.")
    clash = skills.user_dir() / "gusset-task"
    clash.mkdir(parents=True, exist_ok=True)
    (clash / "SKILL.md").write_text("---\nname: gusset-task\ndescription: my way\n---\n\nPropose twice.",
                                    encoding="utf-8")
    dialog = SkillSettingsDialog(None, open_url=lambda url: None)
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitExposed(dialog)
    dialog.tree.setCurrentItem(dialog.tree.topLevelItem(1))
    qtbot.wait(400)
    tour(dialog, "40-skills", viewer=False)
    dialog.close()

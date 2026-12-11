"""Screenshots of a copy of a user's Gusset project in the app: the Assembly checks tab, the BOM tab and, with
SHOT_PART, that part's Process tab. Run it in the scratch environment (copy_project.sh's env.sh) on a virtual
display, never on the user's project or desktop:
    source <scratch>/env.sh
    SHOT_COPY=<copy> SHOT_DIR=<dir> SHOT_TAG=before [SHOT_PART=<part>] [SHOT_COUNT=<instances>] \\
      xvfb-run -a -s "-screen 0 1920x1080x24" uv run pytest -q -p no:cacheprovider \\
      .claude/skills/user-projects/scripts/shots.py
Writes <tag>-checks.png, <tag>-bom.png, <tag>-process.png (and the panels' text beside them); closes the window."""
import os
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(REPO / "tests" / "ui"))
from helpers import open_window  # noqa: E402

COPY = Path(os.environ.get("SHOT_COPY", "."))
OUT = Path(os.environ.get("SHOT_DIR", "."))
TAG = os.environ.get("SHOT_TAG", "shot")
PART = os.environ.get("SHOT_PART")


def shot(w, path: Path) -> None:
    g = w.frameGeometry()  # the screen, not w.grab(): the OCCT viewport is a native window
    w.screen().grabWindow(0, g.x(), g.y(), g.width(), g.height()).save(str(path))


def test_shots(qtbot):
    assert "GUSSET_SETTINGS" in os.environ, "source the scratch env.sh first"
    OUT.mkdir(parents=True, exist_ok=True)
    w = open_window(qtbot, COPY, wait_ms=600000, count=int(os.environ.get("SHOT_COUNT", "1")))
    try:
        w.move(0, 0)
        w.resize(1920, 1080)
        qtbot.wait(2000)
        w.bottom_tabs.setCurrentWidget(w.assembly_panel)
        qtbot.wait(800)
        shot(w, OUT / f"{TAG}-checks.png")
        if PART:
            w._on_instance_activated(PART)
            w.bottom_tabs.setCurrentWidget(w.process_panel)
            w.viewer.fit_to([PART])
            qtbot.wait(2000)
            shot(w, OUT / f"{TAG}-process.png")
            (OUT / f"{TAG}-process.txt").write_text(w.process_panel.toPlainText())
        w.bom_dock.raise_()
        qtbot.wait(2000)
        shot(w, OUT / f"{TAG}-bom.png")
    finally:
        w.close()

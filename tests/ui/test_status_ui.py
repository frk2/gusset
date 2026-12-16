"""The Status tab: the kernel's work and every error, as they happen, without making the UI wait."""

import time

import pytest

from gusset.activity import LOG
from gusset.app.status_panel import StatusPanel
from tests.ui.helpers import open_window


@pytest.mark.pr_ui
def test_status_tab_logs_a_build_and_an_error(qtbot, demo_project, tmp_path):
    window = open_window(qtbot, demo_project)
    tabs = window.bottom_tabs
    names = [tabs.tabText(i) for i in range(tabs.count())]
    assert names[names.index("Joints") + 1] == "Status"
    panel = window.status_panel
    tabs.setCurrentWidget(panel)
    qtbot.waitUntil(lambda: any(e.message.startswith("part bracket built") for e in panel.shown_entries()),
                    timeout=10000)
    shown = panel.shown_entries()
    assert any(e.message.startswith("assembly solved") for e in shown)
    assert not any(e.level == "debug" for e in shown)  # Info hides the steps' phases

    # a rebuild after an edit: the top line says what the kernel is doing while it runs, then Idle. The panel looks
    # every 200 ms and a fast machine builds the part in less, so the part itself takes longer than that.
    bracket = demo_project / "parts" / "bracket.py"
    bracket.write_text(bracket.read_text(encoding="utf-8") + "\nimport time\ntime.sleep(1)\n", encoding="utf-8")
    seen: list[str] = []
    panel.timer.timeout.connect(lambda: seen.append(panel.now_label.text()))
    window.controller.regen_async()
    qtbot.waitUntil(lambda: any(t.startswith("Build ") and "part" in t for t in seen), timeout=60000)
    qtbot.waitUntil(lambda: panel.now_label.text() == "Idle", timeout=60000)

    # an error while another tab is in front: counted on the Status tab until it is opened
    tabs.setCurrentIndex(0)
    (demo_project / "parts" / "broken.py").write_text(
        "from build123d import *\nfrom gusset import made, Printed\n"
        "PART = made(by='homegrown', process=Printed(material='PLA'))\nresult = Box(1, 1, 1) / 0\n")
    window.controller.regen_async(["broken"])
    qtbot.waitUntil(lambda: window.status_badge.isVisibleTo(window) and int(window.status_badge.text()) >= 1,
                    timeout=60000)
    window.controller.errorRaised.emit("could not load shapes: test")
    qtbot.waitUntil(lambda: int(window.status_badge.text()) >= 2, timeout=5000)
    tabs.setCurrentWidget(panel)
    qtbot.waitUntil(lambda: not window.status_badge.isVisibleTo(window), timeout=5000)
    rows = panel.shown_entries()
    assert any(e.level == "error" and e.source == "app" and "could not load shapes" in e.message for e in rows)
    broken = max(i for i, e in enumerate(rows) if e.level == "error" and "part broken failed" in e.message)
    panel.view.setCurrentIndex(panel.proxy.index(broken, 0))
    assert panel.detail.isVisible() and "line 4" in panel.detail.toPlainText()

    # Errors and warnings hides the rest; Verbose shows the steps and asks the kernel for build123d's debug
    panel.set_level("warn")
    assert {e.level for e in panel.shown_entries()} <= {"warn", "error"}
    panel.set_level("debug")
    assert window.controller.kernel.verbose
    assert any(e.level == "debug" for e in panel.shown_entries())
    panel.set_level("info")
    assert not window.controller.kernel.verbose
    saved = panel.save(tmp_path / "status.log").read_text()
    assert "part broken failed" in saved and "    " in saved  # its traceback, indented
    window.close()


def test_a_flood_of_rows_does_not_hold_the_ui_thread(qtbot):
    """Rows from other threads cost the UI thread one batch per tick: 20,000 rows in, the newest 5,000 kept."""
    panel = StatusPanel()
    qtbot.addWidget(panel)
    panel.show()
    t0 = time.perf_counter()
    for i in range(20000):
        LOG.info("kernel", f"row {i}")
    added = time.perf_counter() - t0
    t1 = time.perf_counter()
    panel.drain()
    drained = time.perf_counter() - t1
    assert panel.model.rowCount() <= 5000 and panel.model.rows[-1].message == "row 19999"
    assert added < 1.0 and drained < 0.5, (added, drained)

from __future__ import annotations

from gusset.app.window import MainWindow


def open_window(qtbot, project, wait_ms: int = 60000, count: int = 7) -> MainWindow:
    window = MainWindow()
    qtbot.addWidget(window)
    window.show()
    qtbot.waitExposed(window)
    window.open_project(project)
    qtbot.waitUntil(lambda: len(window.items) >= count and window.viewer.core is not None and bool(window.viewer.core.ais), timeout=wait_ms)
    return window


def click_point(window, name: str, xyz, toggle: bool = False) -> None:
    pt = window.viewer.point_to_widget(name, xyz)
    window.viewer.click_at(pt.x(), pt.y(), toggle=toggle)

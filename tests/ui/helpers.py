from __future__ import annotations

from PySide6.QtWidgets import QPushButton

from gusset.app.window import MainWindow


def open_window(qtbot, project, wait_ms: int = 60000, count: int = 7) -> MainWindow:
    window = MainWindow()
    window.rebuild_bought = False  # a bought import acts directly; test_rebuild_ui turns the rebuild task on
    qtbot.addWidget(window)
    window.show()
    qtbot.waitExposed(window)
    window.open_project(project)
    qtbot.waitUntil(lambda: len(window.items) >= count and window.viewer.core is not None and bool(window.viewer.core.ais), timeout=wait_ms)
    return window


def click_point(window, name: str, xyz, toggle: bool = False) -> None:
    pt = window.viewer.point_to_widget(name, xyz)
    window.viewer.click_at(pt.x(), pt.y(), toggle=toggle)


def review_buttons(browser) -> dict[str, QPushButton]:
    return {b.property("action"): b for b in browser.findChildren(QPushButton, "taskReviewButton")
            if not b.isHidden()}


def assert_panel_reflows(panel) -> list[str]:
    """The Components panel's sections stack top to bottom without overlapping, fit the viewport's
    width (nothing cut off at the right), and every wrapped label is tall enough for its text.
    Returns the visible sections in order."""
    from PySide6.QtWidgets import QLabel, QWidget

    body = panel.body_widget
    assert body.width() <= panel.scroll.viewport().width(), (body.width(), panel.scroll.viewport().width())
    shown = [n for n in panel.section_order() if panel.sections[n].isVisible() and panel.sections[n].height() > 0]
    rects = [(n, panel.sections[n].geometry()) for n in shown]
    for (a, ra), (b, rb) in zip(rects, rects[1:], strict=False):
        assert ra.bottom() < rb.top(), f"section {a} {ra} overlaps {b} {rb}"
    for n, r in rects:
        assert r.left() >= 0 and r.right() < body.width() + 1, f"section {n} {r} wider than the panel {body.width()}"
        sec = panel.sections[n]
        kids = [w for w in sec.findChildren(QWidget) if w.parent() is sec and w.isVisible()]
        kids.sort(key=lambda w: w.geometry().top())
        for wa, wb in zip(kids, kids[1:], strict=False):
            if wa.geometry().intersects(wb.geometry()):
                raise AssertionError(f"{n}: {wa.objectName() or type(wa).__name__} {wa.geometry()} overlaps "
                                     f"{wb.objectName() or type(wb).__name__} {wb.geometry()}")
        for lab in sec.findChildren(QLabel):
            if lab.isVisible() and lab.wordWrap() and lab.text():
                need = lab.heightForWidth(lab.width())
                assert lab.height() >= need - 1, f"{n}: label {lab.text()[:40]!r} clipped ({lab.height()} < {need})"
            if lab.isVisible() and lab.width() > 0:
                assert lab.mapTo(body, lab.rect().topRight()).x() <= body.width(), f"{n}: {lab.text()[:30]!r} cut off"
    return shown


def approve_task(qtbot, window, timeout: int = 60000) -> dict:
    """Approve the agent's open task (as the card's Approve does) and wait until it is applied."""
    tasks = window.controller.tasks
    qtbot.waitUntil(lambda: not tasks.turn_active and tasks.open_id is not None
                    and tasks.get(tasks.open_id)["status"] == "proposed", timeout=timeout)
    tid = tasks.open_id
    from gusset.tasks import blocking

    errors = blocking(tasks.get(tid))  # a change with errors has no Approve: say why instead of timing out
    assert not errors, f"{tid} adds errors, so it cannot be approved: {errors}"
    raised: list[str] = []
    window.controller.errorRaised.connect(raised.append)
    window.task_action("approve", tid)
    try:
        qtbot.waitUntil(lambda: tasks.get(tid)["status"] == "applied" and not window.controller.previewing,
                        timeout=timeout)
    except qtbot.TimeoutError:  # say what stopped it, not only that it timed out
        raise AssertionError(f"{tid} not applied: status {tasks.get(tid)['status']!r}, previewing "
                             f"{window.controller.previewing!r}, errors {raised}") from None
    finally:
        window.controller.errorRaised.disconnect(raised.append)
    return tasks.get(tid)


def approve_if_open(qtbot, window, timeout: int = 120000) -> dict | None:
    """After an agent turn: approve the task it staged, if it staged one (a turn that only answered opens none)."""
    tasks = window.controller.tasks
    qtbot.waitUntil(lambda: not tasks.turn_active and (tasks.open_id is None
                                                       or tasks.get(tasks.open_id)["status"] == "proposed"),
                    timeout=timeout)
    return approve_task(qtbot, window, timeout) if tasks.open_id else None


def wait_agents(qtbot, window, timeout: int = 120000) -> None:
    """After an action that starts an agent turn (a send, a shortcut, a click): wait for it to start, then until
    every agent it reaches is done (the main agent, the task agents it starts, Gusset's wrap-up of their turns)."""
    qtbot.waitUntil(lambda: window.agents_busy() or bool(window._task_queue) or bool(window._wrapping),
                    timeout=30000)
    qtbot.waitUntil(window.agents_idle, timeout=timeout)
    qtbot.wait(300)


def run_agent(qtbot, window, action, timeout: int = 120000) -> None:
    action()
    wait_agents(qtbot, window, timeout)


def chat_text(window) -> str:
    """What the Agent panel shows: the shown conversation, its task card at the top."""
    return window.agent.transcript.toPlainText()


def send_text(qtbot, window, text: str, timeout: int = 120000) -> None:
    """Type ``text`` in the Agent panel and send it (to the shown conversation's agent), then wait for every agent."""
    window.agent.input.setPlainText(text)
    run_agent(qtbot, window, window.agent._on_send, timeout)

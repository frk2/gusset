from __future__ import annotations

from PySide6.QtCore import QEvent, QObject
from PySide6.QtWidgets import QPushButton

from gusset.app.window import MainWindow


def activate(qtbot, window) -> None:
    """Make ``window`` the active window, as a click on it does on a desktop. Qt matches a shortcut only in the
    active window, and under Xvfb no window manager activates a shown window: without this a probe's key press
    reaches the focused widget's key handler and never the window's shortcuts. Activate again after a probe shows
    and closes another top-level window (a dialog), as nothing gives the focus back."""
    window.raise_()
    window.activateWindow()
    qtbot.waitUntil(window.isActiveWindow, timeout=5000)


def open_window(qtbot, project, wait_ms: int = 60000, count: int = 7) -> MainWindow:
    """A main window on ``project``, active (``activate``), once the model shows and its checks are done."""
    window = MainWindow()
    window.rebuild_import = False  # the import dialog's Rebuild box starts off; test_rebuild_ui turns it on
    qtbot.addWidget(window)
    window.show()
    qtbot.waitExposed(window)
    activate(qtbot, window)
    window.open_project(project)
    qtbot.waitUntil(lambda: len(window.items) >= count and window.viewer.core is not None and bool(window.viewer.core.ais), timeout=wait_ms)
    # the model tree's labels go in a few per turn, each setting its row's height: wait until the rows stay put
    qtbot.waitUntil(lambda: not window.tree._unattached, timeout=wait_ms)
    # the model shows before the interference pairs are all checked (``regen(early=True)``): wait for the checks
    qtbot.waitUntil(lambda: not (window.assembly or {}).get("pending"), timeout=wait_ms)
    # those checks fill the tree again: its rows settle again (a wrapped DOF mark makes a row a line taller)
    qtbot.waitUntil(lambda: not window.tree._unattached, timeout=wait_ms)
    return window


class Resizes(QObject):
    """Counts a widget's resize events (install it as the widget's event filter)."""

    def __init__(self):
        super().__init__()
        self.count = 0

    def eventFilter(self, obj, event):  # noqa: N802
        self.count += event.type() == QEvent.Type.Resize
        return False


def click_point(window, name: str, xyz, toggle: bool = False) -> None:
    pt = window.viewer.point_to_widget(name, xyz)
    window.viewer.click_at(pt.x(), pt.y(), toggle=toggle)


def review_buttons(widget) -> dict[str, QPushButton]:
    """The review buttons ``widget`` shows (a card's, and in the Agent panel its pinned review bar's), by action."""
    return {b.property("action"): b for b in widget.findChildren(QPushButton, "taskReviewButton")
            if b.isVisibleTo(widget)}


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
    told: list[str] = []  # the window's own applied event: the task's job sets the status in its thread first

    def on_event(kind: str, task: dict) -> None:
        if task["id"] == tid:
            told.append(kind)

    window.controller.errorRaised.connect(raised.append)
    window.controller.taskEvent.connect(on_event)
    window.task_action("approve", tid)
    try:
        qtbot.waitUntil(lambda: tasks.get(tid)["status"] == "applied" and not window.controller.previewing
                        and "applied" in told, timeout=timeout)
    except qtbot.TimeoutError:  # say what stopped it, not only that it timed out
        raise AssertionError(f"{tid} not applied: status {tasks.get(tid)['status']!r}, previewing "
                             f"{window.controller.previewing!r}, window told {told}, errors {raised}") from None
    finally:
        window.controller.errorRaised.disconnect(raised.append)
        window.controller.taskEvent.disconnect(on_event)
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


def _os_mouse():
    """The operating system's own mouse input, (move(x, y), button(down)) in physical screen pixels, or None where
    there is none (Wayland, offscreen): SendInput's mouse_event on Windows, XTest on X11."""
    import ctypes
    import ctypes.util
    import sys

    from PySide6.QtGui import QGuiApplication

    if sys.platform == "win32":
        user32 = ctypes.windll.user32
        return (lambda x, y: user32.SetCursorPos(int(x), int(y)),
                lambda down: user32.mouse_event(0x0002 if down else 0x0004, 0, 0, 0, 0))
    if QGuiApplication.platformName() != "xcb":
        return None
    xlib, xtst = ctypes.util.find_library("X11"), ctypes.util.find_library("Xtst")
    if not (xlib and xtst):
        return None
    x11, xt = ctypes.cdll.LoadLibrary(xlib), ctypes.cdll.LoadLibrary(xtst)
    x11.XOpenDisplay.restype = ctypes.c_void_p
    dpy = ctypes.c_void_p(x11.XOpenDisplay(None))
    if not dpy:
        return None

    def move(x, y):
        xt.XTestFakeMotionEvent(dpy, -1, int(x), int(y), 0)
        x11.XFlush(dpy)

    def button(down):
        xt.XTestFakeButtonEvent(dpy, 1, bool(down), 0)
        x11.XFlush(dpy)

    return move, button


def os_drag(qtbot, widget, points) -> str | None:
    """A left drag through ``points`` (the widget's logical pixels) made with the OS's mouse, the way a hand makes it:
    it reaches the widget only if the widget is really there on screen. Returns the input used, or None where the OS
    has no injectable mouse (then the caller falls back to Qt's synthetic events)."""
    import sys

    from PySide6.QtCore import QPoint

    mouse = _os_mouse()
    if mouse is None:
        return None
    move, button = mouse
    r = widget.devicePixelRatioF() if sys.platform == "win32" else 1.0

    def at(p):
        g = widget.mapToGlobal(QPoint(int(p[0]), int(p[1])))
        move(g.x() * r, g.y() * r)
        qtbot.wait(15)

    at(points[0])
    button(True)
    qtbot.wait(15)
    for p in points[1:]:
        at(p)
    button(False)
    qtbot.wait(60)
    return "SendInput" if sys.platform == "win32" else "XTest"


def os_click(qtbot, widget) -> str | None:
    """A left click in the middle of ``widget`` with the OS's mouse (see ``os_drag``)."""
    c = widget.rect().center()
    return os_drag(qtbot, widget, [(c.x(), c.y())])


def os_key(qtbot, widget, key) -> str:
    """A press and release of ``key`` (a ``Qt.Key``) with the OS's own keyboard where there is one (XTest on X11):
    it reaches the focused widget of the active window through the window system, as a hand's does, so the window's
    shortcuts see it too. Else Qt's key click on ``widget``. Returns the input used."""
    import ctypes
    import ctypes.util

    from PySide6.QtCore import Qt
    from PySide6.QtGui import QGuiApplication

    keysyms = {Qt.Key.Key_Escape: 0xFF1B}
    xlib, xtst = ctypes.util.find_library("X11"), ctypes.util.find_library("Xtst")
    if QGuiApplication.platformName() == "xcb" and key in keysyms and xlib and xtst:
        x11, xt = ctypes.cdll.LoadLibrary(xlib), ctypes.cdll.LoadLibrary(xtst)
        x11.XOpenDisplay.restype = ctypes.c_void_p
        dpy = ctypes.c_void_p(x11.XOpenDisplay(None))
        if dpy:
            code = x11.XKeysymToKeycode(dpy, keysyms[key])
            for down in (True, False):
                xt.XTestFakeKeyEvent(dpy, code, down, 0)
                x11.XFlush(dpy)
                qtbot.wait(30)
            x11.XCloseDisplay(dpy)
            qtbot.wait(60)
            return "XTest"
    qtbot.keyClick(widget, key)
    return "Qt key click"

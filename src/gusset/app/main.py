"""``gusset [PROJECT]`` - start the desktop app."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from ..qtenv import prepare_qt_platform


def main(argv: list[str] | None = None) -> int:
    from .. import __version__

    parser = argparse.ArgumentParser(prog="gusset", description="Gusset: agent-first CAD")
    parser.add_argument("project", nargs="?", help="project folder (with gusset.toml), or a file in one")
    parser.add_argument("--version", action="version", version=f"Gusset {__version__}")
    args = parser.parse_args(argv)
    prepare_qt_platform()
    if sys.platform == "win32":  # group the taskbar button under Gusset's Start menu shortcut
        try:
            import ctypes

            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Gusset.Gusset")
        except (AttributeError, OSError):
            pass

    from PySide6.QtWidgets import QApplication

    from ..project import find_project_root
    from . import startup, theme
    from .icons import brand_icon
    from .settings import app_settings

    app = QApplication(sys.argv[:1])
    app.setApplicationName("Gusset")
    app.setOrganizationName("Gusset")
    app.setApplicationVersion(__version__)
    app.setDesktopFileName("gusset")  # the .desktop entry's name (Wayland app id, X11 class)
    app.setWindowIcon(brand_icon())  # an installed build carries it too
    app.setStyle("Fusion")
    theme.apply(app)
    root = None
    if args.project:
        root = find_project_root(Path(args.project))
        if root is None:
            parser.error(f"{args.project} is not inside a Gusset project (no gusset.toml)")
    else:
        root = find_project_root(Path.cwd())
        last = app_settings().value("last_project")
        if root is None and last and (Path(str(last)) / "gusset.toml").is_file():
            root = Path(str(last))
    # on screen (and in the dock) before the main window's imports, OCCT's among them: a second or more (startup.py)
    starting = startup.show(__version__, root.name if root is not None else None)
    from .external import install as install_link_opener

    install_link_opener()  # an installed Linux build opens links with the user's own environment
    from .stall import install as install_stall_log
    from .turns import next_turn

    install_stall_log(app)  # GUSSET_STALL_LOG: the UI thread's stalls, with its stack
    from ..activity import install_logging

    install_logging()  # Gusset's own warnings and errors: the Status tab's log
    from .window import MainWindow

    window = MainWindow()
    window.show()
    startup.hand_over(starting, window)  # it closes once the main window is on screen
    from .heap import freeze_long_lived

    # the window's and the imports' objects live as long as the app: later full collections skip them (heap.py)
    next_turn(freeze_long_lived)
    if root is not None:
        # in the event loop's first turn: the window goes on screen without waiting for the project's files
        next_turn(lambda: window.open_project(root))
    else:
        window.statusBar().showMessage("Open a project (File ▸ Open…), start one (File ▸ New project…) or try "
                                       "File ▸ Open example ▸ catalog_demo", 60000)
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())

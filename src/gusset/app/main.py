"""``gusset [PROJECT]`` - start the desktop app."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from ..qtenv import prepare_qt_platform


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="gusset", description="Gusset: agent-first CAD")
    parser.add_argument("project", nargs="?", help="project folder (with gusset.toml)")
    args = parser.parse_args(argv)
    prepare_qt_platform()

    from PySide6.QtCore import QSettings
    from PySide6.QtGui import QIcon
    from PySide6.QtWidgets import QApplication

    from ..project import find_project_root
    from . import theme
    from .window import MainWindow

    app = QApplication(sys.argv[:1])
    app.setApplicationName("Gusset")
    app.setOrganizationName("Gusset")
    app.setDesktopFileName("gusset")
    app.setWindowIcon(QIcon(str(Path(__file__).with_name("gusset.svg"))))
    app.setStyle("Fusion")
    theme.apply(app)
    window = MainWindow()
    window.show()
    root = None
    if args.project:
        root = find_project_root(Path(args.project))
        if root is None:
            parser.error(f"{args.project} is not inside a Gusset project (no gusset.toml)")
    else:
        root = find_project_root(Path.cwd())
        last = QSettings("Gusset", "Gusset").value("last_project")
        if root is None and last and (Path(str(last)) / "gusset.toml").is_file():
            root = Path(str(last))
    if root is not None:
        window.open_project(root)
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())

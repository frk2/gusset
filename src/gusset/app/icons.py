"""Theme-aware line icons for the menu and toolbar, independent of the desktop icon theme."""

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QIcon, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer

from .theme import ACCENT, DISABLED, MUTE

_GLYPHS = {
    "new": "M13 3H6v18h12V8z M13 3v5h5 M9 14h6 M12 11v6",
    "open": "M3 18V6h6l2 2h9v3 M3 18l3-7h16l-3 7z",
    "regenerate": "M20 4v5h-5 M20 9a8 8 0 0 0-14-3L4 8 M4 20v-5h5 M4 15a8 8 0 0 0 14 3l2-2",
    "examples": "M4 5h7l1 2h8v13H4z M8 11h8 M8 15h6",
    "project": "M12 3l8 4.5v9L12 21l-8-4.5v-9z M4 7.5l8 4.5 8-4.5 M12 12v9",
    "quit": "M10 4H4v16h6 M9 12h12 M17 8l4 4-4 4",
    "undo": "M8 6l-5 5 5 5 M3 11h12a5 5 0 0 1 0 10",
    "redo": "M16 6l5 5-5 5 M21 11H9a5 5 0 0 0 0 10",
    "markup": "M14 4l6 6-8 8-6-6z M6 12l-3 6 3 3 6-3 M15 21h6",
    "point": "M10 12a2 2 0 1 0 4 0 2 2 0 0 0-4 0z M12 3v5 M12 16v5 M3 12h5 M16 12h5",
    "axis": "M3 21l4-4 M9.5 14.5l1-1 M13 11l4-4 M19.5 4.5l1-1 M15 3.5h5.5V9",
    "plane": "M2.5 17.5L7.5 6.5h14l-5 11z M7 12h9",
    "line": "M4 19L20 5 M2.5 17.5l3 3 M18.5 3.5l3 3",
    "versions": "M4 8h14 M14 4l4 4-4 4 M20 16H6 M10 12l-4 4 4 4",
    "components": "M4 4h6v6H4z M14 4h6v6h-6z M4 14h6v6H4z M14 14h6v6h-6z",
    "import": "M13 3H6v6 M6 16v5h12V8l-5-5v5h5 M2 13h11 M10 10l3 3-3 3",
    "text_size": "M3 18l5-13 5 13 M5 13h6 M14 18l3.5-9 3.5 9 M15.5 15h4",
    "larger": "M5 12h14 M12 5v14",
    "smaller": "M5 12h14",
    "reset_size": "M4 5v5h5 M4 10a8 8 0 1 1 2 8",
    "search": "M16 10a6 6 0 1 1-12 0 6 6 0 0 1 12 0z M14.5 14.5L21 21",
    "vendors": "M3 10l2-5h14l2 5z M5 10v10h14V10 M9 20v-6h6v6",
    "manufacturers": "M3 21V10l6 3V9l6 4V4h4l2 17z M7 17h1 M11 17h1 M15 17h1",
    "stock": "M5 7v13h14V7 M3 3h18v4H3z M9 12h6",
    "skills": "M5 3h11l3 3v15H5z M8 9h8 M8 13h8 M8 17h5",  # a page of instructions
    "terminal": "M3 5h18v14H3z M6 9l3 3-3 3 M12 15h5",
    "about": "M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0z M12 11v6 M12 7v.2",
    "dimension": "M4 7v10 M20 7v10 M4 12h16 M7 9.5L4 12l3 2.5 M17 9.5l3 2.5-3 2.5",
    "measure": "M3 15.5L15.5 3 21 8.5 8.5 21z M7 11.5l2 2 M10 8.5l2 2 M13 5.5l2 2",
    # the view bar's toggles and the Reference menu's kinds
    "bodies": "M12 3l8 4.5v9L12 21l-8-4.5v-9z M4 7.5l8 4.5 8-4.5 M12 12v9",
    "faces": "M3 18l4-12h14l-4 12z M9 15l5-6 M12 16l5-6",
    "vertices": "M12 14L4 20 M12 14l8 6 M12 14V3 M9.5 14a2.5 2.5 0 1 0 5 0 2.5 2.5 0 0 0-5 0z",
    "edges": "M6 18L18 6 M3.5 18a2.5 2.5 0 1 0 5 0 2.5 2.5 0 0 0-5 0z M15.5 6a2.5 2.5 0 1 0 5 0 2.5 2.5 0 0 0-5 0z",
    "clear": "M6 6l12 12 M18 6L6 18",
    "flat": "M3 7h18v10H3z M12 7v2.5 M12 11v2 M12 14.5V17",
    "joints": "M12 21V3 M9 6l3-3 3 3 M5 14a7 3 0 0 0 14 0 M17 11.5l2 2.5-2.5 1",
    "cosmetics": "M3 15c1.5-4 3-4 4.5 0s3 4 4.5 0 3-4 4.5 0 3 4 4.5 0 M3 9h18",
    "reference": "M12 3v18 M3 12h18 M9 12a3 3 0 1 0 6 0 3 3 0 0 0-6 0z",
    "primary": "M12 12V3l7 3.5v9 M12 12l7 3.5 M12 12l-7 3.5 7 3.5 7-3.5 M12 3L5 6.5v9",
    "points": "M4 19L20 5 M2.5 19a1.5 1.5 0 1 0 3 0 1.5 1.5 0 0 0-3 0z M18.5 5a1.5 1.5 0 1 0 3 0 1.5 1.5 0 0 0-3 0z "
              "M4 7a2 2 0 1 0 4 0 2 2 0 0 0-4 0z",
    "datums": "M6 21h12l-6-8z M12 13V3 M8 3h8",
    # hide and show (the viewport's and the tree's right-click menus)
    "show": "M2 12s3.6-6.5 10-6.5S22 12 22 12s-3.6 6.5-10 6.5S2 12 2 12z M15 12a3 3 0 1 1-6 0 3 3 0 0 1 6 0z",
    "hide": "M2 12s3.6-6.5 10-6.5S22 12 22 12s-3.6 6.5-10 6.5S2 12 2 12z M15 12a3 3 0 1 1-6 0 3 3 0 0 1 6 0z "
            "M4 4l16 16",
    "isolate": "M12 7l5 2.8v5.4L12 18l-5-2.8V9.8z M3 7V3h4 M17 3h4v4 M21 17v4h-4 M7 21H3v-4",
}


def brand_icon() -> QIcon:
    return QIcon(str(Path(__file__).with_name("gusset.svg")))


def action_icon(name: str, checked: bool = False) -> QIcon:
    """A line icon in the muted text colour (greyed when disabled); ``checked``: in the accent colour while its
    button or action is checked, as a checked view bar pill's text is."""
    icon = QIcon()
    states = [(MUTE, QIcon.Mode.Normal, QIcon.State.Off), (DISABLED, QIcon.Mode.Disabled, QIcon.State.Off)]
    if checked:
        states += [(ACCENT, QIcon.Mode.Normal, QIcon.State.On), (DISABLED, QIcon.Mode.Disabled, QIcon.State.On)]
    for color, mode, state in states:
        svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24">'
               f'<path d="{_GLYPHS[name]}" fill="none" stroke="{color}" stroke-width="1.8" '
               f'stroke-linecap="round" stroke-linejoin="round"/></svg>')
        renderer = QSvgRenderer(svg.encode())
        # Native menus and the main toolbar use slightly different logical sizes.
        for size in (16, 18):
            for ratio in (1, 2):
                pixmap = QPixmap(size * ratio, size * ratio)
                pixmap.fill(Qt.GlobalColor.transparent)
                with QPainter(pixmap) as painter:
                    renderer.render(painter)
                pixmap.setDevicePixelRatio(ratio)
                icon.addPixmap(pixmap, mode, state)
    return icon

"""The app's colours, picked once per platform.

Linux gets the Ubuntu theme (Yaru: orange accent, neutral greys, the Ubuntu Sans font when it
is installed); other platforms keep the classic blue on warm grey. ``GUSSET_THEME=ubuntu`` or
``GUSSET_THEME=classic`` overrides the choice. Widgets read colours from the module constants
(``ACCENT``, ``MUTE``...) in HTML, and write style sheets with ``qss()``, whose ``$accent``-style
placeholders name the tokens below, so no widget code holds a colour literal.
"""

from __future__ import annotations

import os
import sys
from dataclasses import asdict, dataclass
from string import Template


@dataclass(frozen=True)
class Theme:
    name: str
    window: str  # main background
    chrome: str  # tool bar, dock titles, status bar, tabs
    surface: str  # panels and inputs
    surface_alt: str  # model tree, cards, side panels
    border: str
    border_soft: str
    text: str
    mute: str  # secondary text
    disabled: str
    accent: str  # checked buttons, links, focus, the primary action
    accent_hover: str  # the primary action under the mouse or pressed
    on_accent: str  # text on the accent
    accent_soft: str  # selected rows
    accent_tint: str  # chips, the Mate bar, a selected card
    brand: str  # the GUSSET word in the tool bar
    ok: str
    warn: str
    error: str
    notice_bg: str
    notice_border: str
    agent_bg: str
    radius: int  # buttons and inputs, px
    font: tuple[str, ...]  # preferred families, first installed wins; empty keeps Qt's default
    # viewport (0-1 RGB)
    view_top: tuple[float, float, float]
    view_bottom: tuple[float, float, float]
    select: tuple[float, float, float]
    hover: tuple[float, float, float]
    highlight: dict[str, tuple[float, float, float]]  # DFM / check severity -> colour
    diff: dict[str, tuple[float, float, float]]  # a diff: added and removed material, an unexplained pin, a
    # whole-task diff's outline around each part it touched


# Material removed in a diff uses the same cool red in both themes, distinct from the orange
# accent, warning highlights and unexplained pins even when the removed material is translucent.
DIFF_REMOVED = (0.80, 0.10, 0.18)


CLASSIC = Theme(
    name="classic",
    window="#f6f5f2",
    chrome="#efede8",
    surface="#ffffff",
    surface_alt="#faf9f6",
    border="#d8d5cd",
    border_soft="#e6e3dc",
    text="#1d1f24",
    mute="#6b6860",
    disabled="#b8b5ad",
    accent="#2f6fde",
    accent_hover="#2a63c7",
    on_accent="#ffffff",
    accent_soft="#e6eefc",
    accent_tint="#eef3fd",
    brand="#1d1f24",
    ok="#3d7a3a",
    warn="#c96f1c",
    error="#b3261e",
    notice_bg="#fff6e5",
    notice_border="#e7b98a",
    agent_bg="#fbfcff",
    radius=5,
    font=(),
    view_top=(0.984, 0.984, 0.980),
    view_bottom=(0.900, 0.898, 0.882),
    select=(0.184, 0.435, 0.871),
    hover=(0.48, 0.66, 0.98),
    highlight={"error": (0.86, 0.16, 0.12), "warning": (0.96, 0.55, 0.10), "info": (0.18, 0.44, 0.87)},
    diff={"added": (0.20, 0.66, 0.28), "removed": DIFF_REMOVED, "unexplained": (0.79, 0.44, 0.11),
          "outline": (0.30, 0.33, 0.40)},
)

# Yaru (Ubuntu's GTK theme): Ubuntu orange #E95420, aubergine #77216F, neutral greys. Warnings
# are amber rather than orange so they never read as the accent.
UBUNTU = Theme(
    name="ubuntu",
    window="#f7f7f7",
    chrome="#ededed",
    surface="#ffffff",
    surface_alt="#fafafa",
    border="#d7d7d7",
    border_soft="#e7e7e7",
    text="#2e2e2e",
    mute="#6e6e6e",
    disabled="#b4b4b4",
    accent="#e95420",
    accent_hover="#c7441a",
    on_accent="#ffffff",
    accent_soft="#fbe2d7",
    accent_tint="#fdf1ec",
    brand="#77216f",
    ok="#0e8420",
    warn="#9c6e03",
    error="#c7162b",
    notice_bg="#fef7e6",
    notice_border="#f0c674",
    agent_bg="#fcfcfc",
    radius=6,
    font=("Ubuntu Sans", "Ubuntu"),
    view_top=(0.988, 0.988, 0.988),
    view_bottom=(0.886, 0.878, 0.871),
    select=(0.914, 0.329, 0.125),
    hover=(0.98, 0.67, 0.52),
    highlight={"error": (0.78, 0.09, 0.17), "warning": (0.90, 0.65, 0.04), "info": (0.47, 0.13, 0.44)},
    diff={"added": (0.06, 0.60, 0.20), "removed": DIFF_REMOVED, "unexplained": (0.61, 0.43, 0.01),
          "outline": (0.33, 0.31, 0.33)},
)

THEMES = {t.name: t for t in (CLASSIC, UBUNTU)}


def choose(platform: str | None = None, env: dict[str, str] | None = None) -> Theme:
    env = os.environ if env is None else env
    name = env.get("GUSSET_THEME", "").strip().lower()
    if name in THEMES:
        return THEMES[name]
    platform = sys.platform if platform is None else platform
    return UBUNTU if platform.startswith("linux") else CLASSIC


CURRENT = choose()

WINDOW = CURRENT.window
CHROME = CURRENT.chrome
SURFACE = CURRENT.surface
SURFACE_ALT = CURRENT.surface_alt
BORDER = CURRENT.border
BORDER_SOFT = CURRENT.border_soft
TEXT = CURRENT.text
MUTE = CURRENT.mute
DISABLED = CURRENT.disabled
ACCENT = CURRENT.accent
ON_ACCENT = CURRENT.on_accent
ACCENT_SOFT = CURRENT.accent_soft
OK = CURRENT.ok
WARN = CURRENT.warn
ERROR = CURRENT.error
ACCENT_HOVER = CURRENT.accent_hover
ACCENT_TINT = CURRENT.accent_tint
NOTICE_BG = CURRENT.notice_bg
NOTICE_BORDER = CURRENT.notice_border


def css_rgb(c: tuple[float, float, float]) -> str:
    """A viewer colour (0–1 RGB) for a card's HTML."""
    return "rgb({}, {}, {})".format(*(round(255 * v) for v in c))


DIFF_ADDED_CSS = css_rgb(CURRENT.diff["added"])  # the diff's added material, as a card's legend shows it
DIFF_REMOVED_CSS = css_rgb(CURRENT.diff["removed"])


def tokens(theme: Theme | None = None) -> dict[str, str]:
    t = theme or CURRENT
    out = {k: str(v) for k, v in asdict(t).items() if isinstance(v, str | int)}
    out["radius_sm"] = str(max(t.radius - 2, 3))
    out["radius_lg"] = str(t.radius + 3)
    return out


def qss(template: str, theme: Theme | None = None) -> str:
    """Fill a style sheet's ``$token`` placeholders (``$accent``, ``${radius}px``...)."""
    return Template(template).substitute(tokens(theme))


def font_family(theme: Theme | None = None) -> str | None:
    """The theme's first installed font family (needs a QApplication), or None."""
    t = theme or CURRENT
    if not t.font:
        return None
    from PySide6.QtGui import QFontDatabase

    families = set(QFontDatabase.families())
    return next((f for f in t.font if f in families), None)


def apply(app, theme: Theme | None = None) -> None:
    """App-wide parts of the theme a widget style sheet cannot reach: the font, the palette that
    Fusion draws check boxes, focus rings and text selection with, and Qt's own fades for menus,
    combo boxes and tool tips."""
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QColor, QPalette

    from . import motion

    t = theme or CURRENT
    family = font_family(t)
    if family:
        font = app.font()
        font.setFamily(family)
        app.setFont(font)
    if t.name != "classic":
        pal = app.palette()
        role = QPalette.ColorRole
        for r, c in ((role.Window, t.window), (role.Base, t.surface), (role.AlternateBase, t.surface_alt),
                     (role.Button, t.surface), (role.Text, t.text), (role.WindowText, t.text),
                     (role.ButtonText, t.text), (role.ToolTipBase, t.surface), (role.ToolTipText, t.text),
                     (role.Highlight, t.accent), (role.HighlightedText, t.on_accent), (role.Link, t.accent),
                     (role.PlaceholderText, t.mute), (role.Accent, t.accent)):
            pal.setColor(r, QColor(c))
        pal.setColor(QPalette.ColorGroup.Disabled, role.Text, QColor(t.disabled))
        pal.setColor(QPalette.ColorGroup.Disabled, role.ButtonText, QColor(t.disabled))
        app.setPalette(pal)
    on = motion.enabled()
    for effect in (Qt.UIEffect.UI_AnimateMenu, Qt.UIEffect.UI_FadeMenu, Qt.UIEffect.UI_AnimateCombo,
                   Qt.UIEffect.UI_AnimateTooltip, Qt.UIEffect.UI_FadeTooltip):
        app.setEffectEnabled(effect, on)

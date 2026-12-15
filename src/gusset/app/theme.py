"""The app's colours, picked once at start: a family per platform, dark or light.

Linux gets the Ubuntu family (Yaru: orange accent, neutral greys, the Ubuntu Sans font when it
is installed); other platforms keep the classic blue on warm grey. Each family comes dark (the
default) or light; Settings ▸ Dark mode saves the user's choice (``SETTING_DARK``), read at the next
start. ``GUSSET_THEME`` overrides both: a family, a mode or both (``ubuntu``, ``light``,
``classic-dark``). Widgets read colours from the module constants (``ACCENT``, ``MUTE``...) in HTML,
and write style sheets with ``qss()``, whose ``$accent``-style placeholders name the tokens below,
so no widget code holds a colour literal.
"""

from __future__ import annotations

import os
import sys
import tomllib
from dataclasses import asdict, dataclass
from pathlib import Path
from string import Template


@dataclass(frozen=True)
class Theme:
    name: str  # "<family>-<dark|light>"
    family: str  # "ubuntu" or "classic"
    dark: bool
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
    accent_tint: str  # chips, the Mate card, a selected card
    related: str  # the bar of a model tree row that relates to the selected component (light blue; cyan
    # leaning in the classic family, whose accent is blue)
    related_tint: str  # and its fill
    brand: str  # the GUSSET word in the tool bar
    show: str  # Show me: its pill, the faces and edges it points at, in every theme family (never the accent)
    show_hover: str
    on_show: str
    ok: str
    warn: str
    error: str
    notice_bg: str
    notice_border: str
    agent_bg: str
    radius: int  # buttons and inputs, px
    font: tuple[str, ...]  # preferred families, first installed wins; empty keeps Qt's default
    # viewport (0-1 RGB; the background is linear: the view draws into an sRGB buffer, so 0.025 shows as #2b2b2b)
    view_top: tuple[float, float, float]
    view_bottom: tuple[float, float, float]
    select: tuple[float, float, float]  # the selection's colour where it is not a highlight (a diff's pins)
    highlight: dict[str, tuple[float, float, float]]  # DFM / check severity -> colour
    diff: dict[str, tuple[float, float, float]]  # a diff: added and removed material, an unexplained pin, a
    # whole-task diff's outline around each part it touched; the change list's kinds: added, removed, changed (amber,
    # apart from the selection's accent) and unlisted (a change no note explains: grey)
    # The viewport's ground disc (GPU tier, app/look.py): base colour and emission, tuned so the open floor meets
    # view_bottom where it fades out.
    ground: tuple[tuple[float, float, float], float]
    # The grid drawn on the ground (app/look.py's ``Grid``): its lines' colour, and the opacity of its faintest and
    # strongest lines (a level fades in as it grows from the finest spacing shown to ten times that)
    grid: tuple[tuple[float, float, float], float, float]
    edge: tuple[float, float, float]  # the lines tracing a body's edges and its outline (app/look.py)
    edge_on_dark: tuple[float, float, float]  # the same on a near-black finish (black oxide, a motor's paint)
    cube: tuple[tuple[float, float, float], tuple[float, float, float]]  # the view cube: box and label colours
    # datums, dimensions and constraints in the viewport (app/annotations.py), as sRGB hex: lines, tag text and fill
    annotation: dict[str, str]
    # the busy gears in the viewport's corner (app/busy_gear.py), as sRGB hex: the kernel's and the agents'
    gear: tuple[str, str]


# Datums are one cyan in each mode; dimensions are near-white on the dark viewport and near-black on the light one;
# a constraint that holds is green, and a missed target or broken constraint red. Under the cursor or selected, each
# keeps its own colours a little stronger (``stronger``, below).
ANNOTATION_DARK = {"datum": "#3ec6e0", "datum_text": "#c4f1f9", "datum_fill": "#173a42",
                   "primary": "#9aa4ad", "primary_text": "#8d969e",
                   "dimension": "#f2f2f2", "dimension_text": "#f4f4f4", "dimension_fill": "#2b2b2b",
                   "ok": "#9fdc9a", "ok_text": "#c9f0c6", "off": "#ff6b6b", "off_text": "#ffd6d6", "off_fill": "#4d1c1c",
                   "anchor_text": "#ffd98a", "anchor_fill": "#3d2f12"}
ANNOTATION_LIGHT = {"datum": "#00839b", "datum_text": "#004a59", "datum_fill": "#dcf3f7",
                    "primary": "#6b7680", "primary_text": "#6b7680",
                    "dimension": "#262626", "dimension_text": "#1d1d1d", "dimension_fill": "#fbfbfb",
                    "ok": "#0e8420", "ok_text": "#0b5e18", "off": "#c7162b", "off_text": "#8f0d1d", "off_fill": "#fde3e3",
                    "anchor_text": "#7a4b00", "anchor_fill": "#fdf0d2"}

# Highlights: whatever lights up (a part, face or edge under the cursor or selected; a datum, reference, dimension,
# constraint or joint glyph; the snaps and picks of the Dimension, Measure, Point, Axis, Plane and Line tools) keeps its
# own colour, a little brighter, never a colour of its own. A part's (and a snap's or pick's on a part) is its finish
# lifted toward white (``lift``); an annotation's lines and tag step away from the viewport (``stronger``: toward white
# on the dark one, toward black on the light one, where white would fade them into the background). Hover is a small
# step, a pick (selected) a larger one; lines are also drawn a little wider. A finding's, Show me's and a diff's colours
# say what they mean, so they keep their own (``highlight``, ``show``, ``diff``).
# A part under the cursor, and selected: its finish this far toward white, on the dark viewport and the light one. A
# body is lit and shaded as its finish is, so its highlight shows about half its lift: on the dark one a steel face
# goes from 187 (of 255) to 205 under the cursor and 228 selected. The light viewport is near white, so a part lifts
# less there, or selected it would fade into the background.
PART_LIFT = {"dark": (0.50, 0.65), "light": (0.40, 0.55)}
SNAP_LIFT = 0.45  # a tool's snap outline and marker on a part (a thin line: a little more than a body's hover)
SNAP_PICK_LIFT = 0.70  # and its picks
LINE_HOVER = 0.35  # an annotation's lines under the cursor, toward white (dark) or black (light)
LINE_PICK = 0.6
FILL_HOVER = 0.10  # its tag's fill
FILL_PICK = 0.20
LIGHT_STEP = 0.6  # on the light viewport a step toward black is this much of one toward white on the dark (black
# comes on faster: a full step would turn the datums' teal nearly black)
HOVER_WIDTH = 1.0  # px added to a line under the cursor
PICK_WIDTH = 1.5  # and to a selected one


def _encode(v: float) -> float:
    v = min(max(v, 0.0), 1.0)
    return 12.92 * v if v <= 0.0031308 else 1.055 * v ** (1 / 2.4) - 0.055


def _decode(v: float) -> float:
    v = min(max(v, 0.0), 1.0)
    return v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4


def _mix(color: str | tuple[float, float, float], toward: float, t: float):
    """``color`` (sRGB ``#rrggbb``, or linear 0–1 RGB as the viewport takes it) moved ``t`` of the way to white (1) or
    black (0) as the eye sees it (in sRGB), returned in the same form."""
    if isinstance(color, str):
        rgb = [int(color[i:i + 2], 16) / 255 for i in (1, 3, 5)]
        return "#{:02x}{:02x}{:02x}".format(*(round(255 * (c + (toward - c) * t)) for c in rgb))
    return tuple(_decode(c + (toward - c) * t) for c in (_encode(v) for v in color))


def lift(color, t: float):
    """A highlight of something with its own colour (a part's finish): that colour ``t`` of the way to white."""
    return _mix(color, 1.0, t)


def stronger(color, t: float, dark: bool | None = None):
    """A highlight of a line or tag on the viewport: its colour ``t`` of the way from the viewport's background (to
    white on a dark theme, to black on a light one)."""
    dark = CURRENT.dark if dark is None else dark
    return _mix(color, 1.0, t) if dark else _mix(color, 0.0, LIGHT_STEP * t)

# Material removed in a diff uses the same cool red in both themes, distinct from the orange
# accent, warning highlights and unexplained pins even when the removed material is translucent.
DIFF_REMOVED = (0.80, 0.10, 0.18)

# Mark up's pen (app/markup.py): solid magenta ink over the model in both modes, apart from the accent, the diff's
# red and green and the annotations' colours, and the letter on its badges.
PEN = "#ff2d95"
PEN_TEXT = "#ffffff"


CLASSIC = Theme(
    name="classic-light",
    family="classic",
    dark=False,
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
    related="#38b2dc",
    related_tint="#e2f5fb",
    brand="#1d1f24",
    show="#2f6fde",
    show_hover="#2a63c7",
    on_show="#ffffff",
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
    highlight={"error": (0.86, 0.16, 0.12), "warning": (0.96, 0.55, 0.10), "info": (0.18, 0.44, 0.87)},
    diff={"added": (0.20, 0.66, 0.28), "removed": DIFF_REMOVED, "unexplained": (0.79, 0.44, 0.11),
          "outline": (0.30, 0.33, 0.40), "changed": (0.85, 0.52, 0.05), "unlisted": (0.45, 0.45, 0.45)},
    ground=((0.30, 0.30, 0.30), 0.66),
    grid=((0.10, 0.10, 0.11), 0.16, 0.36),
    edge=(0.10, 0.10, 0.11),
    edge_on_dark=(0.32, 0.32, 0.33),
    cube=((0.97, 0.97, 0.96), (0.0, 0.0, 0.0)),
    annotation=ANNOTATION_LIGHT,
    gear=("#d9661f", "#2f6fde"),
)

# Yaru (Ubuntu's GTK theme): Ubuntu orange #E95420, aubergine #77216F, neutral greys. Warnings
# are amber rather than orange so they never read as the accent.
UBUNTU = Theme(
    name="ubuntu-light",
    family="ubuntu",
    dark=False,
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
    related="#5a9ef5",
    related_tint="#e3effd",
    brand="#77216f",
    show="#2f6fde",
    show_hover="#2a63c7",
    on_show="#ffffff",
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
    highlight={"error": (0.78, 0.09, 0.17), "warning": (0.90, 0.65, 0.04), "info": (0.47, 0.13, 0.44)},
    diff={"added": (0.06, 0.60, 0.20), "removed": DIFF_REMOVED, "unexplained": (0.61, 0.43, 0.01),
          "outline": (0.33, 0.31, 0.33), "changed": (0.86, 0.56, 0.02), "unlisted": (0.45, 0.45, 0.45)},
    ground=((0.30, 0.30, 0.30), 0.66),
    grid=((0.10, 0.10, 0.11), 0.16, 0.36),
    edge=(0.10, 0.10, 0.11),
    edge_on_dark=(0.32, 0.32, 0.33),
    cube=((0.97, 0.97, 0.96), (0.0, 0.0, 0.0)),
    annotation=ANNOTATION_LIGHT,
    gear=("#e95420", "#2f6fde"),
)

# The dark themes keep each family's accent and selection; panels are near-black greys (warm for classic, neutral
# for Ubuntu as in Yaru dark), text is off-white, and status colours are lifted so they read on the dark. The
# viewport is a charcoal gradient a little lighter than the panels, so dark parts (black oxide, a motor's can) still
# stand out from it.
CLASSIC_DARK = Theme(
    name="classic-dark",
    family="classic",
    dark=True,
    window="#252422",
    chrome="#2d2c29",
    surface="#33322f",
    surface_alt="#2a2926",
    border="#4a4843",
    border_soft="#3b3a36",
    text="#ecebe7",
    mute="#a9a69e",
    disabled="#6b6963",
    accent="#4c8dff",
    accent_hover="#6ba1ff",
    on_accent="#ffffff",
    accent_soft="#223a60",
    accent_tint="#1d2b42",
    related="#62cdee",
    related_tint="#18394a",
    brand="#ecebe7",
    show="#3d85f0",
    show_hover="#5b9bff",
    on_show="#ffffff",
    ok="#6cc068",
    warn="#e3a15b",
    error="#f06a62",
    notice_bg="#3a3022",
    notice_border="#8a673a",
    agent_bg="#232220",
    radius=5,
    font=(),
    view_top=(0.165, 0.163, 0.157),
    view_bottom=(0.072, 0.071, 0.068),
    select=(0.298, 0.553, 1.0),
    highlight={"error": (0.94, 0.27, 0.22), "warning": (0.98, 0.62, 0.18), "info": (0.35, 0.60, 1.0)},
    diff={"added": (0.30, 0.78, 0.38), "removed": DIFF_REMOVED, "unexplained": (0.90, 0.56, 0.20),
          "outline": (0.70, 0.73, 0.80), "changed": (0.96, 0.65, 0.14), "unlisted": (0.54, 0.54, 0.54)},
    ground=((0.08, 0.08, 0.08), 0.06),
    grid=((0.80, 0.80, 0.82), 0.07, 0.16),
    edge=(0.06, 0.06, 0.065),
    edge_on_dark=(0.26, 0.26, 0.27),
    cube=((0.30, 0.30, 0.30), (0.92, 0.92, 0.92)),
    annotation=ANNOTATION_DARK,
    gear=("#f07c35", "#3d85f0"),
)

UBUNTU_DARK = Theme(
    name="ubuntu-dark",
    family="ubuntu",
    dark=True,
    window="#242424",
    chrome="#2c2c2c",
    surface="#323232",
    surface_alt="#292929",
    border="#474747",
    border_soft="#383838",
    text="#eeeeee",
    mute="#a8a8a8",
    disabled="#686868",
    accent="#e95420",
    accent_hover="#f0703f",
    on_accent="#ffffff",
    accent_soft="#5a2a18",
    accent_tint="#3b2720",
    related="#7ab8ff",
    related_tint="#2a4a6b",
    brand="#d7a6d0",
    show="#3d85f0",
    show_hover="#5b9bff",
    on_show="#ffffff",
    ok="#4fbf62",
    warn="#e5b64a",
    error="#f0625f",
    notice_bg="#3a3220",
    notice_border="#8c6f2b",
    agent_bg="#222222",
    radius=6,
    font=("Ubuntu Sans", "Ubuntu"),
    view_top=(0.165, 0.165, 0.165),
    view_bottom=(0.072, 0.072, 0.072),
    select=(0.914, 0.329, 0.125),
    highlight={"error": (0.94, 0.20, 0.25), "warning": (0.95, 0.72, 0.15), "info": (0.75, 0.45, 0.72)},
    diff={"added": (0.20, 0.76, 0.34), "removed": DIFF_REMOVED, "unexplained": (0.85, 0.62, 0.12),
          "outline": (0.74, 0.72, 0.74), "changed": (0.96, 0.65, 0.14), "unlisted": (0.54, 0.54, 0.54)},
    ground=((0.08, 0.08, 0.08), 0.06),
    grid=((0.80, 0.80, 0.82), 0.07, 0.16),
    edge=(0.06, 0.06, 0.065),
    edge_on_dark=(0.26, 0.26, 0.27),
    cube=((0.30, 0.30, 0.30), (0.92, 0.92, 0.92)),
    annotation=ANNOTATION_DARK,
    gear=("#e95420", "#3d85f0"),
)

THEMES = {t.name: t for t in (CLASSIC_DARK, CLASSIC, UBUNTU_DARK, UBUNTU)}
FAMILIES = ("ubuntu", "classic")
SETTING_DARK = "appearance/dark"  # Settings ▸ Dark mode (QSettings, bool); read at start


def saved_dark() -> bool | None:
    """The user's Settings ▸ Dark mode choice, or None when they never chose."""
    try:
        from .settings import app_settings

        value = app_settings().value(SETTING_DARK)
    except Exception:  # noqa: BLE001 - no Qt settings: the default
        return None
    if value is None:
        return None
    return str(value).strip().lower() in ("true", "1", "yes")


def choose(platform: str | None = None, env: dict[str, str] | None = None, dark: bool | None = None) -> Theme:
    """The theme to use: ``GUSSET_THEME``'s family and mode (``ubuntu``, ``light``, ``classic-dark``...) over the
    platform's family and ``dark`` (the user's saved choice; None: dark, the default)."""
    env = os.environ if env is None else env
    words = set(env.get("GUSSET_THEME", "").strip().lower().replace("_", "-").split("-"))
    platform = sys.platform if platform is None else platform
    family = next((f for f in FAMILIES if f in words), "ubuntu" if platform.startswith("linux") else "classic")
    if "light" in words:
        dark = False
    elif "dark" in words:
        dark = True
    return THEMES[f"{family}-{'light' if dark is False else 'dark'}"]


CURRENT = choose(dark=saved_dark())
HOVER_LIFT, PICK_LIFT = PART_LIFT["dark" if CURRENT.dark else "light"]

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
RELATED = CURRENT.related
RELATED_TINT = CURRENT.related_tint
NOTICE_BG = CURRENT.notice_bg
NOTICE_BORDER = CURRENT.notice_border
SHOW = CURRENT.show
ON_SHOW = CURRENT.on_show


def css_rgb(c: tuple[float, float, float]) -> str:
    """A viewer colour (0–1 RGB) for a card's HTML."""
    return "rgb({}, {}, {})".format(*(round(255 * v) for v in c))


def srgb_hex(c: tuple[float, float, float]) -> str:
    """A viewer colour (linear 0–1 RGB, as the viewport shows it in its sRGB buffer) as a widget's ``#rrggbb``."""

    def encode(v: float) -> int:
        v = min(max(v, 0.0), 1.0)
        return round(255 * (12.92 * v if v <= 0.0031308 else 1.055 * v ** (1 / 2.4) - 0.055))

    return "#{:02x}{:02x}{:02x}".format(*(encode(v) for v in c))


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


def desktop_text_size() -> int:
    """Qt's application font in logical pixels (the screen scale is applied separately).
    Omarchy's text control updates the shell and GTK, but xcb can still have Qt's 9pt fallback.
    """
    from PySide6.QtGui import QFontInfo
    from PySide6.QtWidgets import QApplication

    size = QFontInfo(QApplication.font()).pixelSize()
    if (size == 12 and os.environ.get("HYPRLAND_INSTANCE_SIGNATURE") and os.environ.get("WAYLAND_DISPLAY")
            and "QT_FONT_DPI" not in os.environ):
        try:
            path = Path.home() / ".config/omarchy/shell.toml"
            base = tomllib.loads(path.read_text(encoding="utf-8"))["font"]["base-size"]
            if isinstance(base, int) and 9 <= base <= 20:
                return base
        except (OSError, ValueError, KeyError, TypeError):
            pass
    return size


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
    # the window frame (Windows' title bar) and native dialogs follow the theme, not the desktop's own scheme
    app.styleHints().setColorScheme(Qt.ColorScheme.Dark if t.dark else Qt.ColorScheme.Light)
    family = font_family(t)
    if family:
        font = app.font()
        font.setFamily(family)
        app.setFont(font)
    if t.dark or t.family != "classic":  # classic light keeps Fusion's own palette
        pal = app.palette()
        role = QPalette.ColorRole
        for r, c in ((role.Window, t.window), (role.Base, t.surface), (role.AlternateBase, t.surface_alt),
                     (role.Button, t.surface), (role.Text, t.text), (role.WindowText, t.text),
                     (role.ButtonText, t.text), (role.ToolTipBase, t.surface), (role.ToolTipText, t.text),
                     (role.Highlight, t.accent), (role.HighlightedText, t.on_accent), (role.Link, t.accent),
                     (role.PlaceholderText, t.mute), (role.Accent, t.accent)):
            pal.setColor(r, QColor(c))
        if t.dark:  # Fusion's bevels, frames and check box rims: from the dark greys, not its light defaults
            for r, c in ((role.Light, t.border), (role.Midlight, t.border_soft), (role.Mid, t.border),
                         (role.Dark, t.window), (role.Shadow, t.window), (role.BrightText, t.on_accent)):
                pal.setColor(r, QColor(c))
        pal.setColor(QPalette.ColorGroup.Disabled, role.Text, QColor(t.disabled))
        pal.setColor(QPalette.ColorGroup.Disabled, role.ButtonText, QColor(t.disabled))
        app.setPalette(pal)
    on = motion.enabled()
    for effect in (Qt.UIEffect.UI_AnimateMenu, Qt.UIEffect.UI_FadeMenu, Qt.UIEffect.UI_AnimateCombo,
                   Qt.UIEffect.UI_AnimateTooltip, Qt.UIEffect.UI_FadeTooltip):
        app.setEffectEnabled(effect, on)

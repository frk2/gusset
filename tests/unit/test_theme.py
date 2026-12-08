"""The app theme: Ubuntu (orange) on Linux, classic elsewhere, dark by default; every colour comes from it."""

import re
from pathlib import Path

import pytest

from gusset.app import theme

APP = Path(theme.__file__).parent


def test_linux_gets_the_ubuntu_theme_and_others_classic():
    assert theme.choose("linux", {}).family == "ubuntu"
    assert theme.choose("win32", {}).family == "classic"
    assert theme.choose("darwin", {}).family == "classic"
    assert theme.choose("linux", {"GUSSET_THEME": "classic"}).family == "classic"
    assert theme.choose("win32", {"GUSSET_THEME": "Ubuntu"}).family == "ubuntu"
    assert theme.choose("linux", {"GUSSET_THEME": "nonsense"}).family == "ubuntu"


def test_dark_by_default_light_when_chosen():
    assert theme.choose("linux", {}) is theme.UBUNTU_DARK
    assert theme.choose("win32", {}) is theme.CLASSIC_DARK
    # the user's saved Settings ▸ Dark mode, and GUSSET_THEME over it
    assert theme.choose("linux", {}, dark=False) is theme.UBUNTU
    assert theme.choose("linux", {}, dark=True) is theme.UBUNTU_DARK
    assert theme.choose("linux", {"GUSSET_THEME": "light"}, dark=True) is theme.UBUNTU
    assert theme.choose("linux", {"GUSSET_THEME": "dark"}, dark=False) is theme.UBUNTU_DARK
    assert theme.choose("linux", {"GUSSET_THEME": "classic-light"}) is theme.CLASSIC
    assert theme.choose("darwin", {"GUSSET_THEME": "Ubuntu-Dark"}, dark=False) is theme.UBUNTU_DARK
    assert theme.choose("linux", {"GUSSET_THEME": "ubuntu"}, dark=False) is theme.UBUNTU
    for t in theme.THEMES.values():
        assert t.name == f"{t.family}-{'dark' if t.dark else 'light'}"


def test_saved_dark_mode(monkeypatch):
    from PySide6.QtCore import QSettings

    stored: dict[str, object] = {}
    monkeypatch.setattr(QSettings, "value", lambda self, key, *a, **k: stored.get(key))
    assert theme.saved_dark() is None  # never chosen: the default
    for raw, expected in (("true", True), (True, True), ("false", False), (False, False)):
        stored[theme.SETTING_DARK] = raw
        assert theme.saved_dark() is expected


def _luma(hex_colour: str) -> float:
    r, g, b = (int(hex_colour[i:i + 2], 16) / 255 for i in (1, 3, 5))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


@pytest.mark.parametrize("t", list(theme.THEMES.values()), ids=lambda t: t.name)
def test_text_reads_on_its_background(t):
    """Text is far from every background it sits on, and a dark theme is dark: panels and viewport."""
    for bg in (t.window, t.chrome, t.surface, t.surface_alt, t.agent_bg, t.accent_soft, t.accent_tint, t.notice_bg):
        assert abs(_luma(t.text) - _luma(bg)) > 0.55, (t.name, bg)
        assert abs(_luma(t.mute) - _luma(bg)) > 0.25, (t.name, bg)
    assert (_luma(t.window) < 0.2) == t.dark
    assert (max(t.view_bottom) < 0.1) == t.dark  # linear


def test_ubuntu_theme_is_ubuntu_orange():
    assert theme.UBUNTU.accent == "#e95420"
    assert theme.UBUNTU.select == pytest.approx((0xE9 / 255, 0x54 / 255, 0x20 / 255), abs=0.002)
    assert theme.UBUNTU.font[0] == "Ubuntu Sans"
    # a DFM warning must not look like the selection
    assert theme.UBUNTU.warn != theme.UBUNTU.accent
    assert theme.UBUNTU.highlight["warning"] != theme.UBUNTU.select


@pytest.mark.parametrize("t", list(theme.THEMES.values()), ids=lambda t: t.name)
def test_style_sheets_fill_every_token(t):
    from gusset.app.window import style_sheet

    css = style_sheet(t)
    assert "$" not in css
    assert t.accent in css and t.window in css
    assert ("QScrollBar" in css) == (t.family == "ubuntu")  # Ubuntu's extras only on Ubuntu
    assert css.count("{") == css.count("}")


def test_classic_keeps_the_original_blue():
    from gusset.app.window import style_sheet

    css = style_sheet(theme.CLASSIC)
    assert "QToolButton:checked { border-color: #2f6fde; color: #2f6fde; background: #ffffff; }" in css
    assert "#e95420" not in css


def test_no_colour_literals_outside_the_theme():
    """Widgets take colours from ``theme`` (scene.py keeps the provenance tag colours)."""
    hexes = re.compile(r"#[0-9a-fA-F]{6}\b|#[0-9a-fA-F]{3}\b(?![0-9a-fA-F])")
    found = []
    for path in sorted(APP.glob("*.py")):
        if path.name in ("theme.py", "scene.py"):
            continue
        for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            for m in hexes.finditer(line):
                found.append(f"{path.name}:{n}: {m.group(0)}")
    assert not found, found


def _luma(c) -> float:
    if isinstance(c, str):
        c = [int(c[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    else:
        c = [theme._encode(v) for v in c]
    return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]


def test_highlights_are_the_colour_a_little_brighter():
    """A highlight is never a colour of its own (the yellow snap was "too much"): a part's finish lifted a little
    toward white, a pick a little more; lines step away from the viewport, toward white on dark and black on light."""
    aluminum, steel = (0.88, 0.89, 0.89), (0.52, 0.53, 0.54)
    for base in (aluminum, steel, (0.80, 0.42, 0.10)):
        hover, pick = theme.lift(base, theme.HOVER_LIFT), theme.lift(base, theme.PICK_LIFT)
        assert _luma(base) < _luma(hover) < _luma(pick) < 0.99, (base, hover, pick)
        # still the same hue family: each channel keeps its order
        assert sorted(range(3), key=lambda i: base[i]) == sorted(range(3), key=lambda i: hover[i])
    # a step, not a jump to white: a hover lifts less than halfway (the shading shows about half of that)
    assert _luma(theme.lift(steel, theme.HOVER_LIFT)) - _luma(steel) <= 0.5 * (1 - _luma(steel)) + 1e-9
    assert theme.lift("#000000", 0.5) == "#808080" and theme.lift("#3ec6e0", 0.0) == "#3ec6e0"
    datum_dark, datum_light = theme.ANNOTATION_DARK["datum"], theme.ANNOTATION_LIGHT["datum"]
    assert _luma(theme.stronger(datum_dark, theme.LINE_HOVER, dark=True)) > _luma(datum_dark)
    assert _luma(theme.stronger(datum_light, theme.LINE_HOVER, dark=False)) < _luma(datum_light)
    assert theme.LINE_HOVER < theme.LINE_PICK and theme.FILL_HOVER < theme.FILL_PICK
    assert theme.HOVER_LIFT < theme.PICK_LIFT and theme.SNAP_LIFT < theme.SNAP_PICK_LIFT < 1.0
    for hover, pick in theme.PART_LIFT.values():
        assert 0 < hover < pick < 0.7
    assert theme.PART_LIFT["light"][1] < theme.PART_LIFT["dark"][1]  # on near white, a selected part keeps clear of it
    for table in (theme.ANNOTATION_DARK, theme.ANNOTATION_LIGHT):  # no snap, pick or hover colour of their own
        assert not {"snap", "pick", "pick_fill", "hover_text"} & set(table)


def test_camera_blend_ends_where_it_should():
    from OCP.gp import gp_Dir, gp_Pnt
    from OCP.Graphic3d import Graphic3d_Camera

    from gusset.app.viewer import blend_cameras

    a = Graphic3d_Camera()
    a.SetEyeAndCenter(gp_Pnt(0, -100, 0), gp_Pnt(0, 0, 0))
    a.SetUp(gp_Dir(0, 0, 1))
    a.SetScale(50.0)
    b = Graphic3d_Camera()
    b.SetEyeAndCenter(gp_Pnt(10, 0, 200), gp_Pnt(10, 0, 0))
    b.SetUp(gp_Dir(0, 1, 0))
    b.SetScale(200.0)
    out = Graphic3d_Camera()

    def state(c):
        e, ctr, up = c.Eye(), c.Center(), c.Up()
        return [e.X(), e.Y(), e.Z(), ctr.X(), ctr.Y(), ctr.Z(), up.X(), up.Y(), up.Z(), c.Scale()]

    blend_cameras(a, b, 0.0, out)
    assert state(out) == pytest.approx(state(a), abs=1e-6)
    blend_cameras(a, b, 1.0, out)
    assert state(out) == pytest.approx(state(b), abs=1e-6)
    blend_cameras(a, b, 0.5, out)
    assert out.Center().X() == pytest.approx(5.0)
    assert out.Distance() == pytest.approx(150.0)
    assert out.Scale() == pytest.approx(100.0)  # zoom changes geometrically: sqrt(50 * 200)
    d = out.Direction()  # halfway between looking along +Y and looking down -Z
    assert (d.X(), d.Y(), d.Z()) == pytest.approx((0.0, 2 ** -0.5, -(2 ** -0.5)), abs=1e-6)

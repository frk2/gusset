"""The app theme: Ubuntu (orange) on Linux, classic elsewhere; every colour comes from it."""

import re
from pathlib import Path

import pytest

from gusset.app import theme

APP = Path(theme.__file__).parent


def test_linux_gets_the_ubuntu_theme_and_others_classic():
    assert theme.choose("linux", {}).name == "ubuntu"
    assert theme.choose("win32", {}).name == "classic"
    assert theme.choose("darwin", {}).name == "classic"
    assert theme.choose("linux", {"GUSSET_THEME": "classic"}).name == "classic"
    assert theme.choose("win32", {"GUSSET_THEME": "Ubuntu"}).name == "ubuntu"
    assert theme.choose("linux", {"GUSSET_THEME": "nonsense"}).name == "ubuntu"


def test_ubuntu_theme_is_ubuntu_orange():
    assert theme.UBUNTU.accent == "#e95420"
    assert theme.UBUNTU.select == pytest.approx((0xE9 / 255, 0x54 / 255, 0x20 / 255), abs=0.002)
    assert theme.UBUNTU.font[0] == "Ubuntu Sans"
    # a DFM warning must not look like the selection
    assert theme.UBUNTU.warn != theme.UBUNTU.accent
    assert theme.UBUNTU.highlight["warning"] != theme.UBUNTU.select


@pytest.mark.parametrize("t", [theme.CLASSIC, theme.UBUNTU], ids=lambda t: t.name)
def test_style_sheets_fill_every_token(t):
    from gusset.app.window import style_sheet

    css = style_sheet(t)
    assert "$" not in css
    assert t.accent in css and t.window in css
    assert ("QScrollBar" in css) == (t.name == "ubuntu")  # Ubuntu's extras only on Ubuntu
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

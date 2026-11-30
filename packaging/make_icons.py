"""Render ``src/gusset/app/gusset.svg`` to the PNG and ICO icons the installers use.

    uv run python packaging/make_icons.py

Writes ``src/gusset/app/gusset.png`` (256 px, the window icon), ``packaging/icons/gusset-<n>.png``
(the Linux hicolor sizes) and ``packaging/icons/gusset.ico`` (Windows). Rerun it after changing the SVG.
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SVG = ROOT / "src/gusset/app/gusset.svg"
SIZES = (16, 24, 32, 48, 64, 128, 256)


def main() -> int:
    from PIL import Image
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QGuiApplication, QImage, QPainter
    from PySide6.QtSvg import QSvgRenderer

    QGuiApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts)
    app = QGuiApplication.instance() or QGuiApplication(["make_icons", "-platform", "offscreen"])
    out = ROOT / "packaging/icons"
    out.mkdir(parents=True, exist_ok=True)
    renderer = QSvgRenderer(str(SVG))
    for n in SIZES:
        img = QImage(n, n, QImage.Format.Format_ARGB32)
        img.fill(Qt.GlobalColor.transparent)
        p = QPainter(img)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        renderer.render(p)
        p.end()
        img.save(str(out / f"gusset-{n}.png"))
    (ROOT / "src/gusset/app/gusset.png").write_bytes((out / "gusset-256.png").read_bytes())
    big = Image.open(out / "gusset-256.png")
    big.save(out / "gusset.ico", sizes=[(n, n) for n in SIZES])
    del app
    print(f"icons written to {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

"""Build ``dist/gusset_<version>_amd64.deb`` from the frozen app in ``dist/gusset``.

    uv run --group package python packaging/linux/build_deb.py [--appimage]

The package installs
    /opt/gusset/                        the frozen app (packaging/build.py)
    /usr/bin/gusset                     a link to /opt/gusset/gusset
    /usr/share/applications/gusset.desktop, the hicolor icons, the gusset.toml MIME type
    /etc/apparmor.d/gusset-webengine    lets the in-app browser's helper use Chromium's sandbox
    /usr/share/doc/gusset/              copyright (pointing at /opt/gusset/_internal/licenses), changelog

Depends is computed: every shared library the bundle links to that it does not carry, mapped to its
Ubuntu package with ``dpkg -S`` on the build machine (CI builds on ubuntu-24.04), plus the libraries Qt
loads at run time (xcb, EGL/GLX, the cursor theme). ``--appimage`` also builds an AppImage with
appimagetool (``APPIMAGETOOL`` or one on PATH).
"""

from __future__ import annotations

import argparse
import gzip
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "src"))
from gusset import __version__  # noqa: E402

APP = ROOT / "dist" / "gusset"
PREFIX = "/opt/gusset"
# Loaded with dlopen by Qt's xcb platform and GL integrations, Chromium and the libraries Gusset bundles,
# so not always visible as a link-time dependency. Package names as of Ubuntu 24.04.
RUNTIME_DEPENDS = [
    "libgl1", "libegl1", "libglx0", "libopengl0", "libglu1-mesa", "libxkbcommon0", "libxkbcommon-x11-0",
    "libxcb-cursor0", "libxcb-icccm4", "libxcb-image0", "libxcb-keysyms1", "libxcb-randr0", "libxcb-render-util0",
    "libxcb-shape0", "libxcb-xinerama0", "libxcb-xfixes0", "libxcb-xkb1", "libx11-xcb1", "libfontconfig1",
    "libfreetype6", "libdbus-1-3", "libxrender1", "libxi6", "libxcursor1", "libxft2", "libxinerama1", "libnss3",
    "libxcomposite1", "libxdamage1", "libxrandr2", "libxtst6", "libxkbfile1", "libxshmfence1", "libgbm1",
    "libasound2t64 | libasound2", "xdg-utils",
]
RECOMMENDS = ["gnome-keyring | kwalletmanager", "libnotify-bin"]
IGNORE_PACKAGES = {"libc6", "libgcc-s1", "libstdc++6"}  # always present; versions differ by release


def needed_sonames(app: Path) -> set[str]:
    """Shared libraries the bundle's ELF files need that the bundle does not carry."""
    have = {p.name for p in app.rglob("*") if p.is_file() or p.is_symlink()}
    needed: set[str] = set()
    for p in app.rglob("*"):
        if not p.is_file() or p.is_symlink():
            continue
        with p.open("rb") as f:
            if f.read(4) != b"\x7fELF":
                continue
        out = subprocess.run(["objdump", "-p", str(p)], capture_output=True, text=True).stdout
        needed |= set(re.findall(r"^\s+NEEDED\s+(\S+)", out, re.M))
    return {n for n in needed if n not in have}


def packages_for(sonames: set[str]) -> tuple[set[str], list[str]]:
    cache = subprocess.run(["ldconfig", "-p"], capture_output=True, text=True).stdout
    paths: dict[str, str] = {}
    for line in cache.splitlines():
        m = re.match(r"\s+(\S+) \(libc6,x86-64[^)]*\) => (\S+)", line)
        if m and m.group(1) not in paths:
            paths[m.group(1)] = m.group(2)
    pkgs, missing = set(), []
    for so in sorted(sonames):
        path = paths.get(so)
        if not path:
            missing.append(so)
            continue
        real = str(Path(path).resolve())
        found = None
        for candidate in (path, real, real.replace("/usr/lib/", "/lib/"), path.replace("/lib/", "/usr/lib/", 1)):
            r = subprocess.run(["dpkg", "-S", candidate], capture_output=True, text=True)
            if r.returncode == 0:
                found = r.stdout.split(":")[0].strip()
                break
        if found:
            pkgs.add(found)
        else:
            missing.append(so)
    return pkgs - IGNORE_PACKAGES, missing


def installed_kb(root: Path) -> int:
    return sum(p.stat().st_size for p in root.rglob("*") if p.is_file() and not p.is_symlink()) // 1024


def stage(root: Path) -> None:
    if root.exists():
        shutil.rmtree(root)
    opt = root / PREFIX.lstrip("/")
    shutil.copytree(APP, opt, symlinks=True)
    (root / "usr/bin").mkdir(parents=True)
    os.symlink(f"{PREFIX}/gusset", root / "usr/bin/gusset")
    apps = root / "usr/share/applications"
    apps.mkdir(parents=True)
    (apps / "gusset.desktop").write_text((HERE / "gusset.desktop").read_text().replace("@EXEC@", f"{PREFIX}/gusset"))
    for png in (ROOT / "packaging/icons").glob("gusset-*.png"):
        n = png.stem.split("-")[1]
        d = root / f"usr/share/icons/hicolor/{n}x{n}/apps"
        d.mkdir(parents=True, exist_ok=True)
        shutil.copy2(png, d / "gusset.png")
    svg = root / "usr/share/icons/hicolor/scalable/apps"
    svg.mkdir(parents=True)
    shutil.copy2(ROOT / "src/gusset/app/gusset.svg", svg / "gusset.svg")
    mime = root / "usr/share/mime/packages"
    mime.mkdir(parents=True)
    shutil.copy2(HERE / "gusset-mime.xml", mime / "gusset.xml")
    aa = root / "etc/apparmor.d"
    aa.mkdir(parents=True)
    shutil.copy2(HERE / "apparmor-gusset", aa / "gusset-webengine")
    doc = root / "usr/share/doc/gusset"
    doc.mkdir(parents=True)
    (doc / "copyright").write_text(
        "Format: https://www.debian.org/doc/packaging-manuals/copyright-format/1.0/\n"
        "Upstream-Name: Gusset\nSource: https://github.com/frk2/gusset\n\n"
        "Files: *\nCopyright: Gusset contributors\nLicense: GPL-3.0-or-later\n"
        " Gusset is free software under the GNU General Public License, version 3 or later; the full text is in\n"
        " /usr/share/common-licenses/GPL-3 and /opt/gusset/_internal/licenses/LICENSE. Its source and gmsh's\n"
        " are in /opt/gusset/_internal/licenses/source/.\n .\n"
        " Gusset bundles third-party components under their own licenses (LGPL-3.0 Qt and PySide6, LGPL-2.1\n"
        " with exception Open CASCADE, GPL-2.0-or-later gmsh, and others). The inventory and every license text\n"
        " are in /opt/gusset/_internal/licenses/.\n", encoding="utf-8")
    with gzip.open(doc / "changelog.gz", "wb", compresslevel=9) as f:
        f.write((ROOT / "CHANGELOG.md").read_bytes())


def control(root: Path, depends: list[str]) -> None:
    debian = root / "DEBIAN"
    debian.mkdir()
    (debian / "control").write_text(
        f"Package: gusset\nVersion: {__version__}\nArchitecture: amd64\nSection: graphics\nPriority: optional\n"
        f"Maintainer: Gusset <noreply@github.com>\nInstalled-Size: {installed_kb(root)}\n"
        f"Depends: {', '.join(depends)}\nRecommends: {', '.join(RECOMMENDS)}\n"
        "Homepage: https://github.com/frk2/gusset\n"
        "Description: Agent-first CAD for functional mechanisms\n"
        " Gusset is a desktop CAD built on build123d and Open CASCADE. An agent (your own Claude Code\n"
        " subscription through the claude CLI) builds parts for their manufacturing process, places bought\n"
        " components from the catalog and connects them with joints.\n", encoding="utf-8")
    (debian / "conffiles").write_text("/etc/apparmor.d/gusset-webengine\n", encoding="utf-8")
    for script in ("postinst", "prerm", "postrm"):
        shutil.copy2(HERE / script, debian / script)
        (debian / script).chmod(0o755)


def build_deb(out_dir: Path) -> Path:
    root = ROOT / "build" / "deb" / "gusset"
    stage(root)
    sonames = needed_sonames(APP)
    pkgs, missing = packages_for(sonames)
    in_alternatives = {alt.strip() for d in RUNTIME_DEPENDS if "|" in d for alt in d.split("|")}
    depends = sorted(set(RUNTIME_DEPENDS) | (pkgs - in_alternatives), key=lambda s: s.split()[0])
    if missing:
        print(f"build_deb: no package found for {missing} (left out of Depends)")
    control(root, depends)
    deb = out_dir / f"gusset_{__version__}_amd64.deb"
    subprocess.run(["dpkg-deb", "--root-owner-group", "-Zxz", "-z6", "--threads-max=0", "--build", str(root), str(deb)],
                   check=True)
    (out_dir / "deb-depends.txt").write_text("\n".join(depends) + "\n", encoding="utf-8")
    print(f"build_deb: {deb} ({deb.stat().st_size / 1e6:.1f} MB); Depends: {', '.join(depends)}")
    return deb


def build_appimage(out_dir: Path) -> Path | None:
    tool = os.environ.get("APPIMAGETOOL") or shutil.which("appimagetool")
    if not tool:
        print("build_deb: appimagetool not found; no AppImage")
        return None
    appdir = ROOT / "build" / "Gusset.AppDir"
    if appdir.exists():
        shutil.rmtree(appdir)
    shutil.copytree(APP, appdir / "opt" / "gusset", symlinks=True)
    (appdir / "AppRun").write_text(
        '#!/bin/sh\nHERE="$(dirname "$(readlink -f "$0")")"\n'
        '# No AppArmor profile can name an AppImage\'s mount point, so on Ubuntu 24.04+ Chromium\'s user\n'
        '# namespace sandbox is unavailable to the in-app browser; its seccomp sandbox still applies.\n'
        'exec "$HERE/opt/gusset/gusset" "$@"\n', encoding="utf-8")
    (appdir / "AppRun").chmod(0o755)
    (appdir / "gusset.desktop").write_text((HERE / "gusset.desktop").read_text().replace("@EXEC@", "gusset")
                                           .replace("MimeType=application/x-gusset-project;\n", ""))
    shutil.copy2(ROOT / "packaging/icons/gusset-256.png", appdir / "gusset.png")
    image = out_dir / f"Gusset-{__version__}-x86_64.AppImage"
    env = dict(os.environ, ARCH="x86_64")
    subprocess.run([tool, "--no-appstream", "--comp", "zstd", str(appdir), str(image)], check=True, env=env)
    print(f"build_deb: {image} ({image.stat().st_size / 1e6:.1f} MB)")
    return image


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--appimage", action="store_true")
    p.add_argument("--out", default=str(ROOT / "dist"))
    args = p.parse_args(argv)
    if not (APP / "gusset").is_file():
        raise SystemExit("build_deb: build the app first (packaging/build.py)")
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    build_deb(out)
    if args.appimage:
        build_appimage(out)
    return 0


if __name__ == "__main__":
    sys.exit(main())

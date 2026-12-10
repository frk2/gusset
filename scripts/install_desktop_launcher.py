"""Install the per-user Linux launcher for a Gusset source checkout."""

from __future__ import annotations

import argparse
import os
import shutil
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]


def desktop_string(value: str) -> str:
    return value.replace("\\", r"\\").replace("\n", r"\n").replace("\r", r"\r").replace("\t", r"\t")


def exec_argument(value: str) -> str:
    # Exec has a quoting layer on top of the desktop entry's string escapes.
    value = value.replace("%", "%%")
    quoted = "".join("\\" + char if char in '\\"`$' else char for char in value)
    return desktop_string(f'"{quoted}"')


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--checkout", type=Path, default=REPO, help="checkout to launch (defaults to this checkout)")
    args = parser.parse_args()
    if not sys.platform.startswith("linux"):
        parser.error("this launcher is for Linux")
    checkout = args.checkout.resolve()
    if not (checkout / "src/gusset/app/main.py").is_file() or not (checkout / "uv.lock").is_file():
        parser.error(f"not a Gusset checkout: {checkout}")
    uv = shutil.which("uv")
    if not uv:
        parser.error("uv was not found on PATH")

    data = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share")
    if not data.is_absolute():
        data = Path.home() / ".local/share"
    icon = data / "icons/hicolor/scalable/apps/gusset.svg"
    icon.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(REPO / "src/gusset/app/gusset.svg", icon)

    entry = data / "applications/gusset.desktop"
    entry.parent.mkdir(parents=True, exist_ok=True)
    entry.write_text(
        "[Desktop Entry]\n"
        "Type=Application\n"
        "Name=Gusset\n"
        "Comment=Agent-first CAD for functional mechanisms\n"
        f"Exec={exec_argument(os.path.abspath(uv))} run --locked gusset\n"
        f"Path={desktop_string(str(checkout))}\n"
        "Icon=gusset\n"
        "Terminal=false\n"
        "Categories=Graphics;Engineering;\n"
        "StartupWMClass=Gusset\n"
        # the desktop shows Gusset as starting from the click; Qt ends the sequence when the first window maps
        "StartupNotify=true\n",
        encoding="utf-8",
    )
    print(f"Installed {entry} and {icon}")


if __name__ == "__main__":
    main()

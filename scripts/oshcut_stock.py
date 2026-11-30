"""Regenerate the development snapshot ``src/gusset/data/stock_oshcut.toml`` from OSH Cut's public
material list.

    uv run python scripts/oshcut_stock.py

The fetch itself is ``gusset.processes.oshcut`` (an installed Gusset runs the same code to download the
list on first use; the installers do not ship the snapshot). Run this by hand when OSH Cut's catalog
changes; tests use the snapshot and never fetch it.
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from gusset.processes.oshcut import FILE, refresh  # noqa: E402

OUT = ROOT / "src" / "gusset" / "data" / FILE


def main() -> int:
    out = refresh(OUT)
    print(f"wrote {out['path']}: {out['materials']} materials, {out['sheet']} sheet gauges, {out['tube']} tubes")
    return 0


if __name__ == "__main__":
    sys.exit(main())

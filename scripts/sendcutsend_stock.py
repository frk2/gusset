"""Regenerate ``src/gusset/data/stock_sendcutsend.toml`` from SendCutSend's public agent catalog.

    uv run python scripts/sendcutsend_stock.py

SendCutSend publishes ``sendcutsend-catalog.json`` and ``sendcutsend-specs.json`` for agents and tools
(linked from its llms.txt). This script downloads both (a second apart, as llms.txt asks) and converts
the metal sheets with ``gusset.makers.sendcutsend.convert``, the same code as the in-app Update. Run it
by hand when SendCutSend's catalog changes; tests and the app never run it. No account or user data
is sent.
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from gusset.makers.sendcutsend import FILE, convert, fetch  # noqa: E402

OUT = ROOT / "src" / "gusset" / "data" / FILE


def main() -> int:
    catalog, specs = fetch()
    text = convert(catalog, specs, shipped=True)
    OUT.write_text(text, encoding="utf-8")
    print(f"wrote {OUT}: {text.count('{ t = ')} sheet gauges (catalog generated "
          f"{catalog.get('_meta', {}).get('generated_at')})")
    return 0


if __name__ == "__main__":
    sys.exit(main())

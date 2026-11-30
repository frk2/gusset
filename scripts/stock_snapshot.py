"""Refresh the test snapshots of the makers' stock in ``tests/fixtures/stock/`` (run by hand).

    uv run python scripts/stock_snapshot.py [oshcut] [rmfg]

The download is the app's own (``gusset.makers.stock``); this only points it at the fixtures folder. Gusset
never ships these files: the app downloads every maker's stock on the user's machine. Tests and the geometry
goldens read the snapshots, so after a refresh run ``GUSSET_UPDATE_GOLDEN=1 uv run pytest tests/geometry`` if
the goldens moved and say so in the PR. SendCutSend's catalog is never committed (its terms), so it is not a
snapshot; its tests use the synthetic fixture in tests/fixtures/makers/sendcutsend.
"""

from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "tests" / "fixtures" / "stock"
SNAPSHOTS = ("oshcut", "rmfg")


def main(argv: list[str]) -> int:
    makers = argv[1:] or list(SNAPSHOTS)
    bad = [m for m in makers if m not in SNAPSHOTS]
    if bad:
        print(f"no snapshot for {', '.join(bad)} (snapshots: {', '.join(SNAPSHOTS)})", file=sys.stderr)
        return 2
    with tempfile.TemporaryDirectory() as tmp:
        os.environ["GUSSET_MAKER_DATA"] = tmp
        from gusset.makers import stock

        out = stock.refresh_many(makers)
        for m, r in out.items():
            if "error" in r:
                print(f"{m}: {r['error']}", file=sys.stderr)
                continue
            shutil.copy(Path(tmp) / f"stock_{m}.toml", OUT / f"stock_{m}.toml")
            print(f"wrote {OUT / f'stock_{m}.toml'}: {r['materials']} materials, {r['sheet']} sheet gauges, "
                  f"{r['tube']} tubes")
    print(json.dumps({m: r.get("error") for m, r in out.items() if "error" in r}) if any(
        "error" in r for r in out.values()) else "ok")
    return 0 if all("error" not in r for r in out.values()) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))

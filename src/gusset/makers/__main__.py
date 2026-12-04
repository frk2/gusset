"""``python -m gusset.makers``: list the makers, show the Homegrown shop, compare makers for a
process and material, show each maker's stock or refresh it on this machine.

    python -m gusset.makers list
    python -m gusset.makers shop
    python -m gusset.makers compare sheet_metal 5052-H32 --thickness 1.6
    python -m gusset.makers stock                 # state, source, last updated, age
    python -m gusset.makers refresh [oshcut ...]  # download now (every maker when none is named)
    python -m gusset.makers stock --max-age 14    # refresh stock older than 14 days on start (0: only missing)
"""

from __future__ import annotations

import argparse
import json
import sys

from ..processes.data import PROCESS_KINDS
from . import compare, registry


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m gusset.makers")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list", help="every maker: what it makes, where it ships, its data")
    sub.add_parser("shop", help="your Homegrown shop (machines)")
    c = sub.add_parser("compare", help="rank the makers for a process and material")
    c.add_argument("process", choices=list(PROCESS_KINDS))
    c.add_argument("material")
    c.add_argument("--thickness", type=float)
    c.add_argument("--profile")
    c.add_argument("--size", type=float, nargs="+")
    c.add_argument("--wall", type=float)
    c.add_argument("--technology")
    c.add_argument("--ship-to", default="US")
    st = sub.add_parser("stock", help="each maker's stock: state, source, last updated, age")
    st.add_argument("--max-age", type=int, help="set the age in days after which stock is refreshed on start")
    for name in ("refresh", "update"):
        u = sub.add_parser(name, help="download makers' stock now (every maker when none is named)")
        u.add_argument("makers", nargs="*")
    args = ap.parse_args(argv)

    if args.cmd == "list":
        out = [m.to_dict() for m in registry.makers().values()]
    elif args.cmd == "shop":
        from .homegrown import load_shop

        out = load_shop()
    elif args.cmd == "compare":
        size = args.size[0] if args.size and len(args.size) == 1 else args.size
        out = compare.compare(args.process, args.material, thickness=args.thickness, profile=args.profile,
                              size=size, wall=args.wall, technology=args.technology, ship_to=args.ship_to)
    elif args.cmd == "stock":
        from . import stock

        if args.max_age is not None:
            stock.set_max_age(args.max_age)
        out = {"settings": stock.settings(), "makers": stock.statuses()}
    else:
        from . import stock

        for mid in args.makers:
            registry.require(mid)
        out = stock.refresh_many(args.makers or None)
        print(json.dumps(out, indent=1, default=str))
        return 0 if all("error" not in r for r in out.values()) else 1
    print(json.dumps(out, indent=1, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())

"""``python -m gusset.makers``: list the makers, show the Homegrown shop, compare makers for a
process and material, or download a maker's catalog on this machine.

    python -m gusset.makers list
    python -m gusset.makers shop
    python -m gusset.makers compare sheet_metal 5052-H32 --thickness 1.6
    python -m gusset.makers update sendcutsend
"""

from __future__ import annotations

import argparse
import json
import sys

from . import compare, registry


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m gusset.makers")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list", help="every maker: what it makes, where it ships, its data")
    sub.add_parser("shop", help="your Homegrown shop (machines)")
    c = sub.add_parser("compare", help="rank the makers for a process and material")
    c.add_argument("process", choices=["sheet_metal", "tube", "machined", "turned", "printed"])
    c.add_argument("material")
    c.add_argument("--thickness", type=float)
    c.add_argument("--profile")
    c.add_argument("--size", type=float, nargs="+")
    c.add_argument("--wall", type=float)
    c.add_argument("--technology")
    c.add_argument("--ship-to", default="US")
    u = sub.add_parser("update", help="download a maker's catalog to this machine (SendCutSend)")
    u.add_argument("maker")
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
    else:
        m = registry.require(args.maker)
        if m.id != "sendcutsend":
            print(f"{m.name}'s data ships with Gusset; nothing to download", file=sys.stderr)
            return 1
        from . import sendcutsend

        out = sendcutsend.update()
    print(json.dumps(out, indent=1, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())

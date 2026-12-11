"""Check a copy of a user's Gusset project and print the results as JSON: regen, assembly checks, every part's DFM
errors and warnings, and the BOM's lines. Run it in the scratch environment (copy_project.sh's env.sh), only on a
copy, never on the user's project (a regen writes its build cache). Usage:
    uv run python .claude/skills/user-projects/scripts/check_copy.py <copy> [--part NAME ...]
--part adds that part's whole DFM result."""
import argparse
import json
import os

from gusset.kernel.client import KernelClient
from gusset.service import ProjectService


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("copy")
    ap.add_argument("--part", action="append", default=[])
    args = ap.parse_args()
    if "GUSSET_SETTINGS" not in os.environ:
        raise SystemExit("source the scratch env.sh first (copy_project.sh writes it)")
    with KernelClient() as kernel:
        s = ProjectService(args.copy, kernel)
        s.regen()
        ca = s.check_assembly(motion=False)
        out = {"assembly": {k: ca.get(k) for k in ("summary", "errors", "interference", "floating")},
               "findings": [{k: f.get(k) for k in ("rule", "severity", "message")}
                            for f in s.assembly.get("findings", [])],
               "dfm": {n: [f"{f.get('severity')}: {f.get('rule')}: {f.get('message')}" for f in (it.get("dfm") or [])
                           if f.get("severity") in ("error", "warning")]
                       for n, it in s.results.items()},
               "parts": {p: s.dfm(p) for p in args.part},
               "bom": [{"group": g.get("name"), **{k: r.get(k) for k in ("name", "qty", "process", "description")}}
                       for g in s.bom_view().get("groups", []) for r in g.get("rows", [])]}
        out["dfm"] = {n: v for n, v in out["dfm"].items() if v}
    print(json.dumps(out, indent=1, default=str))


if __name__ == "__main__":
    main()

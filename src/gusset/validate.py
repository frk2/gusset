"""Provenance validation: ``python -m gusset.validate PROJECT [...] [--build] [--json]``.

Checks gusset.toml, every part file's provenance header and every component's
``component.toml`` without running part code. With ``--build`` it also builds
everything in the kernel worker, which validates the declared process
parameters, that each part's result comes from its process's builder, and
reports each part's DFM counts. Exit code 1 on any provenance or build error
(DFM findings are reported, not failures here). Mock parts (``PART = mock(...)``, source not
decided) are listed as warnings; ``--strict`` fails on any mock, for a release check.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from .project import ProjectError, check_part_source, load_project, part_header_kind
from .provenance import ProvenanceError


def validate_project(root: str | Path, build: bool = False, strict: bool = False) -> dict[str, Any]:
    report: dict[str, Any] = {"project": str(root), "ok": True, "items": []}
    try:
        project = load_project(root)
    except ProjectError as exc:
        return {**report, "ok": False, "error": str(exc)}
    report["name"] = project.name
    for part in project.parts:
        entry = {"name": part.name, "kind": "part", "ok": True}
        source = part.path.read_text(encoding="utf-8")
        try:
            check_part_source(source, where=f"parts/{part.name}.py")
        except ProvenanceError as exc:
            entry.update(ok=False, error=str(exc))
        if part_header_kind(source) == "mock":
            entry.update(tag="MOCK", mock=True, warning="mock part: its source is not decided yet (lock it down)")
            if strict:
                entry.update(ok=False, error=f"parts/{part.name}.py is a mock part; lock it down before release "
                                             "(--strict)")
        report["items"].append(entry)
    for comp in project.components:
        entry = {"name": comp.name, "kind": "component", "ok": comp.error is None}
        if comp.error:
            entry["error"] = comp.error
        else:
            entry["tag"] = comp.source.tag
            entry["source"] = comp.source.label
        report["items"].append(entry)
    if build:
        from .kernel.client import KernelClient

        with KernelClient() as kernel:
            result = kernel.build(project.root)
        built = {i["name"]: i for i in result["items"]}
        asm = result.get("assembly")
        if asm is not None:
            entry = {"name": "assembly.py", "kind": "assembly", "ok": bool(asm.get("ok"))}
            if asm.get("ok"):
                entry.update(tag="ASSEMBLY", dof=asm["dof"]["total"], instances=len(asm["instances"]),
                             joints=len(asm["joints"]), checks=asm["summary"])
            else:
                entry["error"] = asm.get("error")
            report["items"].append(entry)
        for entry in report["items"]:
            if entry["kind"] == "assembly":
                continue
            item = built.get(entry["name"], {})
            entry["tag"] = (item.get("provenance") or {}).get("tag", entry.get("tag"))
            if item.get("dfm_summary") is not None:
                entry["dfm"] = item["dfm_summary"]
            if not item.get("ok"):
                entry.update(ok=False, error=item.get("error", "not built"))
    report["mocks"] = [e["name"] for e in report["items"] if e.get("mock")]
    report["ok"] = all(e["ok"] for e in report["items"])
    return report


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("projects", nargs="+")
    p.add_argument("--build", action="store_true", help="also build in the kernel worker")
    p.add_argument("--strict", action="store_true", help="fail on mock parts (source not decided)")
    p.add_argument("--json", action="store_true")
    args = p.parse_args(argv)
    reports = [validate_project(r, build=args.build, strict=args.strict) for r in args.projects]
    if args.json:
        print(json.dumps(reports, indent=1))
    else:
        for rep in reports:
            print(f"{'OK ' if rep['ok'] else 'ERR'} {rep['project']}" + (f": {rep['error']}" if rep.get("error") else ""))
            for e in rep["items"]:
                mark = "ok " if e["ok"] else "ERR"
                dfm = e.get("dfm")
                note = f"DFM {dfm['errors']} error(s), {dfm['warnings']} warning(s)" if dfm else ""
                if e.get("checks"):
                    c = e["checks"]
                    note = (f"{e['instances']} components, {e['joints']} joints, {e['dof']} DOF; checks "
                            f"{c['errors']} error(s), {c['warnings']} warning(s)")
                print(f"  {mark} {e['kind']:9} {e['name']:16} {e.get('tag', ''):9} {note}  "
                      f"{e.get('error') or e.get('warning') or ''}")
            if rep.get("mocks"):
                print(f"  {len(rep['mocks'])} mock part(s) not decided yet: {', '.join(rep['mocks'])}")
    return 0 if all(r["ok"] for r in reports) else 1


if __name__ == "__main__":
    sys.exit(main())

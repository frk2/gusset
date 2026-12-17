"""``gusset-verify``: run Gusset's checks and write an evidence report.

Run from the repository root::

    uv run gusset-verify                 # everything that runs headless (CI)
    uv run gusset-verify --gpu --live    # plus hardware-GPU checks and a real agent turn

Steps (each one a pytest group or a direct check):

  unit        provenance, project format, stream parsing, CLI detection, kernel, service
  geometry    golden volume/area/bbox/topology of the example, STEP and BREP round-trips
  provenance  validates every example project (static + kernel build) and the negative fixture
  dfm         every DFM rule's passing and firing fixture, flat pattern vs hand-computed bend
              allowance, export files, builder enforcement, the example projects' DFM results
  assembly    pose math for every joint type vs hand-computed transforms and build123d's connect_to,
              frames from faces/edges and re-finding them, DOF counts, a passing and a firing
              fixture for every assembly check, the example assemblies, assembly tools, the BOM; mock parts
              (examples/mock_demo solves with its two attach points, no maker, DFM or quote, new_mock as one
              step that rolls back on failure, lock_mock to a bought component and to a made part, undo);
              datums, dimensions and constraints (examples/swingarm measured, add_dimension / add_constraint,
              a refused measurement undone, the task diff's changes; vertex and point refs, driving and
              variable, rename, re-found after renumbering); reference points, axes, planes and lines placed on
              the primary planes and left floating, placed by their driving dimensions (the solver, an
              over-defining one refused, a part change followed), renamed and removed with what measures to them
  bridge      bridge context for examples/bridge_demo; every template builds in staging and is DFM
              clean; the FE stiffness estimate against hand-computed cantilevers (within 10 %); apply
              then undo restores every file byte-for-byte; apply leaves nothing floating and no
              interference; a failed apply rolls back; a bridge on a non-component is rejected; a
              variant never modifies a bought component
  catalog     every catalog generator builds at representative sizes with provenance and frames; every
              ISO 15 deep groove bearing builds with the standard's dimensions; search ranks the expected
              entries (a designation names its bearing type); drop in adds the component, instance and
              suggested joint as one step; STEP import in mm and inches, several solids, frames and spec;
              My library refuses a McMaster download; McMaster network code only in vendors/mcmaster.py
              (mcmaster-cli) and its Qt WebEngine session (a network guard and a source grep)
  makers      every maker's data loads (OSH Cut and RMFG from the test snapshots in tests/fixtures/stock,
              JLCCNC curated; TraceFrame reference only); each maker's own tooling for
              one gauge; the ranking of compare_makers; a part built at every maker in staging; set_maker as
              one undoable step; Homegrown shops (user and project); made(by=) required and checked; live
              checks, quotes and carts at OSH Cut, RMFG and Arthan against local mocks (nothing sent before the user
              allows it, cached by the part's hash and stale when it changes, carts only by the user, never a
              checkout); Get quote exports; no code but the stock client and live.request() reaches a maker,
              and that one refuses every host but the loopback offline
  stock       every maker's stock downloaded from a local stand-in of its public source (never the maker):
              Fabworks sheet and tube plus SendCutSend metal and non-metal sheet from synthetic feeds;
              flat-sheet build and quote-file export, bendability, and migration from the old metals-only
              cache even when the feeds are unchanged; first download, 304 Not Modified,
              an unchanged source, the stale refresh on start (the age is a
              setting), offline and broken sources keeping the last good copy, the parsers failing loudly, the
              agent's refresh policy, the CLI, Settings ▸ Manufacturers ▸ Stock states, the Process / DFM
              panel's Refresh and the project rebuilding after the first download (no "moved" joint) with a
              changed gauge reported
  vendors     the vendor addon interface: a second vendor registers through the gusset.vendors entry
              point and searches, looks up and fetches CAD end to end; its policy drives My library and
              .gitignore; a git-ignored model is re-fetched; McMaster's API client against a mock with
              client-certificate TLS (login, token reuse, subscriptions reused and released, lookup,
              price, CAD into the project as one step, backoff after a rate limit, one re-login after a
              401, refusal without credentials)
  render      offscreen OCCT render snapshots, the swingarm's datums and dimensions drawn (GL; --gpu adds the
              hardware-GPU check)
  ui          pytest-qt smoke tests of the main window, depth-tested body/face/edge hover and body highlights
              (a joint's highlight clears on the next click), selection and chips,
              the Components panel with McMaster-Carr's search and Get STEP from a stand-in client (GL);
              agent tasks: a request
              staged as a task with its report card and Tasks tab row, pen markup in the live view sent from the
              chat's region pill with the faces under a region, the agent's revision, Approve as one step, undo, Reject; a task's Diff: its
              staged changes as a diff, Show me pills in its reply that glide the camera, fade the other parts and
              draw notes and measured dimensions, release on Approve, Reject and New chat; the Dimension tool: hover snaps to a vertex, midpoint, centre and
              axis, two picks and the Dimension bar, Add (variable, driving, diameter, a constraint) as one undoable
              step, Make driving, Rename, and Edit value as a shortcut to the agent
  agent       scripted agent scenarios with the mock CLI (changes approved as tasks), and the standalone
              MCP server
  live        real turns over the Claude Code subscription (only with --live): a part, a task agent's
              Diff and Show me's shown, followed and released on Approve and Reject, and a driving dimension added
              with the Dimension tool held by the agent through Edit value and model changes, then variable
  package     the installed (frozen) build, Linux (only with --package): builds dist/gusset with PyInstaller
              when it is missing (or with --package-build), then its smoke test (frozen resources, every
              maker's stock on first use from the local stand-in, the kernel worker building
              examples/catalog_demo, an offscreen render, Qt WebEngine on a local page, the MCP server's tools)
              and the bundle check (no McMaster CAD or data, no maker's stock). GUSSET_FROZEN_APP points it at an installed build instead.

The report goes to ``<out>/report.md`` and ``report.json`` with the
screenshots and JUnit XML next to it. The exit code is 1 if any step failed.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import platform
import re
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

PYTEST_STEPS = {
    "unit": ["tests/unit"],
    "geometry": ["tests/geometry"],
    "dfm": ["tests/dfm"],
    "assembly": ["tests/assembly"],
    "bridge": ["tests/bridge"],
    "catalog": ["tests/catalog"],
    "makers": ["tests/makers"],
    "stock": ["tests/stock"],
    "vendors": ["tests/vendors"],
    "render": ["tests/gl"],
    "ui": ["tests/ui"],
    "agent": ["tests/agent"],
    "live": ["tests/live"],
    "package": ["tests/package"],
}
ORDER = ["unit", "geometry", "provenance", "dfm", "makers", "stock", "assembly", "bridge", "catalog", "vendors", "render", "ui",
         "agent", "live", "package"]
GL_STEPS = {"render", "ui", "agent", "live", "package"}


def repo_root() -> Path:
    here = Path.cwd().resolve()
    for p in (here, *here.parents):
        if (p / "pyproject.toml").is_file() and (p / "tests").is_dir():
            return p
    raise SystemExit("gusset-verify: run it from the Gusset repository")


def git_commit(root: Path) -> str:
    if os.environ.get("GUSSET_COMMIT"):
        return os.environ["GUSSET_COMMIT"][:12]
    try:
        sha = subprocess.run(["git", "rev-parse", "--short=12", "HEAD"], cwd=root, capture_output=True, text=True).stdout.strip()
        dirty = subprocess.run(["git", "status", "--porcelain", "--untracked-files=no"], cwd=root, capture_output=True, text=True).stdout.strip()
        return sha + ("+dirty" if dirty else "")
    except OSError:
        return "unknown"


def junit_counts(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {"tests": 0, "failures": 0, "errors": 0, "skipped": 0, "cases": []}
    root = ET.parse(path).getroot()
    suites = [root] if root.tag == "testsuite" else list(root)
    out = {"tests": 0, "failures": 0, "errors": 0, "skipped": 0, "cases": []}
    for s in suites:
        for key in ("tests", "failures", "errors", "skipped"):
            out[key] += int(s.get(key, 0))
        for case in s.iter("testcase"):
            status = "passed"
            message = ""
            for child in case:
                if child.tag in ("failure", "error"):
                    status, message = "failed", (child.get("message") or "")[:300]
                elif child.tag == "skipped":
                    status, message = "skipped", (child.get("message") or "")[:200]
            out["cases"].append({"name": f"{case.get('classname')}::{case.get('name')}", "status": status,
                                 "seconds": float(case.get("time", 0)), "message": message})
    return out


def run_pytest(step: str, root: Path, out: Path, extra: list[str], env: dict[str, str],
               ui_targets: list[str] | None = None) -> dict[str, Any]:
    xml = out / f"junit-{step}.xml"
    log = out / f"pytest-{step}.log"
    targets = PYTEST_STEPS[step] if ui_targets is None else ui_targets
    args = ["-q", "-rs", "-p", "no:cacheprovider", *extra]
    if ui_targets is not None:
        args += ["-m", "pr_ui"]
    cmd = [sys.executable, "-m", "pytest", *targets, *args, f"--junitxml={xml}"]
    t0 = time.perf_counter()
    if ui_targets is not None and sys.platform.startswith("linux"):
        from .probes import run_probes

        returncode = run_probes(args, targets, root, env, xml, log)
        stdout = log.read_text(encoding="utf-8", errors="replace")
    else:
        proc = subprocess.run(cmd, cwd=root, env=env, capture_output=True, text=True, encoding="utf-8", errors="replace")
        log.write_text(proc.stdout + "\n--- stderr ---\n" + proc.stderr, encoding="utf-8")
        returncode, stdout = proc.returncode, proc.stdout
    counts = junit_counts(xml)
    no_tests = returncode == 5 and ui_targets is None
    passed = counts["tests"] - counts["failures"] - counts["errors"] - counts["skipped"]
    return {
        "step": step,
        "command": " ".join(cmd[1:]),
        "ok": returncode == 0 or no_tests,
        "returncode": returncode,
        "seconds": round(time.perf_counter() - t0, 1),
        "passed": passed,
        "failed": counts["failures"] + counts["errors"],
        "skipped": counts["skipped"],
        "cases": counts["cases"],
        "log": log.name,
        "tail": "\n".join(stdout.strip().splitlines()[-15:]),
    }


def maker_data_env(root: Path, out: Path) -> dict[str, str]:
    """Every step reads the makers' stock from a scratch folder seeded with the test snapshots
    (tests/fixtures/stock), never from the user's own maker data, and nothing downloads."""
    import shutil

    env = {"GUSSET_NO_NETWORK": "1", "GUSSET_STOCK_AUTO": "0"}
    if os.environ.get("GUSSET_MAKER_DATA"):
        return env
    d = out / "maker-data"
    d.mkdir(parents=True, exist_ok=True)
    for f in (root / "tests" / "fixtures" / "stock").glob("stock_*.toml"):
        shutil.copy(f, d / f.name)
    return {**env, "GUSSET_MAKER_DATA": str(d)}


def run_provenance(root: Path, out: Path, env: dict[str, str]) -> dict[str, Any]:
    t0 = time.perf_counter()
    examples = sorted(str(p.parent) for p in (root / "examples").glob("*/gusset.toml"))
    bad = str(root / "tests" / "fixtures" / "bad_project")
    good = subprocess.run([sys.executable, "-m", "gusset.validate", *examples, "--build", "--json"],
                          cwd=root, env=env, capture_output=True, text=True)
    neg = subprocess.run([sys.executable, "-m", "gusset.validate", bad, "--build", "--json"],
                         cwd=root, env=env, capture_output=True, text=True)
    reports = json.loads(good.stdout or "[]")
    neg_reports = json.loads(neg.stdout or "[]")
    neg_errors = sum(1 for e in (neg_reports[0]["items"] if neg_reports else []) if not e["ok"])
    neg_total = len(neg_reports[0]["items"]) if neg_reports else 0
    (out / "provenance.json").write_text(json.dumps({"examples": reports, "negative": neg_reports}, indent=1))
    cases = []
    for rep in reports:
        for e in rep["items"]:
            dfm = e.get("dfm")
            note = f" DFM {dfm['errors']}E/{dfm['warnings']}W/{dfm['info']}I" if dfm else ""
            if e.get("checks"):
                c = e["checks"]
                note = (f" {e['instances']} components, {e['joints']} joints, {e['dof']} DOF, checks "
                        f"{c['errors']}E/{c['warnings']}W")
            if e.get("mock"):
                note += f" ({e['warning']})"
            cases.append({"name": f"{Path(rep['project']).name}::{e['name']}", "status": "passed" if e["ok"] else "failed",
                          "seconds": 0, "message": f"{e.get('tag', '')} {e.get('error', '')}{note}".strip()})
    cases.append({"name": "bad_project::every item rejected", "status": "passed" if neg_errors == neg_total and neg.returncode == 1 else "failed",
                  "seconds": 0, "message": f"{neg_errors}/{neg_total} items rejected"})
    failed = sum(1 for c in cases if c["status"] == "failed")
    return {"step": "provenance", "command": "python -m gusset.validate examples/* --build; and tests/fixtures/bad_project",
            "ok": failed == 0 and good.returncode == 0, "returncode": good.returncode, "seconds": round(time.perf_counter() - t0, 1),
            "passed": len(cases) - failed, "failed": failed, "skipped": 0, "cases": cases, "log": "provenance.json",
            "tail": good.stderr.strip()[-800:]}


def gl_summary(out: Path) -> dict[str, str]:
    p = out / "gl-info.json"
    if p.exists():
        info = json.loads(p.read_text())
        return {k: info.get(k, "") for k in ("GLvendor", "GLdevice", "GLversion", "opengl32")}
    return {}


def write_report(out: Path, meta: dict[str, Any], steps: list[dict[str, Any]]) -> None:
    (out / "report.json").write_text(json.dumps({"meta": meta, "steps": steps}, indent=1))
    lines = ["# gusset-verify report", "",
             f"- commit: `{meta['commit']}`", f"- when: {meta['when']}", f"- host: {meta['platform']} · Python {meta['python']}",
             f"- OpenGL: {meta['gl'].get('GLdevice', 'not used')} ({meta['gl'].get('GLversion', '')})"
             + (f" via `{meta['gl']['opengl32']}`" if meta["gl"].get("opengl32") else ""),
             f"- options: {', '.join(meta['options']) or 'default'}", "",
             "| step | result | passed | failed | skipped | time |", "|---|---|---|---|---|---|"]
    for s in steps:
        result = "PASS" if s["ok"] else "FAIL"
        if s.get("not_run"):
            result = "not run"
        lines.append(f"| {s['step']} | {result} | {s['passed']} | {s['failed']} | {s['skipped']} | {s['seconds']} s |")
    lines.append("")
    for s in steps:
        lines += [f"## {s['step']}", "", f"`{s['command']}`" if s.get("command") else "", ""]
        for c in s.get("cases", []):
            mark = {"passed": "✓", "failed": "✗", "skipped": "–"}[c["status"]]
            msg = f" — {c['message']}" if c["message"] and (c["status"] != "passed" or s["step"] == "provenance") else ""
            lines.append(f"- {mark} {c['name']}{msg}")
        if s.get("reason"):
            lines.append(f"- {s['reason']}")
        lines.append("")
    pngs = sorted(p.name for p in out.glob("*.png"))
    if pngs:
        lines += ["## evidence images", ""] + [f"- {p}" for p in pngs]
    (out / "report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="gusset-verify", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", help="report folder (default .gusset-verify/<timestamp>)")
    parser.add_argument("--gpu", action="store_true", help="include checks that need a hardware GPU")
    parser.add_argument("--live", action="store_true", help="include a real agent turn over the Claude Code subscription")
    parser.add_argument("--package", action="store_true",
                        help="include the frozen build's smoke test and bundle check (builds dist/gusset if missing)")
    parser.add_argument("--package-build", action="store_true", help="rebuild dist/gusset before the package step")
    parser.add_argument("--no-gl", action="store_true", help="skip steps that need OpenGL (render, ui, agent, live)")
    parser.add_argument("--only", help="comma-separated steps to run")
    parser.add_argument("--pr-ui", metavar="MODULES",
                        help="with --only ui, run pr_ui probes in comma-separated tests/ui filenames (or * for all)")
    args = parser.parse_args(argv)

    root = repo_root()
    wanted = args.only.split(",") if args.only else ORDER
    ui_targets = None
    if args.pr_ui is not None and "ui" in wanted:
        modules = args.pr_ui.split(",")
        if modules == ["*"]:
            ui_targets = ["tests/ui"]
        elif all(re.fullmatch(r"test_\w+\.py", name) and (root / "tests" / "ui" / name).is_file() for name in modules):
            ui_targets = [f"tests/ui/{name}" for name in modules]
        else:
            parser.error("--pr-ui needs * or existing tests/ui test modules, separated by commas")
    stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    out = Path(args.out) if args.out else root / ".gusset-verify" / stamp
    out.mkdir(parents=True, exist_ok=True)
    out = out.resolve()
    env = dict(os.environ, GUSSET_EVIDENCE_DIR=str(out), PYTHONIOENCODING="utf-8")
    env.update(maker_data_env(root, out))
    extra = (["--gpu"] if args.gpu else []) + (["--live"] if args.live else []) + (["--package"] if args.package else [])
    steps = []
    for step in ORDER:
        if step not in wanted:
            continue
        if step == "live" and not args.live:
            steps.append({"step": step, "ok": True, "not_run": True, "passed": 0, "failed": 0, "skipped": 0, "seconds": 0,
                          "command": "", "reason": "opt-in: run `gusset-verify --live` on a machine signed in to Claude Code"})
            continue
        if step == "package" and not args.package:
            steps.append({"step": step, "ok": True, "not_run": True, "passed": 0, "failed": 0, "skipped": 0, "seconds": 0,
                          "command": "", "reason": "opt-in: run `gusset-verify --package` (Linux; builds dist/gusset "
                          "with `uv sync --group package`)"})
            continue
        if step == "package" and not os.environ.get("GUSSET_FROZEN_APP") and (
                args.package_build or not (root / "dist" / "gusset" / "gusset").is_file()):
            print("gusset-verify: package: building dist/gusset (packaging/build.py) …", flush=True)
            build = subprocess.run(["uv", "run", "--group", "package", "python", "packaging/build.py"], cwd=root,
                                   capture_output=True, text=True)
            (out / "package-build.log").write_text(build.stdout + build.stderr, encoding="utf-8")
            if build.returncode != 0:
                steps.append({"step": step, "ok": False, "passed": 0, "failed": 1, "skipped": 0, "seconds": 0,
                              "command": "packaging/build.py", "cases": [], "log": "package-build.log",
                              "tail": (build.stdout + build.stderr)[-1500:]})
                continue
            for name in ("size-report.md", "size-report.json", "bundle-check.json"):
                if (root / "dist" / name).is_file():
                    (out / name).write_bytes((root / "dist" / name).read_bytes())
        if step in GL_STEPS and args.no_gl:
            steps.append({"step": step, "ok": True, "not_run": True, "passed": 0, "failed": 0, "skipped": 0, "seconds": 0,
                          "command": "", "reason": "skipped with --no-gl"})
            continue
        print(f"gusset-verify: {step} …", flush=True)
        if step == "provenance":
            result = run_provenance(root, out, env)
        else:
            result = run_pytest(step, root, out, extra, env, ui_targets if step == "ui" else None)
        print(f"  {'PASS' if result['ok'] else 'FAIL'} {result['passed']} passed, {result['failed']} failed, "
              f"{result['skipped']} skipped ({result['seconds']} s)", flush=True)
        if not result["ok"]:
            print("  " + result["tail"].replace("\n", "\n  "), flush=True)
        steps.append(result)
    meta = {"commit": git_commit(root), "when": dt.datetime.now().astimezone().isoformat(timespec="seconds"),
            "platform": f"{platform.system()} {platform.release()} {platform.machine()}", "python": platform.python_version(),
            "options": [o for o, on in (("--gpu", args.gpu), ("--live", args.live), ("--package", args.package),
                                        ("--no-gl", args.no_gl)) if on],
            "gl": gl_summary(out), "out": str(out)}
    if ui_targets is not None:
        meta["options"].append(f"--pr-ui={args.pr_ui}")
    write_report(out, meta, steps)
    ok = all(s["ok"] for s in steps)
    print(f"gusset-verify: {'PASS' if ok else 'FAIL'} — report {out / 'report.md'}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())

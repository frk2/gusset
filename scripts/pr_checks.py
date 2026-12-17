"""A pull request's checks in development mode (AGENTS.md, "Development mode"): lint and focused UI tests.

Runs, for the changes since the merge base with origin/main (committed or not):

1. `ruff check .`
2. the short `pr_ui` probes of the UI test modules mapped to the changed files (`.github/ci/ui_scope.py`,
   the same routing as PR CI), with `gusset-verify --only ui --pr-ui=...`
3. the test files the branch itself adds or edits outside `tests/ui`, `tests/live` and `tests/package`
4. the CI routing tests, when the branch edits `.github/` (which selects no UI probes: nothing there runs in the app)
5. the platform test backlog's check (`scripts/platform_backlog.py --check`), when the branch edits an entry in
   docs/platform-test-backlog/; without one, a reminder to add the PR's own entry, `<PR number>.md`

Nothing on Windows or macOS. Run it on a virtual display (the UI probes open windows):

    xvfb-run -a -s "-screen 0 1920x1080x24" uv run python scripts/pr_checks.py
    uv run python scripts/pr_checks.py --plan         # print the commands only
    ... scripts/pr_checks.py --failed                 # lint, then only what failed in the last run
    ... scripts/pr_checks.py --software               # Mesa instead of the host GL driver
    ... scripts/pr_checks.py --all-probes             # every pr_ui probe, whatever changed

Linux stops a stuck pr_ui probe after 45 s, saves diagnostics in stall-*/ under the report folder and continues.
The last run's evidence and failures are kept in .gusset-verify/pr-checks/ (`last.json`). `--failed` reruns the
failed probes and tests by name, so a fix is checked in seconds; run the whole checks once more before you push.
"""

import argparse
import json
import os
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / ".github" / "ci"))

from ui_scope import ALL_UI_PROBES, ui_probes  # noqa: E402

OPT_IN_SUITES = ("tests/ui/", "tests/live/", "tests/package/")
BACKLOG = "docs/platform-test-backlog/"
BACKLOG_CHECK = ["python3", "scripts/platform_backlog.py", "--check"]
OUT = ROOT / ".gusset-verify" / "pr-checks"
STATE = OUT / "last.json"
UI_JUNIT = OUT / "junit-ui.xml"  # gusset-verify's, in its --out folder
TESTS_JUNIT = OUT / "junit-tests.xml"
RERUN_JUNIT = OUT / "junit-rerun.xml"
# --failed can mix UI probes and other tests. Branch test files can also contain pr_ui cases.
PYTEST = (["uv", "run", "python", "-m", "gusset.verify.probes"] if sys.platform.startswith("linux")
          else ["uv", "run", "pytest", "-q"])


def git(*args: str) -> str:
    return subprocess.check_output(["git", *args], cwd=ROOT, text=True).strip()


def changed_paths(base: str) -> list[str]:
    tracked = git("diff", "--no-renames", "--name-only", git("merge-base", base, "HEAD")).splitlines()
    untracked = git("ls-files", "--others", "--exclude-standard").splitlines()
    return sorted({p for p in (*tracked, *untracked) if p})


def adds_backlog_entry(paths: list[str]) -> bool:
    """Whether the branch adds or edits a PR's entry in the platform test backlog (not its README)."""
    return any(p.startswith(BACKLOG) and p != BACKLOG + "README.md" for p in paths)


def plan(paths: list[str], all_probes: bool = False) -> list[tuple[str, list[str]]]:
    """(kind, command) for each check: lint, ui, tests, ci, backlog."""
    commands = [("lint", ["uv", "run", "ruff", "check", "."])]
    probes: frozenset[str] = ALL_UI_PROBES if all_probes else frozenset()
    for path in paths:
        if not path.startswith(".github/"):
            probes |= ui_probes(path)
    if probes:
        modules = "*" if ALL_UI_PROBES <= probes else ",".join(sorted(probes))
        commands.append(("ui", ["uv", "run", "gusset-verify", "--only", "ui", f"--pr-ui={modules}",
                                f"--out={OUT.relative_to(ROOT).as_posix()}"]))
    tests = [p for p in paths if p.startswith("tests/") and Path(p).name.startswith("test_") and p.endswith(".py")
             and not p.startswith(OPT_IN_SUITES) and (ROOT / p).is_file()]
    # These two pr_ui probes live with the agent tests, outside tests/ui.
    cards = "tests/agent/test_interference_card.py"
    if all_probes and cards not in tests:
        tests.append(cards)
    if tests:
        junit = TESTS_JUNIT.relative_to(ROOT).as_posix()
        commands.append(("tests", [*PYTEST, f"--junitxml={junit}", *tests]))
    if any(p.startswith(".github/") for p in paths):
        commands.append(("ci", ["python3", "-m", "unittest", "discover", "-s", ".github/ci"]))
    if any(p.startswith(BACKLOG) for p in paths):
        commands.append(("backlog", BACKLOG_CHECK))
    return commands


def failed_nodes(junit: Path) -> list[str]:
    """The pytest node ids of a JUnit file's failures and errors (``tests/ui/test_x.py::test_y[param]``)."""
    if not junit.is_file():
        return []
    nodes = []
    for case in ET.parse(junit).getroot().iter("testcase"):
        if not any(child.tag in ("failure", "error") for child in case):
            continue
        parts = (case.get("classname") or "").split(".")
        # the module is the longest prefix of the class name that is a file; the rest are classes
        for i in range(len(parts), 0, -1):
            module = Path(*parts[:i]).with_suffix(".py")
            if (ROOT / module).is_file():
                nodes.append("::".join([module.as_posix(), *parts[i:], case.get("name") or ""]))
                break
    return nodes


def rerun_plan(state: dict) -> list[tuple[str, list[str]]]:
    """Lint, then the probes and tests that failed in the last run, by name."""
    commands = [("lint", ["uv", "run", "ruff", "check", "."])]
    nodes = state.get("ui", []) + state.get("tests", [])
    if nodes:
        commands.append(("rerun", [*PYTEST, f"--junitxml={RERUN_JUNIT.relative_to(ROOT).as_posix()}", *nodes]))
    if state.get("ci"):
        commands.append(("ci", ["python3", "-m", "unittest", "discover", "-s", ".github/ci"]))
    if state.get("backlog"):
        commands.append(("backlog", BACKLOG_CHECK))
    return commands


def check_env(software: bool) -> dict[str, str]:
    env = dict(os.environ, GUSSET_EVIDENCE_DIR=str(OUT))
    # The outer uv run has already prepared the checkout's environment.
    if Path(sys.prefix) == ROOT / ".venv":
        env["UV_NO_SYNC"] = "1"
    # Let Qt choose compositing per window. Forcing GL on all widgets can
    # crash an unrelated native viewport at V3d_View.SetWindow on NVIDIA.
    env.pop("QT_WIDGETS_RHI", None)
    env.pop("QT_WIDGETS_RHI_BACKEND", None)
    env.pop("WAYLAND_DISPLAY", None)
    if software:
        flags = env.get("QTWEBENGINE_CHROMIUM_FLAGS", "")
        env.update(LIBGL_ALWAYS_SOFTWARE="1", __GLX_VENDOR_LIBRARY_NAME="mesa",
                   QTWEBENGINE_CHROMIUM_FLAGS=(flags + " --disable-gpu").strip())
    return env


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--base", default="origin/main", help="compare with this ref's merge base (origin/main)")
    parser.add_argument("--plan", action="store_true", help="print the commands without running them")
    parser.add_argument("--failed", action="store_true", help="lint, then only what failed in the last run")
    parser.add_argument("--all-probes", action="store_true", help="run every pr_ui probe, whatever changed")
    parser.add_argument("--software", action="store_true", help="use Mesa software GL and disable Chromium GPU")
    args = parser.parse_args(argv)
    if args.failed:
        if not STATE.is_file():
            parser.error("no earlier run to repeat: run the whole checks first")
        state = json.loads(STATE.read_text(encoding="utf-8"))
        commands = rerun_plan(state)
        if len(commands) == 1:
            print("nothing failed in the last run; lint only", flush=True)
    else:
        state = {}
        paths = changed_paths(args.base)
        commands = plan(paths, args.all_probes)
        if not adds_backlog_entry(paths):
            print(f"pr_checks: reminder: add this PR's {BACKLOG}<PR number>.md (what to try on Windows and macOS; "
                  f"{BACKLOG}README.md)", flush=True)
    results: dict[str, int] = {}
    env = check_env(args.software)
    if not args.plan:
        OUT.mkdir(parents=True, exist_ok=True)
        for junit in (UI_JUNIT, TESTS_JUNIT, RERUN_JUNIT):
            junit.unlink(missing_ok=True)
    for kind, command in commands:
        print("$", " ".join(command), flush=True)
        if not args.plan:
            results[kind] = subprocess.call(command, cwd=ROOT, env=env)
    if args.plan:
        return 0
    if args.failed:
        still = failed_nodes(RERUN_JUNIT) if "rerun" in results else []
        if results.get("rerun", 0) and not still:  # pytest failed without a test failing (a collection error)
            still = state.get("ui", []) + state.get("tests", [])
        new = {"ui": [n for n in still if n.startswith("tests/ui/")],
               "tests": [n for n in still if not n.startswith("tests/ui/")],
               "ci": bool(results.get("ci", 0)), "backlog": bool(results.get("backlog", 0))}
    else:
        new = {"ui": failed_nodes(UI_JUNIT), "tests": failed_nodes(TESTS_JUNIT), "ci": bool(results.get("ci", 0)),
               "backlog": bool(results.get("backlog", 0))}
        for kind, junit_key in (("ui", "ui"), ("tests", "tests")):
            if results.get(kind, 0) and not new[junit_key]:
                print(f"pr_checks: {kind} failed without a failing test (see its log); --failed cannot repeat it",
                      flush=True)
    STATE.write_text(json.dumps({**new, "lint": bool(results.get("lint", 0))}, indent=1), encoding="utf-8")
    failed = new["ui"] + new["tests"]
    if failed:
        print("pr_checks: failed (repeat with --failed):\n  " + "\n  ".join(failed), flush=True)
    ok = not any(results.values())
    print(f"pr_checks: {'PASS' if ok else 'FAIL'}", flush=True)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())

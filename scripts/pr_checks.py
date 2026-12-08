"""A pull request's checks in development mode (AGENTS.md, "Development mode"): lint and focused UI tests.

Runs, for the changes since the merge base with origin/main (committed or not):

1. `ruff check .`
2. the short `pr_ui` probes of the UI test modules mapped to the changed files (`.github/ci/ui_scope.py`,
   the same routing as PR CI), with `gusset-verify --only ui --pr-ui=...`
3. the test files the branch itself adds or edits outside `tests/ui`, `tests/live` and `tests/package`
4. the CI routing tests, when the branch edits `.github/`

Nothing on Windows or macOS. Run it on a virtual display (the UI probes open windows):

    xvfb-run -a -s "-screen 0 1920x1080x24" uv run python scripts/pr_checks.py
    uv run python scripts/pr_checks.py --plan     # print the commands only
"""

import argparse
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / ".github" / "ci"))

from ui_scope import ALL_UI_PROBES, ui_probes  # noqa: E402

OPT_IN_SUITES = ("tests/ui/", "tests/live/", "tests/package/")


def git(*args: str) -> str:
    return subprocess.check_output(["git", *args], cwd=ROOT, text=True).strip()


def changed_paths(base: str) -> list[str]:
    tracked = git("diff", "--no-renames", "--name-only", git("merge-base", base, "HEAD")).splitlines()
    untracked = git("ls-files", "--others", "--exclude-standard").splitlines()
    return sorted({p for p in (*tracked, *untracked) if p})


def plan(paths: list[str]) -> list[list[str]]:
    commands = [["uv", "run", "ruff", "check", "."]]
    probes: frozenset[str] = frozenset()
    for path in paths:
        probes |= ui_probes(path)
    if probes:
        modules = "*" if ALL_UI_PROBES <= probes else ",".join(sorted(probes))
        commands.append(["uv", "run", "gusset-verify", "--only", "ui", f"--pr-ui={modules}"])
    tests = [p for p in paths if p.startswith("tests/") and Path(p).name.startswith("test_") and p.endswith(".py")
             and not p.startswith(OPT_IN_SUITES) and (ROOT / p).is_file()]
    if tests:
        commands.append(["uv", "run", "pytest", "-q", *tests])
    if any(p.startswith(".github/") for p in paths):
        commands.append(["python3", "-m", "unittest", "discover", "-s", ".github/ci"])
    return commands


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--base", default="origin/main", help="compare with this ref's merge base (origin/main)")
    parser.add_argument("--plan", action="store_true", help="print the commands without running them")
    args = parser.parse_args(argv)
    failed = 0
    for command in plan(changed_paths(args.base)):
        print("$", " ".join(command), flush=True)
        if not args.plan:
            failed |= subprocess.call(command, cwd=ROOT) != 0
    return int(failed)


if __name__ == "__main__":
    sys.exit(main())

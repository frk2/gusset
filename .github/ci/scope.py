"""Select expensive CI jobs from the Git diff, without installing Gusset."""

import json
import os
import subprocess
from pathlib import Path

UBUNTU = "ubuntu-latest"
WINDOWS_RUNNER = "windows-latest"
VERIFY_RUNNERS = frozenset({UBUNTU, WINDOWS_RUNNER})
LINT = frozenset({"lint"})
VERIFY = LINT | VERIFY_RUNNERS
LINUX = frozenset({"linux"})
WINDOWS = frozenset({"windows"})
INSTALLERS = LINUX | WINDOWS
ALL = VERIFY | INSTALLERS
QUICK_STEPS = frozenset({"unit", "geometry", "provenance"})
# Match gusset-verify step names for directly edited suites. Hardware,
# subscription and frozen-build tests keep their existing opt-in behavior.
PR_TEST_STEPS = frozenset({"unit", "geometry", "dfm", "assembly", "bridge", "catalog", "makers", "stock",
                           "vendors", "render", "ui", "agent"})


def path_scope(path: str) -> frozenset[str]:
    # These are direct inputs to the installers and to tests/unit/test_runtime.py.
    if path in {"LICENSE", "docs/licenses.md", "packaging/check_bundle.py", "packaging/entry.py", "packaging/licenses.py"}:
        return ALL
    if path == "CHANGELOG.md":  # also shipped in the .deb
        return VERIFY | LINUX

    if path in {"AGENTS.md", "CLAUDE.md", "README.md"} or (
        path.startswith(("docs/", ".claude/skills/")) and path.endswith(".md")
    ):
        return frozenset()

    if path == ".github/workflows/release.yml":  # defines both platform-specific installer jobs
        return INSTALLERS
    # the installed-app smoke test downloads every maker's stock from this local stand-in of the makers' sources
    if path == "tests/fixtures/stock_server.py" or path.startswith(
            ("tests/fixtures/stock/sources/", "tests/fixtures/makers/sendcutsend/")):
        return ALL
    if path in {"scripts/install_desktop_launcher.py", "tests/unit/test_desktop_launcher.py"}:
        return LINT | {UBUNTU}
    if path == ".github/workflows/ci.yml" or path.startswith(("tests/", "scripts/", "src/gusset/verify/")):
        return VERIFY
    if path.startswith("src/gusset/data/stock_") and path.endswith(".toml"):  # never shipped: the bundle check fails
        return ALL

    if path.startswith("packaging/windows/") or path == "packaging/icons/gusset.ico":
        return WINDOWS | LINT
    if path.startswith("packaging/linux/") or (path.startswith("packaging/icons/") and path.endswith(".png")):
        return LINUX | LINT
    if path.startswith("packaging/"):
        return INSTALLERS | LINT

    # App code/data, bundled examples, dependency and Python pins, CI routing,
    # and anything new that hasn't been classified yet are shared by default.
    return ALL


def pr_scope(paths: list[str]) -> tuple[frozenset[str], dict[str, frozenset[str]]]:
    checks = frozenset()
    steps: dict[str, frozenset[str]] = {}
    for path in paths:
        affected = path_scope(path)
        checks |= affected & VERIFY
        # Translate installer inputs into quick build runners, never installer jobs.
        if affected & LINUX:
            checks |= {UBUNTU}
        if affected & WINDOWS:
            checks |= {WINDOWS_RUNNER}
        wanted = QUICK_STEPS
        folder = path.split("/", 2)
        if len(folder) == 3 and folder[0] == "tests":
            step = "render" if folder[1] == "gl" else folder[1]
            if step in PR_TEST_STEPS:
                wanted |= {step}
        for runner in affected & VERIFY_RUNNERS:
            steps[runner] = steps.get(runner, frozenset()) | wanted
    return checks, steps


def changed_paths(base: str) -> list[str]:
    # A rename is a deletion and an addition: both paths can affect coverage.
    diff = subprocess.check_output(
        ["git", "diff", "--no-ext-diff", "--no-renames", "--name-only", "-z", base, "HEAD", "--"],
        stderr=subprocess.PIPE,
    )
    return [os.fsdecode(path) for path in diff.split(b"\0") if path]


def fallback_scope(event: str) -> tuple[frozenset[str], dict[str, frozenset[str]]]:
    return (VERIFY, dict.fromkeys(VERIFY_RUNNERS, QUICK_STEPS)) if event == "pull_request" else (ALL, {})


def pull_request_base(pull: dict) -> str | None:
    head = pull.get("head", {}).get("sha")
    if head:
        commit = subprocess.check_output(
            ["git", "rev-list", "--parents", "-n", "1", "HEAD"], stderr=subprocess.PIPE, text=True,
        ).split()
        # checkout tests a synthetic merge. Its first parent can be newer than
        # the event's base SHA. Confirm the second parent is the PR head first.
        if len(commit) == 3 and commit[2] == head:
            return commit[1]
    return pull.get("base", {}).get("sha")


def event_scope(event: str, payload: dict) -> tuple[frozenset[str], dict[str, frozenset[str]]]:
    if event == "pull_request":
        try:
            base = pull_request_base(payload.get("pull_request", {}))
        except subprocess.CalledProcessError:
            print("Unable to inspect the tested commit. Checking all platforms for this event.")
            return fallback_scope(event)
    elif event == "push" and payload.get("ref") == "refs/heads/main":
        base = payload.get("before")
    else:  # tag builds, manual builds and any new trigger always run in full
        return fallback_scope(event)

    if not isinstance(base, str) or len(base) != 40 or any(c not in "0123456789abcdef" for c in base):
        print("Missing or invalid comparison base. Checking all platforms for this event.")
        return fallback_scope(event)
    try:
        paths = changed_paths(base)
    except subprocess.CalledProcessError:
        print("Comparison base or diff unavailable. Checking all platforms for this event.")
        return fallback_scope(event)
    if "README.md" in paths:
        # Prose edits are docs-only, but Hatch reads this file as project metadata.
        try:
            Path("README.md").read_text(encoding="utf-8")
        except (OSError, UnicodeError):
            print("README.md is missing or unreadable as build metadata. Checking all platforms for this event.")
            return fallback_scope(event)
    if event == "pull_request":
        return pr_scope(paths)
    return frozenset().union(*(path_scope(path) for path in paths)), {}


def main() -> None:
    event = os.environ["GITHUB_EVENT_NAME"]
    try:
        payload = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        print("GitHub event payload unreadable. Checking all platforms for this event.")
        scope, steps = fallback_scope(event)
    else:
        scope, steps = event_scope(event, payload)
    outputs = "".join(f"{job}={str(job in scope).lower()}\n" for job in sorted(LINT | INSTALLERS))
    matrix = [{"os": runner, "pr_steps": ",".join(sorted(steps.get(runner, ())))}
              for runner in sorted(scope & VERIFY_RUNNERS)]
    outputs += f"verify_matrix={json.dumps(matrix)}\n"
    print(outputs, end="")
    with Path(os.environ["GITHUB_OUTPUT"]).open("a", encoding="utf-8") as out:
        out.write(outputs)


if __name__ == "__main__":
    main()
